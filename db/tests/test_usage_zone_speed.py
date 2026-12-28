"""The business zone reader of the Usage reads (kalmex_private.business_zone), its zone list, and the speed of the
real Usage route (S18 - USAGE-ZONE-SPEED, moved to the new functions by S18 - USAGE-ZONE-SPEED-EXPAND).

The comparison with the old functions, which the contract release removes, lives in test_usage_twins_parity.py."""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
from statistics import median
import subprocess
import sys
from time import perf_counter
from uuid import uuid4

import psycopg
import pytest
from db.migrate import known_versions


MIGRATIONS = Path(__file__).resolve().parents[2] / 'supabase' / 'migrations'
# the functions of the new Usage path; none may read a zone catalogue or call a function the contract release removes
NEW_PATH = ('kalmex_private.business_zone(uuid)', 'public.kalmex_usage_bounds(uuid, text, date, date)',
            'public.kalmex_usage_business_figures_v2(uuid, text, date, date)',
            'public.kalmex_usage_figures_v2(uuid, text, date, date)',
            'public.kalmex_usage_open_charges(uuid, text, date, date)',
            'public.kalmex_usage_account_total(text, date, date)')
RETIRING = ('usage_zone', 'kalmex_usage_period_bounds', 'kalmex_usage_period', 'kalmex_usage_readable_period',
            'kalmex_usage_period_open', 'kalmex_usage_all', 'kalmex_usage_business_figures', 'kalmex_usage_figures')
# the catalogue scan the reader replaced (a plant of this test: the reader put back on the scan)
CATALOGUE_READER = """create or replace function kalmex_private.business_zone(p_user uuid) returns text
language sql stable security invoker set search_path = '' as $$
  select coalesce((
    select s.timezone from public.workspace_settings s
    where s.user_id = p_user and exists (
      select 1 from pg_catalog.pg_timezone_names z where z.name = s.timezone
    )
  ), 'UTC')
$$;"""


def assert_no_zone_catalogue(definition):
    text = definition.lower()
    assert 'pg_timezone' not in text, 'Usage reads a time zone catalogue'
    called = sorted({name for name in RETIRING if re.search(rf'\b{name}\s*\(', text)})
    assert not called, f'the new Usage path calls a retiring function: {called}'


def test_business_zone_settings_and_fallback(app_stack):
    owner, workspace = app_stack.owner_with_workspace('Usage zone validation')
    for zone in ('Pacific/Kiritimati', 'America/New_York', 'UTC'):
        response = app_stack.call('PUT', '/workspace/settings', owner.token, workspace, json={'timezone': zone})
        assert response.status_code == 200, response.text
        assert response.json()['settings']['timezone'] == zone

    for zone in ('Mars/Olympus', 'New York', 'america/new_york', 'KALMEX7', 'UTC+3', 'PST'):
        response = app_stack.call('PUT', '/workspace/settings', owner.token, workspace, json={'timezone': zone})
        assert response.status_code == 422, response.text

    with psycopg.connect(app_stack.stack.dsn()) as db:
        def read_zone(workspace_id):
            return db.execute('select kalmex_private.business_zone(%s)', (workspace_id,)).fetchone()[0]

        assert read_zone(workspace) == 'UTC'
        assert read_zone(uuid4()) == 'UTC'
        for stored, expected in (('America/New_York', 'America/New_York'), (None, 'UTC'), ('Mars/Olympus', 'UTC'),
                                 ('UTC+3', 'UTC'), ('EST5EDT', 'EST5EDT')):
            db.execute('update public.workspace_settings set timezone = %s where user_id = %s', (stored, workspace))
            assert read_zone(workspace) == expected, stored

        stable, definer, config, acl = db.execute("""
            select provolatile, prosecdef, proconfig,
                   not exists (select 1 from aclexplode(proacl) where grantee = 0)
                   and not has_function_privilege('anon', oid, 'execute')
                   and not has_function_privilege('authenticated', oid, 'execute')
            from pg_proc where oid = 'kalmex_private.business_zone(uuid)'::regprocedure
        """).fetchone()
        assert stable == 's'
        assert not definer
        assert config == ['search_path=""']
        assert acl

        # The shape constraint prevents such a row. Check the fallback in a rolled-back transaction.
        db.execute('alter table public.workspace_settings drop constraint workspace_settings_timezone_check')
        db.execute("update public.workspace_settings set timezone = 'New York' where user_id = %s", (workspace,))
        assert read_zone(workspace) == 'UTC'
        db.rollback()


