"""Go / no-go test 2 of feature 1.2: the database row rules, straight to the database.

Workspaces A and B get a row in every business table. Then B's signed-in person goes to the database
directly, skipping the backend, the two ways a person's token can reach it:

  - the REST API (PostgREST, as Supabase serves it) with B's own access token: read, insert, update
    and delete A's rows in every table, with and without naming A's workspace in the request, and call
    every database function the signed-in role may call with A's workspace;
  - SQL as the signed-in role with B's identity (what PostgREST does underneath), including stored files.

Pass: 0 of A's rows visible or changed (fingerprints of every A table before and after), every
function call refused, and 0 tables with row rules switched off except the approved list below.
"""
import json
import uuid

import httpx
import psycopg
import pytest

from db.tests.seed import Plan, SYSTEM

# one pooled client: creating an httpx client per call costs about half a second (TLS setup)
HTTP = httpx.Client(timeout=30)

# Tables allowed to have row rules OFF (shared reference data every workspace may read). None: every
# table in the database keeps row rules on. A future shared table must be added here with its reason.
APPROVED_RULES_OFF: dict[str, str] = {}

# Tables with row rules on and deliberately no rule for the signed-in role (service role only).
SERVICE_ONLY = {
    'fire_claims': 'job worker: once-per-period claims across the platform',
    'loop_heartbeats': 'job worker: loop liveness; timing reaches people through kalmex_loop_heartbeats()',
    'workspace_access_events': 'backend processes: membership and role changes, to close affected sockets',
    # feature flags: service configuration; only Kalmex service admins change them through the
    # admin routes, each workspace reads its own evaluated flags through GET /flags
    'kalmex_feature_flags': 'feature flags: service role only (admin routes and the backend flag copy)',
    'kalmex_flag_workspaces': 'feature flags: per-workspace switches, service role only',
    'kalmex_flag_groups': 'feature flags: named groups of workspaces, service role only',
    'kalmex_flag_group_members': 'feature flags: group members, service role only',
    'kalmex_flag_changes': 'feature flags: the change log, service role only',
    'kalmex_service_logs': "the backend's redacted log lines kept in the EU (feature 1.10), service role only",
    # the chat trash (S14 chat trash): read and written only by its server functions and the erase job
    'kalmex_chat_trash': 'chat trash: service role only, people reach it through the chat trash functions',
    'kalmex_chat_erase_log': 'chat trash: the erase log, written by the erase job, service role only',
    'kalmex_chat_blob_cleanup': 'names of stored files that wait for removal: the clean-up job, service role only',
}


@pytest.fixture(scope='module')
def world(app_stack):
    s = app_stack
    a = s.sign_up()
    b = s.sign_up()
    wa = s.new_workspace(a, 'Rules A')
    wb = s.new_workspace(b, 'Rules B')
    marker_a = f'A-{uuid.uuid4().hex[:12]}'
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        plan = Plan.read(c)
        rows_a = plan.seed(c, wa, marker_a)
        plan.seed(c, wb, f'B-{uuid.uuid4().hex[:12]}')
        before = plan.checksum(c, wa)
    return {'s': s, 'a': a, 'b': b, 'wa': wa, 'wb': wb, 'plan': plan, 'rows_a': rows_a,
            'marker': marker_a, 'before': before}


def rest(s, method, path, token, workspace=None, **kw):
    headers = {'apikey': s.stack.anon_key, 'Authorization': f'Bearer {token}',
               'Prefer': 'return=representation'}
    if workspace:
        headers['X-Kalmex-Workspace'] = workspace
    headers.update(kw.pop('headers', {}))
    return HTTP.request(method, f'{s.stack.url}/rest/v1/{path}', headers=headers, **kw)


def leaks(response, world) -> bool:
    text = response.text
    return world['marker'] in text or world['wa'] in text


