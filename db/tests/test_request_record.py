"""The request record: the rules the database itself holds, on a database built with
the grants they give.

  one answer      eight writers racing one message's answer, and one writer's two commits under its lease: exactly one
                  answer row, one answer.committed event, one mirror; a planted second insert, update or delete fails
  replay          the same send again is the same request (one row, one turn, one request.received); another message
                  under that id is refused
  crash           a transaction that dies after the answer was written and before it committed leaves nothing; the
                  next attempt stores it once, with its events (stored and streamed are one transaction)
  order           events of a chat are gapless under concurrent writers; a gap is refused by the database
  states          a message goes from received to answered or failed, by no other arrow; answered only with the answer;
                  the outcome and the routing are written once
  mirror          the turn row after every path: an answer, a question, a fail
  receipts        the new receipt function refuses answer text and is the server's only; reads are not streamed
  rights          as owner, admin and member with the schema's grants: a member reads and changes 0 rows of the
                  owner's private chat in every new table, directly and through the data API, and 0 of another
                  business
"""
from __future__ import annotations

import json
import threading
import uuid
from contextlib import contextmanager

import httpx
import psycopg
import pytest

from db.tests import record_rules

NEW_TABLES = ('kalmex_requests', 'kalmex_request_answers', 'kalmex_request_outputs', 'kalmex_request_events')
REFUSED = 'not found in this business'


def db(s):
    return psycopg.connect(s.stack.dsn(), autocommit=True)


@contextmanager
def as_person(c, person, ws):
    """One transaction as the signed-in person, naming the business."""
    with c.transaction():
        c.execute('set local role authenticated')
        c.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(person.claims),))
        c.execute("select set_config('request.headers', %s, true)", (json.dumps({'x-kalmex-workspace': ws}),))
        yield c


@contextmanager
def as_server(c, ws):
    """One transaction as the server role for the business the request names (a ServerFunctionRequest)."""
    with c.transaction():
        c.execute('set local role service_role')
        c.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps({'role': 'service_role'}),))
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


def waiting_card(c, ws, cid, author, turn=None, card=None, status='pending') -> str:
    """A card of the chat that waits for its author, as the database holds it."""
    return str(c.execute(
        "insert into public.kalmex_chat_approvals (id, user_id, conversation_id, turn_id, author_id, kind, title, status, "
        "expires_at, payload) values (%s, %s, %s, %s, %s, 'mind.act', 'Save task', %s, now() + interval '1 hour', '{}') "
        'returning id', (card or str(uuid.uuid4()), ws, cid, turn, str(author.user_id), status)).fetchone()[0])


def card_event(ws, card, type_='action.opened', event_id=None, **data) -> tuple:
    """The call that writes a card's event in its chat: the one event a person writes themselves."""
    return 'kalmex_mind_action_event', ws, card, type_, {'action_id': card, **data}, event_id or str(uuid.uuid4())


def hold(c, person, ws, cid, message='What is two plus two?', rid=None):
    """A message its writer holds, as the server's begin trip takes it: its id and the writer's lease."""
    rid = rid or str(uuid.uuid4())
    with as_server(c, ws):
        got = call(c, 'kalmex_front_begin', ws, cid, rid, message, None, None, None, 'the-writer', str(person.user_id), 150)
    assert got['writer'] == 'yours', got['writer']
    return rid, got['lease']


def commit(c, person, ws, rid, lease, text='Done.', outcome='answer', **more):
    """The one outcome of a message its writer holds, as the chat stores every answer."""
    with as_person(c, person, ws):
        return call(c, 'kalmex_request_outcome_v4', ws, rid, {'outcome': outcome, 'answer': {'text': text}, **more}, lease)


def events(c, cid, rid=None):
    q = 'select seq, type, request_id, data from public.kalmex_request_events where conversation_id = %s'
    rows = c.execute(q + ' order by seq', (cid,)).fetchall()
    return [r for r in rows if rid is None or str(r[2]) == str(rid)]


def turn(c, rid):
    return c.execute('select status, reply from public.kalmex_chat_turns where id = %s', (rid,)).fetchone()


# ------------------------------------------------------------------ one answer

