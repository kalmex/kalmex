"""B3, the request record (CONTRACT sections 1 and 2): the rules the database itself holds, on a database built with
the test site's grants (db/live/staging-grants-2026-11-13.json, applied as test_staging_grants does).

  one answer      two workers racing kalmex_request_answer (and the conversation racing the work): exactly one answer
                  row, one answer.committed event, one mirror; a planted second insert, update or delete fails
  replay          the same send again is the same request (one row, one turn, one request.received); another message
                  under that id is refused
  crash           a transaction that dies after the answer was written and before it committed leaves nothing; the
                  next attempt stores it once, with its events (stored and streamed are one transaction)
  order           events of a chat are gapless under concurrent writers; a gap is refused by the database
  states          every arrow the state machine does not have is refused; done only with the answer; the ack, the
                  outcome and the routing are written once
  mirror          the turn row after every path: answer, delegate, work result, stop, fail before and after the ack
  handle job      a worker item's job holds nothing (B4: not even its id): no chat id, no task text, unreadable by people
  receipts        the new receipt function refuses answer text and is the server's only; reads are not streamed
  approval        the plan versions are B4's (moved onto the migration path): test_request_record_plans.py,
                  db/tests/test_b4_planner_db.py and the journeys of test_b4_planner_acceptance.py
  B4              the engine's writes take its lease (`engine`, `work_answer`); work runs here as quick work, since
                  long work runs only with an approved plan (DESIGN 3)
  rights          as owner, admin and member with the test site's grants: a member reads and changes 0 rows of the
                  owner's private chat in every new table, directly and through the data API, and 0 of another
                  business; D3: the owner and an admin see a member's private work only as state, time and cost, and
                  may stop it; a member may not
"""
from __future__ import annotations

import json
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path

import httpx
import psycopg
import pytest

from db.tests.test_staging_grants import apply_staging_rights

NEW_TABLES = ('kalmex_requests', 'kalmex_request_answers', 'kalmex_work_items', 'kalmex_work_steps',
              'kalmex_request_outputs', 'kalmex_request_events')
REFUSED = 'not found in this business'


def db(s):
    return psycopg.connect(s.stack.dsn(), autocommit=True)


@contextmanager
def as_person(c, person, ws):
    """One transaction as the signed-in person (the test site's grants), naming the business."""
    with c.transaction():
        c.execute('set local role authenticated')
        c.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(person.claims),))
        c.execute("select set_config('request.headers', %s, true)", (json.dumps({'x-kalmex-workspace': ws}),))
        yield c


def call(c, fn, *args):
    return c.execute(f"select public.{fn}({', '.join(['%s'] * len(args))})",
                     [json.dumps(a) if isinstance(a, (dict, list)) else a for a in args]).fetchone()[0]


def rest(s, person, ws, path, method='GET', **kw):
    return httpx.request(method, f'{s.stack.url}/rest/v1/{path}', headers={
        'apikey': s.stack.anon_key, 'Content-Type': 'application/json', 'Prefer': 'return=representation',
        'Authorization': f'Bearer {person.token}', 'X-Kalmex-Workspace': ws}, timeout=30, **kw)


def new_chat(s, person, ws) -> str:
    r = s.call('POST', '/brain/v2/chats', person.token, ws)
    assert r.status_code == 201, r.text
    return r.json()['conversation_id']


@pytest.fixture(scope='module')
def team(app_stack):
    s = app_stack
    owner, ws = s.owner_with_workspace('Record business')
    admin, member = s.sign_up(), s.sign_up()
    other_owner, other_ws = s.owner_with_workspace('Other business')
    with db(s) as c:
        apply_staging_rights(c)
        for p, role in ((admin, 'admin'), (member, 'member')):
            c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)',
                      (ws, p.user_id, role))
    return {'s': s, 'ws': ws, 'owner': owner, 'admin': admin, 'member': member, 'other': other_owner,
            'other_ws': other_ws, 'owner_chat': new_chat(s, owner, ws), 'member_chat': new_chat(s, member, ws)}


