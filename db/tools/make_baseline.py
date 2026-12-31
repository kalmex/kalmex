"""Write the baseline: the schema that every migration together produces, as one file an empty database starts from.

    python db/tools/make_baseline.py            (writes supabase/baseline; needs only the PostgreSQL programs)

Replaying every migration on a new installation creates and replaces most functions several times over. The baseline
holds only the end result: schema, functions, rules, triggers, rights and the rows the migrations themselves create.
db/migrate.py loads it into an empty database; a database that already has a history never sees it.

The tool builds two databases on a throwaway cluster, one from the files and one from the baseline it made, and
compares everything PostgreSQL knows about them (catalogue()). Any difference and nothing is written. The output has
no date and no random value: the same migrations give the same bytes.

Keep UPGRADE_FROM fixed. The archive retains every migration after that version, even when it is covered by
the new baseline. Older installations can then apply the files they still need.

Rights are written in full, as the hosted platform gives them. The database image for self-hosting gives its API roles
more on every new object; an installation made from the baseline does not keep that surplus.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from db import migrate  # noqa: E402
from db.cluster import EXE, Cluster, find_bin  # noqa: E402

OUT = ROOT / 'supabase' / 'baseline'
ARCHIVE_RULES = ROOT / 'supabase' / 'migrations' / '.gitattributes'
SCHEMAS = ('public', 'kalmex_private', 'kalmex_release')     # the schemas the migrations own
# the roles the platform's default rights name, beside everyone
API_ROLES = ('anon', 'authenticated', 'service_role')
# rows that depend on the server they are made on, with the call that makes them
MADE_ON_THE_SERVER = {'kalmex_private.zone_names': 'select kalmex_private.refresh_zone_names();'}

HEAD = """\
-- The Kalmex database as migrations {first} to {last} leave it ({count} files), for an empty database only.
-- Made by db/tools/make_baseline.py: never edit it by hand. db/migrate.py loads it in one transaction and records
-- the files it stands for (the list beside it).

set local check_function_bodies = false;
set local client_min_messages = warning;
create extension if not exists vector with schema public;
select pg_catalog.set_config('search_path', '', true);

"""

# A platform gives its API roles rights on every new object, and PostgreSQL gives everyone every new function. What
# an object may be used for is listed below in full, so nothing given on creation may stay.
NO_RIGHTS_YET = """
do $rights$
declare
  item record;
begin
  for item in
    select format('%s %s', case c.relkind when 'S' then 'sequence' else 'table' end, c.oid::regclass) as target
    from pg_catalog.pg_class c
    where c.relnamespace = any (array[{schemas}]::regnamespace[]) and c.relkind in ('r', 'p', 'v', 'm', 'S')
      and not exists (select 1 from pg_catalog.pg_depend d
                      where d.classid = 'pg_catalog.pg_class'::regclass and d.objid = c.oid and d.deptype = 'e')
    union all
    select format('routine %s', p.oid::regprocedure)
    from pg_catalog.pg_proc p
    where p.pronamespace = any (array[{schemas}]::regnamespace[])
      and not exists (select 1 from pg_catalog.pg_depend d
                      where d.classid = 'pg_catalog.pg_proc'::regclass and d.objid = p.oid and d.deptype = 'e')
  loop
    execute format('revoke all on %s from public, {roles}', item.target);
  end loop;
end $rights$;
"""

OURS = """
  n.nspname !~ '^pg_' and n.nspname <> 'information_schema'
  and not exists (select 1 from pg_depend e where e.classid = '{cat}'::regclass and e.objid = {oid} and e.deptype = 'e')
"""


def ours(cat, oid):
    return OURS.format(cat=cat, oid=oid)


RIGHTS = """
  select coalesce(string_agg(format('%s=%s%s', r.who, r.what, case when r.is_grantable then '*' else '' end), ','
                             order by r.who, r.what), 'none')
  from (select case when a.grantee = 0 then 'public' else a.grantee::regrole::text end as who,
               a.privilege_type as what, a.is_grantable
        from aclexplode(coalesce({acl}, acldefault('{kind}', {owner}))) a) r
