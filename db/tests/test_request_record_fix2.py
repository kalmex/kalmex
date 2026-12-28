"""B3 fix round 2 on the database (the independent check of 14 Nov: X1 and the items 1, 2, 10 and 12), with the test site's
grants (the `team` of test_request_record.py).

  live words      a save of the conversation's words after its outcome (the delegate's ack, or an answer) keeps
                  nothing, also when it reaches the database while the commit is still open: it waits for the commit's
                  row lock and then finds the state moved on. The work's words are kept only while it runs, and never
                  after its answer.
  lock order      a new message's begin and the writer of a stale request of the same chat never deadlock: the sweep
                  skips a row that is locked (its writer is answering it); the late answer is stored once
  rights          the server's own role cannot insert, update or delete an answer or an event (CONTRACT 1.3 point 2);
                  the record functions still write both
  begin           returns the state and whether an earlier request of the chat still waits, so the writer reads
                  nothing more before its first words; one round trip where there were three
  guards          part 18 is exactly what the generator writes (kalmex_request_live has its writer argument)
"""
from __future__ import annotations

import json
import statistics
import threading
import time
import uuid

import httpx
import psycopg
import pytest

from db import migrate
from db.tests.test_request_record import (as_person, begin, call, db, delegate, engine, lease_of,  # noqa: F401
                                          new_chat, team, work_answer)

ACK = 'I will search the tenders now.'


def _row(c, rid):
    return c.execute('select state, ack, live_part, live_text from public.kalmex_requests where id = %s',
                     (rid,)).fetchone()


# ------------------------------------------------------------------ live words (X1)

def test_a_live_save_after_a_delegate_commit_keeps_nothing_and_the_works_words_only_while_it_runs(team):
    s, ws, owner = team['s'], team['ws'], team['owner']
    cid = new_chat(s, owner, ws)
    with db(s) as c:
        rid, _ = begin(c, owner, ws, cid, 'Find the solar tenders')
        with as_person(c, owner, ws):
            assert call(c, 'kalmex_request_live', ws, rid, 'answer', ACK, 'conversation')['saved'] is True
        wid = delegate(c, owner, ws, rid, 'Solar tenders in Israel', kind='quick', executor='inline')['work_item_id']
        with as_person(c, owner, ws):
            # the writer's last heartbeat after its commit: not kept, in either part
            assert call(c, 'kalmex_request_live', ws, rid, 'answer', ACK, 'conversation')['saved'] is False
            assert call(c, 'kalmex_request_live', ws, rid, 'ack', ACK, 'conversation')['saved'] is False
            # the work's words are not the conversation's: kept only while the work runs
            assert call(c, 'kalmex_request_live', ws, rid, 'answer', 'Found', 'work')['saved'] is False   # queued
        assert _row(c, rid) == ('working', 'I am on it.', None, None)
        engine(c, ws, wid, {'state': 'running'})            # B4: the engine's write, with its lease
        with as_person(c, owner, ws):
            assert call(c, 'kalmex_request_live', ws, rid, 'answer', 'Found 3', 'work')['saved'] is True
            assert call(c, 'kalmex_request_live', ws, rid, 'ack', 'Found 3', 'work')['saved'] is False
            with pytest.raises(psycopg.errors.InvalidParameterValue):
                call(c, 'kalmex_request_live', ws, rid, 'answer', 'x', 'someone')
        work_answer(c, ws, wid, {'kind': 'result', 'text': 'Found 3 tenders.'})     # B4: only the engine writes it
        with as_person(c, owner, ws):
            assert call(c, 'kalmex_request_live', ws, rid, 'answer', 'Found 3 more', 'work')['saved'] is False
        assert _row(c, rid)[2:] == (None, None)
        # an answer outcome: the same
        rid2, _ = begin(c, owner, ws, cid, 'What is two plus two?')
        with as_person(c, owner, ws):
            call(c, 'kalmex_request_live', ws, rid2, 'answer', 'Four', 'conversation')
            call(c, 'kalmex_request_outcome', ws, rid2, {'outcome': 'answer', 'answer': {'text': 'Four.'}})
            assert call(c, 'kalmex_request_live', ws, rid2, 'answer', 'Four', 'conversation')['saved'] is False
        assert _row(c, rid2)[0] == 'answered' and _row(c, rid2)[2:] == (None, None)


