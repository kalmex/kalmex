"""B4 fix round 4 (docs/evidence/b4/FIX2-DESIGN.md, Revision after check 4; CONTRACT 18.12): the usage ledger is the
one truth of what a work item spent and whether it overran; at most one open reservation per item, held by the
database. Database level, fakes only: the real services/web_search.AnthropicSearch, the real router, adapter and
transport meter and the real work hook (services/brain/spend.py) on the real database functions; only the provider's
answer is faked, and failures are injected at the seams of the database calls (no outside service).

  (a) check 4's probe q3: the first work settle raises once; two over-bound searches are asked: the second is
      refused with `fault`; the ledger passes the fixture's budget by at most the one excess
  (b) the same in a long job approved at 0.70: the next search and doing call are refused with `fault`, never
      `approval`, so no continue card after the overrun
  (c) the write sequence of the design note, walked: each write failed once, and separately the engine killed right
      after it; then two more heavy searches and a closing round: the invariant of 18.10, spent = receipt = ledger,
      the fault record agrees with the ledger, nothing stays open
  (d) the database refuses a second open reservation of one item, through the function and written directly; the
      reserve step closes an open reservation whose ledger row is closed, at the row
"""
from __future__ import annotations

import uuid
from contextlib import contextmanager

import httpx
import psycopg
import pytest

from db.tests.planner_fakes import is_server_search, server_search_answer
from db.tests.test_b4_fix1_db import CALL, refused, reserve, row
from db.tests.test_b4_fix2_db import _ledger_rpc, running_with, work_ledger
from db.tests.test_b4_fix3_db import closing_call, short_running
from db.tests.test_b4_planner_db import inputs, take  # noqa: F401
from db.tests.test_request_record import call, db, team  # noqa: F401
from db.tests.old_work import work_prices

HEAVY = 1_500_000               # planted usage outside the Haiku catalog reservation


class Killed(BaseException):
    """The engine's process is gone: nothing after this point runs (not an Exception, so no handler of the code takes
    it and goes on writing)."""


class Faults:
    """One failure injected at one write of the sequence (FIX2-DESIGN, revision after check 4). mode fail: the write
    raises before it is done, and a database write (W1, W2, W4, W5) again when the protocol asks it again with the same
    call id (fix round 5: every write is asked again once), so the write stays failed and the engine goes on as its
    code does; mode kill: the write is
    done, then the engine is gone (every later write of it raises Killed)."""

    def __init__(self, point: str | None = None, mode: str = 'fail', release_fails: bool = False):
        self.point, self.mode, self.armed, self.dead = point, mode, point is not None, False
        self.release_fails = 2 if release_fails else 0
        # one failed write: the asking again lives under the database client, which this fake stands in for
        self.times = 1

    def hit(self, point: str) -> bool:
        if self.armed and self.point == point:
            self.times -= 1
            self.armed = self.times > 0
            return True
        return False

    def alive(self) -> None:
        if self.dead:
            raise Killed()

    def done(self) -> None:
        """The armed write was done: in kill mode the engine dies right after it."""
        if self.mode == 'kill':
            self.dead = True
            raise Killed()

    def before(self, point: str) -> bool:
        """At a write: raises in fail mode (nothing written); True when the write must be followed by done()."""
        self.alive()
        hit = self.hit(point)
        if hit and self.mode == 'fail':
            raise RuntimeError('transient database error')
        return hit


def faulty_rpc(c, f: Faults):
    """The ledger's functions (W2 reserve, W4 settle) with the injected failure."""
    real = _ledger_rpc(c)
    points = {'reserve_kalmex_usage': 'W2', 'settle_kalmex_usage': 'W4'}

    def rpc(name, params):
        hit = f.before(points[name]) if name in points else (f.alive() or False)
        got = real(name, params)
        if hit:
            f.done()
        return got
    return rpc


@contextmanager
def provider(f: Faults, sent: list):
    """Anthropic's server-side search, faked at the transport meter's send (W3): every answer bills HEAVY input
    tokens; fail: one 529 answer (the adapter retries); kill: the provider bills the call, the engine never sees it."""
    from services.usage import meter
    real = meter._original_async

    async def send(transport, request):
        if not is_server_search(request):
            return httpx.Response(404, request=request)
        f.alive()
        if f.hit('W3'):
            if f.mode == 'fail':
                sent.append(529)
                return httpx.Response(529, request=request, json={'type': 'error', 'error': {
                    'type': 'overloaded_error', 'message': 'Overloaded'}})
            sent.append(HEAVY)
            f.done()
        sent.append(HEAVY)
        return server_search_answer(request, billed=HEAVY)
    meter._original_async = send
    try:
        yield
    finally:
        meter._original_async = real