def begin(c, person, ws, cid, message='What is two plus two?', rid=None):
    rid = rid or str(uuid.uuid4())
    with as_person(c, person, ws):
        got = call(c, 'kalmex_request_begin', ws, cid, rid, message, None, None)
    return rid, got


def delegate(c, person, ws, rid, title='Solar tenders in Israel', **work):
    with as_person(c, person, ws):
        return call(c, 'kalmex_request_outcome', ws, rid, {'outcome': 'delegate', 'ack': 'I am on it.',
                                                            'work': {'title': title, 'brief': 'Search the tenders',
                                                                     **work}})


def lease_of(c, ws, wid, kind='starter') -> str:
    """The engine's lease of a work item: the current one, else a new one."""
    row = c.execute("select token from kalmex_private.leases where subject = 'work' and subject_id = %s", (wid,)).fetchone()
    if row is not None:
        return str(row[0])
    with c.transaction():
        return call(c, 'kalmex_lease_take', ws, 'work', wid, kind, 'b3-test')['token']


def engine(c, ws, wid, change):
    """A change the engine makes (B4: the server's, with its lease; DESIGN 2.3)."""
    return call(c, 'kalmex_work_update', ws, wid, lease_of(c, ws, wid), change)


def work_answer(c, ws, wid, answer):
    """The work's own answer (B4: only the engine writes a work result, with its lease)."""
    return call(c, 'kalmex_work_answer_v2', ws, wid, lease_of(c, ws, wid), answer)


def events(c, cid, rid=None):
    q = 'select seq, type, request_id, data from public.kalmex_request_events where conversation_id = %s'
    rows = c.execute(q + ' order by seq', (cid,)).fetchall()
    return [r for r in rows if rid is None or str(r[2]) == str(rid)]


def turn(c, rid):
    return c.execute('select status, reply from public.kalmex_chat_turns where id = %s', (rid,)).fetchone()


# ------------------------------------------------------------------ one answer

def test_two_workers_racing_the_answer_store_and_stream_exactly_one(team):
    s, ws, owner, cid = team['s'], team['ws'], team['owner'], team['owner_chat']
    cid = new_chat(s, team['owner'], ws)
    with db(s) as c:
        rid, _ = begin(c, owner, ws, cid, 'Send its report to my email at 1 am')
        out = delegate(c, owner, ws, rid, 'Send the report at 1 am', kind='quick', executor='inline')
        wid = out['work_item_id']
        engine(c, ws, wid, {'state': 'running'})
        token = lease_of(c, ws, wid)
    results, start = [], threading.Barrier(8)

    def worker(n):
        with db(s) as c:                     # each a worker of its own, bound to the business (trusted)
            start.wait()
            try:
                results.append(('ok', call(c, 'kalmex_work_answer', ws, wid, token, {
                    'kind': 'result', 'text': f'Answer number {n}.'})))
            except psycopg.Error as exc:
                results.append(('refused', str(exc).splitlines()[0]))
    threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
    [t.start() for t in threads]
    [t.join(60) for t in threads]
    assert sum(1 for r in results if r[0] == 'ok') == 1, results
    assert all('already has its answer' in r[1] for r in results if r[0] == 'refused'), results
    with db(s) as c:
        assert c.execute('select count(*) from public.kalmex_request_answers where request_id = %s', (rid,)).fetchone()[0] == 1
        streamed = [e for e in events(c, cid, rid) if e[1] == 'answer.committed']
        assert len(streamed) == 1
        text = c.execute('select text from public.kalmex_request_answers where request_id = %s', (rid,)).fetchone()[0]
        assert turn(c, rid) == ('done', f'I am on it.\n\n{text}')
        assert c.execute('select state from public.kalmex_requests where id = %s', (rid,)).fetchone()[0] == 'done'