def test_a_live_save_that_reaches_the_database_during_the_commit_waits_for_it_and_keeps_nothing(team):
    s, ws, owner = team['s'], team['ws'], team['owner']
    cid = new_chat(s, owner, ws)
    with db(s) as c:
        rid, _ = begin(c, owner, ws, cid, 'Find the solar tenders')
    committer = psycopg.connect(s.stack.dsn())
    try:
        committer.execute('set role authenticated')
        committer.execute("select set_config('request.jwt.claims', %s, false)", (json.dumps(owner.claims),))
        committer.execute("select set_config('request.headers', %s, false)", (json.dumps({'x-kalmex-workspace': ws}),))
        committer.execute('select public.kalmex_request_outcome(%s, %s, %s)', (ws, rid, json.dumps(
            {'outcome': 'delegate', 'ack': ACK, 'work': {'title': 'Solar tenders in Israel'}})))   # open, not committed
        got = {}

        def late_save():
            with db(s) as c:
                with as_person(c, owner, ws):
                    got['live'] = call(c, 'kalmex_request_live', ws, rid, 'answer', ACK, 'conversation')
        t = threading.Thread(target=late_save)
        t.start()
        time.sleep(0.8)
        assert t.is_alive(), 'the save did not wait for the commit that holds the request'
        committer.commit()
        t.join(30)
        assert got['live']['saved'] is False
    finally:
        committer.close()
    with db(s) as c:
        assert _row(c, rid) == ('working', ACK, None, None)


# ------------------------------------------------------------------ lock order (items 1 and 12)

def test_a_new_message_and_the_writer_of_a_stale_request_never_deadlock(team):
    """The check's probe: the writer of a request silent for 60 s holds its row (as kalmex_request_answer does before
    it appends its events) while a new message of the chat begins and sweeps stale writers; then the writer answers.
    Before: Postgres found a deadlock and refused the new message (and the route answered 422, final). Now the sweep
    skips the locked row: both go through and the late answer is stored once."""
    s, ws, owner = team['s'], team['ws'], team['owner']
    cid = new_chat(s, owner, ws)
    with db(s) as c:
        rid, _ = begin(c, owner, ws, cid, 'Stale one')
        c.execute("update public.kalmex_requests set live_at = now() - interval '60 seconds', "
                  "writer_at = now() - interval '61 seconds' where id = %s", (rid,))
    a = psycopg.connect(s.stack.dsn())
    res = {}
    try:
        a.execute("select set_config('request.jwt.claims', %s, false)", (json.dumps(owner.claims),))
        a.execute("select set_config('request.headers', %s, false)", (json.dumps({'x-kalmex-workspace': ws}),))
        a.execute('select 1 from public.kalmex_requests where id = %s for update', (rid,)).fetchone()
        a.execute('set role authenticated')

        def new_message():
            try:
                with db(s) as c:
                    res['begin'] = begin(c, owner, ws, cid, 'New one')[1]
            except Exception as exc:  # noqa: BLE001
                res['begin'] = f'error: {type(exc).__name__}: {str(exc).splitlines()[0]}'
        t = threading.Thread(target=new_message)
        t.start()
        time.sleep(1.0)
        res['writer'] = a.execute('select public.kalmex_request_answer(%s, %s, %s)', (ws, rid, json.dumps(
            {'kind': 'answer', 'text': 'Late answer'}))).fetchone()[0]
        a.commit()
        t.join(30)
    finally:
        a.close()
    assert isinstance(res.get('begin'), dict) and res['begin']['state'] == 'received', res
    assert res['writer']['state'] == 'answered', res
    with db(s) as c:
        assert c.execute('select count(*) from public.kalmex_request_answers where request_id = %s', (rid,)).fetchone()[0] == 1
        assert c.execute('select state from public.kalmex_requests where id = %s', (rid,)).fetchone()[0] == 'answered'


# ------------------------------------------------------------------ rights (item 2)

def test_the_servers_role_writes_answers_and_events_only_through_the_record_functions(team):
    s, ws, owner = team['s'], team['ws'], team['owner']
    cid = new_chat(s, owner, ws)
    with db(s) as c:
        rid, _ = begin(c, owner, ws, cid, 'Hello there')
        with as_person(c, owner, ws):
            call(c, 'kalmex_request_outcome', ws, rid, {'outcome': 'answer', 'answer': {'text': 'Hi.'}})
        waiting, _ = begin(c, owner, ws, cid, 'A second message')
        seq = c.execute('select max(seq) + 1 from public.kalmex_request_events where conversation_id = %s', (cid,)).fetchone()[0]
        for what, sql, args in (
                ('insert an answer', 'insert into public.kalmex_request_answers (request_id, user_id, conversation_id, '
                                     'kind, text, written_by) values (%s, %s, %s, %s, %s, %s)',
                 (waiting, ws, cid, 'answer', 'Direct', 'conversation')),
                ('update an answer', 'update public.kalmex_request_answers set text = %s where request_id = %s',
                 ('Changed', rid)),
                ('delete an answer', 'delete from public.kalmex_request_answers where request_id = %s', (rid,)),
                ('insert an event', 'insert into public.kalmex_request_events (user_id, conversation_id, seq, '
                                    "request_id, type, data) values (%s, %s, %s, %s, 'notice', '{}')",
                 (ws, cid, seq, rid)),
                ('update an event', "update public.kalmex_request_events set data = '{}' where conversation_id = %s",
                 (cid,)),
                ('delete an event', 'delete from public.kalmex_request_events where conversation_id = %s', (cid,))):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with c.transaction():
                    c.execute('set local role service_role')
                    c.execute(sql, args)
            assert what
        with c.transaction():                     # the server's role still reads both
            c.execute('set local role service_role')
            assert c.execute('select count(*) from public.kalmex_request_answers where request_id = %s',
                             (rid,)).fetchone()[0] == 1
        # the normal path: the worker (the server's role) answers through the record function
        wid = delegate(c, owner, ws, waiting, 'Solar tenders in Israel', kind='quick', executor='inline')['work_item_id']
        engine(c, ws, wid, {'state': 'running'})
        token = lease_of(c, ws, wid)
        with c.transaction():                     # B4: the engine's own answer, with its lease
            c.execute('set local role service_role')
            got = call(c, 'kalmex_work_answer', ws, wid, token, {'kind': 'result', 'text': 'Done.'})
        assert got['state'] == 'done'
        assert c.execute('select count(*) from public.kalmex_request_answers where conversation_id = %s',
                         (cid,)).fetchone()[0] == 2
        assert [r[0] for r in c.execute("select type from public.kalmex_request_events where request_id = %s "
                                        "and type = 'answer.committed'", (waiting,)).fetchall()] == ['answer.committed']


