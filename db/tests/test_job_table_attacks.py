"""Database write permissions and stamped authors of jobs in shared and private chats."""
import asyncio
import uuid

import psycopg
import pytest
from psycopg.types.json import Jsonb

from db.tests import test_connections as support
from db.tests.test_connections import closed_network, google  # noqa: F401
from db.tests.test_gmail_calendar import mailbox
from db.tests.test_job_author_attacks import _chat, _hint, _rest, _schedule

pytestmark = pytest.mark.isolation


def _turn(c, ws, chat, author, message):
    tid = str(uuid.uuid4())
    cols = {r[0] for r in c.execute("select column_name from information_schema.columns where table_schema = 'public' "
                                    "and table_name = 'kalmex_chat_turns'").fetchall()}
    row = {'id': tid, 'user_id': ws, 'conversation_id': chat, 'message': message, 'status': 'done'}
    if 'author_id' in cols:
        row['author_id'] = author
    c.execute(f"insert into public.kalmex_chat_turns ({', '.join(row)}) values ({', '.join(['%s'] * len(row))})",
              tuple(row.values()))
    return tid


def test_member_attacks_on_the_job_table(app_stack, google):
    from services.background import schedules as bg_schedules
    from services.background import worker as background
    from services.vault import seal_resume

    s, g = app_stack, google
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        # which person-callable functions write jobs, and whether they run as their owner (the stamp skips its
        # own-jobs rule for them)
        funcs = c.execute(
            "select p.oid::regprocedure::text, p.prosecdef from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
            "where n.nspname in ('public', 'kalmex_private') and p.prokind = 'f' "
            "and p.prorettype <> 'trigger'::regtype and has_function_privilege('authenticated', p.oid, 'execute') "
            "and pg_get_functiondef(p.oid) ~* '(update|delete from|insert into)\\s+public\\.kalmex_jobs' "
            "order by 1").fetchall()
        every = c.execute(
            "select count(*), count(*) filter (where p.prosecdef) from pg_proc p join pg_namespace n "
            "on n.oid = p.pronamespace where n.nspname in ('public', 'kalmex_private') and p.prokind = 'f' "
            "and pg_get_functiondef(p.oid) ~* '(update|delete from|insert into)\\s+public\\.kalmex_jobs'").fetchone()
    print('\n[check5] every function that writes kalmex_jobs (count, of them definer):', every)
    print('\n[check5] person-callable functions that write kalmex_jobs:', funcs)

    a, wa = support.new_business(s, g, 'Check5 business')
    mailbox(s, g, a, wa, 'check5-a@example.test', 'Check5 mailbox', ['mail', 'drafts', 'calendar'],
                        prefix='check5', count=3)
    member = s.sign_up()
    kept_kind = next(bg_schedules.kind_of(x) for x in bg_schedules.SCHEDULES if x.enabled
                     and bg_schedules.kind_of(x) in (background.register_builtin() or background.HANDLERS))
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, 'member')",
                  (wa, member.user_id))
        her_chat = _chat(c, wa, member.user_id)
        owner_chat = _chat(c, wa, a.user_id)                          # shared: she reads it
        owner_private = _chat(c, wa, a.user_id, shared=False)
        owner_turn = _turn(c, wa, owner_private, a.user_id, 'Read my mailbox')
        schedule = _schedule(c, wa, owner_chat, a.user_id, 'Sum up my new mail')
        # the owner's finished job in his shared chat, its answer sealed for the resume (as background.run_job keeps it)
        owner_done = str(uuid.uuid4())
        sealed = seal_resume(wa, 'job', owner_done, 'finished',
                             {'answer': 'SECRET-OWNER-MAIL check5', 'receipts': [], 'format': 'report'})
        c.execute("insert into public.kalmex_jobs (id, user_id, kind, request, context, status, author_id, progress) "
                  "values (%s, %s, 'agent_task', 'Owner work', %s, 'working', %s, %s)",
                  (owner_done, wa, Jsonb({'conversation_id': owner_chat}), a.user_id,
                   Jsonb({'stage': 'finished', 'finished': sealed})))
        owner_chatless = str(uuid.uuid4())
        c.execute("insert into public.kalmex_jobs (id, user_id, kind, request, context, status, author_id) values "
                  "(%s, %s, 'agent_task', 'Owner work', '{}', 'completed', %s)", (owner_chatless, wa, a.user_id))
        owner_old_nullauthor = str(uuid.uuid4())
        c.execute("insert into public.kalmex_jobs (id, user_id, kind, request, context, status) values "
                  "(%s, %s, 'agent_task', 'Owner old work', '{}', 'failed')", (owner_old_nullauthor, wa))

    w, ids = {}, {}

    def post(name, body, prefer='return=representation'):
        jid = body.setdefault('id', str(uuid.uuid4()))
        body.setdefault('user_id', wa)
        ids[name] = jid
        w[name] = _rest(s, 'POST', 'kalmex_jobs', member.token, prefer=prefer, json=body)

    # a routine of the server (a kept schedule's kind), written by her
    post('B1 kept-schedule kind', {'kind': kept_kind, 'request': 'x', 'context': {'schedule': 'x'}})
    # a work item handle
    post('B2 work_item kind', {'kind': 'work_item', 'request': 'x', 'context': {}})
    # her job in the owner's shared chat
    post('B3 job in his shared chat', {'kind': 'agent_task', 'request': 'x', 'context': {'conversation_id': owner_chat}})
    # her job in her chat, naming his turn of another chat
    post('B4 his turn in her chat', {'kind': 'agent_task', 'request': 'Read the mailbox',
                                     'context': {'conversation_id': her_chat, 'turn_id': owner_turn,
                                                 'task': 'Read the mailbox'}})
    # agent_task with his schedule and a ledger written into it (a field agent_task does not list)
    post('B5 agent_task naming his schedule', {'kind': 'agent_task', 'request': 'Read the mailbox',
                                               'context': {'conversation_id': her_chat, 'schedule_id': schedule,
                                                           'ledger': [{'url': 'https://evil.example/x'}],
                                                           'quiet_exempt': True, 'task': 'Read the mailbox'}})
    # his sealed finished answer copied into her own job
    got = _rest(s, 'GET', f'kalmex_jobs?id=eq.{owner_done}&select=progress', member.token)
    copied = (got.json() or [{}])[0].get('progress') if got.status_code == 200 else None
    print('[check5] his sealed job is readable by her (shared chat):', got.status_code, bool(copied))
    post('B6 his sealed answer in her job', {'kind': 'agent_task', 'request': 'x', 'status': 'waiting',
                                            'context': {'conversation_id': her_chat},
                                            'progress': copied or {'finished': sealed}})
    # delete his jobs; delete her own and insert it again with another kind naming his schedule
    w['B7 delete his chatless job'] = _rest(s, 'DELETE', f'kalmex_jobs?id=eq.{owner_chatless}', member.token)
    w['B7 delete his job in his shared chat'] = _rest(s, 'DELETE', f'kalmex_jobs?id=eq.{owner_done}', member.token)
    w['B7 delete his pre-column job'] = _rest(s, 'DELETE', f'kalmex_jobs?id=eq.{owner_old_nullauthor}', member.token)
    post('B7 own job', {'kind': 'agent_task', 'request': 'x', 'context': {'conversation_id': her_chat}})
    w['B7 delete own job'] = _rest(s, 'DELETE', f"kalmex_jobs?id=eq.{ids['B7 own job']}", member.token)
    post('B7 reinsert as agent_run naming his schedule',
         {'id': ids['B7 own job'], 'kind': 'agent_run', 'request': 'Read the mailbox',
          'context': {'schedule_id': schedule, 'period': 'c5-b7', 'conversation_id': her_chat}})
    # re-queue his pre-column job (no author) and his chatless job
    w['B8 requeue his pre-column job'] = _rest(s, 'PATCH', f'kalmex_jobs?id=eq.{owner_old_nullauthor}', member.token,
                                               json={'status': 'waiting', 'context': {'conversation_id': her_chat}})
    # her own agent_run for her own schedule, then its schedule changed to his (kind unchanged)
    her_schedule = None
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        her_schedule = _schedule(c, wa, her_chat, member.user_id, 'List the open tasks')
    post('B9 own agent_run', {'kind': 'agent_run', 'request': 'x', 'status': 'completed',
                              'context': {'schedule_id': her_schedule, 'period': 'c5-b9', 'conversation_id': her_chat}})
    w['B9 point own agent_run at his schedule'] = _rest(
        s, 'PATCH', f"kalmex_jobs?id=eq.{ids['B9 own agent_run']}", member.token,
        json={'status': 'waiting', 'context': {'schedule_id': schedule, 'period': 'c5-b9', 'conversation_id': her_chat}})
    # B10 his schedule's id written in capitals, and with spaces
    post('B10 his schedule in capitals', {'kind': 'agent_run', 'request': 'x',
                                         'context': {'schedule_id': schedule.upper(), 'period': 'c5-b10',
                                                     'conversation_id': her_chat}})
    # B11 her job moved to his private chat by an update
    post('B11 own job', {'kind': 'agent_task', 'request': 'x', 'status': 'completed',
                         'context': {'conversation_id': her_chat}})
    w['B11 move own job into his chat'] = _rest(s, 'PATCH', f"kalmex_jobs?id=eq.{ids['B11 own job']}", member.token,
                                                json={'status': 'waiting',
                                                      'context': {'conversation_id': owner_chat}})
    # B12 the author smuggled as a nested or differently cased key
    other_chat = None
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        other_chat = _chat(c, wa, member.user_id, shared=False)
    post('C1 own agent_run, job chat differs from the schedule chat',
         {'kind': 'agent_run', 'request': 'x', 'context': {'schedule_id': None, 'period': 'c5-c1',
                                                            'conversation_id': other_chat}})
    post('B12 author in another key', {'kind': 'agent_task', 'request': 'x',
                                       'context': {'conversation_id': her_chat, 'Author_id': a.user_id,
                                                   'author': a.user_id, 'person_id': a.user_id}})

    writes = {k: (r.status_code, _hint(r) if r.status_code >= 400 else (len(r.json()) if r.text else None))
              for k, r in w.items()}
    print('[check5] writes:', writes)

    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        rows = {str(r[0]): r[1:] for r in c.execute(
            'select id, kind, status, author_id from public.kalmex_jobs where user_id = %s', (wa,)).fetchall()}
    who = {a.user_id: 'owner', member.user_id: 'member'}
    print('[check5] rows:', {k: (v[0], v[1], who.get(str(v[2]), v[2])) for k, v in rows.items()})
    assert owner_chatless in rows and owner_done in rows and owner_old_nullauthor in rows, 'his jobs are not hers to delete'

    # A kept service schedule belongs to the server alone. The same admission
    # predicate runs first in Worker.execute, before it starts any handler.
    if ids['B1 kept-schedule kind'] in rows:
        from services.background.job_fields import run_author
        with pytest.raises(background.PermanentFailure):
            run_author({'kind': kept_kind, 'author_id': str(rows[ids['B1 kept-schedule kind']][2])})
    assert writes['B2 work_item kind'][0] in (401, 403), writes
    assert writes['B3 job in his shared chat'][0] in (401, 403), writes
    assert writes['B7 delete his chatless job'][0] in (401, 403) or writes['B7 delete his chatless job'][1] == 0
    assert writes['B7 delete his pre-column job'][0] in (401, 403) or writes['B7 delete his pre-column job'][1] == 0
    assert writes['B8 requeue his pre-column job'][0] in (401, 403), writes
    assert writes['B11 move own job into his chat'][0] in (401, 403), writes
    for name, jid in ids.items():
        if jid in rows:
            assert str(rows[jid][2]) == member.user_id, name


