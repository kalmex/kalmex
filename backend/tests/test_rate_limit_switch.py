"""The limits of requests per minute: over one the request is refused, KALMEX_RATE_LIMITS=0 switches them off, and the count
never holds up the server."""
import asyncio
import threading
from types import SimpleNamespace

from services import rate_limits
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


def test_a_request_over_the_limit_is_refused_and_the_setting_switches_the_limits_off(monkeypatch):
    who = SimpleNamespace(workspace_id='11111111-2222-4333-8444-555555555555', access_token='t')
    monkeypatch.setenv('KALMEX_RATE_LIMITS', '1')
    monkeypatch.setattr(supabase_client, 'RequestAccess', Counter(business=3))
    assert not run(who).limited
    counter = Counter(business=10_000)
    monkeypatch.setattr(supabase_client, 'RequestAccess', counter)
    over = run(who)
    assert over.limited and over.scope == 'business' and over.retry_after == 17 and counter.calls == 1
    monkeypatch.setenv('KALMEX_RATE_BUSINESS_RPM', '20000')
    assert not run(who).limited
    monkeypatch.setenv('KALMEX_RATE_LIMITS', '0')
    monkeypatch.setenv('KALMEX_RATE_BUSINESS_RPM', '1')
    assert not run(who).limited and counter.calls == 2, 'switched off: not even counted'


def test_the_count_does_not_block_the_event_loop(monkeypatch):
    monkeypatch.setenv('KALMEX_RATE_LIMITS', '1')
    started, release, threads = threading.Event(), threading.Event(), []

    def hit(token, workspace):
        assert (token, workspace) == ('fixture-token', 'fixture-workspace')
        threads.append(threading.get_ident())
        started.set()
        assert release.wait(5), 'the event loop was blocked by the count'
        return {'business': 10000, 'person': 1, 'resets_in': 17}

    monkeypatch.setattr(rate_limits, '_hit', hit)

    async def exercise():
        task = asyncio.create_task(rate_limits.check(SimpleNamespace(workspace_id='fixture-workspace', access_token='fixture-token')))
        async with asyncio.timeout(5):
            while not started.is_set():
                await asyncio.sleep(0.01)
        release.set()
        return await task

    verdict = asyncio.run(exercise())
    assert verdict.limited and verdict.retry_after == 17 and threads != [threading.get_ident()]
