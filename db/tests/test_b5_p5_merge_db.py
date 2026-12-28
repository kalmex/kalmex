"""S18 - B5-P5-MERGE (CONTRACT 18.48 N1, 18.49 O2, 18.57: C-a, F2, F3, the plant P2): the merge step's rules on a
database built with every migration and the test site's grants (P3a's `team`). Fakes only: the real database
functions, called as the server, the person or the previous release calls them; no provider, no model, no network.

  C-a  a work call's id is its work's: `usage_reserve_own` and the trip's pre-check refuse it (42501); a caller outside
       work can never settle its own figure into a work call's row (the check's measured harm)
  3a   the trip reserves its first call through `usage_reserve_own`
  N1   a request is judged by the lease of whoever holds it: on a role-held request a lapsed B4 lease row is ignored
       (and removed by the trip that takes it over), B4's request lease cannot be taken, and a writer without the
       role's lease is refused at the write; a rolling deploy (old and new sweeps together) and a rollback with
       brain_v2 on (only the previous release's functions) leave nothing stuck
  O2   an old worker never plans a role item: the previous release's sweep hands it out fenced; the new sweep hands it
       to its own worker
  F2   P3a's two deadlock cases against the new sweep, 50 runs each: never a deadlock, the role's write never lost
  F3   a linked reservation closed by the previous release's 5-argument settle leaves no own row reserved
  P2   the link's own key refuses a second open of one call id (the plant both test sets missed)

Lease tokens are never printed (planner_fakes.masked).
"""
from __future__ import annotations

import random
import threading
import time
import uuid
from pathlib import Path

import psycopg
import pytest

from db.tests.planner_fakes import masked
from db.tests.test_b4_fix1_db import CALL, lapse as lapse_work, starts_on_its_own
from db.tests.test_b4_fix3_db import short_running
from db.tests.test_b4_planner_db import inputs, long_item, take
from db.tests.test_b5_p3a_db import _as, lapse as lapse_front, refused, team, trip  # noqa: F401
from db.tests.test_b5_p5_carried_db import _measure, close_call, open_call, own_truth, reservation_of
from db.tests.test_request_record import as_person, call, db, new_chat

MIGRATIONS = Path(__file__).resolve().parents[2] / 'supabase' / 'migrations'
PLAN = {'kind': 'plan', 'plan': {'title': 'Tenders', 'tools': ['web_search'], 'steps': [
    {'n': 1, 'title': 'Search the tender sites', 'tools': ['web_search'], 'counts': {'rounds': 2, 'searches': 1}}]},
    'estimate_inputs': inputs()}


@pytest.fixture(scope='module')
def t5(team):
    t = {**team, 'owner_chat': new_chat(team['s'], team['owner'], team['ws'])}
    t['o'] = {**t, 'ws': team['other_ws'], 'owner': team['other'],
              'owner_chat': new_chat(team['s'], team['other'], team['other_ws'])}
    return t


# ------------------------------------------------------------------ helpers

def role_request(c, t, cid=None, message=None):
    """A request the conversation role holds: the trip took it ('yours'). (rid, lease, cid, message)."""
    cid = cid or new_chat(t['s'], t['owner'], t['ws'])
    rid, message = str(uuid.uuid4()), message or f'Role request {uuid.uuid4().hex[:6]}'
    got = trip(c, t, cid, rid, usd=None, message=message)[0]
    assert got['writer'] == 'yours', masked(got)
    return rid, got['lease'], cid, message


def role_item(c, t, kind='quick'):
    """A work item the role delegated (its request role-held). quick: running inline with its lease; long: queued.
    (wid, rid, lease of the work or None, cid, message)."""
    rid, lease, cid, message = role_request(c, t)
    out = _as(c, t, 'kalmex_request_outcome', t['ws'], rid, {'outcome': 'delegate', 'ack': 'On it.', 'work': {
        'title': f'Role work {rid[:6]}', 'brief': 'b', 'kind': kind, 'executor': 'inline'}}, lease)
    wid = str(out['work_item_id'])
    work_lease = None
    if kind != 'long':
        work_lease = take(c, t['ws'], 'work', wid, 'inline')['token']
        with starts_on_its_own(c, t['ws']), c.transaction():
            call(c, 'kalmex_work_update', t['ws'], wid, work_lease, {'state': 'running', 'heartbeat': True})
    return wid, rid, work_lease, cid, message


