"""The one writer of a message, on a database built with every migration and the rights an installation has (the `team` of
test_begin_trip_db.py). Fakes only: the real database functions, called as the server or as the person; no provider, no
model, no network.

  begin    the begin trip reserves its first call through `usage_reserve_own` and refuses a call without a positive amount
  lease    a message is judged by its writer's lease: a beat keeps it, 45 s with no save and no beat end it; a writer
           without the lease, or with one that was taken over, writes nothing
  round    the worker's round (kalmex_work_sweep_v2) never deadlocks with the writer's commit, looks again after its locks,
           answers with its own keys, and serves the server alone and no single business
"""
from __future__ import annotations

import json
import random
import threading
import time
import uuid

import psycopg
import pytest

from db.tests.message_writer import age, answer, answers, ledger, req, role_request, sweep, t5  # noqa: F401
from db.tests.test_begin_trip_db import _as, as_server, lapse, refused, team, trip  # noqa: F401
from db.tests.test_request_record import as_person, call, db, new_chat


# ------------------------------------------------------------------ the begin trip's reservation

def _begin_body(c) -> str:
    rows = c.execute("select p.prosrc from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
                     "where n.nspname = 'kalmex_private' and p.proname = 'kalmex_front_begin'").fetchall()
    assert len(rows) == 1
    return rows[0][0]


def test_the_trip_reserves_through_usage_reserve_own(t5):
    """The trip's body calls `usage_reserve_own`, never the ledger reserve directly; one public guard; a new call id is
    reserved under the message's tag."""
    t = t5
    with db(t['s']) as c:
        body = _begin_body(c)
        assert 'kalmex_private.usage_reserve_own(' in body and 'reserve_kalmex_usage(' not in body
        assert c.execute("select count(*) from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
                         "where n.nspname = 'public' and p.proname = 'kalmex_front_begin'").fetchone()[0] == 1
        cid = new_chat(t['s'], t['owner'], t['ws'])
        rid = str(uuid.uuid4())
        got, sent = trip(c, t, cid, rid, usd=0.02)
        assert got['reserved'] is True and ledger(c, sent['call_id'])[1:3] == (f'turn:{rid}', 'reserved')


@pytest.mark.parametrize('usd', ['missing', 0, '1', -1, 'null'])
def test_front_begin_usd_required(t5, usd):
    """A trip call with no usd, 0, a string, a negative amount or null: 22023, nothing stored, no ledger row."""
    t = t5
    cid = new_chat(t['s'], t['owner'], t['ws'])
    rid, call_id = str(uuid.uuid4()), str(uuid.uuid4())
    body = {'call_id': call_id, 'model': 'claude-sonnet-5-5'}
    if usd != 'missing':
        body['usd'] = None if usd == 'null' else usd
    with db(t['s']) as c:
        def go():
            with as_server(c, t['ws']):
                return call(c, 'kalmex_front_begin', t['ws'], cid, rid, 'Hello', None, None, body, 'h',
                            str(t['owner'].user_id), '150')
        assert refused(go)[0] == '22023'
        assert c.execute('select count(*) from public.kalmex_requests where id = %s', (rid,)).fetchone()[0] == 0
        assert c.execute('select count(*) from public.kalmex_usage_ledger where id = %s', (call_id,)).fetchone()[0] == 0


# ------------------------------------------------------------------ the writer's lease

def test_a_message_whose_writer_beats_is_left_alone_and_its_answer_stands(t5):
    """The first writer's server stopped, the browser sent the message again and the trip gave it to a new writer: while that
    one beats, no round touches the message, and its commit stands."""
    t = t5
    with db(t['s']) as c:
        rid, _, cid, message = role_request(c, t)
        lapse(c, rid)
        got = trip(c, t, cid, rid, usd=None, message=message, holder='h-new')[0]
        assert got['writer'] == 'yours'
        for tick in range(3):
            _as(c, t, 'kalmex_front_beat', t['ws'], rid, got['lease'], False)
            sweep(c)
            assert req(c, rid)[0] == 'received', tick
        assert answer(c, t, rid, got['lease'], 'The new writer answered.')['state'] == 'answered'


