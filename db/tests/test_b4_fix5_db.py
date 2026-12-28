"""B4 fix round 5 (docs/evidence/b4/FIX2-DESIGN.md, "The paid-call protocol"; CONTRACT 18.13): one call id made
first, every write idempotent on it, one end step that a cancel or a time limit cannot cut short. Database level,
fakes only: the real engine `_read` path (services/web_search with its time limits, AnthropicSearch, the router, the
adapter, the transport meter and the work hook), the real `metered.call` and the real database functions; only the
provider is faked (its HTTP answer at the transport, and `ai.complete` for the engine's own model calls), and failures
and cancels are injected at the seams of the database calls.

  (a) check 5's r4 and r5: a search time limit during the reserve step, and a reserve answer lost (once, and twice):
      the next search, the next doing call and the closing round are granted, the work finishes normally, the call
      never sent costs 0
  (b) the walk of the design note: every step crossed with every mode, for both callers (a side call through the
      meter, a model call through metered.call), one parameterized test; per cell the five properties
  (c) spent of a settled reservation is read from its closed ledger row (check 5's plant M5)
  (d) a ledger reserve that lands after its release writes nothing; a work reserve that lands after its release is
      answered with the closed reservation; a release asked again answers the first result
"""
from __future__ import annotations

import asyncio
import json
import threading
import time
import uuid
from types import SimpleNamespace

import httpx

import psycopg
import pytest

from db.tests.planner_fakes import is_server_search, server_search_answer
from db.tests.test_b4_fix1_db import CALL, lapse, refused, reserve, row
from db.tests.test_b4_fix2_db import _ledger_rpc, running_with, work_ledger
from db.tests.test_b4_fix3_db import _Avail, closing_call, search_models_for_fixture, short_running
from db.tests.test_b4_fix4_db import Killed, money, over, set_budget
from db.tests.test_b4_planner_db import inputs, take  # noqa: F401
from db.tests.test_request_record import call, db, team  # noqa: F401

LIGHT, HEAVY = 20_000, 1_500_000        # normal and planted over-bound Haiku search usage
QUERY = 'port office opening hours'


# ------------------------------------------------------------------ the injector: one event at one seam, once

class Inject:
    """The event of one cell at its seam. Seams: id (making the call id), wres / lres (the work and the ledger
    reserve), send (the provider asked), ans (its answer), lset / wset (the ledger and the work settle); `when` is pre
    (before the step), post (after it) or, for the answer, start, mid and end."""

    def __init__(self, seam=None, when=None, action=None):
        self.seam, self.when, self.action = seam, when, action
        self.fired = seam is None
        self.active = True            # only the cell's own call is injected
        self.dead = False
        self.task = self.loop = self.loop_thread = None
        self.reached = False          # the provider saw a request of the cell's call
        self.heavy = False            # the cell's answers bill HEAVY (the mark's cells)
        self.billed: list = []

    def match(self, seam, when) -> bool:
        return self.active and not self.fired and self.seam == seam and self.when == when

    def alive(self):
        if self.dead:
            raise Killed()

    def _cancel(self):
        if threading.current_thread() is self.loop_thread:
            self.task.cancel()
        else:
            self.loop.call_soon_threadsafe(self.task.cancel)
            time.sleep(0.3)           # the cancel reaches the waiting coroutine while this step is in flight

    def at(self, seam, when):
        """A seam in a thread (or in the loop with no await): a database step, the id."""
        self.alive()
        if not self.match(seam, when):
            return None
        self.fired = True
        if self.action == 'raise':
            raise RuntimeError('transient database error')
        if self.action == 'kill':
            self.dead = True
            raise Killed()
        if self.action in ('cancel', 'cancel_soft'):
            self._cancel()
        return self.action

    async def at_async(self, seam, when):
        """A seam of the provider (in the loop)."""
        self.alive()
        if not self.match(seam, when):
            return None
        self.fired = True
        a = self.action
        if a == 'connect':
            raise httpx.ConnectError('the connection never opened')
        if a == 'readtimeout':
            raise httpx.ReadTimeout('no answer')
        if a == 'cut':
            raise httpx.RemoteProtocolError('the answer broke off')
        if a == 'kill':
            self.dead = True
            raise Killed()
        if a == 'cancel':
            self.task.cancel()
            await asyncio.sleep(2)
        if a == 'cancel_soft':
            self.task.cancel()        # reaches the caller at its next await
        return a


