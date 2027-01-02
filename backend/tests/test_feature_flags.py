"""The switches of an installation: what is on, speed and failing safe."""
import threading
import time
import uuid

import pytest

from services import feature_flags as ff
from services.feature_flags import OFF, ON, SWITCHES, Flag, FlagStore, Snapshot, evaluate

A = str(uuid.UUID(int=1))


def snap(*flags, **more):
    return Snapshot(**{'flags': {f.key: f for f in flags}, 'loaded_at': time.monotonic(), 'listed': True, **more})


# ------------------------------------------------------------------ what is on

def test_a_switch_is_on_when_its_row_says_so_for_everyone():
    assert evaluate(snap(Flag('x', everyone=True)), 'x', A) == ON
    assert evaluate(snap(Flag('x')), 'x', A) == OFF
    assert evaluate(snap(Flag('x', everyone=True, enabled=False)), 'x', A) == OFF
    assert evaluate(snap(), 'x', A) == OFF
    assert evaluate(snap(Flag('x', everyone=True)), 'x', '') == evaluate(snap(Flag('x', everyone=True)), 'x', None) == OFF


@pytest.mark.parametrize('key', sorted(ff.ON_WITHOUT_A_ROW))
def test_what_the_chat_relies_on_is_only_switched_off_by_a_row_that_was_read(key):
    assert evaluate(snap(), key, A) == ON and evaluate(snap(Flag(key)), key, A) == ON
    assert evaluate(snap(Flag(key, enabled=False, everyone=True)), key, A) == OFF
    assert evaluate(snap(listed=False), key, A) == OFF, 'the list was not read'
    assert evaluate(snap(broken=(key,)), key, A) == OFF and evaluate(snap(broken=('?',)), key, A) == OFF
    assert evaluate(snap(broken=('another',)), key, A) == ON


def test_every_switch_the_program_asks_for_is_in_the_list_and_the_list_has_no_other():
    """SWITCHES is the list a person reads in docs/self-host/SETTINGS.md."""
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    code = {p: p.read_text(encoding='utf-8') for p in sorted((root / 'backend').rglob('*.py')) if 'tests' not in p.parts and p.name != 'feature_flags.py'}
    page = [p.read_text(encoding='utf-8') for p in (root / 'frontend/src').rglob('*.jsx')]
    sql = [p.read_text(encoding='utf-8') for p in sorted((root / 'supabase/baseline').glob('*.sql'))[-1:]]
    asked = {key for text in [*code.values(), *page, *sql] for key in re.findall(r"(?:flag_on|useFlag)\(\s*'(\w+)'", text)}
    from services.connectors import flow
    assert asked | {flow.FLAG} == set(SWITCHES)


# ------------------------------------------------------------------ reading stored rows

def test_a_broken_row_stays_off_and_the_others_work():
    s = ff.parse_snapshot({'flags': [{'key': 'good', 'enabled': True, 'everyone': True}, {'key': 'bad', 'enabled': 'yes', 'everyone': True},
                                     {'key': 'Bad Key', 'everyone': True}, 'not even an object']})
    assert set(s.flags) == {'good'} and set(s.broken) == {'bad', 'Bad Key', '?'} and s.listed
    assert not ff.parse_snapshot({'flags': None}).listed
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
        return Snapshot(flags={'x': Flag('x', everyone=on)}, loaded_at=clock())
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
    tried = []

    def broken():
        tried.append(1)
        raise ConnectionError('database down')
    store = FlagStore(loader=broken, ttl=15, first_wait=1, retry=0)
    assert store.state('x', A) == OFF
    assert store.for_workspace(A) == {}
    assert wait_for(lambda: len(tried) == 2)
    assert wait_for(lambda: 'database down' in store.last_error)


def test_store_keeps_the_last_good_copy_while_the_database_is_down():
    clock = Clock()
    calls = {'n': 0}

    def flaky():
        calls['n'] += 1
        if calls['n'] > 1:
            raise TimeoutError('database timed out')
        return Snapshot(flags={'x': Flag('x', everyone=True)}, loaded_at=clock())
    store = FlagStore(loader=flaky, ttl=1, first_wait=2, retry=0, clock=clock)
    assert store.state('x', A) == ON
    clock.t += 30
    for _ in range(5):
        assert store.state('x', A) == ON
    assert wait_for(lambda: 'timed out' in store.last_error)
    assert calls['n'] >= 2
    assert store.state('x', A) == ON


def test_first_read_waits_only_briefly_for_a_slow_database(monkeypatch):
    from types import SimpleNamespace

    clock = Clock()
    waits = []
    release = threading.Event()

    loads = []

    def slow():
        assert release.wait(30)
        loads.append(1)
        return Snapshot(flags={'x': Flag('x', everyone=True)}, loaded_at=clock())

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
    assert loads == [1]


def test_reads_are_fast():
    s = snap(*(Flag(f'flag_{i}', everyone=True) for i in range(50)))
    store = FlagStore(loader=lambda: s, ttl=3600, first_wait=2, retry=0)
    store.state('flag_1', A)
    n = 50_000
    t0 = time.perf_counter()
    for _ in range(n):
        store.state('flag_7', A)
    assert (time.perf_counter() - t0) / n < 200e-6


def test_a_loader_that_answers_nonsense_leaves_everything_off(monkeypatch):
    store = FlagStore(loader=lambda: 'not a snapshot', ttl=15, first_wait=1, retry=0)
    monkeypatch.setattr(ff, 'store', store)
    assert ff.flag_on('x', A) is False and store.for_workspace(A) == {}


def test_only_switches_that_are_on_are_listed():
    store = FlagStore(loader=lambda: snap(Flag('soft_delete', everyone=True), Flag('hidden'), Flag('agent_web_search', enabled=False)),
                      first_wait=2, retry=0)
    assert store.for_workspace(A) == {'agent_page_reading': ON, 'soft_delete': ON}
