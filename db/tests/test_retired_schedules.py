"""S111 wave A: routines of the imported older product never run or reach anyone.

The registry's schedules that no built Kalmex feature uses (morning brief e-mail, posting, mailbox reading,
reminders, digests ...) are never queued by the dispatcher. On its first tick it cancels their jobs still
waiting and drops the messages they held for the end of quiet hours; a kept schedule's job and held message
stay. Pass: the dispatcher's schedules are exactly the kept set; the planted retired job is cancelled and its
held message dropped; the kept job still waits and its message is still held.
"""
from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timedelta, timezone

import psycopg


def test_dispatcher_queues_only_kept_schedules(app_stack):
    from services.background.dispatcher import KEPT_SCHEDULES, Dispatcher
    from services.background.schedules import SCHEDULES
    keys = {s.key for s in Dispatcher().schedules}
    assert keys == set(KEPT_SCHEDULES), keys
    assert KEPT_SCHEDULES <= {s.key for s in SCHEDULES}
    for retired in ('morning_round', 'daily_story', 'learning_stories', 'weekly_review', 'website_email_replies',
                    'completion_delivery', 'task_reminders', 'inbox_triage', 'flow_scheduler', 'sentinel'):
        assert retired not in keys, retired


def test_first_tick_cancels_retired_jobs_and_drops_their_held_messages(app_stack):
    from services.background.dispatcher import Dispatcher
    from services.supabase_client import service_scope
    _, ws = app_stack.owner_with_workspace('Retired schedules')
    later = (datetime.now(timezone.utc) + timedelta(hours=6)).isoformat()
    with psycopg.connect(app_stack.stack.dsn(), autocommit=True) as c:
        jobs = {}
        for key in ('morning_round', 'chat_memory'):
            jid = str(uuid.uuid4())
            c.execute("insert into public.kalmex_jobs (id, user_id, kind, request, status, schedule_key, period, context) "
                      "values (%s, %s, %s, %s, 'waiting', %s, %s, %s::jsonb)",
                      (jid, ws, 'schedule:' + key, key, key, 'p-' + key, json.dumps({'schedule': key})))
            jobs[key] = jid
        held = {}
        for key, jid in jobs.items():
            row = c.execute("insert into public.kalmex_outbox (user_id, channel, payload, status, release_at, job_id) "
                            "values (%s, 'test', '{}'::jsonb, 'held', %s, %s) returning id", (ws, later, jid)).fetchone()
            held[key] = str(row[0])

        async def tick():
            with service_scope('job:dispatcher'):
                return await Dispatcher().retire()
        got = asyncio.run(tick())
        assert got['jobs_cancelled'] >= 1 and got['messages_dropped'] >= 1, got
        status = {k: c.execute('select status from public.kalmex_jobs where id = %s', (v,)).fetchone()[0]
                  for k, v in jobs.items()}
        message = {k: c.execute('select status from public.kalmex_outbox where id = %s', (v,)).fetchone()[0]
                   for k, v in held.items()}
    assert status == {'morning_round': 'cancelled', 'chat_memory': 'waiting'}, status
    assert message == {'morning_round': 'cancelled', 'chat_memory': 'held'}, message


# ------------------------------------------------------------------ wave A2: the worker, child work, the outbox

def _job(c, ws, kind, status='waiting', schedule_key=None):
    jid = str(uuid.uuid4())
    c.execute("insert into public.kalmex_jobs (id, user_id, kind, request, status, schedule_key, period, context) "
              "values (%s, %s, %s, %s, %s, %s, %s, '{}'::jsonb)",
              (jid, ws, kind, kind, status, schedule_key, ('p-' + jid) if schedule_key else None))
    return jid


def _status(c, jid):
    return c.execute('select status from public.kalmex_jobs where id = %s', (jid,)).fetchone()[0]


