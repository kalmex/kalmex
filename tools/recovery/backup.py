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
from psycopg.types.json import Jsonb

from backend.services.backup_integrity import digest, files, path_in, verify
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


def object_belongs(name, workspace):
    # Matches the layouts in the storage policies, never a substring of another business id.
    parts = name.split('/')
    return parts[0] == workspace or (len(parts) >= 3 and parts[0] in ('sources', 'email-images') and parts[1] == workspace)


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
        shutil.copytree(source_files, destination / 'files', ignore=ignore)
        if files(source_files, ignore=ignore) != before or files(destination / 'files') != before:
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
    shutil.copytree(folder / 'files', target_files)
    sync_tree(target_files)
    if files(target_files) != files(folder / 'files'):
        raise ValueError('restored files differ')
    elapsed = time.monotonic() - start
    incident = incident_at or datetime.now(timezone.utc)
    loss = max(0, (incident - datetime.fromisoformat(m['captured_at'])).total_seconds())
    return {'seconds': round(elapsed, 3), 'data_loss_seconds': round(loss, 3),
            'rto_pass': elapsed <= RTO_SECONDS, 'rpo_pass': loss <= RPO_SECONDS}


def validate_foreign_keys(c):
    """Recheck every FK after offline replica-mode loading, including references from other businesses."""
    for child, parent, cols, refs, match in c.execute("""
      select f.conrelid::regclass::text,f.confrelid::regclass::text,
        array(select a.attname from unnest(f.conkey) with ordinality k(num,n)
          join pg_attribute a on a.attrelid=f.conrelid and a.attnum=k.num order by k.n),
        array(select a.attname from unnest(f.confkey) with ordinality k(num,n)
          join pg_attribute a on a.attrelid=f.confrelid and a.attnum=k.num order by k.n),f.confmatchtype
      from pg_constraint f where f.contype='f'""").fetchall():
        child = child if '.' in child else 'public.' + child
        parent = parent if '.' in parent else 'public.' + parent
        nonnull = sql.SQL(' and ').join(sql.SQL('c.{} is not null').format(sql.Identifier(k)) for k in cols)
        equality = sql.SQL(' and ').join(sql.SQL('p.{}=c.{}').format(sql.Identifier(v), sql.Identifier(k)) for k, v in zip(cols, refs))
        query = sql.SQL('select exists(select 1 from {} c where {} and not exists(select 1 from {} p where {}))').format(
            ident(child), nonnull, ident(parent), equality)
        if c.execute(query).fetchone()[0]:
            raise ValueError('restore would break a foreign key')
        if match == 'f':
            anynull = sql.SQL(' or ').join(sql.SQL('c.{} is null').format(sql.Identifier(k)) for k in cols)
            anyvalue = sql.SQL(' or ').join(sql.SQL('c.{} is not null').format(sql.Identifier(k)) for k in cols)
            if c.execute(sql.SQL('select exists(select 1 from {} c where ({}) and ({}))').format(
                    ident(child), anynull, anyvalue)).fetchone()[0]:
                raise ValueError('restore would break a full-match foreign key')


def insert_rows(c, table, rows):
    if not rows:
        return
    cols = [r[0] for r in c.execute('select attname from pg_attribute where attrelid=%s::regclass '
                                  "and attnum>0 and not attisdropped and attgenerated='' order by attnum", (table,))]
    columns = sql.SQL(',').join(map(sql.Identifier, cols))
    c.execute(sql.SQL('insert into {} ({}) overriding system value select {} from jsonb_populate_recordset(null::{},%s)').format(
        ident(table), columns, columns, ident(table)), (Jsonb(rows),))


