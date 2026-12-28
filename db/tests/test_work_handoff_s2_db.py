"""S2 checkpoint fences. The database must hold with no engine in the test."""
from __future__ import annotations

from uuid import uuid4

import psycopg
import pytest

from db.tests.test_b4_fix1_db import lapse, quick_running
from db.tests.test_request_record import as_person, call, db, team  # noqa: F401
from db.tests.test_work_life_s1_db import stop

SAVE = 'kalmex_work_checkpoint_save'


def test_checkpoint_cannot_change_after_stop(team):
    with db(team['s']) as conn:
        wid, rid, lease = quick_running(conn, team)
        initial = {'offered': ['web_search'], 'links': []}
        call(conn, SAVE, team['ws'], wid, lease, initial)
        stop(conn, team, wid)
        with pytest.raises(psycopg.Error) as caught:
            call(conn, SAVE, team['ws'], wid, lease, {'offered': ['browse_page']})
        assert caught.value.diag.message_hint == 'stopped'
        actual = conn.execute('select checkpoint from public.kalmex_work_items where id = %s', (wid,)).fetchone()[0]
        assert actual == initial


def test_checkpoint_cannot_change_with_expired_lease(team):
    with db(team['s']) as conn:
        wid, rid, lease = quick_running(conn, team)
        lapse(conn, wid)
        with pytest.raises(psycopg.Error) as caught:
            call(conn, SAVE, team['ws'], wid, lease, {})
        assert caught.value.diag.message_hint == 'lease'


def test_checkpoint_returned_only_to_current_engine(team):
    with db(team['s']) as conn:
        wid, rid, lease = quick_running(conn, team)
        with pytest.raises(psycopg.Error):
            with as_person(conn, team['owner'], team['ws']):
                call(conn, SAVE, team['ws'], wid, uuid4(), {})
        with as_person(conn, team['owner'], team['ws']):
            call(conn, SAVE, team['ws'], wid, lease, {'offered': []})
        with pytest.raises(psycopg.Error) as caught:
            with as_person(conn, team['member'], team['ws']):
                call(conn, SAVE, team['ws'], wid, lease, {})
        assert caught.value.sqlstate == '42501'


@pytest.mark.needs_source('supabase/migrations/20261127180000_work_checkpoint_save.sql')
def test_checkpoint_guard_matches_generator(team):
    from db.tools import function_guards
    part = function_guards.part_numbered(39)
    assert function_guards.build(team['s'].stack.dsn(), part) == part.out.read_text(encoding='utf-8')


@pytest.mark.needs_source('supabase/migrations/20261127180000_work_checkpoint_save.sql')
def test_checkpoint_migrations_leave_the_live_schema_intact(new_db):
    from db import migrate
    from db.tools.function_guards import part_numbered
    from tools.release import migration_guard

    _, dsn = new_db
    part = part_numbered(39)
    migrate.apply_release(dsn, shim=True, log=lambda *_: None, until='20261127120100')
    source = part.out.with_name('20261127180000_work_checkpoint_save.sql')
    sql = source.read_text(encoding='utf-8') + '\n' + part.out.read_text(encoding='utf-8')
    with psycopg.connect(dsn, autocommit=True) as conn:
        failed, problems = migration_guard.apply_and_compare(conn, sql)
    assert not failed and not problems, problems
