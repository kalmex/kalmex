"""S18 - B5-P3B-1 on the database (checks/b5-p3b-design/ACCEPTANCE.md section 2, [1] rows; the carried N-1 of
CONTRACT 18.69 with its two-connection race in both orders; N-3: the plants M4 and M5 of the P5 merge's check).

A database built with every migration in the real order and the test site's grants. Fakes only: the real database
functions called as the server, a person or the previous release; no provider, no model, no network. Lease tokens
are never printed (planner_fakes.masked).

  25 26  the 5-argument plan propose: a delegate of a call that held outside content waits for the card; only an
         explicitly clean request (routing.tainted false, routing.outside not true) starts by itself (fail closed)
  27     attack 120 (b): a finished work answer in the chat does not hold later clean delegates
  28     the live 4-argument propose is byte for byte B4's; the 5-argument one refuses another request and a person
  30     N2: the trip refuses a call with no positive amount, nothing stored; it reserves through usage_reserve_own
  31     D2: the board of a shared chat, read by each role with their own token
  32     the fresh access check: a removed member is refused before any snapshot use, the store keeps no entry
  N-1    usage_reserve_own never answers replay for a work call opened in flight (both orders, two connections)
  N-3    M4: the new sweep's re-check after its locks; M5: the O2 fence of a starter's hand-out
"""
from __future__ import annotations

import json
import re
import threading
import time
import uuid
from pathlib import Path

import psycopg
import pytest

from db.tests.planner_fakes import masked
from db.tests.test_b4_fix1_db import CALL, lapse as lapse_work
from db.tests.test_b4_planner_db import inputs, take
from db.tests.test_b5_p3a_db import _as, refused
from db.tests.test_b5_p5_merge_db import age, req, reserve_own, role_request, sweep_new, sweep_old, t5  # noqa: F401
from db.tests.test_request_record import as_person, call, db, new_chat, team  # noqa: F401

MIGRATIONS = Path(__file__).resolve().parents[2] / 'supabase' / 'migrations'
STEPS = [{'n': 1, 'title': 'Search the tender sites', 'tools': ['web_search'], 'counts': {'rounds': 1, 'searches': 1}}]


def plan():
    return {'kind': 'plan', 'plan': {'title': 'Tenders', 'tools': ['web_search'], 'steps': STEPS},
            'estimate_inputs': inputs()}


def role_long_item(c, t, routing):
    """A long item the role delegated, its outcome committed with `routing` (None: no routing key at all), planning
    with the planner's lease: (wid, rid, planner lease)."""
    rid, lease, cid, _ = role_request(c, t)
    out = {'outcome': 'delegate', 'ack': 'On it.', 'work': {'title': f'Role work {rid[:6]}', 'brief': 'b',
                                                               'kind': 'long', 'executor': 'inline'}}
    if routing is not None:
        out['routing'] = routing
    wid = str(_as(c, t, 'kalmex_request_outcome', t['ws'], rid, out, lease)['work_item_id'])
    planner = take(c, t['ws'], 'work', wid, 'planner')['token']
    with c.transaction():
        call(c, 'kalmex_work_update', t['ws'], wid, planner, {'state': 'planning'})
    return wid, rid, planner


def _tx(c, fn, *args):
    with c.transaction():
        return call(c, fn, *args)


def propose5(c, t, wid, lease, rid, payload=None):
    with c.transaction():
        return call(c, 'kalmex_work_plan_propose', t['ws'], wid, lease, payload or plan(), rid)


def state_of(c, wid):
    return c.execute('select state from public.kalmex_work_items where id = %s', (wid,)).fetchone()[0]


def decided_events(c, rid):
    return c.execute("select count(*) from public.kalmex_request_events where request_id = %s and type = 'plan.decided'",
                     (rid,)).fetchone()[0]


def plans_of(c, wid):
    return [tuple(r) for r in c.execute(
        'select state, rule from public.kalmex_work_plans where work_item_id = %s order by version', (wid,)).fetchall()]


# ------------------------------------------------------------------ 25 26 27 the card for a tainted delegate

@pytest.mark.parametrize('routing,starts', [
    ({'tainted': True}, False), ({'tainted': False}, True), ({'tainted': False, 'outside': False}, True),
    ({'tainted': False, 'outside': True}, False), (None, False), ({'outside': False}, False),
    ({'tainted': 'false'}, False), ({'tainted': None}, False)])
