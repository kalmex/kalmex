"""B4 fix round 1: the database's rules the first independent check
found missing or untested, one at a time.

  - liveness: every row group of the state table, the sweep run three times: the item ends, or is handed to one
    actor, and is never left "working" with nobody acting
  - money: a paid call of a tool is reserved with the doing rule and priced from token counts, never below the
    approved rates; a lease taken outside the sweep closes the old generation's reservations
  - the gaps of the check's plants: a reservation while a pause is asked, the re-plan limit, a settle that would hide
    an overrun, an admin and another admin's private work, a resume of running work, leaked reservations settled at
    what was reserved
  - the approver "owner" refused until it is built; a near-zero price refused
"""
from __future__ import annotations

import json
import uuid
from contextlib import contextmanager

import psycopg
import pytest

from db.tests.test_b4_planner_db import inputs, long_item, proposed_item, take  # noqa: F401
from db.tests.test_request_record import as_person, begin, call, db, delegate, new_chat, team  # noqa: F401

CALL = {'kind': 'doing', 'input_tokens': 12000, 'new_tokens': 0, 'max_output': 4000, 'max_searches': 0}


def sweep(c, times=3) -> list[dict]:
    """The sweep, run `times` times as the worker's platform service runs it (no business named)."""
    out = []
    for _ in range(times):
        with c.transaction():
            out.append(c.execute('select public.kalmex_work_sweep()').fetchone()[0])
    return out


def taken(results, wid) -> list[str]:
    return [e['action'] for r in results for e in (r.get('items') or []) if str(e['work_item_id']) == str(wid)]


def row(c, wid) -> dict:
    cur = c.execute('select * from public.kalmex_work_items where id = %s', (wid,))
    return dict(zip([d.name for d in cur.description], cur.fetchone()))


def answers(c, rid) -> list:
    return c.execute('select kind, text from public.kalmex_request_answers where request_id = %s', (rid,)).fetchall()


def lapse(c, wid):
    """The engine's process is gone: its lease ran out on the database's clock."""
    c.execute("update kalmex_private.leases set until = now() - interval '1 minute' where subject = 'work' "
              'and subject_id = %s', (wid,))


def age(c, wid, seconds=120):
    """A queued item older than the sweep's grace (the identity rule of a work item is left aside for this setup)."""
    with c.transaction():
        c.execute("set local session_replication_role = replica")
        c.execute("update public.kalmex_work_items set created_at = now() - make_interval(secs => %s) where id = %s",
                  (seconds, wid))


def running_item(c, t, person=None, cid=None):
    """A long item approved by its author and claimed by a worker (its lease taken): (wid, rid, lease)."""
    wid, rid, pid, _ = proposed_item(c, t, person=person, cid=cid)
    with as_person(c, person or t['owner'], t['ws']):
        call(c, 'kalmex_work_plan_decide', t['ws'], pid, 'approve', str(uuid.uuid4()))
    lease = take(c, t['ws'], 'work', wid, 'worker')['token']
    return wid, rid, lease


@contextmanager
def starts_on_its_own(c, ws):
    """S18.310: a think or quick item starts on its own only under the business's ask amount (the default 1.00 holds both
    ceilings). A test business left at "always ask" by a long work fixture (`proposed_item` sets 0 and keeps it) gets the
    default for this start only, and its own amount back after."""
    old = c.execute('select plan_ask_usd from public.kalmex_work_settings where user_id = %s', (ws,)).fetchone()
    c.execute('insert into public.kalmex_work_settings (user_id, plan_ask_usd) values (%s, 1.00) '
              'on conflict (user_id) do update set plan_ask_usd = 1.00', (ws,))
    try:
        yield
    finally:
        if old is not None:
            c.execute('update public.kalmex_work_settings set plan_ask_usd = %s where user_id = %s', (old[0], ws))


