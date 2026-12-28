"""S18 - LONG-WORK-STEP-READS (codex LONG-WORK-STEP-READS.md, design A): a long work's step records its acts in
`tools` (judged by the step check against the approved plan) and its reads in `reads` (recorded, never judged).

  done 1  test_a_long_work_with_one_act_begins_its_step_that_reads: the engine's own step write of a plan with one
          outward act and a step offered a page read and a document read (red on core-dev 9ad34d86: the step check
          refused the reads the engine listed in `tools`)
  done 2  test_a_step_act_the_plan_does_not_name_is_refused (the database); a read whose switch is off is refused when
          used (backend/tests/test_long_work_step_reads.py)
  done 3  the engine splits by the code's one catalogue (work_tools.split); the database keeps no list
"""
from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace

import psycopg
import pytest

from db.tests.test_b4_fix1_db import lapse
from db.tests.test_b4_planner_db import inputs, long_item, take
from db.tests.test_request_record import as_person, call, db, team  # noqa: F401
from db.tests.test_work_life_s1_db import stop

ACT = 'delete_email'
READS = ['browse_page', 'search_documents']


def long_running_with_one_act(c, t):
    """A long item whose approved plan names one act, claimed by a worker: (wid, lease, item row)."""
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
    with as_person(c, t['owner'], t['ws']):
        call(c, 'kalmex_work_plan_decide', t['ws'], got['plan_id'], 'approve', str(uuid.uuid4()))
    lease = take(c, t['ws'], 'work', wid, 'worker')['token']
    call(c, 'kalmex_work_update', t['ws'], wid, lease, {'state': 'running', 'heartbeat': True})
    cur = c.execute('select * from public.kalmex_work_items where id = %s', (wid,))
    return wid, lease, dict(zip([d.name for d in cur.description], cur.fetchone()))


def step(c, wid, n):
    return c.execute('select tools, reads from public.kalmex_work_steps where work_item_id = %s and n = %s',
                     (wid, n)).fetchone()


def reads(c, ws, wid, lease, n, names):
    return c.execute('select public.kalmex_work_step_reads(%s, %s, %s, %s, %s::text[])',
                     (ws, wid, lease, n, names)).fetchone()[0]


class Rpc:
    """The engine's database calls, run on this connection (the work client's two calls a step move makes)."""

    def __init__(self, c, ws):
        self.c, self.ws = c, ws

    def update(self, wid, lease, change):
        return call(self.c, 'kalmex_work_update', self.ws, wid, lease, change) or {}

    def step_reads(self, wid, lease, n, names):
        return reads(self.c, self.ws, wid, lease, n, names)


def test_a_step_act_the_plan_does_not_name_is_refused(team):
    with db(team['s']) as conn:
        wid, lease, _ = long_running_with_one_act(conn, team)
        for tools in (['create_task'], [ACT, 'create_task']):
            with pytest.raises(psycopg.Error) as caught:
                with conn.transaction():
                    call(conn, 'kalmex_work_update', team['ws'], wid, lease,
                         {'step': {'n': 2, 'title': 'Delete the old supplier mail', 'state': 'running', 'tools': tools}})
            assert caught.value.sqlstate == '42501'
        # the claim of an act the plan does not name is refused too (kalmex_work_action_claim_v2)
        with pytest.raises(psycopg.Error) as caught:
            with conn.transaction():
                call(conn, 'kalmex_work_action_claim_v2', team['ws'], wid, lease, 'create_task', 'ab' * 16)
        assert caught.value.sqlstate == '42501'


def test_the_reads_of_a_step_are_recorded_not_judged_and_fenced_by_the_lease_and_stop(team):
    with db(team['s']) as conn:
        wid, lease, _ = long_running_with_one_act(conn, team)
        # not judged: any tool name (the database keeps no catalogue; a read is checked when it is used)
        assert reads(conn, team['ws'], wid, lease, 1, ['web_search', 'web_search', 'browse_page'])['reads'] == [
            'browse_page', 'web_search']
        assert step(conn, wid, 1)[0] == []                        # the acts are untouched
        for bad in (['Browse Page'], ['x'], [''], ['a' * 70], [f't{i:02d}x' for i in range(65)]):
            with pytest.raises(psycopg.Error) as caught:
                with conn.transaction():
                    reads(conn, team['ws'], wid, lease, 1, bad)
            assert caught.value.sqlstate == '22023', bad
        with pytest.raises(psycopg.Error) as caught:
            with conn.transaction():
                reads(conn, team['ws'], wid, lease, 9, ['browse_page'])
        assert caught.value.sqlstate == '22023'
        with pytest.raises(psycopg.Error):
            with as_person(conn, team['owner'], team['ws']):
                reads(conn, team['ws'], wid, str(uuid.uuid4()), 1, ['browse_page'])
        with pytest.raises(psycopg.Error) as caught:
            with as_person(conn, team['member'], team['ws']):
                reads(conn, team['ws'], wid, lease, 1, ['browse_page'])
        assert caught.value.sqlstate == '42501'
        with as_person(conn, team['owner'], team['ws']):
            reads(conn, team['ws'], wid, lease, 1, ['browse_page'])  # the author's own engine, with its lease
        lapse(conn, wid)
        with pytest.raises(psycopg.Error) as caught:
            with conn.transaction():
                reads(conn, team['ws'], wid, lease, 1, ['search_documents'])
        assert caught.value.diag.message_hint == 'lease'


def test_the_reads_of_a_step_are_refused_after_stop(team):
    with db(team['s']) as conn:
        wid, lease, _ = long_running_with_one_act(conn, team)
        stop(conn, team, wid)
        with pytest.raises(psycopg.Error) as caught:
            with conn.transaction():
                reads(conn, team['ws'], wid, lease, 1, ['browse_page'])
        assert caught.value.diag.message_hint == 'stopped'
        assert step(conn, wid, 1)[1] == []


@pytest.mark.needs_source('supabase/migrations/20261128180000_work_step_reads.sql')
def test_the_step_reads_guard_matches_its_generator(team):
    from db.tools import function_guards
    part = function_guards.part_numbered(41)
    assert function_guards.build(team['s'].stack.dsn(), part) == part.out.read_text(encoding='utf-8')


@pytest.mark.needs_source('supabase/migrations/20261128180000_work_step_reads.sql')
def test_the_step_reads_migrations_leave_the_live_schema_intact(new_db):
    from db import migrate
    from db.tools.function_guards import part_numbered
    from tools.release import migration_guard

    _, dsn = new_db
    part = part_numbered(41)
    migrate.apply_release(dsn, shim=True, log=lambda *_: None, until='20261128170100')
    source = part.out.with_name('20261128180000_work_step_reads.sql')
    sql = source.read_text(encoding='utf-8') + '\n' + part.out.read_text(encoding='utf-8')
    with psycopg.connect(dsn, autocommit=True) as conn:
        failed, problems = migration_guard.apply_and_compare(conn, sql)
    assert not failed and not problems, problems