def planning(c, t, wid):
    """The item is planning and its planner died (its lease ran out)."""
    planner = take(c, t['ws'], 'work', wid, 'planner')['token']
    with c.transaction():
        call(c, 'kalmex_work_update', t['ws'], wid, planner, {'state': 'planning'})
    lapse_work(c, wid)


def sweep_new(c) -> dict:
    """The B5 worker's sweep (this step's overload)."""
    with c.transaction():
        return c.execute('select public.kalmex_work_sweep(true, true)').fetchone()[0]


def sweep_old(c) -> dict:
    """The previous release's worker's sweep (the 0-argument one, unchanged)."""
    with c.transaction():
        return c.execute('select public.kalmex_work_sweep()').fetchone()[0]


def handed(got: dict, wid: str) -> list[dict]:
    return [e for e in (got.get('items') or []) if str(e['work_item_id']) == str(wid)]


def reserve_own(c, ws, cid, tag, amount=0.01):
    """`usage_reserve_own` as the trip (a caller outside work) asks it."""
    with c.transaction():
        return c.execute(
            'select kalmex_private.usage_reserve_own(%s::uuid, %s::uuid, %s, %s, %s, %s, %s, true, %s::numeric, '
            '%s::numeric, 150::numeric)',
            (ws, cid, 'anthropic', 'claude-sonnet-5-5', 'conversation', 'conversation', tag, amount, amount)).fetchone()[0]


def ledger(c, lid):
    return c.execute('select user_id, build, status, basis, estimate_usd, cost_usd from public.kalmex_usage_ledger '
                     'where id = %s', (lid,)).fetchone()


def req(c, rid):
    return c.execute('select state, live_text, outcome, failure from public.kalmex_requests where id = %s',
                     (rid,)).fetchone()


def b4_request_lease(c, rid):
    return c.execute("select until > clock_timestamp() from kalmex_private.leases where subject = 'request' "
                     'and subject_id = %s', (rid,)).fetchone()


def age(c, rid, seconds=50):
    c.execute('update public.kalmex_requests set writer_at = now() - make_interval(secs => %s), live_at = null '
              'where id = %s', (seconds, rid))


# ------------------------------------------------------------------ C-a: a work call's id is its work's

def test_ca_usage_reserve_own_refuses_every_id_a_work_call_names(t5):
    """F1's owners that answered `replay` (a linked work call's id under its own business and tag, another item's
    call) and the others a link names (a tombstone, another business's call): 42501 each, nothing written. A new id
    is still reserved."""
    t = t5
    with db(t['s']) as c:
        wid, rid, lease = short_running(c, t, 'quick')
        x2 = str(uuid.uuid4())
        open_call(c, t['ws'], wid, lease, x2, payload={**CALL, 'inputs': inputs()})
        xr = str(uuid.uuid4())
        close_call(c, t['ws'], wid, lease, xr, False)                       # the tombstone
        wj, rj, lj = short_running(c, t, 'quick')
        xj = str(uuid.uuid4())
        open_call(c, t['ws'], wj, lj, xj, payload={**CALL, 'inputs': inputs()})
        o = t['o']
        wk, rk, lk = short_running(c, o, 'quick')
        xk = str(uuid.uuid4())
        open_call(c, o['ws'], wk, lk, xk, payload={**CALL, 'inputs': inputs()})
        for lid, tag in ((x2, f'turn:{rid}'), (xj, f'turn:{rj}'), (xr, f'turn:{rid}'), (xk, f'turn:{rk}')):
            before = ledger(c, lid)
            assert refused(lambda: reserve_own(c, t['ws'], lid, tag)) == ('42501', None), lid == x2
            assert ledger(c, lid) == before
        fresh = str(uuid.uuid4())
        assert reserve_own(c, t['ws'], fresh, f'turn:{rid}')['outcome'] == 'reserved'