def quick_running(c, t):
    """A quick item running inline in the API process (its inline lease taken): (wid, rid, lease)."""
    rid, _ = begin(c, t['owner'], t['ws'], t['owner_chat'], f'Quick look {uuid.uuid4().hex[:6]}')
    wid = delegate(c, t['owner'], t['ws'], rid, kind='quick', executor='inline')['work_item_id']
    lease = take(c, t['ws'], 'work', wid, 'inline')['token']
    with starts_on_its_own(c, t['ws']), c.transaction():
        call(c, 'kalmex_work_update', t['ws'], wid, lease, {'state': 'running', 'heartbeat': True})
    return wid, rid, lease


def reserve(c, t, wid, lease, payload=None):
    with c.transaction():
        return call(c, 'kalmex_work_reserve', t['ws'], wid, lease, payload or CALL)


def refused(c, fn, *args) -> tuple[str | None, str | None]:
    try:
        with c.transaction():
            call(c, fn, *args)
        return None, None
    except psycopg.Error as exc:
        return type(exc).__name__, getattr(exc.diag, 'message_hint', None)


def ledger_row(c, ws, rid, cost, feature='work.do') -> str:
    lid = str(uuid.uuid4())
    c.execute("insert into public.kalmex_usage_ledger (id, user_id, provider, feature, build, specialist, status, basis, "
              "estimate_usd, cost_usd, settled_at) values (%s, %s, 'anthropic', %s, %s, 'work', 'settled', 'measured', "
              '%s, %s, now())', (lid, ws, feature, f'turn:{rid}', cost, cost))
    return lid


# ------------------------------------------------------------------ B2: the state table, row by row

def test_a_quick_item_stopped_whose_engine_died_is_stopped_by_the_sweep(team):
    """Row: running inline, lease dead, stop flag set (VERIFY B2 a)."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = quick_running(c, t)
        with as_person(c, t['owner'], t['ws']):
            got = call(c, 'kalmex_work_stop', t['ws'], wid)
        assert got['stopping'] is True and row(c, wid)['state'] == 'running'      # the engine stops at its safe point
        lapse(c, wid)                                                              # ... but the engine is gone
        results = sweep(c)
        w = row(c, wid)
        assert w['state'] == 'stopped' and [a[0] for a in answers(c, rid)] == ['stopped'], (w['state'], answers(c, rid))
        assert c.execute('select state from public.kalmex_requests where id = %s', (rid,)).fetchone()[0] == 'stopped'
        assert taken(results, wid) == []          # nothing handed to anyone: it ended in the sweep's transaction


@pytest.mark.parametrize('handle', ['failed', 'completed'])
def test_a_worker_item_whose_handle_ended_is_requeued_then_failed_after_three_takeovers(team, handle):
    """Rows: running in the worker, lease dead, handle failed (VERIFY B2 b) or completed (B2 c). The sweep hands the
    item to the queue once per takeover and ends it after max_attempts: bounded whatever the handle does."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_item(c, t)
        old_job = row(c, wid)['job_id']
        for n in range(1, 4):
            lapse(c, wid)
            c.execute('update public.kalmex_jobs set status = %s where id = %s', (handle, row(c, wid)['job_id']))
            results = sweep(c)
            w = row(c, wid)
            assert w['state'] == 'running' and w['swept'] == n, (n, w['state'], w['swept'])
            assert taken(results, wid) == ['fenced']                       # once in three sweeps, never again
            job = c.execute('select status, context from public.kalmex_jobs where id = %s', (w['job_id'],)).fetchone()
            assert w['job_id'] != old_job and job == ('waiting', {}), job  # a new handle waits in the queue
            old_job = w['job_id']
            # the next worker claims it and its engine dies too
            c.execute("update public.kalmex_jobs set status = 'working' where id = %s", (w['job_id'],))
            take(c, t['ws'], 'work', wid, 'worker')
        lapse(c, wid)
        c.execute('update public.kalmex_jobs set status = %s where id = %s', (handle, row(c, wid)['job_id']))
        sweep(c)
        w = row(c, wid)
        assert (w['state'], w['reason_code']) == ('failed', 'work_stopped') and [a[0] for a in answers(c, rid)] == ['failed']


