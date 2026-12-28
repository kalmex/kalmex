"""B4, the planner: the units that need no database (docs/evidence/b4/DESIGN.md 5, 9.4; the journeys are
db/tests/test_b4_planner_acceptance.py). Offline: no model, no network."""
from __future__ import annotations

from tests.work_items import WORK_MODELS  # noqa: E402,F401


from services.brain import estimate


def test_only_the_search_model_is_fixed_for_work():
    assert not hasattr(estimate, 'route') and not hasattr(estimate, 'routing')
    assert set(estimate.table()['work']) == {'card_check'}
    assert estimate.search_route()['model'] == 'claude-haiku-5-5'


def _plan(n_steps=2, tools=('web_search',), **step):
    return {'title': 'Tenders', 'tools': list(tools),
            'steps': [{'n': i, 'title': f'Search part {i}', 'tools': list(tools),
                       'counts': {'rounds': 2, 'searches': 1, **step}} for i in range(1, n_steps + 1)]}


def _events(author='p1', state='waiting_approval'):
    card = {'plan_id': 'v1', 'work_item_id': 'w1', 'version': 1, 'state': 'proposed', 'author_id': author}
    return [{'type': 'plan.proposed', 'request_id': 'r1', 'data': card},
            {'type': 'work.state', 'request_id': 'r1', 'data': {'work_item_id': 'w1', 'state': state}}]


def test_the_meter_leaves_a_call_metered_by_its_caller():
    from services.usage import meter
    assert meter._caller_meters.get() is False
    with meter.caller_meters():
        assert meter._caller_meters.get() is True
    assert meter._caller_meters.get() is False