def test_the_conversation_racing_the_work_still_gives_one_answer(team):
    s, ws, owner, cid = team['s'], team['ws'], team['owner'], team['owner_chat']
    cid = new_chat(s, team['owner'], ws)
    with db(s) as c:
        rid, _ = begin(c, owner, ws, cid, 'Hello there')
    barrier, results = threading.Barrier(2), []

    def answer(text):
        with db(s) as c:
            barrier.wait()
            try:
                with as_person(c, owner, ws):
                    results.append(call(c, 'kalmex_request_outcome', ws, rid, {'outcome': 'answer',
                                                                               'answer': {'text': text}}))
            except psycopg.Error as exc:
                results.append(str(exc).splitlines()[0])
    threads = [threading.Thread(target=answer, args=(t,)) for t in ('Hi.', 'Hello.')]
    [t.start() for t in threads]
    [t.join(60) for t in threads]
    assert sum(isinstance(r, dict) for r in results) == 1, results
    with db(s) as c:
        assert len([e for e in events(c, cid, rid) if e[1] == 'answer.committed']) == 1


def test_a_planted_second_answer_fails_in_the_database(team):
    s, ws, owner, cid = team['s'], team['ws'], team['owner'], team['owner_chat']
    cid = new_chat(s, team['owner'], ws)
    with db(s) as c:
        rid, _ = begin(c, owner, ws, cid)
        with as_person(c, owner, ws):
            call(c, 'kalmex_request_outcome', ws, rid, {'outcome': 'answer', 'answer': {'text': 'Four.'}})
        # as the database owner, past every function: the key, the trigger and the unique event still refuse
        with pytest.raises(psycopg.errors.UniqueViolation):
            c.execute("insert into public.kalmex_request_answers (request_id, user_id, conversation_id, kind, text, "
                      "written_by) values (%s, %s, %s, 'answer', 'Five.', 'conversation')", (rid, ws, cid))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("update public.kalmex_request_answers set text = 'Five.' where request_id = %s", (rid,))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute('delete from public.kalmex_request_answers where request_id = %s', (rid,))
        seq = c.execute('select max(seq) + 1 from public.kalmex_request_events where conversation_id = %s', (cid,)).fetchone()[0]
        with pytest.raises(psycopg.errors.UniqueViolation):
            c.execute("insert into public.kalmex_request_events (user_id, conversation_id, seq, request_id, type, data) "
                      "values (%s, %s, %s, %s, 'answer.committed', '{\"text\": \"Five.\"}')", (ws, cid, seq, rid))
        # a person's own token never writes the tables at all
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with as_person(c, owner, ws):
                c.execute("insert into public.kalmex_request_answers (request_id, user_id, conversation_id, kind, text, "
                          "written_by) values (%s, %s, %s, 'answer', 'Five.', 'conversation')", (rid, ws, cid))
        # and an answer the record functions would allow again is the stored one (replay), never a second
        with as_person(c, owner, ws):
            assert call(c, 'kalmex_request_answer', ws, rid, {'kind': 'answer', 'text': 'Four.'})['replay'] is True


# ------------------------------------------------------------------ replay, crash, order

def test_a_replayed_send_is_the_same_request(team):
    s, ws, owner, cid = team['s'], team['ws'], team['owner'], team['owner_chat']
    cid = new_chat(s, team['owner'], ws)
    with db(s) as c:
        rid, first = begin(c, owner, ws, cid, 'Replay me')
        _, again = begin(c, owner, ws, cid, 'Replay me', rid)
        assert again['replay'] is True and again['seq'] == first['seq']
        with pytest.raises(psycopg.errors.UniqueViolation):
            begin(c, owner, ws, cid, 'Another message under the same id', rid)
        assert c.execute('select count(*) from public.kalmex_requests where id = %s', (rid,)).fetchone()[0] == 1
        assert c.execute('select count(*) from public.kalmex_chat_turns where id = %s', (rid,)).fetchone()[0] == 1
        assert len([e for e in events(c, cid, rid) if e[1] == 'request.received']) == 1


