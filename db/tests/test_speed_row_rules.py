"""Go / no-go test 6 of feature 1.2: speed with row rules.

Three workspaces, each with 10,000 rows in EVERY business table (80 tables; the two tables keyed by the
workspace itself hold one row each), so the whole database is the size of three busy businesses. The
ten most used read routes (picked by how often the web app calls them) are then timed through the
whole path a real request
takes: the auth gate (token check and the membership query), the route, and every database read with
the person's own token under the row rules, through PostgREST. The same routes are timed a second
time with the row rules switched off in the database for the same signed-in person, so the cost of
the row rules themselves is measured separately from what the route reads. Both runs must give the same
answer: a refusal is fast and measures nothing (S18.317: the service key in place of the person's token
made /background/jobs answer 500 "sign in first", and that was counted as its time without row rules).

Pass (go / no-go): the 95th percentile of each route under 300 ms. Measured on this machine (local
stack); the same run on staging is pending until the staging environment exists.

The list routes read one page at a time (limit and offset; the web app loads the next page as the
person scrolls). Each route is timed on its first page, which is what a screen opens with, and the
paged ones also on a deep page (offset 9,900 of 10,000) so the paging itself is shown to stay fast at
the end of a long list. The row rules may add at most 30% (plus 40 ms) to the median of any route.
S111: the routes of the imported product's screens (tasks, leads, projects, flows, stock, expenses, activity)
went with them; the list is the read routes the web app opens today.
"""
import json
import os
import statistics
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

import httpx
import psycopg
import pytest

from db.tests.seed import Plan

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / 'docs' / 'evidence' / 's06' / 'speed.json'
ROWS = 10_000
SAMPLES = 15              # per route per workspace
# a hosted runner has two slow processors: there the limit only catches what is slow by its nature
SLOWER = 3 if os.getenv('CI') else 1
LIMIT_MS = 300 * SLOWER

# the ten read routes the web app calls most (call sites in frontend/src) and the tables they read
ROUTES = ['/history/resume', '/history/threads', '/history/results', '/history/threads?scope=mine', '/background/jobs',
          '/background/schedules', '/usage/ledger', '/usage', '/agent/settings', '/workspace/settings']
# the tables those routes read (each must hold the full 10,000 rows)
TABLES = ['kalmex_chat_directory', 'kalmex_chat_sessions', 'kalmex_chat_turns', 'kalmex_chat_results', 'kalmex_jobs',
          'kalmex_usage_ledger']
# the paged routes, timed again deep in the list (offset 9,900 of 10,000 rows)
DEEP = ['/history/threads?offset=9900', '/background/jobs?offset=9900', '/usage/ledger?offset=9900']


def remove_seeded(c, workspaces):
    """N22/N23: the 10,000-row workspaces share their database with every test that runs after this file.
    Left behind, their 30,000 queued work items made the next background sweep take every one of them (a read
    timeout in test_ck_f5, the lock table full in the b4 and request-record tests). They go when the file is done,
    work items first in parts of 500 (a work item's delete takes its chat's lock: one transaction per part), then
    the workspace, whose delete cascades the rest."""
    kept = c.execute("select distinct t.tgrelid::regclass::text from pg_trigger t join pg_constraint k "
                     "on k.conrelid = t.tgrelid and k.contype = 'f' and k.confdeltype = 'c' "
                     "and k.confrelid = 'public.kalmex_work_items'::regclass "
                     "where t.tgfoid = 'kalmex_private.record_insert_only()'::regprocedure").fetchall()
    for ws in workspaces:
        # a request's saved rows go only with their request (record_insert_only), so a work item cannot take its own
        # along: the seeded ones go first, by the database owner with the triggers off
        c.execute('set session_replication_role = replica')
        try:
            for (table,) in kept:
                c.execute(f'delete from {table} where user_id = %s', (ws,))
        finally:
            c.execute('set session_replication_role = origin')
        while True:
            with c.transaction():
                got = c.execute('delete from public.kalmex_work_items where id in (select id from public.kalmex_work_items '
                                'where user_id = %s limit 500)', (ws,)).rowcount
            if not got:
                break
        # the requests still waiting for a writer are swept too; other rows refer to them, so they are closed, not deleted
        c.execute('set session_replication_role = replica')
        try:
            c.execute("update public.kalmex_requests set state = 'failed' where user_id = %s and state = 'received'", (ws,))
        finally:
            c.execute('set session_replication_role = origin')