def test_the_worker_registers_and_claims_no_retired_kind(app_stack):
    from services.background import worker as background
    from services.background.retired import kind_retired
    background.HANDLERS.clear()
    background.register_builtin()
    kinds = sorted(background.HANDLERS)
    assert kinds and not [k for k in kinds if kind_retired(k)], kinds
    assert 'schedule:morning_round' not in kinds and 'agent_event' not in kinds and 'learning_event' not in kinds
    assert {'schedule:ai_model_lists', 'schedule:connection_health', 'schedule:outbox_release'} <= set(kinds)


def test_a_retired_job_released_after_the_clean_up_is_cancelled_not_run(app_stack, monkeypatch):
    """The deploy overlap: the old worker gives a morning brief job back after the new dispatcher's clean-up, and
    child agent work is requeued. The worker is handed them anyway: it cancels them and runs nothing."""
    from services.background import schedules, worker as background
    from services.supabase_client import service_scope
    _, ws = app_stack.owner_with_workspace('Retired late release')
    ran = []
    assert 'morning_round' not in schedules.BY_KEY
    with psycopg.connect(app_stack.stack.dsn(), autocommit=True) as c:
        late = _job(c, ws, 'schedule:morning_round', schedule_key='morning_round')
        child = _job(c, ws, 'agent_event')
        cycle = _job(c, ws, 'agent_cycle:marketing')
        cols = [d.name for d in c.execute('select * from public.kalmex_jobs limit 0').description]
        rows = [c.execute('select * from public.kalmex_jobs where id = %s', (j,)).fetchone() for j in (late, child, cycle)]

        async def spy(job):
            ran.append(job)
        w = background.Worker(worker_id='retired-test', dispatch=False, platform=False)

        monkeypatch.setitem(background.HANDLERS, 'schedule:morning_round', (spy, False))

        async def go():
            for row in rows:
                job = {k: (str(v) if k in ('id', 'user_id') else v) for k, v in zip(cols, row)}
                with service_scope('job:test'):
                    await w.execute(job)
        asyncio.run(go())
        got = {k: _status(c, j) for k, j in (('late', late), ('child', child), ('cycle', cycle))}
    assert ran == [], ran
    assert got == {'late': 'cancelled', 'child': 'cancelled', 'cycle': 'cancelled'}, got


def test_run_scheduled_refuses_a_retired_schedule(app_stack):
    from services.background import schedules
    from services.background.worker import PermanentFailure
    try:
        asyncio.run(schedules.run_scheduled({'kind': 'schedule:morning_round', 'user_id': str(uuid.uuid4())}))
    except PermanentFailure as exc:
        assert 'retired' in str(exc)
    else:
        raise AssertionError('a retired schedule ran')


def test_the_clean_up_cancels_every_open_state_and_child_work_and_pages_held_messages(app_stack, monkeypatch):
    from services.background import dispatcher
    from services.supabase_client import service_scope
    _, ws = app_stack.owner_with_workspace('Retired every state')
    later = (datetime.now(timezone.utc) + timedelta(hours=6)).isoformat()
    monkeypatch.setattr(dispatcher, 'HELD_PAGE', 2)
    with psycopg.connect(app_stack.stack.dsn(), autocommit=True) as c:
        jobs = {
            'working': _job(c, ws, 'schedule:weekly_review', 'working', 'weekly_review'),
            'asking': _job(c, ws, 'schedule:sentinel', 'waiting_for_information', 'sentinel'),
            'approval': _job(c, ws, 'learning_event', 'waiting_for_approval'),
            'notice': _job(c, ws, 'agent_event_notice'),
            'redraft': _job(c, ws, 'sales_redraft'),
            'kept': _job(c, ws, 'schedule:connection_health', 'working', 'connection_health'),
            'asked': _job(c, ws, 'analysis'),
        }

        def hold(jid):
            return c.execute("insert into public.kalmex_outbox (user_id, channel, payload, status, release_at, job_id) "
                             "values (%s, 'test', '{}'::jsonb, 'held', %s, %s) returning id", (ws, later, jid)).fetchone()[0]
        held = [hold(jobs['notice' if i % 2 else 'working']) for i in range(5)]
        kept_msg = hold(jobs['asked'])

        async def tick():
            with service_scope('job:dispatcher'):
                return await dispatcher.Dispatcher().retire()
        asyncio.run(tick())
        status = {k: _status(c, j) for k, j in jobs.items()}
        messages = [c.execute('select status from public.kalmex_outbox where id = %s', (h,)).fetchone()[0] for h in held]
        kept_status = c.execute('select status from public.kalmex_outbox where id = %s', (kept_msg,)).fetchone()[0]
    assert status == {'working': 'cancelled', 'asking': 'cancelled', 'approval': 'cancelled', 'notice': 'cancelled',
                      'redraft': 'cancelled', 'kept': 'working', 'asked': 'waiting'}, status
    assert messages == ['cancelled'] * 5, messages
    assert kept_status == 'held'


