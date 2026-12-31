"""Self-host database inventory, sealed as a file in the recovery manifest."""
import json
from pathlib import Path
import re

from psycopg import sql

from db.migrate import known_versions, missing_files
from tools.recovery.backup import LEFT_OUT
from tools.self_host import restore_messages as messages

INVENTORY = 'database-inventory.json'
REQUIRED = {('auth', 'users'), ('auth', 'sessions'), ('storage', 'objects'),
            ('public', 'workspaces'), ('supabase_migrations', 'schema_migrations')}


def schemas(conn):
    return {name for (name,) in conn.execute("""
        select nspname from pg_namespace
        where nspname <> 'information_schema' and left(nspname, 3) <> 'pg_'
    """)}


def tables(conn):
    return {(schema, name) for schema, name in conn.execute("""
        select n.nspname, t.relname from pg_class t
        join pg_namespace n on n.oid = t.relnamespace
        where t.relkind in ('r', 'p') and n.nspname <> 'information_schema'
        and left(n.nspname, 3) <> 'pg_'
    """)}


def read(conn):
    """The rows a backup holds of every table: none of one whose rows it leaves out, however many stand in it now."""
    counts = {}
    for table in sorted(tables(conn)):
        if table in LEFT_OUT:
            counts[table] = 0
            continue
        query = sql.SQL('select count(*) from only {}').format(sql.Identifier(*table))
        counts[table] = conn.execute(query).fetchone()[0]
    return schemas(conn), counts


def key_columns(conn, table):
    return [name for (name,) in conn.execute("""
        select a.attname from pg_index i
        join pg_class c on c.oid = i.indrelid
        join pg_namespace n on n.oid = c.relnamespace
        join pg_attribute a on a.attrelid = c.oid and a.attnum = any(i.indkey)
        where n.nspname = %s and c.relname = %s and i.indisprimary
        order by array_position(i.indkey::int2[], a.attnum)
    """, table)]


def key_digest(conn, table):
    # The primary key values in key order (the whole row when there is no key): proves the same rows
    # are there after a restart, upgrade or restore, and holds no row data.
    columns = key_columns(conn, table)
    if columns:
        names = sql.SQL(', ').join(map(sql.Identifier, columns))
        value, order = sql.SQL('row({})::text').format(names), names
    else:
        value = order = sql.SQL('t::text')
    query = sql.SQL("select md5(coalesce(string_agg({}, ',' order by {}), '')) from only {} t").format(
        value, order, sql.Identifier(*table))
    return conn.execute(query).fetchone()[0]


def write(path, conn):
    schema_names, counts = read(conn)
    path.write_text(json.dumps({'version': 1, 'schemas': sorted(schema_names),
                                'tables': [[*table, count] for table, count in counts.items()],
                                'keys': [[*table, key_digest(conn, table)] for table in counts if table not in LEFT_OUT]}),
                    encoding='utf-8')


def load(folder, manifest):
    if INVENTORY not in manifest['hashes']:
        raise messages.BackupRefusal(messages.MANIFEST)
    try:
        data = json.loads((Path(folder) / INVENTORY).read_text(encoding='utf-8'))
        schema_names = data['schemas']
        entries = data['tables']
        if (data['version'] != 1 or not isinstance(schema_names, list)
                or any(not isinstance(name, str) or not name for name in schema_names)
                or len(set(schema_names)) != len(schema_names) or not isinstance(entries, list)):
            raise ValueError
        counts = {}
        for entry in entries:
            schema, table, count = entry
            if (not isinstance(entry, list) or schema not in schema_names
                    or not isinstance(table, str) or not table or type(count) is not int or count < 0
                    or (schema, table) in counts):
                raise ValueError
            # a backup made by an earlier version counted these rows, although its archive never held them
            counts[schema, table] = 0 if (schema, table) in LEFT_OUT else count
    except (OSError, ValueError, TypeError, KeyError):
        raise messages.BackupRefusal(messages.MANIFEST) from None
    return set(schema_names), counts


def require_structure(backup, required_schemas, required_tables):
    schema_names, counts = backup
    if required_schemas - schema_names:
        raise messages.BackupRefusal(messages.SCHEMA)
    if required_tables - counts.keys():
        raise messages.BackupRefusal(messages.TABLE)


def check_version(manifest):
    signature = manifest.get('schema')
    if not isinstance(signature, str):
        raise messages.BackupRefusal(messages.MANIFEST)
    versions = signature.split(',')
    if versions != sorted(set(versions)) or any(not re.fullmatch(r'\d{14}', version) for version in versions):
        raise messages.BackupRefusal(messages.VERSION)
    head = versions[-1]
    if ('migration_head' in manifest or 'release' in manifest) and (
            manifest.get('migration_head') != head or not isinstance(manifest.get('release'), str)
            or not manifest['release']):
        raise messages.BackupRefusal(messages.MANIFEST)
    installed = known_versions()
    if head > installed[-1]:
        raise messages.BackupRefusal(messages.NEWER)
    if versions != [version for version in installed if version <= head] or missing_files(versions):
        raise messages.BackupRefusal(messages.VERSION)
    return head < installed[-1]


def check_restored(conn, expected, signature):
    actual = read(conn)
    require_structure(actual, expected[0], expected[1].keys())
    if actual[0] != expected[0] or actual[1].keys() != expected[1].keys():
        raise messages.BackupRefusal(messages.CONTENTS)
    if actual[1] != expected[1]:
        raise messages.BackupRefusal(messages.ROWS)
    versions = {version for (version,) in conn.execute('select version from supabase_migrations.schema_migrations')}
    if versions != set(signature.split(',')):
        raise messages.BackupRefusal(messages.VERSION)