def test_db_tainted_delegate_waits_for_the_card(t5, routing, starts):
    """25, 26 (S3, O1, O2; plants M7, M8): a first plan under the ask amount starts by itself through the 5-argument
    propose only when the request's routing says tainted false and not outside true; any other routing (tainted
    true, outside true, no tainted key, a string, a null) waits for the card: plan proposed, item waiting_approval, no
    plan.decided event, nothing started."""
    t = t5
    with db(t['s']) as c:
        wid, rid, planner = role_long_item(c, t, routing)
        got = propose5(c, t, wid, planner, rid)
        if starts:
            assert plans_of(c, wid) == [('approved', 'under_ask_amount')] and decided_events(c, rid) == 1
            assert got['state'] == 'approved'
        else:
            assert plans_of(c, wid) == [('proposed', None)] and decided_events(c, rid) == 0
            assert state_of(c, wid) == 'waiting_approval' and got['state'] == 'proposed'


def test_db_attack_120b_a_finished_work_answer_holds_no_later_clean_delegate(t5):
    """27 (attack 120 b, taint scope per D1): a chat with a finished work answer, then 10 clean delegates below the ask
    amount: every one starts without a card (the work answer never tainted the later turns)."""
    t = t5
    with db(t['s']) as c:
        wid0, rid0, planner0 = role_long_item(c, t, {'tainted': False})
        propose5(c, t, wid0, planner0, rid0)
        for _ in range(10):
            wid, rid, planner = role_long_item(c, t, {'tainted': False, 'outside': False})
            propose5(c, t, wid, planner, rid)
            assert plans_of(c, wid) == [('approved', 'under_ask_amount')]


def _body(sql: str, signature: str) -> str:
    start = sql.index(signature)
    return sql[sql.index('$$', start) + 2:sql.index('$$;', start)]


def test_db_old_propose_untouched_and_the_new_one_refuses(t5):
    """28 (O2, plant M9 with the backend's static pin): the live 4-argument propose is B4's text exactly; the
    5-argument one refuses another request's id (42501) and a person's token (no grant); B4's own 4-argument call keeps
    auto-starting an item it planned (no routing is read there)."""
    t = t5
    b4 = MIGRATIONS / '20261114120300_work_plans.sql'        # from before the start file: not in every copy
    want = _body(b4.read_text(encoding='utf-8'), 'create or replace function kalmex_private.kalmex_work_plan_propose(') if b4.is_file() else None
    with db(t['s']) as c:
        src = c.execute("select p.prosrc from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
                        "where n.nspname = 'kalmex_private' and p.proname = 'kalmex_work_plan_propose' "
                        'and p.pronargs = 4').fetchone()
        # round 4: B4's text but its two lock lines, FOR NO KEY UPDATE (20261118121200)
        relock = lambda x: x.replace('\r\n', '\n').replace('for no key update', 'for update')  # noqa: E731
        assert want is None or relock(src[0]) == relock(want)
        assert src[0].count('for no key update') == 2
        wid, rid, planner = role_long_item(c, t, None)
        other = role_request(c, t)[0]
        assert refused(lambda: propose5(c, t, wid, planner, other))[0] == '42501'
        got = refused(lambda: _as(c, t, 'kalmex_work_plan_propose', t['ws'], wid, planner, plan(), rid))
        assert got and got[0] == '42501'
        with c.transaction():
            call(c, 'kalmex_work_plan_propose', t['ws'], wid, planner, plan())
        assert plans_of(c, wid) == [('approved', 'under_ask_amount')]


# ------------------------------------------------------------------ 30 N2 and O7

@pytest.mark.parametrize('usd', ['missing', 0, '1', -1, 'null'])
def test_db_front_begin_usd_required(t5, usd):
    """30 (N2, plant M14): a trip call with no usd, 0, a string, a negative amount or null: 22023, nothing stored, no
    ledger row. The trip reserves through kalmex_private.usage_reserve_own (O7)."""
    t = t5
    cid = new_chat(t['s'], t['owner'], t['ws'])
    rid, call_id = str(uuid.uuid4()), str(uuid.uuid4())
    body = {'call_id': call_id, 'model': 'claude-sonnet-5-5'}
    if usd != 'missing':
        body['usd'] = None if usd == 'null' else usd
    with db(t['s']) as c:
        def go():
            with c.transaction():
                c.execute('set local role service_role')
                c.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps({'role': 'service_role'}),))
                c.execute("select set_config('request.headers', %s, true)",
                          (json.dumps({'x-kalmex-workspace': t['ws']}),))
                return call(c, 'kalmex_front_begin', t['ws'], cid, rid, 'Hello', None, None, body, 'h',
                            str(t['owner'].user_id), '150')
        assert refused(go)[0] == '22023'
        assert c.execute('select count(*) from public.kalmex_requests where id = %s', (rid,)).fetchone()[0] == 0
        assert c.execute('select count(*) from public.kalmex_usage_ledger where id = %s', (call_id,)).fetchone()[0] == 0
        src = c.execute("select p.prosrc from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
                        "where n.nspname = 'kalmex_private' and p.proname = 'kalmex_front_begin'").fetchone()[0]
        assert 'kalmex_private.usage_reserve_own(' in src and 'reserve_kalmex_usage(' not in src


