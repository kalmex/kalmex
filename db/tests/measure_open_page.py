"""What an open page costs while nothing happens. Run each case alone on a fresh app_stack with pytest -s.
For the baseline copy this file into a checkout of the version to compare with. The log sink counts
rows offered to storage so logging cannot change the database counters."""
import asyncio
import logging
import time

from db.tests import chat_fakes
from db.tests.live_lines import Line, db, settings_note


def test_idle_sample(app_stack, monkeypatch):
    from services.background import worker, schedules
    from services.live import watch, channel
    from services import logs, log_store
    from services.supabase_client import service_scope
    s = app_stack
    people = [s.owner_with_workspace(f'Idle {i}') for i in range(186)]
    print('SEEDED', flush=True)
    monkeypatch.setattr(worker, 'HANDLERS', {'schedule:recovery_expiry': schedules.run_scheduled})
    w = worker.Worker()
    rows = []
    store = log_store.EuLogStore(writer=rows.extend, cleaner=lambda days: None)
    root = logging.getLogger()
    root.addHandler(store)

    async def batch():
        snap = await w.tick(beat=True, maintain=True, dispatch=True, claim=True)
        with service_scope('job:dispatcher'):
            result = await w.dispatcher.tick(inputs=snap['dispatch'])
        print('BATCH', result, w.beat_every, flush=True)
        for _ in range(result['queued']):
            await w.execute(await w.claim())
        assert w.stats['completed'] == result['queued']

    def counts():
        time.sleep(2)
        with db(s) as c:
            return dict(c.execute("select relname,n_tup_ins+n_tup_upd+n_tup_del from pg_stat_user_tables").fetchall())

    def delta(old):
        return {k: v - old.get(k, 0) for k, v in counts().items() if v != old.get(k, 0)}

    server = chat_fakes.serve(s.main.app)
    opened = []
    try:
        before = counts()
        asyncio.run(batch())
        store.flush_now()
        print('WRITES', delta(before), 'logs', len(rows), flush=True)
        rows.clear()
        logs.RequestIdMiddleware._line({'type': 'http', 'method': 'GET', 'path': '/health'}, 'test', 200, 0)
        store.flush_now()
        print('HEALTH', len(rows), flush=True)
        before = counts()
        start = watch.status()['reads']
        for i in range(200):
            opened.append(Line(server.url, *people[i % 186]))
        for line in opened:
            line.ready(60)
        assert len(watch.lines()) == 200
        print('OPEN', channel.WINDOW, delta(before), flush=True)
        before = counts()
        time.sleep(62)
        print('QUIET', delta(before), watch.status()['reads'] - start, len(watch.lines()), flush=True)
        if channel.WINDOW > 70:
            assert len(watch.lines()) == 200
            began = time.monotonic()
            settings_note(s, people[0][1], True)
            assert opened[0].wait_for(lambda line: line.notes(), 2)
            print('WAKE', time.monotonic() - began, flush=True)
    finally:
        for line in opened:
            line.close()
        server.stop()
        root.removeHandler(store)
        store.close()


def test_idle_day(app_stack, monkeypatch):
    """Compress 24h into steady five-second ticks. Keep actual SQL, dispatch and job execution."""
    from collections import Counter
    from datetime import datetime, timezone
    from types import SimpleNamespace
    import httpx
    from services.background import worker, schedules
    from services import workspace_settings, log_store, logs
    from services.supabase_client import service_scope

    s = app_stack
    for i in range(186):
        s.owner_with_workspace(f'Idle {i}')
    monkeypatch.setattr(worker, 'HANDLERS', {'schedule:recovery_expiry': schedules.run_scheduled})
    w = worker.Worker()
    calls = Counter()
    original = httpx.Client.send

    def count(client, request, *args, **kwargs):
        calls[request.method + ' ' + request.url.path.split('/')[-1]] += 1
        return original(client, request, *args, **kwargs)

    monkeypatch.setattr(httpx.Client, 'send', count)
    rows = []
    store = log_store.EuLogStore(writer=rows.extend, cleaner=lambda days: None)
    root = logging.getLogger()
    monkeypatch.setattr(root, 'handlers', [store])
    clock = SimpleNamespace(monotonic=lambda: clock.now, now=time.monotonic() + 100)
    monkeypatch.setattr(workspace_settings, 'time', clock)

    async def day(c):
        base = clock.now
        for sec in range(0, 86400, 5):
            clock.now = base + sec
            beat = sec % w.beat_every == 0
            dispatch = sec % 20 == 0
            if sec % 10 == 0:
                logs.RequestIdMiddleware._line({'type': 'http', 'method': 'GET', 'path': '/health'}, 'test', 200, 0)
            snap = c.execute("select public.kalmex_worker_tick('idle',%s,2,true,%s,'','',%s,0,%s)",
                             (list(worker.HANDLERS), w.stale if sec % 30 == 0 else None,
                              w.started_at if beat else None, w.dispatcher.names() if dispatch else None)).fetchone()[0]
            assert not snap['job']
            if dispatch:
                with service_scope('job:dispatcher'):
                    result = await w.dispatcher.tick(datetime.fromtimestamp(sec, timezone.utc), inputs=snap['dispatch'])
                for _ in range(result['queued']):
                    await w.execute(await w.claim())
            if sec % 3600 == 0:
                print('HOUR', sec // 3600, w.stats, flush=True)

    try:
        with db(s) as c:
            asyncio.run(day(c))
            store.flush_now()
            time.sleep(2)
            c.execute('select pg_stat_force_next_flush()')
            print('DAY', calls, Counter(r['logger'] for r in rows), c.execute(
                "select relname,n_tup_ins,n_tup_upd,n_tup_del from pg_stat_user_tables "
                "where relname in ('worker_heartbeats','kalmex_jobs')").fetchall(), flush=True)
            assert not w.stats['failed']
    finally:
        store.close()