def test_the_round_judges_a_message_by_its_writers_beat(t5):
    """A beat keeps the message alive, 45 s with no save and no beat fail it (writer_gone). A message no writer holds keeps
    the same 45 s."""
    t = t5
    with db(t['s']) as c:
        rid, lease, cid, _ = role_request(c, t)
        lapse(c, rid)                                 # a lapsed lease alone is no reason
        sweep(c)
        assert req(c, rid)[0] == 'received'
        age(c, rid)                                   # silent for 50 s, then the writer beats
        _as(c, t, 'kalmex_front_beat', t['ws'], rid, lease, False)
        sweep(c)
        assert req(c, rid)[0] == 'received'
        age(c, rid)                                   # nothing saved and no beat for 50 s: the writer is gone
        sweep(c)
        state, _, _, failure = req(c, rid)
        assert (state, failure['code']) == ('failed', 'writer_gone')
        plain = str(uuid.uuid4())
        with as_person(c, t['owner'], t['ws']):
            call(c, 'kalmex_request_begin', t['ws'], cid, plain, 'Nobody holds this one', None, None)
        sweep(c)
        assert req(c, plain)[0] == 'received'
        age(c, plain)
        sweep(c)
        assert req(c, plain)[0] == 'failed'


def test_a_writer_without_the_lease_is_refused_at_the_write_of_a_held_message(t5):
    """On a message its writer holds, a write that names no lease is refused at the live words and at the answer (55000
    lease), nothing changed; the writer's own answer is the one answer. On a message no writer holds both are taken."""
    t = t5
    ws = t['ws']
    with db(t['s']) as c:
        rid, lease, cid, _ = role_request(c, t)
        before = req(c, rid)
        for go in (lambda: _as(c, t, 'kalmex_request_live', ws, rid, 'answer', 'Other words', 'conversation'),
                   lambda: _as(c, t, 'kalmex_request_answer', ws, rid, {'kind': 'answer', 'text': 'Other answer.'})):
            assert refused(go) == ('55000', 'lease')
        assert req(c, rid) == before
        assert _as(c, t, 'kalmex_request_live', ws, rid, 'answer', 'My words', 'conversation', lease, 1)['saved']
        assert answer(c, t, rid, lease, 'My answer.')['state'] == 'answered'
        assert answers(c, rid) == ['My answer.']
        plain = str(uuid.uuid4())
        with as_person(c, t['owner'], ws):
            call(c, 'kalmex_request_begin', ws, cid, plain, 'Nobody holds this one', None, None)
        assert _as(c, t, 'kalmex_request_live', ws, plain, 'answer', 'Words', 'conversation')['saved'] is True
        assert _as(c, t, 'kalmex_request_answer', ws, plain, {'kind': 'answer', 'text': 'Answer.'})['state'] == 'answered'


def test_a_writer_whose_lease_was_taken_over_writes_nothing(t5):
    """The first writer's lease ran out and another took the message: its live words and its answer are refused (55000), and
    none of its words stay."""
    t = t5
    ws = t['ws']
    with db(t['s']) as c:
        cid, rid = new_chat(t['s'], t['owner'], ws), str(uuid.uuid4())
        first = trip(c, t, cid, rid, usd=0.01, holder='process-a')[0]
        assert first['lease'] and first['reserved'] is not None
        lapse(c, rid)
        second = trip(c, t, cid, rid, usd=0.01, holder='process-b')[0]
        assert second['lease'] and second['lease'] != first['lease']
        for go in (lambda: _as(c, t, 'kalmex_request_live', ws, rid, 'answer', 'Words of A', 'conversation', first['lease'], 1),
                   lambda: answer(c, t, rid, first['lease'], 'Words of A')):
            assert refused(go) == ('55000', 'lease')
        state, live, outcome, _ = req(c, rid)
        assert (state, outcome) == ('received', None) and 'Words of A' not in (live or '') and answers(c, rid) == []