def walk_rpc(c, inj: Inject):
    """services/usage/ledger._rpc on the test database with the cell's seams."""
    real = _ledger_rpc(c)
    seams = {'reserve_kalmex_usage': 'lres', 'settle_kalmex_usage': 'lset'}

    def rpc(name, params):
        seam = seams.get(name)
        if seam:
            inj.at(seam, 'pre')
        else:
            inj.alive()
        got = real(name, params)
        if seam:
            inj.at(seam, 'post')
        return got
    return rpc


class Body(httpx.AsyncByteStream):
    """A streamed answer, part by part, with the answer's seams."""

    def __init__(self, raw: bytes, inj: Inject):
        self.parts = [p + b'\n\n' for p in raw.split(b'\n\n') if p.strip()]
        self.inj = inj

    async def __aiter__(self):
        for i, part in enumerate(self.parts):
            if i == 2:
                await self.inj.at_async('ans', 'mid')
            yield part
        await self.inj.at_async('ans', 'end')

    async def aclose(self):
        pass


def answer_without_usage(request) -> bytes:
    """A streamed answer that carries no usage numbers."""
    body = json.loads(request.content or b'{}')
    events = [
        ('message_start', {'type': 'message_start', 'message': {
            'id': 'msg_nousage', 'type': 'message', 'role': 'assistant', 'model': body.get('model'), 'content': [],
            'stop_reason': None}}),
        ('content_block_start', {'type': 'content_block_start', 'index': 0,
                                 'content_block': {'type': 'text', 'text': ''}}),
        ('content_block_delta', {'type': 'content_block_delta', 'index': 0,
                                 'delta': {'type': 'text_delta', 'text': 'Nothing found.'}}),
        ('content_block_stop', {'type': 'content_block_stop', 'index': 0}),
        ('message_delta', {'type': 'message_delta', 'delta': {'stop_reason': 'end_turn'}}),
        ('message_stop', {'type': 'message_stop'})]
    return ''.join(f'event: {e}\ndata: {json.dumps(d)}\n\n' for e, d in events).encode()


def provider(inj: Inject):
    """Anthropic's server-side search at the transport meter's send, with the send and answer seams."""
    async def send(transport, request):
        if not is_server_search(request):
            return httpx.Response(404, request=request)
        inj.alive()
        if inj.match('send', 'pre') and inj.action == 'connect':
            await inj.at_async('send', 'pre')           # the connection never opened: nothing reached the provider
        if inj.active:
            inj.reached = True
        await inj.at_async('send', 'pre')
        billed = HEAVY if (inj.active and inj.heavy) else LIGHT
        inj.billed.append(billed)
        await inj.at_async('send', 'post')
        if await inj.at_async('ans', 'start') == 'nousage':
            raw = answer_without_usage(request)
        else:
            raw = server_search_answer(request, billed=billed).content
        return httpx.Response(200, request=request, headers={'content-type': 'text/event-stream'},
                              stream=Body(raw, inj))
    return send


def model_provider(c, wid, inj: Inject):
    """`ai.complete` for the engine's own model calls (metered.call), with the send and answer seams: it bills a part
    of the reservation (light) or three times it (heavy, the mark's cells)."""
    from services.ai import errors
    from services.ai.types import Usage

    async def complete(request, key=None, progress=None, **_):
        inj.alive()
        try:
            if inj.match('send', 'pre') and inj.action == 'connect':
                await inj.at_async('send', 'pre')
            if inj.active:
                inj.reached = True
            await inj.at_async('send', 'pre')
            if progress is not None:
                progress.sent = True                    # as the client marks it once the connection takes the body
            amount = float(c.execute("select amount_usd from kalmex_private.work_reservations where work_item_id = %s "
                                     "and state = 'open'", (wid,)).fetchone()[0])
            cost = round(amount * (3 if (inj.active and inj.heavy) else 0.4), 6)
            inj.billed.append(cost)
            await inj.at_async('send', 'post')
            nousage = await inj.at_async('ans', 'start') == 'nousage'
            await inj.at_async('ans', 'mid')
        except httpx.ConnectError:
            raise errors.NetworkError('the connection never opened', provider='anthropic') from None
        except httpx.ReadTimeout:
            raise errors.ProviderTimeoutError('no answer', provider='anthropic') from None
        except httpx.RemoteProtocolError:
            raise errors.StreamInterruptedError('the answer broke off', provider='anthropic') from None
        response = SimpleNamespace(cost_usd=None if nousage else cost, request_id='req_walk', text='Done.',
                                   tool_calls=(), message=None,
                                   usage=Usage(input_tokens=1000, output_tokens=100))
        await inj.at_async('ans', 'end')
        return response
    return complete


# ------------------------------------------------------------------ the two callers, as the engine makes them

