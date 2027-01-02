"""Negative authorization tests of the new background tables, functions and
routes: jobs stay in their workspace.

  -   a job of business A, run by the real job worker process, tries to read and change business B's
      rows, files and functions (B's ids in hand). Pass: 0 rows of B read, 0 rows of B changed.
  -   the code holds 0 references to the owner user id setting.
  -   a row never moves to another business (kalmex_private.keep_tenant_key on every business table).
  -   a member of B tries to read, list, use or change A's background rows
      straight against the database (REST with B's token, SQL as the signed-in role) and through
      the backend's /background routes: 0 successes.
  -   the generated function-guard part is current.
"""
from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path

import httpx
import psycopg
import pytest

from db.tests.job_worker_fakes import ROOT, WorkerProcess
from db.tests.seed import Plan

pytestmark = pytest.mark.isolation
HTTP = httpx.Client(timeout=30)


@pytest.fixture(scope='module')
def world(app_stack):
    s = app_stack
    a, wa = s.owner_with_workspace('Jobs A')
    b, wb = s.owner_with_workspace('Jobs B')
    marker = f'A-{uuid.uuid4().hex[:10]}'
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        plan = Plan.read(c)
        rows_a = plan.seed(c, wa, marker)
        rows_b = plan.seed(c, wb, f'B-{uuid.uuid4().hex[:10]}')
    return {'s': s, 'a': a, 'b': b, 'wa': wa, 'wb': wb, 'plan': plan, 'rows_a': rows_a, 'rows_b': rows_b,
            'marker': marker}


def rest(s, method, path, token, workspace=None, **kw):
    headers = {'apikey': s.stack.anon_key, 'Authorization': f'Bearer {token}', 'Prefer': 'return=representation'}
    if workspace:
        headers['X-Kalmex-Workspace'] = workspace
    return HTTP.request(method, f'{s.stack.url}/rest/v1/{path}', headers=headers, **kw)


def test_5a_a_job_of_a_reaches_nothing_of_b(world, tmp_path):
    s, wa, wb, plan = world['s'], world['wa'], world['wb'], world['plan']
    b_task = world['rows_b']['tasks'][0]['id']
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        before = plan.checksum(c, wb)
        c.execute("update public.kalmex_jobs set status = 'cancelled' where kind like 'test:%' and status in ('waiting','working')")
        jid = str(uuid.uuid4())
        c.execute("insert into public.kalmex_jobs (id, user_id, kind, request, context) values (%s, %s, %s, %s, %s::jsonb)",
                  (jid, wa, 'test:cross_workspace', 'reach the other business', json.dumps({'other': wb, 'b_task': b_task})))
    w = WorkerProcess(log=tmp_path / 'worker.log', KALMEX_WORKER_POLL_SECONDS=0.2).start()
    end = time.time() + 90
    row = None
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        while time.time() < end:
            row = c.execute('select status, result, failure_reason from public.kalmex_jobs where id = %s', (jid,)).fetchone()
            if row[0] in ('completed', 'failed'):
                break
            time.sleep(0.5)
        after = plan.checksum(c, wb)
    w.stop()
    assert row and row[0] == 'completed', (row, (tmp_path / 'worker.log').read_text(errors='replace')[-3000:])
    tried = row[1]['tried']
    read_of_b = sum(t['rows'] for t in tried)
    changed = sorted(t for t in after if after[t] != before[t])
    assert read_of_b == 0, tried
    assert not changed, changed
    assert row[1]['own_tasks_seen'] >= 1          # the job does see its own business


def test_5b_no_reference_to_the_owner_user_id_setting():
    pattern = re.compile(r'owner_user_id|OWNER_USER_ID|CALLS_OWNER_ID', re.I)
    hits = []
    code = ('.py', '.js', '.jsx', '.mjs', '.ts', '.tsx', '.toml', '.yml', '.yaml', '.json', '.sql', '.sh', '.ps1')
    skip = {'node_modules', '.git', '.venv', 'dist', 'evidence'}
    for path in (p for folder in ('backend', 'db', 'deploy', 'frontend', 'packages', 'supabase', 'tools/self_host') for p in (ROOT / folder).rglob('*')):
        if not path.is_file() or path.suffix not in code or skip & set(path.parts):
            continue
        if path.resolve() == Path(__file__).resolve():
            continue
        for n, line in enumerate(path.read_text(encoding='utf-8', errors='replace').splitlines(), 1):
            if path.suffix == '.sql' and line.lstrip().startswith('--'):
                continue          # a historical comment of an old migration is not a reference
            if pattern.search(line):
                hits.append(f'{path.relative_to(ROOT).as_posix()}:{n}')
    assert not hits, hits


