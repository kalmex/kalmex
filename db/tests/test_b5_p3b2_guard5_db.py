"""Guard round 5: the tests check 5 found missing, B5-P3B-2.

A database built with every migration in the real order. Fakes only: the real database functions; no provider, no
model, no network.

  S3  the 2-argument sweep, used by the previous release:
      an item whose chat's lock, request, work lease or item another session holds is skipped WHOLE (no write on it,
      no event, no settle), the sweep does not wait, and the next run handles it (K9, K10)
  S4  the 2-argument sweep's money and work results on a leaked paid call equal those of its body before round 4 (the
      body of the migrations before 20261118121100, not one rebuilt from today's), and the call is settled (K11)
  F4  a turn holding the words that commits while the forget waits in its first pass is redacted by the next pass (K14)
  F5  the forget's bound: when every pass finds a new turn holding the words, it fails with 40001 after its passes and
      forgets nothing: the fact, every turn and the number of turns as before (K13)
  L1  request_for_front checks the lease in every state of the request (18.107 point 7): a foreign token writes nothing
      whether the request is received, answered, working, done, stopped or failed (K8)
  L2  request_for_write's re-check after the request is nowait: an item made for the request while the caller waited
      for the request, held by another session, makes the caller refuse at once (55P03), not wait (K18)

Guard round 5b, the receipts' trigger agent_action_starts_in_its_turn:
  R1  an automatic action opening (agent_receipt_record/7, request_receipt_record/9) against a forget (Facts window or
      card) of the word its turns hold, where an older claim of the same action sits on a stale turn: forced (a helper
      holds the new turn for share, the forget starts, then the receipt) and natural rounds, 0 deadlocks
  R2  the trigger's results equal those of its body before round 4 on a seeded case: the same turns failed, the same
      receipts closed, the same new receipt
"""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
from pathlib import Path

import psycopg
import pytest

from db.tests.test_b5_p3a_db import _as, as_server, team  # noqa: F401
from db.tests.test_b5_p3b2_sweep_db import last_seq, leaked, picture
from db.tests.test_b5_p5_merge_db import role_request, t5  # noqa: F401
from db.tests.test_request_record import as_person, begin, call, db, new_chat
from db.tools import lock_order as lo

MIG = Path(__file__).resolve().parents[2] / 'supabase' / 'migrations'
ROUND4_B = '20261118121100_chat_lock_order_b5.sql'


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


# ------------------------------------------------------------------ S3, S4: the 2-argument sweep

def sweep2(c, fn='kalmex_work_sweep'):
    return c.execute(f'select public.{fn}(true, true)').fetchone()[0]


def test_s3_the_servers_sweep_leaves_a_held_item_whole_and_takes_it_next_run(t5):
    t = t5
    holds = {
        'chat': lambda h, wid, rid, cid: h.execute('select pg_advisory_xact_lock(hashtextextended(%s::text, 0))',
                                                   (cid,)),
        'request': lambda h, wid, rid, cid: h.execute('select 1 from public.kalmex_requests where id = %s '
                                                      'for no key update', (rid,)),
        'lease': lambda h, wid, rid, cid: h.execute("select 1 from kalmex_private.leases where subject = 'work' "
                                                    'and subject_id = %s for update', (wid,)),
        'item': lambda h, wid, rid, cid: h.execute('select 1 from public.kalmex_work_items where id = %s '
                                                   'for no key update', (wid,)),
    }
    with db(t['s']) as c:
        for name, hold in holds.items():
            wid, rid, cid = leaked(c, t)
            since = last_seq(c, cid)
            before = picture(c, t['ws'], wid, cid, since)
            holder = psycopg.connect(t['s'].stack.dsn())
            try:
                hold(holder, wid, rid, cid)
                with db(t['s']) as s2:
                    s2.execute("set lock_timeout = '5s'")
                    t0 = time.monotonic()
                    got = sweep2(s2)                        # never waits for what the holder has
                    took = time.monotonic() - t0
                assert took < 2, (name, took)
                assert all(str(x.get('work_item_id')) != wid for x in got.get('items') or []), (name, got)
                assert picture(c, t['ws'], wid, cid, since) == before, f'{name}: the sweep wrote part of the item'
            finally:
                holder.rollback()
                holder.close()
            sweep2(c)                                       # the next run takes it
            after = picture(c, t['ws'], wid, cid, since)
            assert after['item'] != before['item'] and after['reservations'] != before['reservations'], name
            assert after['events'], name