def test_ca_the_trip_refuses_a_work_calls_id_of_its_own_request(t5):
    """The trip's own pre-check (P3a's lines 73 to 77) accepted any reserved row of this business and this request's
    tag; the turn and the work it delegates share that tag. A work call's id: 42501, nothing written."""
    t = t5
    with db(t['s']) as c:
        wid, rid, lease, cid, message = role_item(c, t, 'quick')
        x = str(uuid.uuid4())
        open_call(c, t['ws'], wid, lease, x, payload={**CALL, 'inputs': inputs()})
        before = (ledger(c, x), c.execute('select token, generation from kalmex_private.front_leases where request_id = %s',
                                          (rid,)).fetchone())
        got = refused(lambda: trip(c, t, cid, rid, usd=0.02, call_id=x, message=message, holder='h-again'))
        assert got == ('42501', None), got
        assert (ledger(c, x), c.execute('select token, generation from kalmex_private.front_leases where request_id = %s',
                                        (rid,)).fetchone()) == before


def test_ca_a_foreign_settle_never_writes_its_figure_into_a_work_row(t5):
    """The check's measured harm (F1): a caller outside work that was told `replay` for a work call's row settled its
    own figure (0.000123) into it; the work's measured settle then answered `already` and the close counted 0.000123.
    Now the caller is refused before it settles; the work's own figure (0.06) is the one counted."""
    t = t5
    with db(t['s']) as c:
        wid, rid, lease = short_running(c, t, 'quick')
        x = str(uuid.uuid4())
        open_call(c, t['ws'], wid, lease, x, payload={**CALL, 'inputs': inputs()})

        def foreign():                      # the trip's client: settles only what usage_reserve_own handed it
            got = reserve_own(c, t['ws'], x, f'turn:{rid}')
            if got['outcome'] in ('reserved', 'replay'):
                _measure(c, t['ws'], x, 0.000123)
        foreign_answer = refused(foreign)
        _measure(c, t['ws'], x, 0.06)                      # the meter's measured settle of the call's own row
        closed = close_call(c, t['ws'], wid, lease, x, True)
        spent = float(c.execute('select spent_usd from public.kalmex_work_items where id = %s', (wid,)).fetchone()[0])
        assert foreign_answer == ('42501', None), foreign_answer
        assert float(closed['cost_usd']) == pytest.approx(0.06) and spent == pytest.approx(0.06)
        assert own_truth(c, wid)[0] == pytest.approx(0.06)


# ------------------------------------------------------------------ 3a: the trip's reserve

def test_3a_the_trip_reserves_through_usage_reserve_own(t5):
    """CONTRACT 18.35 Q5 (the second merger): the trip's body calls `usage_reserve_own`, never S11's reserve
    directly; one public guard, the generated one; a new call id is reserved under the request's tag."""
    t = t5
    with db(t['s']) as c:
        src = c.execute("select p.prosrc from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
                        "where n.nspname = 'kalmex_private' and p.proname = 'kalmex_front_begin'").fetchall()
        assert len(src) == 1
        assert 'kalmex_private.usage_reserve_own(' in src[0][0] and 'reserve_kalmex_usage(' not in src[0][0]
        assert c.execute("select count(*) from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
                         "where n.nspname = 'public' and p.proname = 'kalmex_front_begin'").fetchone()[0] == 1
        cid = new_chat(t['s'], t['owner'], t['ws'])
        rid = str(uuid.uuid4())
        got, body = trip(c, t, cid, rid, usd=0.02)
        assert got['reserved'] is True and ledger(c, body['call_id'])[1:3] == (f'turn:{rid}', 'reserved')


# ------------------------------------------------------------------ N1: the holder's lease

