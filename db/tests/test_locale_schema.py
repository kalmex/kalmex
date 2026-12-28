"""Feature 1.3: the fully migrated database names no business's zone, region or currency.

The same patterns as tools/guards/locale_scan.py (which reads every migration's text) over what the
database holds after every migration: function bodies of every schema, column defaults, views and
check constraints. Old migrations still name the first business's zone and currency in their text;
20261025000000 replaced each of those, and this test proves nothing of them is left in the schema.
Then the day helpers: a business's day turns at its own midnight, and a server without time zone
data counts it in UTC instead of failing.
"""
from __future__ import annotations

import importlib.util
from datetime import timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _patterns():
    spec = importlib.util.spec_from_file_location('locale_scan', ROOT / 'tools' / 'guards' / 'locale_scan.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.PATTERNS


def _hits(text: str, patterns) -> list[str]:
    found = []
    for line in (text or '').split('\n'):
        for kind, rx in patterns.items():
            if rx.search(line):
                found.append(f'[{kind}] {line.strip()[:140]}')
    return found


def test_no_zone_region_or_currency_in_the_migrated_schema(new_db):
    import psycopg
    from db import migrate
    _, dsn = new_db
    migrate.apply_release(dsn, shim=True, log=lambda *_: None)
    patterns = _patterns()
    problems, counted = [], {'functions': 0, 'column defaults': 0, 'views': 0, 'checks': 0}
    with psycopg.connect(dsn) as c:
        for ns, name, body in c.execute("""
            select n.nspname, p.proname, pg_get_functiondef(p.oid) from pg_proc p
            join pg_namespace n on n.oid = p.pronamespace
            where p.prokind in ('f', 'p') and n.nspname not in ('pg_catalog', 'information_schema')
              and n.nspname not like 'pg_%'
              and not exists (select 1 from pg_depend d where d.objid = p.oid and d.deptype = 'e')"""):
            counted['functions'] += 1
            if name == 'business_profile_schema':        # it lists every currency a service may be priced in
                continue
            problems += [f'function {ns}.{name}: {h}' for h in _hits(body, patterns)]
        for schema, table, column, default in c.execute("""
            select table_schema, table_name, column_name, column_default from information_schema.columns
            where column_default is not null and table_schema not in ('pg_catalog', 'information_schema')"""):
            counted['column defaults'] += 1
            problems += [f'default {schema}.{table}.{column}: {h}' for h in _hits(default, patterns)]
        for schema, view, definition in c.execute("""
            select schemaname, viewname, definition from pg_views
            where schemaname not in ('pg_catalog', 'information_schema')"""):
            counted['views'] += 1
            problems += [f'view {schema}.{view}: {h}' for h in _hits(definition, patterns)]
        for table, name, definition in c.execute("""
            select conrelid::regclass::text, conname, pg_get_constraintdef(oid) from pg_constraint where contype = 'c'"""):
            counted['checks'] += 1
            problems += [f'check {table}.{name}: {h}' for h in _hits(definition, patterns)]
    print(f'\n[locale schema] read {counted}; hits: {len(problems)}')
    assert counted['functions'] > 100 and counted['column defaults'] > 100, counted
    assert not problems, problems


def test_the_day_helpers_use_the_business_zone_and_never_fail(new_db):
    import psycopg
    from db import migrate
    _, dsn = new_db
    migrate.apply_release(dsn, shim=True, log=lambda *_: None)
    with psycopg.connect(dsn, autocommit=True) as c:
        has_zones = True
        try:
            c.execute("select now() at time zone 'America/New_York'")
        except psycopg.Error:
            has_zones = False   # some local PostgreSQL builds ship without time zone data
        ny = c.execute("insert into public.workspaces(name) values ('New York Bakery') returning id").fetchone()[0]
        plain = c.execute("insert into public.workspaces(name) values ('No settings yet') returning id").fetchone()[0]
        c.execute("insert into public.workspace_settings(user_id, timezone, currency) values (%s, 'America/New_York', 'JPY')",
                  (ny,))
        # 24 Oct 23:30 UTC is still 24 Oct in New York (19:30 EDT), 24 Oct in UTC too; 25 Oct 02:30 UTC is
        # 24 Oct 22:30 in New York and 25 Oct in UTC
        day = lambda ws, at: c.execute('select kalmex_private.workspace_day(%s, %s::timestamptz)::text', (ws, at)).fetchone()[0]
        start = lambda ws, at: c.execute('select kalmex_private.workspace_day_start(%s, %s::timestamptz)',
                                         (ws, at)).fetchone()[0].astimezone(timezone.utc)
        assert day(plain, '2026-10-25T02:30:00Z') == '2026-10-25'   # no settings: UTC
        assert c.execute('select kalmex_private.workspace_currency(%s), kalmex_private.workspace_currency(%s)',
                         (ny, plain)).fetchone() == ('JPY', 'USD')
        if has_zones:
            assert day(ny, '2026-10-25T02:30:00Z') == '2026-10-24'
            assert start(ny, '2026-10-25T02:30:00Z').isoformat() == '2026-10-24T04:00:00+00:00'
            assert start(ny, '2026-11-02T12:00:00Z').isoformat() == '2026-11-02T05:00:00+00:00'   # EST
        else:
            assert day(ny, '2026-10-25T02:30:00Z') == '2026-10-25'   # the UTC day, not an error
            assert start(ny, '2026-10-25T02:30:00Z').isoformat() == '2026-10-25T00:00:00+00:00'
        print(f'\n[locale schema] server time zone data: {"yes" if has_zones else "no (UTC days)"}')


def test_the_four_day_counting_functions_and_the_filled_columns_run(new_db):
    """The functions that counted days in one fixed zone now run on every server (the local test
    server has no zone data and refused them before) and use the business's day; rows written without
    a currency, a goal unit or a snapshot day get the business's."""
    import json
    import uuid
    import psycopg
    from db import migrate
    _, dsn = new_db
    migrate.apply_release(dsn, shim=True, log=lambda *_: None)
    with psycopg.connect(dsn, autocommit=True) as c:
        ws = c.execute("insert into public.workspaces(name) values ('New York Bakery') returning id").fetchone()[0]
        c.execute("insert into public.workspace_settings(user_id, timezone, currency) values (%s, 'America/New_York', 'USD')", (ws,))
        today = c.execute('select kalmex_private.workspace_day(%s)::text', (ws,)).fetchone()[0]
        # 1. the daily cycle limit counts from the business's midnight
        first = c.execute("select id from kalmex_private.enqueue_kalmex_cycle(%s, 'sales', 'test', 3)", (ws,)).fetchall()
        again = c.execute("select id from kalmex_private.enqueue_kalmex_cycle(%s, 'sales', 'test', 3)", (ws,)).fetchall()
        assert len(first) == 1 and again == []    # one waiting cycle at a time
        # 2. a mission's income entry is dated on the business's day; the goal unit is the business's currency
        mission = c.execute("insert into public.missions(user_id, title, status) values (%s, 'Earn 5K', 'active') "
                            "returning id, goal_metric", (ws,)).fetchone()
        assert mission[1] == 'USD/month', mission
        answer = c.execute('select kalmex_private.change_mission_progress(%s, %s, %s, %s, %s)',
                           (ws, mission[0], uuid.uuid4(), 'add', 80)).fetchone()[0]
        assert answer.get('ok') and answer['total'] == 80, answer
        log = c.execute('select income_log from public.missions where id = %s', (mission[0],)).fetchone()[0]
        assert log[-1]['date'] == today, (log, today)
        # 3. the chat search by day and 4. the e-mail reply quota day run (no rows: nothing found, not allowed)
        found = c.execute('select kalmex_private.kalmex_chat_summaries_search(%s, %s, %s::date)', (ws, '', today)).fetchone()[0]
        assert found == {'items': [], 'has_more': False}, found
        sent = c.execute('select kalmex_private.email_reply_dispatch(%s, %s, %s, now(), now())',
                         (ws, uuid.uuid4(), uuid.uuid4())).fetchone()[0]
        assert sent == {'allowed': False}, sent
        # the filled columns
        person = c.execute('insert into public.people(user_id) values (%s) returning id', (ws,)).fetchone()[0]
        currency = c.execute("insert into public.engagements(user_id, person_id, kind) values (%s, %s, 'list') returning currency",
                             (ws, person)).fetchone()[0]
        day = c.execute("insert into public.follower_snapshots(user_id, account_id, followers_count) values (%s, 'acct', 10) "
                        "returning captured_on::text", (ws,)).fetchone()[0]
        geo, language = c.execute("insert into public.campaigns(user_id) values (%s) returning geo, language", (ws,)).fetchone()
        assert (currency, day, geo, language) == ('USD', today, None, None), (currency, day, geo, language)
    print(f'\n[locale schema] the four functions ran; the business day is {today}; '
          f'filled: currency {currency}, goal unit {mission[1]}, snapshot day {day}; {json.dumps(answer)}')