def test_a_worker_item_whose_handle_waits_in_the_queue_is_the_queues(team):
    """Row: running in the worker, no live lease, handle waiting: the worker's claim is its actor."""
    t = team
    with db(t['s']) as c:
        wid, rid, pid, _ = proposed_item(c, t)
        with as_person(c, t['owner'], t['ws']):
            call(c, 'kalmex_work_plan_decide', t['ws'], pid, 'approve', str(uuid.uuid4()))
        lapse(c, wid)                                  # the planner's lease is gone; the handle waits for a worker
        results = sweep(c)
        w = row(c, wid)
        assert taken(results, wid) == [] and (w['state'], w['swept']) == ('running', 0)


def test_a_lease_taken_outside_the_sweep_closes_the_old_reservation_and_continue_is_accepted(team):
    """VERIFY B2, contributing cause: a new worker's lease settles the dead engine's open reservation at what was
    reserved, so the new engine's continue card is not refused for a paid call that is open."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_item(c, t)
        held = reserve(c, t, wid, lease)
        before = row(c, wid)
        assert float(before['reserved_usd']) == pytest.approx(float(held['amount_usd']))
        lapse(c, wid)
        new = take(c, t['ws'], 'work', wid, 'worker')['token']                    # the next worker, not the sweep
        after = row(c, wid)
        assert float(after['reserved_usd']) == 0
        assert float(after['spent_usd']) == pytest.approx(float(before['spent_usd']) + float(held['amount_usd']))
        assert c.execute('select state, basis from kalmex_private.work_reservations where id = %s',
                         (held['reservation_id'],)).fetchone() == ('settled', 'estimated')
        with c.transaction():
            got = call(c, 'kalmex_work_plan_propose', t['ws'], wid, new, {'kind': 'continue', 'plan': {
                'tools': ['web_search'], 'left': [{'n': 1, 'title': 'Search the rest', 'tools': ['web_search'],
                                                   'counts': {'rounds': 2, 'searches': 1}}]}, 'refused_call': CALL})
        assert got['plan_id'] and row(c, wid)['state'] == 'waiting_approval'


def test_a_start_by_the_sweep_is_an_attempt_and_a_start_that_dies_ends(team):
    t = team
    with db(t['s']) as c:
        wid, rid = long_item(c, t['owner'], t['ws'], t['owner_chat'])
        age(c, wid)
        first = sweep(c, 1)
        w = row(c, wid)
        assert taken(first, wid) == ['start'] and (w['state'], w['attempt'], w['swept']) == ('queued', 1, 1)
        lapse(c, wid)                                  # the start it handed over died before it began
        later = sweep(c)
        w = row(c, wid)
        assert taken(later, wid) == [] and (w['state'], w['reason_code']) == ('failed', 'start_lost')
        assert [a[0] for a in answers(c, rid)] == ['failed']


def test_short_work_waiting_for_an_inline_slot_with_its_starter_alive_is_left_alone(team):
    """CONTRACT 18.8 item 6: the starter's lease is beaten while it waits; a live lease
    is never swept, however old the item."""
    t = team
    with db(t['s']) as c:
        rid, _ = begin(c, t['owner'], t['ws'], t['owner_chat'], f'Quick wait {uuid.uuid4().hex[:6]}')
        wid = delegate(c, t['owner'], t['ws'], rid, kind='quick', executor='inline')['work_item_id']
        take(c, t['ws'], 'work', wid, 'starter')
        age(c, wid)
        results = sweep(c)
        w = row(c, wid)
        assert taken(results, wid) == [] and (w['state'], w['attempt'], w['swept'], w['reason_code']) == \
            ('queued', 0, 0, None)


def test_a_planner_that_keeps_dying_is_planned_again_once_then_ends(team):
    t = team
    with db(t['s']) as c:
        wid, rid = long_item(c, t['owner'], t['ws'], t['owner_chat'])
        lease = take(c, t['ws'], 'work', wid, 'planner')['token']
        with c.transaction():
            call(c, 'kalmex_work_update', t['ws'], wid, lease, {'state': 'planning'})
        lapse(c, wid)
        first = sweep(c, 1)
        assert taken(first, wid) == ['plan'] and row(c, wid)['attempt'] == 2
        lapse(c, wid)
        sweep(c)
        w = row(c, wid)
        assert (w['state'], w['reason_code']) == ('failed', 'planning_stopped') and len(answers(c, rid)) == 1


# ------------------------------------------------------------------ B1: a paid call of a tool, in the work

def test_a_tool_call_is_priced_from_its_tokens_never_below_the_approved_rates_and_held_to_the_approval(team):
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_item(c, t)
        r = inputs()['rates']
        search = {'kind': 'tool', 'input_tokens': 12000, 'api_searches': 1}

        def priced(payload):
            # one paid call open at a time: each closed at nothing before the next
            got = reserve(c, t, wid, lease, payload)
            with c.transaction():
                call(c, 'kalmex_work_settle', t['ws'], wid, lease, got['reservation_id'], None)
            return got
        got = priced(search)
        assert float(got['amount_usd']) == pytest.approx(0.01)
        # a model call with the search tool: its own input and output, at the larger of the two rates, plus its searches
        cheap = {'kind': 'tool', 'input_tokens': 12000, 'call_input_tokens': 2000, 'max_output': 1024, 'max_searches': 3,
                 'call_rates': {'in': r['in'] / 10, 'out': r['out'] / 10}}
        got = priced(cheap)
        assert float(got['amount_usd']) == pytest.approx(2000 * r['in'] + 1024 * r['out'] + 3 * 0.01)
        dear = dict(cheap, call_rates={'in': r['in'] * 3, 'out': r['out'] * 3})
        got = priced(dear)
        assert float(got['amount_usd']) == pytest.approx(2000 * r['in'] * 3 + 1024 * r['out'] * 3 + 3 * 0.01)
        # a call that would pass the approval (with the closing round's room) is refused as a doing call is
        big = {'kind': 'tool', 'input_tokens': 12000, 'api_searches': 500}
        assert refused(c, 'kalmex_work_reserve', t['ws'], wid, lease, big) == ('ConfigurationLimitExceeded', 'approval')
        # one that fits the money left but not the closing round's room after it: refused too (DESIGN 5.3)
        w = row(c, wid)
        room = float(w['budget_usd']) - float(w['spent_usd']) - float(w['reserved_usd'])
        closing = float(c.execute('select kalmex_private.work_closing(%s, %s)',
                                  (json.dumps(inputs()), inputs()['tokens']['max_added_per_call'])).fetchone()[0])
        n = int((room - closing / 2) / 0.01)
        assert 0 < n * 0.01 <= room < n * 0.01 + closing, (room, closing, n)
        tight = {'kind': 'tool', 'input_tokens': inputs()['tokens']['prefix'], 'api_searches': n}
        assert refused(c, 'kalmex_work_reserve', t['ws'], wid, lease, tight) == ('ConfigurationLimitExceeded', 'approval')
        # no amount from the server, and no rate below the floor
        for bad in ({**search, 'amount_usd': 0.0}, {**cheap, 'call_rates': {'in': 1e-15, 'out': 1e-15}}):
            assert refused(c, 'kalmex_work_reserve', t['ws'], wid, lease, bad)[0] == 'InvalidParameterValue'


def test_a_tool_call_is_refused_while_a_stop_or_a_pause_is_asked(team):
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_item(c, t)
        with as_person(c, t['owner'], t['ws']):
            call(c, 'kalmex_work_pause', t['ws'], wid)
        assert refused(c, 'kalmex_work_reserve', t['ws'], wid, lease,
                       {'kind': 'tool', 'input_tokens': 12000, 'api_searches': 1}) == ('ConfigurationLimitExceeded', 'flag')


# ------------------------------------------------------------------ the plants the check's tests missed

def test_no_doing_reservation_while_a_pause_is_asked(team):
    """VERIFY plant V1."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_item(c, t)
        reserve(c, t, wid, lease)                                                   # granted before the pause
        with as_person(c, t['owner'], t['ws']):
            call(c, 'kalmex_work_pause', t['ws'], wid)
        assert refused(c, 'kalmex_work_reserve', t['ws'], wid, lease, CALL) == ('ConfigurationLimitExceeded', 'flag')


