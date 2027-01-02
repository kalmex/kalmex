"""Restore the real migration-built schema, file bytes and vector data on isolated databases."""
from datetime import datetime, timedelta
import os

import psycopg
import pytest

from db.cluster import Cluster
from db.migrate import SHIM
from db.tests import appstack
from db.tests.conftest import _broken_foreign_keys
from db.tests.seed import Plan
from tools.recovery import backup as b


def fingerprint(c):
    result = {}
    tables = c.execute("select schemaname,tablename from pg_tables where schemaname in ('public','auth','storage') order by 1,2").fetchall()
    for schema, table in tables:
        result[f'{schema}.{table}'] = c.execute(b.sql.SQL(
            "select md5(coalesce(string_agg(to_jsonb(t)::text,',' order by to_jsonb(t)::text),'')) from {} t"
        ).format(b.sql.Identifier(schema, table))).fetchone()[0]
    return result


@pytest.fixture(scope='module')
def backup_source(cluster):
    """Pair a private database with this module's fixture files. A restore needs its roles to be there already (the
    installer or the provider makes them); in the cluster of the restores the local stand-in does it, once."""
    cluster.create_db('kalmex_roles')
    with psycopg.connect(cluster.dsn('kalmex_roles')) as c:
        c.execute(SHIM.read_text(encoding='utf-8'))
    cluster.drop_db('kalmex_roles')
    with Cluster(bin_dir=cluster.bin) as source_cluster:
        app = appstack.start(source_cluster)
        if app is None:
            if os.getenv('KALMEX_DB_TESTS_REQUIRED') == '1':
                pytest.fail('PostgREST not found (set KALMEX_POSTGREST_BIN)')
            pytest.skip('pending: needs PostgREST (set KALMEX_POSTGREST_BIN)')
        try:
            yield app
        finally:
            app.stop()


@pytest.fixture(scope='module')
def saved(backup_source, tmp_path_factory):
    s = backup_source
    a, wa = s.owner_with_workspace('Restore A')
    other, wb = s.owner_with_workspace('Restore B')
    root = tmp_path_factory.mktemp('recovery')
    storage = root / 'storage'
    storage.mkdir()
    with psycopg.connect(s.stack.dsn()) as c:
        plan = Plan.read(c)
        plan.seed(c, wa, 'restore-a')
        plan.seed(c, wb, 'restore-b')
        # Vector columns are seeded by the live catalog, not a toy schema.
        for ws in (wa, wb):
            name = f'sources/{ws}/fixture.pdf'
            c.execute("insert into storage.objects(bucket_id,name) values('kalmex-work-private',%s)", (name,))
            p = storage / 'kalmex-work-private' / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b'%PDF fixture ' + ws.encode())
        # the fingerprint is of what the backup will see: the committed database. Writes made at commit (the live
        # notes' deferred triggers) belong to it, so the seed is committed first
        c.commit()
        original = fingerprint(c)
    result = b.create(s.stack.dsn(), storage, root / 'yesterday', root / 'outside', maintenance=True)
    return s, wa, wb, root, storage, original


def test_full_restore_in_targets(saved, new_db):
    s, wa, wb, root, storage, original = saved
    _, dsn = new_db
    result = b.full_restore(dsn, root / 'yesterday', root / 'full-files')
    with psycopg.connect(dsn) as c:
        assert fingerprint(c) == original
        assert list(_broken_foreign_keys(c)) == []
        assert c.execute("select count(*) from pg_index where indclass::text like '%%'").fetchone()[0] > 0
    assert b.files(root / 'full-files') == b.files(storage)
    assert result['rpo_pass'] and result['rto_pass']


def test_outside_copy_restores_without_primary(saved, new_db):
    s, wa, wb, root, storage, original = saved
    _, dsn = new_db
    result = b.full_restore(dsn, root / 'outside', root / 'outside-files')
    with psycopg.connect(dsn) as c:
        assert fingerprint(c) == original
    assert b.files(root / 'outside-files') == {name: seen for name, (_, seen) in b.stored_files(b.verify(root / 'outside')).items()}


def test_corruption_and_stale_backup_are_not_certified(saved, new_db, tmp_path):
    s, wa, wb, root, storage, original = saved
    import shutil
    copy = tmp_path / 'corrupt'
    shutil.copytree(root / 'outside', copy)
    (copy / 'database.dump').write_bytes(b'corrupt')
    with pytest.raises(ValueError, match='integrity'):
        b.verify(copy)
    _, dsn = new_db
    captured = datetime.fromisoformat(b.verify(root / 'outside')['captured_at'])
    result = b.full_restore(dsn, root / 'outside', tmp_path / 'stale', incident_at=captured + timedelta(hours=2))
    assert not result['rpo_pass'] and result['data_loss_seconds'] == 7200


def test_refuses_nonempty_target_and_missing_maintenance(saved, tmp_path):
    s, wa, wb, root, storage, original = saved
    with pytest.raises(ValueError, match='empty database'):
        b.full_restore(s.stack.dsn(), root / 'outside', tmp_path / 'files')
    with pytest.raises(ValueError, match='maintenance'):
        b.create(s.stack.dsn(), storage, tmp_path / 'backup', tmp_path / 'outside')