def _setup(monkeypatch, c, t, inj: Inject):
    from services import ai, connections, web_search
    from services.ai import router
    from services.usage import ledger, meter

    async def availability(*_a, **_k):
        return _Avail()
    meter.install()
    monkeypatch.setattr(ledger, '_rpc', walk_rpc(c, inj))
    monkeypatch.setattr(router, 'availability', availability)
    monkeypatch.setattr(connections, 'connection', lambda *a, **k: 'sk-fake')
    monkeypatch.setattr(web_search, '_configuration', lambda ws: [('anthropic', 'sk-fake')])
    monkeypatch.setattr(meter, '_original_async', provider(inj))
    try:
        from services.brain import paid_call
        real = paid_call.new_id

        def new_id():
            inj.at('id', 'pre')
            got = real()
            inj.at('id', 'post')
            return got
        monkeypatch.setattr(paid_call, 'new_id', new_id)
    except ImportError:                     # before fix round 5 there is no protocol module (and no id seam)
        pass
    return ai


def answer(c, t, wid, lease, kind='result') -> float:
    with c.transaction():
        call(c, 'kalmex_work_answer', t['ws'], wid, lease, {'kind': kind, 'text': 'Done.'})
    return float(c.execute('select a.cost_usd from public.kalmex_request_answers a join public.kalmex_work_items w '
                           'on w.request_id = a.request_id where w.id = %s', (wid,)).fetchone()[0])


def ledger_open(c, rid) -> int:
    return c.execute("select count(*) from public.kalmex_usage_ledger where build = %s and status = 'reserved'",
                     (f'turn:{rid}',)).fetchone()[0]


def rows_of(c, ids) -> list[dict]:
    """The reservations of these ids with their ledger rows' cost."""
    return [dict(zip(('id', 'settled_usd', 'amount_usd', 'row_cost'), x)) for x in c.execute(
        'select z.id, z.settled_usd, z.amount_usd, g.cost_usd from kalmex_private.work_reservations z '
        'left join public.kalmex_usage_ledger g on g.id = z.ledger_id where z.id = any(%s)', (list(ids),)).fetchall()]


# ------------------------------------------------------------------ (a) check 5's r4 and r5


def _finished_normally(c, t, wid, rid, lease, never_sent: set) -> None:
    receipt = answer(c, t, wid, lease)
    led = work_ledger(c, rid)
    assert float(row(c, wid)['spent_usd']) == pytest.approx(led, abs=1e-6) and receipt == pytest.approx(led, abs=1e-6)
    assert [r for r in money(c, wid) if r['state'] == 'open'] == [] and ledger_open(c, rid) == 0
    cell = rows_of(c, never_sent)
    assert cell and all(float(r['settled_usd'] or 0) == 0 and float(r['row_cost'] or 0) == 0 for r in cell), cell


# ------------------------------------------------------------------ (b) the walk