@pytest.fixture(scope='module')
def three(app_stack):
    s = app_stack
    people = []
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        try:
            plan = Plan.read(c)
            t0 = time.time()
            written = {}
            for i in range(3):
                p, ws = s.owner_with_workspace(f'Speed {i}')
                people.append((p, ws))
                written = plan.seed_bulk(c, ws, f'S{i}-{uuid.uuid4().hex[:6]}', list(plan.tables), ROWS)
            # The seeded replies are still being written, and Kalmex shows such a reply as stopped once it is 4 minutes old
            # (chat_history.STALE_SECONDS). That moment fell between the two runs on 28 Dec 2026, so the same question had
            # two right answers. They are made an hour old here: stopped in both runs.
            c.execute('set session_replication_role = replica')
            aged = c.execute("update public.kalmex_chat_turns set created_at = created_at - interval '1 hour', "
                             "started_at = started_at - interval '1 hour' where status not in ('done', 'failed') "
                             'and user_id = any(%s::uuid[])', ([ws for _, ws in people],)).rowcount
            c.execute('set session_replication_role = origin')
            assert aged, 'no unfinished reply was seeded: this step is no longer needed'
            for t in plan.tables:
                c.execute(f'analyze public.{t}')
            seeded = time.time() - t0
            counts = {t: c.execute(f'select count(*) from public.{t} where user_id = %s',
                                   (people[0][1],)).fetchone()[0] for t in TABLES}
            total = c.execute('select sum(n_live_tup) from pg_stat_user_tables where schemaname = %s',
                              ('public',)).fetchone()[0]
            forget_rows = c.execute('select count(*) from kalmex_private.model_hidden').fetchone()[0]
        except BaseException:
            remove_seeded(c, [ws for _, ws in people])
            raise
    full = sum(1 for n in written.values() if n == ROWS)
    yield s, people, counts, seeded, {'tables_seeded': len(written), 'tables_with_10000_rows': full,
                                      'tables_with_fewer': {t: n for t, n in written.items() if n != ROWS},
                                      'rows_in_database': int(total or 0), 'forget_rows_of_others': forget_rows}
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        remove_seeded(c, [ws for _, ws in people])


def p95(values):
    values = sorted(values)
    return values[max(0, int(round(0.95 * len(values))) - 1)]


@contextmanager
def without_row_rules(s, people):
    """The comparison run: the same person, token and reads, with the row rules switched off for the signed-in
    role of this throwaway database cluster."""
    def switch(c, word):
        c.execute(f'alter role authenticated {word}')
        # PostgREST's connections keep their prepared plans, row rules included; a schema change makes them plan again
        c.execute('create schema speed_plan_again')
        c.execute('drop schema speed_plan_again')

    (person, own), (_, other) = people[0], people[1]

    def strangers_rows():
        r = httpx.get(f'{s.stack.url}/rest/v1/kalmex_usage_ledger?select=id&limit=3&user_id=eq.{other}',
                      headers={'apikey': s.stack.anon_key, 'Authorization': f'Bearer {person.token}',
                               'X-Kalmex-Workspace': own})
        assert r.status_code == 200, r.text
        return len(r.json())

    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        assert strangers_rows() == 0, 'the row rules are off before the comparison'
        switch(c, 'bypassrls')
        try:
            assert strangers_rows() == 3, 'the row rules are still on in the comparison'
            yield
        finally:
            switch(c, 'nobypassrls')
        assert strangers_rows() == 0, 'the row rules stayed off after the comparison'


