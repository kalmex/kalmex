"""S18 - B5, piece P5, rebuilt from the design review (S18 - B5-P5-LINK; `<home>\\Kalmex\\checks\\b5-p5-review\\REVIEW.md`
5.1 and 5.3; CONTRACT 18.35): the acceptance tests of "the call is born whole". The real database functions, called
as the server calls them (the public guards); no provider, no model, no network. Lease tokens are never printed.

  1  a call is born whole; a refusal writes none of the three (rules, month, id in use, no id)
  2  no function of the new path accepts a ledger id, a reservation id or a tag (the overloads' arguments)
  3  one call, one reservation: 20 opens of one call id at once, at each isolation level (N2); mixed writers (#36)
  4  the truth reads only links: K1 and K1-b moved through the previous release's functions (#40 to #42)
  8  the rollback mix: a previous-release reservation, then linked calls: each row counted once
  9  privileges: no role on `work_calls`, the overloads through their guards for the service role only (#46)
  C3 every work item writes routing.work once
"""
from __future__ import annotations

import json
import threading
import uuid

import psycopg
import pytest

from db.tests.planner_fakes import masked
from db.tests.test_b4_fix1_db import CALL, lapse, row
from db.tests.test_b4_fix2_db import running_with, work_ledger
from db.tests.test_b4_fix3_db import short_running
from db.tests.test_b4_fix4_db import money, set_budget
from db.tests.test_b4_planner_db import inputs, take  # noqa: F401
from db.tests.test_b5_p5_carried_db import (_ledger_row, _ledger_state, _lrow, _measure, _other_business, _try,
                                            amount_of, close_call, open_call, own_truth, reservation_of)
from db.tests.test_request_record import call, db, team  # noqa: F401


def _three(c, cid):
    """(reservations naming the id, links of the id, ledger rows of the id)."""
    return (c.execute('select count(*) from kalmex_private.work_reservations where ledger_id = %s', (cid,)).fetchone()[0],
            c.execute('select count(*) from kalmex_private.work_calls where call_id = %s', (cid,)).fetchone()[0],
            c.execute('select count(*) from public.kalmex_usage_ledger where id = %s', (cid,)).fetchone()[0])


def _old_reserve(c, t, wid, lease, lid=None, kind=None):
    payload = {**CALL, **({'ledger_id': lid} if lid else {}), **({'kind': kind} if kind else {})}
    with c.transaction():
        return call(c, 'kalmex_work_reserve', t['ws'], wid, lease, payload)


def _old_settle(c, t, wid, lease, reservation, lid):
    with c.transaction():
        return call(c, 'kalmex_work_settle', t['ws'], wid, lease, reservation, lid)


def _holds(c, wid):
    """The truth of the item is its own rows (computed independently), and with nothing open spent is that figure."""
    want = own_truth(c, wid)
    got = _ledger_state(c, wid)
    assert (round(float(got[0]), 8), got[1], bool(got[2])) == (pytest.approx(want[0], abs=1e-6), want[1], want[2]), \
        (got, want)
    return want


# ------------------------------------------------------------------ 1. born whole