STEPS = ('make id', 'work reserve', 'ledger reserve', 'send', 'provider answer', 'ledger settle', 'work settle', 'mark')
MODES = ('fails', 'cancelled before', 'cancelled during', 'answer lost', 'engine dies after')
# (step, mode) -> (seam, when, action); None: not a state (FIX2-DESIGN, the walk)
PLAN = {
    ('make id', 'fails'): ('id', 'pre', 'raise'),
    ('make id', 'cancelled before'): ('start', None, 'cancel'),
    ('make id', 'cancelled during'): None,
    ('make id', 'answer lost'): None,
    ('make id', 'engine dies after'): ('id', 'post', 'kill'),
    ('work reserve', 'fails'): ('wres', 'pre', 'raise'),
    ('work reserve', 'cancelled before'): ('id', 'post', 'cancel'),
    ('work reserve', 'cancelled during'): ('wres', 'pre', 'cancel'),
    ('work reserve', 'answer lost'): ('wres', 'post', 'raise'),
    ('work reserve', 'engine dies after'): ('wres', 'post', 'kill'),
    ('ledger reserve', 'fails'): ('lres', 'pre', 'raise'),
    ('ledger reserve', 'cancelled before'): ('wres', 'post', 'cancel'),
    ('ledger reserve', 'cancelled during'): ('lres', 'pre', 'cancel'),
    ('ledger reserve', 'answer lost'): ('lres', 'post', 'raise'),
    ('ledger reserve', 'engine dies after'): ('lres', 'post', 'kill'),
    ('send', 'fails'): ('send', 'pre', 'connect'),
    ('send', 'cancelled before'): ('lres', 'post', 'cancel'),
    ('send', 'cancelled during'): ('send', 'pre', 'cancel'),
    ('send', 'answer lost'): ('send', 'post', 'readtimeout'),
    ('send', 'engine dies after'): ('send', 'post', 'kill'),
    ('provider answer', 'fails'): ('ans', 'start', 'nousage'),
    ('provider answer', 'cancelled before'): ('send', 'post', 'cancel'),
    ('provider answer', 'cancelled during'): ('ans', 'mid', 'cancel'),
    ('provider answer', 'answer lost'): ('ans', 'mid', 'cut'),
    ('provider answer', 'engine dies after'): ('lset', 'pre', 'kill'),
    ('ledger settle', 'fails'): ('lset', 'pre', 'raise'),
    ('ledger settle', 'cancelled before'): ('ans', 'end', 'cancel_soft'),
    ('ledger settle', 'cancelled during'): ('lset', 'pre', 'cancel'),
    ('ledger settle', 'answer lost'): ('lset', 'post', 'raise'),
    ('ledger settle', 'engine dies after'): ('lset', 'post', 'kill'),
    ('work settle', 'fails'): ('wset', 'pre', 'raise'),
    ('work settle', 'cancelled before'): ('lset', 'post', 'cancel'),
    ('work settle', 'cancelled during'): ('wset', 'pre', 'cancel'),
    ('work settle', 'answer lost'): ('wset', 'post', 'raise'),
    ('work settle', 'engine dies after'): ('wset', 'post', 'kill'),
    ('mark', 'fails'): ('wset', 'post', 'unmark'),
    ('mark', 'cancelled before'): ('lset', 'post', 'cancel'),
    ('mark', 'cancelled during'): ('wset', 'pre', 'cancel'),
    ('mark', 'answer lost'): ('wset', 'post', 'raise'),
    ('mark', 'engine dies after'): ('wset', 'post', 'kill'),
}
CELLS = [(caller, step, mode) for caller in ('tool', 'doing') for step in STEPS for mode in MODES
         if PLAN[(step, mode)] is not None]
# a call that may not have been sent but is charged at its reservation, by design (FIX2-DESIGN, the walk): no process
# is left to say whether it went out; and a model call whose adapter failed counts as asked
CHARGED_UNSENT = {('tool', 'ledger reserve', 'engine dies after'), ('doing', 'ledger reserve', 'engine dies after'),
                  # CONTRACT 18.35 and 18.57 R1: the work reserve and the ledger reserve are one open step, so "work
                  # reserve x dies after" is "ledger reserve x dies after"
                  ('tool', 'work reserve', 'engine dies after'), ('doing', 'work reserve', 'engine dies after')}
# a dead engine's call whose row was already closed (B5 P5, CONTRACT 18.13 item 6, replacing the larger-of rule of 18.9
# item 3): the take counts the row, below or above its reservation, so spent = ledger here too, and the cell's
# reservation is settled at its row
AT_THE_ROW = {('tool', 'ledger settle', 'engine dies after'), ('doing', 'ledger settle', 'engine dies after')}


def test_the_walk_counts_every_cell():
    assert len(STEPS) * len(MODES) == 40 and len(CELLS) == 2 * 38


# ------------------------------------------------------------------ (c) M5: spent of a settled reservation from its row