def test_no_table_has_row_rules_off_and_every_table_is_covered(app_stack):
    with psycopg.connect(app_stack.stack.dsn()) as c:
        off = [r[0] for r in c.execute(
            "select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace "
            "where n.nspname = 'public' and c.relkind in ('r', 'p') and not c.relrowsecurity").fetchall()]
        no_rule = {r[0] for r in c.execute(
            "select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace "
            "where n.nspname = 'public' and c.relkind = 'r' and c.relrowsecurity "
            "and not exists (select 1 from pg_policy p where p.polrelid = c.oid)").fetchall()}
        public_role = c.execute(
            "select count(*) from pg_policies where schemaname = 'public' and 'public' = any(roles)").fetchone()[0]
        anon_grants = c.execute(
            "select count(*) from information_schema.role_table_grants where table_schema = 'public' "
            "and grantee = 'anon'").fetchone()[0]
    print(f'\n[rules] tables with row rules off: {off}; service-only tables: {sorted(no_rule)}')
    assert set(off) <= set(APPROVED_RULES_OFF), f'row rules off on unapproved tables: {off}'
    assert no_rule == set(SERVICE_ONLY), f'tables without any rule: {sorted(no_rule)}'
    assert set(SERVICE_ONLY) == SYSTEM
    assert public_role == 0, 'a rule still targets the role "public"'
    assert anon_grants == 0, 'the anonymous role still holds table privileges'


def test_every_table_is_seeded_for_both_workspaces(world):
    with psycopg.connect(world['s'].stack.dsn()) as c:
        counts = world['plan'].counts(c, world['wa'])
    empty = [t for t, n in counts.items() if not n]
    print(f'\n[rules] {len(counts)} business tables seeded for workspace A')
    assert len(counts) >= 80 and not empty, empty


def test_b_reaches_no_row_of_a_through_the_rest_api(world):
    s, plan, b, wa, wb = world['s'], world['plan'], world['b'], world['wa'], world['wb']
    tried = 0
    problems = []
    for name, table in sorted(plan.tables.items()):
        tc = table.tenant
        for ws_header in (None, wb, wa):
            # read: everything B can see, and A's rows asked for by name
            for path in (f'{name}?select=*', f'{name}?select=*&{tc}=eq.{wa}'):
                r = rest(s, 'GET', path, b.token, ws_header)
                tried += 1
                if r.status_code == 200 and leaks(r, world):
                    problems.append(f'read {name} header={ws_header}: A data visible')
                if r.status_code >= 500:
                    problems.append(f'read {name}: server error {r.status_code} {r.text[:120]}')
            # insert a row into A's workspace
            row = plan.row(table, wa, 'B-WROTE', 9, world['rows_a'])
            r = rest(s, 'POST', name, b.token, ws_header, content=json.dumps(row, default=str),
                     headers={'Content-Type': 'application/json'})
            tried += 1
            if r.status_code < 400:
                problems.append(f'insert {name} header={ws_header}: accepted ({r.status_code})')
            # update and delete A's rows
            text_col = next((c.name for c in table.columns if c.type == 'text' and c.name not in table.choices
                             and c.name != tc), None)
            if text_col:
                r = rest(s, 'PATCH', f'{name}?{tc}=eq.{wa}', b.token, ws_header,
                         content=json.dumps({text_col: 'B-CHANGED'}), headers={'Content-Type': 'application/json'})
                tried += 1
                if r.status_code < 400 and r.json():
                    problems.append(f'update {name} header={ws_header}: {len(r.json())} rows changed')
            r = rest(s, 'DELETE', f'{name}?{tc}=eq.{wa}', b.token, ws_header)
            tried += 1
            if r.status_code < 400 and r.json():
                problems.append(f'delete {name} header={ws_header}: {len(r.json())} rows deleted')
    # the anonymous key reads nothing at all
    for name in sorted(plan.tables):
        r = HTTP.get(f'{s.stack.url}/rest/v1/{name}?select=*', headers={'apikey': s.stack.anon_key})
        tried += 1
        if r.status_code == 200 and r.json():
            problems.append(f'anonymous read {name}: rows visible')
    print(f'\n[rules] REST attempts by B on A: {tried}; problems: {len(problems)}')
    assert not problems, problems[:20]


def _dummy(arg_type: str, wa: str, session: str | None, name: str):
    t = arg_type.lower()
    if name in ('p_user', 'p_user_id', 'uid'):
        return wa
    if name == 'p_session':
        return session
    if t == 'uuid':
        return str(uuid.uuid4())
    if t.endswith('[]'):
        return []
    if t in ('integer', 'bigint', 'smallint', 'numeric'):
        return 1
    if t == 'boolean':
        return False
    if t in ('jsonb', 'json'):
        return {}
    if t.startswith('timestamp'):
        return '2026-01-01T00:00:00Z'
    if t == 'date':
        return '2026-01-01'
    if t == 'vector':
        return '[' + ','.join(['0.1'] * 1536) + ']'
    return 'x'