def workspace_restore(dsn, folder, target_files, workspace, *, maintenance=False, before_backup=None):
    if not maintenance or before_backup is None:
        raise ValueError('maintenance and a verified pre-restore backup are required')
    before_manifest = verify(before_backup)
    start = time.monotonic()
    workspace = str(uuid.UUID(workspace))
    folder, target_files = Path(folder).resolve(), Path(target_files).resolve()
    m = verify(folder)
    if (datetime.now(timezone.utc) - datetime.fromisoformat(before_manifest['captured_at'])).total_seconds() > RPO_SECONDS:
        raise ValueError('pre-restore backup is too old')
    if not target_files.is_dir():
        raise ValueError('file storage root is required')
    old_files = files(target_files)
    changed_files = {}
    try:
        with psycopg.connect(dsn) as c:
            c.execute('set transaction isolation level serializable')
            scopes = catalog(c)
            if scopes != m['scopes'] or schema_signature(c) != m['schema']:
                raise ValueError('backup schema differs; migrate a scratch restore first')
            # Lock all scoped tables: never race the application or another restore.
            c.execute(sql.SQL('lock table {} in access exclusive mode').format(sql.SQL(',').join(map(ident, scopes))))
            c.execute('lock table storage.objects in access exclusive mode')
            payload = {}
            for table, column in scopes.items():
                rows = json.loads(path_in(folder, 'rows/' + table + '.json').read_text(encoding='utf-8'))
                payload[table] = [r for r in rows if str(r.get(column)) == workspace]
            if len(payload['public.workspaces']) != 1:
                raise ValueError('business is absent from backup')
            # Refuse a mistaken pre-backup from another instance or stale file tree.
            if before_manifest['schema'] != schema_signature(c) or files(Path(before_backup) / 'files') != old_files:
                raise ValueError('pre-restore backup does not match current storage')
            for table in scopes:
                current = [r[0] for r in c.execute(sql.SQL('select to_jsonb(t) from {} t').format(ident(table)))]
                saved = json.loads(path_in(before_backup, 'rows/' + table + '.json').read_text(encoding='utf-8'))
                if sorted(map(lambda r: json.dumps(r, sort_keys=True), current)) != sorted(map(lambda r: json.dumps(r, sort_keys=True), saved)):
                    raise ValueError('database changed after pre-restore backup')
            current_objects = [r[0] for r in c.execute('select to_jsonb(o) from storage.objects o')]
            archived_objects = json.loads((folder / 'rows/storage.objects.json').read_text())
            known_workspaces = {str(r[0]) for r in c.execute('select id from public.workspaces')}
            known_workspaces.update(str(r['id']) for r in json.loads((folder / 'rows/public.workspaces.json').read_text()))
            if any(not any(object_belongs(r['name'], ws) for ws in known_workspaces)
                   for r in current_objects + archived_objects):
                raise ValueError('unscoped legacy files require an ownership map before a business restore')
            old_objects = [r for r in current_objects if object_belongs(r['name'], workspace)]
            new_objects = [r for r in archived_objects if object_belongs(r['name'], workspace)]
            c.execute("set local session_replication_role='replica'")
            for table, column in scopes.items():
                c.execute(sql.SQL('delete from {} where {}=%s').format(ident(table), sql.Identifier(column)), (workspace,))
            for table, rows in payload.items():
                insert_rows(c, table, rows)
            for row in old_objects:
                c.execute('delete from storage.objects where id=%s', (row['id'],))
            insert_rows(c, 'storage.objects', new_objects)
            validate_foreign_keys(c)
            owners = c.execute("select count(*) from public.workspace_members where workspace_id=%s and role='owner'", (workspace,)).fetchone()[0]
            if not owners:
                raise ValueError('restored business must have an owner')
            wanted = {f"{r['bucket_id']}/{r['name']}" for r in new_objects}
            for name in wanted | {f"{r['bucket_id']}/{r['name']}" for r in old_objects}:
                p = path_in(target_files, name)
                changed_files[name] = p.read_bytes() if p.exists() else None
                if name in wanted:
                    p.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(path_in(folder / 'files', name), p)
                    sync_file(p)
                elif p.exists():
                    p.unlink()
                sync_directory(p.parent)
            # Identity sequences stay at today's value. They must never be rewound for one business.
    except BaseException:
        for name, data in changed_files.items():
            p = path_in(target_files, name)
            if data is None:
                p.unlink(missing_ok=True)
            else:
                p.write_bytes(data)
        raise
    elapsed = time.monotonic() - start
    return {'seconds': round(elapsed, 3), 'tables': len(payload), 'rto_pass': elapsed <= RTO_SECONDS}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument('action', choices=['backup', 'verify', 'restore', 'restore-workspace'])
    p.add_argument('--backup', required=True, type=Path)
    p.add_argument('--files', type=Path)
    p.add_argument('--outside', type=Path)
    p.add_argument('--workspace')
    p.add_argument('--before-backup', type=Path)
    p.add_argument('--maintenance', action='store_true')
    a = p.parse_args(argv)
    try:
        dsn = os.environ.get('KALMEX_RECOVERY_DSN', '')
        if a.action == 'verify':
            verify(a.backup)
            result = {'verified': True}
        elif a.action == 'backup':
            result = create(dsn, a.files, a.backup, a.outside, maintenance=a.maintenance)
        elif a.action == 'restore':
            result = full_restore(dsn, a.backup, a.files)
        else:
            result = workspace_restore(dsn, a.backup, a.files, a.workspace,
                                       maintenance=a.maintenance, before_backup=a.before_backup)
        print(json.dumps(result))
        return 1 if result.get('rpo_pass') is False or result.get('rto_pass') is False else 0
    except Exception as exc:
        # No exception string: provider errors and paths can contain credentials or business data.
        print(json.dumps({'failed': True, 'kind': type(exc).__name__}))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