def test_the_sixth_edit_is_refused(team):
    """VERIFY plant V4: the re-plan limit (DESIGN 5.4)."""
    t = team
    with db(t['s']) as c:
        wid, rid, pid, lease = proposed_item(c, t)
        limit = c.execute('select max_replans from kalmex_private.work_estimate_floor').fetchone()[0]
        for n in range(limit):
            with as_person(c, t['owner'], t['ws']):
                call(c, 'kalmex_work_plan_edit', t['ws'], pid, {'text': f'change {n}'})
            with c.transaction():
                pid = call(c, 'kalmex_work_plan_propose', t['ws'], wid, lease, {'kind': 'plan', 'plan': {
                    'title': 'Tenders', 'tools': ['web_search'], 'steps': [
                        {'n': 1, 'title': f'Search the tender sites {n}', 'tools': ['web_search'],
                         'counts': {'rounds': 2, 'searches': 1}}]}, 'estimate_inputs': inputs()})['plan_id']
        try:
            with as_person(c, t['owner'], t['ws']):
                call(c, 'kalmex_work_plan_edit', t['ws'], pid, {'text': 'one more change'})
            got = None
        except psycopg.Error as exc:
            got = (type(exc).__name__, exc.diag.message_hint)
        assert got == ('ObjectNotInPrerequisiteState', 'replans') and row(c, wid)['replans'] == limit