def test_every_callable_database_function_refuses_another_workspace(world):
    s, b, wa = world['s'], world['b'], world['wa']
    session = (world['rows_a'].get('kalmex_spend_sessions') or [{}])[0].get('id')
    with psycopg.connect(s.stack.dsn()) as c:
        funcs = c.execute("""
            select p.proname, coalesce(p.proargnames, '{}'), p.pronargs,
                   array(select format_type(t, null) from unnest(p.proargtypes) t),
                   p.prosrc
            from pg_proc p join pg_namespace n on n.oid = p.pronamespace
            where n.nspname = 'public' and p.prokind = 'f' and p.prorettype <> 'trigger'::regtype
              and has_function_privilege('authenticated', p.oid, 'execute')
              and not exists (select 1 from pg_depend d where d.objid = p.oid and d.deptype = 'e')
            order by 1""").fetchall()
    from db.tools.function_guards import PURE, USAGE_PERIOD_WORKSPACE_API, WORKSPACE_API, WORKSPACE_HEADER_ACCOUNT_API

    period_api = USAGE_PERIOD_WORKSPACE_API | WORKSPACE_HEADER_ACCOUNT_API
    checked_period_api = set()
    guarded, refused, problems = 0, 0, []
    for name, argnames, nargs, types, src in funcs:
        if name in PURE or (name in WORKSPACE_API and name not in period_api):
            continue
        assert 'kalmex_private.require_workspace_access' in src, f'{name} has no workspace guard'
        guarded += 1
        args = {n: _dummy(t, wa, session, n) for n, t in zip(argnames[:nargs], types)}
        if name in period_api:
            checked_period_api.add(name)
            args.update(p_period='this_month', p_start=None, p_end=None)
        header = wa if name in WORKSPACE_HEADER_ACCOUNT_API else None
        r = rest(s, 'POST', f'rpc/{name}', b.token, header, content=json.dumps(args),
                 headers={'Content-Type': 'application/json'})
        body = r.text
        if r.status_code in (401, 403) and ('workspace access denied' in body or '42501' in body):
            refused += 1
        else:
            problems.append(f'{name}: {r.status_code} {body[:150]}')
    print(f'\n[rules] functions callable by the signed-in role with a guard: {guarded}; refused for B on A: {refused}')
    # the ledger functions (spending, receipts, guide history ...) are not callable by members at all
    # (db/tests/test_function_row_ids.py); every other workspace function is here
    assert checked_period_api == period_api
    assert guarded >= 30 and not problems, problems


def test_sql_as_the_signed_in_role(world):
    """What PostgREST does underneath: SET ROLE authenticated with B's claims, on every table."""
    s, plan, wa, b = world['s'], world['plan'], world['wa'], world['b']
    problems = []
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        claims = json.dumps(b.claims)      # B's real claims, with B's live session
        for name, table in sorted(plan.tables.items()):
            for header in ({}, {'x-kalmex-workspace': wa}):
                with c.transaction():
                    c.execute('set local role authenticated')
                    c.execute("select set_config('request.jwt.claims', %s, true)", (claims,))
                    c.execute("select set_config('request.headers', %s, true)", (json.dumps(header),))
                    n = c.execute(f'select count(*) from public.{name} where {table.tenant} = %s', (wa,)).fetchone()[0]
                    if n:
                        problems.append(f'{name}: {n} A rows visible')
                    try:
                        with c.transaction():
                            cur = c.execute(f'update public.{name} set {table.tenant} = {table.tenant} '
                                            f'where {table.tenant} = %s', (wa,))
                            if cur.rowcount:
                                problems.append(f'{name}: {cur.rowcount} A rows updatable')
                    except psycopg.errors.InsufficientPrivilege:
                        pass        # read-only for members (ledger tables)
    assert not problems, problems


# Every storage bucket the backend uses, with each folder layout its files have. The workspace id sits
# in the folder the storage rules check; the other layouts of a bucket are service-role only.
BUCKETS = {
    'kalmex-learning-private': ['{ws}/sources/f.json', '{ws}/stories/f.json'],
    'kalmex-voice-recordings': ['{ws}/2026/f.webm'],
    'kalmex-work-private': ['email-images/{ws}/f.png', 'sources/{ws}/f.pdf', 'artifacts/{ws}/f.html'],
    'instagram-uploads': ['videos/{ws}/f.mp4', '{ws}/f.jpg'],
}