def test_n1_rolling_deploy_a_role_held_request_is_left_alone_by_both_sweeps(t5):
    """Check P3a-2 item 7 (b): a legacy writer of the previous release died (its B4 lease lapsed); the outbox replay
    reached the new release and the trip took the request over. The trip removed the dead writer's B4 row, so the
    previous release's sweep (0 arguments) and the new one, ticking in turn while the role beats, leave it; the role's
    commit stands."""
    t = t5
    with db(t['s']) as c:
        cid = new_chat(t['s'], t['owner'], t['ws'])
        rid, message = str(uuid.uuid4()), 'Started by the previous release'
        with as_person(c, t['owner'], t['ws']):
            call(c, 'kalmex_request_begin', t['ws'], cid, rid, message, None, None)
        with c.transaction():
            call(c, 'kalmex_lease_take', t['ws'], 'request', rid, 'writer', 'legacy-process')
        c.execute("update kalmex_private.leases set until = now() - interval '1 minute' where subject = 'request' "
                  'and subject_id = %s', (rid,))
        got = trip(c, t, cid, rid, usd=None, message=message, holder='h-new')[0]
        assert got['writer'] == 'yours'
        assert b4_request_lease(c, rid) is None, 'the dead writer\'s B4 lease row is still there'
        for tick in range(3):
            _as(c, t, 'kalmex_front_beat', t['ws'], rid, got['lease'], False)
            sweep_old(c)
            sweep_new(c)
            assert req(c, rid)[0] == 'received', tick
        assert _as(c, t, 'kalmex_request_outcome', t['ws'], rid, {'outcome': 'answer', 'answer': {
            'text': 'The role answered.'}}, got['lease'])['state'] == 'answered'


def test_n1_the_new_sweep_judges_a_role_held_request_by_the_roles_lease(t5):
    """A lapsed B4 lease row on a role-held request is ignored (a row the trip did not remove: written past every
    function here); the role's own rule decides: its beat keeps the request alive, 45 s with no save and no beat
    fail it (writer_gone). A request no role holds keeps B4's rule."""
    t = t5
    with db(t['s']) as c:
        rid, lease, cid, _ = role_request(c, t)
        with c.transaction():
            c.execute('set local session_replication_role = replica')
            c.execute("insert into kalmex_private.leases (subject, subject_id, user_id, token, generation, kind, holder, "
                      "beat_at, until) values ('request', %s, %s, gen_random_uuid(), 1, 'writer', 'legacy', "
                      "now() - interval '2 minutes', now() - interval '1 minute')", (rid, t['ws']))
        sweep_new(c)
        assert req(c, rid)[0] == 'received'
        age(c, rid)                                   # silent for 50 s, then the role beats
        _as(c, t, 'kalmex_front_beat', t['ws'], rid, lease, False)
        sweep_new(c)
        assert req(c, rid)[0] == 'received'
        age(c, rid)                                   # nothing saved and no beat for 50 s: the role is gone
        sweep_new(c)
        state, _, _, failure = req(c, rid)
        assert (state, failure['code']) == ('failed', 'writer_gone')
        # no role: B4's own rule, unchanged
        plain = str(uuid.uuid4())
        with as_person(c, t['owner'], t['ws']):
            call(c, 'kalmex_request_begin', t['ws'], cid, plain, 'No role here', None, None)
        with c.transaction():
            call(c, 'kalmex_lease_take', t['ws'], 'request', plain, 'writer', 'legacy-process')
        c.execute("update kalmex_private.leases set until = now() - interval '1 minute' where subject = 'request' "
                  'and subject_id = %s', (plain,))
        sweep_new(c)
        assert req(c, plain)[0] == 'failed'


