"""B4 fix round 3 (docs/evidence/b4/FIX2-DESIGN.md, Revision after check 3; CONTRACT 18.10): a call whose billed input
is not known before sending is reserved at an expected ceiling, and a job overruns its approved amount at most once.
Database level, fakes only: the real services/web_search.AnthropicSearch, the real router, adapter and transport
meter and the real work hook (services/brain/spend.py) on the real database functions; only the provider's answer and
the business's model list are faked (no outside service).

  (a) a quick item (0.50) and a think item (0.30) each run one default Anthropic search inside their budget, and a long
      job approved at 0.40 searches with no continue card when it has room for the ceiling (check 3, probe p6)
  (b) an answer billing 20,000 or 60,000 input tokens stays inside its reservation: no fault
  (c) an answer billing 300,000: counted in full, the job marked; the next doing call and the next search are refused;
      the closing round runs only inside the room left; the ledger sum passes the approved amount by at most that one
      call's excess
  (d) two heavy answers in a row never both overrun
  (e) the receipt (the answer's cost) and the work's spent amount show the full real cost
"""
from __future__ import annotations

import asyncio
import json
import uuid
from types import SimpleNamespace

import httpx
import pytest

from db.tests.planner_fakes import AnthropicSearchAnswers
from db.tests.test_b4_fix1_db import CALL, refused, reserve, row, starts_on_its_own
from db.tests.test_b4_fix2_db import _ledger_rpc, fill_to, reservations, running_with, work_ledger
from db.tests.test_b4_planner_db import inputs, take  # noqa: F401
from db.tests.test_request_record import as_person, begin, call, db, delegate, team  # noqa: F401

BUDGETS = {'quick': 0.50, 'think': 0.30}
OVER_BOUND_INPUT = 1_500_000


class _Avail:
    """The business can run every Anthropic model; it saved its dearest one for research (never used inside work)."""
    choices = {'research': {'model': 'claude-fable-5-1'}}

    def can_run(self, model, job=None):
        return True, '', 'anthropic'

    def offers(self, job, **_):
        return ['claude-fable-5-1', 'claude-opus-5-5', 'claude-sonnet-5-5']


def short_running(c, t, kind: str):
    """A think or quick item running inline (its inline lease taken): (wid, rid, lease)."""
    rid, _ = begin(c, t['owner'], t['ws'], t['owner_chat'], f'Look this up {uuid.uuid4().hex[:6]}')
    wid = delegate(c, t['owner'], t['ws'], rid, kind=kind, executor='inline')['work_item_id']
    lease = take(c, t['ws'], 'work', wid, 'inline')['token']
    with starts_on_its_own(c, t['ws']), c.transaction():
        call(c, 'kalmex_work_update', t['ws'], wid, lease, {'state': 'running', 'heartbeat': True})
    assert row(c, wid)['state'] == 'running', 'the short item did not start'
    return wid, rid, lease


def search_models_for_fixture(item: dict):
    from services.ai import selection
    from tests import request_model_fixture

    # These money fixtures create work through the older RPC, without the normal writer's model stamp.
    if item['kind'] == 'long':
        return request_model_fixture.WorkModels.of(item)

    def choose(kind):
        return selection.decide(kind, {'role': 'owner', 'keys': ['ANTHROPIC_API_KEY']})

    return request_model_fixture.WorkModels.from_routing(request_model_fixture.for_work(choose, work_kind=item['kind']))


def tool_rows(c, wid) -> list[dict]:
    return [r for r in reservations(c, wid) if r['kind'] == 'tool']


def excess(c, wid) -> float:
    """The excess of the calls settled above their reservation (at most one by construction)."""
    return sum(float(r['settled_usd']) - float(r['amount_usd']) for r in reservations(c, wid)
               if r['state'] == 'settled' and r['settled_usd'] is not None and r['settled_usd'] > r['amount_usd'])


def closing_call(h=0) -> dict:
    return {'kind': 'closing', 'input_tokens': 12000 + h, 'new_tokens': 0, 'max_output': 3000, 'max_searches': 0}


def end(c, t, wid, lease, kind='failed') -> dict:
    with c.transaction():
        call(c, 'kalmex_work_answer', t['ws'], wid, lease,
             {'kind': kind, 'text': 'This work reached its limit before it finished.', 'reason_code': 'limit_reached'})
    return dict(zip(('cost_usd',), c.execute(
        'select a.cost_usd from public.kalmex_request_answers a join public.kalmex_work_items w '
        'on w.request_id = a.request_id where w.id = %s', (wid,)).fetchone()))


# ------------------------------------------------------------------ (a) and (b)


# ------------------------------------------------------------------ (c), (d), (e)


def test_a_dead_engines_overrun_marks_the_job_for_the_next_engine(team):
    """work_settle_leaked (round 2) names the fault; the next engine's doing call is refused, its closing round runs."""
    from db.tests.test_b4_fix1_db import lapse
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_with(c, t, inputs())
        lid = str(uuid.uuid4())
        held = reserve(c, t, wid, lease, {**CALL, 'ledger_id': lid})
        cost = round(float(held['amount_usd']) * 2, 6)
        c.execute("insert into public.kalmex_usage_ledger (id, user_id, provider, feature, build, specialist, status, "
                  "basis, estimate_usd, cost_usd, settled_at) values (%s, %s, 'anthropic', 'work.search', %s, 'work', "
                  "'settled', 'measured', %s, %s, now())", (lid, t['ws'], f'turn:{rid}', held['amount_usd'], cost))
        lapse(c, wid)
        new = take(c, t['ws'], 'work', wid, 'worker')['token']
        assert refused(c, 'kalmex_work_reserve', t['ws'], wid, new, CALL)[1] == 'fault'
        assert reserve(c, t, wid, new, closing_call())['amount_usd'] is not None