"""


def rights(acl, kind, owner):
    return RIGHTS.format(acl=acl, kind=kind, owner=owner)


# everything PostgreSQL keeps about a database, as (what, name, definition): the proof that two are the same
CATALOGUE = f"""
select 'schema' as what, n.nspname::text as name,
       concat_ws(' | ', n.nspowner::regrole, ({rights('n.nspacl', 'n', 'n.nspowner')}), obj_description(n.oid, 'pg_namespace')) as definition
from pg_namespace n where {ours('pg_namespace', 'n.oid')}
union all
select 'relation', c.oid::regclass::text,
       concat_ws(' | ', c.relkind, c.relpersistence, c.relowner::regrole, array_to_string(c.reloptions, ','),
                 'rls ' || c.relrowsecurity || ' ' || c.relforcerowsecurity, 'identity ' || c.relreplident::text,
                 (select r from ({rights('c.relacl', 'r', 'c.relowner')}) x(r)),
                 obj_description(c.oid, 'pg_class'), case when c.relkind in ('v', 'm') then pg_get_viewdef(c.oid) end,
                 pg_get_partkeydef(c.oid))
from pg_class c join pg_namespace n on n.oid = c.relnamespace
where c.relkind in ('r', 'p', 'v', 'm', 'f') and {ours('pg_class', 'c.oid')}
union all
select 'column', c.oid::regclass || '.' || a.attname,
       concat_ws(' | ', row_number() over (partition by c.oid order by a.attnum), format_type(a.atttypid, a.atttypmod),
                 'not null ' || a.attnotnull, pg_get_expr(d.adbin, d.adrelid), 'identity ' || a.attidentity::text,
                 'generated ' || a.attgenerated::text, 'storage ' || a.attstorage::text, a.attcollation::regcollation,
                 case when a.attacl is not null then ({rights('a.attacl', 'c', 'c.relowner')}) end,
                 col_description(c.oid, a.attnum))
from pg_attribute a join pg_class c on c.oid = a.attrelid join pg_namespace n on n.oid = c.relnamespace
left join pg_attrdef d on d.adrelid = a.attrelid and d.adnum = a.attnum
where a.attnum > 0 and not a.attisdropped and c.relkind in ('r', 'p', 'v', 'm', 'f') and {ours('pg_class', 'c.oid')}
union all
select 'constraint', coalesce(nullif(k.conrelid, 0)::regclass::text, k.contypid::regtype::text) || '.' || k.conname,
       concat_ws(' | ', pg_get_constraintdef(k.oid), 'valid ' || k.convalidated, obj_description(k.oid, 'pg_constraint'))
from pg_constraint k join pg_namespace n on n.oid = k.connamespace
where {ours('pg_constraint', 'k.oid')}
union all
select 'index', i.indexrelid::regclass::text,
       concat_ws(' | ', pg_get_indexdef(i.indexrelid), 'valid ' || i.indisvalid, 'clustered ' || i.indisclustered,
                 obj_description(i.indexrelid, 'pg_class'))
from pg_index i join pg_class c on c.oid = i.indexrelid join pg_namespace n on n.oid = c.relnamespace
where {ours('pg_class', 'c.oid')}
union all
-- unique indexes are checked, and foreign keys followed, in the order they were made: it decides which one answers
select 'index order', i.indrelid::regclass::text, string_agg(i.indexrelid::regclass::text, ', ' order by i.indexrelid)
from pg_index i join pg_class c on c.oid = i.indrelid join pg_namespace n on n.oid = c.relnamespace
where {ours('pg_class', 'c.oid')} group by i.indrelid
union all
select 'foreign key order', side.rel::regclass::text,
       string_agg(k.conrelid::regclass || '.' || k.conname, ', ' order by k.oid)