def test_the_outbox_never_releases_a_retired_jobs_message(app_stack):
    from services.background import clock, outbox
    from services.supabase_client import service_scope
    _, ws = app_stack.owner_with_workspace('Retired outbox')
    sent = []

    @outbox.channel('test')
    async def capture(payload):
        sent.append(payload)
        return True
    base = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    now = next(t for t in (base + timedelta(hours=h) for h in range(48)) if not clock.in_quiet_hours(ws, t))
    due = (now - timedelta(minutes=5)).isoformat()
    with psycopg.connect(app_stack.stack.dsn(), autocommit=True) as c:
        old = _job(c, ws, 'schedule:morning_round', 'completed', 'morning_round')
        kept = _job(c, ws, 'schedule:ai_model_lists', 'completed', 'ai_model_lists')
        ids = {}
        for name, jid in (('old', old), ('kept', kept)):
            ids[name] = c.execute("insert into public.kalmex_outbox (user_id, channel, payload, status, release_at, job_id) "
                                  "values (%s, 'test', %s::jsonb, 'held', %s, %s) returning id",
                                  (ws, json.dumps({'from': name}), due, jid)).fetchone()[0]
        # `now` may be up to 48 hours ahead (the next hour outside quiet hours), so messages other tests held
        # until a nearer time would be due too and go out through this 'test' channel. Park them past `now` for
        # the release and put them back after, so the release sees only this test's two messages whatever the
        # time of day.
        mine = [str(v) for v in ids.values()]
        parked = [r[0] for r in c.execute(
            "update public.kalmex_outbox set release_at = release_at + interval '3650 days' "
            "where status = 'held' and release_at <= %s and not (id::text = any(%s)) returning id",
            (now.isoformat(), mine)).fetchall()]
        try:
            with service_scope('job:test'):
                asyncio.run(outbox.release_due(ws, now))
        finally:
            if parked:
                c.execute("update public.kalmex_outbox set release_at = release_at - interval '3650 days' "
                          "where id = any(%s)", (parked,))
        status = {k: c.execute('select status from public.kalmex_outbox where id = %s', (v,)).fetchone()[0]
                  for k, v in ids.items()}
    assert sent == [{'from': 'kept'}], sent
    assert status == {'old': 'cancelled', 'kept': 'sent'}, status


def test_retired_child_work_is_never_created(app_stack):
    from services import durable_jobs
    from services.supabase_client import service_scope
    _, ws = app_stack.owner_with_workspace('Retired child work')
    with service_scope('job:test'):
        made = asyncio.run(durable_jobs.create(ws, kind='agent_event', request='retired child work'))
    assert made['status'] == 'cancelled'
    with psycopg.connect(app_stack.stack.dsn(), autocommit=True) as c:
        n = c.execute('select count(*) from public.kalmex_jobs where id = %s', (made['id'],)).fetchone()[0]
    assert n == 0
