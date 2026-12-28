"""S10.33 fourth run: the fixed money amount of short work follows the model's price (migration 20261215240100), and the
planning floor is what estimate.json says (migration 20261215240000). The real database functions, no model, no network.

kalmex_request_outcome_v4 keeps the budget a delegate asks for between the fixed amount of its kind (think 0.30, quick
0.50) and 2.5 times it, cuts above and below, and ignores it for long work."""
from __future__ import annotations

import json
import sys
import uuid
from pathlib import Path

import pytest

from db.tests.test_request_record import as_person, call, db
from db.tests.test_work_models_db import begun, item_of, team, work_routing  # noqa: F401

BACKEND = Path(__file__).resolve().parents[2] / 'backend'
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


def _delegate(c, t, kind, budget):
    cid, rid, lease = begun(c, t)
    work = {'kind': kind, 'executor': 'inline', 'title': 'Prices', 'brief': 'raise prices?'}
    if budget is not None:
        work['budget_usd'] = budget
    with as_person(c, t['member'], t['ws']):
        call(c, 'kalmex_request_outcome_v4', t['ws'], rid, {
            'outcome': 'delegate', 'ack': 'I will think about it.', 'routing': work_routing(), 'work': work}, lease, None)
    return float(item_of(c, rid)['budget_usd'])


@pytest.mark.parametrize('kind,asked,expected', [
    ('think', None, 0.30), ('think', 0.10, 0.30), ('think', 0.30, 0.30), ('think', 0.60, 0.60), ('think', 0.75, 0.75),
    ('think', 1.00, 0.75), ('think', 40, 0.75),
    ('quick', None, 0.50), ('quick', 0.20, 0.50), ('quick', 1.00, 1.00), ('quick', 1.25, 1.25), ('quick', 2.00, 1.25),
])
def test_short_work_keeps_a_budget_between_the_fixed_amount_and_two_and_a_half_times_it(team, kind, asked, expected):
    with db(team['s']) as c:
        assert _delegate(c, team, kind, asked) == pytest.approx(expected)


def test_long_work_ignores_the_budget_the_caller_asks_for(team):
    with db(team['s']) as c:
        plain = _delegate(c, team, 'long', None)
        assert _delegate(c, team, 'long', 40) == pytest.approx(plain) and plain != 40


def test_the_planning_floor_equals_estimate_json(team):
    from services.brain import estimate
    with db(team['s']) as c:
        floor = float(c.execute('select planning_allowance_usd from kalmex_private.work_estimate_floor').fetchone()[0])
    assert floor == pytest.approx(estimate.data()['planning_allowance_usd'])