def test_a_chat_with_a_message_under_way_is_not_deleted(t5):
    """The trash refuses it (busy) and keeps the message; once the answer stands the chat goes, its answer with it."""
    t = t5
    with db(t['s']) as c:
        rid, lease, cid, _ = role_request(c, t)
        assert _as(c, t, 'kalmex_chat_trash', t['ws'], cid) == {'outcome': 'busy'}
        assert req(c, rid)[0] == 'received'
        answer(c, t, rid, lease)
        for step, outcome in (('kalmex_chat_trash', 'trashed'), ('kalmex_chat_erase', 'erased')):
            assert _as(c, t, step, t['ws'], cid)['outcome'] == outcome
        assert answers(c, rid) == [] and req(c, rid) is None


# ------------------------------------------------------------------ the round beside a writer

def _silent(c, t, cid):
    """A held message the round would fail: the lease ran out and nothing was saved for 50 s; the writer's token still
    writes it (a lapsed lease nobody took is taken again by its own token)."""
    rid, lease, _, _ = role_request(c, t, cid=cid)
    lapse(c, rid)
    age(c, rid)
    return rid, lease


@pytest.mark.parametrize('first', ['the_commit', 'the_round'])
def test_the_round_and_a_leased_commit_never_deadlock(t5, first):
    """50 runs each, both deadlock_timeout settings. the_commit: the writer's commit holds the chat's lock first; the round
    never waits for it (it skips the chat) and the answer stands. the_round: the round takes the chat and the row first and
    holds them; the commit waits for the chat, never for the row while holding it, and is answered 55000 (the message
    failed, no write lost). No 40P01 on either side in any run."""
    t = t5
    s, ws = t['s'], t['ws']
    cid = new_chat(s, t['owner'], ws)
    body = {'outcome': 'answer', 'answer': {'text': 'The one answer.'}}
    for run in range(50):
        with db(s) as c:
            rid, lease = _silent(c, t, cid)
        side, held, swept = {}, threading.Event(), threading.Event()
        timeout = '200ms' if run % 2 else '1s'

        def commit():
            try:
                with db(s) as c1:
                    with c1.transaction():
                        if first == 'the_commit':
                            c1.execute('select pg_advisory_xact_lock(hashtextextended(%s, 0))', (cid,))
                            held.set()
                            side['round_did_not_wait'] = swept.wait(30)
                        else:
                            swept.wait(30)
                            time.sleep(random.uniform(0, 0.05))
                        with as_person(c1, t['owner'], ws):
                            side['commit'] = call(c1, 'kalmex_request_outcome_v4', ws, rid, body, lease)
            except psycopg.Error as exc:
                side['commit'] = exc.sqlstate

        def the_round():
            try:
                with db(s) as c2:
                    with c2.transaction():
                        c2.execute(f"set local deadlock_timeout = '{timeout}'")
                        if first == 'the_commit':
                            held.wait(30)
                        side['round'] = c2.execute('select public.kalmex_work_sweep_v2(true, true)').fetchone()[0]
                        swept.set()
                        if first == 'the_round':
                            time.sleep(0.3)                 # holds the chat and the row while the commit arrives
            except psycopg.Error as exc:
                side['round'] = exc.sqlstate
                swept.set()
        threads = [threading.Thread(target=commit), threading.Thread(target=the_round)]
        for th in threads:
            th.start()
        for th in threads:
            th.join(60)
        with db(s) as c:
            state, _, _, failure = req(c, rid)
            stored = answers(c, rid)
        assert isinstance(side.get('round'), dict) and side['round'].get('swept') is True, (run, side.get('round'))
        if first == 'the_commit':
            assert side.get('round_did_not_wait') is True, (run, 'the round waited for the chat a commit holds')
            assert isinstance(side.get('commit'), dict) and side['commit']['state'] == 'answered', (run, side.get('commit'))
            assert (state, stored) == ('answered', ['The one answer.']), run
        else:
            assert side.get('commit') == '55000', (run, side.get('commit'))
            assert (state, failure['code'], stored) == ('failed', 'writer_gone', []), run