from pg_constraint k join pg_namespace n on n.oid = k.connamespace
cross join lateral (select k.conrelid as rel union select k.confrelid) side
where k.contype = 'f' and {ours('pg_constraint', 'k.oid')} group by side.rel
union all
select 'sequence', c.oid::regclass::text,
       concat_ws(' | ', c.relowner::regrole, s.seqtypid::regtype, s.seqstart, s.seqincrement, s.seqmax, s.seqmin,
                 s.seqcache, s.seqcycle, 'at ' || pg_sequence_last_value(c.oid), ({rights('c.relacl', 's', 'c.relowner')}),
                 (select 'owned by ' || a.attrelid::regclass || '.' || a.attname
                  from pg_depend d join pg_attribute a on a.attrelid = d.refobjid and a.attnum = d.refobjsubid
                  where d.classid = 'pg_class'::regclass and d.objid = c.oid and d.deptype in ('a', 'i')
                    and d.refclassid = 'pg_class'::regclass))
from pg_sequence s join pg_class c on c.oid = s.seqrelid join pg_namespace n on n.oid = c.relnamespace
where {ours('pg_class', 'c.oid')}
union all
select 'function', p.oid::regprocedure::text,
       concat_ws(' | ', p.proowner::regrole, ({rights('p.proacl', 'f', 'p.proowner')}),
                 case when p.prokind in ('f', 'p') then pg_get_functiondef(p.oid) end, obj_description(p.oid, 'pg_proc'))
from pg_proc p join pg_namespace n on n.oid = p.pronamespace where {ours('pg_proc', 'p.oid')}
union all
select 'rule', p.polrelid::regclass || '.' || p.polname,
       concat_ws(' | ', p.polcmd, p.polpermissive,
                 (select string_agg(case when r = 0 then 'public' else r::regrole::text end, ',' order by r::regrole::text)
                  from unnest(p.polroles) r),
                 'using ' || pg_get_expr(p.polqual, p.polrelid), 'check ' || pg_get_expr(p.polwithcheck, p.polrelid),
                 obj_description(p.oid, 'pg_policy'))
from pg_policy p
union all
select 'trigger', t.tgrelid::regclass || '.' || t.tgname,
       concat_ws(' | ', pg_get_triggerdef(t.oid), t.tgenabled, obj_description(t.oid, 'pg_trigger'))
from pg_trigger t where not t.tgisinternal
union all
select 'type', t.oid::regtype::text,
       concat_ws(' | ', t.typtype, t.typowner::regrole, ({rights('t.typacl', 'T', 't.typowner')}),
                 format_type(nullif(t.typbasetype, 0), t.typtypmod), t.typnotnull, t.typdefault,
                 (select string_agg(e.enumlabel, ',' order by e.enumsortorder) from pg_enum e where e.enumtypid = t.oid),
                 obj_description(t.oid, 'pg_type'))
from pg_type t join pg_namespace n on n.oid = t.typnamespace
where t.typtype in ('e', 'd', 'r') and {ours('pg_type', 't.oid')}
union all
select 'default rights', coalesce(nullif(d.defaclnamespace, 0)::regnamespace::text, 'any schema') || ' ' || d.defaclobjtype::text || ' of ' || d.defaclrole::regrole,
       ({rights('d.defaclacl', 'r', 'd.defaclrole')})
from pg_default_acl d
union all
select 'extension', e.extname, concat_ws(' | ', e.extnamespace::regnamespace, e.extversion) from pg_extension e
union all
select 'event trigger', e.evtname, concat_ws(' | ', e.evtevent, e.evtfoid::regprocedure) from pg_event_trigger e
union all
select 'publication', p.pubname, concat_ws(' | ', p.puballtables, (select string_agg(r.prrelid::regclass::text, ','
       order by r.prrelid::regclass::text) from pg_publication_rel r where r.prpubid = p.oid)) from pg_publication p
