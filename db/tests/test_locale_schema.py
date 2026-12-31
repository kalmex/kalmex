"""The fully migrated database names no business's zone, region or currency.

The same patterns as tools/guards/locale_scan.py (which reads every migration's text) over what the
database holds after every migration: function bodies of every schema, column defaults, views and
check constraints. Old migrations still name the first business's zone and currency in their text;
20261025000000 replaced each of those, and this test proves nothing of them is left in the schema.
"""
from __future__ import annotations

import importlib.util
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

