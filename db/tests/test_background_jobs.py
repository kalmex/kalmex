"""Feature 1.4, the background job engine: go/no-go tests 1 to 4 on the real database, the real job
worker process (backend/worker.py) and a fake outside provider that counts every call.

  1 kill mid-job       50 jobs, each with one outside action; the worker is hard-killed at random moments
                       10 times. Pass: 50 of 50 finish, exactly 50 actions (0 repeats, 0 missing).
  2 fair share         business A queues 1,000 jobs, B and C 5 each. Pass: every job of B and C starts
                       within 60 seconds.
  3 quiet hours        outbound messages made inside quiet hours for businesses in two time zones (a
                       simulated day, minute by minute, on the real database). Pass: 0 sent during quiet
                       hours; each held message goes out within 5 minutes after they end. Schedules that
                       send are not queued during quiet hours.
  4 outage, downtime   the fake provider fails every call: the job stops after its attempts and shows
                       "failed" with the reason. A schedule due every minute while the worker is stopped
                       for 10 minutes: the missed job runs once, not 10 times.

Reports: docs/evidence/s11/test-1.4-*.json (with KALMEX_EVIDENCE_DIR).
"""
from __future__ import annotations

import asyncio
import json
import random
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg
import pytest

from db.tests.s11_evidence import write
from db.tests.s11_fakes import FakeProvider, WorkerProcess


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