def test_n1_an_old_release_writer_is_refused_at_the_write_on_a_role_held_request(t5):
    """Check P3a-2 item 7 (a): the role holds the request; the previous release's legacy writer cannot take B4's
    request lease (55000 held) and is refused at every write of live words or an outcome (55000 lease), nothing
    changed; the role writes and its answer is the one answer. On a request no role holds the previous release's
    writer writes exactly as before (the live release unaffected)."""
    t = t5
    ws = t['ws']
    with db(t['s']) as c:
        rid, lease, cid, _ = role_request(c, t)

        def take_b4():
            with c.transaction():
                call(c, 'kalmex_lease_take', ws, 'request', rid, 'writer', 'legacy-process')
        assert refused(take_b4) == ('55000', 'held')
        before = req(c, rid)
        old = [lambda: _as(c, t, 'kalmex_request_live', ws, rid, 'answer', 'Legacy words', 'conversation'),
               lambda: _as(c, t, 'kalmex_request_outcome', ws, rid, {'outcome': 'answer', 'answer': {'text': 'Legacy.'}}),
               lambda: _as(c, t, 'kalmex_request_answer', ws, rid, {'kind': 'answer', 'text': 'Legacy direct.'}),
               lambda: _as(c, t, 'kalmex_request_outcome', ws, rid, {
                   'outcome': 'delegate', 'ack': 'On it.', 'work': {'title': 'Legacy work', 'brief': 'b', 'kind': 'quick',
                                                                    'executor': 'inline'}})]
        assert [refused(f) for f in old] == [('55000', 'lease')] * 4
        assert req(c, rid) == before
        assert _as(c, t, 'kalmex_request_live', ws, rid, 'answer', 'Role words', 'conversation', lease, 1)['saved']
        assert _as(c, t, 'kalmex_request_outcome', ws, rid, {'outcome': 'answer', 'answer': {'text': 'Role answer.'}},
                   lease)['state'] == 'answered'
        assert c.execute('select text from public.kalmex_request_answers where request_id = %s',
                         (rid,)).fetchall() == [('Role answer.',)]
        # no role holds it: the previous release's writer, as on core-dev
        plain = str(uuid.uuid4())
        with as_person(c, t['owner'], ws):
            call(c, 'kalmex_request_begin', ws, cid, plain, 'Legacy request', None, None)
        with c.transaction():
            assert call(c, 'kalmex_lease_take', ws, 'request', plain, 'writer', 'legacy-process')['token']
        assert _as(c, t, 'kalmex_request_live', ws, plain, 'answer', 'Legacy words', 'conversation')['saved'] is True
        assert _as(c, t, 'kalmex_request_outcome', ws, plain, {'outcome': 'answer', 'answer': {'text': 'Legacy.'}})[
            'state'] == 'answered'