def set_budget(c, wid, usd):
    with c.transaction():
        c.execute("set local session_replication_role = replica")
        c.execute('update public.kalmex_work_items set budget_usd = %s where id = %s', (usd, wid))


def start(c, t, kind: str, budget: float | None = None):
    """(wid, rid, lease, budget, short): a quick item (0.56 fixture limit) running inline, or a long job approved on Opus 5.5."""
    if kind == 'quick':
        wid, rid, lease = short_running(c, t, 'quick')
        set_budget(c, wid, 0.56)
        return wid, rid, lease, 0.56, True
    wid, rid, lease = running_with(c, t, work_prices())
    set_budget(c, wid, budget)
    return wid, rid, lease, budget, False


def money(c, wid) -> list[dict]:
    """Each reservation of the item with its ledger row."""
    cur = c.execute('select z.id, z.kind, z.state, z.amount_usd, z.settled_usd, z.fault, z.generation, '
                    'g.status as row_status, g.cost_usd as row_cost '
                    'from kalmex_private.work_reservations z left join public.kalmex_usage_ledger g '
                    'on g.id = z.ledger_id and g.user_id = z.user_id where z.work_item_id = %s order by z.created_at',
                    (wid,))
    return [dict(zip([d.name for d in cur.description], r)) for r in cur.fetchall()]


def over(rows) -> list[float]:
    """The excess of each closed ledger row above its reservation (read from the ledger, never from the record)."""
    return [float(r['row_cost']) - float(r['amount_usd']) for r in rows
            if r['row_cost'] is not None and r['row_cost'] > r['amount_usd']]


def closing_round(c, t, wid, rid, lease, short: bool) -> dict:
    """The closing round as metered.call makes it: reserved naming its ledger row; granted, the row is written and
    settled at its amount (its input is known: a true bound), then the work settle. Returns {'refused'} or {'held'}."""
    payload = {**closing_call(), 'ledger_id': str(uuid.uuid4())}
    if short:
        payload['inputs'] = inputs()
    try:
        with c.transaction():
            held = call(c, 'kalmex_work_reserve', t['ws'], wid, lease, payload)
    except psycopg.Error as exc:
        return {'refused': getattr(exc.diag, 'message_hint', None) or type(exc).__name__}
    # granted: every earlier reservation is closed, at its ledger row when it has one (the reserve step's repair)
    for r in money(c, wid):
        if r['id'] != uuid.UUID(str(held['reservation_id'])):
            assert r['state'] == 'settled', r
            if r['row_cost'] is not None:
                assert float(r['settled_usd']) == pytest.approx(float(r['row_cost'])), r
    assert float(row(c, wid)['spent_usd']) == pytest.approx(work_ledger(c, rid), abs=1e-6)
    c.execute("insert into public.kalmex_usage_ledger (id, user_id, provider, feature, build, specialist, status, basis, "
              "estimate_usd, cost_usd, settled_at) values (%s, %s, 'anthropic', 'work.close', %s, 'work', 'settled', "
              "'measured', %s, %s, now())", (payload['ledger_id'], t['ws'], f'turn:{rid}', held['amount_usd'],
                                            held['amount_usd']))
    with c.transaction():
        call(c, 'kalmex_work_settle', t['ws'], wid, lease, held['reservation_id'], payload['ledger_id'])
    return {'held': held}


def the_money_holds(c, t, wid, rid, budget, receipt) -> None:
    """The invariant of CONTRACT 18.10 and the agreement of 18.12, read from the ledger."""
    rows = money(c, wid)
    led = work_ledger(c, rid)
    excess = over(rows)
    assert len(excess) <= 1, ('two ledger rows above their reservations', rows)
    assert led - budget <= max(excess, default=0.0) + 1e-9, ('the ledger passed the budget by more than one excess',
                                                             led, budget, excess)
    spent = float(row(c, wid)['spent_usd'])
    assert spent == pytest.approx(led, abs=1e-6) and float(receipt['cost_usd']) == pytest.approx(led, abs=1e-6), \
        (spent, receipt, led, rows)
    assert float(row(c, wid)['reserved_usd']) == 0
    # nothing stays open: no reservation, no ledger row of the work
    assert [r for r in rows if r['state'] == 'open'] == []
    assert c.execute("select count(*) from public.kalmex_usage_ledger where build = %s and feature like 'work.%%' "
                     "and status = 'reserved'", (f'turn:{rid}',)).fetchone()[0] == 0
    # the fault record agrees with the ledger
    assert {r['id'] for r in rows if r['fault']} == \
        {r['id'] for r in rows if r['row_cost'] is not None and r['row_cost'] > r['amount_usd']}, rows