def test_link_a_call_is_born_whole_and_a_refusal_writes_none_of_the_three(team):
    """Acceptance 1 (review 5.3 #43, #44): a granted open leaves exactly one reservation, one link and one own ledger
    row (reserved, the item's business, the request's tag, the usage the caller named); a refusal by the rules (another
    call open), by the month (the business's cap: 53400 `month_budget`, its summary in the detail), by an id in use (a
    row under the id) or for no id leaves none of the three, and the item's reserved figure unchanged."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_with(c, t, inputs())
        set_budget(c, wid, 5)
        x = str(uuid.uuid4())
        got = open_call(c, t['ws'], wid, lease, x, usage={'provider': 'anthropic', 'model': 'claude-opus-5-5',
                                                           'feature': 'work.check', 'default_cap': 150})
        assert _three(c, x) == (1, 1, 1) and got['ledger']['outcome'] == 'reserved', got
        g = c.execute('select user_id, build, status, feature, specialist, model, optional from '
                      'public.kalmex_usage_ledger where id = %s', (x,)).fetchone()
        assert (str(g[0]), g[1], g[2], g[3], g[4], g[5], g[6]) == (
            str(t['ws']), f'turn:{rid}', 'reserved', 'work.check', 'work', 'claude-opus-5-5', True), g
        z = c.execute('select state, work_item_id from kalmex_private.work_reservations where id = %s',
                      (reservation_of(c, x),)).fetchone()
        assert z[0] == 'open' and str(z[1]) == str(wid)
        reserved = float(row(c, wid)['reserved_usd'])
        y = str(uuid.uuid4())
        assert _try(lambda: open_call(c, t['ws'], wid, lease, y)) == ('refused', '53400', 'open')
        assert _three(c, y) == (0, 0, 0) and float(row(c, wid)['reserved_usd']) == reserved
        close_call(c, t['ws'], wid, lease, x, False)
        # the month: the business's cap below what is open plus this call
        with c.transaction(force_rollback=True):
            c.execute('insert into public.kalmex_spend_caps (user_id, monthly_cap_usd) values (%s, 0.01) '
                      'on conflict (user_id) do update set monthly_cap_usd = 0.01', (t['ws'],))
            m = str(uuid.uuid4())
            with pytest.raises(psycopg.Error) as err:
                open_call(c, t['ws'], wid, lease, m)
            assert (err.value.sqlstate, err.value.diag.message_hint) == ('53400', 'month_budget')
            assert json.loads(err.value.diag.message_detail)['outcome'] == 'paused'
            assert _three(c, m) == (0, 0, 0) and float(row(c, wid)['reserved_usd']) == 0
        # an id in use: a row of this request under the id (the conversation's)
        used = str(uuid.uuid4())
        _lrow(c, t['ws'], rid, used, 0.02, feature='chat.turn')
        assert _try(lambda: open_call(c, t['ws'], wid, lease, used))[:2] == ('refused', '42501')
        assert _three(c, used) == (0, 0, 1)
        assert _try(lambda: open_call(c, t['ws'], wid, lease, None))[:2] == ('refused', '22023')
        assert float(row(c, wid)['reserved_usd']) == 0 and [r for r in money(c, wid) if r['state'] == 'open'] == []


# ------------------------------------------------------------------ 2. no function of the new path takes a row id

def test_link_no_function_of_the_new_path_accepts_a_ledger_id_a_reservation_id_or_a_tag(team):
    """Acceptance 2 (database half; the Python half is backend/tests/test_b5_p5_link.py): the open and the close, in
    both schemas, take exactly these arguments, none naming a ledger row, a reservation or a tag; B4's work reserve
    and settle and S11's functions are still the previous release's (one overload each, never replaced)."""
    t = team
    with db(t['s']) as c:
        got = {(n, s, tuple(a)) for n, s, a in c.execute(
            "select p.proname, n.nspname, coalesce(p.proargnames, '{}') from pg_proc p join pg_namespace n "
            "on n.oid = p.pronamespace where p.proname in ('kalmex_work_reserve', 'kalmex_work_settle') "
            "and n.nspname in ('public', 'kalmex_private')").fetchall()}
        new = {('kalmex_work_reserve', ('p_user', 'p_work_item', 'p_lease', 'p_call_id', 'p_call')),
               ('kalmex_work_settle', ('p_user', 'p_work_item', 'p_lease', 'p_call_id', 'p_sent', 'p_reason'))}
        old = {('kalmex_work_reserve', ('p_user', 'p_work_item', 'p_lease', 'p_call')),
               ('kalmex_work_settle', ('p_user', 'p_work_item', 'p_lease', 'p_reservation', 'p_ledger_id'))}
        for schema in ('public', 'kalmex_private'):
            assert {(n, a) for n, s, a in got if s == schema} == new | old, (schema, got)
        for _n, args in new:
            assert not any(w in a for a in args for w in ('ledger', 'reservation', 'build', 'tag')), args


# ------------------------------------------------------------------ 3. one call, one reservation (N2)

def _writer(dsn, level, args, out, start):
    try:
        with psycopg.connect(dsn) as c:
            start.wait(30)
            with c.transaction():
                c.execute(f'set transaction isolation level {level}')
                got = c.execute('select public.kalmex_work_reserve(%s, %s, %s, %s, %s)',
                                [*args, json.dumps(CALL)]).fetchone()[0]
            out.append('replay' if got.get('replay') else 'ok')
    except psycopg.Error as exc:
        out.append(exc.sqlstate)


@pytest.mark.parametrize('level', ['read committed', 'repeatable read', 'serializable'])
def test_link_20_opens_of_one_call_id_at_once_make_one_link_at_every_isolation_level(team, level):
    """Acceptance 3, check 2's N2 (a trigger let 50 of 50 through under repeatable read): 20 opens of one call id at
    once, 10 from item I, 5 from item J of another request and 5 from item K of another business. Exactly one is
    granted; the others replay (same item) or are refused (the key: 23505; 40001 under the stricter levels; a link of
    another item: 42501); never a deadlock. One link, one reservation naming the id, one ledger row; every item's
    reserved figure is its open reservations; each item's truth is its own rows."""
    t = team
    o = None
    with db(t['s']) as c:
        o = _other_business(c, t)
        wi, ri, li = running_with(c, t, inputs())
        wj, rj, lj = running_with(c, t, inputs())
        wk, rk, lk = running_with(c, o, inputs())
        for w in (wi, wj, wk):
            set_budget(c, w, 5)
    x = str(uuid.uuid4())
    dsn = t['s'].stack.dsn()
    plan = [(t['ws'], wi, li)] * 10 + [(t['ws'], wj, lj)] * 5 + [(o['ws'], wk, lk)] * 5
    out, start = [], threading.Barrier(len(plan))
    threads = [threading.Thread(target=_writer, args=(dsn, level, (*a, x), out, start)) for a in plan]
    for th in threads:
        th.start()
    for th in threads:
        th.join(120)
    assert len(out) == len(plan), out
    assert out.count('ok') == 1 and set(out) <= {'ok', 'replay', '23505', '40001', '42501'}, sorted(out)
    with db(t['s']) as c:
        assert _three(c, x) == (1, 1, 1)
        for w in (wi, wj, wk):
            opened = c.execute("select coalesce(sum(amount_usd), 0) from kalmex_private.work_reservations where "
                               "work_item_id = %s and state = 'open'", (w,)).fetchone()[0]
            assert float(row(c, w)['reserved_usd']) == pytest.approx(float(opened)), w
            _holds(c, w)


