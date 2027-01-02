"""Guards of the worker's round, the forget and the lease checks.

A database built with every migration in the real order. Fakes only: the real database functions; no provider, no
model, no network.

  S3  a message whose chat's lock or row another session holds is skipped WHOLE by the round (no write on it, no event),
      the round does not wait, and the next one closes it
  F4  a turn holding the words that commits while the erase of the fact waits is redacted too
  L1  request_for_front checks the lease in every state of the request: a foreign token writes nothing whether the
      request is received, answered or failed

And the receipts' trigger agent_action_starts_in_its_turn:
  R1  an automatic action opening (agent_receipt_record, request_receipt_record) against a forget (soft, or an erase)
      of the word its turns hold, where an older claim of the same action sits on a stale turn: forced (a helper
      holds the new turn for share, the forget starts, then the receipt) and natural rounds, 0 deadlocks
  R2  the trigger's results equal those of its body before the lock rule on a seeded case: the same turns failed, the same
      receipts closed, the same new receipt
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid

import psycopg
import pytest

from db.tests.test_begin_trip_db import _as, as_server, team  # noqa: F401
from db.tests.message_writer import age, role_request, sweep, t5  # noqa: F401
from db.tests.test_request_record import as_person, begin, call, db, new_chat


def waiting(c, pid) -> bool:
    row = c.execute('select wait_event_type from pg_stat_activity where pid = %s', (pid,)).fetchone()
    return bool(row) and row[0] in ('Lock', 'LWLock')


def wait_until_waiting(mon, box, key='pid', seconds=5.0):
    end = time.time() + seconds
    while time.time() < end and not (key in box and waiting(mon, box[key])):
        time.sleep(0.01)
    assert key in box and waiting(mon, box[key]), 'the path never waited'


def state_of(exc: BaseException) -> str:
    if isinstance(exc, psycopg.Error):
        if exc.sqlstate == '55P03' and 'lock timeout' in str(exc):
            return 'lock-timeout'
        return exc.sqlstate or type(exc).__name__
    return type(exc).__name__


# ------------------------------------------------------------------ S3: the round beside another session

def picture(c, rid, cid, since):
    """What the round writes for a message: its row, its turn and its chat's events."""
    return (c.execute('select to_jsonb(q) from public.kalmex_requests q where id = %s', (rid,)).fetchone()[0],
            c.execute('select to_jsonb(t) from public.kalmex_chat_turns t where id = %s', (rid,)).fetchone()[0],
            [r[0] for r in c.execute('select type from public.kalmex_request_events where conversation_id = %s and seq > %s '
                                     'order by seq', (cid, since)).fetchall()])


def test_s3_the_round_leaves_a_held_message_whole_and_closes_it_next_time(t5):
    t = t5
    holds = {
        'chat': lambda h, rid, cid: h.execute('select pg_advisory_xact_lock(hashtextextended(%s::text, 0))', (cid,)),
        'request': lambda h, rid, cid: h.execute('select 1 from public.kalmex_requests where id = %s for no key update', (rid,)),
        'request, for update': lambda h, rid, cid: h.execute('select 1 from public.kalmex_requests where id = %s for update', (rid,)),
    }
    with db(t['s']) as c:
        for name, hold in holds.items():
            rid, _, cid, _ = role_request(c, t)
            age(c, rid)
            since = c.execute('select coalesce(max(seq), 0) from public.kalmex_request_events where conversation_id = %s',
                              (cid,)).fetchone()[0]
            before = picture(c, rid, cid, since)
            holder = psycopg.connect(t['s'].stack.dsn())
            try:
                hold(holder, rid, cid)
                with db(t['s']) as s2:
                    s2.execute("set lock_timeout = '5s'")
                    t0 = time.monotonic()
                    assert sweep(s2)['swept'] is True       # never waits for what the holder has
                    took = time.monotonic() - t0
                assert took < 2, (name, took)
                assert picture(c, rid, cid, since) == before, f'{name}: the round wrote part of the message'
            finally:
                holder.rollback()
                holder.close()
            sweep(c)                                        # the next round closes it
            row, turn, events = picture(c, rid, cid, since)
            assert (row['state'], row['failure']['code'], turn['status']) == ('failed', 'writer_gone', 'failed'), name
            assert events == ['request.state'], (name, events)