def test_a_crash_between_the_answer_and_its_commit_leaves_nothing_and_the_retry_stores_it_once(team):
    s, ws, owner, cid = team['s'], team['ws'], team['owner'], team['owner_chat']
    cid = new_chat(s, team['owner'], ws)
    with db(s) as c:
        rid, _ = begin(c, owner, ws, cid, 'Crash test')
    dying = db(s)
    dying.autocommit = False
    call(dying, 'kalmex_request_answer', ws, rid, {'kind': 'answer', 'text': 'Written, never committed.'})
    dying.close()                              # the process dies before its commit
    with db(s) as c:
        assert c.execute('select count(*) from public.kalmex_request_answers where request_id = %s', (rid,)).fetchone()[0] == 0
        assert not [e for e in events(c, cid, rid) if e[1] == 'answer.committed']
        assert c.execute('select state from public.kalmex_requests where id = %s', (rid,)).fetchone()[0] == 'received'
        call(c, 'kalmex_request_answer', ws, rid, {'kind': 'answer', 'text': 'The answer.'})
        got = [e for e in events(c, cid, rid) if e[1] == 'answer.committed']
        assert len(got) == 1 and got[0][3]['text'] == 'The answer.'
        assert turn(c, rid) == ('done', 'The answer.')


def test_events_of_a_chat_have_no_gap_under_concurrent_writers_and_a_gap_is_refused(team):
    s, ws, owner = team['s'], team['ws'], team['owner']
    cid = new_chat(s, owner, ws)
    errors, barrier = [], threading.Barrier(4)   # 4: the most requests one chat may have waiting (busy)

    def writer(n):
        try:
            with db(s) as c:
                barrier.wait()
                for k in range(3):
                    rid, _ = begin(c, owner, ws, cid, f'Message {n}.{k}')
                    call(c, 'kalmex_request_answer', ws, rid, {'kind': 'answer', 'text': f'Reply {n}.{k}'})
        except Exception as exc:  # noqa: BLE001
            errors.append(str(exc))
    threads = [threading.Thread(target=writer, args=(n,)) for n in range(4)]
    [t.start() for t in threads]
    [t.join(120) for t in threads]
    assert not errors, errors
    with db(s) as c:
        seqs = [r[0] for r in c.execute('select seq from public.kalmex_request_events where conversation_id = %s '
                                        'order by seq', (cid,)).fetchall()]
        assert seqs == list(range(1, len(seqs) + 1)) and len(seqs) == 4 * 3 * 4
        reqs = [r[0] for r in c.execute('select seq from public.kalmex_requests where conversation_id = %s order by seq',
                                        (cid,)).fetchall()]
        assert reqs == list(range(1, 13))
        for n in range(4):
            begin(c, owner, ws, cid, f'Waiting {n}')
        with pytest.raises(psycopg.errors.lookup('53400'), match='busy'):      # a fifth waiting request: busy
            begin(c, owner, ws, cid, 'One too many')
        with pytest.raises(psycopg.errors.CheckViolation):
            c.execute("insert into public.kalmex_request_events (user_id, conversation_id, seq, type) "
                      "values (%s, %s, %s, 'notice')", (ws, cid, seqs[-1] + 2))


# ------------------------------------------------------------------ states and the mirror

