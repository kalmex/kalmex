"""An empty database starts from one file, the baseline, instead of every migration.

What a person installs must be the database every test runs on, and a database that already has a
history must never notice the baseline.
"""
import re
import shutil
import subprocess
import sys
from pathlib import Path

import psycopg

from db import migrate
from tools.self_host import backup_inventory, restore_messages as messages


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


def test_a_file_that_stops_for_rows_says_it_in_the_words_the_program_knows():
    """Only by these words the command can tell a person that their data is why the update did not start."""
    floor = migrate.read_baseline().upgrade_from
    stops = [(m.path.name, said) for m in migrate.list_migrations() if m.version > floor
             for block in re.findall(r'(?ms)^do \$\$$.*?^end \$\$;$', m.sql) for said in re.findall(r"raise exception '([^']*)'", block)]
    assert stops and [s for s in stops if not s[1].endswith(migrate.KEPT)] == []
    # with what to do, and the command passes it on (it shows nothing of a container's log but its own sentences)
    told = [(said.removesuffix(migrate.KEPT).replace('%', 'public.a_table'), hint) for m in migrate.list_migrations() if m.version > floor
            for block in re.findall(r'(?ms)^do \$\$$.*?^end \$\$;$', m.sql) for said, hint in re.findall(r"raise exception '([^']*)'[^;]*?hint = '([^']*)'", block)]
    assert len(told) == len(stops)
    for said, hint in told:
        text = messages.WORK_KEPT.format(why=f'{said}. {hint}')
        assert messages.last_said(text + '\n', messages.ROWS_KEPT, messages.WORK_KEPT) == (messages.WORK_KEPT, {'why': f'{said}. {hint}'})