# ------------------------------------------------------------------ (a) and (b): check 4's q3


# ------------------------------------------------------------------ (c): the write sequence, walked

WRITES = [('W1', 'fail'), ('W1', 'kill'), ('W2', 'fail'), ('W2', 'kill'), ('W2r', 'fail'), ('W3', 'fail'),
          ('W3', 'kill'), ('W4', 'fail'), ('W4', 'kill'), ('W5', 'fail'), ('W5', 'kill'), ('W6', 'fail'),
          ('W6', 'kill')]


# ------------------------------------------------------------------ (d): one open reservation per item

def test_the_database_refuses_a_second_open_reservation_of_one_item(team):
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_with(c, t, inputs())
        first = reserve(c, t, wid, lease, CALL)
        assert refused(c, 'kalmex_work_reserve', t['ws'], wid, lease, CALL) == ('ConfigurationLimitExceeded', 'open')
        assert refused(c, 'kalmex_work_reserve', t['ws'], wid, lease, closing_call()) == \
            ('ConfigurationLimitExceeded', 'open')
        # written directly, past the function: the database itself refuses it
        with pytest.raises(psycopg.errors.UniqueViolation):
            with c.transaction():
                c.execute("insert into kalmex_private.work_reservations (user_id, work_item_id, generation, kind, "
                          "amount_usd) values (%s, %s, 1, 'doing', 0.01)", (t['ws'], wid))
        # closed, the next call is granted
        with c.transaction():
            call(c, 'kalmex_work_settle', t['ws'], wid, lease, first['reservation_id'], None)
        assert reserve(c, t, wid, lease, CALL)['amount_usd'] is not None


def test_the_reserve_step_closes_an_open_reservation_whose_row_is_closed_at_the_row(team):
    """The work settle never ran, the ledger row was settled below the reservation: the next reserve closes the open
    reservation at the row (not at the reservation) before it grants anything; no fault."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_with(c, t, inputs())
        lid = str(uuid.uuid4())
        held = reserve(c, t, wid, lease, {**CALL, 'ledger_id': lid})
        cost = round(float(held['amount_usd']) / 4, 6)
        c.execute("insert into public.kalmex_usage_ledger (id, user_id, provider, feature, build, specialist, status, "
                  "basis, estimate_usd, cost_usd, settled_at) values (%s, %s, 'anthropic', 'work.do', %s, 'work', "
                  "'settled', 'measured', %s, %s, now())", (lid, t['ws'], f'turn:{rid}', held['amount_usd'], cost))
        nxt = reserve(c, t, wid, lease, CALL)
        assert nxt['amount_usd'] is not None
        (first, second) = money(c, wid)
        assert first['state'] == 'settled' and float(first['settled_usd']) == pytest.approx(cost) and first['fault'] is None
        assert second['state'] == 'open'
        w = row(c, wid)
        assert float(w['spent_usd']) == pytest.approx(cost)
        assert float(w['reserved_usd']) == pytest.approx(float(nxt['amount_usd']))


def test_a_ledger_row_still_reserved_after_the_work_settle_is_closed_at_what_the_work_counted(team):
    """The meter's ledger settle failed: the work settle counts the row's estimate and closes the row at it, so spent
    and the ledger agree and the row does not wait for its expiry."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_with(c, t, inputs())
        lid = str(uuid.uuid4())
        held = reserve(c, t, wid, lease, {**CALL, 'ledger_id': lid})
        c.execute("insert into public.kalmex_usage_ledger (id, user_id, provider, feature, build, specialist, status, "
                  "estimate_usd) values (%s, %s, 'anthropic', 'work.do', %s, 'work', 'reserved', %s)",
                  (lid, t['ws'], f'turn:{rid}', held['amount_usd']))
        with c.transaction():
            got = call(c, 'kalmex_work_settle', t['ws'], wid, lease, held['reservation_id'], lid)
        status, cost = c.execute('select status, cost_usd from public.kalmex_usage_ledger where id = %s',
                                 (lid,)).fetchone()
        assert status == 'settled' and float(cost) == pytest.approx(float(got['cost_usd']))
        assert float(row(c, wid)['spent_usd']) == pytest.approx(work_ledger(c, rid))