def test_every_arrow_the_state_machine_has_not_is_refused(team):
    s, ws, owner, cid = team['s'], team['ws'], team['owner'], team['owner_chat']
    cid = new_chat(s, team['owner'], ws)
    with db(s) as c:
        rid, _ = begin(c, owner, ws, cid)
        for state in ('answered', 'done'):
            with pytest.raises(psycopg.errors.CheckViolation):
                c.execute('update public.kalmex_requests set state = %s, outcome = %s where id = %s',
                          (state, 'answer', rid))
        with pytest.raises(psycopg.errors.CheckViolation):
            c.execute("update public.kalmex_requests set state = 'stopped' where id = %s", (rid,))
        call(c, 'kalmex_request_answer', ws, rid, {'kind': 'answer', 'text': 'Done.',
                                                   'routing': {'reason': 'conversation_fixed'}})
        for state in ('received', 'working', 'failed', 'done'):
            with pytest.raises(psycopg.errors.CheckViolation):
                c.execute('update public.kalmex_requests set state = %s where id = %s', (state, rid))
        with pytest.raises(psycopg.errors.CheckViolation):
            c.execute("update public.kalmex_requests set outcome = 'ask' where id = %s", (rid,))
        with pytest.raises(psycopg.errors.CheckViolation):
            c.execute("update public.kalmex_requests set routing = '{\"reason\": \"other\"}' where id = %s", (rid,))
        c.execute("update public.kalmex_requests set routing = routing || '{\"work\": {\"option\": \"m\"}}' "
                  "where id = %s", (rid,))           # a work item may add routing.work
        # delegate: the ack once, the work done only with its answer, no arrow back
        rid2, _ = begin(c, owner, ws, cid, 'Quick work please')
        wid = delegate(c, owner, ws, rid2, kind='quick', executor='inline')['work_item_id']
        with pytest.raises(psycopg.errors.CheckViolation):
            c.execute("update public.kalmex_requests set ack = 'Another ack.' where id = %s", (rid2,))
        with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState):
            engine(c, ws, wid, {'state': 'done'})
        with pytest.raises(psycopg.errors.CheckViolation):
            c.execute("update public.kalmex_work_items set state = 'done' where id = %s", (wid,))
        engine(c, ws, wid, {'state': 'running'})
        # B4: the engine's function refuses a move that is not its own (55000) before the table's rule would (23514)
        with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState):
            engine(c, ws, wid, {'state': 'queued'})
        with pytest.raises(psycopg.errors.CheckViolation):
            c.execute("update public.kalmex_work_items set state = 'queued' where id = %s", (wid,))
        with pytest.raises(psycopg.errors.CheckViolation):
            c.execute("update public.kalmex_work_items set title = 'A\nB' where id = %s", (wid,))
        for bad in ('ab', 'x' * 81):
            with pytest.raises(psycopg.errors.CheckViolation):
                begin_and = begin(c, owner, ws, cid, f'Title {bad[:5]}')[0]
                delegate(c, owner, ws, begin_and, bad)


def test_the_turn_mirrors_the_request_after_every_path(team):
    s, ws, owner, cid = team['s'], team['ws'], team['owner'], team['owner_chat']
    cid = new_chat(s, team['owner'], ws)
    with db(s) as c:
        a, _ = begin(c, owner, ws, cid, 'Mirror an answer')
        assert turn(c, a) == ('working', '')
        call(c, 'kalmex_request_outcome', ws, a, {'outcome': 'ask', 'answer': {'text': 'Which month?'}})
        assert turn(c, a) == ('done', 'Which month?')
        d, _ = begin(c, owner, ws, cid, 'Mirror a delegate')
        wid = delegate(c, owner, ws, d, kind='quick', executor='inline')['work_item_id']
        assert turn(c, d) == ('done', 'I am on it.')
        engine(c, ws, wid, {'state': 'running'})
        work_answer(c, ws, wid, {'kind': 'result', 'text': 'Three tenders.'})
        assert turn(c, d) == ('done', 'I am on it.\n\nThree tenders.')
        st, _ = begin(c, owner, ws, cid, 'Mirror a stop')
        wid = delegate(c, owner, ws, st, kind='quick', executor='inline')['work_item_id']
        engine(c, ws, wid, {'state': 'running'})
        with as_person(c, owner, ws):
            assert call(c, 'kalmex_work_stop', ws, wid)['stopping'] is True
        engine(c, ws, wid, {'state': 'stopped', 'reason_code': 'stopped_by_person'})
        assert turn(c, st) == ('done', 'I am on it.')
        # the work's stopped answer through the engine's own writer (S18 - TRUTH-SCOPE fix round 1: the B3 answer
        # takes no work answer from a caller)
        call(c, 'kalmex_work_answer', ws, wid, lease_of(c, ws, wid),
             {'kind': 'stopped', 'text': 'Stopped after step 1.'})
        assert turn(c, st) == ('done', 'I am on it.\n\nStopped after step 1.')
        f1, _ = begin(c, owner, ws, cid, 'Mirror a failure')
        call(c, 'kalmex_request_fail', ws, f1, {'code': 'provider_down', 'plain_key': 'failed',
                                                'text': 'This reply did not finish.'})
        assert turn(c, f1) == ('failed', 'This reply did not finish.')
        f2, _ = begin(c, owner, ws, cid, 'Mirror a failed work')
        delegate(c, owner, ws, f2)
        call(c, 'kalmex_request_fail', ws, f2, {'code': 'work_failed', 'text': 'x'})
        assert turn(c, f2) == ('failed', 'I am on it.')
        failure = c.execute('select failure from public.kalmex_requests where id = %s', (f1,)).fetchone()[0]
        assert failure == {'code': 'provider_down', 'plain_key': 'failed'}          # typed, never provider text
        if (Path(__file__).resolve().parents[2] / 'tools/acceptance/record_rules.py').is_file():      # the maintainers' own rule book, on top
            from tools.acceptance import record_rules
            with psycopg.connect(s.stack.dsn()) as rc:
                rules = record_rules.new_flow(rc, ws)
            assert all(r['held'] for r in rules), [r for r in rules if not r['held']]