def test_1_kill_mid_job_repeats_no_outside_action(app_stack, provider, tmp_path):
    _, ws = app_stack.owner_with_workspace('Kill test business')
    conn = _conn(app_stack)
    _quiet_queue(conn)
    provider.failing = False
    before = (provider.calls, len(provider.effects), provider.duplicates)
    ids = queue(conn, ws, 'test:outside_action', 50, max_attempts=12,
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
        inflight = conn.execute("select count(*) from public.kalmex_job_actions where job_id = any(%s::uuid[]) "
                                "and status = 'started'", (ids,)).fetchone()[0]
        running = conn.execute("select count(*) from public.kalmex_jobs where id = any(%s::uuid[]) "
                               "and status = 'working'", (ids,)).fetchone()[0]
        w.kill()
        moments.append({'kill': k + 1, 'after_seconds': round(time.time() - t0, 1), 'jobs_done_before': done,
                        'jobs_running_when_killed': running, 'actions_in_flight_when_killed': inflight})
        w.start()
    finished = wait_until(lambda: statuses(conn, ids).get('completed', 0) == 50, 300)
    w.stop()
    st = statuses(conn, ids)
    actions = dict(conn.execute("select status, count(*) from public.kalmex_job_actions where job_id = any(%s::uuid[]) "
                                "group by 1", (ids,)).fetchall())
    attempts = conn.execute('select max(attempt_count), sum(attempt_count) from public.kalmex_jobs '
                            'where id = any(%s::uuid[])', (ids,)).fetchone()
    resumed = conn.execute("select count(*) from public.kalmex_job_actions where job_id = any(%s::uuid[]) "
                           "and attempts > 1", (ids,)).fetchone()[0]
    reconciled = conn.execute("select count(*) from public.kalmex_job_actions where job_id = any(%s::uuid[]) "
                              "and receipt ? 'reconciled'", (ids,)).fetchone()[0]
    calls = provider.calls - before[0]
    effects = len(provider.effects) - before[1]
    duplicates = provider.duplicates - before[2]
    keys = {k for k in provider.effects if k.startswith('test:') and k[5:] in set(ids)}
    report = {
        'jobs': 50, 'kills': w.kills, 'kill_moments': moments, 'jobs_completed': st.get('completed', 0),
        'job_statuses': st, 'outside_actions_done': len(keys), 'provider_calls': calls,
        'provider_effects': effects, 'repeated_actions': duplicates, 'missing_actions': 50 - len(keys),
        'action_records': actions, 'actions_resumed_after_a_kill': resumed,
        'actions_found_at_the_provider_not_repeated': reconciled,
        'most_attempts_of_one_job': attempts[0], 'attempts_in_all': attempts[1],
        'pass': finished and st.get('completed', 0) == 50 and len(keys) == 50 and duplicates == 0 and calls == 50,
    }
    write('test-1.4-1-kill-mid-job.json', report)
    assert w.kills == 10
    assert finished, report
    assert st.get('completed', 0) == 50, report
    assert len(keys) == 50 and duplicates == 0, report     # 0 missing, 0 repeated
    assert calls == 50, report                              # not even a repeated call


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
    write('test-1.4-2-fair-share.json', report)
    assert ok, report
    assert longest <= 60, report


# ------------------------------------------------------------------ test 3

ZONES = ('Asia/Tokyo', 'America/New_York', 'Asia/Kolkata')


def set_zone(app_stack, person, ws, name):
    """A business's own time zone, set the way the product does: its owner saves it in the workspace
    settings (feature 1.3, PUT /workspace/settings); nothing pinned in this process."""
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


def test_3_quiet_hours_in_three_time_zones(app_stack, job_scope):
    """Every business on its own clock, read from its workspace settings: Tokyo, New York and Kolkata
    (a half-hour offset). A simulated night minute by minute on the real database."""
    from services.background import clock, outbox
    from services.background.context import job_run
    from services.background.dispatcher import Dispatcher
    from services.background.schedules import Schedule
    from services.supabase_client import bound_job
    from services.tenancy import WorkspaceContext, workspace_context

    zones = {}
    for name in ZONES:
        person, ws = app_stack.owner_with_workspace(f'Quiet hours {name}')
        set_zone(app_stack, person, ws, name)
        zones[name] = ws
        assert clock.workspace_timezone(ws) == name
        shown = app_stack.call('GET', '/background/settings', person.token, ws).json()
        assert shown['timezone'] == name, shown
    conn = _conn(app_stack)
    sent: list[dict] = []
    sim = {'now': None}

    @outbox.channel('test')
    async def _record(payload):
        sent.append({'workspace': payload['workspace'], 'label': payload['label'], 'at': sim['now']})
        return True

    # one real job per business (the outbox row names the job that made the message)
    jobs = {}
    for name, ws in zones.items():
        jid = queue(conn, ws, 'test:sleep', 1)[0]
        conn.execute("update public.kalmex_jobs set status = 'completed' where id = %s", (jid,))
        jobs[ws] = {'id': jid, 'kind': 'test:sleep', 'user_id': ws}

    day = datetime(2026, 11, 2, tzinfo=timezone.utc)   # a Monday, no clock change in any of the zones
    local_times = ['20:30', '21:00', '21:30', '23:00', '02:00', '07:59', '08:00', '08:30']
    planned = []
    for name, ws in zones.items():
        z = clock.zone(ws)
        base = day.astimezone(z).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        for t in local_times:
            h, m = map(int, t.split(':'))
            local = base.replace(hour=h, minute=m) - (timedelta(days=1) if h >= 12 else timedelta(0))
            planned.append((local.astimezone(timezone.utc), ws, name, t))
    planned.sort()

    async def make(at, ws, label):
        sim['now'] = at
        with bound_job(ws), workspace_context(ws), job_run(jobs[ws], 'quiet-test'):
            return await outbox.deliver('test', {'workspace': ws, 'label': label}, lambda: _record(
                {'workspace': ws, 'label': label}), at=at)

    async def release(ws, at):
        sim['now'] = at
        with bound_job(ws), workspace_context(ws):
            return await outbox.release_due(ws, now=at)

    async def simulate():
        start, end = planned[0][0] - timedelta(minutes=5), planned[-1][0] + timedelta(hours=14)
        t, i = start, 0
        while t <= end:
            while i < len(planned) and planned[i][0] <= t:
                at, ws, name, label = planned[i]
                await make(at, ws, f'{name} {label}')
                i += 1
            for ws in zones.values():                      # the outbox_release schedule, every minute
                await release(ws, t)
            t += timedelta(minutes=1)
    asyncio.run(simulate())

    report_rows, problems = [], []
    for at, ws, name, label in planned:
        got = [s for s in sent if s['label'] == f'{name} {label}']
        made_in_quiet = clock.in_quiet_hours(ws, at)
        row = {'zone': name, 'made_at_local': label, 'made_inside_quiet_hours': made_in_quiet,
               'sent': len(got)}
        if got:
            s_at = got[0]['at']
            row['sent_at_local'] = s_at.astimezone(clock.zone(ws)).strftime('%H:%M')
            row['sent_inside_quiet_hours'] = clock.in_quiet_hours(ws, s_at)
            if made_in_quiet:
                end = clock.quiet_hours_end(ws, at)
                row['minutes_after_quiet_hours_ended'] = round((s_at - end).total_seconds() / 60, 1)
                if not 0 <= (s_at - end).total_seconds() <= 300:
                    problems.append(row)
            if row['sent_inside_quiet_hours']:
                problems.append(row)
        if len(got) != 1:
            problems.append(row)
        report_rows.append(row)

    # the dispatcher does not queue a sending schedule during quiet hours, and does right after, in every zone
    async def noop(ws):
        return {}
    d = Dispatcher(schedules=[Schedule('test_outbound', noop, 'test', every=60, outbound=True)])
    deferred = {}
    for name, ws in zones.items():
        z = clock.zone(ws)
        night = datetime(2026, 11, 3, 1, 0, tzinfo=z).astimezone(timezone.utc)
        morning = datetime(2026, 11, 3, 8, 1, tzinfo=z).astimezone(timezone.utc)
        ctx = [WorkspaceContext(ws)]
        deferred[name] = {'queued_at_01_00_local': len(d.due(ctx, night)), 'queued_at_08_01_local': len(d.due(ctx, morning))}
    held = conn.execute("select count(*) from public.kalmex_outbox where user_id = any(%s::uuid[])",
                        (list(zones.values()),)).fetchone()[0]
    want = {n: {'queued_at_01_00_local': 0, 'queued_at_08_01_local': 1} for n in zones}
    report = {'zones': list(zones), 'zone_source': 'each business saved its own zone (PUT /workspace/settings)',
              'quiet_hours': '21:00 to 08:00 local (the default)',
              'messages': report_rows, 'held_in_outbox': held,
              'sent_during_quiet_hours': sum(1 for r in report_rows if r.get('sent_inside_quiet_hours')),
              'held_messages_late_by_more_than_5_minutes': sum(1 for r in report_rows
                                                              if r.get('minutes_after_quiet_hours_ended', 0) > 5),
              'sending_schedule': deferred, 'problems': problems, 'pass': not problems and deferred == want}
    write('test-1.4-3-quiet-hours.json', report)
    assert not problems, json.dumps(problems, indent=1)
    assert deferred == want, deferred
    assert held == sum(1 for r in report_rows if r['made_inside_quiet_hours'])


def test_3c_release_outside_a_bound_job_stays_in_its_business(app_stack, job_scope):
    """release_due for business A called outside the job worker's bound_job (a script, an admin route):
    business B's held and stale 'sending' messages are neither released nor sent for A."""
    from services.background import clock, outbox
    from services.tenancy import workspace_context

    _, wa = app_stack.owner_with_workspace('Outbox release A')
    _, wb = app_stack.owner_with_workspace('Outbox release B')
    noon = datetime.now(clock.zone(wa)).replace(hour=12, minute=0, second=0, microsecond=0)
    now = noon.astimezone(timezone.utc)
    assert not clock.in_quiet_hours(wa, now)
    due = (now - timedelta(minutes=5)).isoformat()
    stale = (now - timedelta(hours=1)).isoformat()
    conn = _conn(app_stack)
    ids = {}
    for ws, tag in ((wa, 'A'), (wb, 'B')):
        ids[tag] = conn.execute(
            "insert into public.kalmex_outbox (user_id, channel, payload, status, release_at) "
            "values (%s, 'test', %s::jsonb, 'held', %s) returning id",
            (ws, json.dumps({'workspace': ws, 'label': tag}), due)).fetchone()[0]
    ids['B sending'] = conn.execute(
        "insert into public.kalmex_outbox (user_id, channel, payload, status, release_at, updated_at) "
        "values (%s, 'test', %s::jsonb, 'sending', %s, %s) returning id",
        (wb, json.dumps({'workspace': wb, 'label': 'B sending'}), due, stale)).fetchone()[0]
    sent: list[dict] = []

    @outbox.channel('test')
    async def _record(payload):
        sent.append(payload)
        return True

    async def release():
        with workspace_context(wa):          # no bound_job: the plain service client, as a script would
            return await outbox.release_due(wa, now=now)
    result = asyncio.run(release())

    status = {tag: conn.execute('select status from public.kalmex_outbox where id = %s', (i,)).fetchone()[0]
              for tag, i in ids.items()}
    assert [p['label'] for p in sent] == ['A'], sent
    assert result['sent'] == 1 and result['checked'] == 1, result
    assert status == {'A': 'sent', 'B': 'held', 'B sending': 'sending'}, status


def test_3b_quiet_hours_on_the_real_worker_in_three_time_zones(app_stack, provider, tmp_path, job_scope):
    """The real worker process, the real dispatcher and the outbox_release schedule: each business sets its
    own zone and quiet hours that end three minutes from now on ITS clock; its jobs' messages made now are
    held, none goes out inside the hours, and all go out within a minute or two after they end."""
    from services.background import clock
    conn = _conn(app_stack)
    _quiet_queue(conn)
    businesses = {}
    for name in ZONES:
        person, ws = app_stack.owner_with_workspace(f'Real quiet hours {name}')
        set_zone(app_stack, person, ws, name)
        local = datetime.now(timezone.utc).astimezone(clock.zone(ws))
        start, end = (local - timedelta(minutes=2)).strftime('%H:%M'), (local + timedelta(minutes=3)).strftime('%H:%M')
        r = app_stack.call('PUT', '/background/settings', person.token, ws,
                           json={'quiet_enabled': True, 'quiet_start': start, 'quiet_end': end})
        assert r.status_code == 200, r.text
        shown = r.json()
        assert shown['timezone'] == name and shown['quiet_now'], shown
        businesses[name] = {'ws': ws, 'start': start, 'end': end, 'until': shown['quiet_until']}
        queue(conn, ws, 'test:notify', 2, context={'messages': 3})
    w = WorkerProcess(log=tmp_path / 'worker.log', KALMEX_FAKE_PROVIDER_URL=provider.url, KALMEX_WORKER_POLL_SECONDS=0.5)
    w.args = ['--plugin', 'db.tests.s11_worker_kinds']           # every built-in kind and the dispatcher
    workspaces = [business['ws'] for business in businesses.values()]

    def deliveries_committed():
        return conn.execute(
            "select count(*) from public.kalmex_outbox where user_id = any(%s::uuid[]) and status = 'sent'",
            (workspaces,),
        ).fetchone()[0] == 18

    w.start()
    try:
        last_end = max(datetime.fromisoformat(b['until']) for b in businesses.values())
        wait_until(lambda: datetime.now(timezone.utc) > last_end + timedelta(seconds=150)
                   or deliveries_committed(), 420)
    finally:
        w.stop()
    out, problems = {}, []
    for name, b in businesses.items():
        until = datetime.fromisoformat(b['until'])
        got = [datetime.fromisoformat(r['sent_at']) for r in provider.runs
               if r.get('period') == 'sink' and r.get('workspace') == b['ws']]
        held = conn.execute("select count(*) from public.kalmex_outbox where user_id = %s", (b['ws'],)).fetchone()[0]
        inside = sum(1 for t in got if t < until)
        late = [round((t - until).total_seconds(), 1) for t in got]
        out[name] = {'quiet_hours_local': f"{b['start']} to {b['end']}", 'ended_utc': b['until'], 'messages': 6,
                     'held': held, 'sent': len(got), 'sent_inside_quiet_hours': inside,
                     'seconds_after_the_end': sorted(late)}
        if len(got) != 6 or inside or held != 6 or any(x > 150 for x in late):
            problems.append(name)
    committed = deliveries_committed()
    report = {'zones': out, 'problems': problems, 'deliveries_committed': committed,
              'pass': not problems and committed}
    write('test-1.4-3b-quiet-hours-real-worker.json', report)
    assert report['pass'], json.dumps(report, indent=1)


# ------------------------------------------------------------------ test 4

def test_4a_failing_provider_stops_after_its_attempts(app_stack, provider, tmp_path):
    _, ws = app_stack.owner_with_workspace('Outage business')
    conn = _conn(app_stack)
    _quiet_queue(conn)
    provider.failing = True
    calls_before = provider.calls
    jid = queue(conn, ws, 'test:outside_action', 1, max_attempts=3, context={'before': [0, 0], 'after': [0, 0]})[0]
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
    write('test-1.4-4a-failing-provider.json', report)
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
    write('test-1.4-4b-downtime.json', report)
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
    write('test-1.4-schedules-smoke.json', {'schedules': len(items), 'ran': ran, 'code_errors': code_errors,
                                            'unfinished': unfinished})
    assert len(ran) == len(items), ran
    assert not unfinished, unfinished
    assert not code_errors, code_errors
