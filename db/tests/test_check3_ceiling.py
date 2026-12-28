"""MONEY-GATE-ESTIMATE check 3 (independent): the card ceiling is the approval the gate enforces, on the plan card and
on every Continue card, after a second Continue too; a person's own token cannot change it.

In db/tests/ since MONEY-GATE-AFTER-LANDING (moved from the check folder beside CHECK3.md, unchanged otherwise).
"""
from __future__ import annotations

import math

import psycopg
import pytest

from db.tests.planner_fakes import EVENT_WHOLE
from db.tests.test_b4_planner_db import inputs, long_item, take  # noqa: F401
from db.tests.test_request_record import as_person, call, db, team  # noqa: F401
from db.tests.test_b4_fix2_db import running_with
from db.tests.old_work import work_prices

ODD = 0.0000137        # settled below the hold by an odd amount, so the spent before never lands on a cent


def _events(c, rid, kind):
    return [r[0] for r in c.execute(f'select {EVENT_WHOLE} from public.kalmex_request_events e where request_id = %s and type = %s '
                                    'order by seq', (rid, kind)).fetchall()]


def _cents_up(v: float) -> float:
    return math.ceil(round(v * 100, 6)) / 100


@pytest.mark.parametrize('statement', [
    "update public.kalmex_work_plans set plan = plan || '{\"ceiling_usd\": 0.01}'::jsonb where work_item_id = %s",
    "update public.kalmex_work_items set plan = plan || '{\"ceiling_usd\": 0.01}'::jsonb, budget_usd = 99 where id = %s",
    "update public.kalmex_request_events set data = data || '{\"x\": 1}'::jsonb "
    "where request_id = (select request_id from public.kalmex_work_items where id = %s)",
    "insert into public.kalmex_work_plans (user_id, work_item_id, request_id, conversation_id, version, kind, plan, "
    "counts, estimate_inputs, cost_low_usd, cost_high_usd) select user_id, id, request_id, conversation_id, 99, 'plan', "
    "'{\"ceiling_usd\": 0.01}'::jsonb, '[]'::jsonb, '{}'::jsonb, 0.01, 0.01 from public.kalmex_work_items where id = %s",
])
def test_a_persons_token_cannot_change_a_ceiling_or_an_approval(team, statement):
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_with(c, t, work_prices('claude-sonnet-5-5'), measured=True)
        before = c.execute('select plan, budget_usd from public.kalmex_work_items where id = %s', (wid,)).fetchone()
        plans = c.execute('select plan from public.kalmex_work_plans where work_item_id = %s order by version',
                          (wid,)).fetchall()
        changed = 0
        try:
            with as_person(c, t['owner'], t['ws']):
                cur = c.execute(statement, (wid,))
                changed = cur.rowcount
        except psycopg.errors.InsufficientPrivilege:
            changed = 0
        assert changed in (0, -1)
        assert c.execute('select plan, budget_usd from public.kalmex_work_items where id = %s', (wid,)).fetchone() == before
        assert c.execute('select plan from public.kalmex_work_plans where work_item_id = %s order by version',
                         (wid,)).fetchall() == plans
