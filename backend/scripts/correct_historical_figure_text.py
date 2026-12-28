"""Correct request events stored before model text was sealed, by appending corrections (never by editing).

S18 - FIGURES-F1-OPTB-FIX3C (the orchestrator's ruling on design review 4, question 1: old saved texts on the test
site are checked once). Every stored event of the corrected types (services/brain/corrections.py CORRECTED_TYPES)
is read through the release as a stored field; an event whose text does not pass gets one correction carrying its
released replacement, written by kalmex_private.request_event_correct (the only writer; one correction per event, so a
second run writes nothing). The original event is never changed.

    python scripts/correct_historical_figure_text.py --workspace <id>            # dry run: counts only, read-only
    python scripts/correct_historical_figure_text.py --all-workspaces --apply    # write the corrections

Needs the operator connection in KALMEX_HISTORICAL_FIGURES_DATABASE_URL (the private writer is callable by no API
role). No model is called: the release used here is the deterministic ladder release of a stored field.

Counts: events_read, clean (passes as stored), already_corrected, needs_correction, written (apply only), and
titles_uncovered (a work item whose stored title does not pass and that no correction of its work.created event
covers; reported, never changed: the board shows an item's title through its work.created correction).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from collections import Counter
from uuid import UUID

from services.brain import corrections

PAGE = 200


async def correct(conn, workspace: str, *, apply: bool = False) -> dict:
    from psycopg.types.json import Jsonb

    counts = Counter()
    covered: set[str] = set()
    after = None
    while True:
        rows = conn.execute(
            'select e.id, e.seq, e.type, e.data, exists (select 1 from public.kalmex_request_event_corrections c '
            'where c.event_id = e.id) as corrected from public.kalmex_request_events e '
            'where e.user_id = %s and e.type = any(%s) and (%s::uuid is null or e.id > %s::uuid) order by e.id limit %s',
            (workspace, list(corrections.CORRECTED_TYPES), after, after, PAGE)).fetchall()
        if not rows:
            break

        def write(event, new):
            return conn.execute('select kalmex_private.request_event_correct(%s, %s, %s) as wrote',
                                (workspace, event['id'], Jsonb(new))).fetchone()['wrote']

        await corrections.correct([{**row, 'data': row['data'] or {}} for row in rows], write if apply else None,
                                  counts, covered)
        after = rows[-1]['id']
    for item in conn.execute('select id, title, state from public.kalmex_work_items where user_id = %s order by id',
                             (workspace,)).fetchall():
        if str(item['id']) in covered or not item['title']:
            continue
        clean = await corrections.replacement({'type': 'work.created', 'data': {'title': item['title']}})
        counts['titles_uncovered'] += clean is not None
    return dict(counts)


def main() -> None:
    import psycopg
    from psycopg import IsolationLevel
    from psycopg.rows import dict_row

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument('--workspace', type=UUID)
    which.add_argument('--all-workspaces', action='store_true')
    parser.add_argument('--apply', action='store_true', help='write the corrections (default: a read-only dry run)')
    args = parser.parse_args()
    dsn = os.environ.get('KALMEX_HISTORICAL_FIGURES_DATABASE_URL')
    if not dsn:
        parser.error('set KALMEX_HISTORICAL_FIGURES_DATABASE_URL for the operator connection')
    report = {}
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        if not args.apply:
            conn.read_only = True
        conn.isolation_level = IsolationLevel.REPEATABLE_READ
        workspaces = ([str(args.workspace)] if args.workspace else
                      [str(r['id']) for r in conn.execute('select id from public.workspaces order by id').fetchall()])
        for workspace in workspaces:
            counts = asyncio.run(correct(conn, workspace, apply=args.apply))
            if counts:
                report[workspace] = counts
    total = Counter()
    for counts in report.values():
        total.update(counts)
    print(json.dumps({'mode': 'apply' if args.apply else 'dry-run', 'workspaces': len(report),
                      'total': dict(total)}, sort_keys=True))


if __name__ == '__main__':
    main()
