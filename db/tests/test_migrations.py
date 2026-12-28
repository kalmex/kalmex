"""Go / no-go tests 1 (database part) and 5 for the schema baseline.

1. a fresh, empty database takes every migration in order with 0 errors
5. a second run applies no new files; a run stopped halfway (crash inside a file, or the process
   killed) completes on rerun with no manual step; a full rebuild takes under 5 minutes
"""
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import psycopg
import pytest

from db import migrate
from db.inventory import inventory

ROOT = Path(__file__).resolve().parents[2]
OLD_NAME = bytes.fromhex('61706578').decode()   # the old product name, spelled out only here


def quiet(*_):
    pass


def recorded(dsn) -> int:
    with psycopg.connect(dsn) as c:
        return c.execute('select count(*) from supabase_migrations.schema_migrations').fetchone()[0]


@pytest.fixture(scope='module')
def reference(cluster):
    """The inventory of one clean build, to compare every other build against."""
    name = 'kalmex_reference'
    cluster.create_db(name)
    migrate.apply_release(cluster.dsn(name), shim=True, log=quiet, file_by_file=True)
    inv = inventory(cluster.dsn(name))
    cluster.drop_db(name)
    return inv


def run_cli(dsn, *extra, wait=True):
    cmd = [sys.executable, '-m', 'db.migrate', '--dsn', dsn, '--shim', '--quiet', *extra]
    if wait:
        return subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=600)
    return subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def test_migration_files_are_ordered_and_clean():
    files = migrate.list_migrations()
    start = migrate.read_baseline()
    kept = [name for name in start.files if name[:14] > start.upgrade_from]     # what an upgrade needs is in every copy
    assert kept and {m.path.name for m in files} >= set(kept)
    if (ROOT / 'supabase/migrations/20261023000300_workspace_function_guards.sql').exists():
        assert len(files) >= 90                 # with the oldest files, all of them
    versions = [m.version for m in files]
    assert versions == sorted(versions) and len(set(versions)) == len(versions)
    for m in files:
        text = m.sql
        assert '\u2014' not in text and '\u2013' not in text, f'long dash in {m.path.name}'
        assert OLD_NAME not in text.lower() and OLD_NAME not in m.path.name.lower(), m.path.name
        assert not re.search(r'(?im)^\s*(begin|commit)\s*;\s*$', text), f'top-level transaction line in {m.path.name}'
        assert text.lstrip().startswith('--'), f'{m.path.name} has no provenance header'


@pytest.mark.needs_source('supabase/migrations/20261023000300_workspace_function_guards.sql')
def test_fresh_database_takes_every_migration(new_db):
    _, dsn = new_db
    result = migrate.apply_release(dsn, shim=True, log=quiet, file_by_file=True)
    assert len(result.applied) == len(migrate.list_migrations())
    assert result.skipped == 0
    assert recorded(dsn) == len(migrate.list_migrations())
    with psycopg.connect(dsn) as c:
        tables = {r[0] for r in c.execute("select tablename from pg_tables where schemaname='public'")}
    for t in ('memories', 'tasks', 'leads', 'kalmex_jobs', 'kalmex_chat_sessions', 'kalmex_chat_turns',
              'user_settings', 'kalmex_work_spend', 'guide_revisions', 'agent_guides'):
        assert t in tables, t
    print(f'\n[db] fresh build: {len(result.applied)} migrations in {result.seconds}s')


def test_second_run_applies_no_files_and_keeps_schema(new_db):
    _, dsn = new_db
    migrate.apply_release(dsn, shim=True, log=quiet)
    before = inventory(dsn)
    again = migrate.apply_release(dsn, shim=True, log=quiet)
    assert again.applied == []
    assert again.skipped == len(migrate.list_migrations())
    assert inventory(dsn) == before


@pytest.mark.needs_source('supabase/migrations/20261023000300_workspace_function_guards.sql')
def test_crash_inside_a_file_completes_on_rerun(new_db, reference):
    _, dsn = new_db
    first = run_cli(dsn, '--file-by-file', '--crash-inside', '40')
    assert first.returncode == 3, first.stdout + first.stderr
    assert recorded(dsn) == 40          # the crashed file left nothing behind
    second = run_cli(dsn)
    assert second.returncode == 0, second.stdout + second.stderr
    assert '0 errors' in second.stdout
    assert recorded(dsn) == len(migrate.list_migrations())
    assert inventory(dsn) == reference


@pytest.mark.needs_source('supabase/migrations/20261023000300_workspace_function_guards.sql')
def test_killed_run_completes_on_rerun(new_db, reference):
    _, dsn = new_db
    total = len(migrate.list_migrations())
    proc = run_cli(dsn, '--file-by-file', '--delay', '0.05', wait=False)
    deadline = time.time() + 120
    while time.time() < deadline:
        try:
            if recorded(dsn) >= 30:
                break
        except psycopg.Error:
            pass
        time.sleep(0.02)
    proc.kill()
    proc.wait(30)
    stopped_at = recorded(dsn)
    assert 30 <= stopped_at < total, stopped_at
    second = run_cli(dsn)
    assert second.returncode == 0, second.stdout + second.stderr
    assert recorded(dsn) == total
    assert inventory(dsn) == reference
    print(f'\n[db] killed after {stopped_at} of {total} files; the rerun finished the rest')


@pytest.mark.needs_source('supabase/migrations/20261023000300_workspace_function_guards.sql')
def test_full_rebuild_under_five_minutes(cluster):
    name = 'kalmex_rebuild'
    start = time.time()
    cluster.create_db(name)
    migrate.apply_release(cluster.dsn(name), shim=True, log=quiet, file_by_file=True)
    seconds = time.time() - start
    cluster.drop_db(name)
    print(f'\n[db] full rebuild (create database + every migration): {seconds:.1f}s')
    assert seconds < 300