def test_link_mixed_writers_of_one_call_end_consistent_without_a_deadlock(team):
    """Review 5.3 #36 (one round): one opened call, then 20 writers of it at once (5 closes sent, 5 closes never sent,
    5 opens asked again, 5 S11 settles of its row): no deadlock; one link; the call closed once; spent = the own row."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_with(c, t, inputs())
        set_budget(c, wid, 5)
        x = str(uuid.uuid4())
        open_call(c, t['ws'], wid, lease, x)
        cost = round(amount_of(c, x) * 0.5, 6)
    dsn = t['s'].stack.dsn()
    sqls = ([('select public.kalmex_work_settle(%s, %s, %s, %s, true, %s)', [t['ws'], wid, lease, x, ''])] * 5
            + [('select public.kalmex_work_settle(%s, %s, %s, %s, false, %s)', [t['ws'], wid, lease, x, ''])] * 5
            + [('select public.kalmex_work_reserve(%s, %s, %s, %s, %s)', [t['ws'], wid, lease, x, json.dumps(CALL)])] * 5
            + [("select public.settle_kalmex_usage(%s, %s, %s, 'measured')", [t['ws'], x, str(cost)])] * 5)
    out, start = [], threading.Barrier(len(sqls))

    def one(q, a):
        try:
            with psycopg.connect(dsn) as cc:
                start.wait(30)
                with cc.transaction():
                    cc.execute(q, a)
            out.append('ok')
        except psycopg.Error as exc:
            out.append(exc.sqlstate)
    threads = [threading.Thread(target=one, args=s) for s in sqls]
    for th in threads:
        th.start()
    for th in threads:
        th.join(120)
    assert len(out) == 20 and '40P01' not in out and set(out) == {'ok'}, sorted(out)
    with db(t['s']) as c:
        assert _three(c, x) == (1, 1, 1)
        spent, open_, _over = _holds(c, wid)
        assert open_ == 0 and float(row(c, wid)['spent_usd']) == pytest.approx(spent, abs=1e-6)
        assert [r for r in money(c, wid) if r['state'] == 'open'] == []


# ------------------------------------------------------------------ 4. the truth reads only links (K1, K1-b)

def test_link_k1_a_previous_release_settle_naming_another_calls_row_changes_no_truth(team):
    """K1 (check 1 n12) and review #40: call 1 closed at a low row; call 2 opened, its own row measured at twice its
    reservation (an overrun). The previous release's settle (5 arguments) of call 2's reservation naming call 1's row
    answers `ok` (B4's body, unchanged) and re-points the column; the truth is unchanged: call 1 counted once, call 2
    once at its own row, over kept; the next doing open is refused `fault`; the repair brings the record back."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_with(c, t, inputs())
        set_budget(c, wid, 5)
        x1, x2 = str(uuid.uuid4()), str(uuid.uuid4())
        open_call(c, t['ws'], wid, lease, x1)
        _measure(c, t['ws'], x1, 0.01)
        close_call(c, t['ws'], wid, lease, x1, True)
        open_call(c, t['ws'], wid, lease, x2)
        _measure(c, t['ws'], x2, round(amount_of(c, x2) * 2, 6))
        before = _holds(c, wid)
        assert before[2] is True
        got = _old_settle(c, t, wid, lease, reservation_of(c, x2), x1)
        assert 'cost_usd' in got, got                                        # B4's own answer
        assert str(c.execute('select ledger_id from kalmex_private.work_reservations where id = %s',
                             (reservation_of(c, x2),)).fetchone()[0]) == x1, 'B4 re-points the column (its body)'
        assert _holds(c, wid) == before, 'the truth moved with a previous-release settle'
        assert _try(lambda: open_call(c, t['ws'], wid, lease, str(uuid.uuid4()))) == ('refused', '53400', 'fault')
        c.execute('select kalmex_private.work_ledger_repair(%s)', (wid,))
        assert float(row(c, wid)['spent_usd']) == pytest.approx(before[0], abs=1e-6)


@pytest.mark.parametrize('case', ["the older flow's work.do row", 'the orphan row after a takeover'])
def test_link_k1b_no_row_is_ever_left_unnamed_and_the_over_mark_is_kept(team, case):
    """K1-b, check 2's two measured cases (a reservation without a call adopting an unnamed work row and losing its own
    overrun). On the new path a call cannot be opened without its id (22023) and its row is linked at birth for life.
    Case 1: a row of the older flow (`legacy.py`: `work.do` under the request's tag, no reservation). Case 2: the row
    of an earlier call closed by a takeover (on the new path it stays linked). A call opened and measured at twice its
    reservation; the previous release's settle of its reservation names the foreign row: B4 answers, the truth does
    not move (the over mark kept, the foreign row not counted for the call), the next doing open is refused `fault`."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_with(c, t, inputs())
        set_budget(c, wid, 5)
        assert _try(lambda: open_call(c, t['ws'], wid, lease, None))[:2] == ('refused', '22023')
        if case == "the older flow's work.do row":
            foreign = str(uuid.uuid4())
            c.execute("insert into public.kalmex_usage_ledger (id, user_id, provider, feature, build, specialist, status, "
                      "basis, estimate_usd, cost_usd, settled_at) values (%s, %s, 'anthropic', 'work.do', %s, 'work', "
                      "'settled', 'measured', 0.03, 0.03, now())", (foreign, t['ws'], f'turn:{rid}'))
        else:
            foreign = str(uuid.uuid4())
            open_call(c, t['ws'], wid, lease, foreign)
            lapse(c, wid)
            lease = take(c, t['ws'], 'work', wid, 'worker')['token']
            assert reservation_of(c, foreign) is not None and _ledger_row(c, foreign)[2] == 'settled'
        x = str(uuid.uuid4())
        open_call(c, t['ws'], wid, lease, x)
        _measure(c, t['ws'], x, round(amount_of(c, x) * 2, 6))
        before = _holds(c, wid)
        assert before[2] is True
        _old_settle(c, t, wid, lease, reservation_of(c, x), foreign)
        assert _holds(c, wid) == before
        assert _try(lambda: open_call(c, t['ws'], wid, lease, str(uuid.uuid4()))) == ('refused', '53400', 'fault')


def test_link_previous_release_reserve_and_s11_with_a_linked_id_change_no_truth(team):
    """Review #41 and #42: the previous release's reserve naming a linked call id of another item is refused 42501 (B4:
    in use), of the same item answers its replay; S11's reserve with a linked id answers as on 7abaddcf (`replay`
    for this business; 42501 from another business by its guard); S11's settle of another business's linked row is
    refused by its guard. No truth moves, no link changes."""
    t = team
    with db(t['s']) as c:
        wa, ra, la = running_with(c, t, inputs())
        wb, rb, lb = running_with(c, t, inputs())
        set_budget(c, wa, 5)
        set_budget(c, wb, 5)
        x = str(uuid.uuid4())
        open_call(c, t['ws'], wa, la, x)
        links = c.execute('select call_id, reservation_id from kalmex_private.work_calls order by call_id').fetchall()
        before = (_holds(c, wa), _holds(c, wb))
        assert _try(lambda: _old_reserve(c, t, wb, lb, x))[:2] == ('refused', '42501')
        same = _old_reserve(c, t, wa, la, x)
        assert same.get('replay') is True and str(same['reservation_id']) == reservation_of(c, x)
        args = (x, 'anthropic', 'claude-opus-5-5', 'work.do', 'work', f'turn:{rb}', True, '0.05', '0', '150')
        with c.transaction():
            again = c.execute('select public.reserve_kalmex_usage(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)',
                              (t['ws'], *args)).fetchone()[0]
        assert again == {'outcome': 'replay'}
        with pytest.raises(psycopg.Error) as err:
            with c.transaction():
                c.execute('select public.reserve_kalmex_usage(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)',
                          (t['other_ws'], *args))
        assert err.value.sqlstate == '42501'
        with pytest.raises(psycopg.Error) as err:
            with c.transaction():
                c.execute("select public.settle_kalmex_usage(%s, %s, 0.01, 'measured')", (t['other_ws'], x))
        assert err.value.sqlstate == '42501'
        assert (_holds(c, wa), _holds(c, wb)) == before
        assert c.execute('select call_id, reservation_id from kalmex_private.work_calls order by call_id').fetchall() \
            == links


def test_link_a_row_under_its_id_that_is_not_its_own_is_never_touched_or_counted(team):
    """Plant P5 of the review (the close's own-row match without the tag): a linked call whose row under its id was
    replaced (as the owner, outside every function) by a row of another request's tag. The close never settles that
    row and counts 0 for the call (no own row); the truth never counts it."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_with(c, t, inputs())
        set_budget(c, wid, 5)
        x = str(uuid.uuid4())
        open_call(c, t['ws'], wid, lease, x)
        with c.transaction():
            c.execute('set local session_replication_role = replica')
            c.execute('delete from public.kalmex_usage_ledger where id = %s', (x,))
            c.execute("insert into public.kalmex_usage_ledger (id, user_id, provider, feature, build, specialist, status, "
                      "estimate_usd) values (%s, %s, 'anthropic', 'work.do', %s, 'work', 'reserved', 0.4)",
                      (x, t['ws'], f'turn:{uuid.uuid4()}'))
        foreign = _ledger_row(c, x)
        got = close_call(c, t['ws'], wid, lease, x, True)
        assert float(got['cost_usd']) == 0 and _ledger_row(c, x) == foreign, (got, foreign)
        spent, open_, _over = _holds(c, wid)
        assert spent == 0 and open_ == 0


def test_link_the_keys_hold_for_every_writer_even_under_replica_mode(team):
    """Review #34 (check 2's N2 bypasses): a second link of a call id, or a second call of a reservation, is refused by
    the table's keys (23505), written straight into the table as the owner, also with `session_replication_role =
    replica` (which skips triggers and foreign keys, not keys)."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_with(c, t, inputs())
        x = str(uuid.uuid4())
        open_call(c, t['ws'], wid, lease, x)
        res = reservation_of(c, x)
        other = str(c.execute("insert into kalmex_private.work_reservations (user_id, work_item_id, generation, kind, "
                              "amount_usd, state, settled_usd, basis, settled_at) values (%s, %s, 1, 'tool', 0, 'settled', "
                              "0, 'measured', now()) returning id", (t['ws'], wid)).fetchone()[0])
        for replica in (False, True):
            for cid, rsv in ((x, other), (str(uuid.uuid4()), res)):
                with pytest.raises(psycopg.Error) as err:
                    with c.transaction():
                        if replica:
                            c.execute('set local session_replication_role = replica')
                        c.execute('insert into kalmex_private.work_calls (call_id, reservation_id) values (%s, %s)',
                                  (cid, rsv))
                assert err.value.sqlstate == '23505', (replica, cid == x)
        assert _three(c, x)[1] == 1


def test_link_a_previous_release_reservation_never_counts_a_linked_row(team):
    """Review #40 for a reservation no link names (plant M6 of check 2 on the new objects): the previous release's
    4-argument reserve makes a reservation with no call; its 5-argument settle names a linked call's row (B4 accepts a
    row of the request). That row is the linked call's own and is counted once, for it; the reservation that adopted it
    counts nothing."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_with(c, t, inputs())
        set_budget(c, wid, 5)
        x = str(uuid.uuid4())
        open_call(c, t['ws'], wid, lease, x)
        _measure(c, t['ws'], x, 0.04)
        close_call(c, t['ws'], wid, lease, x, True)
        before = _holds(c, wid)
        u = _old_reserve(c, t, wid, lease)                       # no call id: the previous release's reservation
        got = _old_settle(c, t, wid, lease, u['reservation_id'], x)
        assert float(got['cost_usd']) == pytest.approx(0.04), got
        spent, open_, over = _holds(c, wid)
        assert spent == pytest.approx(before[0], abs=1e-6) == pytest.approx(0.04, abs=1e-6) and open_ == 0