union all
select 'statistics', s.oid::regclass::text, pg_get_statisticsobjdef(s.oid) from pg_statistic_ext s
order by 1, 2, 3
"""


def quoted(value) -> str:
    return "'" + value.replace("'", "''") + "'"


def tables_with_rows(conn) -> list[str]:
    names = [n for (n,) in conn.execute("""
        select c.oid::regclass::text from pg_class c join pg_namespace n on n.oid = c.relnamespace
        where c.relkind = 'r' and n.nspname !~ '^pg_' and n.nspname not in ('information_schema', 'supabase_migrations')
        order by n.nspname collate "C", c.relname collate "C" """).fetchall()]
    return [n for n in names if conn.execute(f'select exists (select 1 from {n})').fetchone()[0]]


def seeded_columns(conn, table: str) -> list[tuple[str, str]]:
    """The columns whose values the migrations chose: one filled by a clock or a random default is left to it."""
    return conn.execute("""
        select quote_ident(a.attname), format_type(a.atttypid, a.atttypmod)
        from pg_attribute a left join pg_attrdef d on d.adrelid = a.attrelid and d.adnum = a.attnum
        where a.attrelid = %s::regclass and a.attnum > 0 and not a.attisdropped and a.attgenerated = ''
          and coalesce(pg_get_expr(d.adbin, d.adrelid), '') !~ '(now|clock_timestamp|gen_random_uuid)\\(|CURRENT_'
        order by a.attnum""", (table,)).fetchall()


def rows_of(conn, table: str) -> list[tuple]:
    cols = ', '.join(f'{name}::text' for name, _ in seeded_columns(conn, table))
    return sorted(conn.execute(f'select {cols} from {table}').fetchall(), key=lambda r: [(v is not None, v or '') for v in r])


def catalogue(dsn: str) -> dict:
    """Everything about a database that a migration can change: {(what, name): definition}, its rows included."""
    import psycopg
    out = {}
    with psycopg.connect(dsn) as conn:
        conn.execute("select set_config('search_path', '', true)")
        for what, name, definition in conn.execute(CATALOGUE).fetchall():
            if (what, name) in out:
                raise RuntimeError(f'two entries for {what} {name}')
            out[what, name] = definition
        for table in tables_with_rows(conn):
            out['rows', table] = json.dumps(rows_of(conn, table))
        out['history', 'migrations'] = json.dumps(conn.execute(
            'select version, name from supabase_migrations.schema_migrations order by 1').fetchall()
            if conn.execute("select to_regclass('supabase_migrations.schema_migrations')").fetchone()[0] else [])
    return out


def differences(one: dict, other: dict) -> list[tuple]:
    return [(what, name, one.get((what, name)), other.get((what, name)))
            for what, name in sorted(one.keys() | other.keys()) if one.get((what, name)) != other.get((what, name))]


def read_back(conn, constraint: str, definition: str) -> str:
    """How PostgreSQL writes a check again once it has read it: `a and (b and c)` comes back as `a and b and c`."""
    table, name = constraint.rsplit('.', 1)
    text = definition.split(' | valid ')[0]
    with conn.transaction(force_rollback=True):
        conn.execute(f'alter table {table} drop constraint {name}')
        conn.execute(f'alter table {table} add constraint {name} {text}')
        again = conn.execute('select pg_get_constraintdef(oid) from pg_constraint where conrelid = %s::regclass and '
                             'conname = %s', (table, name)).fetchone()[0]
    return again + definition[len(text):]


def trigger_read_back(conn, trigger: str, definition: str) -> str:
    """The same for the condition of a trigger."""
    table, name = trigger.rsplit('.', 1)
    text = definition.split(' | ')[0]
    with conn.transaction(force_rollback=True):
        conn.execute(f'drop trigger {name} on {table}')
        conn.execute(text)
        again = conn.execute('select pg_get_triggerdef(oid) from pg_trigger where tgrelid = %s::regclass and tgname = %s',
                             (table, name)).fetchone()[0]
    return again + definition[len(text):]


def plain_words(conn):
    """The baseline is read by people who know only what is published. Comments of the older files that point to papers of
    their time are written out here (plain_words.json, kept beside this tool); no line of code changes."""
    path = Path(__file__).with_name('plain_words.json')
    if not path.is_file():
        return
    bodies = {}
    for word in json.loads(path.read_text(encoding='utf-8')):
        if word['kind'] == 'description':
            conn.execute(f"comment on {word['where']} is '{word['new']}'")
        else:
            bodies.setdefault(word['where'], []).append(word)
    without = re.compile(r'[ \t]*--[^\n]*|\n[ \t]*(?=\n)')
    for name, words in bodies.items():
        for (oid, text) in conn.execute('select p.oid, pg_get_functiondef(p.oid) from pg_proc p join pg_namespace n on '
                                        "n.oid = p.pronamespace where n.nspname || '.' || p.proname = %s", (name,)).fetchall():
            new = text
            for word in words:
                old = word['old'] + ('\n' if not word['new'] else '')
                new = new.replace(old, word['new'])
            if without.sub('', new) != without.sub('', text):
                raise SystemExit(f'{name}: plain_words.json would change more than a comment')
            if new != text:
                conn.execute(new)


HEADING = re.compile(r'\n--\n-- Name: ([^\n]*); Type: ([^\n;]*); Schema: ([^\n;]*); [^\n]*\n--\n')


def in_the_order_made(text: str, conn) -> str:
    """pg_dump writes indexes and foreign keys by name. Here they keep the order the migrations made them in."""
    made = {}
    for kinds, rows in (('CONSTRAINT INDEX', conn.execute("""
            select n.nspname, c.relname, null, i.indexrelid::int from pg_index i join pg_class c on c.oid = i.indexrelid
            join pg_namespace n on n.oid = c.relnamespace""")), ('FK CONSTRAINT', conn.execute("""
            select n.nspname, k.conname, c.relname, k.oid::int from pg_constraint k join pg_class c on c.oid = k.conrelid
            join pg_namespace n on n.oid = k.connamespace where k.contype = 'f'"""))):
        for schema, name, table, oid in rows.fetchall():
            made[kinds, schema, f'{table} {name}' if table else name] = oid
    starts = [m.start() for m in HEADING.finditer(text) if m[2] != 'COMMENT']      # a comment stays with its object
    blocks = [text[a:b] for a, b in zip(starts, starts[1:] + [len(text)])]
    places, moved = {}, {}
    for at, block in enumerate(blocks):
        name, kind, schema = HEADING.match(block).groups()
        if kind in ('CONSTRAINT', 'INDEX'):
            group, key = 'CONSTRAINT INDEX', name.split(' ')[-1]          # a constraint is headed "table name"
        elif kind == 'FK CONSTRAINT':
            group, key = kind, name
        else:
            continue
        places.setdefault(group, []).append(at)
        moved.setdefault(group, []).append((made[group, schema, key], block))
    for group, at in places.items():
        for place, (_, block) in zip(at, sorted(moved[group])):
            blocks[place] = block
    return ''.join(blocks)


def dump_schema(bin_dir: Path, dsn: str, conn) -> str:
    """The schema as pg_dump writes it, without its session settings, headings and version lines."""
    with tempfile.TemporaryDirectory(prefix='kalmex-baseline-') as folder:
        out = Path(folder) / 'schema.sql'
        subprocess.run([str(bin_dir / f'pg_dump{EXE}'), '-d', dsn, '--schema-only', '--no-owner', '--no-acl',
                        '--encoding=UTF8', *(f'--schema={s}' for s in SCHEMAS), f'--file={out}'], check=True)
        text = out.read_bytes().decode('utf-8').replace('\r\n', '\n')
    text = text[text.index('\n--\n-- Name: '):]                       # past the settings: ours are in HEAD
    text = re.sub(r'\n*\n--\n-- PostgreSQL database dump complete\n--\n(\n|\\unrestrict [^\n]*\n)*\Z', '\n', text)
    text = in_the_order_made(text, conn)
    text = re.sub(r"(?m)^SET (default_tablespace = ''|default_table_access_method = heap);\n\n?", '', text)
    # the schema every database already has
    text = re.sub(r"(?m)^(CREATE SCHEMA public|COMMENT ON SCHEMA public IS 'standard public schema');\n", '', text)
    text = HEADING.sub('\n', text)
    return re.sub(r'\n{3,}(?=[A-Z])', '\n\n', text).strip('\n') + '\n'


def grants(conn) -> str:
    """Every right beyond the owner's own, objects with the same rights together."""
    lines = []
    found = conn.execute(f"""
        with target as (
          select 1 as step, 'schema' as kind, quote_ident(n.nspname) as name, n.nspacl as acl, 'n' as letter, n.nspowner as owner, '' as cols
          from pg_namespace n where n.nspname = any (%(s)s) and n.nspname <> 'public'
          union all
          select 2, case c.relkind when 'S' then 'sequence' else 'table' end, c.oid::regclass::text, c.relacl,
                 case c.relkind when 'S' then 's' else 'r' end, c.relowner, ''
          from pg_class c join pg_namespace n on n.oid = c.relnamespace
          where n.nspname = any (%(s)s) and c.relkind in ('r', 'p', 'v', 'm', 'S') and {ours('pg_class', 'c.oid')}
          union all
          select 3, 'table', c.oid::regclass::text, a.attacl, 'c', c.relowner, quote_ident(a.attname)
          from pg_attribute a join pg_class c on c.oid = a.attrelid join pg_namespace n on n.oid = c.relnamespace
          where n.nspname = any (%(s)s) and a.attacl is not null and not a.attisdropped and {ours('pg_class', 'c.oid')}
          union all
          select 4, 'routine', p.oid::regprocedure::text, p.proacl, 'f', p.proowner, ''
          from pg_proc p join pg_namespace n on n.oid = p.pronamespace
          where n.nspname = any (%(s)s) and {ours('pg_proc', 'p.oid')})
        select t.step, t.kind, t.name, t.cols, case when a.grantee = 0 then 'public' else a.grantee::regrole::text end,
               a.privilege_type, a.is_grantable
        from target t, aclexplode(coalesce(t.acl, acldefault(t.letter::"char", t.owner))) a
        where a.grantee <> t.owner""", {'s': list(SCHEMAS)}).fetchall()
    held, columns = {}, {}
    for step, kind, name, col, who, what, grantable in found:
        if grantable:
            raise RuntimeError(f'{name}: {who} may pass its right on, which the baseline cannot write')
        if col:
            columns.setdefault((name, who, what), []).append(col)
        else:
            held.setdefault((step, kind, name, who), []).append(what)
    alike = {}
    for (step, kind, name, who), what in held.items():
        alike.setdefault((step, kind, who, ', '.join(sorted(what)).lower()), []).append(name)
    for (step, kind, who, what), names in sorted(alike.items()):
        lines.append(f'grant {what} on {kind}\n  ' + ',\n  '.join(sorted(names)) + f'\n  to {who};')
    by_table = {}
    for (name, who, what), cols in columns.items():
        by_table.setdefault((name, who), []).append(f'{what.lower()} ({", ".join(sorted(cols))})')
    for (name, who), what in sorted(by_table.items()):
        lines.append(f'grant {", ".join(sorted(what))} on table {name} to {who};')
    return '\n'.join(lines) + '\n'