def _body_before(fn_key: str, before_file: str) -> str:
    """A function's definition in the migrations before `before_file` (the real old body)."""
    tmp = Path(tempfile.mkdtemp())
    try:
        for f in sorted(MIG.glob('*.sql')):
            if f.name < before_file:
                shutil.copy(f, tmp / f.name)
        return lo.read_schema(tmp).fns[fn_key].full
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@pytest.mark.needs_source('supabase/migrations/20261118121200_chat_lock_order_live.sql')
def test_s4_the_servers_sweep_settles_a_leaked_paid_call_as_before_round_4(t5):
    t = t5
    old = _body_before('public.kalmex_work_sweep/2', ROUND4_B)
    assert 'work_settle_leaked' in old
    old = re.sub(r'create\s+(or\s+replace\s+)?function\s+public\.kalmex_work_sweep\s*\(',
                 'create or replace function public.zz_sweep2_before_round4(', old, count=1, flags=re.I)
    with db(t['s']) as c:
        c.execute(old)
        try:
            wid, rid, cid = leaked(c, t)
            since = last_seq(c, cid)
            start = picture(c, t['ws'], wid, cid, since)
            got = {}
            for fn in ('zz_sweep2_before_round4', 'kalmex_work_sweep'):
                with c.transaction(force_rollback=True):
                    out = sweep2(c, fn)
                    got[fn] = (picture(c, t['ws'], wid, cid, since),
                               sorted(json.dumps({k: v for k, v in x.items() if k != 'token'}, sort_keys=True)
                                      for x in out.get('items') or []))
            old_r, new_r = got['zz_sweep2_before_round4'], got['kalmex_work_sweep']
            assert new_r[0]['reservations'] != start['reservations'], 'the leaked paid call was settled'
            assert new_r[0]['ledger'] != start['ledger'] or new_r[0]['reservations'] != start['reservations']
            assert new_r == old_r
        finally:
            c.execute('drop function if exists public.zz_sweep2_before_round4(boolean, boolean)')


# ------------------------------------------------------------------ F4, F5: the forget's passes and its bound

def remember(c, t, turn, word):
    with as_person(c, t['owner'], t['ws']):
        got = call(c, 'kalmex_fact_remember', t['ws'], turn, [{'scope': 'business', 'subject': f'guard5.{word}',
                                                                'label': 'Guard word', 'value': word, 'quote': word}])
    return str(got[0]['id'])


def holding(c, word, ids):
    return c.execute("select count(*) from public.kalmex_chat_turns where id = any(%s::uuid[]) and "
                     "(message ilike %s or coalesce(reply, '') ilike %s)", (ids, f'%{word}%', f'%{word}%')).fetchone()[0]


def forget(c, t, fid):
    with as_person(c, t['owner'], t['ws']):
        return call(c, 'kalmex_fact_forget', t['ws'], fid)


def test_f4_a_turn_committed_during_the_forget_is_redacted_by_its_next_pass(t5):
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
                        forget(k, t, fid)
                    box['res'] = 'ok'
                except BaseException as exc:  # noqa: BLE001
                    box['res'] = state_of(exc)
            th = threading.Thread(target=run)
            th.start()
            try:
                wait_until_waiting(c, box)                  # the first pass waits for r1's request
                r2 = begin(c, t['owner'], t['ws'], cid, message=f'New about {word}')[0]    # committed meanwhile
            finally:
                holder.commit()
                holder.close()
                th.join(30)
            assert box.get('res') == 'ok', box
            assert holding(c, word, [r1, r2]) == 0, 'a turn committed during the forget kept the words'


REGROW = """create or replace function kalmex_private.zz_guard5_regrow() returns trigger language plpgsql
security definer set search_path = '' as $$
begin
  if new.message is distinct from old.message and old.message ilike '%WORD%' then
    insert into public.kalmex_chat_turns (id, user_id, conversation_id, message)
    values (gen_random_uuid(), new.user_id, new.conversation_id, 'Again WORD');
  end if;
  return new;
end $$"""


