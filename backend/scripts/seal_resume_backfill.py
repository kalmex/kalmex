"""Count or encrypt plaintext resume fields for one workspace before switching workers."""
from __future__ import annotations

import argparse
import json
import os
from collections import Counter
from uuid import UUID

from services.vault import seal_resume

FIELDS = {
    'kalmex_work_items': (
        ('checkpoint', (), 'work', 'checkpoint'),
        ('plan', ('legacy_context', 'checkpoint'), 'work', 'legacy_context'),
    ),
    'kalmex_jobs': (
        ('context', ('checkpoint',), 'job', 'context'),
        ('progress', ('agent_checkpoint',), 'job', 'progress'),
        ('progress', ('finished',), 'job', 'finished'),
    ),
}


def replace(value, path, convert):
    if not path:
        return convert(value)
    key, *rest = path
    if not isinstance(value, dict) or key not in value:
        return value
    latest = replace(value[key], rest, convert)
    return value if latest is value[key] else {**value, key: latest}


def backfill(conn, workspace: str, *, apply: bool = False) -> dict:
    from psycopg import sql
    from psycopg.types.json import Jsonb

    counts = Counter()
    for table, fields in FIELDS.items():
        columns = sorted({column for column, *_ in fields})
        selected = sql.SQL(', ').join(map(sql.Identifier, ('id', *columns)))
        after = None
        while True:
            statement = sql.SQL('select {} from public.{} where user_id = %s and (%s::uuid is null or id > %s::uuid) '
                                'order by id limit 100').format(selected, sql.Identifier(table))
            rows = conn.execute(statement, (workspace, after, after)).fetchall()
            if not rows:
                break
            for row in rows:
                row_id = str(row['id'])
                updates = {}
                for column, path, kind, field in fields:
                    current = updates.get(column, row.get(column))

                    def convert(value):
                        if not isinstance(value, dict) or not value or value.get('resume_version') == 1:
                            return value
                        counts[f'{table}.{column}.{field}'] += 1
                        return seal_resume(workspace, kind, row_id, field, value) if apply else value

                    latest = replace(current, path, convert)
                    if latest is not current:
                        updates[column] = latest
                if updates:
                    setters = sql.SQL(', ').join(sql.SQL('{} = %s').format(sql.Identifier(k)) for k in updates)
                    guards = sql.SQL(' and ').join(
                        sql.SQL('{} is not distinct from %s').format(sql.Identifier(k)) for k in updates)
                    writer = sql.SQL('update public.{} set {} where user_id = %s and id = %s and {}').format(
                        sql.Identifier(table), setters, guards)
                    if conn.execute(writer, (*map(Jsonb, updates.values()), workspace, row_id,
                                             *(Jsonb(row[k]) for k in updates))).rowcount != 1:
                        counts['concurrent_changes'] += 1
            after = rows[-1]['id']
    return dict(counts)


def main() -> None:
    import psycopg
    from psycopg.rows import dict_row

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace', required=True, type=UUID)
    parser.add_argument('--apply', action='store_true', help='write changes while workers are stopped')
    args = parser.parse_args()
    dsn = os.environ.get('KALMEX_RESUME_DATABASE_URL')
    if not dsn:
        parser.error('set KALMEX_RESUME_DATABASE_URL for the operator connection')
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        counts = backfill(conn, str(args.workspace), apply=args.apply)
        if counts.get('concurrent_changes'):
            conn.rollback()
    print(json.dumps({'mode': 'apply' if args.apply else 'dry-run', 'counts': counts}, sort_keys=True))
    if counts.get('concurrent_changes'):
        raise SystemExit(1)


if __name__ == '__main__':
    main()