def default_rights(conn) -> str:
    """What the API roles get on an object a later migration creates: the hosted platform's rule, on every platform."""
    if odd := conn.execute("select 1 from pg_default_acl where defaclnamespace <> 'public'::regnamespace").fetchall():
        raise RuntimeError(f'default rights outside public: {odd}')
    lines = []
    for letter, kind in (('r', 'tables'), ('S', 'sequences'), ('f', 'functions')):
        lines.append(f'alter default privileges in schema public revoke all on {kind} from {", ".join(API_ROLES)};')
        for who, what in conn.execute("""
                select a.grantee::regrole::text, string_agg(lower(a.privilege_type), ', ' order by a.privilege_type)
                from pg_default_acl d, aclexplode(d.defaclacl) a
                where d.defaclobjtype = %s and a.grantee <> d.defaclrole group by 1 order by 1""", (letter,)).fetchall():
            lines.append(f'alter default privileges in schema public grant {what} on {kind} to {who};')
    return '\n'.join(lines) + '\n'


def platform_rules(conn) -> str:
    """Our row rules on the platform's own tables (stored files)."""
    out = []
    for name, table, permissive, roles, cmd, using, check in conn.execute("""
            select quote_ident(policyname), format('%%I.%%I', schemaname, tablename), permissive,
                   array_to_string(roles, ', '), cmd, qual, with_check
            from pg_policies where schemaname <> all (%s) order by 2, 1""", (list(SCHEMAS),)).fetchall():
        out.append(f'create policy {name} on {table} as {permissive.lower()} for {cmd.lower()} to {roles}'
                   + (f'\n  using ({using})' if using else '') + (f'\n  with check ({check})' if check else '') + ';')
    return '\n'.join(out) + '\n'


