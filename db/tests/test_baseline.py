"""An empty database starts from one file, the baseline, instead of every migration (db/tools/make_baseline.py).

What a person installs must be the database every test and the hosted site run on, and a database that already has a
history must never notice the baseline.
"""
import shutil
import subprocess
import sys
from pathlib import Path

import psycopg
import pytest

from db import migrate
from db.tools import make_baseline
from tools.self_host import backup_inventory, restore_messages


def quiet(*_):
    pass


def release_copy(tmp_path, *later):
    """A release's folders: the baseline and files for upgrades."""
    folder = tmp_path / 'supabase' / 'migrations'
    folder.mkdir(parents=True)
    shutil.copytree(migrate.MIGRATIONS.with_name('baseline'), folder.with_name('baseline'))
    floor = migrate.read_baseline().upgrade_from
    for path in migrate.MIGRATIONS.glob('*.sql'):
        if path.name[:14] > floor:
            shutil.copy(path, folder)
    for name, sql in later:
        (folder / name).write_text(sql, encoding='utf-8')
    return folder


@pytest.fixture(scope='module')
def from_files(cluster):
    name = 'kalmex_from_files'
    cluster.create_db(name)
    migrate.apply_release(cluster.dsn(name), shim=True, log=quiet, file_by_file=True)
    yield cluster.dsn(name)
    cluster.drop_db(name)


@pytest.mark.needs_source('supabase/migrations/20261023000300_workspace_function_guards.sql')
def test_a_release_builds_the_same_database_as_the_migrations(new_db, from_files, cluster, tmp_path):
    """Tables, functions, rules, triggers, rights, owners and rows, on a platform that gives its API roles more. The
    comments are the plain ones, and nothing but comments differs."""
    _, dsn = new_db
    with psycopg.connect(dsn, autocommit=True) as c:
        migrate._exec(c, migrate.SHIM.read_text(encoding='utf-8'))
        for kind in ('tables', 'sequences', 'functions'):
            c.execute(f'alter default privileges in schema public grant all on {kind} to anon, authenticated')
    result = migrate.apply_release(dsn, release_copy(tmp_path), log=quiet)
    assert result.baseline and len(result.applied) == len(migrate.list_migrations())
    plain = from_files.rsplit('/', 1)[1] + '_plain'
    with psycopg.connect(cluster.dsn(), autocommit=True) as c:
        c.execute(f'create database "{plain}" template "{from_files.rsplit("/", 1)[1]}"')
    try:
        with psycopg.connect(cluster.dsn(plain), autocommit=True) as c:
            make_baseline.plain_words(c)
        assert make_baseline.compare(cluster.dsn(plain), dsn) == []
    finally:
        cluster.drop_db(plain)


