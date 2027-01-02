"""The background job engine: tests on the real database, the real job
worker process (backend/worker.py) and a fake outside provider that counts every call.

  1 kill mid-job       50 jobs, each with one call outside under its own key; the worker is hard-killed at random
                       moments 10 times. Pass: 50 of 50 finish, each call is with the provider once (0 missing), and a
                       job that was killed ran again under the same key.
  2 fair share         business A queues 1,000 jobs, B and C 5 each. Pass: every job of B and C starts
                       within 60 seconds.
  3 own clock          a schedule with a window of the day, for businesses in three time zones. Pass: it is due in each only
                       inside the window of that business's own clock.
  4 outage, downtime   the fake provider fails every call: the job stops after its attempts and shows
                       "failed" with the reason. A schedule due every minute while the worker is stopped
                       for 10 minutes: the missed job runs once, not 10 times.
"""
from __future__ import annotations

import asyncio
import json
import random
import time
import uuid
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from db.tests.job_worker_fakes import FakeProvider, WorkerProcess


@pytest.fixture(scope='module')
def provider():
    p = FakeProvider()
    yield p
    p.stop()


def _conn(app_stack):
    return psycopg.connect(app_stack.stack.dsn(), autocommit=True)


def queue(conn, ws: str, kind: str, n: int, *, context: dict | None = None, max_attempts: int = 3) -> list[str]:
    ids = [str(uuid.uuid4()) for _ in range(n)]
    with conn.cursor() as cur:
        cur.executemany(
            "insert into public.kalmex_jobs (id, user_id, kind, request, context, max_attempts) "
            "values (%s, %s, %s, %s, %s::jsonb, %s)",
            [(i, ws, kind, f'{kind} test job', json.dumps(context or {}), max_attempts) for i in ids])
    return ids


def statuses(conn, ids) -> dict:
    rows = conn.execute('select status, count(*) from public.kalmex_jobs where id = any(%s::uuid[]) group by 1',
                        (ids,)).fetchall()
    return dict(rows)


def wait_until(check, seconds: float, step: float = 0.5):
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return True
        time.sleep(step)
    return check()


def _quiet_queue(conn):
    """Keep other tests' leftover test jobs from competing for the worker."""
    conn.execute("update public.kalmex_jobs set status = 'cancelled' where kind like 'test:%' and status in ('waiting', 'working')")


# ------------------------------------------------------------------ test 1

def test_1_kill_mid_job_every_job_ends_and_asks_under_its_own_key(app_stack, provider, tmp_path):
    _, ws = app_stack.owner_with_workspace('Kill test business')
    conn = _conn(app_stack)
    _quiet_queue(conn)
    provider.failing = False
    before = (provider.calls, provider.duplicates)
    ids = queue(conn, ws, 'test:outside_call', 50, max_attempts=12,
                context={'before': [0.2, 1.0], 'after': [0.1, 0.6], 'provider_delay': 0.8})
    w = WorkerProcess(log=tmp_path / 'worker.log', KALMEX_FAKE_PROVIDER_URL=provider.url,
                      KALMEX_WORKER_LEASE_SECONDS=2, KALMEX_WORKER_POLL_SECONDS=0.2,
                      KALMEX_JOB_RETRY_SECONDS=0.5, KALMEX_WORKER_CONCURRENCY=4, KALMEX_WORKER_PER_WORKSPACE=4)
    rng = random.Random(20261025)
    moments = []
    w.start()
    t0 = time.time()
    for k in range(10):
        time.sleep(rng.uniform(3.0, 8.0))      # a fresh worker needs about 2 s to start
        done = statuses(conn, ids).get('completed', 0)
        running = conn.execute("select count(*) from public.kalmex_jobs where id = any(%s::uuid[]) "
                               "and status = 'working'", (ids,)).fetchone()[0]
        w.kill()
        moments.append({'kill': k + 1, 'after_seconds': round(time.time() - t0, 1), 'jobs_done_before': done,
                        'jobs_running_when_killed': running})
        w.start()
    finished = wait_until(lambda: statuses(conn, ids).get('completed', 0) == 50, 300)
    w.stop()
    st = statuses(conn, ids)
    attempts = conn.execute('select max(attempt_count), sum(attempt_count), count(*) filter (where attempt_count > 1) '
                            'from public.kalmex_jobs where id = any(%s::uuid[])', (ids,)).fetchone()
    receipts = dict(conn.execute("select id::text, result -> 'receipt' ->> 'key' from public.kalmex_jobs where id = any(%s::uuid[])",
                                 (ids,)).fetchall())
    calls, again = provider.calls - before[0], provider.duplicates - before[1]
    keys = {k for k in provider.effects if k.startswith('test:') and k[5:] in set(ids)}
    report = {
        'jobs': 50, 'kills': w.kills, 'kill_moments': moments, 'jobs_completed': st.get('completed', 0),
        'job_statuses': st, 'calls_with_the_provider': len(keys), 'provider_calls': calls,
        'asked_again_under_the_same_key': again, 'missing_calls': 50 - len(keys),
        'most_attempts_of_one_job': attempts[0], 'attempts_in_all': attempts[1], 'jobs_run_again_after_a_kill': attempts[2],
        'pass': finished and st.get('completed', 0) == 50 and len(keys) == 50 and calls == 50 + again,
    }
    assert w.kills == 10
    assert finished, report
    assert st.get('completed', 0) == 50, report
    assert len(keys) == 50 and calls == 50 + again, report      # 0 missing; what was asked again was asked as the same call
    assert receipts == {i: f'test:{i}' for i in ids}, report     # each job ended with the answer to its own call
    assert attempts[2] > 0, report                               # the kills met running jobs, and they ran again