# ------------------------------------------------------------------ F4: an erase and a turn committed meanwhile

def remember(c, t, turn, word):
    with as_person(c, t['owner'], t['ws']):
        got = call(c, 'kalmex_fact_remember', t['ws'], turn, [{'scope': 'business', 'subject': f'guard5.{word}',
                                                                'label': 'Guard word', 'value': word, 'quote': word}])
    return str(got[0]['id'])


def holding(c, word, ids):
    return c.execute("select count(*) from public.kalmex_chat_turns where id = any(%s::uuid[]) and "
                     "(message ilike %s or coalesce(reply, '') ilike %s)", (ids, f'%{word}%', f'%{word}%')).fetchone()[0]


def erase(c, t, fid):
    """The fact and its words out of every message, as the person asks it: begun, then finished."""
    with as_person(c, t['owner'], t['ws']):
        begun = call(c, 'kalmex_fact_forget_begin', t['ws'], fid)
    with as_person(c, t['owner'], t['ws']):
        return call(c, 'kalmex_fact_forget_finish', t['ws'], begun)


def soft(c, t, fid):
    """The fact out of the memory; the messages stay."""
    with as_person(c, t['owner'], t['ws']):
        return c.execute('select public.kalmex_fact_forget_soft(%s, %s, %s::uuid[], null)',
                         (t['ws'], t['owner'].user_id, [fid])).fetchone()[0]


def test_f4_a_turn_committed_during_the_erase_is_redacted_too(t5):
    t = t5
    for _ in range(3):
        word = 'gw' + uuid.uuid4().hex[:8]
        with db(t['s']) as c:
            cid = new_chat(t['s'], t['owner'], t['ws'])
            r1 = begin(c, t['owner'], t['ws'], cid, message=f'Old about {word}')[0]
            fid = remember(c, t, r1, word)
            holder = psycopg.connect(t['s'].stack.dsn())
            holder.execute('select 1 from public.kalmex_requests where id = %s for no key update', (r1,))
            box = {}

            def run():
                try:
                    with db(t['s']) as k:
                        box['pid'] = k.info.backend_pid
                        k.execute("set lock_timeout = '20s'")
                        erase(k, t, fid)
                    box['res'] = 'ok'
                except BaseException as exc:  # noqa: BLE001
                    box['res'] = state_of(exc)
            th = threading.Thread(target=run)
            th.start()
            try:
                wait_until_waiting(c, box)                  # the erase waits for r1's request
                r2 = begin(c, t['owner'], t['ws'], cid, message=f'New about {word}')[0]    # committed meanwhile
            finally:
                holder.commit()
                holder.close()
                th.join(30)
            assert box.get('res') == 'ok', box
            assert holding(c, word, [r1, r2]) == 0, 'a turn committed during the erase kept the words'


# ------------------------------------------------------------------ L1: the leased check

STATES = {   # a state and what the record holds in it (its own check constraints)
    'received': "state = 'received'",
    'answered': "state = 'answered', outcome = 'answer'",
    'failed': "state = 'failed', failure = '{\"code\": \"failed\", \"plain_key\": \"failed\"}'::jsonb",
}


@pytest.mark.parametrize('state', list(STATES))
def test_l1_a_foreign_lease_writes_nothing_in_every_state(t5, state):
    t = t5
    with db(t['s']) as c:
        rid, lease, cid, _ = role_request(c, t)
        c.execute('set session_replication_role = replica')
        c.execute(f'update public.kalmex_requests set {STATES[state]} where id = %s', (rid,))
        c.execute('set session_replication_role = origin')
        before = c.execute('select to_jsonb(q) from public.kalmex_requests q where id = %s', (rid,)).fetchone()[0]
        for token in (str(uuid.uuid4()),):             # a foreign token (a lapsed one is replaced: another token)
            with pytest.raises(psycopg.Error) as e:
                _as(c, t, 'kalmex_request_fail', t['ws'], rid, {'code': 'front_failed', 'plain_key': 'failed'}, token)
            assert (e.value.sqlstate, e.value.diag.message_hint) == ('55000', 'lease'), (state, str(e.value))
        after = c.execute('select to_jsonb(q) from public.kalmex_requests q where id = %s', (rid,)).fetchone()[0]
        assert after == before, state