# ------------------------------------------------------------------ 8. the rollback mix

def test_link_a_previous_release_reservation_then_linked_calls_each_row_counted_once(team):
    """Acceptance 8: one item with a call made by the previous release's protocol (4-argument reserve naming its id,
    S11 reserve and settle, 5-argument settle), then two linked calls (one measured, one taken over): each row counted
    once; spent = receipt = the own rows."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_with(c, t, inputs())
        set_budget(c, wid, 5)
        x0 = str(uuid.uuid4())
        h0 = _old_reserve(c, t, wid, lease, x0)
        with c.transaction():
            c.execute("select public.reserve_kalmex_usage(%s, %s, 'anthropic', 'claude-opus-5-5', 'work.do', 'work', %s, "
                      "true, %s, 0, 150)", (t['ws'], x0, f'turn:{rid}', str(h0['amount_usd'])))
        _measure(c, t['ws'], x0, 0.02)
        _old_settle(c, t, wid, lease, h0['reservation_id'], x0)
        x1, x2 = str(uuid.uuid4()), str(uuid.uuid4())
        open_call(c, t['ws'], wid, lease, x1)
        _measure(c, t['ws'], x1, 0.03)
        close_call(c, t['ws'], wid, lease, x1, True)
        open_call(c, t['ws'], wid, lease, x2)
        a2 = amount_of(c, x2)
        lapse(c, wid)
        lease = take(c, t['ws'], 'work', wid, 'worker')['token']
        spent, open_, over = _holds(c, wid)
        assert open_ == 0 and not over and spent == pytest.approx(0.02 + 0.03 + a2, abs=1e-6)
        assert float(row(c, wid)['spent_usd']) == pytest.approx(spent, abs=1e-6)
        with c.transaction():
            call(c, 'kalmex_work_answer', t['ws'], wid, lease, {'kind': 'result', 'text': 'Done.'})
        receipt = float(c.execute('select cost_usd from public.kalmex_request_answers where request_id = %s',
                                  (rid,)).fetchone()[0])
        assert receipt == pytest.approx(spent, abs=1e-6) == pytest.approx(work_ledger(c, rid), abs=1e-6)


# ------------------------------------------------------------------ 9. privileges (#46)

def test_link_no_role_has_any_right_on_the_links_and_the_overloads_are_the_service_roles(team):
    """Acceptance 9 and review #46: no role (public, anon, authenticated, service_role, authenticator) has any right on
    `work_calls`; the service role's UPDATE or DELETE on it is refused; every private body of this file is callable by
    no API role; the public open, close and the B5 sweep by the service role only."""
    t = team
    roles = ('anon', 'authenticated', 'service_role', 'authenticator')
    with db(t['s']) as c:
        assert c.execute("select count(*) from information_schema.role_table_grants where table_schema = 'kalmex_private' "
                         "and table_name = 'work_calls' and grantee <> 'postgres'").fetchone()[0] == 0
        for role in roles:
            for right in ('select', 'insert', 'update', 'delete'):
                assert not c.execute('select has_table_privilege(%s, %s, %s)',
                                     (role, 'kalmex_private.work_calls', right)).fetchone()[0], (role, right)
        for sql in ('update kalmex_private.work_calls set reservation_id = reservation_id',
                    'delete from kalmex_private.work_calls'):
            with pytest.raises(psycopg.Error) as err:
                with c.transaction():
                    c.execute('set local role service_role')
                    c.execute(sql)
            assert err.value.sqlstate == '42501', sql
        private = ('kalmex_private.kalmex_work_reserve(uuid, uuid, uuid, uuid, jsonb)',
                   'kalmex_private.kalmex_work_settle(uuid, uuid, uuid, uuid, boolean, text)',
                   'kalmex_private.usage_reserve_own(uuid, uuid, text, text, text, text, text, boolean, numeric, '
                   'numeric, numeric, integer, integer)', 'kalmex_private.work_own_rows(uuid)',
                   'kalmex_private.work_spent_basis(uuid)')
        for fn in private:
            for role in roles:
                assert not c.execute('select has_function_privilege(%s, %s, %s)', (role, fn, 'execute')).fetchone()[0], \
                    (role, fn)
        for fn in ('public.kalmex_work_reserve(uuid, uuid, uuid, uuid, jsonb)',
                   'public.kalmex_work_settle(uuid, uuid, uuid, uuid, boolean, text)', 'public.kalmex_work_sweep(boolean)'):
            assert c.execute('select has_function_privilege(%s, %s, %s)', ('service_role', fn, 'execute')).fetchone()[0]
            for role in ('anon', 'authenticated'):
                assert not c.execute('select has_function_privilege(%s, %s, %s)', (role, fn, 'execute')).fetchone()[0], \
                    (role, fn)
        src = c.execute("select prosrc from pg_proc where oid = 'public.kalmex_work_reserve(uuid, uuid, uuid, uuid, jsonb)'"
                        '::regprocedure').fetchone()[0]
        assert 'kalmex_private.require_workspace_access' in src


# ------------------------------------------------------------------ C3: routing.work for every work item

@pytest.mark.parametrize('kind', ['think', 'quick'])
def test_link_c3_a_think_or_quick_item_writes_routing_work_once(team, kind):
    """CONTRACT 10.5 and 18.33 (C3 of check P3a): a think or quick item has no plan, so its first open carries the
    engine's routing and writes `routing.work` = {option, call_kind, stakes, reason}; a later open never replaces it."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = short_running(c, t, kind)
        # the database's own rule, kept for an open that carries one (since S10 - MODEL-SELECTOR-M3 the engine sends
        # none: routing.work is written with the delegate's commit)
        first = {'option': 'claude-opus-5-5@high', 'call_kind': 'do' if kind == 'quick' else 'think',
                 'stakes': 'normal', 'reason': 'table'}
        x = str(uuid.uuid4())
        open_call(c, t['ws'], wid, lease, x, payload={**CALL, 'inputs': inputs()}, routing=first)
        close_call(c, t['ws'], wid, lease, x, False)
        y = str(uuid.uuid4())
        open_call(c, t['ws'], wid, lease, y, payload={**CALL, 'inputs': inputs()},
                  routing={**first, 'option': 'another@low', 'reason': 'fallback'})
        close_call(c, t['ws'], wid, lease, y, False)
        work = c.execute('select routing -> %s from public.kalmex_requests where id = %s', ('work', rid)).fetchone()[0]
        assert work == {'option': first['option'], 'call_kind': first['call_kind'], 'stakes': first['stakes'],
                        'reason': 'table'}, masked(work)