# ------------------------------------------------------------------ test 2

def test_2_fair_share_small_businesses_start_within_60_seconds(app_stack, provider, tmp_path):
    _, a = app_stack.owner_with_workspace('Busy business A')
    _, b = app_stack.owner_with_workspace('Small business B')
    _, c = app_stack.owner_with_workspace('Small business C')
    conn = _conn(app_stack)
    _quiet_queue(conn)
    a_ids = queue(conn, a, 'test:sleep', 1000, context={'seconds': 0.3})
    time.sleep(0.2)
    b_ids = queue(conn, b, 'test:sleep', 5, context={'seconds': 0.3})
    c_ids = queue(conn, c, 'test:sleep', 5, context={'seconds': 0.3})
    w = WorkerProcess(log=tmp_path / 'worker.log', KALMEX_FAKE_PROVIDER_URL=provider.url,
                      KALMEX_WORKER_LEASE_SECONDS=10, KALMEX_WORKER_POLL_SECONDS=0.2,
                      KALMEX_WORKER_CONCURRENCY=4, KALMEX_WORKER_PER_WORKSPACE=2).start()
    small = b_ids + c_ids
    ok = wait_until(lambda: statuses(conn, small).get('completed', 0) == 10, 120)
    w.stop()
    waits = conn.execute('select user_id, extract(epoch from (claimed_at - created_at)) from public.kalmex_jobs '
                         'where id = any(%s::uuid[])', (small,)).fetchall()
    a_done = statuses(conn, a_ids).get('completed', 0)
    conn.execute("update public.kalmex_jobs set status = 'cancelled' where id = any(%s::uuid[]) and status = 'waiting'",
                 (a_ids,))
    longest = max(float(s) for _, s in waits)
    report = {'a_jobs': 1000, 'b_jobs': 5, 'c_jobs': 5, 'worker_concurrency': 4, 'per_business_limit': 2,
              'b_and_c_completed': statuses(conn, small).get('completed', 0),
              'longest_wait_to_start_seconds_b_c': round(longest, 2),
              'each_wait_seconds': sorted(round(float(s), 2) for _, s in waits),
              'a_jobs_done_meanwhile': a_done,
              'first_come_order_would_wait_seconds': round(1000 * 0.3 / 4, 1),
              'pass': ok and longest <= 60}
    assert ok, report
    assert longest <= 60, report


# ------------------------------------------------------------------ test 3

ZONES = ('Asia/Tokyo', 'America/New_York', 'Asia/Kolkata')


def set_zone(app_stack, person, ws, name):
    """A business's own time zone, set the way the product does: its owner saves it in the workspace
    settings (PUT /workspace/settings); nothing pinned in this process."""
    r = app_stack.call('PUT', '/workspace/settings', person.token, ws, json={'timezone': name})
    assert r.status_code == 200, r.text
    from services import workspace_settings
    workspace_settings.forget(ws)


@pytest.fixture
def job_scope():
    """The worker's view: a named job scope, as the dispatcher and a job read the business's settings."""
    from services.supabase_client import service_scope
    with service_scope('job:test'):
        yield