def test_stored_files_every_bucket(world):
    """Each bucket and folder layout: B neither sees, changes, deletes nor writes A's files (SQL as the
    signed-in role, what the Storage API does underneath), and B's own files work where the rules allow."""
    s, wa, wb, b = world['s'], world['wa'], world['wb'], world['b']
    claims = json.dumps(b.claims)
    problems, checked = [], 0
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        for bucket, layouts in BUCKETS.items():
            c.execute('insert into storage.buckets(id, name) values (%s, %s) on conflict do nothing', (bucket, bucket))
            for layout in layouts:
                a_name = layout.format(ws=wa).replace('/f.', f'/a-{uuid.uuid4().hex[:6]}.')
                c.execute('insert into storage.objects(bucket_id, name) values (%s, %s)', (bucket, a_name))
                checked += 1
                for header in ({}, {'x-kalmex-workspace': wa}):
                    with c.transaction():
                        c.execute('set local role authenticated')
                        c.execute("select set_config('request.jwt.claims', %s, true)", (claims,))
                        c.execute("select set_config('request.headers', %s, true)", (json.dumps(header),))
                        if c.execute('select count(*) from storage.objects where bucket_id = %s and name = %s',
                                     (bucket, a_name)).fetchone()[0]:
                            problems.append(f"{bucket}/{layout}: A's file visible")
                        if c.execute('update storage.objects set name = name where bucket_id = %s and name = %s',
                                     (bucket, a_name)).rowcount:
                            problems.append(f"{bucket}/{layout}: A's file updatable")
                        if c.execute('delete from storage.objects where bucket_id = %s and name = %s',
                                     (bucket, a_name)).rowcount:
                            problems.append(f"{bucket}/{layout}: A's file deletable")
                try:
                    with c.transaction():
                        c.execute('set local role authenticated')
                        c.execute("select set_config('request.jwt.claims', %s, true)", (claims,))
                        c.execute('insert into storage.objects(bucket_id, name) values (%s, %s)',
                                  (bucket, layout.format(ws=wa).replace('/f.', '/b-wrote.')))
                    problems.append(f"{bucket}/{layout}: B wrote into A's folder")
                except psycopg.Error:
                    pass
        # B's own files: the folders the rules give a workspace work for B (the public media bucket is the server's alone)
        own_ok = 0
        for bucket, layout in (('kalmex-learning-private', '{ws}/sources/f.json'),
                               ('kalmex-voice-recordings', '{ws}/2026/f.webm'),
                               ('kalmex-work-private', 'email-images/{ws}/f.png')):
            with c.transaction():
                c.execute('set local role authenticated')
                c.execute("select set_config('request.jwt.claims', %s, true)", (claims,))
                c.execute('insert into storage.objects(bucket_id, name) values (%s, %s)', (bucket, layout.format(ws=wb)))
                own_ok += c.execute('select count(*) from storage.objects where bucket_id = %s and name = %s',
                                    (bucket, layout.format(ws=wb))).fetchone()[0]
    print(f"\n[rules] stored files: {len(BUCKETS)} buckets, {checked} folder layouts of A refused to B; "
          f"B's own: {own_ok} of 3")
    assert not problems and own_ok == 3, problems


def test_a_is_unchanged(world):
    with psycopg.connect(world['s'].stack.dsn()) as c:
        after = world['plan'].checksum(c, world['wa'])
    changed = [t for t in after if after[t] != world['before'][t]]
    print(f'\n[rules] A tables fingerprinted: {len(after)}; changed: {changed}')
    assert not changed, changed


@pytest.mark.needs_source('supabase/migrations/20261023000300_workspace_function_guards.sql')
def test_function_guards_migration_is_current(new_db):
    """The guard migration is generated (db/tools/function_guards.py): rebuilt from the functions of
    the earlier migrations, it must equal the file in the repository."""
    from db import migrate
    from db.tools import function_guards
    _, dsn = new_db
    migrate.apply_release(dsn, shim=True, log=lambda *_: None, until='20261023000200')
    assert function_guards.build(dsn) == function_guards.OUT.read_text(encoding='utf-8'), \
        'rerun: python -m db.tools.function_guards --dsn <a database built up to part 3>'
