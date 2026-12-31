"""A step of a long work holds only the acts its approved plan names: any other is refused by the database."""
from __future__ import annotations

import psycopg
import pytest

from db.tests import earlier_work
from db.tests.test_planner_db import inputs, long_item, take
from db.tests.test_request_record import call, db, team  # noqa: F401

ACT = 'delete_email'


def long_running_with_one_act(c, t):
    """A long item whose approved plan names one act, claimed by a worker: (wid, lease)."""
    c.execute('insert into public.kalmex_work_settings (user_id, plan_ask_usd) values (%s, 0) '
              'on conflict (user_id) do update set plan_ask_usd = 0', (t['ws'],))
    wid, _ = long_item(c, t['owner'], t['ws'], t['owner_chat'])
    planner = take(c, t['ws'], 'work', wid, 'planner')['token']
    call(c, 'kalmex_work_update', t['ws'], wid, planner, {'state': 'planning'})
    got = call(c, 'kalmex_work_plan_propose', t['ws'], wid, planner, {'kind': 'plan', 'plan': {
        'title': 'Old supplier mail', 'tools': [ACT], 'steps': [
            {'n': 1, 'title': 'Read the menu and the price list', 'tools': [], 'counts': {'rounds': 2, 'pages': 1}},
            {'n': 2, 'title': 'Delete the old supplier mail', 'tools': [ACT], 'counts': {'rounds': 1}}]},
        'estimate_inputs': inputs()})
    earlier_work.approve(c, t['ws'], got['plan_id'])
    lease = take(c, t['ws'], 'work', wid, 'worker')['token']
    call(c, 'kalmex_work_update', t['ws'], wid, lease, {'state': 'running', 'heartbeat': True})
    return wid, lease


def test_a_step_act_the_plan_does_not_name_is_refused(team):
    with db(team['s']) as conn:
        wid, lease = long_running_with_one_act(conn, team)
        for tools in (['create_task'], [ACT, 'create_task']):
            with pytest.raises(psycopg.Error) as caught:
                with conn.transaction():
                    call(conn, 'kalmex_work_update', team['ws'], wid, lease,
                         {'step': {'n': 2, 'title': 'Delete the old supplier mail', 'state': 'running', 'tools': tools}})
            assert caught.value.sqlstate == '42501'