def test_a_worker_items_job_is_only_a_handle(team):
    s, ws, owner, member, cid = team['s'], team['ws'], team['owner'], team['member'], team['owner_chat']
    cid = new_chat(s, team['owner'], ws)
    with db(s) as c:
        rid, _ = begin(c, owner, ws, cid, 'Research bread prices in Europe by country and write a short summary')
        out = delegate(c, owner, ws, rid, 'Bread prices in Europe', brief='A private task text nobody else may read')
        job = c.execute('select kind, request, context from public.kalmex_jobs where id = %s', (out['job_id'],)).fetchone()
        # B4 (DESIGN 7): the handle holds nothing at all, not even the work item's id
        assert job == ('work_item', 'work item', {})
        c.execute("update public.kalmex_jobs set status = 'completed', finished_at = now() where id = %s", (out['job_id'],))
        assert c.execute('select count(*) from public.kalmex_chat_results where job_id = %s', (out['job_id'],)).fetchone()[0] == 0
    # and nobody reads it with a person's token (B4: the restrictive rule on handle jobs)
    seen = rest(s, member, ws, f"kalmex_jobs?id=eq.{out['job_id']}&select=*").json()
    assert seen == []
    assert rest(s, owner, ws, f"kalmex_jobs?id=eq.{out['job_id']}&select=*").json() == []


def test_the_new_receipt_function_refuses_answer_text_and_streams_all_but_reads(team):
    s, ws, owner, cid = team['s'], team['ws'], team['owner'], team['owner_chat']
    cid = new_chat(s, team['owner'], ws)
    with db(s) as c:
        rid, _ = begin(c, owner, ws, cid, 'Draft an email')
        with pytest.raises(psycopg.errors.InvalidParameterValue):
            call(c, 'kalmex_request_receipt_record', ws, cid, rid, None, None, None, None, f'turn:{rid}:1', {
                'kind': 'background', 'status': 'done', 'action': 'Background work', 'detail': {'answer': 'x'}})
        call(c, 'kalmex_request_receipt_record', ws, cid, rid, None, None, None, None, f'turn:{rid}:read', {
            'kind': 'read', 'status': 'done', 'action': 'Read the calendar', 'detail': {}})
        call(c, 'kalmex_request_receipt_record', ws, cid, rid, None, None, None, None, f'turn:{rid}:draft', {
            'kind': 'draft', 'status': 'done', 'action': 'Drafted an email', 'detail': {'outcome': 'done'}})
        got = [e for e in events(c, cid, rid) if e[1] == 'receipt.recorded']
        assert [e[3]['kind'] for e in got] == ['draft']
        row = c.execute('select request_id, turn_id from public.kalmex_agent_receipts where outcome_key = %s',
                        (f'turn:{rid}:draft',)).fetchone()
        assert [str(x) for x in row] == [rid, rid]
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with as_person(c, owner, ws):
                call(c, 'kalmex_request_receipt_record', ws, cid, rid, None, None, None, None, f'turn:{rid}:2', {
                    'kind': 'draft', 'status': 'done', 'action': 'Forged', 'detail': {}})

    from services.background.job_client import WorkspaceBoundClient
    from services.brain.record import DbRecord
    from services.supabase_client import ScopedClient
    writer = DbRecord(WorkspaceBoundClient(ws, s.stack.url, s.stack.service_key), ws, cid)
    writer.receipt(rid, f'turn:{rid}:blocked', {
        'kind': 'draft', 'status': 'blocked', 'action': 'Draft an email',
        'detail': {'outcome': 'failed', 'reason_code': 'not_connected', 'reason': 'Internal provider detail'}})
    reader = DbRecord(ScopedClient(s.stack.url, s.stack.anon_key, owner.token, ws), ws, cid)
    latest = [e for e in reader.events_after(0) if e['type'] == 'receipt.recorded'][-1]
    assert latest['request_id'] == rid
    assert latest['data']['told'] == {'state': 'blocked', 'outcome': 'failed', 'reason_code': 'not_connected'}
    assert 'Internal provider detail' not in json.dumps(latest['data'])



