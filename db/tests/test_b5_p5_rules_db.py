"""S18 - B5, piece P5: the rows of docs/evidence/b5/P5-DESIGN.md that need the database (R1 the call is born whole,
R2 the item's spent is its own rows, R3 the basis shown, E the sweep's repairs, R7 the masker), one test per row the
carried tests (test_b5_p5_carried_db.py) and the link tests (test_b5_p5_link_db.py) do not already hold; and the
non-work caller's reserve (`usage_reserve_own`, review 2.4). The real database functions; no provider, no model, no
network. Lease tokens are never printed (planner_fakes.masked).
"""
from __future__ import annotations

import json
import uuid

import psycopg
import pytest

from db.tests.planner_fakes import masked
from db.tests.test_b4_fix1_db import lapse, row, running_item, sweep
from db.tests.test_b4_fix2_db import running_with, work_ledger
from db.tests.test_b4_fix4_db import money, set_budget
from db.tests.test_b4_fix5_db import answer, ledger_open
from db.tests.test_b4_planner_db import inputs, take  # noqa: F401
from db.tests.test_b5_p5_carried_db import (_expire, _ledger_row, _ledger_state, _lrow, _measure, _try, amount_of,
                                            close_call, open_call, reservation_of, sweep_repairs)
from db.tests.test_request_record import db, events, team  # noqa: F401


def _answer_cost(c, rid):
    got = c.execute('select cost_usd from public.kalmex_request_answers where request_id = %s', (rid,)).fetchone()
    return None if got is None or got[0] is None else float(got[0])


def _own(c, ws, lid, build, feature='chat.turn', estimate='0.05'):
    """`kalmex_private.usage_reserve_own` as a caller outside work asks it (P3a's trip at the later merge)."""
    with c.transaction():
        return c.execute(
            'select kalmex_private.usage_reserve_own(%s::uuid, %s::uuid, %s, %s, %s, %s, %s, true, %s::numeric, '
            '0::numeric, 150::numeric)', (ws, lid, 'anthropic', 'claude-sonnet-5-5', feature, 'chat', build,
                                          estimate)).fetchone()[0]


# ------------------------------------------------------------------ R1: the call is born whole

