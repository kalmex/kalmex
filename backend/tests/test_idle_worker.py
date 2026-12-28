"""S18.345: the idle clock must never own a job's clock."""
import asyncio
from types import SimpleNamespace

import pytest

from services.background import worker
from services.background.backoff import Backoff


def runner(monkeypatch, **kw):
    monkeypatch.setattr(worker, 'HANDLERS', {'test': (None, False)})
    return worker.Worker(dispatch=False, platform=False, **kw)


@pytest.mark.parametrize('inline, expected', [(False, [2, 4, 5, 5]), (True, [2, 4, 8, 16])])
def test_empty_looks_slow_then_a_claim_resets_the_clock(monkeypatch, inline, expected):
    w = runner(monkeypatch, inline=inline)
    w.beat_every = 1000
    w.lease = 1000
    now, waits = [0.0], []
    monkeypatch.setattr(worker, 'time', SimpleNamespace(monotonic=lambda: now[0]))
    stop = asyncio.Event()

    async def wait(observed, timeout):
        waits.append(timeout)
        now[0] += timeout
        if len(waits) == 5:
            stop.set()

    async def tick(**due):
        assert due['claim']
        return {'job': {'id': 'saved'} if len(waits) == 4 else None}

    async def empty():
        return None

    async def run(job):
        await stop.wait()

    monkeypatch.setattr(worker.jobs, 'wait', wait)
    w.tick, w.claim, w.execute = tick, empty, run
    asyncio.run(w.run(stop))
    assert waits == expected + [2]
    assert w.stats['claimed'] == 1


def test_a_save_during_the_empty_read_wakes_both_workers_and_stop_interrupts_sleep(monkeypatch):
    async def main():
        stop = asyncio.Event()
        workers = [runner(monkeypatch, inline=True) for _ in range(2)]
        calls = [0, 0]
        both = asyncio.Event()
        ready = asyncio.Event()
        original = worker.jobs.wait

        async def wait(observed, timeout):
            await original(observed, 3600)         # no timer can stand in for the wake: a lost save never gets here
        monkeypatch.setattr(worker.jobs, 'wait', wait)

        async def tick(i, **due):
            calls[i] += 1
            if min(calls) == 1 and not both.is_set():
                both.set()
                worker.jobs.notify()
            if min(calls) >= 2:
                ready.set()
            await both.wait()
            return {'job': None}

        async def empty(i):
            await tick(i)

        for i, w in enumerate(workers):
            w.tick = lambda i=i, **kw: tick(i, **kw)
            w.claim = lambda i=i: empty(i)
        tasks = [asyncio.create_task(w.run(stop)) for w in workers]
        await asyncio.wait_for(ready.wait(), 60)   # the limits only end a hung test
        stop.set()
        await asyncio.wait_for(asyncio.gather(*tasks), 60)
        assert not worker.jobs._waiters
    asyncio.run(main())


def test_lease_renewal_is_at_one_third_even_while_idle(monkeypatch):
    w = runner(monkeypatch, lease=6, inline=True)
    waits = []

    async def sleep(seconds):
        waits.append(seconds)

    async def heartbeat(job_id, owner):
        assert owner == w.worker_id and job_id == 'j'
        raise LookupError('taken over')

    async def main():
        work = asyncio.get_running_loop().create_future()
        await w._renew({'id': 'j'}, work)
        assert work.cancelled()

    monkeypatch.setattr(worker, 'asyncio', SimpleNamespace(sleep=sleep))
    monkeypatch.setattr(worker.durable_jobs, 'heartbeat', heartbeat)
    asyncio.run(main())
    assert waits == [2]


def test_outage_has_jitter_a_ceiling_and_a_reset(monkeypatch):
    retry = Backoff()
    monkeypatch.setattr('random.uniform', lambda a, b: b)
    assert [retry.failed(2) for _ in range(7)] == [4, 8, 16, 32, 55, 55, 55]
    retry.reset()
    monkeypatch.setattr('random.uniform', lambda a, b: a)
    assert retry.failed(2) == 3.2


def test_save_in_first_second_of_longest_sleep_starts_without_poll(monkeypatch):
    async def main():
        w = runner(monkeypatch, inline=True)
        stop, sleeping, started = asyncio.Event(), asyncio.Event(), asyncio.Event()
        original = worker.jobs.wait
        saved = []
        now = [0.0]
        monkeypatch.setattr(worker, 'time', SimpleNamespace(monotonic=lambda: now[0]))
        # Advance empty timer ticks up to a full idle interval. Use a real wait
        # for the enqueue so replacing the wake with a timeout breaks this test.
        w.beat_every = 30

        async def wait(observed, timeout):
            if timeout == 30:
                sleeping.set()
                await original(observed, 3600)     # only the save can end this sleep
            else:
                now[0] += timeout

        async def tick(**due):
            return {'job': saved.pop() if saved and due['claim'] else None}

        async def execute(job):
            started.set()

        async def empty():
            return None

        w.tick, w.execute, w.claim = tick, execute, empty
        monkeypatch.setattr(worker.jobs, 'wait', wait)
        task = asyncio.create_task(w.run(stop))
        await asyncio.wait_for(sleeping.wait(), 60)
        await asyncio.sleep(0.05)
        saved.append({'id': 'new'})
        worker.jobs.notify()
        await asyncio.wait_for(started.wait(), 60)
        stop.set()
        await task
        assert w.stats['claimed'] == 1
    asyncio.run(main())


def test_background_failure_does_not_multiply_retention_calls(monkeypatch):
    import httpx
    from services.background import housekeeping
    calls = []

    async def prune():
        calls.append('prune')

    async def expire():
        calls.append('expire')
        if calls.count('expire') == 1:
            raise httpx.ReadTimeout('away')

    async def purge():
        calls.append('purge')

    monkeypatch.setattr(housekeeping, 'TASKS', {
        'scheduled_jobs': prune, 'usage_reservations': expire, 'live_notes': purge})
    last = {}
    with pytest.raises(httpx.ReadTimeout):
        asyncio.run(housekeeping.run_once(last_prune=last))
    asyncio.run(housekeeping.run_once(last_prune=last))
    assert calls == ['prune', 'expire', 'expire', 'purge']


def test_while_a_person_waits_separate_worker_stays_at_two_seconds(monkeypatch):
    w = runner(monkeypatch)
    now, waits = [0.0], []
    monkeypatch.setattr(worker, 'time', SimpleNamespace(monotonic=lambda: now[0]))
    stop = asyncio.Event()

    async def wait(observed, timeout):
        waits.append(timeout)
        now[0] += timeout
        if len(waits) == 60:
            stop.set()

    async def tick(**due):
        assert due['claim']
        return {'job': None, 'active': True}

    monkeypatch.setattr(worker.jobs, 'wait', wait)
    w.tick = tick
    asyncio.run(w.run(stop))
    assert waits == [2] * 60


def test_late_or_missed_ticks_rejoin_the_original_deadlines():
    start = 101.0
    # A delayed heartbeat and a dispatcher tick must still coincide at 20 s.
    assert worker._advance(start + 10, 10, start + 13.8) == start + 20
    # Even a long outage skips missed slots rather than replaying them.
    assert {worker._advance(start + period, period, start + 659)
            for period in (10, 20, 30)} == {start + 660}
