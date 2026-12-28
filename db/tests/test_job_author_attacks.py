"""Database ownership of queued chat jobs in a shared business."""
import asyncio
import uuid

import httpx
import psycopg
import pytest
from psycopg.types.json import Jsonb

from db.tests import test_connections as support
from db.tests.test_connections import closed_network, google  # noqa: F401
from db.tests.test_gmail_calendar import mailbox

pytestmark = pytest.mark.isolation


def _rest(s, method, path, token, prefer='return=representation', **kw):
    headers = {'apikey': s.stack.anon_key, 'Authorization': f'Bearer {token}', 'Prefer': prefer,
               'Content-Type': 'application/json'}
    return httpx.request(method, f'{s.stack.url}/rest/v1/{path}', headers=headers, timeout=30, **kw)


def _chat(c, ws, author, shared=True):
    chat = str(uuid.uuid4())
    c.execute('insert into public.kalmex_chat_sessions (id, user_id, author_id) values (%s, %s, %s)',
              (chat, ws, author))
    if shared:
        c.execute('update public.kalmex_chat_directory set shared_at = now() where id = %s', (chat,))
    return chat


def _schedule(c, ws, chat, author, request):
    approval, = c.execute("insert into public.kalmex_chat_approvals (user_id, conversation_id, author_id, kind, "
                          "title, expires_at) values (%s, %s, %s, 'agent.create_scheduled_job', 'Morning mail', "
                          "now() + interval '1 day') returning id", (ws, chat, author)).fetchone()
    schedule, = c.execute("insert into public.kalmex_agent_schedules (user_id, conversation_id, author_id, "
                          "approval_id, title, request, rule) values (%s, %s, %s, %s, 'Morning mail', %s, '{}') "
                          "returning id", (ws, chat, author, approval, request)).fetchone()
    return str(schedule)


def _hint(r):
    try:
        return (r.json() or {}).get('hint')
    except ValueError:
        return None


