"""S18 - B5, piece P5 (CONTRACT 18.9 item 6, 18.12 item 5, 18.13 item 6, 18.14, 18.35; docs/evidence/b5/DESIGN.md
section 7 and 8; checks/b5-design-review/ATTACKS.md 83 to 98): the money and liveness items carried from B4, on the
paid-call protocol as the design review rebuilt it (P5-DESIGN R1: the call is born whole by the open and closed by its
call id alone). Database level, fakes only: the real database functions, the real transport meter, work hook,
`metered.call` and web search path; only the provider is faked (B4's walk fakes, imported, never copied), and the
work's database client is B4's walk client with the open and the close (`OpenWalkDb`). No real model, provider,
network or hosting call.

Each test names the cell of the 18.13 walk it belongs to (step x mode) and the end state that must hold. Lease tokens
are never printed or kept in an assertion message (planner_fakes.masked; CONTRACT 18.8 item 5).

The helpers at the top are shared by the other P5 database tests (the walk, the link tests, the rules).
"""
from __future__ import annotations

import json
import uuid

import httpx
import psycopg
import pytest

import db.tests.test_b4_fix5_db as walk
from db.tests.planner_fakes import Journey, is_server_search, masked
from db.tests.test_b4_fix1_db import CALL, lapse, row, running_item
from db.tests.test_b4_fix2_db import running_with, work_ledger
from db.tests.test_b4_fix3_db import short_running
from db.tests.test_b4_fix4_db import money, set_budget
from db.tests.test_b4_fix5_db import Inject, answer, ledger_open, rows_of
from db.tests.test_b4_planner_db import inputs, take  # noqa: F401
from db.tests.test_request_record import call, db, events, new_chat, team  # noqa: F401


# ------------------------------------------------------------------ the new protocol's calls, as the server makes them

def open_call(c, ws, wid, lease, cid, payload=None, usage=None, routing=None, raw=False):
    """The open (`kalmex_work_reserve` with 5 arguments): the reservation, its link and the call's own ledger row in
    one transaction. `raw`: in the caller's transaction (a cell of the walk)."""
    p = dict(payload or CALL)
    if usage is not None:
        p['usage'] = usage
    if routing is not None:
        p['routing'] = routing
    if raw:
        return call(c, 'kalmex_work_reserve', ws, wid, lease, cid, p)
    with c.transaction():
        return call(c, 'kalmex_work_reserve', ws, wid, lease, cid, p)


def close_call(c, ws, wid, lease, cid, sent, reason='', raw=False):
    """The close (`kalmex_work_settle` with 6 arguments): the call id and whether the provider was asked, nothing
    else."""
    if raw:
        return call(c, 'kalmex_work_settle', ws, wid, lease, cid, sent, reason)
    with c.transaction():
        return call(c, 'kalmex_work_settle', ws, wid, lease, cid, sent, reason)


def _try(fn):
    """('ok', value) or ('refused', sqlstate, hint): the database's answer to one call."""
    try:
        return ('ok', fn())
    except psycopg.Error as exc:
        return ('refused', exc.sqlstate, getattr(exc.diag, 'message_hint', None))


def _measure(c, ws, lid, cost):
    with c.transaction():
        return c.execute("select kalmex_private.settle_kalmex_usage(%s::uuid, %s::uuid, %s::numeric, 'measured')",
                         (ws, lid, cost)).fetchone()[0]


def _expire(c, lid):
    """The row's reservation time ran out (the ledger's housekeeping then charges its input estimate)."""
    c.execute("update public.kalmex_usage_ledger set expires_at = now() - interval '1 minute' where id = %s", (lid,))
    c.execute('select public.expire_kalmex_usage(500)')


def _lrow(c, ws, rid, lid, amount, feature='work.do'):
    """A ledger row no link names (the conversation's, the older flow's, another business's), reserved."""
    c.execute("insert into public.kalmex_usage_ledger (id, user_id, provider, feature, build, specialist, status, "
              "estimate_usd) values (%s, %s, 'anthropic', %s, %s, 'work', 'reserved', %s)",
              (lid, ws, feature, f'turn:{rid}', amount))


def _ledger_row(c, lid):
    return c.execute('select user_id, build, status, basis, estimate_usd, cost_usd from public.kalmex_usage_ledger '
                     'where id = %s', (lid,)).fetchone()