def test_f5_the_forgets_bound_fails_with_40001_and_forgets_nothing(t5):
    t = t5
    word = 'gb' + uuid.uuid4().hex[:8]
    with db(t['s']) as c:
        cid = new_chat(t['s'], t['owner'], t['ws'])
        r1 = begin(c, t['owner'], t['ws'], cid, message=f'Bound about {word}')[0]
        fid = remember(c, t, r1, word)
        turns = c.execute('select count(*) from public.kalmex_chat_turns where conversation_id = %s', (cid,)).fetchone()[0]
        c.execute(REGROW.replace('WORD', word))       # every redaction writes a new turn holding the word
        c.execute('create trigger zz_guard5_regrow after update on public.kalmex_chat_turns for each row '
                  'execute function kalmex_private.zz_guard5_regrow()')
        err = None
        try:
            c.execute("set statement_timeout = '60s'")
            forget(c, t, fid)
        except psycopg.Error as exc:
            err = exc.sqlstate
        finally:
            c.execute('reset statement_timeout')
            c.execute('drop trigger zz_guard5_regrow on public.kalmex_chat_turns')
            c.execute('drop function kalmex_private.zz_guard5_regrow()')
        assert err == '40001', err
        assert c.execute('select count(*) from public.kalmex_chat_turns where conversation_id = %s',
                         (cid,)).fetchone()[0] == turns
        assert c.execute('select count(*) from public.kalmex_stated_facts where id = %s', (fid,)).fetchone()[0] == 1
        assert holding(c, word, [r1]) == 1


# ------------------------------------------------------------------ L1, L2: the leased and legacy request checks