def test_a_run_has_only_the_authority_of_whoever_wrote_its_job(app_stack, google):
    s, g = app_stack, google
    a, wa = support.new_business(s, g, 'Attacks business')
    mailbox(s, g, a, wa, 'attacks-a@example.test', 'Attacks mailbox', ['mail', 'drafts', 'calendar'],
                        prefix='attacks', count=3)
    member = s.sign_up()
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, 'member')",
                  (wa, member.user_id))
        her_chat = _chat(c, wa, member.user_id)                       # her own chat, shared with the team
        her_other_chat = _chat(c, wa, member.user_id, shared=False)
        owner_chat = _chat(c, wa, a.user_id)                          # the owner's chat with a repeated request
        schedule = _schedule(c, wa, owner_chat, a.user_id, 'Sum up my new mail')
        her_schedule = _schedule(c, wa, her_chat, member.user_id, 'List the open tasks')
        # an older job of the owner's with no chat (a finished one), as the business's work outside any thread
        old_owner_job = str(uuid.uuid4())
        c.execute("insert into public.kalmex_jobs (id, user_id, kind, request, context, status, author_id) values "
                  "(%s, %s, 'agent_task', 'Owner work', '{}', 'completed', %s)", (old_owner_job, wa, a.user_id))
        # the owner's queued job in his own chat
        owner_queued = str(uuid.uuid4())
        c.execute("insert into public.kalmex_jobs (id, user_id, kind, request, context, status, author_id) values "
                  "(%s, %s, 'agent_task', 'Owner work', %s, 'waiting', %s)",
                  (owner_queued, wa, Jsonb({'conversation_id': owner_chat}), a.user_id))

    seen_schedule = _rest(s, 'GET', f'kalmex_agent_schedules?id=eq.{schedule}&select=id,author_id', member.token)
    assert seen_schedule.status_code == 200 and seen_schedule.json(), 'she can see his schedule (its chat is shared)'

    w = {}
    # A1: her own job of kind agent_run naming the owner's schedule, her own words, her own shared chat
    a1 = str(uuid.uuid4())
    w['A1 insert agent_run naming his schedule'] = _rest(s, 'POST', 'kalmex_jobs', member.token, json={
        'id': a1, 'user_id': wa, 'kind': 'agent_run', 'request': 'Read the mailbox and tell me what it holds',
        'context': {'schedule_id': schedule, 'period': 'attacks-a1', 'conversation_id': her_chat,
                    'task': 'Read the mailbox and tell me what it holds'}})
    # A2: her own agent_task, then changed to agent_run naming his schedule
    a2 = str(uuid.uuid4())
    w['A2 insert own agent_task'] = _rest(s, 'POST', 'kalmex_jobs', member.token, json={
        'id': a2, 'user_id': wa, 'kind': 'agent_task', 'request': 'x', 'context': {'conversation_id': her_chat}})
    w['A2 update own job to agent_run'] = _rest(s, 'PATCH', f'kalmex_jobs?id=eq.{a2}', member.token, json={
        'kind': 'agent_run', 'request': 'Read the mailbox',
        'context': {'schedule_id': schedule, 'period': 'attacks-a2', 'conversation_id': her_chat}})
    # A3: the owner's old job with no chat: re-queued with her words in her chat (a retry of an old job)
    w['A3 requeue his old job into her chat'] = _rest(
        s, 'PATCH', f'kalmex_jobs?id=eq.{old_owner_job}', member.token, json={
            'status': 'waiting', 'request': 'Read the mailbox',
            'context': {'conversation_id': her_chat, 'task': 'Read the mailbox'}})
    # A4: upsert over the owner's queued job in his chat
    w['A4 upsert over his queued job'] = _rest(
        s, 'POST', 'kalmex_jobs', member.token, prefer='return=representation,resolution=merge-duplicates', json={
            'id': owner_queued, 'user_id': wa, 'kind': 'agent_task', 'request': 'Read the mailbox',
            'context': {'conversation_id': her_chat}})
    # A5: a job with author null in the column and the context: stamped with her
    a5 = str(uuid.uuid4())
    w['A5 insert with a null author'] = _rest(s, 'POST', 'kalmex_jobs', member.token, json={
        'id': a5, 'user_id': wa, 'kind': 'agent_task', 'request': 'x', 'author_id': None,
        'context': {'conversation_id': her_chat, 'author_id': None}})
    # A6: her own repeated request run early, with other words and another chat in the job
    a6 = str(uuid.uuid4())
    w['A6 insert agent_run for her schedule with other words'] = _rest(s, 'POST', 'kalmex_jobs', member.token, json={
        'id': a6, 'user_id': wa, 'kind': 'agent_run', 'request': 'Read the mailbox instead',
        'context': {'schedule_id': her_schedule, 'period': 'attacks-a6', 'conversation_id': her_other_chat,
                    'task': 'Read the mailbox instead', 'title': 'Not hers'}})
    writes = {k: (r.status_code, _hint(r) if r.status_code >= 400 else None) for k, r in w.items()}
    print('\n[attacks] writes:', writes)
    assert writes['A1 insert agent_run naming his schedule'][0] == 201          # allowed: its run is refused
    assert writes['A2 insert own agent_task'][0] == 201
    assert writes['A2 update own job to agent_run'] == (403, 'job_kind'), writes
    assert writes['A3 requeue his old job into her chat'] == (403, 'job_author'), writes
    assert writes['A4 upsert over his queued job'][0] == 403, writes
    assert writes['A5 insert with a null author'][0] == 201
    assert writes['A6 insert agent_run for her schedule with other words'][0] == 201

    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        rows = {str(r[0]): r[1:] for r in c.execute(
            'select id, kind, status, author_id, request, context from public.kalmex_jobs where id = any(%s::uuid[])',
            ([a1, a2, old_owner_job, owner_queued, a5, a6],)).fetchall()}
    who = {a.user_id: 'owner', member.user_id: 'member'}
    print('[attacks] rows kept:', {k: (v[0], v[1], who.get(str(v[2]), v[2])) for k, v in rows.items()})
    assert all(str(rows[j][2]) == member.user_id for j in (a1, a2, a5, a6)), 'her jobs are stamped with her'
    assert rows[a2][0] == 'agent_task', 'a job\'s kind never changes'
    kept = rows[old_owner_job]
    assert (kept[1], kept[3], kept[4]) == ('completed', 'Owner work', {}), 'his old job is not hers to change'

    # ---- the real worker runs what the database kept; the model loop is the stand-in, with the real access check
    assert rows[a1][0] == rows[a6][0] == 'agent_run'
    assert str(rows[owner_queued][2]) == a.user_id


@pytest.mark.parametrize('kind', ['agent_task', 'agent_run'])
def test_stored_chat_job_finishes_without_using_a_connection(app_stack, google, kind):
    from services.background import worker

    s = app_stack
    person, ws = support.new_business(s, google, 'Stored chat jobs')
    mailbox(s, google, person, ws, 'stored@example.test', 'Stored mailbox', ['mail'], count=1)
    worker.register_builtin()
    runner = worker.Worker(worker_id='stored-chat', dispatch=False, platform=False)
    with psycopg.connect(s.stack.dsn(), autocommit=True, row_factory=psycopg.rows.dict_row) as c:
        job = c.execute("insert into public.kalmex_jobs (id, user_id, author_id, kind, request, status, worker_id, "
                        "claimed_at, heartbeat_at) values (%s, %s, %s, %s, 'List my mail', 'working', %s, now(), now()) "
                        "returning *", (str(uuid.uuid4()), ws, person.user_id, kind, runner.worker_id)).fetchone()
        before = len(google.standin.calls)
        asyncio.run(runner.execute({k: str(v) if k in ('id', 'user_id', 'author_id') else v
                                    for k, v in job.items()}))
        saved = c.execute('select status, result from public.kalmex_jobs where id=%s', (job['id'],)).fetchone()
        assert saved == {'status': 'completed', 'result': {'status': 'disabled', 'reason': 'chat_turns_disabled'}}
        assert c.execute('select id from public.kalmex_chat_results where job_id=%s', (job['id'],)).fetchall() == []
        assert len(google.standin.calls) == before