def _ledger_state(c, wid):
    return c.execute('select spent, open, over from kalmex_private.work_ledger_state(%s)', (wid,)).fetchone()


def reservation_of(c, cid) -> str | None:
    got = c.execute('select reservation_id from kalmex_private.work_calls where call_id = %s', (cid,)).fetchone()
    return str(got[0]) if got else None


def amount_of(c, cid) -> float:
    return float(c.execute('select z.amount_usd from kalmex_private.work_calls k join kalmex_private.work_reservations z '
                           'on z.id = k.reservation_id where k.call_id = %s', (cid,)).fetchone()[0])


def own_truth(c, wid) -> tuple[float, int, bool]:
    """(spent, open, over) of an item computed here from its own rows alone, independently of the database's
    helpers: a linked reservation's own row is the row of its call id, its business and its request's tag; a
    reservation no link names is read by B4's rule (its ledger id's row of its business), never a linked row."""
    res = c.execute('select z.id, z.state, z.amount_usd, z.settled_usd, z.ledger_id, z.user_id, w.request_id '
                    'from kalmex_private.work_reservations z join public.kalmex_work_items w on w.id = z.work_item_id '
                    'where z.work_item_id = %s', (wid,)).fetchall()
    links = {str(r): str(k) for k, r in c.execute('select call_id, reservation_id from kalmex_private.work_calls')}
    linked = set(links.values())
    spent, open_, over = 0.0, 0, False
    for zid, state, amount, settled, lid, uid, req in res:
        g = None
        cid = links.get(str(zid))
        if cid is not None:
            g = c.execute('select status, cost_usd from public.kalmex_usage_ledger where id = %s and user_id = %s '
                          'and build = %s', (cid, uid, f'turn:{req}')).fetchone()
        elif lid is not None and str(lid) not in linked:
            g = c.execute('select status, cost_usd from public.kalmex_usage_ledger where id = %s and user_id = %s',
                          (lid, uid)).fetchone()
        cost = None if g is None or g[1] is None else float(g[1])
        foreign = cid is None and lid is not None and str(lid) in linked     # a linked call's row is never another's
        if cost is not None:
            spent += cost
            over = over or cost > float(amount)
        elif cid is None and not foreign and state == 'settled':
            spent += float(settled or 0)
        if cost is None and (state == 'open' or (g is not None and g[0] == 'reserved')):
            open_ += 1
    return round(spent, 8), open_, over


def _item(c, wid):
    """What an item holds of money: its reservations with their ledger rows, its spent and reserved."""
    w = row(c, wid)
    return money(c, wid), w['spent_usd'], w['reserved_usd'], w['state']


def _other_business(c, t) -> dict:
    """The team as seen from its second business (its own owner, its own chat), for the cross-business cases."""
    if '_p5_other' not in t:
        t['_p5_other'] = {**t, 'ws': t['other_ws'], 'owner': t['other'],
                          'owner_chat': new_chat(t['s'], t['other'], t['other_ws'])}
    return t['_p5_other']


def _basis(c, reservation_id):
    return c.execute('select basis from kalmex_private.work_reservations where id = %s', (reservation_id,)).fetchone()[0]


def sweep_repairs(c, times=1) -> list[dict]:
    """The sweep with its repairs (`public.kalmex_work_sweep(true)`, the B5 worker's), run as the worker runs it."""
    out = []
    for _ in range(times):
        with c.transaction():
            out.append(c.execute('select public.kalmex_work_sweep(true)').fetchone()[0])
    return out


# ------------------------------------------------------------------ 83 to 89: the close and the replays