def test_n1_rollback_with_brain_v2_on_leaves_nothing_stuck(t5):
    """Only the previous release runs (a rollback with brain_v2 on) while role-held requests and role items exist:
    its writer cannot write the role's request, it may fail it (it ends its turn); a role request nobody writes is
    failed by its sweep after 45 s; a role item whose planner died is never planned by an old worker (its hand-out is
    fenced) and ends in plain words after its attempts. A request and an item no role holds: as on core-dev."""
    t = t5
    ws = t['ws']
    with db(t['s']) as c:
        # the legacy writer gives up: its failure stands
        rid, lease, cid, message = role_request(c, t)
        lapse_front(c, rid)
        age(c, rid)
        with as_person(c, t['owner'], ws):
            call(c, 'kalmex_request_begin', ws, cid, rid, message, None, None)      # the outbox replay, old release
        assert refused(lambda: _as(c, t, 'kalmex_request_live', ws, rid, 'answer', 'Legacy', 'conversation')) == \
            ('55000', 'lease')
        assert _as(c, t, 'kalmex_request_fail', ws, rid, {'code': 'provider_error'})['state'] == 'failed'
        # nobody writes: the previous release's sweep fails it (45 s rule, no B4 row on a role-held request)
        silent, _, _, _ = role_request(c, t, cid=cid)
        lapse_front(c, silent)
        age(c, silent)
        sweep_old(c)
        assert req(c, silent)[0] == 'failed'
        # a role item whose planner died: handed out fenced by the old sweep, never planned, ended in plain words
        wid, wrid, _, _, _ = role_item(c, t, 'long')
        planning(c, t, wid)
        tokens = []
        for _ in range(4):
            got = sweep_old(c)
            tokens += [e['token'] for e in handed(got, wid) if e['action'] in ('plan', 'repropose', 'start')]
            if c.execute('select state from public.kalmex_work_items where id = %s', (wid,)).fetchone()[0] in (
                    'failed', 'stopped', 'done'):
                break
        assert tokens, 'the old sweep did not hand the role item out'
        for token in tokens:
            assert refused(lambda: call(c, 'kalmex_work_plan_propose', ws, wid, token, PLAN)) == ('55000', 'lease')
            assert refused(lambda: call(c, 'kalmex_work_update', ws, wid, token, {'heartbeat': True})) == \
                ('55000', 'lease')
        state, reason = c.execute('select state, reason_code from public.kalmex_work_items where id = %s',
                                  (wid,)).fetchone()
        assert (state, reason) == ('failed', 'planning_stopped')
        assert c.execute('select count(*) from public.kalmex_work_plans where work_item_id = %s', (wid,)).fetchone()[0] == 0
        # no role: the previous release's sweep hands its own item out with a token that serves
        lw, _ = long_item(c, t['owner'], ws, t['owner_chat'])
        planning(c, t, lw)
        mine = handed(sweep_old(c), lw)
        assert [e['action'] for e in mine] == ['plan']
        with c.transaction():
            assert call(c, 'kalmex_work_plan_propose', ws, lw, mine[0]['token'], PLAN)['plan_id']


def test_o2_rolling_deploy_the_new_sweep_hands_a_role_item_to_its_own_worker(t5):
    """The same role item taken over by the new sweep: a planner's token that serves; the new worker plans it."""
    t = t5
    with db(t['s']) as c:
        wid, _, _, _, _ = role_item(c, t, 'long')
        planning(c, t, wid)
        mine = handed(sweep_new(c), wid)
        assert [e['action'] for e in mine] == ['plan']
        with c.transaction():
            assert call(c, 'kalmex_work_plan_propose', t['ws'], wid, mine[0]['token'], PLAN)['plan_id']


# ------------------------------------------------------------------ F2: P3a's two deadlock cases, 50 runs each

def _qualifying(c, t, cid):
    """A role-held request the sweep would fail: the role's lease ran out and nothing was saved for 50 s; the role's
    token still writes it (a lapsed lease nobody took is re-taken by its own token)."""
    rid, lease, _, _ = role_request(c, t, cid=cid)
    lapse_front(c, rid)
    age(c, rid)
    return rid, lease