def test_the_round_checks_again_after_its_locks(t5):
    """Two held messages whose writer looks gone when the round's loop starts; the round is held at the first one it fails
    (its chat turn row is locked), and the other one's writer beats meanwhile. The check after taking the chat's lock and the
    row sees the beat: exactly one message fails, the one that beat stays."""
    t = t5
    with db(t['s']) as c:
        a = role_request(c, t)[0]
        b = role_request(c, t)[0]
        age(c, a), age(c, b)
    locker = psycopg.connect(t['s'].stack.dsn())
    locker.execute('select 1 from public.kalmex_chat_turns where id in (%s, %s) for update', (a, b))
    out = {}

    def the_round():
        with psycopg.connect(t['s'].stack.dsn(), autocommit=True) as c2:
            out['round'] = sweep(c2)
    th = threading.Thread(target=the_round)
    th.start()
    with psycopg.connect(t['s'].stack.dsn(), autocommit=True) as watch:
        for _ in range(100):
            waiting = watch.execute("select count(*) from pg_stat_activity where wait_event_type = 'Lock' "
                                    "and query like '%%kalmex_work_sweep%%'").fetchone()[0]
            if waiting:
                break
            time.sleep(0.05)
        assert waiting, 'the round never waited on the locked turn rows'
        beat = []
        for rid in (a, b):
            try:
                with watch.transaction():
                    watch.execute("set local lock_timeout = '300ms'")
                    watch.execute('update public.kalmex_requests set writer_at = now() where id = %s', (rid,))
                beat.append(rid)
            except psycopg.Error:
                pass
    assert len(beat) == 1, 'exactly one message (the one the round has not reached) could beat'
    locker.rollback()
    locker.close()
    th.join(20)
    with db(t['s']) as c:
        states = {rid: req(c, rid)[0] for rid in (a, b)}
    assert states[beat[0]] == 'received' and sorted(states.values()) == ['failed', 'received'], states


def test_the_round_answers_with_its_own_keys_and_serves_the_server_alone(t5):
    """It answers `swept`, `items`, `repairs` and `more` (items and repairs are always empty); it asks for p_by_holder true;
    only the service role may call it."""
    with db(t5['s']) as c:
        got = sweep(c)
        assert set(got) == {'swept', 'items', 'repairs', 'more'} and got['items'] == got['repairs'] == []
        assert refused(lambda: c.execute('select public.kalmex_work_sweep_v2(true, false)')) == ('22023', None)
        rights = {role: c.execute('select has_function_privilege(%s, %s, %s)', (
            role, 'public.kalmex_work_sweep_v2(boolean, boolean)', 'execute')).fetchone()[0]
            for role in ('service_role', 'authenticated', 'anon')}
        assert rights == {'service_role': True, 'authenticated': False, 'anon': False}


@pytest.mark.parametrize('args', ['true, true', 'true, false', 'null, null', 'false, null'])
def test_the_round_refuses_a_business_bound_call_first(t5, args):
    """A call bound to a business is refused (42501, workspace access denied) before any argument is read: a round that
    checked `p_by_holder` first would answer it with 22023 instead."""
    with db(t5['s']) as c:
        def go():
            with c.transaction():
                c.execute("select set_config('request.headers', %s, true)",
                          (json.dumps({'x-kalmex-workspace': t5['ws']}),))
                c.execute(f'select public.kalmex_work_sweep_v2({args})')
        got = refused(go)
        assert got and got[0] == '42501', (args, got)
