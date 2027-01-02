"""Apply supabase/migrations to a PostgreSQL database, in order, each file exactly once.

    python -m db.migrate --dsn postgresql://postgres@127.0.0.1:55432/kalmex [--shim]

- Records applied files in supabase_migrations.schema_migrations, the same table the Supabase CLI
  uses, so a database built here and one built by `supabase db push` agree on what ran.
- Each file runs inside one transaction together with its record: a file is either fully applied
  and recorded, or not applied at all. A stopped run (crash, kill, lost connection) leaves only
  whole files behind, and the next run continues from the first file that is not recorded.
- A second run applies no new files and repeats post-migration maintenance.
- An empty database starts from the baseline (supabase/baseline): the schema all the files up to its version
  produce, loaded in one transaction and recorded as those files. Newer files follow one by one. A database that
  already has a history never loads it: it takes the files it does not have yet.
- --shim first applies db/shim/supabase_local.sql (roles, auth schema) for plain PostgreSQL test
  clusters. Never use --shim against Supabase.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS = ROOT / 'supabase' / 'migrations'
SHIM = Path(__file__).resolve().parent / 'shim' / 'supabase_local.sql'
NAME = re.compile(r'^(\d{14})_([a-z0-9_]+)\.sql$')

TRACKING = """
create schema if not exists supabase_migrations;
create table if not exists supabase_migrations.schema_migrations (
  version text not null primary key,
  statements text[],
  name text
);
"""


@dataclass
class Migration:
    version: str
    name: str
    path: Path

    @property
    def sql(self) -> str:
        return self.path.read_text(encoding='utf-8')


@dataclass
class Baseline:
    """The schema of a list of migrations as one file: their versions, and the checksum of all their text. `upgrade_from` is
    the last of them the oldest installation has; the files after it are in every copy, with a checksum of their own."""
    version: str
    path: Path
    versions: list
    checksum: str
    upgrade_from: str
    upgrade_checksum: str

    @property
    def sql(self) -> str:
        return self.path.read_text(encoding='utf-8')


@dataclass
class Result:
    applied: list = field(default_factory=list)      # file names; for the files the baseline stands for, their versions
    skipped: int = 0
    seconds: float = 0.0
    baseline: str | None = None                      # the version of the baseline this run loaded


def list_migrations(folder: Path = MIGRATIONS) -> list[Migration]:
    out = []
    for p in sorted(folder.glob('*.sql'), key=lambda x: x.name):
        m = NAME.match(p.name)
        if not m:
            raise ValueError(f'bad migration file name: {p.name} (expected YYYYMMDDHHMMSS_name.sql)')
        out.append(Migration(m.group(1), m.group(2), p))
    versions = [m.version for m in out]
    if len(set(versions)) != len(versions):
        raise ValueError('two migrations share a version')
    return out


def checksum_of(migrations: list[Migration]) -> str:
    # of the text, so a checkout with other line endings has the same one
    return hashlib.sha256('\0'.join(m.sql for m in migrations).encode('utf-8')).hexdigest()


def read_baseline(folder: Path = MIGRATIONS) -> Baseline | None:
    """The baseline kept beside a folder named `migrations`."""
    lists = sorted(folder.with_name('baseline').glob('*.json')) if folder.name == 'migrations' else []
    if len(lists) > 1:
        raise ValueError('more than one baseline: ' + ', '.join(p.name for p in lists))
    if not lists:
        return None
    return Baseline(lists[0].stem, lists[0].with_suffix('.sql'), **json.loads(lists[0].read_text(encoding='utf-8')))


def matches_files(baseline: Baseline, migrations: list[Migration]) -> bool:
    """The baseline stands for its files only as they were when it was made. Verify the full checkout or the exact
    suffix shipped for upgrades from the oldest supported installation."""
    present = [m for m in migrations if m.version in baseline.versions]
    here = [m.version for m in present]
    if here == [v for v in baseline.versions if v > baseline.upgrade_from]:
        return checksum_of(present) == baseline.upgrade_checksum
    return not present or (here == baseline.versions and checksum_of(present) == baseline.checksum)


def known_versions(folder: Path = MIGRATIONS) -> list[str]:
    """Every version this copy of the code can bring an empty database to, in order."""
    baseline = read_baseline(folder)
    return sorted({m.version for m in list_migrations(folder)} | set(baseline.versions if baseline else ()))


def missing_files(done, folder: Path = MIGRATIONS, until: str | None = None) -> set:
    """The versions a database with this history still needs and only the baseline holds. Any here: this copy cannot
    bring that database up to date, because a baseline loads into an empty database only."""
    baseline = read_baseline(folder)
    wanted = {v for v in baseline.versions if until is None or v <= until} if baseline else set()
    return wanted - set(done) - {m.version for m in list_migrations(folder)}


class RowsKept(RuntimeError):
    """A file that would throw a person's rows away stopped before it changed anything. It says so itself: its `raise exception`
    ends with the words KEPT (tests/test_baseline.py). `why`: its own words and what to do. `table`, `rows`: a table that has to be
    empty and what it holds, when that is the reason (_rehearse)."""
    why, table, rows = '', None, 0


KEPT = ': nothing was changed'
HELD = re.compile(r'the table ([a-z_]+\.[a-z_]+) still holds rows')


class DatabaseNewer(RuntimeError):
    """A later version upgraded this database. This copy would start on it and then fail at whatever that version changed."""


def _exec(conn, sql: str):
    # Simple-query protocol: one call may hold many statements (functions, DO blocks, ...).
    res = conn.pgconn.exec_(sql.encode('utf-8'))
    from psycopg import pq
    if res.status not in (pq.ExecStatus.COMMAND_OK, pq.ExecStatus.TUPLES_OK, pq.ExecStatus.EMPTY_QUERY):
        msg = (res.error_message or b'').decode('utf-8', 'replace')
        said = (res.error_field(pq.DiagnosticField.MESSAGE_PRIMARY) or b'').decode('utf-8', 'replace')
        if not said.endswith(KEPT):
            raise RuntimeError(msg.strip())
        kept = RowsKept(msg.strip())
        kept.why = f"{said.removesuffix(KEPT)}. {(res.error_field(pq.DiagnosticField.MESSAGE_HINT) or b'').decode('utf-8', 'replace')}"
        raise kept


def _load_baseline(conn, baseline: Baseline, names: dict) -> list[str]:
    _exec(conn, 'begin')
    try:
        _exec(conn, baseline.sql)
        with conn.cursor() as cur:
            cur.executemany('insert into supabase_migrations.schema_migrations(version, name) values (%s, %s)',
                            [(version, names.get(version)) for version in baseline.versions])
        _exec(conn, 'commit')
    except Exception as e:
        try:
            _exec(conn, 'rollback')
        except Exception:
            pass
        raise RuntimeError(f'{baseline.path.name}: {e}') from None
    return list(baseline.versions)


def _rehearse(conn, pending: list[Migration]) -> None:
    """Every waiting file once, in one transaction that is taken back. A later file that stops for a person's rows stops here, before
    an earlier one is applied: the version they had still runs on its database. Anything else that is wrong is said by the run itself."""
    _exec(conn, 'begin')
    kept = None
    try:
        for m in pending:
            _exec(conn, m.sql)
    except RowsKept as e:
        kept = e
    except RuntimeError:
        pass
    finally:
        _exec(conn, 'rollback')
    if kept:
        if held := HELD.match(kept.why):
            kept.table, kept.rows = held[1], conn.execute(f'select count(*) from {held[1]}').fetchone()[0]
        raise kept


def _apply_migrations(dsn: str, folder: Path, shim: bool, stop_after: int | None, crash_inside: int | None, delay: float,
                      log, until: str | None, file_by_file: bool, rehearse: bool) -> Result:
    import psycopg
    t0 = time.time()
    result = Result()
    migrations = [m for m in list_migrations(folder) if until is None or m.version <= until]
    baseline = read_baseline(folder)
    if baseline and (file_by_file or (until is not None and until < baseline.version)
                     or not matches_files(baseline, migrations)):
        baseline = None          # the files themselves are asked for, or they are no longer what it was made from
    with psycopg.connect(dsn, autocommit=True) as conn:
        if shim:
            _exec(conn, SHIM.read_text(encoding='utf-8'))
        _exec(conn, TRACKING)
        done = {r[0] for r in conn.execute('select version from supabase_migrations.schema_migrations')}
        count = 0
        if baseline and not done:
            result.applied = _load_baseline(conn, baseline, {m.version: m.name for m in migrations})
            result.baseline = baseline.version
            migrations = [m for m in migrations if m.version not in baseline.versions]
            log(f'loaded the baseline {baseline.path.name} ({len(baseline.versions)} migrations)')
        elif missing := missing_files(done, folder, until):
            raise RuntimeError(f'{len(missing)} migration files this database needs, the first {min(missing)}, are not '
                               'in this copy: upgrade it first with a release that still carries them')
        if rehearse:
            if max(done, default='') > known_versions(folder)[-1]:
                raise DatabaseNewer(max(done))
            _rehearse(conn, [m for m in migrations if m.version not in done])
        for m in migrations:
            if m.version in done:
                result.skipped += 1
                continue
            if stop_after is not None and count >= stop_after:
                break
            _exec(conn, 'begin')
            try:
                _exec(conn, m.sql)
                if delay:
                    time.sleep(delay)   # testing: widen the window in which a kill lands mid-file
                if crash_inside is not None and count == crash_inside:
                    log(f'simulated crash inside {m.path.name} (not committed)')
                    os._exit(3)
                conn.execute('insert into supabase_migrations.schema_migrations(version, statements, name) values (%s, %s, %s)',
                             (m.version, [m.sql], m.name))
                _exec(conn, 'commit')
            except Exception as e:
                try:
                    _exec(conn, 'rollback')
                except Exception:
                    pass
                raise (RowsKept if isinstance(e, RowsKept) else RuntimeError)(f'{m.path.name}: {e}') from None
            result.applied.append(m.path.name)
            count += 1
            log(f'applied {m.path.name}')
    result.seconds = round(time.time() - t0, 2)
    return result


def apply_release(dsn: str, folder: Path = MIGRATIONS, log=print, *, shim: bool = False,
                  stop_after: int | None = None, crash_inside: int | None = None,
                  delay: float = 0.0, until: str | None = None, file_by_file: bool = False, rehearse: bool = False) -> Result:
    """Apply pending files, then run database maintenance even when no files were applied.

    With until set, apply only files up to that version (e.g. a historical test schema).
    With file_by_file, an empty database replays every file instead of starting from the baseline.
    With rehearse, a file that stops for a person's rows (RowsKept) leaves the whole database as it was, and a database that a later
    version upgraded is refused (DatabaseNewer).
    """
    import psycopg

    result = _apply_migrations(dsn, folder, shim, stop_after, crash_inside, delay, log, until, file_by_file, rehearse)
    with psycopg.connect(dsn, connect_timeout=15) as conn:
        # The local release rehearsal also deploys revisions before the cache existed.
        if conn.execute("select to_regprocedure('kalmex_private.refresh_zone_names()')").fetchone()[0]:
            conn.execute('select kalmex_private.refresh_zone_names()')
    return result


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--dsn', default=os.getenv('DATABASE_URL'))
    ap.add_argument('--shim', action='store_true', help='plain PostgreSQL test cluster only')
    ap.add_argument('--stop-after', type=int, help='apply at most N new files (testing)')
    ap.add_argument('--crash-inside', type=int, help='exit hard inside the Nth new file, before its commit (testing)')
    ap.add_argument('--delay', type=float, default=0.0, help='seconds to wait inside each file before commit (testing)')
    ap.add_argument('--until', help='apply only files up to this version (YYYYMMDDHHMMSS)')
    ap.add_argument('--file-by-file', action='store_true', help='replay every file on an empty database, no baseline')
    ap.add_argument('--quiet', action='store_true')
    a = ap.parse_args(argv)
    if not a.dsn:
        ap.error('--dsn or DATABASE_URL is required')
    try:
        r = apply_release(a.dsn, shim=a.shim, stop_after=a.stop_after, crash_inside=a.crash_inside, delay=a.delay,
                          log=(lambda *_: None) if a.quiet else print, until=a.until,
                          file_by_file=a.file_by_file)
    except RuntimeError as e:
        print('MIGRATION FAILED:', e, file=sys.stderr)
        return 1
    print(f'{len(r.applied)} applied, {r.skipped} already applied, 0 errors, {r.seconds}s')
    return 0


if __name__ == '__main__':
    sys.exit(main())