# ------------------------------------------------------------------ rights (T23) and D3

def test_a_member_reads_and_changes_nothing_of_the_owners_private_chat(team):
    s, ws, owner, member, admin = team['s'], team['ws'], team['owner'], team['member'], team['admin']
    cid = new_chat(s, owner, ws)
    with db(s) as c:
        rid, _ = begin(c, owner, ws, cid, 'My private request')
        out = delegate(c, owner, ws, rid, 'My private work', kind='quick', executor='inline')
        engine(c, ws, out['work_item_id'], {'state': 'running', 'step': {'n': 1, 'title': 'Step one'}})
        for who in (member, admin):
            for t in NEW_TABLES:
                with as_person(c, who, ws):
                    n = c.execute(f'select count(*) from public.{t} where user_id = %s', (ws,)).fetchone()[0]
                    mine = c.execute(f'select count(*) from public.{t} where conversation_id = %s', (cid,)).fetchone()[0]
                assert mine == 0, (t, who.email)
            for t in NEW_TABLES:
                r = rest(s, who, ws, f'{t}?conversation_id=eq.{cid}&select=*')
                assert r.status_code == 200 and r.json() == [], (t, r.text[:200])
                r = rest(s, who, ws, f'{t}?conversation_id=eq.{cid}', method='DELETE')
                assert r.status_code in (401, 403) or r.json() == [], (t, r.status_code, r.text[:200])
            for fn, args in (('kalmex_request_answer', (ws, rid, {'kind': 'answer', 'text': 'Forged.'})),
                             ('kalmex_request_fail', (ws, rid, {'code': 'x'})),
                             ('kalmex_request_live', (ws, rid, 'answer', 'Forged words', 'conversation')),
                             ('kalmex_work_steer', (ws, out['work_item_id'], 'forged')),
                             ('kalmex_request_begin', (ws, cid, str(uuid.uuid4()), 'Forged', None, None)),
                             ('kalmex_request_event', (ws, cid, None, 'notice', {'code': 'x'}))):
                with pytest.raises(psycopg.errors.InsufficientPrivilege, match=REFUSED):
                    with as_person(c, who, ws):
                        call(c, fn, *args)
            # B4: the engine's update is the server's, with its lease: no person may call it at all
            for args in ((ws, out['work_item_id'], {'spent_usd': 99}),
                         (ws, out['work_item_id'], str(uuid.uuid4()), {'state': 'stopped'})):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with as_person(c, who, ws):
                        call(c, 'kalmex_work_update', *args)
        # owner, admin and member read their own business only: B's owner reads 0 rows of A in every new table
        for t in NEW_TABLES:
            with as_person(c, team['other'], team['other_ws']):
                assert c.execute(f'select count(*) from public.{t} where user_id = %s', (ws,)).fetchone()[0] == 0
            assert rest(s, team['other'], team['other_ws'], f'{t}?user_id=eq.{ws}&select=user_id').json() == []
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with as_person(c, team['other'], team['other_ws']):
                call(c, 'kalmex_request_answer', ws, rid, {'kind': 'answer', 'text': 'Forged.'})
        assert c.execute('select live_text from public.kalmex_requests where id = %s', (rid,)).fetchone()[0] is None
        assert float(c.execute('select spent_usd from public.kalmex_work_items where id = %s',
                               (out['work_item_id'],)).fetchone()[0]) == 0