@pytest.mark.parametrize('first', ['the_commit', 'the_sweep'])
def test_f2_the_new_sweep_and_a_leased_commit_never_deadlock(t5, first):
    """P3a's S4 (check P3a-2 L6, VERIFY P5-3 F2), 50 runs each, against the REAL new sweep, both deadlock_timeout
    settings. the_commit: the role's commit holds the chat's lock first; the sweep never waits for it (it skips the
    chat) and the role's answer stands. the_sweep: the sweep takes the chat and the row first and holds them; the
    role's commit waits for the chat, never for the row while holding it, and is answered 55000 (the request failed,
    no write lost). No 40P01 on either side in any run."""
    t = t5
    s, ws = t['s'], t['ws']
    cid = new_chat(s, t['owner'], ws)
    body = {'outcome': 'answer', 'answer': {'text': 'The one answer.'}}
    for run in range(50):
        with db(s) as c:
            rid, lease = _qualifying(c, t, cid)
        side, held, swept = {}, threading.Event(), threading.Event()
        timeout = '200ms' if run % 2 else '1s'

        def commit():
            try:
                with db(s) as c1:
                    with c1.transaction():
                        if first == 'the_commit':
                            c1.execute('select pg_advisory_xact_lock(hashtextextended(%s, 0))', (cid,))
                            held.set()
                            side['sweep_did_not_wait'] = swept.wait(30)
                        else:
                            swept.wait(30)
                            time.sleep(random.uniform(0, 0.05))
                        with as_person(c1, t['owner'], ws):
                            side['commit'] = call(c1, 'kalmex_request_outcome', ws, rid, body, lease)
            except psycopg.Error as exc:
                side['commit'] = exc.sqlstate

        def sweep():
            try:
                with db(s) as c2:
                    with c2.transaction():
                        c2.execute(f"set local deadlock_timeout = '{timeout}'")
                        if first == 'the_commit':
                            held.wait(30)
                        side['sweep'] = c2.execute('select public.kalmex_work_sweep(true, true)').fetchone()[0]
                        swept.set()
                        if first == 'the_sweep':
                            time.sleep(0.3)                 # holds the chat and the row while the commit arrives
            except psycopg.Error as exc:
                side['sweep'] = exc.sqlstate
                swept.set()
        threads = [threading.Thread(target=commit), threading.Thread(target=sweep)]
        for th in threads:
            th.start()
        for th in threads:
            th.join(60)
        with db(s) as c:
            state, _, _, failure = req(c, rid)
            answers = c.execute('select text from public.kalmex_request_answers where request_id = %s',
                                (rid,)).fetchall()
        assert isinstance(side.get('sweep'), dict) and side['sweep'].get('swept') is True, (run, side.get('sweep'))
        if first == 'the_commit':
            assert side.get('sweep_did_not_wait') is True, (run, 'the sweep waited for the chat a commit holds')
            assert isinstance(side.get('commit'), dict) and side['commit']['state'] == 'answered', (run, side.get('commit'))
            assert (state, answers) == ('answered', [('The one answer.',)]), run
        else:
            assert side.get('commit') == '55000', (run, side.get('commit'))
            assert (state, failure['code'], answers) == ('failed', 'writer_gone', []), run


# ------------------------------------------------------------------ F3: the own row is never stranded

def test_f3_a_previous_release_settle_on_a_linked_reservation_never_strands_the_own_row(t5):
    """VERIFY P5-3 F3: the previous release's 5-argument settle names a linked reservation and another row: it closes
    the reservation at that row's figure. The call's close then ends its own row too (no 600 s wait), the records
    follow the own rows, and the next call of the item is granted."""
    t = t5
    with db(t['s']) as c:
        wid, rid, lease = short_running(c, t, 'quick')
        x = str(uuid.uuid4())
        open_call(c, t['ws'], wid, lease, x, payload={**CALL, 'inputs': inputs()})
        res = reservation_of(c, x)
        other = str(uuid.uuid4())
        c.execute("insert into public.kalmex_usage_ledger (id, user_id, provider, feature, build, specialist, status, "
                  "basis, estimate_usd, cost_usd, settled_at) values (%s, %s, 'anthropic', 'work.do', %s, 'work', "
                  "'settled', 'measured', 0.01, 0.01, now())", (other, t['ws'], f'turn:{rid}'))
        with c.transaction():
            call(c, 'kalmex_work_settle', t['ws'], wid, lease, res, other)      # the previous release's settle
        assert ledger(c, x)[2] == 'reserved'
        got = close_call(c, t['ws'], wid, lease, x, True)
        assert got.get('replay') is True
        assert ledger(c, x)[2] != 'reserved', 'the call\'s own row is still reserved'
        assert c.execute('select open from kalmex_private.work_ledger_state(%s)', (wid,)).fetchone()[0] == 0
        spent = float(c.execute('select spent_usd from public.kalmex_work_items where id = %s', (wid,)).fetchone()[0])
        assert spent == pytest.approx(own_truth(c, wid)[0], abs=1e-6)
        nxt = open_call(c, t['ws'], wid, lease, str(uuid.uuid4()), payload={**CALL, 'inputs': inputs()})
        assert nxt['reservation_id']


# ------------------------------------------------------------------ P2: the link's own key