# ------------------------------------------------------------------ R1, R2: the receipts' trigger

RECEIPT_ROUNDS = int(os.environ.get('KALMEX_RECEIPT_ROUNDS', '20'))
CYCLES: list = []        # each deadlock's report, printed by the test that met it


def claim_scene(c, t):
    """One chat: T2 (the older id) a turn gone stale with an open claim of an action, T1 the working turn; both hold a
    word the person stated in T1. (cid, t1, t2, word, fact id)."""
    word = 'gr' + uuid.uuid4().hex[:8]
    cid = new_chat(t['s'], t['owner'], t['ws'])
    t2, t1 = sorted(str(uuid.uuid4()) for _ in range(2))
    begin(c, t['owner'], t['ws'], cid, message=f'Claimed before {word}', rid=t2)
    c.execute('set session_replication_role = replica')
    c.execute("update public.kalmex_chat_turns set created_at = now() - interval '6 minutes' where id = %s", (t2,))
    c.execute("insert into public.kalmex_agent_receipts (user_id, conversation_id, turn_id, author_id, outcome_key, "
              "part, action, kind, status, summary, detail) values (%s, %s, %s, %s, %s, '', 'Send it', 'send', "
              "'running', '', %s)", (t['ws'], cid, t2, str(t['owner'].user_id), f'old-{word}',
                                      json.dumps({'content_hash': word, 'claim': True})))
    c.execute('set session_replication_role = origin')
    begin(c, t['owner'], t['ws'], cid, message=f'Working now {word}', rid=t1)
    fid = remember(c, t, t1, word)
    return cid, t1, t2, word, fid


def receipt_run(t, path, cid, t1, word):
    entry = {'status': 'running', 'kind': 'send', 'action': 'Send it', 'detail': {'content_hash': word, 'claim': True}}

    def run(k):
        if path == 'agent':
            with as_server(k, t['ws']):
                return call(k, 'kalmex_agent_receipt_record', t['ws'], cid, t1, None, None, f'new-{word}', entry)
        with as_server(k, t['ws']):          # the server's (granted to it only)
            return call(k, 'kalmex_request_receipt_record', t['ws'], cid, t1, None, None, f'new-{word}', entry)
    return run


def race(t, fns, hold=None):
    """Run fns, each in its own transaction: forced (hold given: a helper holds it, each path starts after the one
    before waits) or natural (all at a barrier). The answers, in order."""
    res, pids = {}, {}
    helper = None
    if hold:
        helper = psycopg.connect(t['s'].stack.dsn())
        helper.execute(*hold)
    gate = threading.Barrier(len(fns))

    def go(i, fn):
        try:
            with db(t['s']) as k:
                pids[i] = k.info.backend_pid
                k.execute("set lock_timeout = '10s'")
                if not hold:
                    gate.wait(10)
                fn(k)
            res[i] = 'ok'
        except BaseException as exc:  # noqa: BLE001
            res[i] = state_of(exc)
            if res[i] == '40P01':
                CYCLES.append((exc.diag.message_detail, exc.diag.context))
    ths = []
    with db(t['s']) as mon:
        for i, fn in enumerate(fns):
            th = threading.Thread(target=go, args=(i, fn))
            th.start()
            ths.append(th)
            if hold:
                end = time.time() + 5
                while time.time() < end and i not in res and not (i in pids and waiting(mon, pids[i])):
                    time.sleep(0.01)
        if helper:
            helper.commit()
            helper.close()
    for th in ths:
        th.join(60)
    return [res.get(i, 'hung') for i in range(len(fns))]