def platform_triggers(conn) -> str:
    """The triggers the migrations put on the platform's own tables (the sign-in service's accounts)."""
    rows = conn.execute("""
        select pg_catalog.pg_get_triggerdef(t.oid) from pg_catalog.pg_trigger t
        join pg_catalog.pg_class c on c.oid = t.tgrelid join pg_catalog.pg_proc p on p.oid = t.tgfoid
        where not t.tgisinternal and p.pronamespace = any (%s::regnamespace[])
          and not c.relnamespace = any (%s::regnamespace[]) order by t.oid""", (list(SCHEMAS), list(SCHEMAS))).fetchall()
    return '\n'.join(f'{row[0]};' for row in rows)


def seed_rows(conn) -> str:
    out = []
    for table in tables_with_rows(conn):
        if table in MADE_ON_THE_SERVER:
            out.append(MADE_ON_THE_SERVER[table])
            continue
        cols = seeded_columns(conn, table)
        rows = rows_of(conn, table)
        used = [i for i in range(len(cols)) if any(r[i] is not None for r in rows)]
        lines = ['(' + ', '.join('null' if r[i] is None else quoted(r[i]) for i in used) + ')' for r in rows]
        out.append(f'insert into {table} ({", ".join(cols[i][0] for i in used)}) values\n  ' + ',\n  '.join(lines)
                   + ('\n  on conflict do nothing;' if table.split('.')[0] not in SCHEMAS else ';'))
    return '\n\n'.join(out) + '\n'