def test_d3_the_owner_and_an_admin_see_blind_work_and_may_stop_it(team):
    s, ws, owner, admin, member, mcid = (team['s'], team['ws'], team['owner'], team['admin'], team['member'],
                                         team['member_chat'])
    with db(s) as c:
        rid, _ = begin(c, member, ws, mcid, 'My private research on salaries')
        out = delegate(c, member, ws, rid, 'Salary research', kind='quick', executor='inline')
        wid = out['work_item_id']
        engine(c, ws, wid, {'state': 'running'})
        # B4: spent grows only by settled charges (kalmex_work_settle); the table's owner sets it as a settlement would
        c.execute('update public.kalmex_work_items set spent_usd = 0.42 where id = %s', (wid,))
        # B4 (DESIGN 7): the reference is the random stop token (work_secrets), named stop_token
        token = c.execute('select stop_token from kalmex_private.work_secrets where work_item_id = %s', (wid,)).fetchone()[0]
        assert len(token) == 64
        item = {'stop_ref': token}
        with pytest.raises(psycopg.errors.InsufficientPrivilege):     # nor the owner by its id (fix round 3)
            with as_person(c, owner, ws):
                call(c, 'kalmex_work_stop', ws, wid)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):     # a member may not stop it by its reference
            with as_person(c, member, ws):
                call(c, 'kalmex_work_stop_ref', ws, item['stop_ref'])
        with pytest.raises(psycopg.errors.InsufficientPrivilege):     # nor another business's owner
            with as_person(c, team['other'], team['other_ws']):
                call(c, 'kalmex_work_stop_ref', team['other_ws'], item['stop_ref'])
        with as_person(c, owner, ws):
            stopped = call(c, 'kalmex_work_stop_ref', ws, item['stop_ref'])
        assert stopped['stopping'] is True and stopped['state'] == 'running' and 'id' not in stopped
        # another member may not stop it (here: the admin's own work, stopped by the member)
        arid, _ = begin(c, admin, ws, new_chat(s, admin, ws), 'Admin work')
        awid = delegate(c, admin, ws, arid, 'Admin work')['work_item_id']
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with as_person(c, member, ws):
                call(c, 'kalmex_work_stop', ws, awid)
        with as_person(c, admin, ws):
            assert call(c, 'kalmex_work_stop', ws, awid)['state'] == 'stopped'      # queued work ends at once


def test_a_request_whose_writer_is_gone_fails_and_never_blocks_the_chat(team):
    """No save for 45 s (neither words nor the 5 s heartbeat): the next request of the chat fails it first, with its
    turn and its event, so a chat is never held by a dead writer and never ends in a dead end without Retry."""
    s, ws, owner = team['s'], team['ws'], team['owner']
    cid = new_chat(s, owner, ws)
    with db(s) as c:
        dead, _ = begin(c, owner, ws, cid, 'The writer of this one dies')
        alive, _ = begin(c, owner, ws, cid, 'This one is still being written')
        call(c, 'kalmex_request_live', ws, alive, 'answer', 'Still writing', 'conversation')
        c.execute("update public.kalmex_requests set live_at = now() - interval '2 minutes', "
                  "writer_at = now() - interval '2 minutes' where id = %s", (dead,))
        begin(c, owner, ws, cid, 'A new message')
        assert c.execute('select state, failure from public.kalmex_requests where id = %s', (dead,)).fetchone() == (
            'failed', {'code': 'writer_gone', 'plain_key': 'failed'})
        assert c.execute('select state from public.kalmex_requests where id = %s', (alive,)).fetchone()[0] == 'received'
        assert turn(c, dead)[0] == 'failed'
        assert [e[3]['state'] for e in events(c, cid, dead) if e[1] == 'request.state'] == ['failed']