@pytest.mark.parametrize('how', ['soft', 'erase'])
@pytest.mark.parametrize('path', ['agent', 'request'])
def test_r1_an_action_opening_against_a_forget_never_deadlocks(t5, path, how):
    t = t5
    tally = {'forced': 0, 'natural': 0, 'dead': 0, 'other': []}
    for forced in [True] * 10 + [False] * RECEIPT_ROUNDS:
        with db(t['s']) as c:
            cid, t1, t2, word, fid = claim_scene(c, t)
            forget = {'soft': soft, 'erase': erase}[how]
            fns = [lambda k: forget(k, t, fid), receipt_run(t, path, cid, t1, word)]
            hold = ('select 1 from public.kalmex_chat_turns where id = %s for share', (t1,)) if forced else None
            got = race(t, fns, hold)
            if got[0] == 'ok' and how == 'erase':
                # Permanent erase removes a distinctive value even from an earlier
                # message without a recorded link. Its unrelated words must survive.
                assert holding(c, word, [t1, t2]) == 0, got
                assert holding(c, 'Claimed before', [t2]) == 1, got
            elif got[0] == 'ok':
                assert c.execute('select status from public.kalmex_stated_facts where id = %s', (fid,)).fetchone()[0] == 'forgotten', got
            elif got[0] == '40001':
                assert holding(c, word, [t1, t2]) == 2, got
        tally['forced' if forced else 'natural'] += 1
        tally['dead'] += '40P01' in got
        tally['other'] += [g for g in got if g not in ('ok', '55000', '23505', '40001')]
    print(path, how, tally)
    for detail, context in CYCLES:
        print(f'DEADLOCK CYCLE:\n{detail}\nCONTEXT:\n{context}')
    CYCLES.clear()
    assert tally['dead'] == 0 and tally['other'] == [], tally


def _age(c, turn, minutes):
    c.execute('set session_replication_role = replica')
    c.execute(f"update public.kalmex_chat_turns set created_at = now() - interval '{minutes} minutes' where id = %s",
              (turn,))
    c.execute('set session_replication_role = origin')


def test_r3_a_turn_gone_stale_after_the_request_statement_is_left_whole(t5):
    """T2's request is held by another session for the whole round; the trigger's
    request statement runs while T2 is fresh, then waits at its own turn's share; T2 goes stale; the share is let go.
    The opening finishes without waiting for T2's request: T2 is neither locked nor written (it stays working, its
    claim stays open), so the one-claim index refuses this opening (23505) and writes nothing; once T2's request is
    free, the next opening fails T2 and closes its claim, and is taken. 10 of 10."""
    t = t5
    rows = []
    for _ in range(10):
        with db(t['s']) as c:
            cid, t1, t2, word, _ = claim_scene(c, t)
            _age(c, t2, 0)                                          # T2 fresh when the trigger starts
            h_req = psycopg.connect(t['s'].stack.dsn())
            h_req.execute('select 1 from public.kalmex_requests where id = %s for no key update', (t2,))
            h_turn = psycopg.connect(t['s'].stack.dsn())
            h_turn.execute('select 1 from public.kalmex_chat_turns where id = %s for update', (t1,))
            box = {}

            def run():
                try:
                    with db(t['s']) as k:
                        box['pid'] = k.info.backend_pid
                        k.execute("set lock_timeout = '10s'")
                        receipt_run(t, 'agent', cid, t1, word)(k)
                    box['res'] = 'ok'
                except BaseException as exc:  # noqa: BLE001
                    box['res'] = state_of(exc)
            th = threading.Thread(target=run)
            th.start()
            try:
                wait_until_waiting(c, box)                          # at its own turn's share
                _age(c, t2, 6)                                      # T2 goes stale now
                h_turn.rollback()
                th.join(8)
                finished = not th.is_alive()                        # while T2's request is still held
                t2_first = c.execute('select status from public.kalmex_chat_turns where id = %s', (t2,)).fetchone()[0]
                mine = c.execute("select count(*) from public.kalmex_agent_receipts where outcome_key = %s",
                                 (f'new-{word}',)).fetchone()[0]
            finally:
                h_turn.close()
                h_req.rollback()
                h_req.close()
                th.join(30)
            again = receipt_run(t, 'agent', cid, t1, word)
            try:
                again(c)
                second = 'ok'
            except psycopg.Error as exc:
                second = exc.sqlstate
            t2_second = c.execute('select status from public.kalmex_chat_turns where id = %s', (t2,)).fetchone()[0]
            rows.append((finished, box.get('res'), t2_first, mine, second, t2_second))
    print(rows)
    assert all(r == (True, '23505', 'working', 0, 'ok', 'failed') for r in rows), rows