def test_p5_release_refuses_another_items_call_id(team):
    """Attack 83 (CONTRACT 18.14 first bullet; review 5.3 #1). Setup: items A and B of one business (and item C of
    another business), each running with its lease; A opened a call (reservation, link, own row reserved). B's close
    of A's call id is refused (a link of another item, 42501); C's close of A's call id is refused; B naming A's
    reservation id is just an id B never opened (kinds never meet): B's own tombstone at 0, A untouched. End state: A
    unchanged by all three; A's call goes on: measured and closed, spent = ledger on A, B spent nothing."""
    t = team
    with db(t['s']) as c:
        wa, ra, la = running_with(c, t, inputs())
        wb, rb, lb = running_with(c, t, inputs())
        set_budget(c, wa, 5)
        set_budget(c, wb, 5)
        o = _other_business(c, t)
        wc, rc, lc = running_with(c, o, inputs())
        x = str(uuid.uuid4())
        open_call(c, t['ws'], wa, la, x)
        res_a = reservation_of(c, x)
        before = (_item(c, wa), _item(c, wc), _ledger_row(c, x))
        got = {'B names A call id': _try(lambda: close_call(c, t['ws'], wb, lb, x, False)),
               'C names A call id': _try(lambda: close_call(c, o['ws'], wc, lc, x, False))}
        assert all(v[:2] == ('refused', '42501') for v in got.values()), masked(got)
        kinds = close_call(c, t['ws'], wb, lb, res_a, False)
        assert kinds.get('released') is True and float(kinds['cost_usd']) == 0, kinds
        assert (_item(c, wa), _item(c, wc), _ledger_row(c, x)) == before, 'A or C changed'
        cost = round(amount_of(c, x) * 0.5, 6)
        _measure(c, t['ws'], x, cost)
        settled = close_call(c, t['ws'], wa, la, x, True)
        assert float(settled['cost_usd']) == pytest.approx(cost)
        assert work_ledger(c, ra) == pytest.approx(cost, abs=1e-6)
        assert float(row(c, wa)['spent_usd']) == pytest.approx(cost, abs=1e-6)
        assert work_ledger(c, rb) == 0 and float(row(c, wb)['spent_usd']) == 0