STATES = {   # a state and what the record holds in it (its own check constraints)
    'received': "state = 'received'",
    'answered': "state = 'answered', outcome = 'answer'",
    'working': "state = 'working', outcome = 'delegate'",
    'done': "state = 'done', outcome = 'delegate'",
    'stopped': "state = 'stopped', outcome = 'delegate'",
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


def test_l2_the_legacy_re_check_after_the_request_refuses_at_once(t5):
    t = t5
    with db(t['s']) as c:
        cid = new_chat(t['s'], t['owner'], t['ws'])
        ra = begin(c, t['owner'], t['ws'], cid, message='A, delegated')[0]
        with as_person(c, t['owner'], t['ws']):
            call(c, 'kalmex_request_outcome', t['ws'], ra, {'outcome': 'delegate', 'ack': 'On it.', 'work': {
                'title': 'Template work', 'brief': 'b', 'kind': 'quick', 'executor': 'inline'}})
        wa = str(c.execute('select id from public.kalmex_work_items where request_id = %s', (ra,)).fetchone()[0])
        rb = begin(c, t['owner'], t['ws'], cid, message='B, received')[0]
        h_req = psycopg.connect(t['s'].stack.dsn())
        h_item = psycopg.connect(t['s'].stack.dsn())
        box = {}

        def run():
            try:
                with db(t['s']) as k:
                    box['pid'] = k.info.backend_pid
                    k.execute("set lock_timeout = '5s'")
                    with as_person(k, t['owner'], t['ws']):
                        call(k, 'kalmex_request_fail', t['ws'], rb, {'code': 'failed', 'plain_key': 'failed'})
                box['res'] = 'ok'
            except BaseException as exc:  # noqa: BLE001
                box['res'] = state_of(exc)
            box['end'] = time.monotonic()
        try:
            h_req.execute('select 1 from public.kalmex_requests where id = %s for no key update', (rb,))
            th = threading.Thread(target=run)
            th.start()
            wait_until_waiting(c, box)                      # past its first item lock (none yet), waiting for B
            new = str(uuid.uuid4())                         # an item of B appears meanwhile, held by another session
            c.execute('insert into public.kalmex_work_items (id, user_id, request_id, conversation_id, author_id, kind, '
                      'executor, title, brief, plan, budget_usd) select %s, user_id, %s, conversation_id, author_id, '
                      'kind, executor, title, brief, plan, budget_usd from public.kalmex_work_items where id = %s',
                      (new, rb, wa))
            h_item.execute('select 1 from public.kalmex_work_items where id = %s for no key update', (new,))
            released = time.monotonic()
            h_req.rollback()
            th.join(30)
        finally:
            h_req.close()
            h_item.rollback()
            h_item.close()
        assert box.get('res') == '55P03', box               # nowait: refused, not a lock timeout
        assert box['end'] - released < 2, box['end'] - released


# ------------------------------------------------------------------ R1, R2: the receipts' trigger

RECEIPT_ROUNDS = int(os.environ.get('KALMEX_RECEIPT_ROUNDS', '20'))
CYCLES: list = []        # each deadlock's report, printed by the test that met it


class _Chat:
    def __init__(self, cid):
        self.cid = cid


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
            return call(k, 'kalmex_request_receipt_record', t['ws'], cid, t1, None, None, None, None, f'new-{word}', entry)
    return run


def forget_run(c, t, how, cid, t1, fid):
    if how == 'card':
        from db.tests.test_chat_lock_order_db import _card_forget
        run = _card_forget(c, t, _Chat(cid), fid, t1)
        return lambda k: run(k, type('S', (), {'t': t})())
    return lambda k: forget(k, t, fid)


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


@pytest.mark.parametrize('how', ['window', 'card'])
@pytest.mark.parametrize('path', ['agent', 'request'])
def test_r1_an_action_opening_against_a_forget_never_deadlocks(t5, path, how):
    t = t5
    tally = {'forced': 0, 'natural': 0, 'dead': 0, 'other': []}
    for forced in [True] * 10 + [False] * RECEIPT_ROUNDS:
        with db(t['s']) as c:
            cid, t1, t2, word, fid = claim_scene(c, t)
            fns = [forget_run(c, t, how, cid, t1, fid), receipt_run(t, path, cid, t1, word)]
            hold = ('select 1 from public.kalmex_chat_turns where id = %s for share', (t1,)) if forced else None
            got = race(t, fns, hold)
            if got[0] == 'ok':
                # Permanent erase removes a distinctive value even from an earlier
                # message without a recorded link. Its unrelated words must survive.
                assert holding(c, word, [t1, t2]) == 0, got
                if how == 'card':
                    assert holding(c, 'Claimed before', [t2]) == 1, got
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


R2_CASES = {   # how the seeded chat differs from claim_scene's (T2 stale with an open claim, T1 working)
    'one_stale': [],
    'stale_not_claimed': ["delete from public.kalmex_agent_receipts where conversation_id = %(cid)s"],
    'fresh_claim': ["update public.kalmex_chat_turns set created_at = now() where id = %(t2)s"],
    'turn_not_working': ["update public.kalmex_chat_turns set status = 'done' where id = %(t1)s"],
    'other_hash': ["update public.kalmex_agent_receipts set detail = jsonb_set(detail, '{content_hash}', "
                   "'\"another\"') where conversation_id = %(cid)s"],
    'old_chat_stale': ["delete from public.kalmex_requests where id = %(t2)s"],
}


@pytest.mark.needs_source('supabase/migrations/20261118121200_chat_lock_order_live.sql')
@pytest.mark.parametrize('case', list(R2_CASES))
def test_r2_the_trigger_does_what_its_body_before_round_4_did(t5, case):
    """The trigger's results equal those of its body before round 4 (from the migrations before 20261118121200), in a
    rolled-back transaction each, on seeded cases: the answer, the chat's turns and its receipts."""
    t = t5
    old = _body_before('kalmex_private.agent_action_starts_in_its_turn/0', '20261118121200_chat_lock_order_live.sql')
    assert 'v_locked' not in old
    with db(t['s']) as c:
        cid, t1, t2, word, _ = claim_scene(c, t)
        # The old-chat variant removes a request without cascading to its events.
        with c.transaction(force_rollback=True):
            c.execute('set local session_replication_role = replica')
            for sql in R2_CASES[case]:
                c.execute(sql, {'cid': cid, 't1': t1, 't2': t2})
            c.execute('set local session_replication_role = origin')
            pic = {}
            for name in ('old', 'new'):
                with c.transaction(force_rollback=True):
                    if name == 'old':
                        c.execute(old)                     # inside the transaction: rolled back with it
                    try:
                        with c.transaction():
                            receipt_run(t, 'agent', cid, t1, word)(c)
                        answer = 'ok'
                    except psycopg.Error as exc:
                        answer = exc.sqlstate
                    pic[name] = (answer,
                                 c.execute('select id, status, reply from public.kalmex_chat_turns '
                                           'where conversation_id = %s order by id', (cid,)).fetchall(),
                                 c.execute("select outcome_key, status, detail - 'left_running' from "
                                           'public.kalmex_agent_receipts where conversation_id = %s order by outcome_key',
                                           (cid,)).fetchall())
        if case in ('one_stale', 'old_chat_stale'):
            assert [r[1] for r in pic['new'][1] if str(r[0]) == t2] == ['failed'], pic['new']
        assert pic['new'] == pic['old'], pic


def _age(c, turn, minutes):
    c.execute('set session_replication_role = replica')
    c.execute(f"update public.kalmex_chat_turns set created_at = now() - interval '{minutes} minutes' where id = %s",
              (turn,))
    c.execute('set session_replication_role = origin')


def test_r3_a_turn_gone_stale_after_the_request_statement_is_left_whole(t5):
    """CONTRACT 18.115 (check 5b, M1): T2's request is held by another session for the whole round; the trigger's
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