def test_3_a_window_of_the_day_follows_the_clock_of_each_business(app_stack, job_scope):
    """Tokyo, New York and Kolkata (a half-hour offset), each read from its workspace settings."""
    from services.background import clock
    from services.background.dispatcher import Dispatcher
    from services.background.schedules import Schedule
    from services.tenancy import WorkspaceContext

    async def noop(ws):
        return {}
    for name in ZONES:
        person, ws = app_stack.owner_with_workspace(f'Own clock {name}')
        set_zone(app_stack, person, ws, name)
        assert clock.workspace_timezone(ws) == name
        dispatcher = Dispatcher(schedules=[Schedule('test_window', noop, 'test', window=(3, 24))])
        due = {}
        for hour, minute in ((2, 59), (3, 0), (23, 59)):
            at = datetime(2026, 11, 3, hour, minute, tzinfo=clock.zone(ws)).astimezone(timezone.utc)
            due[hour] = [item['period'] for item in dispatcher.due([WorkspaceContext(ws)], at)]
        assert due == {2: [], 3: ['2026-11-03'], 23: ['2026-11-03']}, (name, due)


# ------------------------------------------------------------------ test 4

def test_4a_failing_provider_stops_after_its_attempts(app_stack, provider, tmp_path):
    _, ws = app_stack.owner_with_workspace('Outage business')
    conn = _conn(app_stack)
    _quiet_queue(conn)
    provider.failing = True
    calls_before = provider.calls
    jid = queue(conn, ws, 'test:outside_call', 1, max_attempts=3, context={'before': [0, 0], 'after': [0, 0]})[0]
    w = WorkerProcess(log=tmp_path / 'worker.log', KALMEX_FAKE_PROVIDER_URL=provider.url,
                      KALMEX_WORKER_LEASE_SECONDS=5, KALMEX_WORKER_POLL_SECONDS=0.2,
                      KALMEX_JOB_RETRY_SECONDS=0.5).start()
    ok = wait_until(lambda: statuses(conn, [jid]).get('failed') == 1, 90)
    w.stop()
    provider.failing = False
    status, reason, attempts = conn.execute('select status, failure_reason, attempt_count from public.kalmex_jobs '
                                            'where id = %s', (jid,)).fetchone()
    calls = provider.calls - calls_before
    report = {'provider': 'fails every call (503)', 'max_attempts': 3, 'status': status, 'reason': reason,
              'attempts': attempts, 'provider_calls': calls,
              'pass': ok and status == 'failed' and attempts == 3 and calls == 3 and 'fake provider' in reason}
    assert ok and status == 'failed', report
    assert attempts == 3 and calls == 3, report
    assert 'fake provider answered 503' in reason, report


def test_4b_downtime_runs_a_missed_schedule_once(app_stack, provider, tmp_path):
    from services.background.dispatcher import Dispatcher
    from services.background.schedules import Schedule
    from services.supabase_client import service_scope
    _, ws = app_stack.owner_with_workspace('Downtime business')
    conn = _conn(app_stack)
    _quiet_queue(conn)

    async def only_here(ids):
        return {ws}
    every_minute = Schedule('test_every_minute', lambda w: None, 'due every minute', every=60, pending=only_here)
    t0 = datetime.now(timezone.utc).replace(second=5, microsecond=0)
    runs_before = len([r for r in provider.runs if r['workspace'] == ws])

    async def ticks(dispatcher, moments):
        out = []
        with service_scope('job:test'):
            for m in moments:
                out.append(await dispatcher.tick(m))
        return out

    # case 1: the whole worker (dispatcher included) is down for 10 minutes: one tick before, one after
    d = Dispatcher(schedules=[every_minute])
    first = asyncio.run(ticks(d, [t0]))
    w = WorkerProcess('--worker-id', 'downtime-1', log=tmp_path / 'worker.log', KALMEX_FAKE_PROVIDER_URL=provider.url,
                      KALMEX_WORKER_POLL_SECONDS=0.2).start()
    wait_until(lambda: len([r for r in provider.runs if r['workspace'] == ws]) - runs_before >= 1, 60)
    w.stop()
    runs_after_first = len([r for r in provider.runs if r['workspace'] == ws]) - runs_before
    d2 = Dispatcher(schedules=[every_minute])            # a restarted process remembers nothing
    back = asyncio.run(ticks(d2, [t0 + timedelta(minutes=10)]))
    w.start()
    time.sleep(1)
    wait_until(lambda: conn.execute("select count(*) from public.kalmex_jobs where user_id = %s and "
                                    "schedule_key = 'test_every_minute' and status in ('waiting', 'working')",
                                    (ws,)).fetchone()[0] == 0, 60)
    time.sleep(1.5)
    w.stop()
    runs_case_1 = len([r for r in provider.runs if r['workspace'] == ws]) - runs_before - runs_after_first

    # case 2: the dispatcher keeps ticking every minute for 10 minutes while the worker is stopped
    runs_before_2 = len([r for r in provider.runs if r['workspace'] == ws])
    t1 = t0 + timedelta(minutes=20)
    d3 = Dispatcher(schedules=[every_minute])
    queued = asyncio.run(ticks(d3, [t1 + timedelta(minutes=k) for k in range(11)]))
    waiting = conn.execute("select count(*) from public.kalmex_jobs where user_id = %s and "
                           "schedule_key = 'test_every_minute' and status = 'waiting'", (ws,)).fetchone()[0]
    superseded = conn.execute("select count(*) from public.kalmex_jobs where user_id = %s and schedule_key = "
                              "'test_every_minute' and failure_reason like 'superseded%%'", (ws,)).fetchone()[0]
    w.start()
    wait_until(lambda: len([r for r in provider.runs if r['workspace'] == ws]) - runs_before_2 >= 1, 60)
    time.sleep(2)
    w.stop()
    runs_case_2 = len([r for r in provider.runs if r['workspace'] == ws]) - runs_before_2
    report = {'schedule': 'due every minute', 'downtime_minutes': 10,
              'case_1_worker_and_dispatcher_down': {'runs_before': runs_after_first,
                                                    'runs_after_the_downtime': runs_case_1,
                                                    'ticks': first + back},
              'case_2_dispatcher_ticking_worker_down': {'periods_due': 11, 'queued': sum(q['queued'] for q in queued),
                                                        'superseded': superseded,
                                                        'waiting_when_the_worker_came_back': waiting,
                                                        'runs_after_the_downtime': runs_case_2},
              'pass': runs_case_1 == 1 and runs_case_2 == 1 and waiting == 1}
    assert runs_after_first == 1 and runs_case_1 == 1, report
    assert waiting == 1 and runs_case_2 == 1, report


