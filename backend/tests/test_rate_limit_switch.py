"""Feature 12.1 with S05's flags: `rate_limits_off` is a kill switch for the rate limits. On for a business:
its requests are never refused (still counted). Off, missing or unreadable: the limits hold. The flag is read
only for a request that would be refused, so ordinary requests never make the flags refresh."""
import asyncio
import threading
from types import SimpleNamespace

from services import feature_flags, rate_limits
from services import supabase_client


class Counter:
    def __init__(self, business):
        self.calls, self.business = 0, business

    def __call__(self, token, workspace, purpose):
        me = self

        class Rpc:
            def execute(self):
                me.calls += 1
                return SimpleNamespace(data={'business': me.business, 'person': 1, 'resets_in': 17})

        return SimpleNamespace(client=lambda: SimpleNamespace(rpc=lambda name, args: Rpc()))


def run(who):
    return asyncio.run(rate_limits.check(who))


def test_the_kill_switch_skips_the_count_and_a_missing_flag_keeps_the_limits(monkeypatch):
    who = SimpleNamespace(workspace_id='11111111-2222-4333-8444-555555555555', access_token='t')
    counter = Counter(business=10_000)
    monkeypatch.setattr(supabase_client, 'RequestAccess', counter)
    monkeypatch.setenv('KALMEX_RATE_LIMITS', '1')

    seen = []
    monkeypatch.setattr(feature_flags, 'flag_on', lambda key, ws: seen.append(key) or False)
    over = run(who)
    assert over.limited and over.scope == 'business' and over.retry_after == 17 and counter.calls == 1
    under = Counter(business=3)
    monkeypatch.setattr(supabase_client, 'RequestAccess', under)
    assert not run(who).limited and seen == ['rate_limits_off'], 'the flag was read for a request under the limit'
    monkeypatch.setattr(supabase_client, 'RequestAccess', counter)

    seen = []
    monkeypatch.setattr(feature_flags, 'flag_on', lambda key, ws: seen.append((key, ws)) or True)
    switched = run(who)
    assert not switched.limited and counter.calls == 2, 'refused although the switch is on'
    assert seen == [('rate_limits_off', who.workspace_id)]

    # the real flags with a database that cannot be read: every flag is off, so the limits hold
    def away():
        raise RuntimeError('flag tables away')
    monkeypatch.undo()
    monkeypatch.setattr(supabase_client, 'RequestAccess', counter)
    monkeypatch.setenv('KALMEX_RATE_LIMITS', '1')
    monkeypatch.setenv('KALMEX_FLAGS_FIRST_WAIT', '0.5')
    saved = feature_flags.store._loader
    feature_flags.store.reset(loader=away)
    try:
        held = run(who)
    finally:
        feature_flags.store.reset(loader=saved)
    assert held.limited and counter.calls == 3, held


def test_count_and_flag_do_not_block_the_event_loop(monkeypatch):
    """Flood refusals retain database counting and live flags off the event loop."""
    monkeypatch.setenv('KALMEX_RATE_LIMITS', '1')
    owner_thread = threading.get_ident()
    threads = []
    count = 0
    flag_started = threading.Event()
    release_flag = threading.Event()

    def hit(token, workspace):
        nonlocal count
        assert (token, workspace) == ('fixture-token', 'fixture-workspace')
        count += 1
        threads.append(threading.get_ident())
        return {'business': 10000, 'person': 1, 'resets_in': 17}

    def flag(workspace):
        assert workspace == 'fixture-workspace'
        threads.append(threading.get_ident())
        flag_started.set()
        assert release_flag.wait(5), 'the event loop was blocked by the flag read'
        return False

    monkeypatch.setattr(rate_limits, '_hit', hit)
    monkeypatch.setattr(rate_limits, '_switched_off', flag)

    async def exercise():
        task = asyncio.create_task(rate_limits.check(SimpleNamespace(
            workspace_id='fixture-workspace', access_token='fixture-token')))
        try:
            async with asyncio.timeout(5):
                while not flag_started.is_set():
                    await asyncio.sleep(0.01)
            release_flag.set()
            verdict = await task
            assert verdict.limited and verdict.retry_after == 17
        finally:
            release_flag.set()
            await task

    asyncio.run(exercise())
    assert count == 1 and len(threads) == 2
    assert all(thread != owner_thread for thread in threads)
