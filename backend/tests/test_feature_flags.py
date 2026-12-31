"""Feature flags: the rules, the stable percentage, speed and failing safe."""
import random
import threading
import time
import uuid

import pytest

from services import feature_flags as ff
from services.feature_flags import COMING_SOON, OFF, ON, Flag, FlagStore, Snapshot, bucket, decide, evaluate

A, B, C = (str(uuid.UUID(int=i + 1)) for i in range(3))


def ids(n, seed=7):
    rnd = random.Random(seed)
    return [str(uuid.UUID(int=rnd.getrandbits(128), version=4)) for _ in range(n)]


def snap(*flags, groups=None):
    return Snapshot(flags={f.key: f for f in flags}, groups=groups or {}, loaded_at=time.monotonic(), source='database')


# ------------------------------------------------------------------ the stable percentage

def test_place_is_stable_and_known():
    # a fixed answer: the hash must never change between releases, or rollouts would reshuffle
    assert bucket('new_inbox', '00000000-0000-0000-0000-000000000001') == bucket('new_inbox', A)
    assert bucket('new_inbox', A.upper()) == bucket('new_inbox', A)       # case and spaces do not matter
    assert bucket('new_inbox', f'  {A} ') == bucket('new_inbox', A)
    import hashlib
    expected = int.from_bytes(hashlib.sha256(f'new_inbox:{A}'.encode()).digest()[:4], 'big') % 100
    assert bucket('new_inbox', A) == expected
    assert all(0 <= bucket('k', w) <= 99 for w in ids(2000))


def test_ten_percent_is_about_ten_percent_and_grows_without_reshuffling():
    workspaces = ids(20000)
    f10 = Flag('new_inbox', percent=10)
    f50 = Flag('new_inbox', percent=50)
    on10 = {w for w in workspaces if evaluate(f10, w) == ON}
    on50 = {w for w in workspaces if evaluate(f50, w) == ON}
    assert 0.09 < len(on10) / len(workspaces) < 0.11, len(on10)
    assert 0.48 < len(on50) / len(workspaces) < 0.52, len(on50)
    assert on10 <= on50                     # raising the percentage keeps the first group in
    on100 = {w for w in workspaces if evaluate(Flag('new_inbox', percent=100), w) == ON}
    assert on100 == set(workspaces)
    assert not {w for w in workspaces if evaluate(Flag('new_inbox', percent=0), w) == ON}


def test_each_flag_picks_its_own_ten_percent_and_salt_reshuffles():
    workspaces = ids(5000)
    a = {w for w in workspaces if evaluate(Flag('flag_a', percent=10), w) == ON}
    b = {w for w in workspaces if evaluate(Flag('flag_b', percent=10), w) == ON}
    salted = {w for w in workspaces if evaluate(Flag('flag_a', percent=10, salt='round2'), w) == ON}
    assert len(a & b) < len(a) * 0.3
    assert len(a & salted) < len(a) * 0.3


# ------------------------------------------------------------------ the rules, in order

def test_one_workspace_only():
    f = Flag('beta_inbox', workspaces_on=frozenset({A}))
    assert evaluate(f, A) == ON
    assert evaluate(f, B) == OFF and evaluate(f, C) == OFF
    assert all(evaluate(f, w) == OFF for w in ids(500))


def test_a_list_a_group_everyone():
    f = Flag('x', workspaces_on=frozenset({A, B}))
    assert [evaluate(f, w) for w in (A, B, C)] == [ON, ON, OFF]
    g = Flag('x', groups=('beta',))
    assert evaluate(g, A, frozenset({'beta'})) == ON
    assert evaluate(g, B, frozenset({'staff'})) == OFF
    e = Flag('x', everyone=True)
    assert all(evaluate(e, w) == ON for w in ids(200))