# ------------------------------------------------------------------ 31 32 D2 and the fresh access check

def _person_record(t, person, cid, ws=None):
    from services.brain.record import DbRecord
    from services.supabase_client import ScopedClient
    ws = ws or t['ws']
    return DbRecord(ScopedClient(t['s'].stack.url, t['s'].stack.anon_key, access_token=person.token,
                                 workspace_id=ws), ws, cid)


def test_db_access_check_fresh(team):
    """32 (attack 77 on the database, plant M11/M12): membership removed between two reads: the second is refused
    before any snapshot use and the store has no entry for the person."""
    from services.brain.record import RecordRefused
    from services.brain.snapshot import Snapshots
    t = team
    s, ws = t['s'], t['ws']
    person = s.sign_up()
    with db(s) as c:
        c.execute("insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, 'member')",
                  (ws, person.user_id))
    cid = new_chat(s, person, ws)
    store = Snapshots()
    record = _person_record(t, person, cid)
    store.warm(record, person.user_id)
    assert store.has(record, person.user_id)
    with db(s) as c:
        c.execute('delete from public.workspace_members where workspace_id = %s and user_id = %s', (ws, person.user_id))
    with pytest.raises(RecordRefused) as err:
        store.get(_person_record(t, person, cid), person.user_id)
    assert err.value.code in ('not_found', 'auth') and not store.has(record, person.user_id)


# ------------------------------------------------------------------ N-1 the replay branch, two connections

def _open_in_flight(t, wid, lease, call_id, hold: threading.Event, done: threading.Event, out: dict):
    with psycopg.connect(t['s'].stack.dsn()) as c:
        try:
            with c.transaction():
                out['open'] = call(c, 'kalmex_work_reserve', t['ws'], wid, lease, call_id,
                                   {**CALL, 'inputs': inputs()})
                hold.set()
                done.wait(10)
        except psycopg.Error as exc:
            out['open_error'] = exc.sqlstate
            hold.set()


@pytest.mark.parametrize('order', ['work_open_first', 'reserve_own_first'])
def test_n1_reserve_own_never_answers_replay_for_a_work_call_opened_in_flight(t5, order):
    """N-1: the C-a check is repeated inside usage_reserve_own's replay branch. Work open in flight,
    then usage_reserve_own with the same id (same business, the request's tag): 42501 (was replay 10 of 10). The other
    order: reserved, then the open is refused. 10 runs each."""
    from db.tests.test_b4_fix3_db import short_running
    t = t5
    for _ in range(10):
        with db(t['s']) as c:
            wid, rid, lease = short_running(c, t, 'quick')
        call_id = str(uuid.uuid4())
        tag = f'turn:{rid}'
        hold, done, out = threading.Event(), threading.Event(), {}
        if order == 'work_open_first':
            th = threading.Thread(target=_open_in_flight, args=(t, wid, lease, call_id, hold, done, out))
            th.start()
            assert hold.wait(10) and 'open' in out, masked(out)
            got = {}

            def own():
                with psycopg.connect(t['s'].stack.dsn(), autocommit=True) as c2:
                    got['r'] = refused(lambda: reserve_own(c2, t['ws'], call_id, tag))
            th2 = threading.Thread(target=own)
            th2.start()
            time.sleep(0.3)
            done.set()
            th.join(10), th2.join(10)
            assert got['r'] is not None and got['r'][0] == '42501', masked(got)
        else:
            with psycopg.connect(t['s'].stack.dsn()) as c1:
                with c1.transaction():
                    first = reserve_own(c1, t['ws'], call_id, tag)
                    assert first['outcome'] == 'reserved'
                    th = threading.Thread(target=_open_in_flight, args=(t, wid, lease, call_id, hold, done, out))
                    th.start()
                    time.sleep(0.3)
                done.set()
                th.join(10)
            assert out.get('open_error') == '42501' and 'open' not in out, masked(out)


# ------------------------------------------------------------------ N-3: plants M4 and M5 of the merge's check