def test_a_settle_records_a_cost_above_its_reservation_as_it_is(team):
    """VERIFY plant V5: truth first (DESIGN 5.3); the next reservation is then refused."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_item(c, t)
        held = reserve(c, t, wid, lease)
        spent = float(row(c, wid)['spent_usd'])
        over = round(float(held['amount_usd']) * 2, 6)
        lid = ledger_row(c, t['ws'], rid, over)
        with c.transaction():
            call(c, 'kalmex_work_settle', t['ws'], wid, lease, held['reservation_id'], lid)
        w = row(c, wid)
        assert float(w['spent_usd']) == pytest.approx(spent + over) and float(w['reserved_usd']) == 0


def test_an_admin_cannot_stop_another_admins_private_work(team):
    """VERIFY plant V3: CONTRACT 18.6 lets an admin stop a member's work only."""
    t = team
    s = t['s']
    second = s.sign_up()
    with db(s) as c:
        c.execute("insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, 'admin')",
                  (t['ws'], second.user_id))
    cid = new_chat(s, second, t['ws'])
    with db(s) as c:
        wid, rid, lease = running_item(c, t, person=second, cid=cid)
        token = c.execute('select stop_token from kalmex_private.work_secrets where work_item_id = %s', (wid,)).fetchone()[0]
        try:
            with as_person(c, t['admin'], t['ws']):
                call(c, 'kalmex_work_stop_ref', t['ws'], token)
            got = None
        except psycopg.Error as exc:
            got = type(exc).__name__
        assert got == 'InsufficientPrivilege' and row(c, wid)['stop_requested_at'] is None
        with as_person(c, t['owner'], t['ws']):                     # positive control: the owner may
            assert call(c, 'kalmex_work_stop_ref', t['ws'], token)['stopping'] is True