def test_the_new_usage_path_reads_no_zone_catalogue_and_no_retiring_function(app_stack):
    with psycopg.connect(app_stack.stack.dsn()) as db:
        for signature in NEW_PATH:
            definition = db.execute('select prosrc from pg_proc where oid = %s::regprocedure', (signature,)).fetchone()[0]
            assert_no_zone_catalogue(definition)
    # the checks themselves: the catalogue scan and a half switch are both refused
    with pytest.raises(AssertionError, match='Usage reads a time zone catalogue'):
        assert_no_zone_catalogue(CATALOGUE_READER)
    with pytest.raises(AssertionError, match='calls a retiring function'):
        assert_no_zone_catalogue('timezone := kalmex_private.usage_zone(p_user);')


@pytest.mark.needs_source('tools/release/providers.py')
def test_release_refreshes_zone_names_without_new_migrations(app_stack):
    from tools.release.providers import PostgresDatabase, Release
    dsn = app_stack.stack.dsn()
    release = Release(sha='local-test', source=MIGRATIONS.parents[1])
    with psycopg.connect(dsn, autocommit=True) as db:
        expected = db.execute('select name from pg_catalog.pg_timezone_names order by name').fetchall()
        assert expected
        assert db.execute('select name from kalmex_private.zone_names order by name').fetchall() == expected
        for role in ('anon', 'authenticated', 'service_role'):
            allowed = db.execute("""
                select has_table_privilege(%s, 'kalmex_private.zone_names',
                         'SELECT, INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER')
                    or has_function_privilege(%s, 'kalmex_private.refresh_zone_names()', 'EXECUTE')
            """, (role, role)).fetchone()[0]
            assert not allowed, role

        try:
            with db.transaction():
                db.execute("delete from kalmex_private.zone_names where name = 'UTC'")
                db.execute("insert into kalmex_private.zone_names values ('Planted/Stale')")
            assert PostgresDatabase(dsn, log=lambda *_: None).migrate(release) == []
            assert db.execute('select name from kalmex_private.zone_names order by name').fetchall() == expected
        finally:
            db.execute('select kalmex_private.refresh_zone_names()')


def test_self_host_upgrade_refreshes_zone_names_without_new_migrations(app_stack):
    dsn = app_stack.stack.dsn()
    owner, workspace = app_stack.owner_with_workspace('Self-host zone upgrade')
    stale_zone = 'UsageCheck/Removed'
    root = MIGRATIONS.parents[1]
    expected_versions = set(known_versions())            # what the start file stands for, and every newer migration
    with psycopg.connect(dsn, autocommit=True) as db:
        def recorded_versions():
            return {version for (version,) in db.execute('select version from supabase_migrations.schema_migrations')}

        assert recorded_versions() == expected_versions
        assert not db.execute('select 1 from pg_timezone_names where name = %s', (stale_zone,)).fetchone()
        db.execute("""
            insert into public.workspace_settings (user_id, timezone) values (%s, %s)
            on conflict (user_id) do update set timezone = excluded.timezone
        """, (workspace, stale_zone))
        # a zone the database does not list counts as UTC
        assert db.execute('select kalmex_private.business_zone(%s)', (workspace,)).fetchone()[0] == 'UTC'
        expected_response = _read_period(app_stack, owner, workspace, 'custom', '2026-03-08')

        # Model a zone removed from PostgreSQL by leaving its old entry in the cache.
        db.execute('insert into kalmex_private.zone_names values (%s)', (stale_zone,))
        try:
            stale = app_stack.call('GET', '/usage/period', owner.token, workspace,
                                   params={'period': 'custom', 'start': '2026-03-08', 'end': '2026-03-08'})
            # a code and no words (services/refusals.py); that the stale zone is the reason is read from the database
            assert (stale.status_code, stale.json()) == (422, {'code': 'request_invalid', 'detail': 'request_invalid'}), stale.text
            with pytest.raises(psycopg.errors.InvalidParameterValue, match=stale_zone):
                db.execute('select now() at time zone kalmex_private.business_zone(%s)', (workspace,))
            entry = subprocess.run(
                [sys.executable, str(root / 'deploy/self-host/provision.py'), 'migrate'],
                cwd=root, env={**os.environ, 'PYTHONPATH': str(root), 'KALMEX_DATABASE_URL': dsn},
                capture_output=True, text=True, timeout=45,
            )
            assert entry.returncode == 0, entry.stderr
            repaired = _read_period(app_stack, owner, workspace, 'custom', '2026-03-08')
            assert repaired.json()['timezone'] == 'UTC'
            assert repaired.content == expected_response.content
            assert not db.execute('select 1 from kalmex_private.zone_names where name = %s', (stale_zone,)).fetchone()
            assert recorded_versions() == expected_versions
        finally:
            db.execute('delete from kalmex_private.zone_names where name = %s', (stale_zone,))
            # a self-hosted installation takes one account; the other tests of this database sign up more
            db.execute('delete from kalmex_private.sign_up_rule')