def test_kill_switch_beats_everything_and_off_by_name_beats_the_rollout():
    f = Flag('x', enabled=False, everyone=True, workspaces_on=frozenset({A}), percent=100)
    assert evaluate(f, A) == OFF and evaluate(f, B) == OFF
    assert decide(f, A)[1].startswith('kill switch')
    g = Flag('x', everyone=True, workspaces_off=frozenset({A}))
    assert evaluate(g, A) == OFF and evaluate(g, B) == ON
    h = Flag('x', percent=100, workspaces_off=frozenset({A}), workspaces_on=frozenset({B}))
    assert evaluate(h, A) == OFF and evaluate(h, B) == ON


def test_coming_soon_where_it_is_not_on():
    f = Flag('voice_notes', coming_soon=True, workspaces_on=frozenset({A}))
    assert evaluate(f, A) == ON
    assert evaluate(f, B) == COMING_SOON
    assert evaluate(Flag('voice_notes', coming_soon=True, enabled=False), A) == COMING_SOON


def test_unknown_flag_and_missing_workspace_are_off():
    assert evaluate(None, A) == OFF
    assert evaluate(Flag('x', everyone=True), '') == OFF
    assert evaluate(Flag('x', everyone=True), None) == OFF


# ------------------------------------------------------------------ reading stored rows

def test_a_broken_row_stays_off_and_the_others_work():
    s = ff.parse_snapshot({'flags': [
        {'key': 'good', 'enabled': True, 'everyone': True, 'percent': 0, 'groups': [], 'coming_soon': False},
        {'key': 'bad', 'enabled': 'yes', 'everyone': True},
        {'key': 'Bad Key', 'everyone': True},
        {'key': 'pct', 'percent': 250},
        'not even an object',
    ], 'groups': [{'key': 'beta', 'workspaces': [A.upper()]}, {'nokey': 1}]})
    assert set(s.flags) == {'good'}
    assert set(s.broken) == {'bad', 'Bad Key', 'pct', '?'}
    assert s.groups == {'beta': frozenset({A})}
    assert s.groups_of(A) == frozenset({'beta'})
    with pytest.raises(ValueError):
        ff.parse_snapshot(['not', 'an', 'object'])


# ------------------------------------------------------------------ the store: fast, fresh, fail safe