def test_n3_m4_the_new_sweep_checks_again_after_its_locks(t5):
    """M4 (N-3): two role-held requests whose writer looks gone when the sweep's loop starts; the sweep is held at the
    first one it fails (its chat turn row is locked), and the other one's writer beats meanwhile. The sweep's re-check
    after taking the chat's lock and the row sees the beat: exactly one request fails, the one that beat stays."""
    t = t5
    with db(t['s']) as c:
        a = role_request(c, t)[0]
        b = role_request(c, t)[0]
        age(c, a), age(c, b)
    locker = psycopg.connect(t['s'].stack.dsn())
    locker.execute('select 1 from public.kalmex_chat_turns where id in (%s, %s) for update', (a, b))
    out = {}

    def sweep():
        with psycopg.connect(t['s'].stack.dsn(), autocommit=True) as c2:
            out['sweep'] = sweep_new(c2)
    th = threading.Thread(target=sweep)
    th.start()
    with psycopg.connect(t['s'].stack.dsn(), autocommit=True) as watch:
        for _ in range(100):
            waiting = watch.execute("select count(*) from pg_stat_activity where wait_event_type = 'Lock' "
                                    "and query like '%%kalmex_work_sweep%%'").fetchone()[0]
            if waiting:
                break
            time.sleep(0.05)
        assert waiting, 'the sweep never waited on the locked turn rows'
        beat = []
        for rid in (a, b):
            try:
                with watch.transaction():
                    watch.execute("set local lock_timeout = '300ms'")
                    watch.execute('update public.kalmex_requests set writer_at = now() where id = %s', (rid,))
                beat.append(rid)
            except psycopg.Error:
                pass
    assert len(beat) == 1, 'exactly one request (the one the sweep has not reached) could beat'
    locker.rollback()
    locker.close()
    th.join(20)
    with db(t['s']) as c:
        states = {rid: req(c, rid)[0] for rid in (a, b)}
    assert states[beat[0]] == 'received' and sorted(states.values()) == ['failed', 'received'], states


def test_n3_m5_an_old_sweep_never_hands_a_role_item_to_a_starter(t5):
    """M5 (N-3, N-2's probe): a queued role item past its grace with no lease (its starter died): the previous
    release's sweep hands it out, but the token it hands out serves nobody (the O2 fence holds for the starter as for
    the planner): a write with it is refused 55000 lease."""
    t = t5
    with db(t['s']) as c:
        rid, lease, cid, _ = role_request(c, t)
        wid = str(_as(c, t, 'kalmex_request_outcome', t['ws'], rid, {'outcome': 'delegate', 'ack': 'On it.', 'work': {
            'title': f'Queued role work {rid[:6]}', 'brief': 'b', 'kind': 'long', 'executor': 'inline'}},
            lease)['work_item_id'])
        with c.transaction():
            c.execute('set local session_replication_role = replica')
            c.execute("update public.kalmex_work_items set created_at = now() - interval '1 hour' where id = %s", (wid,))
        got = sweep_old(c)
        mine = [e for e in got.get('items') or [] if str(e['work_item_id']) == wid]
        assert mine and mine[0]['action'] == 'start', masked(got)
        bad = refused(lambda: _tx(c, 'kalmex_work_update', t['ws'], wid, mine[0]['token'], {'state': 'running'}))
        assert bad == ('55000', 'lease'), bad


# ------------------------------------------------------------------ the migration rule (brief, 18.68)

@pytest.mark.needs_source('supabase/migrations/20261118120600_conversation_control.sql')
def test_db_p3b_files_touch_no_frozen_file_and_share_no_version():
    """The two new files are add-only: the files before them are untouched by this step (checked on the branch by the
    migration guard), and their versions are new (no other migration of this folder shares them)."""
    names = sorted(p.name for p in MIGRATIONS.glob('*.sql'))
    versions = [n.split('_')[0] for n in names]
    for v in ('20261118120600', '20261118120700'):
        assert versions.count(v) == 1
    text = (MIGRATIONS / '20261118120600_conversation_control.sql').read_text(encoding='utf-8')
    assert not re.search(r'create\s+or\s+replace\s+function\s+(public\.)?kalmex_work_plan_propose', text, re.I)
    assert not re.search(r'(alter|drop)\s+(table|policy|trigger|index)', text, re.I)


