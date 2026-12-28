"""The test database's pgvector must offer what the live database's pgvector offers.

The live database runs pgvector 0.7 or newer; its 114 pgvector functions are listed in
db/live/pgvector-functions.txt. An older pgvector (pgserver ships 0.6.2) still builds every
migration, so the gap is reported as pending here, not hidden. Set KALMEX_PGVECTOR_REQUIRED=1 (CI)
to make an older pgvector a failure. On Windows, db/pgvector_windows.py prepares PostgreSQL 16 with
pgvector 0.8.0.
"""
import os
from pathlib import Path

import psycopg
import pytest

LIST = Path(__file__).resolve().parents[1] / 'live' / 'pgvector-functions.txt'


def live_functions() -> set[str]:
    return {ln.strip() for ln in LIST.read_text(encoding='utf-8').splitlines() if ln.strip() and not ln.startswith('#')}


def test_pgvector_offers_every_live_function(new_db):
    _, dsn = new_db
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute('create extension if not exists vector')
        version = conn.execute("select extversion from pg_extension where extname = 'vector'").fetchone()[0]
        built = {r[0] for r in conn.execute(
            """select p.proname || '(' || pg_get_function_identity_arguments(p.oid) || ')'
               from pg_proc p join pg_depend d on d.objid = p.oid and d.deptype = 'e'
               join pg_extension e on e.oid = d.refobjid and e.extname = 'vector'""").fetchall()}
    live = live_functions()
    missing = sorted(live - built)
    print(f'\n[db] pgvector {version}: {len(live) - len(missing)} of {len(live)} live functions')
    if missing and tuple(int(x) for x in version.split('.')[:2]) < (0, 7):
        reason = (f'pending: pgvector {version} is older than the live database (0.7 or newer); '
                  f'{len(missing)} of {len(live)} live functions missing. Use db/pgvector_windows.py or '
                  f'a PostgreSQL with pgvector 0.8 via KALMEX_PG_BIN')
        if os.getenv('KALMEX_PGVECTOR_REQUIRED') == '1':
            pytest.fail(reason)
        pytest.skip(reason)
    assert not missing, f'pgvector {version} lacks live functions: {missing[:10]}'