def time_route(s, people, route):
    """The times, the statuses and the answer of each person (every repeat must give the same one)."""
    times, statuses, answers = [], set(), []
    for person, ws in people:
        answer = s.call('GET', route, person.token, ws).json()      # warm the route once
        for _ in range(SAMPLES):
            t = time.perf_counter()
            r = s.call('GET', route, person.token, ws)
            times.append((time.perf_counter() - t) * 1000)
            statuses.add(r.status_code)
            assert r.json() == answer, f'{route}: two answers to one question'
        answers.append(answer)
    return times, statuses, answers


def test_ten_most_used_read_routes(three):
    s, people, counts, seeded, coverage = three
    assert all(n >= ROWS for n in counts.values()), counts      # (triggers add rows to some tables)
    assert coverage['tables_seeded'] >= 80 and coverage['tables_with_10000_rows'] >= 78, coverage
    # The rule on chat rows (kalmex_private.hidden_derivatives) reads the forget rows of EVERY business. 317,000 of them,
    # left in this database by another file, added 45 to 80 ms to each /history/resume here (25 Dec 2026).
    assert coverage['forget_rows_of_others'] < ROWS, f'a file before this one left its forget rows behind: {coverage}'
    report = {}
    for route in ROUTES + DEEP:
        with_rules, statuses, answers = time_route(s, people, route)
        with without_row_rules(s, people):
            without, without_statuses, same = time_route(s, people, route)
        assert without_statuses == {200} and same == answers, f'{route}: the comparison run answers something else'
        report[route] = {'p50_ms': round(statistics.median(with_rules), 1), 'p95_ms': round(p95(with_rules), 1),
                         'p95_without_row_rules_ms': round(p95(without), 1),
                         'p50_without_row_rules_ms': round(statistics.median(without), 1), 'samples': len(with_rules),
                         'statuses': sorted(statuses), 'under_300ms': p95(with_rules) < LIMIT_MS}
    passed = sum(1 for r in ROUTES if report[r]['under_300ms'])
    deep_passed = sum(1 for r in DEEP if report[r]['under_300ms'])
    summary = {'workspaces': 3, 'rows_per_table_per_workspace': ROWS, 'route_tables': TABLES, 'seeding': coverage,
               'seconds_to_seed': round(seeded, 1), 'limit_ms': LIMIT_MS, 'where': 'local stack (this machine)',
               'paging': 'list routes return one page (limit, offset, next_offset); first page timed, '
                         'plus a deep page (offset 9,900) of the paged routes',
               'routes_under_limit': f'{passed} of {len(ROUTES)}',
               'deep_pages_under_limit': f'{deep_passed} of {len(DEEP)}', 'routes': report}
    if os.getenv('KALMEX_WRITE_EVIDENCE') == '1':      # refresh docs/evidence/s06 on purpose only
        EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
        EVIDENCE.write_text(json.dumps(summary, indent=1) + '\n', encoding='utf-8', newline='\n')
    for route, r in report.items():
        print(f"\n[speed] {route}: p50 {r['p50_ms']} ms, p95 {r['p95_ms']} ms with row rules; "
              f"p50 {r['p50_without_row_rules_ms']} ms, p95 {r['p95_without_row_rules_ms']} ms without"
              f"{'' if r['under_300ms'] else '  OVER 300 ms'}", end='')
    print(f'\n[speed] {passed} of {len(ROUTES)} routes and {deep_passed} of {len(DEEP)} deep pages under {LIMIT_MS} ms')
    assert all(r['statuses'] == [200] for r in report.values()), report
    over = {k: v['p95_ms'] for k, v in report.items() if not v['under_300ms']}
    assert not over, over
    # the cost of the row rules themselves, on the median (the 95th percentile of 45 samples swings with
    # whatever else the machine is doing; the go / no-go limit above stays on the 95th percentile)
    costly_rules = {k: (v['p50_ms'], v['p50_without_row_rules_ms']) for k, v in report.items()
                    if v['p50_ms'] > 1.3 * v['p50_without_row_rules_ms'] + 40 * SLOWER}
    assert not costly_rules, costly_rules