def test_eight_writers_racing_the_answer_store_and_stream_exactly_one(team):
    s, ws, owner = team['s'], team['ws'], team['owner']
    cid = new_chat(s, owner, ws)
    with db(s) as c:
        rid, _ = begin(c, owner, ws, cid, 'Send its report to my email at 1 am')
    results, start = [], threading.Barrier(8)

    def writer(n):
        with db(s) as c:                     # each a writer of its own, bound to the business (trusted)
            start.wait()
            try:
                results.append(('ok', call(c, 'kalmex_request_answer', ws, rid, {'kind': 'answer', 'text': f'Answer number {n}.'})))
            except psycopg.Error as exc:
                results.append(('refused', str(exc).splitlines()[0]))
    threads = [threading.Thread(target=writer, args=(n,)) for n in range(8)]
    [t.start() for t in threads]
    [t.join(60) for t in threads]
    assert sum(1 for r in results if r[0] == 'ok') == 1 and len(results) == 8, results
    assert all('already has its answer' in r[1] for r in results if r[0] == 'refused'), results
    with db(s) as c:
        assert c.execute('select count(*) from public.kalmex_request_answers where request_id = %s', (rid,)).fetchone()[0] == 1
        streamed = [e for e in events(c, cid, rid) if e[1] == 'answer.committed']
        assert len(streamed) == 1
        text = c.execute('select text from public.kalmex_request_answers where request_id = %s', (rid,)).fetchone()[0]
        assert streamed[0][3]['text'] == text and turn(c, rid) == ('done', text)
        assert c.execute('select state from public.kalmex_requests where id = %s', (rid,)).fetchone()[0] == 'answered'


def test_two_commits_of_the_one_writer_still_give_one_answer(team):
    s, ws, owner = team['s'], team['ws'], team['owner']
    cid = new_chat(s, owner, ws)
    with db(s) as c:
        rid, lease = hold(c, owner, ws, cid, 'Hello there')
    barrier, results = threading.Barrier(2), []

    def answer(text):
        with db(s) as c:
            barrier.wait()
            try:
                results.append(commit(c, owner, ws, rid, lease, text))
            except psycopg.Error as exc:
                results.append(str(exc).splitlines()[0])
    threads = [threading.Thread(target=answer, args=(t,)) for t in ('Hi.', 'Hello.')]
    [t.start() for t in threads]
    [t.join(60) for t in threads]
    assert sum(isinstance(r, dict) for r in results) == 1 and len(results) == 2, results
    with db(s) as c:
        assert len([e for e in events(c, cid, rid) if e[1] == 'answer.committed']) == 1


def test_a_planted_second_answer_fails_in_the_database(team):
    s, ws, owner, cid = team['s'], team['ws'], team['owner'], team['owner_chat']
    cid = new_chat(s, team['owner'], ws)
    with db(s) as c:
        rid, _ = begin(c, owner, ws, cid)
        with as_person(c, owner, ws):
            call(c, 'kalmex_request_answer', ws, rid, {'kind': 'answer', 'text': 'Four.'})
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
                      "values (%s, %s, %s, 'action.changed')", (ws, cid, seqs[-1] + 2))


# ------------------------------------------------------------------ states and the mirror