def test_p5_replay_only_same_business_reserved_row(team):
    """Attack 84, on the rebuilt protocol (review 5.3 #2, #45, #18): there is no separate work ledger write; the open
    is the call's only write of its row. Its own replay (the answer lost) is the same reservation and row, still
    open; another business asking with the call id is refused; a call closed before its late open lands is answered
    `replay` closed (nothing sent) and its row stays the closed 0 row."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_with(c, t, inputs())
        set_budget(c, wid, 5)
        o = _other_business(c, t)
        wo, ro, lo = running_with(c, o, inputs())
        x = str(uuid.uuid4())
        first = open_call(c, t['ws'], wid, lease, x)
        rx = _ledger_row(c, x)
        assert rx[2] == 'reserved' and rx[1] == f'turn:{rid}' and str(rx[0]) == str(t['ws'])
        again = open_call(c, t['ws'], wid, lease, x)
        assert again.get('replay') is True and again['reservation_id'] == first['reservation_id'] \
            and again.get('state') == 'open', again
        other = _try(lambda: open_call(c, o['ws'], wo, lo, x))
        assert other[:2] == ('refused', '42501'), masked(other)
        assert _ledger_row(c, x) == rx
        _measure(c, t['ws'], x, round(amount_of(c, x) * 0.5, 6))
        close_call(c, t['ws'], wid, lease, x, True)
        y = str(uuid.uuid4())
        rel = close_call(c, t['ws'], wid, lease, y, False)            # closed before its open landed
        assert rel.get('released') is True and float(rel['cost_usd']) == 0
        ry = _ledger_row(c, y)
        late = open_call(c, t['ws'], wid, lease, y)
        assert late.get('replay') is True and late.get('state') == 'settled', late
        assert _ledger_row(c, y) == ry and ry[2] == 'settled' and float(ry[5]) == 0
        assert ledger_open(c, rid) == 0 and [r for r in money(c, wid) if r['state'] == 'open'] == []


def test_p5_release_against_another_requests_or_unnamed_row(team):
    """Attack 86 (check 6 plants V4 and V5; review 5.3 #4). Setup: item A and three items B of one business, running;
    under an id B never opened sits a row of A's request, a row of the other business, or a row of B's own request
    that no link names. B's close of that id (never sent) is refused (a row exists under the id and no link names it,
    42501): the close never touches a row that is not its call's own. End state: every row keeps its status and
    amount; B unchanged; A spent nothing."""
    t = team
    with db(t['s']) as c:
        wa, ra, la = running_with(c, t, inputs())
        set_budget(c, wa, 5)
        got, kept = {}, {}
        for case in ('another request', 'another business', 'unnamed'):
            wb, rb, lb = running_with(c, t, inputs())
            set_budget(c, wb, 5)
            lid = str(uuid.uuid4())
            _lrow(c, t['other_ws'] if case == 'another business' else t['ws'],
                  ra if case == 'another request' else rb, lid, 0.05)
            before = (_ledger_row(c, lid), _item(c, wb))
            got[case] = _try(lambda: close_call(c, t['ws'], wb, lb, lid, False))
            kept[case] = (_ledger_row(c, lid), _item(c, wb)) == before
            g = _ledger_row(c, lid)
            assert g[2] == 'reserved' and g[5] is None, ('a close changed a row that is not its call\'s', case, g[2:])
        assert all(v[:2] == ('refused', '42501') for v in got.values()), masked(got)
        assert all(kept.values()), ('a refused close changed the item or the row', kept)
        assert float(row(c, wa)['spent_usd']) == 0 and money(c, wa) == []


def test_p5_reserve_replay_limited_to_its_item(team):
    """Attack 87 (check 6 plant V7, CONTRACT 18.13 item 3; review 5.3 #5). Items A and B of one business, running; A
    opened call x. B's open of x is refused (a link of another item, 42501), nothing changed on A or B; A's own
    replay answers its reservation (never `open` because of itself)."""
    t = team
    with db(t['s']) as c:
        wa, ra, la = running_with(c, t, inputs())
        wb, rb, lb = running_with(c, t, inputs())
        x = str(uuid.uuid4())
        ha = open_call(c, t['ws'], wa, la, x)
        before = (_item(c, wa), _item(c, wb))
        got = _try(lambda: open_call(c, t['ws'], wb, lb, x))
        assert got[:2] == ('refused', '42501'), ('another item\'s call id was replayed to B', masked(got))
        assert (_item(c, wa), _item(c, wb)) == before
        own = open_call(c, t['ws'], wa, la, x)
        assert own['reservation_id'] == ha['reservation_id'] and own.get('replay') is True and own.get('state') == 'open'


def test_p5_release_never_zeroes_a_closed_row(team):
    """Attack 88 (check 6 plant V8, probe a5). A running item; its call's own row is already settled (measured) when
    the end step runs as a never-sent close (the caller could not tell that the call was sent): below the reservation
    (0.5 of it) and above it (2 times). End state: the close answers the row's cost, the reservation is settled at it
    (a fault when above), the row keeps its amount and status, spent = ledger at once; a second close answers the
    first result."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_with(c, t, inputs())
        set_budget(c, wid, 5)
        for ratio in (0.5, 2.0):
            lid = str(uuid.uuid4())
            open_call(c, t['ws'], wid, lease, lid)
            amount = amount_of(c, lid)
            cost = round(amount * ratio, 6)
            _measure(c, t['ws'], lid, cost)
            led_row = _ledger_row(c, lid)
            got = close_call(c, t['ws'], wid, lease, lid, False)
            assert float(got['cost_usd']) == pytest.approx(cost), ('a release zeroed a closed row', ratio, got)
            assert _ledger_row(c, lid) == led_row
            r = [x for x in money(c, wid) if str(x['id']) == reservation_of(c, lid)][0]
            assert r['state'] == 'settled' and float(r['settled_usd']) == pytest.approx(cost), r
            assert (r['fault'] == 'reservation_exceeded') == (cost > amount), r
            assert float(row(c, wid)['spent_usd']) == pytest.approx(work_ledger(c, rid), abs=1e-6)
            again = close_call(c, t['ws'], wid, lease, lid, False)
            assert again.get('replay') is True and float(again['cost_usd']) == pytest.approx(cost)


def test_p5_release_of_a_new_id_on_an_ended_item_refused(team):
    """Attack 89 (CONTRACT 18.14 first bullet, probe a6). A running item makes one call (opened, measured, closed) and
    answers; it is done. A close of an id the item never opened is refused 55000 hint `state`, nothing written; the
    close of its own call id still answers its first result (replay); spent = receipt = ledger."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_with(c, t, inputs())
        set_budget(c, wid, 5)
        lid = str(uuid.uuid4())
        open_call(c, t['ws'], wid, lease, lid)
        cost = round(amount_of(c, lid) * 0.5, 6)
        _measure(c, t['ws'], lid, cost)
        close_call(c, t['ws'], wid, lease, lid, True)
        receipt = answer(c, t, wid, lease)
        before = (_item(c, wid), work_ledger(c, rid))
        assert before[0][3] == 'done'
        new = str(uuid.uuid4())
        got = _try(lambda: close_call(c, t['ws'], wid, lease, new, False))
        assert got == ('refused', '55000', 'state'), masked(got)
        assert _ledger_row(c, new) is None and reservation_of(c, new) is None
        assert (_item(c, wid), work_ledger(c, rid)) == before
        own = close_call(c, t['ws'], wid, lease, lid, False)
        assert own.get('replay') is True and float(own['cost_usd']) == pytest.approx(cost)
        led = work_ledger(c, rid)
        assert receipt == pytest.approx(led, abs=1e-6) and float(row(c, wid)['spent_usd']) == pytest.approx(led, abs=1e-6)


# ------------------------------------------------------------------ 91 to 94: engine death, zombies, expiry, `open`


def test_p5_expired_row_measured_later_counted_once(team):
    """Attack 93. Two running items; each opens a call whose own row expires (the housekeeping
    charges it its input estimate); the next open closes the call's reservation at that expired figure; later the
    measured bill arrives (settle_kalmex_usage replaces the estimate). Down: expired at the whole reservation,
    measured at 0.3 of it. Up: expired at almost nothing, measured at 0.9 of it. End state: one row, its measured
    cost; work_ledger_state's spent = ledger at once; after the answer spent = receipt = ledger; nothing open."""
    t = team
    with db(t['s']) as c:
        for ratio, expired_at in ((0.3, 1.0), (0.9, 0.0)):
            wid, rid, lease = running_with(c, t, inputs())
            set_budget(c, wid, 5)
            lid = str(uuid.uuid4())
            # the row's input estimate: the whole reservation (the open's default) or almost nothing
            open_call(c, t['ws'], wid, lease, lid, usage=None if expired_at else {'input_estimate': 0.000001})
            amount = amount_of(c, lid)
            _expire(c, lid)
            assert _ledger_row(c, lid)[2] == 'expired'
            nxt = str(uuid.uuid4())
            open_call(c, t['ws'], wid, lease, nxt)                       # closes the call at its expired figure
            close_call(c, t['ws'], wid, lease, nxt, False)
            measured = round(amount * ratio, 6)
            got = _measure(c, t['ws'], lid, measured)
            assert got['outcome'] == 'settled', got
            g = _ledger_row(c, lid)
            assert g[2] == 'settled' and float(g[5]) == pytest.approx(measured)
            assert c.execute('select count(*) from public.kalmex_usage_ledger where id = %s', (lid,)).fetchone()[0] == 1
            led = work_ledger(c, rid)
            assert led == pytest.approx(measured, abs=1e-6)
            assert float(_ledger_state(c, wid)[0]) == pytest.approx(led, abs=1e-6), \
                ('the work\'s spent does not follow a late measurement of an expired row', ratio)
            receipt = answer(c, t, wid, lease)
            spent = float(row(c, wid)['spent_usd'])
            assert spent == pytest.approx(led, abs=1e-6) and receipt == pytest.approx(led, abs=1e-6), (ratio, spent, led)
            assert [x for x in money(c, wid) if x['state'] == 'open'] == [] and ledger_open(c, rid) == 0


# ------------------------------------------------------------------ 18.12 item 5 and 18.13 item 6: what is shown

def test_p5_takeover_estimated_basis_shown_as_about(team):
    """CONTRACT 18.12 item 5. Item A has a call in flight (opened, own row reserved); its engine dies, a new engine
    takes the item (the take closes the call at its reservation, basis estimated) and answers. Item B's only call is
    measured and closed normally, then it answers. End state: `spent_basis` on the work's state and `cost_basis` on the
    answer's event: A estimated, B measured; spent = receipt = ledger on both."""
    t = team
    with db(t['s']) as c:
        wa, ra, la = running_with(c, t, inputs())
        set_budget(c, wa, 5)
        x = str(uuid.uuid4())
        open_call(c, t['ws'], wa, la, x)
        lapse(c, wa)
        la2 = take(c, t['ws'], 'work', wa, 'worker')['token']
        assert _basis(c, reservation_of(c, x)) == 'estimated'
        receipt_a = answer(c, t, wa, la2)
        wb, rb, lb = running_with(c, t, inputs())
        set_budget(c, wb, 5)
        y = str(uuid.uuid4())
        open_call(c, t['ws'], wb, lb, y)
        _measure(c, t['ws'], y, round(amount_of(c, y) * 0.5, 6))
        close_call(c, t['ws'], wb, lb, y, True)
        receipt_b = answer(c, t, wb, lb)
        for wid, rid, receipt, want in ((wa, ra, receipt_a, 'estimated'), (wb, rb, receipt_b, 'measured')):
            led = work_ledger(c, rid)
            assert receipt == pytest.approx(led, abs=1e-6) and float(row(c, wid)['spent_usd']) == pytest.approx(led, abs=1e-6)
            state = c.execute('select kalmex_private.work_state_data(%s, null)', (wid,)).fetchone()[0]
            assert state.get('spent_basis') == want, (want, state.get('spent_basis'))
            evs = events(c, t['owner_chat'], rid)
            last_state = [e[3] for e in evs if e[1] == 'work.state'][-1]
            committed = [e[3] for e in evs if e[1] == 'answer.committed'][-1]
            assert last_state.get('spent_basis') == want, ('the work.state event lacks spent_basis', want)
            assert committed.get('cost_basis') == want, (want, committed.get('cost_basis'))


def test_p5_sweep_answer_carries_its_repair(team):
    """CONTRACT 18.13 item 6 (sweep answers without the repair). A long item claimed by a worker whose handle is
    working; its call is in flight (opened); the engine dies (its lease runs out) and the sweep takes the item over,
    settling the call at its reservation. End state: the B5 worker's sweep (`kalmex_work_sweep(true)`) names one
    reservation settled at its amount; the item and its own row hold that amount (basis estimated); nothing open."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_item(c, t)
        lid = str(uuid.uuid4())
        open_call(c, t['ws'], wid, lease, lid)
        amount = amount_of(c, lid)
        lapse(c, wid)
        c.execute("update public.kalmex_jobs set status = 'working' where id = %s", (row(c, wid)['job_id'],))
        got = sweep_repairs(c, 1)[0]
        mine = [e for e in got.get('repairs') or [] if str(e.get('work_item_id')) == str(wid)]
        assert len(mine) == 1, masked(got.get('repairs'))
        assert int(mine[0]['reservations']) == 1 and float(mine[0]['settled_usd']) == pytest.approx(amount), masked(mine)
        g = _ledger_row(c, lid)
        assert g[2] == 'settled' and float(g[5]) == pytest.approx(amount) and g[3] == 'estimated'
        assert float(row(c, wid)['reserved_usd']) == 0 and ledger_open(c, rid) == 0


# ------------------------------------------------------------------ 97 and 98: evidence and the search call

def test_p5_masking_inside_tuples(capsys):
    """Attack 97 (CONTRACT 18.8 item 5, 18.9 item 6: masking of a token inside a tuple). Evidence values as a run
    writes them: a row as a tuple `("lease", "<uuid token>")`, the same as a list, pairs from a dict's items, and a
    stop token and an action key the same way; written by the tool that writes the evidence (planner_fakes.Journey,
    through planner_fakes.masked). End state: no token in the masked value, in the check's detail or in what it
    printed; every other value (a work item id, a generation, a state) kept."""
    secret = str(uuid.uuid4())
    other = str(uuid.uuid4())
    values = [('lease', secret), ['lease', secret], ('stop_token', secret), ['action_key', secret],
              [('token', secret), ('generation', 2), ('work_item_id', other), ('state', 'running')],
              {'rows': [('lease_token', secret)], 'kept': ('generation', 2)}]
    for value in values:
        text = json.dumps(masked(value), default=str)
        leaked = secret in text
        assert not leaked, ('a lease token inside a tuple or a list was not masked', type(value).__name__,
                            text.replace(secret, '<UNMASKED TOKEN>'))
    kept = masked(values[4])
    assert list(kept[1:]) == list(values[4][1:]), 'the masker changed a value that is not a secret'
    j = Journey('P5-97', 'masking inside tuples')
    try:
        j.check('18.8 item 5', 'a row with its lease', True, [('lease', secret), ('work_item_id', other)])
        printed = capsys.readouterr().out
        detail = json.dumps(j.entry['checks'][-1].get('detail'), default=str)
    finally:
        Journey.report['journeys'] = [x for x in Journey.report['journeys'] if x['id'] != 'P5-97']
    leaked = secret in detail or secret in printed
    assert not leaked, ('the evidence writer kept a token inside a tuple', detail.replace(secret, '<UNMASKED TOKEN>'))
    assert other in detail


def _has_key(value, key) -> bool:
    if isinstance(value, dict):
        return key in value or any(_has_key(v, key) for v in value.values())
    if isinstance(value, (list, tuple)):
        return any(_has_key(v, key) for v in value)
    return False