def _charge(db, workspace, count, instant):
    db.execute("""
        insert into public.kalmex_usage_ledger
          (id, user_id, provider, feature, specialist, status, basis, estimate_usd, cost_usd, reserved_at)
        select gen_random_uuid(), %s, 'fake', 'chat', 'fake', 'settled', 'measured', 0, 0.01, %s
        from generate_series(1, %s)
    """, (workspace, instant, count))


def _read_period(stack, owner, workspace, period='this_month', day=None):
    params = {'period': period}
    if day is not None:
        params.update(start=day, end=day)
    response = stack.call('GET', '/usage/period', owner.token, workspace, params=params)
    assert response.status_code == 200, response.text
    return response


def _timings(stack, owner, sizes):
    results = {}
    for count, workspace in sizes.items():
        assert _read_period(stack, owner, workspace).json()['spent_usd'] == count / 100
        samples = []
        for _ in range(20):
            started = perf_counter()
            response = _read_period(stack, owner, workspace)
            samples.append(round((perf_counter() - started) * 1000, 3))
            assert response.json()['spent_usd'] == count / 100
        results[count] = {'p50_ms': round(median(samples), 3), 'samples_ms': samples}
    return results


def _assert_speed(results):
    for count, timing in results.items():
        assert timing['p50_ms'] < 150, f'{count} ledger rows: p50 {timing["p50_ms"]} ms >= 150 ms'


def _machine():
    """What else ran while the route was timed (the speed is measured on a busy machine too, and says so)."""
    seen = {}
    try:
        out = subprocess.run(['tasklist', '/fo', 'csv', '/nh'], capture_output=True, text=True, timeout=30).stdout
        for line in out.splitlines():
            name = line.split('","')[0].strip('"').lower()
            if name:
                seen[name] = seen.get(name, 0) + 1
    except (OSError, subprocess.SubprocessError):
        return {'processes': 'not readable'}
    busy = ('postgres.exe', 'postgrest.exe', 'python.exe', 'node.exe', 'chrome.exe', 'msedge.exe', 'codex.exe',
            'claude.exe', 'msmpeng.exe', 'searchindexer.exe')
    return {'processes': {name: seen[name] for name in busy if name in seen}}


def test_usage_zone_speed(app_stack):
    """The Usage window's own route on the new path: p50 under 150 ms with 3 and 12 rows (KALMEX_USAGE_ZONE_MEASURE=1);
    the catalogue scan put back in the reader is caught by the catalogue check and, when measured, by the speed."""
    clock = datetime.now(timezone.utc)
    measure_speed = os.getenv('KALMEX_USAGE_ZONE_MEASURE') == '1'
    owner = app_stack.sign_up()
    sizes = {count: app_stack.new_workspace(owner, f'Usage timing {count}') for count in (3, 12)}
    evidence = {'route': 'GET /usage/period', 'actor': 'owner', 'target_p50_ms': 150, 'warmups_per_size': 1,
                'path': 'kalmex_usage_figures_v2, kalmex_usage_bounds, kalmex_private.business_zone'}
    with psycopg.connect(app_stack.stack.dsn(), autocommit=True, options='-c statement_timeout=15000') as db:
        for count, workspace in sizes.items():
            response = app_stack.call('PUT', '/workspace/settings', owner.token, workspace, json={'timezone': 'UTC'})
            assert response.status_code == 200, response.text
            _charge(db, workspace, count, clock)
        original = db.execute(
            "select pg_get_functiondef('kalmex_private.business_zone(uuid)'::regprocedure)").fetchone()[0]
        try:
            if measure_speed:
                evidence['machine_before'] = _machine()
                evidence['after'] = _timings(app_stack, owner, sizes)
            db.execute(CATALOGUE_READER)
            planted = db.execute(
                "select prosrc from pg_proc where oid = 'kalmex_private.business_zone(uuid)'::regprocedure"
            ).fetchone()[0]
            with pytest.raises(AssertionError, match='Usage reads a time zone catalogue'):
                assert_no_zone_catalogue(planted)
            evidence['catalogue_read_regression_caught'] = True
            if measure_speed:
                evidence['planted'] = _timings(app_stack, owner, sizes)
                evidence['machine_after'] = _machine()
        finally:
            db.execute(original)
            restored = db.execute(
                "select pg_get_functiondef('kalmex_private.business_zone(uuid)'::regprocedure)").fetchone()[0]
            assert restored == original
    evidence['function_definition_restored_byte_for_byte'] = True
    if path := os.getenv('KALMEX_USAGE_ZONE_EVIDENCE'):
        Path(path).write_text(json.dumps(evidence, indent=2) + '\n', encoding='utf-8')
    if measure_speed:
        _assert_speed(evidence['after'])
        for count, timing in evidence['planted'].items():
            with pytest.raises(AssertionError, match='>= 150 ms'):
                _assert_speed({count: timing})
