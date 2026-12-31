"""A server-side search is reserved at what it can
bill, and the settle guard. Database level, fakes only: the real transport meter and the real work hook
(services/brain/spend.py) on the real database functions; only the provider's answer is faked (no outside service).

  - a search is reserved at its request and the results it may add, and settled below it
  - the settle guard: a row above its reservation is counted in full and named; a dead engine's reservation whose
    ledger row was settled is counted at the larger of the two
"""
from __future__ import annotations

import asyncio
import json
import math
import uuid

import httpx
import psycopg
import pytest

from db.tests import earlier_work
from db.tests.test_planner_db import inputs, long_item
from db.tests.test_request_record import call, db, team  # noqa: F401
from db.tests.test_work_rules_db import CALL, lapse, ledger_row, refused, reserve, row, sweep


# the models a work item resolves for its job and its searches with nothing set (Kalmex's rated picks;
# the routing data holds no model)
SEARCH_MODEL = 'claude-sonnet-5-5'


def routing_models() -> list[str]:
    """Kalmex's rated picks for jobs and search (the catalogue's one reader), read at collection."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
    from services.brain import estimate
    return [estimate.search_route()['model']]


def work_ledger(c, rid) -> float:
    return float(c.execute("select coalesce(sum(case when status = 'settled' then cost_usd else estimate_usd end), 0) "
                           "from public.kalmex_usage_ledger where build = %s and feature like 'work.%%'",
                           (f'turn:{rid}',)).fetchone()[0])


def reservations(c, wid) -> list[dict]:
    cur = c.execute('select kind, amount_usd, settled_usd, state, fault from kalmex_private.work_reservations '
                    'where work_item_id = %s order by created_at', (wid,))
    return [dict(zip([d.name for d in cur.description], r)) for r in cur.fetchall()]


def running_with(c, t, estimate_inputs: dict, *, measured=False):
    """A long item approved by its author with these price inputs and claimed by a worker: (wid, rid, lease)."""
    c.execute('insert into public.kalmex_work_settings (user_id, plan_ask_usd) values (%s, 0) '
              'on conflict (user_id) do update set plan_ask_usd = 0', (t['ws'],))
    wid, rid = long_item(c, t['owner'], t['ws'], t['owner_chat'])
    planner = earlier_work.hold(c, t['ws'], 'work', wid, 'planner')
    call(c, 'kalmex_work_update', t['ws'], wid, planner, {'state': 'planning'})
    proposal = {'kind': 'plan', 'plan': {'title': 'Tenders', 'tools': ['web_search'], 'steps': [
        {'n': 1, 'title': 'Search the tender sites', 'tools': ['web_search'], 'counts': {'rounds': 2, 'searches': 1}}]},
        'estimate_inputs': estimate_inputs}
    if measured:
        pid = call(c, 'kalmex_work_plan_propose_v2', t['ws'], wid, planner, proposal, rid)['plan_id']
    else:
        pid = call(c, 'kalmex_work_plan_propose', t['ws'], wid, planner, proposal)['plan_id']
    earlier_work.approve(c, t['ws'], pid)
    return wid, rid, earlier_work.hold(c, t['ws'], 'work', wid, 'worker')


def _ledger_rpc(c):
    """services/usage/ledger._rpc on the test database: the ledger's own functions, called as the server calls them."""
    def rpc(name, params):
        args = ', '.join(f'{k} => %s' for k in params)
        values = [json.dumps(v) if isinstance(v, (dict, list)) else v for v in params.values()]
        with c.transaction():
            return c.execute(f'select public.{name}({args})', values).fetchone()[0]
    return rpc


def search_body(model: str) -> dict:
    """The body services/web_search.AnthropicSearch sends inside work (the routing data's limits)."""
    from services import web_search
    from services.brain import estimate
    fixed = estimate.search_route()
    return {'model': model, 'max_tokens': fixed['max_output'],
            'messages': [{'role': 'user', 'content': web_search.ANTHROPIC_PROMPT.format(query='road works tenders')}],
            'tools': [{**web_search.ANTHROPIC_TOOL, 'max_uses': fixed['max_uses']}]}


def fill_to(c, t, wid, rid, lease, target: float) -> None:
    """Paid calls settled at their measured cost until spent reaches the target."""
    while float(row(c, wid)['spent_usd']) < target - 1e-6:
        held = reserve(c, t, wid, lease, {'kind': 'tool', 'input_tokens': 12000, 'api_searches': 1})
        cost = min(0.01, target - float(row(c, wid)['spent_usd']))
        lid = ledger_row(c, t['ws'], rid, round(cost, 6))
        with c.transaction():
            call(c, 'kalmex_work_settle', t['ws'], wid, lease, held['reservation_id'], lid)