def test_spent_of_a_settled_reservation_is_read_from_its_closed_ledger_row(team):
    """A row expired at its input estimate, the reserve closed its reservation at that figure; later the measured bill
    arrives, above the record but inside the reservation (no fault). The ledger's spent is the row, so the next grant
    is priced on it: a call that fits only on the stale record is refused."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_with(c, t, inputs())
        set_budget(c, wid, 5)
        lid = str(uuid.uuid4())
        held = reserve(c, t, wid, lease, {**CALL, 'ledger_id': lid})
        amount = float(held['amount_usd'])
        c.execute("insert into public.kalmex_usage_ledger (id, user_id, provider, feature, build, specialist, status, "
                  "estimate_usd, input_estimate_usd, expires_at) values (%s, %s, 'anthropic', 'work.do', %s, 'work', "
                  "'reserved', %s, 0.001, now() - interval '1 minute')", (lid, t['ws'], f'turn:{rid}', amount))
        c.execute('select public.expire_kalmex_usage(500)')
        nxt = reserve(c, t, wid, lease, CALL)                 # closes the first at the expired figure (0.001)
        with c.transaction():
            call(c, 'kalmex_work_settle', t['ws'], wid, lease, nxt['reservation_id'], None)
        measured = round(amount * 0.9, 6)                     # above the record, inside the reservation
        c.execute("select kalmex_private.settle_kalmex_usage(%s::uuid, %s::uuid, %s::numeric, 'measured')",
                  (t['ws'], lid, measured))
        spent, open_, over_ = c.execute('select spent, open, over from kalmex_private.work_ledger_state(%s)',
                                        (wid,)).fetchone()
        assert not over_ and open_ == 0
        assert float(spent) == pytest.approx(work_ledger(c, rid), abs=1e-6) and float(spent) >= measured
        # the next grant is priced on the ledger: a budget between (stale record + need) and (ledger + need) refuses it
        p = inputs()
        h = CALL['input_tokens'] - p['tokens']['prefix']
        need = float(c.execute(
            'select kalmex_private.work_call_amount(%s::jsonb, %s::jsonb) + kalmex_private.work_closing(%s::jsonb, '
            "%s + (%s::jsonb -> 'tokens' ->> 'max_added_per_call')::numeric)",
            (json.dumps(p), json.dumps(CALL), json.dumps(p), h, json.dumps(p))).fetchone()[0])
        stale = float(c.execute("select coalesce(sum(settled_usd), 0) from kalmex_private.work_reservations "
                                "where work_item_id = %s", (wid,)).fetchone()[0])
        assert stale < float(spent) - 0.01, (stale, spent)
        set_budget(c, wid, round((stale + float(spent)) / 2 + need, 6))
        got = refused(c, 'kalmex_work_reserve', t['ws'], wid, lease, CALL)
        assert got[1] == 'approval', (got, spent, stale, need)


# ------------------------------------------------------------------ (d) a write that lands after its release

def test_a_ledger_reserve_that_lands_after_its_release_writes_nothing(team):
    """Check 5 case d: the release ran first (the ledger reserve's answer was lost while it was still in flight); the
    reserve lands after it. The release left a closed row at 0 under the call id, so the late reserve is a replay and
    writes nothing: nothing stays open, the next call is granted."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_with(c, t, inputs())
        lid = str(uuid.uuid4())
        held = reserve(c, t, wid, lease, {**CALL, 'ledger_id': lid})
        with c.transaction():
            got = call(c, 'kalmex_work_settle', t['ws'], wid, lease, lid, None)          # released by the call id
        assert float(got['cost_usd']) == 0
        late = _ledger_rpc(c)('reserve_kalmex_usage', {
            'p_user': t['ws'], 'p_id': lid, 'p_provider': 'anthropic', 'p_model': 'claude-opus-5-5',
            'p_feature': 'work.do', 'p_specialist': 'work', 'p_build': f'turn:{rid}', 'p_optional': True,
            'p_estimate': str(held['amount_usd']), 'p_input_estimate': '0', 'p_default_cap': '150'})
        assert late['outcome'] == 'replay'
        assert ledger_open(c, rid) == 0 and [r['state'] for r in money(c, wid)] == ['settled']
        assert reserve(c, t, wid, lease, CALL)['amount_usd'] is not None
        assert work_ledger(c, rid) == 0


def test_a_work_reserve_that_lands_after_its_release_is_the_closed_reservation(team):
    """The release ran before the work reserve landed (its answer lost, still in flight): the release wrote a closed
    reservation at 0 under the call id, so the late reserve answers it (replay, closed) and grants nothing; the next
    call is granted. A release asked again answers the first result."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_with(c, t, inputs())
        lid = str(uuid.uuid4())
        with c.transaction():
            first = call(c, 'kalmex_work_settle', t['ws'], wid, lease, lid, None)
        late = reserve(c, t, wid, lease, {**CALL, 'ledger_id': lid})
        assert late['replay'] is True and late['state'] == 'settled'
        with c.transaction():
            again = call(c, 'kalmex_work_settle', t['ws'], wid, lease, lid, None)
        assert again['replay'] is True and float(again['cost_usd']) == float(first['cost_usd']) == 0
        assert [r['state'] for r in money(c, wid)] == ['settled'] and ledger_open(c, rid) == 0
        assert reserve(c, t, wid, lease, CALL)['amount_usd'] is not None


def test_a_reserve_asked_again_with_its_call_id_returns_the_same_reservation_never_open(team):
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_with(c, t, inputs())
        lid = str(uuid.uuid4())
        a = reserve(c, t, wid, lease, {**CALL, 'ledger_id': lid})
        b = reserve(c, t, wid, lease, {**CALL, 'ledger_id': lid})
        assert b['reservation_id'] == a['reservation_id'] and b['replay'] is True and b['state'] == 'open'
        assert refused(c, 'kalmex_work_reserve', t['ws'], wid, lease, CALL)[1] == 'open'    # another call id: open
        assert len(money(c, wid)) == 1
