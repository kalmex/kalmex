"""Read a database's public-schema structure as (kind, name, definition) rows.

The format matches the live schema export used for the schema baseline (kind,name,definition with
kinds column, constraint, function, index, policy, rls, trigger), so the two can be compared row by
row. Objects that belong to extensions (for example pgvector's functions) are left out.

    python -m db.inventory --dsn postgresql://... > inventory.csv
"""
from __future__ import annotations

import argparse
import csv
import os
import sys

QUERY = r"""
with tbl as (
  select c.oid, c.relname
  from pg_class c join pg_namespace n on n.oid = c.relnamespace
  where n.nspname = 'public' and c.relkind in ('r', 'p')
    and not exists (select 1 from pg_depend d where d.objid = c.oid and d.deptype = 'e')
)
select 'column' as kind, c.table_name || '.' || c.column_name as name,
       c.data_type || case when c.is_nullable = 'NO' then ' not null' else '' end
                   || coalesce(' default ' || c.column_default, '') as definition
from information_schema.columns c
where c.table_schema = 'public' and c.table_name in (select relname from tbl)
union all
select 'constraint', t.relname || '.' || k.conname, pg_get_constraintdef(k.oid)
from pg_constraint k join tbl t on t.oid = k.conrelid
where k.contype in ('p', 'f', 'c', 'u', 'x')
union all
select 'index', t.relname || '.' || i.relname, pg_get_indexdef(i.oid)
from pg_index x join tbl t on t.oid = x.indrelid join pg_class i on i.oid = x.indexrelid
union all
select 'function', p.proname, pg_get_functiondef(p.oid)
from pg_proc p join pg_namespace n on n.oid = p.pronamespace
where n.nspname = 'public' and p.prokind in ('f', 'p')
  and not exists (select 1 from pg_depend d where d.objid = p.oid and d.deptype = 'e')
union all
select 'policy', p.tablename || '.' || p.policyname,
       p.cmd || ' roles=' || array_to_string(p.roles, ',') || ' using(' || coalesce(p.qual, '') || ') check('
       || coalesce(p.with_check, '') || ')'
from pg_policies p where p.schemaname = 'public'
union all
select 'rls', t.relname, case when c.relrowsecurity then 'enabled' else 'disabled' end
from tbl t join pg_class c on c.oid = t.oid
union all
select 'trigger', g.event_object_table || '.' || g.trigger_name,
       g.action_timing || ' ' || g.event_manipulation || ' ' || g.action_statement
from information_schema.triggers g where g.trigger_schema = 'public'
order by 1, 2, 3
"""


def inventory(dsn: str) -> list[tuple[str, str, str]]:
    import psycopg
    with psycopg.connect(dsn) as conn:
        return [tuple(r) for r in conn.execute(QUERY).fetchall()]


def load_csv(path) -> list[tuple[str, str, str]]:
    with open(path, encoding='utf-8', newline='') as f:
        return [(r['kind'], r['name'], r['definition']) for r in csv.DictReader(f)]


def write_csv(rows, out):
    w = csv.writer(out, lineterminator='\n')
    w.writerow(['kind', 'name', 'definition'])
    for r in sorted(rows):
        w.writerow(r)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--dsn', default=os.getenv('DATABASE_URL'))
    a = ap.parse_args(argv)
    write_csv(inventory(a.dsn), sys.stdout)


if __name__ == '__main__':
    main()