# ------------------------------------------------------------------ every schedule, once, on the real worker

CODE_ERRORS = ('TypeError', 'AttributeError', 'NameError', 'KeyError', 'ImportError', 'ModuleNotFoundError',
               'ValueError', 'IndexError', 'UnboundLocalError', 'SyntaxError', 'WorkspaceMismatch')


def test_every_schedule_runs_once_on_the_real_worker(app_stack, tmp_path):
    """Each enabled schedule of services/background/schedules.py, queued once for one business (no
    connection set up and no provider keys here), runs on the real worker process with the built-in kinds
    and ends completed, or failed for a missing provider: never a code error."""
    from services.background import clock
    from services.background.dispatcher import Dispatcher
    from services.supabase_client import service_client, service_scope
    _, ws = app_stack.owner_with_workspace('Every schedule')
    conn = _conn(app_stack)
    _quiet_queue(conn)
    try:
        items = []
        start = datetime.now(timezone.utc).replace(minute=30, second=0, microsecond=0)
        for s in Dispatcher().schedules:
            period = next((p for p in (s.period(ws, start + timedelta(hours=h)) for h in range(0, 24 * 7)) if p), None)
            assert period, f'{s.key} is never due in a week'
            items.append({'user_id': ws, 'schedule': s.key, 'period': period, 'kind': 'schedule:' + s.key,
                          'request': s.what, 'max_attempts': 1, 'context': {'schedule': s.key, 'period': period}})
        with service_scope('job:test'):
            service_client().rpc('enqueue_kalmex_scheduled_jobs', {'p_items': items}).execute()
        w = WorkerProcess(log=tmp_path / 'worker.log', KALMEX_WORKER_POLL_SECONDS=0.2)
        w.args = ['--no-dispatch', '--no-platform']
        w.start()
        wait_until(lambda: conn.execute("select count(*) from public.kalmex_jobs where user_id = %s and schedule_key "
                                        "is not null and status in ('waiting', 'working')", (ws,)).fetchone()[0] == 0, 180)
        w.stop()
        rows = conn.execute("select schedule_key, status, failure_reason from public.kalmex_jobs where user_id = %s "
                            "and schedule_key is not null order by 1", (ws,)).fetchall()
    finally:
        pass
    ran = {k: {'status': st, 'reason': (r or '')[:200]} for k, st, r in rows}
    code_errors = {k: v for k, v in ran.items() if any(e in v['reason'] for e in CODE_ERRORS)}
    unfinished = {k: v for k, v in ran.items() if v['status'] not in ('completed', 'failed')}
    assert len(ran) == len(items), ran
    assert not unfinished, unfinished
    assert not code_errors, code_errors
