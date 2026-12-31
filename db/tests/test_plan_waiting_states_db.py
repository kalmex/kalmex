"""An answered need of a plan stays answered: the database refuses a planner's later version that asks it again."""
from __future__ import annotations

import psycopg
import pytest

from db.tests.test_planner_db import inputs, long_item, take
from db.tests.test_request_record import call, db, team  # noqa: F401

NEED = {'key': 'city', 'label': 'Which city?', 'open': True}


def _propose(c, t, wid, lease, needs):
    return call(c, 'kalmex_work_plan_propose', t['ws'], wid, lease, {'kind': 'plan', 'plan': {
        'title': 'Tenders', 'tools': ['web_search'], 'needs': needs, 'steps': [
            {'n': 1, 'title': 'Search the tender sites', 'tools': ['web_search'],
             'counts': {'rounds': 2, 'searches': 1}}]}, 'estimate_inputs': inputs()})


def _state(c, wid):
    return c.execute('select state from public.kalmex_work_items where id = %s', (wid,)).fetchone()[0]


def _waits_for_an_answer(c, t):
    """A long work whose first version has an open need: it waits for the author's answer (waiting_info)."""
    c.execute('insert into public.kalmex_work_settings (user_id, plan_ask_usd) values (%s, 0) '
              'on conflict (user_id) do update set plan_ask_usd = 0', (t['ws'],))
    wid, _rid = long_item(c, t['owner'], t['ws'], t['owner_chat'])
    lease = take(c, t['ws'], 'work', wid, 'planner')['token']
    call(c, 'kalmex_work_update', t['ws'], wid, lease, {'state': 'planning'})
    got = _propose(c, t, wid, lease, [NEED])
    assert _state(c, wid) == 'waiting_info', got
    return wid, got['plan_id'], lease


def test_answered_need_cannot_be_reopened_by_a_stale_planner(team):
    t = team
    with db(t['s']) as c:
        wid, version, lease = _waits_for_an_answer(c, t)
        with c.transaction():                      # the author's answer as an earlier version kept it: planning goes on
            c.execute("update public.kalmex_work_items set state = 'planning', info = coalesce(info, '{}'::jsonb) "
                      """|| '{"answers": {"city": {"pick": true}}}' where id = %s""", (wid,))
            c.execute("update public.kalmex_work_plans set state = 'superseded' where id = %s", (version,))
        with pytest.raises(psycopg.Error) as refusal:
            with c.transaction():
                _propose(c, t, wid, lease, [NEED])
        assert refusal.value.diag.message_hint == 'answered'
        assert _state(c, wid) == 'planning'
