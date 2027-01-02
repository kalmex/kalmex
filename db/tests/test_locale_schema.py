"""The database names no time zone and no currency but the neutral start (UTC, US dollars): a business without a setting of its own would
silently get another country's. Read are the functions, the defaults of the columns, the views and the checks of a new database."""
from __future__ import annotations

import re

import psycopg
import pytest

from db import migrate
from services.locale_defaults import CURRENCIES, KNOWN_CURRENCIES

NAMES = {
    'a time zone': re.compile(r"\b(?:Africa|America|Antarctica|Asia|Atlantic|Australia|Europe|Indian|Pacific|Etc)/[A-Z][\w+-]+|\btime\s+zone\s+'(?!UTC')", re.I),
    'a currency': re.compile(f"'(?:{'|'.join(sorted(KNOWN_CURRENCIES - {'USD'}))})'|"
                             + '|'.join(re.escape(c['sign']) for c in CURRENCIES.values() if len(c['sign']) == 1 and c['sign'] != '$'))}


def named(text: str) -> list[str]:
    return [f'{what}: {line.strip()[:140]}' for line in text.split('\n') for what, pattern in NAMES.items() if pattern.search(line)]


@pytest.mark.parametrize('line, what', [
    ("select now() at time zone 'Asia/Jerusalem';", 'a time zone'), ("zone text default 'America/New_York'", 'a time zone'), ("now() at time zone '+03:00'", 'a time zone'),
    ("currency text default 'EUR'", 'a currency'), ("'Total: ₪' || sum", 'a currency'),
    ("now() at time zone 'UTC'", None), ("currency text default 'USD'", None), ("now() - interval '24 hours'", None)])
def test_a_named_place_or_currency_is_seen(line, what):
    assert [n.split(':')[0] for n in named(line)] == ([what] if what else [])


def test_the_database_names_no_time_zone_and_no_currency(new_db):
    _, dsn = new_db
    migrate.apply_release(dsn, shim=True, log=lambda *_: None)
    read = {
        'function': "select p.oid::regprocedure::text, pg_get_functiondef(p.oid) from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
                    "where p.prokind in ('f', 'p') and n.nspname in ('public', 'kalmex_private') "
                    "and not exists (select 1 from pg_depend d where d.objid = p.oid and d.deptype = 'e')",
        'default': "select table_name || '.' || column_name, column_default from information_schema.columns "
                   "where column_default is not null and table_schema in ('public', 'kalmex_private')",
        'view': "select viewname, definition from pg_views where schemaname in ('public', 'kalmex_private')",
        'check': "select conrelid::regclass || '.' || conname, pg_get_constraintdef(oid) from pg_constraint where contype = 'c'"}
    with psycopg.connect(dsn) as c:
        texts = {kind: c.execute(query).fetchall() for kind, query in read.items()}
    assert len(texts['function']) > 100 and len(texts['default']) > 100 and texts['view'] and texts['check']
    assert [f'{kind} {name}: {n}' for kind, rows in texts.items() for name, text in rows for n in named(text)] == []