# ------------------------------------------------------------------ begin says enough to start (item 10)

def test_begin_says_whether_an_earlier_request_still_waits(team):
    s, ws, owner = team['s'], team['ws'], team['owner']
    cid = new_chat(s, owner, ws)
    with db(s) as c:
        first, got = begin(c, owner, ws, cid, 'First')
        assert got['state'] == 'received' and got['earlier_waiting'] is False
        second, got = begin(c, owner, ws, cid, 'Second')
        assert got['earlier_waiting'] is True                    # the first is still waiting and alive
        with as_person(c, owner, ws):
            call(c, 'kalmex_request_outcome', ws, first, {'outcome': 'answer', 'answer': {'text': 'One.'}})
            call(c, 'kalmex_request_outcome', ws, second, {'outcome': 'answer', 'answer': {'text': 'Two.'}})
        _, got = begin(c, owner, ws, cid, 'Third')
        assert got['earlier_waiting'] is False


def test_before_the_first_words_one_round_trip_where_there_were_three(team):
    """Measured through the data API (PostgREST), 30 runs each: before, the route's begin and the adapter's two reads
    (the request again, then whether an earlier one waits); now the route's begin alone. The medians are printed for
    the hand-back."""
    s, ws, owner = team['s'], team['ws'], team['owner']
    cid = new_chat(s, owner, ws)
    h = {'apikey': s.stack.anon_key, 'Content-Type': 'application/json', 'Authorization': f'Bearer {owner.token}',
         'X-Kalmex-Workspace': ws}
    before, after = [], []
    with httpx.Client(base_url=f'{s.stack.url}/rest/v1', headers=h, timeout=30) as http:
        def one(reads: bool) -> float:
            rid = str(uuid.uuid4())
            t0 = time.perf_counter()
            r = http.post('/rpc/kalmex_request_begin', json={'p_user': ws, 'p_conversation': cid, 'p_request': rid,
                                                             'p_message': 'Hello', 'p_origin': None, 'p_origin_ref': None})
            assert r.status_code == 200, r.text
            if reads:
                http.get(f'/kalmex_requests?select=*&user_id=eq.{ws}&conversation_id=eq.{cid}&id=eq.{rid}&limit=1')
                http.get(f'/kalmex_requests?select=id,live_at,created_at&user_id=eq.{ws}&conversation_id=eq.{cid}'
                         f'&state=eq.received&seq=lt.{r.json()["seq"]}')
            took = (time.perf_counter() - t0) * 1000
            assert 'earlier_waiting' in r.json()
            http.post('/rpc/kalmex_request_outcome', json={'p_user': ws, 'p_request': rid,
                                                           'p_outcome': {'outcome': 'answer', 'answer': {'text': 'Hi.'}}})
            return took
        for _ in range(3):
            one(True), one(False)                                # warm up
        for _ in range(30):
            before.append(one(True))
            after.append(one(False))
    b, a = statistics.median(before), statistics.median(after)
    print(f'\n[fix2 speed] before first words: three round trips median {b:.1f} ms (p90 '
          f'{sorted(before)[26]:.1f}), one round trip median {a:.1f} ms (p90 {sorted(after)[26]:.1f})')
    assert a < b


# ------------------------------------------------------------------ the generated guards

@pytest.mark.needs_source('supabase/migrations/20261023000300_workspace_function_guards.sql')
def test_part_18_is_exactly_what_the_generator_writes(cluster):
    from db.tools import function_guards
    part = function_guards.part_numbered(18)
    assert not part.review and 'kalmex_request_live' in part.functions()
    name = 'kalmex_part18_' + uuid.uuid4().hex[:8]
    cluster.create_db(name)
    try:
        dsn = cluster.dsn(name)
        migrate.apply_release(dsn, shim=True, log=lambda *_: None, until=part.until)
        assert function_guards.build(dsn, part) == part.out.read_text(encoding='utf-8'), \
            'part 18 is out of date: python -m db.tools.function_guards --part 18 --dsn <a database up to 20261114120100>'
    finally:
        cluster.drop_db(name)