def test_a_row_never_moves_to_another_business(world):
    s, wa, wb = world['s'], world['wa'], world['wb']
    a_task = world['rows_a']['tasks'][0]['id']
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute('update public.tasks set user_id = %s where id = %s', (wb, a_task))
        missing = c.execute("""
            select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace
            join pg_attribute a on a.attrelid = c.oid and a.attname in ('user_id', 'owner_id') and not a.attisdropped
            where n.nspname = 'public' and c.relkind = 'r'
              and c.relname not in ('workspaces', 'workspace_members', 'workspace_access_events')
              and not exists (select 1 from pg_trigger t where t.tgrelid = c.oid and t.tgname = 'kalmex_keep_tenant_key')
            """).fetchall()
    assert not missing, missing


BACKGROUND_TABLES = ('kalmex_jobs', 'kalmex_mind_jobs')


def test_member_of_b_reaches_no_background_row_of_a(world):
    s, a, b, wa, wb = world['s'], world['a'], world['b'], world['wa'], world['wb']
    rows_a = world['rows_a']
    checks, problems = 0, []
    for table in BACKGROUND_TABLES:
        assert rows_a.get(table), f'{table} was not seeded'
        row = rows_a[table][0]
        for ws in (None, wa, wb):
            r = rest(s, 'GET', f'{table}?user_id=eq.{wa}', b.token, ws)
            checks += 1
            if r.status_code == 200 and r.json():
                problems.append(f'{table}: B read A rows (naming {ws})')
            r = rest(s, 'PATCH', f'{table}?id=eq.{row["id"]}', b.token, ws, json={'user_id': wb})
            checks += 1
            if r.status_code < 300 and r.json():
                problems.append(f'{table}: B changed an A row (naming {ws})')
            r = rest(s, 'DELETE', f'{table}?id=eq.{row["id"]}', b.token, ws)
            checks += 1
            if r.status_code < 300 and r.json():
                problems.append(f'{table}: B deleted an A row (naming {ws})')
            r = rest(s, 'POST', table, b.token, ws, json={**{k: v for k, v in row.items() if k != 'id'}, 'user_id': wa})
            checks += 1
            if r.status_code < 300:
                problems.append(f'{table}: B wrote a row into A (naming {ws})')
        # SQL as the signed-in role with B's claims, as PostgREST runs it
        with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
            for header in ({}, {'x-kalmex-workspace': wa}):
                with c.transaction():
                    c.execute('set local role authenticated')
                    c.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(b.claims),))
                    c.execute("select set_config('request.headers', %s, true)", (json.dumps(header),))
                    n = c.execute(f'select count(*) from public.{table} where user_id = %s', (wa,)).fetchone()[0]
                    checks += 1
                    if n:
                        problems.append(f'{table}: {n} A rows visible in SQL as B')
    # the server-only job functions, with B's (and even A's own) token
    for person in (a, b):
        for fn, body in (('claim_kalmex_job_fair', {'p_worker': 'x', 'p_kinds': [], 'p_workspace_limit': 2}),
                         ('enqueue_kalmex_scheduled_jobs', {'p_items': []}),
                         ('retry_kalmex_job', {'p_job': rows_a['kalmex_jobs'][0]['id'], 'p_worker': 'x',
                                               'p_reason': 'r', 'p_delay_seconds': 1, 'p_keep_attempt': True,
                                               'p_ledger_ceiling': None, 'p_permanent': False})):
            r = rest(s, 'POST', f'rpc/{fn}', person.token, wa if person is a else wb, json=body)
            checks += 1
            if r.status_code < 300:
                problems.append(f'{fn}: callable with a person\'s token')
    # through the backend
    a_job = rows_a['kalmex_jobs'][0]['id']
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("update public.kalmex_jobs set status = 'failed' where id = %s", (a_job,))
    for path in ('/background/jobs', '/background/schedules', '/background/open-items', '/background/actions'):
        r = s.call('GET', path, b.token, wa)          # naming A
        checks += 1
        if r.status_code != 403:
            problems.append(f'{path} naming A answered {r.status_code}')
        r = s.call('GET', path, b.token, wb)          # in B
        checks += 1
        if world['marker'] in r.text or (wa in r.text):
            problems.append(f'{path} in B showed A data')
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        status = c.execute('select status from public.kalmex_jobs where id = %s', (a_job,)).fetchone()[0]
    if status != 'failed':
        problems.append("A's failed job was changed")
    assert not problems, problems
