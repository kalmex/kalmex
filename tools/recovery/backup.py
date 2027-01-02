"""Offline backups and restores. Read what a command does (`--help`) before operating on real data.

Connection strings are read from environment variables, never command arguments or logs.
Backups contain private data and encrypted vault values. Use encrypted, access-controlled disks.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
import uuid

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

from backend.services.backup_integrity import files, path_in, verify
from db.cluster import find_bin, EXE
from tools.recovery.wal_file import sync_file, sync_directory, publish

RPO_SECONDS = 3600
RTO_SECONDS = 14400


def sync_tree(root):
    root = Path(root)
    for path in root.rglob('*'):
        if path.is_file():
            sync_file(path)
    for path in sorted((p for p in root.rglob('*') if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
        sync_directory(path)
    sync_directory(root)
    sync_directory(root.parent)


def pg(tool, dsn, *args):
    # libpq environment avoids passwords in the process command line and exceptions.
    info = conninfo_to_dict(dsn)
    env = dict(os.environ)
    for k in list(env):
        if k.startswith('PG'):
            env.pop(k)
    for key, value in info.items():
        env['PG' + {'dbname': 'DATABASE'}.get(key, key.upper())] = value
    r = subprocess.run([str(find_bin((tool,)) / (tool + EXE)), *map(str, args)], env=env,
                       capture_output=True, timeout=RTO_SECONDS)
    if r.returncode:
        raise RuntimeError(f'{tool} failed (details suppressed to protect database data)')
    return r.stdout


# A running job's sealed sign-in serves this server for an hour at most and never leaves it: a restored job waits for its
# person, who comes back with a sign-in of their own.
LEFT_OUT = {('kalmex_private', 'mind_job_keys')}
NOT_KEPT = tuple(f'--exclude-table-data={schema}.{table}' for schema, table in sorted(LEFT_OUT))


def catalog(c):
    """Discover every table directly keyed to workspaces. Never infer that a person is a business."""
    result = {'public.workspaces': 'id'}
    for schema, table, column in c.execute("""
      select n.nspname,t.relname,a.attname from pg_constraint f
      join pg_class t on t.oid=f.conrelid join pg_namespace n on n.oid=t.relnamespace
      join pg_attribute a on a.attrelid=t.oid and a.attnum=f.conkey[1]
      where f.contype='f' and f.confrelid='public.workspaces'::regclass and cardinality(f.conkey)=1
      order by 1,2,3"""):
        name = f'{schema}.{table}'
        if name in result and result[name] != column:
            raise ValueError('ambiguous workspace key')
        result[name] = column
    return result


def ident(name):
    return sql.Identifier(*name.split('.'))


def schema_signature(c):
    return c.execute("select coalesce(string_agg(version,',' order by version),'') from supabase_migrations.schema_migrations").fetchone()[0]


def stored_files(manifest):
    """{a file's name in the file store: (its name under files/ in the backup, its checksum)}. In the backup the files carry numbers: a person
    copies it away, and Windows takes no path of more than 260 letters. Up to v0.1.1 they carried their own names there."""
    kept = {name.removeprefix('files/'): seen for name, seen in manifest['hashes'].items() if name.startswith('files/')}
    names = manifest.get('files', {name: name for name in kept})
    if names.keys() != kept.keys() or len(set(names.values())) != len(names):
        raise ValueError('backup integrity check failed')
    return {name: (number, kept[number]) for number, name in names.items()}


def create(dsn, source_files, destination, outside, *, maintenance=False, object_path=None, extra_files=None,
           capture=None, ignore=None, owners=False):
    if not maintenance:
        raise ValueError('stop application, worker and file writes; maintenance acknowledgement required')
    start = time.monotonic()
    source_files, destination, outside = map(lambda p: Path(p).resolve(), (source_files, destination, outside))
    if not source_files.is_dir() or source_files.is_symlink() or source_files.is_junction():
        raise ValueError('a real file storage root is required')
    if any(a == b or a in b.parents or b in a.parents for a, b in
           ((source_files, destination), (source_files, outside), (destination, outside))):
        raise ValueError('storage, backup and outside destinations must be separate')
    destination.mkdir(parents=True, exist_ok=False)
    with psycopg.connect(dsn) as c:
        c.execute('set transaction isolation level repeatable read, read only')
        snapshot = c.execute('select pg_export_snapshot()').fetchone()[0]
        when = c.execute('select transaction_timestamp()').fetchone()[0]
        scopes = catalog(c)
        manifest = {'version': 1, 'captured_at': when.isoformat(), 'schema': schema_signature(c),
                    'scopes': scopes, 'rpo_seconds': RPO_SECONDS, 'rto_seconds': RTO_SECONDS}
        if capture:
            manifest.update(capture(destination, c))
        # Owners only where the restore runs as the cluster's superuser (self-host); hosted has none.
        pg('pg_dump', dsn, '--format=custom', *NOT_KEPT, *(() if owners else ('--no-owner',)), '--snapshot=' + snapshot,
           '--file=' + str(destination / 'database.dump'))
        rowdir = destination / 'rows'
        rowdir.mkdir()
        for table in scopes:
            rows = [r[0] for r in c.execute(sql.SQL('select to_jsonb(t) from {} t').format(ident(table)))]
            (rowdir / (table + '.json')).write_text(json.dumps(rows, ensure_ascii=True), encoding='utf-8')
        objects = [r[0] for r in c.execute('select to_jsonb(o) from storage.objects o')]
        (rowdir / 'storage.objects.json').write_text(json.dumps(objects), encoding='utf-8')
        before = files(source_files, ignore=ignore)
        manifest['files'] = {str(number): name for number, name in enumerate(before, 1)}
        (destination / 'files').mkdir()
        for number, name in manifest['files'].items():
            shutil.copy2(source_files / name, destination / 'files' / number)
        if files(source_files, ignore=ignore) != before or files(destination / 'files') != {n: before[name] for n, name in manifest['files'].items()}:
            raise ValueError('file storage changed during backup')
        # Storage metadata and bytes must agree. Unreferenced files are still backed up in full.
        for row in objects:
            name = object_path(row) if object_path else f"{row['bucket_id']}/{row['name']}"
            path_in(source_files, name)
            if name not in before:
                raise ValueError('storage metadata names a missing file')
        for name, source in (extra_files or {}).items():
            target = path_in(destination, name)
            if target.exists():
                raise ValueError('backup extra file would replace existing data')
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        manifest['hashes'] = files(destination)
        manifest['seconds'] = round(time.monotonic() - start, 3)
        (destination / 'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    sync_tree(destination)
    verify(destination)
    # Only publish an outside copy after its complete contents validate.
    outside.parent.mkdir(parents=True, exist_ok=True)
    pending = outside.with_name(outside.name + '.partial-' + uuid.uuid4().hex)
    shutil.copytree(destination, pending)
    sync_tree(pending)
    verify(pending)
    if outside.exists():
        raise ValueError('outside destination already exists')
    publish(pending, outside)
    return {'seconds': manifest['seconds'], 'files': len(before), 'tables': len(scopes), 'outside_verified': True}


TOC_ENTRY = r'^\d+; \d+ \d+ '


def event_triggers_first(dump, folder):
    """Two pg_restore lists, or None: the event triggers with their functions and schemas, then everything else.

    A database image may complete an extension through an event trigger while the extension is created
    (Supabase: pg_graphql's public wrapper, which then belongs to the extension). pg_restore always creates
    event triggers in its last pass, whatever the list order, so they are restored first, on their own."""
    toc = pg('pg_restore', '', '--list', dump).decode('utf-8').splitlines()
    triggers = [line for line in toc if re.match(TOC_ENTRY + 'EVENT TRIGGER ', line)]
    if not triggers:
        return None
    only = Path(folder) / 'event-triggers.list'
    only.write_text(''.join(line + '\n' for line in triggers), encoding='utf-8')
    script = pg('pg_restore', '', '--use-list=' + str(only), '--file=-', dump).decode('utf-8')
    first = []
    for name in sorted(set(re.findall(r'EXECUTE FUNCTION ([\w"]+)\.([\w"]+)\(', script))):
        schema, function = (part.strip('"') for part in name)
        first += [line for line in toc if line not in first and (
            re.match(TOC_ENTRY + 'SCHEMA - ' + re.escape(schema) + ' ', line)
            or re.match(TOC_ENTRY + 'FUNCTION ' + re.escape(schema) + ' ' + re.escape(function) + r'\(', line))]
    first = [line for line in toc if line in first] + triggers
    lists = (Path(folder) / 'event-triggers-first.list', Path(folder) / 'everything-else.list')
    lists[0].write_text(''.join(line + '\n' for line in first), encoding='utf-8')
    lists[1].write_text(''.join(line + '\n' for line in toc if line not in first), encoding='utf-8')
    return lists


def full_restore(dsn, folder, target_files, *, incident_at=None, owners=False):
    start = time.monotonic()
    folder, target_files = Path(folder).resolve(), Path(target_files).resolve()
    m = verify(folder)
    if target_files.exists():
        raise ValueError('full restore requires a new file destination')
    with psycopg.connect(dsn) as c:
        if c.execute("select count(*) from pg_class t join pg_namespace n on n.oid=t.relnamespace "
                     "where n.nspname not in ('pg_catalog','information_schema') and n.nspname not like 'pg_toast%%' "
                     "and t.relkind in ('r','p')").fetchone()[0]:
            raise ValueError('full restore requires an empty database')
    # Roles must be provisioned by the installer/provider. Never restore cluster-wide passwords.
    # With owners (the self-host superuser), the copy is exact: the image's event triggers first, as it was built.
    # The target is a new, empty database: a failure between the two lists leaves nothing live behind.
    with tempfile.TemporaryDirectory() as work:
        order = event_triggers_first(folder / 'database.dump', work) if owners else None
        for selection in (order or [None]):
            pg('pg_restore', dsn, '--single-transaction', '--exit-on-error', *(() if owners else ('--no-owner',)),
               *(('--use-list=' + str(selection),) if selection else ()),
               '--dbname=' + conninfo_to_dict(dsn)['dbname'], folder / 'database.dump')
    stored = stored_files(m)
    target_files.mkdir(parents=True)
    for name, (number, _) in stored.items():
        place = path_in(target_files, name)
        place.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(folder / 'files' / number, place)
    sync_tree(target_files)
    if files(target_files) != {name: seen for name, (_, seen) in stored.items()}:
        raise ValueError('restored files differ')
    elapsed = time.monotonic() - start
    incident = incident_at or datetime.now(timezone.utc)
    loss = max(0, (incident - datetime.fromisoformat(m['captured_at'])).total_seconds())
    return {'seconds': round(elapsed, 3), 'data_loss_seconds': round(loss, 3),
            'rto_pass': elapsed <= RTO_SECONDS, 'rpo_pass': loss <= RPO_SECONDS}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument('action', choices=['backup', 'verify', 'restore'])
    p.add_argument('--backup', required=True, type=Path)
    p.add_argument('--files', type=Path)
    p.add_argument('--outside', type=Path)
    p.add_argument('--maintenance', action='store_true')
    a = p.parse_args(argv)
    try:
        dsn = os.environ.get('KALMEX_RECOVERY_DSN', '')
        if a.action == 'verify':
            verify(a.backup)
            result = {'verified': True}
        elif a.action == 'backup':
            result = create(dsn, a.files, a.backup, a.outside, maintenance=a.maintenance)
        else:
            result = full_restore(dsn, a.backup, a.files)
        print(json.dumps(result))
        return 1 if result.get('rpo_pass') is False or result.get('rto_pass') is False else 0
    except Exception as exc:
        # No exception string: provider errors and paths can contain credentials or business data.
        print(json.dumps({'failed': True, 'kind': type(exc).__name__}))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