def test_r1_a_zombies_writes_after_the_take_are_refused_and_nothing_is_sent(team):
    """open x zombie: the engine opened its call; its lease ran out and a new engine took the item (the take closed
    the call at its reservation, its own row too). The old engine, still alive, asks again with its old lease: its
    open and its close are refused (55000 lease), nothing written; the call is counted once."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_with(c, t, inputs())
        set_budget(c, wid, 5)
        x = str(uuid.uuid4())
        open_call(c, t['ws'], wid, lease, x)
        amount = amount_of(c, x)
        lapse(c, wid)
        take(c, t['ws'], 'work', wid, 'worker')
        before = (money(c, wid), _ledger_row(c, x))
        for got in (_try(lambda: open_call(c, t['ws'], wid, lease, x)),
                    _try(lambda: close_call(c, t['ws'], wid, lease, x, True)),
                    _try(lambda: open_call(c, t['ws'], wid, lease, str(uuid.uuid4())))):
            assert got == ('refused', '55000', 'lease'), masked(got)
        assert (money(c, wid), _ledger_row(c, x)) == before
        assert work_ledger(c, rid) == pytest.approx(amount) and float(row(c, wid)['spent_usd']) == pytest.approx(amount)


def test_r1_attack_113_a_row_of_another_business_under_the_call_id_rolls_the_open_back(team):
    """Attack 113 (review 5.3 #14, #43): a ledger row of another business sits under a call id before the open. The
    open is refused 42501 and writes nothing (no reservation, no link, no row of its own); the planted row is
    unchanged; the item's next open with a fresh id is granted."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_with(c, t, inputs())
        set_budget(c, wid, 5)
        x = str(uuid.uuid4())
        _lrow(c, t['other_ws'], rid, x, 0.05)
        before = (_ledger_row(c, x), money(c, wid), row(c, wid)['reserved_usd'])
        got = _try(lambda: open_call(c, t['ws'], wid, lease, x))
        assert got[:2] == ('refused', '42501'), masked(got)
        assert (_ledger_row(c, x), money(c, wid), row(c, wid)['reserved_usd']) == before
        assert reservation_of(c, x) is None
        y = str(uuid.uuid4())
        open_call(c, t['ws'], wid, lease, y)
        assert reservation_of(c, y) is not None


def test_r1_usage_reserve_own_answers_a_replay_only_for_its_own_live_row(team):
    """The non-work caller's reserve (review 2.4; attacks 84 and 113 for P3a's trip, plant C1 of check 1, plant M4 of
    check 2): S11's reserve for a caller that asks again with its own id. A new id is S11's own answer; the same id
    asked again of a row of this business, this tag, still reserved is `replay`; of another business 42501; of
    another tag, or of a row no longer reserved, 55000 hint `closed`; a null business 42501. S11's function itself
    is not changed (its answers are pinned by the live-release proof)."""
    t = team
    with db(t['s']) as c:
        tag = f'turn:{uuid.uuid4()}'
        x = str(uuid.uuid4())
        assert _own(c, t['ws'], x, tag)['outcome'] == 'reserved'
        assert _own(c, t['ws'], x, tag) == {'outcome': 'replay'}
        cases = {'another business': (t['other_ws'], tag, '42501', None),
                 'another tag': (t['ws'], f'turn:{uuid.uuid4()}', '55000', 'closed'),
                 'no business': (None, tag, '42501', None)}
        for name, (ws, build, state, hint) in cases.items():
            with pytest.raises(psycopg.Error) as err:
                _own(c, ws, x, build)
            assert err.value.sqlstate == state and err.value.diag.message_hint == hint, (name, err.value.sqlstate)
        _measure(c, t['ws'], x, 0.01)
        with pytest.raises(psycopg.Error) as err:
            _own(c, t['ws'], x, tag)
        assert err.value.sqlstate == '55000' and err.value.diag.message_hint == 'closed'
        assert _ledger_row(c, x)[2] == 'settled'


def test_r1_a_close_of_its_own_new_id_writes_the_closed_tombstone(team):
    """close (never sent) x cancel before, its own id on a running item: the tombstone (a closed reservation, its link,
    its own row at 0), so a late open of the id is the closed replay (nothing sent). S11's reserve, unchanged, answers
    `replay` for the id (the row exists); nothing it does is counted for the work."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_with(c, t, inputs())
        x = str(uuid.uuid4())
        got = close_call(c, t['ws'], wid, lease, x, False)
        assert got.get('released') is True and float(got['cost_usd']) == 0
        assert reservation_of(c, x) is not None and _ledger_row(c, x)[2] == 'settled'
        late = open_call(c, t['ws'], wid, lease, x)
        assert late['replay'] is True and late['state'] == 'settled'
        assert ledger_open(c, rid) == 0 and work_ledger(c, rid) == 0 and float(_ledger_state(c, wid)[0]) == 0


# ------------------------------------------------------------------ R2: spent is the own rows'

def test_r2_the_sweep_counts_a_dead_engines_closed_row_and_names_it(team):
    """ledger settle x dies, ended by the sweep: the own row was measured at 0.4 of the reservation before the engine
    died; the sweep closes the reservation at the row (not the reservation), names it in `repairs`; spent = ledger."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_item(c, t)
        lid = str(uuid.uuid4())
        open_call(c, t['ws'], wid, lease, lid)
        cost = round(amount_of(c, lid) * 0.4, 6)
        _measure(c, t['ws'], lid, cost)
        lapse(c, wid)
        c.execute("update public.kalmex_jobs set status = 'working' where id = %s", (row(c, wid)['job_id'],))
        got = sweep_repairs(c, 1)[0]
        mine = [e for e in got['repairs'] if str(e['work_item_id']) == str(wid)]
        assert len(mine) == 1 and mine[0]['reservations'] == 1, masked(got['repairs'])
        assert float(mine[0]['settled_usd']) == pytest.approx(cost)
        assert float(row(c, wid)['spent_usd']) == pytest.approx(work_ledger(c, rid), abs=1e-6) == pytest.approx(cost)


def test_r2_spent_never_falls_below_its_ledger_rows(team):
    """The keep rule: what work spent only grows, or falls to no less than its own rows say (R2). A write lowering it
    below the ledger is refused, even by the table's owner; a fall to the ledger's figure is allowed."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_with(c, t, inputs())
        set_budget(c, wid, 5)
        lid = str(uuid.uuid4())
        open_call(c, t['ws'], wid, lease, lid)
        cost = round(amount_of(c, lid) * 0.5, 6)
        _measure(c, t['ws'], lid, cost)
        close_call(c, t['ws'], wid, lease, lid, True)
        assert float(row(c, wid)['spent_usd']) == pytest.approx(cost)
        with pytest.raises(psycopg.Error) as low:
            with c.transaction():
                c.execute('update public.kalmex_work_items set spent_usd = %s where id = %s', (cost / 2, wid))
        assert low.value.sqlstate == '23514'
        with c.transaction():
            c.execute('update public.kalmex_work_items set spent_usd = %s where id = %s', (cost * 3, wid))
            c.execute('update public.kalmex_work_items set spent_usd = %s where id = %s', (cost, wid))
        assert float(row(c, wid)['spent_usd']) == pytest.approx(cost)


def test_r2_a_late_measurement_above_its_reservation_marks_the_job(team):
    """expiry, then a late measurement above the reservation: the state counts the row at once and is `over`, so only
    the closing round is granted (18.10 item 2); after the answer spent = receipt = ledger."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_with(c, t, inputs())
        set_budget(c, wid, 5)
        lid = str(uuid.uuid4())
        open_call(c, t['ws'], wid, lease, lid, usage={'input_estimate': 0.000001})
        amount = amount_of(c, lid)
        _expire(c, lid)
        nxt = str(uuid.uuid4())
        open_call(c, t['ws'], wid, lease, nxt)
        close_call(c, t['ws'], wid, lease, nxt, False)
        _measure(c, t['ws'], lid, round(amount * 1.5, 6))
        spent, open_, over = _ledger_state(c, wid)
        assert over and open_ == 0 and float(spent) == pytest.approx(work_ledger(c, rid), abs=1e-6)
        refusal = _try(lambda: open_call(c, t['ws'], wid, lease, str(uuid.uuid4())))
        assert refusal == ('refused', '53400', 'fault'), masked(refusal)
        receipt = answer(c, t, wid, lease)
        led = work_ledger(c, rid)
        assert float(row(c, wid)['spent_usd']) == pytest.approx(led, abs=1e-6) and receipt == pytest.approx(led, abs=1e-6)


# ------------------------------------------------------------------ R3: the basis on every event

def test_r3_every_work_state_event_carries_the_basis_of_the_ledger(team):
    """While the work runs every work.state event says `measured` (its call measured); once a call is closed at an
    estimate (expired), the next events and the answer say `estimated`."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_with(c, t, inputs())
        set_budget(c, wid, 5)
        lid = str(uuid.uuid4())
        open_call(c, t['ws'], wid, lease, lid)
        _measure(c, t['ws'], lid, round(amount_of(c, lid) * 0.5, 6))
        close_call(c, t['ws'], wid, lease, lid, True)
        states = [e[3] for e in events(c, t['owner_chat'], rid) if e[1] == 'work.state']
        assert states and all(s.get('spent_basis') == 'measured' for s in states), states
        y = str(uuid.uuid4())
        open_call(c, t['ws'], wid, lease, y)
        _expire(c, y)
        answer(c, t, wid, lease)
        evs = events(c, t['owner_chat'], rid)
        assert [e[3] for e in evs if e[1] == 'work.state'][-1].get('spent_basis') == 'estimated'
        assert [e[3] for e in evs if e[1] == 'answer.committed'][-1].get('cost_basis') == 'estimated'


# ------------------------------------------------------------------ E: the sweep's answer

def test_e_a_sweep_with_nothing_to_repair_names_no_repair_and_the_live_sweep_keeps_its_keys(team):
    """The B5 worker's sweep (`kalmex_work_sweep(true)`) names `repairs` (empty here); the live worker's 0-argument
    sweep answers exactly its keys of 7abaddcf (`swept`, `items`), never `repairs` (review 3.2)."""
    t = team
    with db(t['s']) as c:
        for got in sweep_repairs(c, 2):
            assert got.get('repairs') == [] and 'items' in got, masked(got)
        for got in sweep(c, 2):
            assert set(got) == {'swept', 'items'}, sorted(got)


def test_e_the_sweeps_stopped_answer_holds_the_ledgers_figure(team):
    """sweep x the engine died after its own row was measured below the reservation, the item asked to stop: the
    sweep's stopped answer is written after the repair, so its cost is the ledger's."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_item(c, t)
        lid = str(uuid.uuid4())
        open_call(c, t['ws'], wid, lease, lid)
        cost = round(amount_of(c, lid) * 0.3, 6)
        _measure(c, t['ws'], lid, cost)
        lapse(c, wid)
        c.execute('update public.kalmex_work_items set stop_requested_at = now(), stop_requested_by = %s where id = %s',
                  (t['owner'].user_id, wid))
        sweep_repairs(c, 1)
        led = work_ledger(c, rid)
        assert led == pytest.approx(cost) and _answer_cost(c, rid) == pytest.approx(led, abs=1e-6)
        assert float(row(c, wid)['spent_usd']) == pytest.approx(led, abs=1e-6)
        assert [r for r in money(c, wid) if r['state'] == 'open'] == []


def test_e_the_sweeps_answer_after_a_late_measurement_holds_the_ledgers_figure(team):
    """sweep x a row measured lower after it expired (the record still holds the expired figure), the engine gone and
    the item asked to stop: the sweep's take runs the repair before its stopped answer, so the answer's cost is the
    ledger's, not the stale record."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_item(c, t)
        set_budget(c, wid, 5)
        lid = str(uuid.uuid4())
        open_call(c, t['ws'], wid, lease, lid)
        amount = amount_of(c, lid)
        _expire(c, lid)
        nxt = str(uuid.uuid4())
        open_call(c, t['ws'], wid, lease, nxt)                  # closes the call at its expired figure (the amount)
        close_call(c, t['ws'], wid, lease, nxt, False)
        measured = round(amount * 0.3, 6)
        _measure(c, t['ws'], lid, measured)
        assert float(row(c, wid)['spent_usd']) == pytest.approx(amount), 'the record should still be stale here'
        lapse(c, wid)
        c.execute('update public.kalmex_work_items set stop_requested_at = now(), stop_requested_by = %s where id = %s',
                  (t['owner'].user_id, wid))
        sweep_repairs(c, 1)
        led = work_ledger(c, rid)
        assert led == pytest.approx(measured) and _answer_cost(c, rid) == pytest.approx(led, abs=1e-6)
        assert float(row(c, wid)['spent_usd']) == pytest.approx(led, abs=1e-6)


# ------------------------------------------------------------------ R7: the masker, every holder of a key

def test_r7_masked_by_its_key_whatever_holds_it():
    secret, other = uuid.uuid4(), str(uuid.uuid4())
    cases = [('lease', secret), ['stop_token', str(secret)], ('kind', 'x', 'action_key', str(secret)),
             [['old_token', secret], ['work_item_id', other]], {'deep': [('new_token', secret)]},
             f"row(lease={secret!r})", f"lease_token: {secret}"]
    for value in cases:
        text = json.dumps(masked(value), default=str)
        assert str(secret) not in text, (type(value).__name__, text.replace(str(secret), '<UNMASKED>'))
    kept = masked([('token', None), ('work_item_id', other), ('lease', 'ignored'), 'lease'])
    assert kept[0] == ('token', None) and kept[1] == ('work_item_id', other) and kept[2] == ('lease', '<masked>')
    assert kept[3] == 'lease', 'a key with nothing after it is kept'