def test_every_arrow_the_state_machine_has_not_is_refused(team):
    s, ws, owner = team['s'], team['ws'], team['owner']
    cid = new_chat(s, owner, ws)
    with db(s) as c:
        rid, _ = begin(c, owner, ws, cid)
        for state in ('answered', 'done'):
            with pytest.raises(psycopg.errors.CheckViolation):
                c.execute('update public.kalmex_requests set state = %s, outcome = %s where id = %s',
                          (state, 'answer', rid))
        for state in ('working', 'stopped'):              # nothing hands a message on
            with pytest.raises(psycopg.errors.CheckViolation):
                c.execute("update public.kalmex_requests set state = %s where id = %s", (state, rid))
        for outcome in ('delegate', 'control'):
            with pytest.raises(psycopg.errors.CheckViolation):
                c.execute("update public.kalmex_requests set outcome = %s where id = %s", (outcome, rid))
        call(c, 'kalmex_request_answer', ws, rid, {'kind': 'answer', 'text': 'Done.',
                                                   'routing': {'reason': 'conversation_fixed'}})
        for state in ('received', 'working', 'failed', 'done', 'stopped'):
            with pytest.raises(psycopg.errors.CheckViolation):
                c.execute('update public.kalmex_requests set state = %s where id = %s', (state, rid))
        with pytest.raises(psycopg.errors.CheckViolation):
            c.execute("update public.kalmex_requests set outcome = 'ask' where id = %s", (rid,))
        with pytest.raises(psycopg.errors.CheckViolation):
            c.execute("update public.kalmex_requests set routing = '{\"reason\": \"other\"}' where id = %s", (rid,))
        c.execute("update public.kalmex_requests set routing = routing || '{\"measured\": true}' "
                  "where id = %s", (rid,))           # a part may be added later
        # a failed message ended too: no arrow back, and no late answer
        failed, _ = begin(c, owner, ws, cid, 'This one fails')
        call(c, 'kalmex_request_fail', ws, failed, {'code': 'provider_down'})
        for state in ('received', 'working', 'answered', 'done', 'stopped'):
            with pytest.raises(psycopg.errors.CheckViolation):
                c.execute('update public.kalmex_requests set state = %s where id = %s', (state, failed))
        with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState):
            call(c, 'kalmex_request_answer', ws, failed, {'kind': 'answer', 'text': 'Too late.'})


def test_the_turn_mirrors_the_request_after_every_path(team):
    s, ws, owner = team['s'], team['ws'], team['owner']
    cid = new_chat(s, owner, ws)
    with db(s) as c:
        a, lease = hold(c, owner, ws, cid, 'Mirror a question')
        assert turn(c, a) == ('working', '')
        commit(c, owner, ws, a, lease, 'Which month?', 'ask')
        assert turn(c, a) == ('done', 'Which month?')
        d, lease = hold(c, owner, ws, cid, 'Mirror an answer')
        assert turn(c, d) == ('working', '')
        commit(c, owner, ws, d, lease, 'Three tenders.')
        assert turn(c, d) == ('done', 'Three tenders.')
        f1, _ = begin(c, owner, ws, cid, 'Mirror a failure')
        call(c, 'kalmex_request_fail', ws, f1, {'code': 'provider_down', 'plain_key': 'failed',
                                                'text': 'This reply did not finish.'})
        assert turn(c, f1) == ('failed', 'This reply did not finish.')
        f2, lease = hold(c, owner, ws, cid, "Mirror the writer's own failure")
        with as_person(c, owner, ws):
            call(c, 'kalmex_request_fail', ws, f2, {'code': 'front_timeout', 'plain_key': 'failed', 'text': 'No answer came.'}, lease)
        assert turn(c, f2) == ('failed', 'No answer came.')
        failure = c.execute('select failure from public.kalmex_requests where id = %s', (f1,)).fetchone()[0]
        assert failure == {'code': 'provider_down', 'plain_key': 'failed'}          # typed, never provider text
        with psycopg.connect(s.stack.dsn()) as rc:
            rules = record_rules.read(rc, ws)
        assert all(r['held'] for r in rules), [r for r in rules if not r['held']]