def compose(bin_dir: Path, dsn: str, migrations: list) -> str:
    import psycopg
    with psycopg.connect(dsn) as conn:
        conn.execute("select set_config('search_path', '', true)")
        parts = [
            HEAD.format(first=migrations[0].version, last=migrations[-1].version, count=len(migrations)),
            dump_schema(bin_dir, dsn, conn),
            NO_RIGHTS_YET.format(schemas=', '.join(quoted(s) for s in SCHEMAS), roles=', '.join(API_ROLES)),
            '\n', grants(conn), '\n', default_rights(conn), '\n', platform_rules(conn), '\n', platform_triggers(conn), '\n\n',
            seed_rows(conn),
        ]
    return ''.join(parts)


def compare(files_dsn: str, baseline_dsn: str) -> list[tuple]:
    """What differs between a database made from the files and one made from the baseline."""
    import psycopg
    found = differences(catalogue(files_dsn), catalogue(baseline_dsn))
    with psycopg.connect(baseline_dsn) as conn:
        return [(what, name, a, b) for what, name, a, b in found
                if not (a and b and (what == 'constraint' and a.startswith('CHECK ') and read_back(conn, name, a) == b
                                     or what == 'trigger' and ' WHEN ' in a and trigger_read_back(conn, name, a) == b))]