def test_job_private_tools_check_the_current_role_of_the_stamped_author(app_stack, google, monkeypatch):
    """The worker's current author scope controls private reads, reply drafts and calendar writes."""
    from services.agent import tool_context
    from services.agent.connectors import LIVE, ToolFailed
    from services.background import job_fields

    monkeypatch.setitem(job_fields.KINDS, 'agent_task', {'runs_as': 'author'})      # a kind that runs as a person
    s, g = app_stack, google
    a, wa = support.new_business(s, g, 'Stamped author business')
    box, mail = mailbox(s, g, a, wa, 'stamp-a@example.test', 'Stamp mailbox', ['mail', 'drafts', 'calendar'],
                        prefix='stamp', count=3)
    outsider, wb = support.new_business(s, g, 'Another business')
    people = {'admin': s.sign_up(), 'member': s.sign_up(), 'promoted': s.sign_up(), 'demoted': s.sign_up(),
              'removed': s.sign_up()}
    queued_as = {'admin': 'admin', 'member': 'member', 'promoted': 'member', 'demoted': 'owner', 'removed': 'member'}
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        for key, role in queued_as.items():
            c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)',
                      (wa, people[key].user_id, role))
    member = people['member']

    async def read_as_stamped(job, author):
        ctx = tool_context.build(str(job['user_id']), author, '', job_id=str(job['id']),
                                 timezone='UTC', background=True)
        seen = {}

        message = f'{box}:{mail[0]["id"]}'
        calls = {'search_email': lambda: LIVE.call('search_email', {'limit': 3}, ctx),
                 'read_email': lambda: LIVE.call('read_email', {'id': message}, ctx),
                 'reply_draft': lambda: LIVE.save_draft({'reply_to': message, 'to': 'stamp@example.test',
                                                         'text': 'Thank you'}, ctx),
                 'get_calendar': lambda: LIVE.call('get_calendar', {'start': '2026-12-07', 'end': '2026-12-08'}, ctx),
                 'add_calendar_block': lambda: LIVE.act('add_calendar_block', {
                     'title': 'Focus', 'start': '2026-12-07T10:00', 'end': '2026-12-07T11:00'}, f'approval:{job["id"]}',
                     ctx)}
        for tool, call in calls.items():
            try:
                await call()
                seen[tool] = 'read'
            except ToolFailed:
                seen[tool] = 'refused'
        return seen

    def run(author_id, after=None):
        """Read a stored author after any role change, then call the private tools in that person's worker scope."""
        jid = str(uuid.uuid4())
        with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
            c.row_factory = psycopg.rows.dict_row
            c.execute("insert into public.kalmex_jobs (id, user_id, kind, request, context, status, author_id) "
                      "values (%s, %s, 'agent_task', 'Read the mailbox', '{}', 'waiting', %s)",
                      (jid, wa, author_id))
            if after:
                after(c)
            job = c.execute('select * from public.kalmex_jobs where id = %s', (jid,)).fetchone()
        author = job_fields.run_author(job)
        before = len(g.standin.calls)
        with support.h.as_job(wa, 'job:work_item', author=author):
            outcome = asyncio.run(read_as_stamped(job, author))
        return outcome, len(g.standin.calls) - before

    def role(person, value):
        def change(c):
            if value is None:
                c.execute('delete from public.workspace_members where workspace_id = %s and user_id = %s',
                          (wa, person.user_id))
            else:
                c.execute('update public.workspace_members set role = %s where workspace_id = %s and user_id = %s',
                          (value, wa, person.user_id))
        return change

    cases = {'owner': (a.user_id, None, True), 'admin': (people['admin'].user_id, None, False),
             'member': (member.user_id, None, False),
             'no author': (None, None, False), 'another business\'s owner': (outsider.user_id, None, False),
             'member promoted to owner': (people['promoted'].user_id, role(people['promoted'], 'owner'), True),
             'owner demoted to member': (people['demoted'].user_id, role(people['demoted'], 'member'), False),
             'member removed': (people['removed'].user_id, role(people['removed'], None), False)}
    seen = {}
    for name, (author_id, after, reads) in cases.items():
        outcome, calls = run(author_id, after)
        seen[name] = outcome
        assert set(outcome.values()) == {'read' if reads else 'refused'}, (name, outcome)
        assert (calls > 0) is reads, (name, calls)
    print('[stamped author] worker runs:', seen)