def test_p2_the_links_key_refuses_a_second_open_of_one_call_id(t5):
    """The plant P2 (the link insert `on conflict do nothing`) passed both test sets: S11's key behind it rolled the
    second open back anyway. Here the link's key itself must refuse: two opens of one call id on two items of one
    business, the second waiting for the first's commit, are answered 23505 on `work_calls_pkey`; one link, one
    reservation, one row."""
    t = t5
    s, ws = t['s'], t['ws']
    with db(s) as c:
        w1, _, l1 = short_running(c, t, 'quick')
        w2, _, l2 = short_running(c, t, 'quick')
    x = str(uuid.uuid4())
    first = db(s)
    first.autocommit = False
    second = {}
    try:
        call(first, 'kalmex_work_reserve', ws, w1, l1, x, {**CALL, 'inputs': inputs()})

        def other():
            with db(s) as c2:
                try:
                    with c2.transaction():
                        second['got'] = call(c2, 'kalmex_work_reserve', ws, w2, l2, x, {**CALL, 'inputs': inputs()})
                except psycopg.Error as exc:
                    second['got'] = (exc.sqlstate, exc.diag.constraint_name)
        th = threading.Thread(target=other)
        th.start()
        time.sleep(1.0)
        first.commit()
        th.join(30)
    finally:
        first.close()
    assert second.get('got') == ('23505', 'work_calls_pkey'), masked(second.get('got'))
    with db(s) as c:
        assert c.execute('select count(*) from kalmex_private.work_calls where call_id = %s', (x,)).fetchone()[0] == 1
        assert c.execute("select count(*) from kalmex_private.work_reservations where work_item_id = %s and "
                         "state = 'open'", (w2,)).fetchone()[0] == 0
        assert c.execute('select count(*) from public.kalmex_usage_ledger where id = %s', (x,)).fetchone()[0] == 1


# ------------------------------------------------------------------ the new sweep itself

def test_the_new_sweep_answers_as_the_b5_sweep_and_the_live_ones_keep_their_bodies(t5):
    """The overload answers `swept`, `items`, `repairs`; it asks for p_by_holder true; only the service role may call
    it. The 0-argument sweep (the live worker's) and P5's boolean overload keep their bodies from their own files."""
    t = t5
    with db(t['s']) as c:
        got = sweep_new(c)
        assert set(got) == {'swept', 'items', 'repairs'}
        assert refused(lambda: c.execute('select public.kalmex_work_sweep(true, false)')) == ('22023', None)
        oid = c.execute("select 'public.kalmex_work_sweep(boolean, boolean)'::regprocedure::oid").fetchone()[0]
        rights = c.execute("select has_function_privilege('service_role', %s, 'execute'), "
                           "has_function_privilege('authenticated', %s, 'execute'), "
                           "has_function_privilege('anon', %s, 'execute')", (oid, oid, oid)).fetchone()
        assert rights == (True, False, False)
        bodies = dict(c.execute("select pg_get_function_identity_arguments(p.oid), p.prosrc from pg_proc p "
                                "join pg_namespace n on n.oid = p.pronamespace where n.nspname = 'public' "
                                "and p.proname = 'kalmex_work_sweep'").fetchall())
    # round 4: the 0-argument sweep is the body of 20261118121200 (B4's but its lock lines,
    # and wait-free after its rows: skip locked rows, a try of each chat's lock)
    flat = lambda text: ' '.join(text.split())  # noqa: E731
    assert 'front_leases' not in bodies[''] and 'skip locked' in bodies['']
    lock_order, paid_calls = (MIGRATIONS / name for name in ('20261118121200_chat_lock_order_live.sql', '20261118120400_paid_call_guards.sql'))
    if lock_order.is_file():             # from before the start file: not in every copy
        assert flat(bodies['']) in flat(lock_order.read_text(encoding='utf-8'))
        assert flat(bodies['p_repairs boolean']) in flat(paid_calls.read_text(encoding='utf-8'))