def test_o2_residual_an_old_backend_replanning_a_role_item_never_starts_it(t5):
    """O2 residual (CONTRACT 18.68 (3)): an old backend replans a role item through the live 4-argument propose (the
    person's edit of a waiting card, then the old planner). B4's own rule already holds it: a replanned or edited
    version never starts by itself, so the card waits; the only first plan an old worker could make is the sweep's
    hand-out, fenced by the merge step (test_n3_m5 above, test_b5_p5_merge_db)."""
    t = t5
    with db(t['s']) as c:
        wid, rid, planner = role_long_item(c, t, {'tainted': True})
        first = propose5(c, t, wid, planner, rid)
        assert first['state'] == 'proposed'
        _as(c, t, 'kalmex_work_plan_edit', t['ws'], first['plan_id'], {'text': 'only the north'})
        assert state_of(c, wid) == 'planning'
        lapse_work(c, wid)                                   # the first planner is gone; the old one takes it
        old_planner = take(c, t['ws'], 'work', wid, 'planner')['token']
        again = _tx(c, 'kalmex_work_plan_propose', t['ws'], wid, old_planner, plan())
        assert again['state'] == 'proposed' and state_of(c, wid) == 'waiting_approval'
        assert plans_of(c, wid)[-1] == ('proposed', None) and decided_events(c, rid) == 0


@pytest.mark.needs_source('supabase/migrations/20261118120600_conversation_control.sql')
def test_every_new_leased_writer_goes_through_request_for_front():
    """CONTRACT 18.68 (3): a function of this step's files that reads or writes the role's lease of a request does it
    through kalmex_private.request_for_front (the lock order chat, request, front lease), except the trip that makes
    the lease (kalmex_front_begin)."""
    text = (MIGRATIONS / '20261118120600_conversation_control.sql').read_text(encoding='utf-8')
    bodies = re.split(r'(?=create (?:or replace )?function )', text)
    for body in bodies[1:]:
        name = re.match(r'create (?:or replace )?function ([\w.]+)', body).group(1)
        if 'front_leases' in body and name != 'kalmex_private.kalmex_front_begin':
            assert 'kalmex_private.request_for_front(' in body, name


def test_the_role_reads_access_only_with_the_persons_token(monkeypatch, request):
    """The request names its author and the chat history is read with that person's own token."""
    from db.tests.test_b5_conversation_acceptance import B5Model, outcome_block, post, ended
    from db.tests.chat_stream_fakes import business_with_a_key
    from db.tests import chat_fakes
    from db.tests.chat_record_helpers import api, new_chat as new_chat_route
    s = request.getfixturevalue('app_stack')
    from services.brain.record import DbRecord
    owner, ws = business_with_a_key(s, 'Access token business')
    model = B5Model()
    model.front = lambda call: outcome_block('answer', say='Hello there. Good to see you.')
    seen = []
    begin, history = DbRecord.front_begin, DbRecord.chat_rows

    def before(self, *args, **kw):
        seen.append(('begin', kw.get('person') == owner.user_id and self.workspace_id == ws))
        return begin(self, *args, **kw)

    def read(self, *args, **kw):
        token = getattr(self.client, 'access_token', None)
        seen.append(('history', bool(token) and token == owner.token and self.workspace_id == ws))
        return history(self, *args, **kw)

    monkeypatch.setattr(DbRecord, 'front_begin', before)
    monkeypatch.setattr(DbRecord, 'chat_rows', read)
    with model.installed():
        server = chat_fakes.serve(s.main.app)
        try:
            import httpx
            w = {'s': s, 'api': httpx.Client(base_url=server.url, timeout=60), 'ws': ws, 'owner': owner, 'model': model}
            cid = new_chat_route(w)
            rid, r, _ = post(w, cid, 'Hi')
            assert r.status_code == 202, r.text
            ended(w, rid)
            assert api(w, 'POST', f'/brain/v2/chats/{cid}/warm').status_code == 204
        finally:
            server.stop()
    assert set(seen) == {('begin', True), ('history', True)}


@pytest.mark.parametrize('args', ['', 'true', 'true, true', 'true, false', 'null, null', 'false, null'])
def test_every_sweep_refuses_a_business_bound_call_first(t5, args):
    """Round 2, ruling 9: every overload of the work sweep refuses a call bound to a business (42501, workspace access
    denied) before it reads any argument of its own. The B5 worker's overload checked `p_by_holder` first, so a
    business-bound call got 22023 instead (the isolation negative suite saw it once the catalog order made it test
    that overload)."""
    with db(t5['s']) as c:
        def go():
            with c.transaction():
                c.execute("select set_config('request.headers', %s, true)",
                          (json.dumps({'x-kalmex-workspace': t5['ws']}),))
                c.execute(f'select public.kalmex_work_sweep({args})')
        got = refused(go)
        assert got and got[0] == '42501', (args, got)