def test_the_settle_guard_counts_a_row_above_its_reservation_in_full_and_names_it(team):
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_with(c, t, inputs())
        # a row within its reservation: no fault
        held = reserve(c, t, wid, lease)
        lid = ledger_row(c, t['ws'], rid, round(float(held['amount_usd']) / 2, 6))
        with c.transaction():
            got = call(c, 'kalmex_work_settle', t['ws'], wid, lease, held['reservation_id'], lid)
        assert got['fault'] is None
        # a row above its reservation: counted in full, named
        held = reserve(c, t, wid, lease)
        spent = float(row(c, wid)['spent_usd'])
        over = round(float(held['amount_usd']) * 3, 6)
        lid = ledger_row(c, t['ws'], rid, over)
        with c.transaction():
            got = call(c, 'kalmex_work_settle', t['ws'], wid, lease, held['reservation_id'], lid)
        assert got['fault'] == 'reservation_exceeded' and float(got['cost_usd']) == pytest.approx(over)
        w = row(c, wid)
        assert float(w['spent_usd']) == pytest.approx(spent + over) and float(w['reserved_usd']) == 0
        fault, settled = c.execute('select fault, settled_usd from kalmex_private.work_reservations where id = %s',
                                   (held['reservation_id'],)).fetchone()
        assert fault == 'reservation_exceeded' and float(settled) == pytest.approx(over)


@pytest.mark.parametrize('ratio', [4.0, 0.25])
def test_a_dead_engines_reservation_whose_row_was_settled_counts_its_row(team, ratio):
    """The engine died after its ledger row was settled and before the work
    settle; the sweep settles the reservation at that row, below or above the reservation (the ledger is
    the one truth, so spent is never kept above the ledger)."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_with(c, t, inputs())
        lid = str(uuid.uuid4())
        held = reserve(c, t, wid, lease, {**CALL, 'ledger_id': lid})
        amount = float(held['amount_usd'])
        cost = round(amount * ratio, 6)
        c.execute("insert into public.kalmex_usage_ledger (id, user_id, provider, feature, build, specialist, status, "
                  "basis, estimate_usd, cost_usd, settled_at) values (%s, %s, 'anthropic', 'work.search', %s, 'work', "
                  "'settled', 'measured', %s, %s, now())", (lid, t['ws'], f'turn:{rid}', amount, cost))
        spent = float(row(c, wid)['spent_usd'])
        lapse(c, wid)
        c.execute("update public.kalmex_jobs set status = 'working' where id = %s", (row(c, wid)['job_id'],))
        sweep(c, 1)
        w = row(c, wid)
        assert float(w['spent_usd']) == pytest.approx(spent + cost) and float(w['reserved_usd']) == 0
        fault, settled = c.execute('select fault, settled_usd from kalmex_private.work_reservations where id = %s',
                                   (held['reservation_id'],)).fetchone()
        assert float(settled) == pytest.approx(cost)
        assert fault == ('reservation_exceeded' if cost > amount else None)
        # the ledger row keeps what the provider billed
        assert float(c.execute('select cost_usd from public.kalmex_usage_ledger where id = %s', (lid,)).fetchone()[0]) \
            == pytest.approx(cost)


def test_an_unseen_call_is_priced_at_the_rates_it_states_or_at_the_doing_rate_of_its_version(team):
    """An approved version without search rates: a call that states no rates is priced at the doing rate, one that states
    them at its own."""
    from services.brain.spend import context_window
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_with(c, t, inputs())
        with c.transaction():
            c.execute("set local session_replication_role = replica")
            c.execute('update public.kalmex_work_items set budget_usd = 20 where id = %s', (wid,))
        window = context_window('claude-sonnet-5-5')
        payload = {'kind': 'tool', 'input_tokens': 12000, 'call_input_tokens': window, 'max_output': 1024,
                   'max_searches': 1, 'call_rates': {'in': 2e-6, 'out': 10e-6}, 'unseen': True}
        got = reserve(c, t, wid, lease, {k: v for k, v in payload.items() if k != 'call_rates'})
        assert float(got['amount_usd']) == pytest.approx(window * inputs()['rates']['in'] + 1024 * 20e-6 + 0.01)
        with c.transaction():
            call(c, 'kalmex_work_settle', t['ws'], wid, lease, got['reservation_id'], None)
        got = reserve(c, t, wid, lease, payload)
        assert float(got['amount_usd']) == pytest.approx(window * 2e-6 + 1024 * 10e-6 + 0.01)
        assert refused(c, reserve, c, t, wid, lease, {**payload, 'call_rates': {'in': 2e-6, 'out': 1.0}}) \
            == ('InvalidParameterValue', None)