def test_resume_of_running_work_is_refused_and_makes_no_handle(team):
    """VERIFY plant V6."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_item(c, t)
        job = row(c, wid)['job_id']
        try:
            with as_person(c, t['owner'], t['ws']):
                call(c, 'kalmex_work_resume', t['ws'], wid)
            got = None
        except psycopg.Error as exc:
            got = (type(exc).__name__, exc.diag.message_hint)
        assert got == ('ObjectNotInPrerequisiteState', 'not_now') and row(c, wid)['job_id'] == job


def test_the_sweep_settles_a_dead_engines_reservation_at_what_was_reserved(team):
    """VERIFY plant V9 (DESIGN 6.4): on the item and on its ledger row, never at nothing."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_item(c, t)
        lid = str(uuid.uuid4())
        held = reserve(c, t, wid, lease, {**CALL, 'ledger_id': lid})
        c.execute("insert into public.kalmex_usage_ledger (id, user_id, provider, feature, build, specialist, "
                  "estimate_usd) values (%s, %s, 'anthropic', 'work.do', %s, 'work', %s)",
                  (lid, t['ws'], f'turn:{rid}', held['amount_usd']))
        spent = float(row(c, wid)['spent_usd'])
        lapse(c, wid)
        c.execute("update public.kalmex_jobs set status = 'working' where id = %s", (row(c, wid)['job_id'],))
        sweep(c, 1)
        w = row(c, wid)
        assert float(w['spent_usd']) == pytest.approx(spent + float(held['amount_usd'])) and float(w['reserved_usd']) == 0
        g = c.execute('select status, cost_usd, basis from public.kalmex_usage_ledger where id = %s', (lid,)).fetchone()
        assert g[0] == 'settled' and float(g[1]) == pytest.approx(float(held['amount_usd'])) and g[2] == 'estimated'


# ------------------------------------------------------------------ smaller items

def test_the_approver_owner_is_refused_until_it_is_built(team):
    t = team
    with db(t['s']) as c:
        for who in (t['owner'], t['admin']):
            try:
                with as_person(c, who, t['ws']):
                    call(c, 'kalmex_work_settings_save', t['ws'], {'plan_approver': 'owner'})
                got = None
            except psycopg.Error as exc:
                got = (type(exc).__name__, exc.diag.message_hint)
            assert got == ('InvalidParameterValue', 'not_built')
        with as_person(c, t['owner'], t['ws']):
            assert call(c, 'kalmex_work_settings_save', t['ws'], {'plan_approver': 'self'})['plan_approver'] == 'self'
        assert c.execute("select count(*) from public.kalmex_work_settings where plan_approver = 'owner'").fetchone()[0] == 0


def test_a_near_zero_price_is_refused_and_every_real_price_passes_the_floor(team):
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    models = json.loads((root / 'backend' / 'services' / 'ai' / 'models.json').read_text(encoding='utf-8'))
    with db(team['s']) as c:
        for rate in ('in', 'out', 'cr', 'cw', 'check_in', 'check_out'):
            bad = inputs()
            bad['rates'][rate] = 1e-12
            with pytest.raises(psycopg.errors.InvalidParameterValue):
                with c.transaction():
                    c.execute('select kalmex_private.work_check_inputs(%s)', (json.dumps(bad),))
        bad = inputs()
        bad['fees']['search'] = 1e-9
        with pytest.raises(psycopg.errors.InvalidParameterValue):
            with c.transaction():
                c.execute('select kalmex_private.work_check_inputs(%s)', (json.dumps(bad),))
        floor = float(c.execute('select rate_floor from kalmex_private.work_estimate_floor').fetchone()[0])
    prices = [float(v) / 1_000_000 for m in (models.get('models') or models).values() if isinstance(m, dict)
              for v in (m.get('prices') or {}).values() if isinstance(v, (int, float)) and v > 0]
    assert prices and min(prices) >= floor, (min(prices), floor)
