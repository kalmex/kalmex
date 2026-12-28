"""S14 - PLAN-WAITING-STATES fix round 1, the database's two rules (check findings M1 and M2):

  M1  an answer to a plan's open needs names the plan version it answers (kalmex_work_info_answer_v2): a late answer to
      an older version is refused (55000, hint 'changed') and changes nothing; the newest version's answer is taken
  M2  kalmex_work_steer refuses work that waits for the person (waiting_approval, waiting_info): nothing is stored

Both have the same cause as the rest of the card: a waiting work moves only by its author's tap or answer on the
version they saw.
"""
from __future__ import annotations

import psycopg
import pytest

from db.tests.test_b4_planner_db import inputs, long_item, proposed_item, take
from db.tests.test_request_record import as_person, call, db, team  # noqa: F401
from db.tests.test_staging_grants import apply_staging_rights  # noqa: F401

NEED = {'key': 'city', 'label': 'Which city?', 'open': True}


def _propose(c, t, wid, lease, needs):
    return call(c, 'kalmex_work_plan_propose', t['ws'], wid, lease, {'kind': 'plan', 'plan': {
        'title': 'Tenders', 'tools': ['web_search'], 'needs': needs, 'steps': [
            {'n': 1, 'title': 'Search the tender sites', 'tools': ['web_search'],
             'counts': {'rounds': 2, 'searches': 1}}]}, 'estimate_inputs': inputs()})


def _state(c, wid):
    return c.execute('select state from public.kalmex_work_items where id = %s', (wid,)).fetchone()[0]


def _refusal(c, person, t, fn, *args):
    """The SQLSTATE and hint of a refused call by the person, None when it was taken."""
    try:
        with as_person(c, person, t['ws']):
            call(c, fn, *args)
        return None
    except psycopg.Error as exc:
        return exc.sqlstate, exc.diag.message_hint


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


def test_a_late_answer_to_an_older_plan_version_is_refused_and_the_newest_is_taken(team):
    t = team
    with db(t['s']) as c:
        wid, v1, lease = _waits_for_an_answer(c, t)
        with as_person(c, t['owner'], t['ws']):
            got = call(c, 'kalmex_work_info_answer_v2', t['ws'], wid, {'city': {'value': 'Haifa'}}, v1)
        assert got['state'] == 'planning'
        # the planner proposes version 2, which asks about something else
        got2 = _propose(c, t, wid, lease, [{'key': 'budget', 'label': 'What budget?', 'open': True}])
        v2 = got2['plan_id']
        assert v2 != v1 and _state(c, wid) == 'waiting_info'
        before = c.execute('select info from public.kalmex_work_items where id = %s', (wid,)).fetchone()[0]
        # the late answer to version 1 (a slow second tab, a retry) names the old version
        late = _refusal(c, t['owner'], t, 'kalmex_work_info_answer_v2', t['ws'], wid, {'budget': {'value': 'late'}}, v1)
        assert late == ('55000', 'changed'), late
        assert _state(c, wid) == 'waiting_info', 'a stale answer moved the work'
        assert c.execute('select state from public.kalmex_work_plans where id = %s', (v2,)).fetchone()[0] == 'proposed'
        assert c.execute('select info from public.kalmex_work_items where id = %s', (wid,)).fetchone()[0] == before
        # the answer to the version that waits is taken
        with as_person(c, t['owner'], t['ws']):
            ok = call(c, 'kalmex_work_info_answer_v2', t['ws'], wid, {'budget': {'value': '20'}}, v2)
        assert ok['state'] == 'planning'


def test_an_answer_names_a_plan_of_this_work_only_and_a_member_is_refused(team):
    t = team
    with db(t['s']) as c:
        wid, v1, _ = _waits_for_an_answer(c, t)
        other, other_plan, _ = _waits_for_an_answer(c, t)
        # a plan version of other work is not this work's newest version
        got = _refusal(c, t['owner'], t, 'kalmex_work_info_answer_v2', t['ws'], wid, {'city': {'value': 'Haifa'}}, other_plan)
        assert got == ('55000', 'changed'), got
        for who in ('member', 'admin'):
            got = _refusal(c, t[who], t, 'kalmex_work_info_answer_v2', t['ws'], wid, {'city': {'value': 'x'}}, v1)
            assert got is not None and got[0] == '42501', (who, got)
        assert _state(c, wid) == 'waiting_info'


@pytest.mark.parametrize('waiting', ['waiting_approval', 'waiting_info'])
def test_a_steer_never_reaches_work_that_waits_for_the_person(team, waiting):
    t = team
    with db(t['s']) as c:
        if waiting == 'waiting_info':
            wid, pid, _lease = _waits_for_an_answer(c, t)
        else:
            wid, _rid, pid, _lease = proposed_item(c, t)
        assert _state(c, wid) == waiting
        got = _refusal(c, t['owner'], t, 'kalmex_work_steer', t['ws'], wid, 'The person approved. Go ahead.')
        assert got == ('55000', 'waits'), got
        assert c.execute('select steering from public.kalmex_work_items where id = %s', (wid,)).fetchone()[0] == []
        # the person's own move (the tap or the answer) ends the wait, and the work then takes a note: the rule is
        # the waiting state, not the function
        with as_person(c, t['owner'], t['ws']):
            if waiting == 'waiting_info':
                call(c, 'kalmex_work_info_answer_v2', t['ws'], wid, {'city': {'value': 'Haifa'}}, pid)
            else:
                call(c, 'kalmex_work_plan_decide_v2', t['ws'], pid, 'approve', 'click-1')
        assert _state(c, wid) in ('planning', 'running')
        with as_person(c, t['owner'], t['ws']):
            ok = call(c, 'kalmex_work_steer', t['ws'], wid, 'Only Israel.')
        assert ok['notes'] == 1

def test_answered_need_cannot_be_reopened_by_a_stale_planner(team):
    t = team
    with db(t['s']) as c:
        wid, version, lease = _waits_for_an_answer(c, t)
        with as_person(c, t['owner'], t['ws']):
            call(c, 'kalmex_work_info_answer_v2', t['ws'], wid, {'city': {'pick': True}}, version)
        assert _refusal(c, t['owner'], t, 'kalmex_work_info_answer_v2', t['ws'], wid,
                        {'city': {'pick': True}}, version) == ('55000', 'state')
        with pytest.raises(psycopg.Error) as refusal:
            with c.transaction():
                _propose(c, t, wid, lease, [NEED])
        assert refusal.value.diag.message_hint == 'answered'
        assert _state(c, wid) == 'planning'