@pytest.mark.needs_source('supabase/migrations/20261023000300_workspace_function_guards.sql')
def test_an_existing_database_never_loads_the_baseline(new_db, from_files):
    _, dsn = new_db
    names = [m.version for m in migrate.list_migrations()]
    migrate.apply_release(dsn, shim=True, log=quiet, until=names[len(names) // 2])
    rest = migrate.apply_release(dsn, log=quiet)
    assert rest.baseline is None and rest.skipped == len(names) // 2 + 1 and len(rest.applied) == len(names) - rest.skipped
    before = make_baseline.catalogue(dsn)
    again = migrate.apply_release(dsn, log=quiet)
    assert again.baseline is None and again.applied == [] and make_baseline.catalogue(dsn) == before
    assert make_baseline.compare(from_files, dsn) == []


def test_an_installation_from_the_baseline_upgrades_and_its_backup_is_accepted(new_db, tmp_path, monkeypatch):
    _, dsn = new_db
    migrate.apply_release(dsn, release_copy(tmp_path / 'one'), shim=True, log=quiet)
    with psycopg.connect(dsn) as c:
        backup = ','.join(v for (v,) in c.execute('select version from supabase_migrations.schema_migrations order by 1'))
    newer = release_copy(tmp_path / 'two', ('29990101000000_next.sql', 'create table public.next_release (id int);'))
    monkeypatch.setattr(backup_inventory, 'known_versions', lambda: migrate.known_versions(newer))
    monkeypatch.setattr(backup_inventory, 'missing_files', lambda done: migrate.missing_files(done, newer))
    assert backup_inventory.check_version({'schema': backup}) is True          # older, and this release can finish it
    result = migrate.apply_release(dsn, newer, log=quiet)
    assert result.baseline is None and result.applied == ['29990101000000_next.sql']
    assert migrate.apply_release(dsn, newer, log=quiet).applied == []


def test_an_upgrade_stopped_inside_a_file_completes_on_rerun(new_db, tmp_path):
    """The computer stops inside the second new file: the first one is kept, the second left nothing behind, and the
    same command again finishes the rest."""
    _, dsn = new_db
    migrate.apply_release(dsn, release_copy(tmp_path / 'one'), shim=True, log=quiet)
    newer = release_copy(tmp_path / 'two', ('29990101000000_first.sql', 'create table public.next_first (id int);'),
                         ('29990101000001_second.sql', 'create table public.next_second (id int);'))

    def made():
        with psycopg.connect(dsn) as c:
            return [t for (t,) in c.execute("select tablename from pg_tables where tablename like 'next\\_%' order by 1")]

    stopped = subprocess.run(
        [sys.executable, '-c', 'import sys; from pathlib import Path; from db import migrate; '
         'migrate.apply_release(sys.argv[1], Path(sys.argv[2]), crash_inside=1)', dsn, str(newer)],
        cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True, timeout=300)
    assert stopped.returncode == 3, stopped.stdout + stopped.stderr
    assert made() == ['next_first']
    assert migrate.apply_release(dsn, newer, log=quiet).applied == ['29990101000001_second.sql']
    assert made() == ['next_first', 'next_second']


@pytest.mark.needs_source('supabase/migrations/20261023000300_workspace_function_guards.sql')
def test_a_database_older_than_the_baseline_is_refused_untouched_without_its_files(new_db, tmp_path, monkeypatch):
    _, dsn = new_db
    names = [m.version for m in migrate.list_migrations()]
    old = names[:names.index(migrate.read_baseline().upgrade_from)]      # one file short of what a release can still upgrade
    migrate.apply_release(dsn, shim=True, log=quiet, until=old[-1])
    before = make_baseline.catalogue(dsn)
    release = release_copy(tmp_path, ('29990101000000_next.sql', 'create table public.next_release (id int);'))
    with pytest.raises(RuntimeError, match='upgrade it first with a release that still carries them'):
        migrate.apply_release(dsn, release, log=quiet)
    assert make_baseline.catalogue(dsn) == before
    monkeypatch.setattr(backup_inventory, 'known_versions', lambda: migrate.known_versions(release))
    monkeypatch.setattr(backup_inventory, 'missing_files', lambda done: migrate.missing_files(done, release))
    with pytest.raises(restore_messages.BackupRefusal):
        backup_inventory.check_version({'schema': ','.join(old)})


@pytest.mark.needs_source('supabase/migrations/20261023000300_workspace_function_guards.sql')
def test_release_keeps_the_upgrade_path_from_the_first_baseline(new_db, tmp_path, from_files):
    _, dsn = new_db
    floor = migrate.read_baseline().upgrade_from
    migrate.apply_release(dsn, shim=True, until=floor, log=quiet)
    folder = release_copy(tmp_path)
    result = migrate.apply_release(dsn, folder, log=quiet)
    assert result.baseline is None
    assert result.applied == [m.path.name for m in migrate.list_migrations() if m.version > floor]
    assert make_baseline.compare(from_files, dsn) == []


@pytest.mark.needs_source('supabase/migrations/20261023000300_workspace_function_guards.sql')
def test_an_edited_file_decides_over_the_baseline(new_db, tmp_path):
    """A checkout whose migrations are no longer what the baseline was made from builds from the migrations."""
    _, dsn = new_db
    folder = tmp_path / 'supabase' / 'migrations'
    shutil.copytree(migrate.MIGRATIONS.parent, folder.parent)
    with (folder / migrate.read_baseline().files[-1]).open('a', encoding='utf-8') as f:
        f.write('\ncreate table public.edited (id int);\n')
    assert migrate.apply_release(dsn, folder, shim=True, log=quiet).baseline is None
    with psycopg.connect(dsn) as c:
        assert c.execute("select to_regclass('public.edited') is not null").fetchone()[0]