# Keep the migrations needed by installations made from the first distributed baseline.
UPGRADE_FROM = '20270107420000'


def make(log=print) -> tuple[str, str, str]:
    """-> (version, the SQL, the list of its files), proven equal to the migrations."""
    import psycopg
    migrations = [m for m in migrate.list_migrations() if m.path.parent == migrate.MIGRATIONS]
    version = migrations[-1].version
    with Cluster(bin_dir=find_bin(('initdb', 'pg_ctl', 'postgres', 'pg_dump'))) as cluster, \
            tempfile.TemporaryDirectory(prefix='kalmex-baseline-') as folder:
        for name in ('files', 'baseline'):
            cluster.create_db(name)
        alone = Path(folder) / 'files' / 'migrations'          # with no baseline beside them
        shutil.copytree(migrate.MIGRATIONS, alone)
        started = time.time()
        migrate.apply_release(cluster.dsn('files'), folder=alone, shim=True, log=lambda *_: None)
        log(f'{len(migrations)} migrations replayed in {time.time() - started:.1f} s')
        with psycopg.connect(cluster.dsn('files'), autocommit=True) as conn:
            plain_words(conn)
        sql = compose(cluster.bin, cluster.dsn('files'), migrations)
        files = json.dumps({'files': [m.path.name for m in migrations], 'checksum': migrate.checksum_of(migrations),
                            'upgrade_from': UPGRADE_FROM, 'upgrade_checksum': migrate.checksum_of(
                                [m for m in migrations if m.version > UPGRADE_FROM])},
                           indent=1) + '\n'
        write(Path(folder) / 'baseline', version, sql, files)
        started = time.time()
        migrate.apply_release(cluster.dsn('baseline'), folder=Path(folder) / 'migrations', shim=True, log=lambda *_: None)
        log(f'the baseline loaded in {time.time() - started:.1f} s')
        found = compare(cluster.dsn('files'), cluster.dsn('baseline'))
    for what, name, expected, got in found[:40]:
        log(f'DIFFERS {what} {name}\n  files:    {str(expected)[:600]}\n  baseline: {str(got)[:600]}')
    if found:
        raise SystemExit(f'{len(found)} differences: nothing written')
    return version, sql, files


def write(folder: Path, version: str, sql: str, files: str):
    folder.mkdir(exist_ok=True)
    for old in folder.iterdir():
        old.unlink()
    (folder / f'{version}.sql').write_text(sql, encoding='utf-8', newline='\n')
    (folder / f'{version}.json').write_text(files, encoding='utf-8', newline='\n')


def archive_rules(files: str) -> str:
    manifest = json.loads(files)
    omitted = [name for name in manifest['files'] if name[:14] <= manifest['upgrade_from']]
    return ('# Written by db/tools/make_baseline.py: retain the files needed for upgrades.\n'
            '.gitattributes export-ignore\n' + ''.join(f'{name} export-ignore\n' for name in omitted))


def main():
    version, sql, files = make()
    write(OUT, version, sql, files)
    ARCHIVE_RULES.write_text(archive_rules(files), encoding='utf-8', newline='\n')
    print(f'wrote {OUT.relative_to(ROOT).as_posix()}/{version}.sql: {len(sql.splitlines())} lines')


if __name__ == '__main__':
    main()