def test_the_new_receipt_function_refuses_answer_text_and_streams_all_but_reads(team):
    s, ws, owner, cid = team['s'], team['ws'], team['owner'], team['owner_chat']
    cid = new_chat(s, team['owner'], ws)
    with db(s) as c:
        rid, _ = begin(c, owner, ws, cid, 'Draft an email')
        with pytest.raises(psycopg.errors.InvalidParameterValue):
            call(c, 'kalmex_request_receipt_record', ws, cid, rid, None, None, f'turn:{rid}:1', {
                'kind': 'background', 'status': 'done', 'action': 'Background work', 'detail': {'answer': 'x'}})
        call(c, 'kalmex_request_receipt_record', ws, cid, rid, None, None, f'turn:{rid}:read', {
            'kind': 'read', 'status': 'done', 'action': 'Read the calendar', 'detail': {}})
        call(c, 'kalmex_request_receipt_record', ws, cid, rid, None, None, f'turn:{rid}:draft', {
            'kind': 'draft', 'status': 'done', 'action': 'Drafted an email', 'detail': {'outcome': 'done'}})
        got = [e for e in events(c, cid, rid) if e[1] == 'receipt.recorded']
        assert [e[3]['kind'] for e in got] == ['draft']
        row = c.execute('select request_id, turn_id from public.kalmex_agent_receipts where outcome_key = %s',
                        (f'turn:{rid}:draft',)).fetchone()
        assert [str(x) for x in row] == [rid, rid]
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with as_person(c, owner, ws):
                call(c, 'kalmex_request_receipt_record', ws, cid, rid, None, None, f'turn:{rid}:2', {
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



# ------------------------------------------------------------------ rights

def test_a_member_reads_and_changes_nothing_of_the_owners_private_chat(team):
    s, ws, owner, member, admin = team['s'], team['ws'], team['owner'], team['member'], team['admin']
    cid = new_chat(s, owner, ws)
    with db(s) as c:
        done, _ = begin(c, owner, ws, cid, 'My private report')
        call(c, 'kalmex_request_output_put', ws, done, {'kind': 'document', 'title': 'My private document'})
        call(c, 'kalmex_request_answer', ws, done, {'kind': 'answer', 'text': 'My private answer.'})
        rid, lease = hold(c, owner, ws, cid, 'My private request')
        card = waiting_card(c, ws, cid, owner, rid)
        for t in NEW_TABLES:                      # every table holds rows of this chat, and its author reads them
            with as_person(c, owner, ws):
                assert c.execute(f'select count(*) from public.{t} where conversation_id = %s', (cid,)).fetchone()[0] > 0, t
        for who in (member, admin):
            for t in NEW_TABLES:
                with as_person(c, who, ws):
                    mine = c.execute(f'select count(*) from public.{t} where conversation_id = %s', (cid,)).fetchone()[0]
                assert mine == 0, (t, who.email)
            for t in NEW_TABLES:
                r = rest(s, who, ws, f'{t}?conversation_id=eq.{cid}&select=*')
                assert r.status_code == 200 and r.json() == [], (t, r.text[:200])
                r = rest(s, who, ws, f'{t}?conversation_id=eq.{cid}', method='DELETE')
                assert r.status_code in (401, 403) or r.json() == [], (t, r.status_code, r.text[:200])
            for fn, args in (('kalmex_request_answer', (ws, rid, {'kind': 'answer', 'text': 'Forged.'})),
                             ('kalmex_request_outcome_v4', (ws, rid, {'outcome': 'answer', 'answer': {'text': 'Forged.'}}, lease)),
                             ('kalmex_request_fail', (ws, rid, {'code': 'x'})),
                             ('kalmex_request_fail', (ws, rid, {'code': 'x'}, lease)),
                             ('kalmex_request_live', (ws, rid, 'answer', 'Forged words', 'conversation')),
                             ('kalmex_request_live', (ws, rid, 'answer', 'Forged words', 'conversation', lease, 1)),
                             ('kalmex_request_begin', (ws, cid, str(uuid.uuid4()), 'Forged', None, None)),
                             (card_event(ws, card)[0], card_event(ws, card)[1:])):
                with pytest.raises(psycopg.errors.InsufficientPrivilege, match=REFUSED):
                    with as_person(c, who, ws):
                        call(c, fn, *args)
        # owner, admin and member read their own business only: B's owner reads 0 rows of A in every new table
        for t in NEW_TABLES:
            with as_person(c, team['other'], team['other_ws']):
                assert c.execute(f'select count(*) from public.{t} where user_id = %s', (ws,)).fetchone()[0] == 0
            assert rest(s, team['other'], team['other_ws'], f'{t}?user_id=eq.{ws}&select=user_id').json() == []
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with as_person(c, team['other'], team['other_ws']):
                call(c, 'kalmex_request_answer', ws, rid, {'kind': 'answer', 'text': 'Forged.'})
        assert c.execute('select state, live_text from public.kalmex_requests where id = %s', (rid,)).fetchone() == ('received', None)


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