class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def wait_for(cond, seconds=3.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


def test_store_reads_the_copy_and_refreshes_after_the_ttl():
    clock = Clock()
    version = {'n': 0}

    def loader():
        version['n'] += 1
        on = version['n'] >= 2
        return Snapshot(flags={'x': Flag('x', everyone=on)}, loaded_at=clock(), source='database')
    store = FlagStore(loader=loader, ttl=15, first_wait=2, retry=0, clock=clock)
    assert store.state('x', A) == OFF            # first read waited for the first copy
    assert version['n'] == 1
    clock.t += 5
    assert store.state('x', A) == OFF and version['n'] == 1   # fresh: no reload
    clock.t += 11                                  # older than 15 s: served from the copy, reloaded behind
    store.state('x', A)
    assert wait_for(lambda: version['n'] == 2)
    assert wait_for(lambda: store.state('x', A) == ON)


def test_store_fails_safe_without_a_database():
    def broken():
        raise ConnectionError('database down')
    store = FlagStore(loader=broken, ttl=15, first_wait=1, retry=0)
    assert store.state('x', A) == OFF
    assert store.for_workspace(A) == {}
    assert wait_for(lambda: store.failures == 2)
    assert store.loads == 0
    assert 'database down' in store.status()['last_error']


def test_store_keeps_the_last_good_copy_while_the_database_is_down():
    clock = Clock()
    calls = {'n': 0}

    def flaky():
        calls['n'] += 1
        if calls['n'] > 1:
            raise TimeoutError('database timed out')
        return Snapshot(flags={'x': Flag('x', everyone=True)}, loaded_at=clock(), source='database')
    store = FlagStore(loader=flaky, ttl=1, first_wait=2, retry=0, clock=clock)
    assert store.state('x', A) == ON
    clock.t += 30
    for _ in range(5):
        assert store.state('x', A) == ON
    assert wait_for(lambda: store.failures >= 1)
    assert calls['n'] >= 2
    assert store.state('x', A) == ON
    assert store.status()['failures'] >= 1


def test_first_read_waits_only_briefly_for_a_slow_database(monkeypatch):
    from types import SimpleNamespace

    clock = Clock()
    waits = []
    release = threading.Event()

    def slow():
        assert release.wait(30)
        return Snapshot(flags={'x': Flag('x', everyone=True)}, loaded_at=clock(), source='database')

    def expire(seconds):
        waits.append(seconds)
        clock.t += seconds
        return False

    store = FlagStore(loader=slow, ttl=15, first_wait=0.3, retry=0, clock=clock)
    monkeypatch.setattr(ff, 'time', SimpleNamespace(monotonic=clock))
    monkeypatch.setattr(store._first_done, 'wait', expire)
    try:
        assert store.state('x', A) == OFF
        assert waits == pytest.approx([0.3])
        assert store.state('x', A) == OFF
        assert len(waits) == 1
    finally:
        release.set()
    assert wait_for(lambda: store.state('x', A) == ON)
    assert store.loads == 1


def test_reads_are_fast():
    flags = [Flag(f'flag_{i}', percent=i % 100, groups=('beta',)) for i in range(50)]
    s = snap(*flags, groups={'beta': frozenset(ids(200))})
    store = FlagStore(loader=lambda: s, ttl=3600, first_wait=2, retry=0)
    store.state('flag_1', A)
    workspaces = ids(1000)
    n = 50_000
    t0 = time.perf_counter()
    for i in range(n):
        store.state('flag_7', workspaces[i % 1000])
    per_read = (time.perf_counter() - t0) / n
    print(f'\n[flags] one flag read: {per_read * 1e6:.1f} microseconds')
    assert per_read < 200e-6
    t0 = time.perf_counter()
    for w in workspaces[:200]:
        store.for_workspace(w)
    per_all = (time.perf_counter() - t0) / 200
    print(f'[flags] all 50 flags for one workspace: {per_all * 1e3:.2f} ms')
    assert per_all < 0.02


def test_flag_on_never_raises():
    class Weird:
        flags = None

        def groups_of(self, _):
            raise RuntimeError('broken copy')
    store = FlagStore(loader=lambda: Weird(), ttl=15, first_wait=1, retry=0)
    assert store.state('x', A) == OFF            # the loader's answer is not a snapshot: off
    original = ff.store
    try:
        ff.store = FlagStore(loader=lambda: (_ for _ in ()).throw(RuntimeError('no')), first_wait=0.2, retry=0)
        assert ff.flag_on('x', A) is False
        assert ff.flag_state('x', A) == OFF
        assert ff.store.for_workspace(A) == {}
    finally:
        ff.store = original


def test_only_flags_that_are_on_or_coming_soon_are_listed_for_a_workspace():
    s = snap(Flag('mine', workspaces_on=frozenset({A})), Flag('soon', coming_soon=True),
             Flag('hidden_feature'), Flag('everyone_flag', everyone=True))
    store = FlagStore(loader=lambda: s, first_wait=2, retry=0)
    assert store.for_workspace(A) == {'mine': ON, 'soon': COMING_SOON, 'everyone_flag': ON}
    assert store.for_workspace(B) == {'soon': COMING_SOON, 'everyone_flag': ON}


def test_a_switch_that_was_never_read_is_not_called_switched_off(monkeypatch):
    """Seen on 14 Dec: the first read of the switches took longer than its wait, and an Approve was told "switched off" (404)."""
    import pytest
    from routers import brain_v2
    from services.refusals import Refused

    def away():
        raise TimeoutError('database unavailable')
    unread = ff.FlagStore(loader=away, first_wait=0.2)
    monkeypatch.setattr(ff, 'store', unread)
    with pytest.raises(Refused) as no:
        brain_v2._approvals_on('w1')
    assert no.value.status_code == 503 and no.value.code == 'try_again'
    off = ff.parse_snapshot({'flags': [{'key': 'chat_approvals', 'enabled': False}], 'groups': []})
    monkeypatch.setattr(ff, 'store', ff.FlagStore(loader=lambda: off, first_wait=5))
    with pytest.raises(Refused) as no:
        brain_v2._approvals_on('w1')
    assert no.value.status_code == 404
