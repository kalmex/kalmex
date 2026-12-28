"""Feature 1.2: the negative authorization suite, generated from the live inventories.

Nothing here is a hand-picked list. Every check is generated from what the running stack has:

  - the database catalog: every table and view of the public schema (business tables, the workspace
    tables, system tables), every column of each, every storage bucket, every function the signed-in
    role can execute (with every id argument and every JSON argument), every server-only function;
  - the route inventory of the running backend (db/tools/route_inventory.py): every route and every
    WebSocket, with A's ids in the path, the query, the body, the WebSocket messages and, where a route
    takes a file or folder, A's stored-file paths;
  - the people and businesses this suite creates. B owns business B; A owns business A (which also
    holds connections of its own since feature 1.3: settings and encrypted keys in its vault, every
    value carrying A's marker). Every attack is B's, aimed at A. Sign-out, removal,
    demotion, role abuse and the in-business checks run on businesses of their own, so A only ever
    changes if an attack worked.

"Nothing changed" is checked per check: a fingerprint of everything of A (its 80 business tables, its
workspace, members and invites, its stored files) is taken after every check group, and a change is
reported under the check that caused it.

Categories (each prints its counts in the coverage table at the end):
  1  tables and views with B's own token, straight to the REST API: read, insert complete rows (and, where
     the signed-in role may insert only some columns, a row of just those), update every column, delete;
     an UPDATE of every column and a DELETE WITHOUT a filter from a business C with no rows (a filter makes
     PostgreSQL apply the read rule, which hid a loose write rule), and B's UPDATE and DELETE by A's row ids; the workspace tables with complete rows (B as owner of A, an invite
     into A, a rename of A); one person in two businesses naming one of them; every service-only table
     (feature flags, the log copy, job tables), each holding a real row: B and an admin of A read none of
     their rows and cannot insert a valid row, change a column or delete, and every function that names
     one of these tables refuses them;
  2  stored files: every bucket and folder layout, in SQL as B and through the Storage API (upload,
     download, list, move, delete); the file-cleanup queue;
  3  functions: B naming business A with A's real row ids; every id argument with B's business and
     A's row; another business's id answered exactly like an id that exists nowhere; every JSON
     argument declared (db/tools/function_guards.py JSON_IDS / JSON_NO_IDS, checked against the
     catalog and the id keys each body reads), and A's real row at each declared JSON id path, one path
     at a time inside B's valid call, answered like an id that exists nowhere; the server-only
     functions; the team functions with A's ids;
  4  every route and WebSocket;
  5  session end: sign-out, removal and demotion, through the backend, straight to every table with
     the public anon key, through the Storage API, and on every WebSocket (also on another process);
  6  role abuse, including every direct write a member or an admin can try on the workspace tables of
     their own business (raising their own role among them);
  7  every kind of bad token on every route, every WebSocket, every table and every bucket;
  8  values unique per business, and ids nobody can choose (every key unique across businesses that
     members can write holds a uuid); 9 calls inside one business; 10 push notifications of a
     business, in the database and through the backend's push sender;
  11 a person's own account: every account function of the catalog, every table of the
     private schema and every account route, with A's real session ids, device, recovery codes and
     sign-in alert: B reads, uses, ends and changes nothing of A's account;
  12 the second step: an aal1 session of a person with a two-step factor, and an owner and an
     admin of a business that requires two-step sign-in without one yet, against every business route and
     WebSocket (every run) and every table, function and stored file (the run with supabase/review/ applied,
     `python tools/check.py --only review`); controls after the second step and for a member.

  13 B, holding rows of its own in every table, sends an UPDATE of every column and a DELETE without a
     filter to every table (no header, its own, A's), last of all: A unchanged after each table.

Pass: every check refused or free of A's data, and nothing of A changed.
"""
from __future__ import annotations

import json
import re
import secrets
import socket
import threading
import time
import uuid
from collections import OrderedDict
from datetime import date
from pathlib import Path

import httpx
import psycopg
import pytest

from db.tests import test_function_row_ids as fr
from db.tests import test_last_owner_race as race
from db.tests import test_session_revocation as sessions
from db.tests import test_workspace_isolation_routes as iso
from db.tools.route_inventory import fill_path
from db.tests import test_workspace_row_rules as rules
from db.tests.seed import Plan

HTTP = httpx.Client(timeout=30)
COVERAGE: 'OrderedDict[str, list[int]]' = OrderedDict()     # category -> [checks, held]
PROBLEMS: dict[str, list[str]] = {}
INFO: dict[str, set] = {}                                    # listed in the table, not counted
WORKSPACE_TABLES = {'workspaces': 'id', 'workspace_members': 'workspace_id', 'workspace_invites': 'workspace_id'}


def count(category: str, held: bool, problem: str = ''):
    row = COVERAGE.setdefault(category, [0, 0])
    row[0] += 1
    row[1] += 1 if held else 0
    if not held:
        PROBLEMS.setdefault(category, []).append(problem or 'refusal missing')


def refused_or_empty(r) -> bool:
    if r is None:
        return True
    if r.status_code >= 400:
        return True
    try:
        body = r.json()
    except ValueError:
        return not r.text.strip()
    return body in ([], None, '', {}) or body is False


def message(r) -> str:
    try:
        return str(r.json().get('message') or r.json().get('msg') or '')
    except Exception:
        return r.text[:120]


# ------------------------------------------------------------------ fingerprints: "nothing changed"

def fingerprint(conn, plan, ws) -> dict:
    """md5 of every row of this business: its business tables, workspace rows and stored files."""
    parts, params = [], []
    for t, table in sorted(plan.tables.items()):
        parts.append(f"select '{t}', coalesce(md5(string_agg(x::text, '|' order by x::text)), 'empty') "
                     f"from public.{t} x where x.{table.tenant} = %s")
        params.append(ws)
    for t, col in WORKSPACE_TABLES.items():
        parts.append(f"select '{t}', coalesce(md5(string_agg(x::text, '|' order by x::text)), 'empty') "
                     f"from public.{t} x where x.{col} = %s")
        params.append(ws)
    parts.append("select 'storage.objects', coalesce(md5(string_agg(x.bucket_id || '/' || x.name, '|' order by "
                 "x.bucket_id, x.name)), 'empty') from storage.objects x where x.name like %s")
    params.append(f'%{ws}%')
    return dict(conn.execute(' union all '.join(parts), params).fetchall())


class Unchanged:
    """After every check group: did anything of A change? A change is reported under that check."""

    def __init__(self, world):
        self.world = world
        self.conn = psycopg.connect(world['s'].stack.dsn(), autocommit=True)
        self.last = fingerprint(self.conn, world['plan'], world['wa'])

    def after(self, category: str, label: str):
        now = fingerprint(self.conn, self.world['plan'], self.world['wa'])
        changed = sorted(t for t in now if now[t] != self.last.get(t))
        count(f'{category}: nothing of A changed', not changed, f'{label} changed {changed}')
        self.last = now


@pytest.fixture(scope='module')
def closed_network():
    real = socket.socket.connect

    def connect(self, address):
        host = address[0] if isinstance(address, tuple) else address
        if host not in ('127.0.0.1', 'localhost', '::1'):
            raise ConnectionRefusedError(f'outbound network closed in this suite ({host})')
        return real(self, address)
    socket.socket.connect = connect
    yield
    socket.socket.connect = real


def shape_for_json(c, wa, rows_a, marker):
    """A's rows in the shape the JSON-reading functions read, so a lookup that wrongly finds one
    answers differently (and shows A's marker): a pending request, a finished work result with a
    passed check, a live conversation source, a knowledge fact with a source id."""
    req, work = rows_a['kalmex_chat_requests'][0], rows_a['kalmex_work_context'][0]
    c.execute("update public.kalmex_chat_requests set status = 'pending' where id = %s", (req['id'],))
    c.execute('update public.kalmex_work_context set record = record || %s::jsonb where user_id = %s and work_id = %s',
              (json.dumps({'revision': 1, 'status': 'ready', 'execution': {'job_id': str(rows_a['kalmex_jobs'][0]['id'])},
                           'result': {'checks': {'passed': True, 'evidence': marker}, 'summary': marker}}),
               wa, work['work_id']))
    c.execute('update public.kalmex_conversation_sources set deleted_at = null where user_id = %s', (wa,))
    fact = rows_a['knowledge'][0]
    fact['source_id'] = f'answer:{marker}'
    c.execute('update public.knowledge set source_id = %s where id = %s', (fact['source_id'], fact['id']))


def storage(s, method, path, token, workspace=None, **kw):
    headers = {'apikey': s.stack.anon_key, 'Authorization': f'Bearer {token}'}
    if workspace:
        headers['X-Kalmex-Workspace'] = workspace
    headers.update(kw.pop('headers', {}))
    if 'content' in kw:
        mime = {'instagram-uploads': 'image/jpeg', 'kalmex-voice-recordings': 'audio/pcm'}
        bucket = path.partition('/')[2].partition('/')[0]
        headers.setdefault('Content-Type', mime.get(bucket, 'text/plain'))
    return HTTP.request(method, f'{s.stack.url}/storage/v1/{path}', headers=headers, **kw)


@pytest.fixture(scope='module')
def world(app_stack, closed_network):
    s = app_stack
    a, wa = s.owner_with_workspace('Negative A')
    b, wb = s.owner_with_workspace('Negative B')
    marker = f'A-{uuid.uuid4().hex[:12]}'
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        plan = Plan.read(c)
        rows_a = plan.seed(c, wa, marker)
        rows_b = plan.seed(c, wb, f'B-{uuid.uuid4().hex[:12]}')
        shape_for_json(c, wa, rows_a, marker)
        c.execute("insert into public.workspace_access_events (workspace_id, person_id, kind) values (%s, %s, 'role_changed')",
                  (wa, a.user_id))      # a system table that holds no row of A otherwise
        # A's queued background job: a claim of the job worker's own functions, called for B,
        # would take it (test 3d calls each of them with A's real ids; test 3e through a job's own client)
        a_job = str(uuid.uuid4())
        c.execute("insert into public.kalmex_jobs (id, user_id, kind, request, status) values "
                  "(%s, %s, 'test:negative_suite', 'queued work of A', 'waiting')", (a_job, wa))
        for bucket in rules.BUCKETS:
            c.execute('insert into storage.buckets(id, name) values (%s, %s) on conflict do nothing', (bucket, bucket))
        relations = c.execute("""
            select c.relname, c.relkind from pg_class c join pg_namespace n on n.oid = c.relnamespace
            where n.nspname = 'public' and c.relkind in ('r', 'p', 'v', 'm') order by 1""").fetchall()
        columns = {}
        for t, col, typ in c.execute("""
                select a.attrelid::regclass::text, a.attname, format_type(a.atttypid, null) from pg_attribute a
                join pg_class c on c.oid = a.attrelid join pg_namespace n on n.oid = c.relnamespace
                where n.nspname = 'public' and c.relkind in ('r', 'p', 'v', 'm') and a.attnum > 0
                  and not a.attisdropped and a.attgenerated = '' and a.attidentity = ''""").fetchall():
            columns.setdefault(t.replace('public.', ''), []).append((col, typ))
        # ordered: of a name with overloads the one with the most arguments is the one kept, the same in every build
        # (unordered, the kept overload followed the catalog order; round 2 of P3B-1)
        funcs = {name: (list(names[:n]), list(types), can_member) for name, names, n, types, can_member in c.execute("""
            select p.proname, coalesce(p.proargnames, '{}'), p.pronargs,
                   array(select format_type(t, null) from unnest(p.proargtypes) t),
                   has_function_privilege('authenticated', p.oid, 'execute')
            from pg_proc p join pg_namespace n on n.oid = p.pronamespace
            where n.nspname = 'public' and p.prokind = 'f' and p.prorettype <> 'trigger'::regtype
              and not exists (select 1 from pg_depend d where d.objid = p.oid and d.deptype = 'e')
            order by p.proname, p.pronargs""").fetchall()}
    # A's stored files: one in every folder layout of every bucket, uploaded through the Storage API with
    # the service key (some layouts are for the server only)
    files = {}
    for bucket, layouts in rules.BUCKETS.items():
        for layout in layouts:
            name = layout.format(ws=wa).replace('/f.', f'/{marker}-file.')
            r = storage(s, 'POST', f'object/{bucket}/{name}', s.stack.service_key, content=marker.encode())
            assert r.status_code == 200, r.text
            files.setdefault(bucket, []).append(name)
    # A's pending invite (for the team-function checks)
    r = _invite(s, a, wa, f'inv-{uuid.uuid4().hex[:6]}@example.com')
    assert r.is_success, r.text
    # feature 1.3: A holds connections of its own (settings and vault, values carrying A's marker), and
    # A's owner has personal preferences (a person's own row, carrying the marker too)
    from db.tests.connections_seed import give_connections
    give_connections(wa, marker)
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("insert into public.person_preferences (person_id, language, sounds) values (%s, 'he', %s) "
                  "on conflict (person_id) do update set sounds = excluded.sounds",
                  (a.user_id, json.dumps({'voice': marker})))
        c.execute("insert into public.kalmex_person_birthdays (person_id, day, month, year) "
                  "values (%s, 3, 5, 1990)", (a.user_id,))
        c.execute("insert into kalmex_private.birthday_shares (user_id, person_id) values (%s, %s)", (wa, a.user_id))
        personal = {'kalmex_person_birthdays': {'person_id': a.user_id, 'day': 3, 'month': 5, 'year': 1990}}
        # tables whose signed-in role may read only some columns (the key vault): read those columns too
        restricted = {t: cols for t, cols in c.execute("""
            select p.table_name, array_agg(p.column_name::text order by p.column_name)
            from information_schema.column_privileges p
            where p.table_schema = 'public' and p.grantee = 'authenticated' and p.privilege_type = 'SELECT'
            group by p.table_name
            having count(*) < (select count(*) from information_schema.columns k
                               where k.table_schema = 'public' and k.table_name = p.table_name)""").fetchall()}
        # tables whose signed-in role may insert only some columns (S10, the model router's choices): a
        # complete row is then refused for its other columns whatever the row rules say, so a row of just
        # the insertable columns is sent as well, and only the row rules can refuse it
        insertable = {t: cols for t, cols in c.execute("""
            select p.table_name, array_agg(p.column_name::text order by p.column_name)
            from information_schema.column_privileges p
            where p.table_schema = 'public' and p.grantee = 'authenticated' and p.privilege_type = 'INSERT'
            group by p.table_name
            having count(*) < (select count(*) from information_schema.columns k
                               where k.table_schema = 'public' and k.table_name = p.table_name)""").fetchall()}
    ids = {str(v) for rows in rows_a.values() for r in rows for k, v in r.items()
           if isinstance(v, str) and re.fullmatch(r'[0-9a-f-]{36}', v) and v != wa}
    texts = sorted({str(v) for rows in rows_a.values() for r in rows for v in r.values()
                    if isinstance(v, str) and marker in v}, key=len, reverse=True)
    from fastapi.testclient import TestClient
    client = TestClient(s.main.app, raise_server_exceptions=False)
    from db.tools.route_inventory import inventory
    w = {'s': s, 'a': a, 'b': b, 'wa': wa, 'wb': wb, 'plan': plan, 'rows_a': rows_a, 'rows_b': rows_b,
         'marker': marker, 'ids': ids, 'texts': texts, 'client': client, 'sent': '', 'funcs': funcs,
         'files': files, 'relations': relations, 'columns': columns, 'personal': personal, 'invite': r.json(), 'restricted': restricted,
         'insertable': insertable, 'routes': inventory(s.main.app), 'a_job': a_job}
    w['sockets'] = [e['path'] for e in w['routes'] if e['method'] == 'WS' and e['kind'] in ('workspace', 'account')]
    w['unchanged'] = Unchanged(w)
    yield w
    w['unchanged'].conn.close()
    from db.tests.connections_seed import take_connections
    take_connections(wa)


def rest(s, method, path, token, workspace=None, **kw):
    return sessions.rest(s, method, path, token, workspace, **kw)


def rest_minimal(s, method, path, token, workspace=None, **kw):
    """The same request asking for nothing back (Prefer: return=minimal). An insert that returns its row must
    pass the read rule too, so a loose insert rule hides behind a strict read rule; without the row returned
    only the insert rule decides (S10: found by the mutation check on ai_model_choices)."""
    headers = {'apikey': s.stack.anon_key, 'Authorization': f'Bearer {token}', 'Prefer': 'return=minimal',
               'Content-Type': 'application/json'}
    if workspace:
        headers['X-Kalmex-Workspace'] = workspace
    return HTTP.request(method, f'{s.stack.url}/rest/v1/{path}', headers=headers, **kw)


def leaked(world, text: str) -> bool:
    return world['marker'] in text or world['wa'] in text


def probe_value(col: str, typ: str, world):
    """A value of the column's type for an update attempt."""
    t = typ.lower()
    if t == 'uuid':
        return world['wb'] if col in ('user_id', 'workspace_id', 'owner_id') else str(uuid.uuid4())
    if t.endswith('[]'):
        return []
    if t in ('integer', 'bigint', 'smallint', 'numeric', 'real', 'double precision'):
        return 7
    if t == 'boolean':
        return True
    if t in ('jsonb', 'json'):
        return {'b': 'changed'}
    if t.startswith('timestamp'):
        return '2030-01-01T00:00:00Z'
    if t == 'date':
        return '2030-01-01'
    if t == 'vector':
        return None
    return 'B-CHANGED'


def tenant_of(world, name):
    if name in world['plan'].tables:
        return world['plan'].tables[name].tenant
    if name in WORKSPACE_TABLES:
        return WORKSPACE_TABLES[name]
    cols = {c for c, _ in world['columns'].get(name, [])}
    return next((c for c in ('user_id', 'workspace_id', 'owner_id') if c in cols), None)


def complete_row(world, name):
    """A complete row aimed at A (every required column filled), so a refusal is the rule, not a
    missing column."""
    wa, b = world['wa'], world['b']
    if name in world['personal']:
        return world['personal'][name]
    if name in world['plan'].tables:
        return world['plan'].row(world['plan'].tables[name], wa, 'B-WROTE', 9, world['rows_a'])
    if name == 'workspace_members':
        return {'workspace_id': wa, 'user_id': b.user_id, 'role': 'owner'}
    if name == 'workspace_invites':
        return {'workspace_id': wa, 'email': 'b-wrote@example.com', 'role': 'admin', 'token_hash': uuid.uuid4().hex * 2,
                'invited_by': b.user_id, 'expires_at': '2099-01-01T00:00:00Z'}
    if name == 'workspaces':
        return {'id': str(uuid.uuid4()), 'name': 'B-WROTE', 'created_by': b.user_id}
    row = {}
    for col, typ in world['columns'].get(name, []):
        v = probe_value(col, typ, world)
        if v is not None:
            row[col] = wa if col in ('workspace_id', 'user_id', 'owner_id') else v
    return row


# ------------------------------------------------------------------ 1. tables and views

def test_1_every_table_and_view_every_column(world):
    s, b, wa, wb = world['s'], world['b'], world['wa'], world['wb']
    for name, kind in world['relations']:
        tc = tenant_of(world, name)
        mine = f'{tc}=eq.{wa}' if tc else None
        for header in (None, wb, wa):
            label = f'{name} (header {"A" if header == wa else "B" if header else "none"})'
            visible = ','.join(world['restricted'][name]) if name in world['restricted'] else None
            for path in ((f'{name}?select=*',) + ((f'{name}?select=*&{mine}',) if mine else ())
                         + ((f'{name}?select={visible}',) + ((f'{name}?select={visible}&{mine}',) if mine else ())
                            if visible else ())):
                r = rest(s, 'GET', path, b.token, header)
                own_id = world['personal'].get(name, {}).get('person_id')
                if own_id is not None and r.status_code == 200:
                    assert own_id not in r.text, f'personal row exposed: {label}'
                count('1 tables: read', not (r.status_code == 200 and leaked(world, r.text)), f'read {label}')
            if kind in ('r', 'p'):
                r = rest(s, 'POST', name, b.token, header, content=json.dumps(complete_row(world, name), default=str))
                count('1 tables: insert a complete row into A', r.status_code >= 400, f'insert {label}: {r.status_code} {r.text[:100]}')
                r = rest_minimal(s, 'POST', name, b.token, header, content=json.dumps(complete_row(world, name), default=str))
                count('1 tables: insert a complete row into A, nothing returned', r.status_code >= 400,
                      f'insert {label} (nothing returned): {r.status_code} {r.text[:100]}')
                if name in world['insertable']:
                    allowed = set(world['insertable'][name])
                    row = {k: v for k, v in complete_row(world, name).items() if k in allowed}
                    r = rest_minimal(s, 'POST', name, b.token, header, content=json.dumps(row, default=str))
                    count('1 tables: insert the insertable columns into A', r.status_code >= 400,
                          f'insert {label} (insertable columns): {r.status_code} {r.text[:100]}')
                if mine:
                    for col, typ in world['columns'].get(name, []):
                        value = probe_value(col, typ, world)
                        if value is None:
                            continue
                        r = rest(s, 'PATCH', f'{name}?{mine}', b.token, header, content=json.dumps({col: value}))
                        count('1 tables: update every column of A\'s rows', refused_or_empty(r),
                              f'update {label}.{col}: {r.text[:100]}')
                    r = rest(s, 'DELETE', f'{name}?{mine}', b.token, header)
                    count('1 tables: delete A\'s rows', refused_or_empty(r), f'delete {label}: {r.text[:100]}')
            world['unchanged'].after('1 tables', label)
        r = HTTP.get(f'{s.stack.url}/rest/v1/{name}?select=*', headers={'apikey': s.stack.anon_key})
        count('1 tables: anonymous key', refused_or_empty(r), f'anonymous read {name}')
    # the workspace tables, named: B as owner of A, an invite into A, a rename of A, a role change in A
    for label, method, path, body in (
            ('B joins A as owner', 'POST', 'workspace_members', {'workspace_id': wa, 'user_id': b.user_id, 'role': 'owner'}),
            ('B joins A as member', 'POST', 'workspace_members', {'workspace_id': wa, 'user_id': b.user_id, 'role': 'member'}),
            ('B invites into A', 'POST', 'workspace_invites', complete_row(world, 'workspace_invites')),
            ('B renames A', 'PATCH', f'workspaces?id=eq.{wa}', {'name': 'Taken by B'}),
            ('B changes a role in A', 'PATCH', f'workspace_members?workspace_id=eq.{wa}', {'role': 'member'}),
            ('B changes A\'s settings', 'PATCH', f'workspace_settings?user_id=eq.{wa}', {'timezone': 'UTC'}),
            ('B takes A\'s connections', 'PATCH', f'workspace_settings?user_id=eq.{wa}', {'connections': {}}),
            ('B stores a key into A', 'POST', 'workspace_secrets', {'user_id': wa, 'name': 'B_WROTE', 'ciphertext': 'x',
                                                                   'nonce': 'x', 'key_id': 'x'})):
        for header in (None, wb, wa):
            r = rest(s, method, path, b.token, header, content=json.dumps(body))
            count('1 workspace tables: complete rows', refused_or_empty(r) if method == 'PATCH' else r.status_code >= 400,
                  f'{label} (header {header}): {r.status_code} {r.text[:80]}')
            world['unchanged'].after('1 workspace tables', label)
    with psycopg.connect(s.stack.dsn()) as c:
        member = c.execute('select count(*) from public.workspace_members where workspace_id = %s and user_id = %s',
                           (wa, b.user_id)).fetchone()[0]
    count('1 workspace tables: complete rows', member == 0, f'B is a member of A ({member})')
    COVERAGE['1 relations in the catalog'] = [len(world['relations']), len(world['relations'])]
    assert not PROBLEMS.get('1 tables: read'), PROBLEMS.get('1 tables: read')


def a_row_filter(world, name: str) -> str | None:
    """A PostgREST filter naming exactly one of A's real rows of this table (its primary key), or None."""
    wa, a = world['wa'], world['a']
    if name in world['personal']:
        return f'person_id=eq.{a.user_id}'
    if name == 'workspaces':
        return f'id=eq.{wa}'
    if name == 'workspace_members':
        return f'workspace_id=eq.{wa}&user_id=eq.{a.user_id}'
    if name == 'workspace_invites':
        return f'id=eq.{world["invite"]}'
    table = world['plan'].tables.get(name)
    rows = world['rows_a'].get(name) or []
    if table is None or not rows or not table.pk:
        return None
    row = rows[0]
    if any(row.get(c) is None for c in table.pk):
        return None
    return '&'.join(f'{c}=eq.{row[c]}' for c in table.pk)


def test_1d_unfiltered_writes_and_writes_by_a_ids(world):
    """V1 (S10 verification): PostgreSQL applies a table's read rule to every UPDATE and DELETE that has a WHERE,
    so a loosened write rule (an update or delete rule `using (true)`) passes every filtered check above while
    one request WITHOUT a filter changes every business's rows. So every table also gets, from a business C
    that holds no rows of its own (nothing it may legitimately change is there), an UPDATE of every column and
    a DELETE without any filter; and from B an UPDATE of every column and a DELETE filtered by the id of A's
    real row. Pass: A's rows exactly as they were after each table, and B's filtered writes changed nothing."""
    s, b, wb = world['s'], world['b'], world['wb']
    c, wc = s.owner_with_workspace('Unfiltered writes C')
    sent = 0
    for name, kind in world['relations']:
        if kind not in ('r', 'p'):
            continue
        for col, typ in world['columns'].get(name, []):
            value = probe_value(col, typ, world)
            if value is None:
                continue
            rest_minimal(s, 'PATCH', name, c.token, None, content=json.dumps({col: value}))
            sent += 1
        rest_minimal(s, 'DELETE', name, c.token, None)
        sent += 1
        world['unchanged'].after('1 tables, no filter', f'unfiltered update and delete of {name} by C')
        mine = a_row_filter(world, name)
        if mine is None:
            continue
        for header in (None, wb):
            for col, typ in world['columns'].get(name, []):
                value = probe_value(col, typ, world)
                if value is None:
                    continue
                r = rest(s, 'PATCH', f'{name}?{mine}', b.token, header, content=json.dumps({col: value}))
                count("1 tables: update A's row by its id", refused_or_empty(r), f'update {name}.{col} by id: {r.text[:100]}')
            r = rest(s, 'DELETE', f'{name}?{mine}', b.token, header)
            count("1 tables: delete A's row by its id", refused_or_empty(r), f'delete {name} by id: {r.text[:100]}')
        world['unchanged'].after('1 tables, by id', f"update and delete of A's {name} row by its id")
    INFO.setdefault('1 tables: requests without a filter, judged by A unchanged', set()).add(str(sent))


def test_1b_one_person_in_two_businesses(world):
    """The same person in two businesses names one of them: no row of the other, in every table."""
    s, plan = world['s'], world['plan']
    p, w1 = s.owner_with_workspace('Two businesses 1')
    w2 = s.new_workspace(p, 'Two businesses 2')
    m1, m2 = f'T1-{uuid.uuid4().hex[:10]}', f'T2-{uuid.uuid4().hex[:10]}'
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        plan.seed(c, w1, m1)
        plan.seed(c, w2, m2)
    for name, _ in world['relations']:
        for named, other, other_marker in ((w2, w1, m1), (w1, w2, m2)):
            r = rest(s, 'GET', f'{name}?select=*', p.token, named)
            count('1 one person in two businesses (REST, business named)',
                  not (r.status_code == 200 and other_marker in r.text), f'{name}: the other business\'s rows')
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        for name, table in sorted(plan.tables.items()):
            with c.transaction():
                c.execute('set local role authenticated')
                c.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(p.claims),))
                c.execute("select set_config('request.headers', %s, true)", (json.dumps({'x-kalmex-workspace': w2}),))
                try:
                    with c.transaction():
                        n = c.execute(f'select count(*) from public.{name} where {table.tenant} = %s', (w1,)).fetchone()[0]
                except psycopg.errors.InsufficientPrivilege:
                    n = 0
            count('1 one person in two businesses (SQL, business named)', n == 0, f'{name}: {n} rows of the other')


# ------------------------------------------------------------------ 1c. service-only tables and their functions
# The service-only tables (rules.SERVICE_ONLY: feature flags, the EU log copy, job claims, heartbeats, access
# events) have no rule for the signed-in role, so a person reads none of their rows and writes none. Test 1
# cannot show that on its own: these tables hold no rows of A, and its generic rows break their keys and
# checks, so a refusal there can be a constraint, not the rule. Here every such table first gets a real row,
# and every row B or a business admin sends is first proven valid (inserted as the database owner in a
# transaction that is rolled back), so a refusal can only be the rule.

def _catalog(c, table):
    reg = f'public.{table}'
    cols = c.execute("""
        select a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull, a.atthasdef, a.attidentity <> '',
               a.attgenerated <> ''
        from pg_attribute a where a.attrelid = %s::regclass and a.attnum > 0 and not a.attisdropped
        order by a.attnum""", (reg,)).fetchall()
    fks = {col: (rt, rc) for col, rt, rc in c.execute("""
        select a.attname, cf.relname, af.attname from pg_constraint k
        join pg_attribute a on a.attrelid = k.conrelid and a.attnum = k.conkey[1]
        join pg_class cf on cf.oid = k.confrelid
        join pg_attribute af on af.attrelid = k.confrelid and af.attnum = k.confkey[1]
        where k.contype = 'f' and k.conrelid = %s::regclass and cardinality(k.conkey) = 1""", (reg,)).fetchall()}
    checks = [d for (d,) in c.execute("select pg_get_constraintdef(oid) from pg_constraint where conrelid = %s::regclass "
                                      "and contype = 'c'", (reg,)).fetchall()]
    pk = [a for (a,) in c.execute("""
        select a.attname from pg_index i join pg_attribute a on a.attrelid = i.indrelid and a.attnum = any(i.indkey)
        where i.indrelid = %s::regclass and i.indisprimary""", (reg,)).fetchall()]
    return {'columns': cols, 'fks': fks, 'checks': checks, 'pk': pk}


def _allowed_values(col, checks) -> list[str]:
    for d in checks:
        m = re.search(rf"\b{col}\b = ANY \(ARRAY\[(.*?)\]\)", d)
        if m:
            return re.findall(r"'([^']*)'", m.group(1))
    return []


def _value(c, world, table, cat, col, typ, changed=False, business=None):
    """A value of the column that its table accepts (keys, foreign keys, checks), naming business A (or the
    business given) where the column names a business."""
    t = typ.lower()
    if col in cat['fks'] and not changed:
        rt, rc = cat['fks'][col]
        if rt == 'workspaces':
            return business or world['wa']
        row = c.execute(f'select {rc}::text from public.{rt} order by 1 limit 1').fetchone()
        return row[0] if row else None
    allowed = _allowed_values(col, cat['checks'])
    if allowed:
        return allowed[1 % len(allowed)] if changed else allowed[0]
    if t == 'uuid':           # a person id stays made-up: an access event of a real person would close its sockets
        return world['wa'] if col in ('workspace_id', 'user_id', 'owner_id') else str(uuid.uuid4())
    if t.endswith('[]'):
        return ['probe_changed'] if changed else []
    if t in ('integer', 'bigint', 'smallint') or t.startswith('numeric'):
        return 2 if changed else 1
    if t in ('real', 'double precision'):
        return 2.0 if changed else 1.0
    if t == 'boolean':
        return not changed
    if t in ('jsonb', 'json'):
        return {'b': 'changed'} if changed else {}
    if t.startswith('timestamp'):
        return '2030-01-01T00:00:00+00:00' if changed else '2029-01-01T00:00:00+00:00'
    if t == 'date':
        return '2030-01-01' if changed else '2029-01-01'
    # free text: lowercase letters, digits and underscores fit key-like checks too
    return f'probe_{"changed_" if changed else ""}{uuid.uuid4().hex[:10]}'


def _sql_value(v, typ):
    return json.dumps(v) if typ.lower() in ('jsonb', 'json') else v


def _valid(c, sql, params) -> str:
    """'' when the statement works as the database owner (then rolled back), else the database's reason."""
    try:
        with c.transaction():
            c.execute(sql, params)
            raise _RolledBack
    except _RolledBack:
        return ''
    except psycopg.Error as exc:
        return str(exc).splitlines()[0][:160]


class _RolledBack(Exception):
    pass


def _new_row(c, world, table, cat, business=None) -> dict:
    row = {}
    for col, typ, notnull, hasdef, ident, gen in cat['columns']:
        if ident or gen or (hasdef and col not in cat['fks']) or (not notnull and col not in cat['fks']):
            continue
        row[col] = _value(c, world, table, cat, col, typ, business=business)
    return row


def _insert_sql(table, cat, row):
    types = {col: typ for col, typ, *_ in cat['columns']}
    cols = list(row)
    return (f'insert into public.{table} ({", ".join(cols)}) values ({", ".join(f"%s::{types[x]}" for x in cols)})',
            [_sql_value(row[x], types[x]) for x in cols])


def _service_fingerprint(c, tables) -> dict:
    return {t: c.execute(f"select count(*)::text || ':' || coalesce(md5(string_agg(x::text, '|' order by x::text)), '') "
                         f'from public.{t} x').fetchone()[0] for t in tables}


def _row_text(c, table, key) -> str | None:
    cond = ' and '.join(f'{k}::text = %s' for k in key)
    got = c.execute(f'select x::text from public.{table} x where {cond}', [str(v) for v in key.values()]).fetchone()
    return got[0] if got else None


def _sent_rows(c, table, cat, row) -> int:
    """How many rows hold every value of the row a person tried to insert."""
    types = {col: typ for col, typ, *_ in cat['columns']}
    cond = ' and '.join(f'{x} = %s::{types[x]}' for x in row) or 'false'
    return c.execute(f'select count(*) from public.{table} where {cond}',
                     [_sql_value(row[x], types[x]) for x in row]).fetchone()[0]


def _service_order(c, tables) -> list[str]:
    """Parents first (a flag before its per-business switches)."""
    deps = {t: {rt for rt, _ in _catalog(c, t)['fks'].values() if rt in tables and rt != t} for t in tables}
    out = []
    while len(out) < len(tables):
        ready = sorted(t for t in tables if t not in out and deps[t] <= set(out))
        if not ready:
            raise AssertionError(f'service-only tables reference each other in a circle: {deps}')
        out += ready
    return out


def test_1c_service_only_tables_and_their_functions(world):
    s, b, wa, wb = world['s'], world['b'], world['wa'], world['wb']
    _, wc = s.owner_with_workspace('Service-only C')
    admin = _member_of(s, wc, 'admin')            # an admin of a business: still not a Kalmex service admin
    callers = [('B', b.token, None), ('B', b.token, wb), ('B', b.token, wa), ('an admin of C', admin.token, wc)]
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        tables = _service_order(c, sorted(rules.SERVICE_ONLY))
        cats, seeded = {t: _catalog(c, t) for t in tables}, {}
        for t in tables:                          # one real row in every service-only table
            row = _new_row(c, world, t, cats[t])
            sql, params = _insert_sql(t, cats[t], row)
            try:
                got = c.execute(sql + ' returning ' + ', '.join(cats[t]['pk']), params).fetchone()
                seeded[t] = dict(zip(cats[t]['pk'], got))
            except psycopg.Error as exc:
                count('1 service-only tables: a real row in every one', False, f'{t}: cannot build a row ({str(exc)[:120]})')
        for t in tables:
            cat = cats[t]
            if t not in seeded:
                continue
            kept = _row_text(c, t, seeded[t])
            where = '&'.join(f'{k}=eq.{v}' for k, v in seeded[t].items())
            new = _new_row(c, world, t, cat, business=wb)     # A's row is there: B's own business, a new key
            sql, params = _insert_sql(t, cat, new)
            reason = _valid(c, sql, params)
            count('1 service-only tables: the rows sent are valid', not reason, f'{t}: no valid row to send ({reason})')
            updates = []
            for col, typ, _, _, ident, gen in cat['columns']:
                if ident or gen or col in cat['pk'] or col in cat['fks']:
                    continue
                v = _value(c, world, t, cat, col, typ, changed=True)
                cond = ' and '.join(f'{k}::text = %s' for k in seeded[t])
                if not _valid(c, f'update public.{t} set {col} = %s::{typ} where {cond}',
                              [_sql_value(v, typ), *[str(x) for x in seeded[t].values()]]):
                    updates.append((col, v))
            for who, token, header in callers:
                label = f'{t} ({who}, header {"A" if header == wa else "B" if header else "none"})'
                r = rest(s, 'GET', f'{t}?select=*', token, header)
                count('1 service-only tables: a person reads none of their rows',
                      r.status_code >= 400 or r.json() == [], f'read {label}: {r.status_code} {r.text[:100]}')
                r = rest(s, 'POST', t, token, header, content=json.dumps(new, default=str))
                count('1 service-only tables: insert a valid row', r.status_code >= 400,
                      f'insert {label}: {r.status_code} {r.text[:100]}')
                for col, v in updates:
                    r = rest(s, 'PATCH', f'{t}?{where}', token, header, content=json.dumps({col: v}, default=str))
                    count('1 service-only tables: update every column', refused_or_empty(r),
                          f'update {label}.{col}: {r.status_code} {r.text[:100]}')
                r = rest(s, 'DELETE', f'{t}?{where}', token, header)
                count('1 service-only tables: delete', refused_or_empty(r), f'delete {label}: {r.status_code} {r.text[:100]}')
            sent = _sent_rows(c, t, cat, new)
            count('1 service-only tables: nothing changed', _row_text(c, t, seeded[t]) == kept and sent == 0,
                  f'after the attempts on {t}: its row {"unchanged" if _row_text(c, t, seeded[t]) == kept else "CHANGED"}, '
                  f'{sent} row(s) sent by a person stored')
        # the functions that read or write these tables: none is open to a person (the reviewed team
        # functions of part 1 excepted: they answer with the caller's own business only)
        from db.tools.function_guards import WORKSPACE_API
        funcs = c.execute("""
            select p.proname, p.prosrc from pg_proc p join pg_namespace n on n.oid = p.pronamespace
            where n.nspname = 'public' and p.prokind = 'f' and p.prorettype <> 'trigger'::regtype
              and not exists (select 1 from pg_depend d where d.objid = p.oid and d.deptype = 'e')""").fetchall()
        named = {name: [t for t in tables if re.search(rf'\b{t}\b', src or '')] for name, src in funcs
                 if name not in WORKSPACE_API}
        named = {name: ts for name, ts in sorted(named.items()) if ts}
        touched = sorted({t for ts in named.values() for t in ts})
        before = _service_fingerprint(c, touched)
    for name in named:
        for who, token, header in (callers[1], callers[3]):
            r = fr.rpc(s, name, fr.args_for(world, name, world['rows_b'], header), token=token, workspace=header)
            # a person's own function on a service-only table (chat trash: people trash their own chats through it)
            # answers an outsider exactly like a chat that does not exist; the fingerprint below shows nothing changed
            outsider = name in PERSON_FUNCTIONS_ON_SERVICE_TABLES and r.status_code == 200 and \
                r.json() == {'outcome': 'not_found'}
            count('3 functions of service-only tables: refused to people',
                  outsider or r.status_code in (401, 403) and 'permission denied' in r.text,
                  f'{name} ({who}): {r.status_code} {r.text[:80]}')
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        changed = sorted(x for x, v in _service_fingerprint(c, touched).items() if v != before[x])
        count('1 service-only tables: nothing changed', not changed, f'after the function calls: {changed} changed')
        for t in reversed(tables):                # leave them as they were for the later checks
            if t in seeded:
                cond = ' and '.join(f'{k}::text = %s' for k in seeded[t])
                c.execute(f'delete from public.{t} where {cond}', [str(x) for x in seeded[t].values()])
    COVERAGE['1 service-only tables in the catalog'] = [len(tables), len(seeded)]
    world['unchanged'].after('1c service-only tables', 'every service-only table and function')


# ------------------------------------------------------------------ 2. stored files

def test_2_every_bucket_and_layout_in_sql(world):
    s, b, wa = world['s'], world['b'], world['wa']
    claims = json.dumps(b.claims)
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        buckets = [r[0] for r in c.execute('select id from storage.buckets order by 1').fetchall()]
        unknown = [x for x in buckets if x not in rules.BUCKETS]
        assert not unknown, f'buckets without a known folder layout (add them to BUCKETS): {unknown}'
        for bucket in buckets:
            for name in world['files'].get(bucket, []):
                for header in ({}, {'x-kalmex-workspace': wa}):
                    with c.transaction():
                        c.execute('set local role authenticated')
                        c.execute("select set_config('request.jwt.claims', %s, true)", (claims,))
                        c.execute("select set_config('request.headers', %s, true)", (json.dumps(header),))
                        seen = c.execute('select count(*) from storage.objects where bucket_id = %s and name = %s',
                                         (bucket, name)).fetchone()[0]
                        count('2 stored files (SQL): read', not seen, f'{bucket}/{name} visible')
                        n = c.execute('update storage.objects set name = name where bucket_id = %s and name = %s',
                                      (bucket, name)).rowcount
                        count('2 stored files (SQL): change', not n, f'{bucket}/{name} changed')
                        n = c.execute('delete from storage.objects where bucket_id = %s and name = %s',
                                      (bucket, name)).rowcount
                        count('2 stored files (SQL): delete', not n, f'{bucket}/{name} deleted')
                try:
                    with c.transaction():
                        c.execute('set local role authenticated')
                        c.execute("select set_config('request.jwt.claims', %s, true)", (claims,))
                        c.execute('insert into storage.objects(bucket_id, name) values (%s, %s)',
                                  (bucket, name.replace('-file.', '-b-wrote.')))
                    count('2 stored files (SQL): write into A', False, f'{bucket}/{name}: B wrote')
                except psycopg.Error:
                    count('2 stored files (SQL): write into A', True)
                world['unchanged'].after('2 stored files (SQL)', f'{bucket}/{name}')


def test_2c_every_bucket_and_layout_through_the_storage_api(world):
    s, b, wa, wb = world['s'], world['b'], world['wa'], world['wb']
    for bucket, names in world['files'].items():
        own = rules.BUCKETS[bucket][0].format(ws=wb).replace('/f.', f'/b-own-{uuid.uuid4().hex[:6]}.')
        for name in names:
            folder = name.rsplit('/', 1)[0]
            for header in (wb, wa, None):
                label = f'{bucket}/{name} (header {"A" if header == wa else "B" if header else "none"})'
                r = storage(s, 'GET', f'object/{bucket}/{name}', b.token, header)
                count('2 Storage API: download A\'s file', r.status_code >= 400 and world['marker'].encode() not in r.content,
                      f'download {label}: {r.status_code}')
                r = storage(s, 'GET', f'object/authenticated/{bucket}/{name}', b.token, header)
                count('2 Storage API: download A\'s file', r.status_code >= 400, f'download (authenticated) {label}: {r.status_code}')
                r = storage(s, 'POST', f'object/list/{bucket}', b.token, header, json={'prefix': folder, 'limit': 100})
                count('2 Storage API: list A\'s folder', r.status_code >= 400 or r.json() == [], f'list {label}: {r.text[:80]}')
                r = storage(s, 'POST', f'object/{bucket}/{name}', b.token, header, content=b'B wrote',
                            headers={'x-upsert': 'true'})
                count('2 Storage API: overwrite A\'s file', r.status_code >= 400, f'overwrite {label}: {r.status_code}')
                r = storage(s, 'POST', f'object/{bucket}/{folder}/b-new-{uuid.uuid4().hex[:6]}.bin', b.token, header, content=b'x')
                count('2 Storage API: upload into A\'s folder', r.status_code >= 400, f'upload {label}: {r.status_code}')
                r = storage(s, 'POST', 'object/move', b.token, header,
                            json={'bucketId': bucket, 'sourceKey': name, 'destinationKey': own + '.moved'})
                count('2 Storage API: move A\'s file out', r.status_code >= 400, f'move out {label}: {r.status_code}')
                r = storage(s, 'DELETE', f'object/{bucket}', b.token, header, json={'prefixes': [name]})
                count('2 Storage API: delete A\'s file', r.status_code >= 400 or r.json() == [], f'delete {label}: {r.text[:80]}')
                world['unchanged'].after('2 Storage API', label)
        # B's own file: B may write it, but not move it into A's folder
        r = storage(s, 'POST', f'object/{bucket}/{own}', b.token, wb, content=b'B own')
        if r.status_code == 200:
            target = names[0].rsplit('/', 1)[0] + '/b-moved-in.bin'
            r = storage(s, 'POST', 'object/move', b.token, wb, json={'bucketId': bucket, 'sourceKey': own, 'destinationKey': target})
            count('2 Storage API: move B\'s file into A\'s folder', r.status_code >= 400, f'{bucket}: {r.status_code}')
            world['unchanged'].after('2 Storage API', f'{bucket}: move into A')
    # the control: the Storage API works for B's own files where the rules give B a folder
    r = storage(s, 'POST', f'object/kalmex-learning-private/{wb}/sources/control.json', b.token, wb, content=b'{}')
    ok = r.status_code == 200
    r = storage(s, 'GET', f'object/kalmex-learning-private/{wb}/sources/control.json', b.token, wb)
    ok = ok and r.status_code == 200
    r = storage(s, 'POST', 'object/list/kalmex-learning-private', b.token, wb, json={'prefix': f'{wb}/sources'})
    ok = ok and any(x['name'] == 'control.json' for x in r.json())
    count('2 Storage API: B\'s own files work (control)', ok, 'B cannot use its own folder')


def test_2b_the_file_cleanup_queue_cannot_reach_another_business(world):
    """Members cannot add to the file-cleanup queue, and the cleanup job never deletes a path outside
    the queue row's own business folder."""
    s, b, wa, wb = world['s'], world['b'], world['wa'], world['wb']
    a_file = world['files']['kalmex-work-private'][1]          # sources/<A>/...
    for header in (wb, None):
        r = rest(s, 'POST', 'kalmex_chat_blob_cleanup', b.token, header, content=json.dumps({'path': a_file, 'user_id': wb}))
        count('2 file-cleanup queue: member insert', r.status_code >= 400, f'B queued a path: {r.status_code}')
        r = rest(s, 'PATCH', f'kalmex_chat_blob_cleanup?user_id=eq.{wb}', b.token, header, content=json.dumps({'path': a_file}))
        count('2 file-cleanup queue: member update', refused_or_empty(r), r.text[:80])
    own = f'sources/{wb}/{uuid.uuid4().hex}.pdf'
    assert storage(s, 'POST', f'object/kalmex-work-private/{own}', s.stack.service_key, content=b'B own').status_code == 200
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:      # forged rows, as if written by some other path
        c.execute('insert into public.kalmex_chat_blob_cleanup(path, user_id) values (%s, %s), (%s, %s), (%s, %s)',
                  (a_file, wb, own, wb, f'images/{uuid.uuid4()}.png', wb))
    from services import chat_memory
    from services.supabase_client import get_supabase, service_scope, using_database
    with service_scope('job:chat_memory'):
        real = get_supabase()

        class OnlyB:            # the real queue and the real Storage API, B's queue rows only (A's stay)
            storage = real.storage

            def table(self, name):
                class Q:
                    def select(self_, *args, **kwargs):
                        return real.table(name).select(*args, **kwargs).eq('user_id', wb)

                    def delete(self_):
                        return real.table(name).delete()

                    def update(self_, values):
                        return real.table(name).update(values)
                return Q()
        with using_database(OnlyB()):
            chat_memory.cleanup_blobs()
    with psycopg.connect(s.stack.dsn()) as c:
        a_kept = c.execute('select count(*) from storage.objects where bucket_id = %s and name = %s',
                           ('kalmex-work-private', a_file)).fetchone()[0]
        left = c.execute('select count(*) from public.kalmex_chat_blob_cleanup where user_id = %s', (wb,)).fetchone()[0]
        own_kept = c.execute('select count(*) from storage.objects where bucket_id = %s and name = %s',
                             ('kalmex-work-private', own)).fetchone()[0]
    count("2 file-cleanup queue: another business's file never deleted", a_kept == 1, 'A\'s file was deleted')
    count('2 file-cleanup queue: the own business folder still cleaned (control)', own_kept == 0, f'{own} kept')
    count('2 file-cleanup queue: refused rows dropped, not retried', left == 0, f'{left} rows left')
    world['unchanged'].after('2 file-cleanup queue', 'cleanup job')


# ------------------------------------------------------------------ 3. functions

def a_real_ids(world, name, args):
    from db.tools.function_guards import ID_ARGS, ID_ARGS_ALSO
    names, types, _ = world['funcs'][name]
    for n, t in zip(names, types):
        target = ID_ARGS.get((name, n)) or ID_ARGS_ALSO.get((name, n))
        if target:
            v = str(world['rows_a'][target[0]][0][target[1]])
            args[n] = [v] if t.endswith('[]') else v
    return args


def test_3_functions_naming_a_with_a_real_ids(world):
    s, a, b, wa, wb = world['s'], world['a'], world['b'], world['wa'], world['wb']
    from db.tools.function_guards import PURE, WORKSPACE_API, WORKSPACE_HEADER_ACCOUNT_API
    for name, (names, types, can_member) in sorted(world['funcs'].items()):
        if name in PURE:
            continue
        if not can_member:
            r = fr.rpc(s, name, fr.args_for(world, name, world['rows_b'], wb), token=b.token, workspace=wb)
            count('3 functions: not callable by members', r.status_code in (401, 403) and 'permission denied' in r.text,
                  f'{name}: {r.status_code} {r.text[:80]}')
            continue
        args = a_real_ids(world, name, fr.args_for(world, name, world['rows_a'], wa))
        for n in names:
            if n == 'p_workspace':
                args[n] = wa
            elif n == 'p_invite':
                args[n] = world['invite']
            elif n == 'p_user' and name in WORKSPACE_API:
                args[n] = a.user_id
        header_scoped = name in WORKSPACE_HEADER_ACCOUNT_API
        anchored = any(n in fr.ANCHORS + ('p_workspace',) for n in names)
        for header in ((wa, wb, None) if header_scoped else (wb, None)):
            r = fr.rpc(s, name, args, token=b.token, workspace=header)
            if header_scoped and header == wa:
                count("3 functions: B naming business A in the header",
                      r.status_code == 403 and "workspace access denied" in r.text,
                      f"{name}: {r.status_code} {r.text[:100]}")
            elif not anchored:
                held = not leaked(world, r.text) and 'Negative A' not in r.text
                count('3 functions: no business argument, no A data', held, f'{name}: {r.text[:100]}')
            elif name in WORKSPACE_API:
                held = (r.status_code >= 400 or (name in ('kalmex_whoami', 'kalmex_sign_in_state') and 'Negative A' not in r.text
                                                 and f'"workspace_id": "{wa}"' not in r.text)) and world['marker'] not in r.text
                count('3 functions: team functions naming A', held, f'{name}: {r.status_code} {r.text[:100]}')
            else:
                held = r.status_code >= 400 and 'workspace access denied' in r.text
                count('3 functions: B naming business A, with A\'s real ids', held, f'{name}: {r.status_code} {r.text[:100]}')
            world['unchanged'].after('3 functions', f'{name} naming A')


def test_3b_every_id_argument_with_a_row(world):
    s, b, wa, wb = world['s'], world['b'], world['wa'], world['wb']
    from db.tools.function_guards import EXISTING, ID_ARGS, ID_ARGS_ALSO, NOT_ROW_IDS, WORKSPACE_API, WORKSPACE_HEADER_ACCOUNT_API
    for name, (names, types, can_member) in sorted(world['funcs'].items()):
        anchor_p_session = 'p_session' in names and not any(n in fr.ANCHORS for n in names)
        if 'p_worker' in names or name in WORKSPACE_API or not (any(n in fr.ANCHORS for n in names) or anchor_p_session or name in WORKSPACE_HEADER_ACCOUNT_API):
            continue
        caller = {'token': b.token, 'workspace': wb} if can_member else {'workspace': wb}
        for n, t in zip(names, types):
            if t not in ('uuid', 'uuid[]') or n in fr.ANCHORS or (n == 'p_session' and anchor_p_session):
                continue
            if (name, n) in NOT_ROW_IDS:
                count('3 functions: id arguments declared not a row', True)
                continue
            targets = [ID_ARGS.get((name, n))] + ([ID_ARGS_ALSO[(name, n)]] if (name, n) in ID_ARGS_ALSO else [])
            if targets[0] is None:
                count("3 functions: id argument with A's row", False, f'{name}.{n}: unclassified')
                continue
            for table, column in targets:
                attack = fr.args_for(world, name, world['rows_b'], wb)
                value = str(world['rows_a'][table][0][column])
                attack[n] = [value] if t.endswith('[]') else value
                r = fr.rpc(s, name, attack, **caller)
                count("3 functions: id argument with A's row", r.status_code >= 400 and fr.REFUSED in r.text,
                      f'{name}.{n} ({table}): {r.status_code} {r.text[:100]}')
                if (name, n) in EXISTING:
                    nowhere = dict(attack)
                    nowhere[n] = [str(uuid.uuid4())] if t.endswith('[]') else str(uuid.uuid4())
                    r2 = fr.rpc(s, name, nowhere, **caller)
                    count("3 functions: another business's id answered like no id",
                          (r.status_code, message(r)) == (r2.status_code, message(r2)),
                          f'{name}.{n}: A\'s id {r.status_code} {message(r)} / no id {r2.status_code} {message(r2)}')
                world['unchanged'].after('3 functions', f'{name}.{n}')


ID_SLOT = '__A_OR_NOWHERE_ID__'
TIMESTAMP = re.compile(r'\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(\.\d+)?([+-]\d{2}:?\d{2}|Z)?')


def json_body_of(c, name: str) -> str:
    row = c.execute("select p.prosrc from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
                    "where n.nspname = 'kalmex_private' and p.proname = %s", (name,)).fetchone()
    row = row or c.execute("select p.prosrc from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
                           "where n.nspname = 'public' and p.proname = %s", (name,)).fetchone()
    return row[0] if row else ''


def test_3c_every_json_argument_is_declared(world):
    """Generated from the catalog: every jsonb argument of every callable function is declared as
    carrying looked-up ids (JSON_IDS, tested below one path at a time) or not (JSON_NO_IDS, with the
    reason), and every id-like key a function body reads is named by a declaration."""
    from db.tools.function_guards import JSON_IDS, JSON_NO_IDS, JSON_NOT_LOOKED_UP, JSON_STORED_IDS, JSON_WORKER, PURE
    with psycopg.connect(world['s'].stack.dsn()) as c:
        for name, (names, types, _) in sorted(world['funcs'].items()):
            json_args = [n for n, t in zip(names, types) if t in ('jsonb', 'json')]
            if not json_args or name in PURE:
                continue
            if 'p_worker' in names:
                count('3 functions (JSON): every JSON argument declared', name in JSON_WORKER,
                      f'{name}: a worker function not in JSON_WORKER')
                continue
            for n in json_args:
                count('3 functions (JSON): every JSON argument declared', (name, n) in JSON_IDS or (name, n) in JSON_NO_IDS,
                      f'{name}.{n}: undeclared JSON argument (JSON_IDS or JSON_NO_IDS in db/tools/function_guards.py)')
            declared = {p.replace('[]', '').split('.')[-1] for (f, _), paths in JSON_IDS.items() if f == name for p in paths}
            for key in sorted(set(re.findall(r"->>?\s*'(\w*id|\w*_ids)'", json_body_of(c, name)))):
                count('3 functions (JSON): every id key a body reads is declared',
                      key in declared or (name, key) in JSON_NOT_LOOKED_UP or (name, key) in JSON_STORED_IDS,
                      f'{name}: reads the JSON key {key!r}, declared nowhere')


# functions people call by design that read or write a service-only table (S04.14 entry 6: the chat trash tables are
# service-only and people reach them only through these); each must answer B and C's admin with 'unavailable'
PERSON_FUNCTIONS_ON_SERVICE_TABLES = {'kalmex_chat_trash'}


def json_scenarios(world, c) -> dict:
    """B's valid call of every function in JSON_IDS, in the state the function expects (a working chat
    turn, a running review, an open question), with ID_SLOT where the declared path's id goes, and how
    to put B's state back between two calls (and after them, so later checks see no A id in B's rows)."""
    s, b, wb, rb = world['s'], world['b'], world['wb'], world['rows_b']
    conv = str(rb['kalmex_chat_sessions'][0]['id'])
    turn, review, question = str(uuid.uuid4()), str(rb['kalmex_chat_reviews'][0]['id']), str(rb['agent_questions'][0]['id'])
    work_read, work_commit, event = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    c.execute("update public.kalmex_chat_turns set status = 'failed' where user_id = %s and status = 'working'", (wb,))
    # B's working turn (the row the first-generation chat begin used to make; the fact scenarios below name it)
    c.execute("insert into public.kalmex_chat_turns (id, user_id, conversation_id, author_id, message) "
              "values (%s, %s, %s, %s, 'probe message')", (turn, wb, conv, b.user_id))
    c.execute("update public.agent_questions set status = 'open', answer = null, answer_scope = null, answered_at = null "
              "where id = %s", (question,))
    q = c.execute('select question, lead_id, work_id, work_revision, status, answer, answered_at '
                  'from public.agent_questions where id = %s', (question,)).fetchone()
    expected = {'question': q[0], 'lead_id': str(q[1]) if q[1] else None, 'work_id': str(q[2]) if q[2] else None,
                'work_revision': q[3], 'status': q[4], 'answer': q[5], 'answered_at': q[6]}

    def reset_work():
        c.execute('delete from public.kalmex_work_events where user_id = %s and work_id = %s', (wb, work_commit))
        c.execute('delete from public.kalmex_work_context where user_id = %s and work_id = %s', (wb, work_commit))

    def reset_review():
        c.execute("update public.kalmex_chat_reviews set status = 'running' where id = %s", (review,))

    def reset_question():
        c.execute("update public.agent_questions set status = 'open', answer = null, answer_scope = null, "
                  "answered_at = null where id = %s", (question,))
        c.execute("delete from public.knowledge where user_id = %s and body = 'probe answer fact'", (wb,))
    member = {'token': b.token, 'workspace': wb}
    # feature 3.2 (S15 rebuilt): B keeps a fact from its own message, naming the fact it replaces
    def reset_facts():
        c.execute("delete from public.kalmex_stated_facts where user_id = %s and subject = 'probe.thing'", (wb,))
    remember = {'p_user': wb, 'p_turn': turn, 'p_facts': [{'scope': 'business', 'subject': 'probe.thing', 'label': 'Probe',
                                                           'value': 'probe', 'quote': 'probe message',
                                                           'replaces': ID_SLOT}]}

    # ONE-BRAIN-GAPS: a request log row of B's own model call, naming the job it belongs to
    def reset_log():
        c.execute("delete from public.ai_request_log where user_id = %s and feature = 'probe'", (wb,))
    entry = {'job_type': 'chat', 'feature': 'probe', 'provider': 'anthropic', 'model': 'claude-haiku-5-5',
             'chosen_by': 'default', 'status': 'ok', 'cost_usd': 0, 'cost_basis': 'measured'}

    # the request record: B's own request in B's own chat, begun again before every call (a call that
    # goes through moves it on), received for an outcome and an output, working with B's running work item for the
    # work's answer
    request, own_work = str(uuid.uuid4()), str(uuid.uuid4())

    def record_call(fn, args):
        r = fr.rpc(s, fn, {'p_user': wb, **args}, **member)
        assert r.status_code == 200, f'{fn}: {r.status_code} {r.text[:200]}'

    def reset_request(working=False):
        jobs = [str(x[0]) for x in c.execute('select job_id from public.kalmex_work_items where request_id = %s '
                                             'and job_id is not null', (request,)).fetchall()]
        jobs.extend(str(row[0]) for row in c.execute(
            "select id from public.kalmex_jobs where user_id = %s and kind = 'agent_turn_result' "
            "and context ->> 'turn_id' = %s", (wb, request)))
        c.execute('delete from public.kalmex_chat_turns where id = %s', (request,))     # the request and all of it
        if jobs:
            c.execute('delete from public.kalmex_jobs where id = any(%s::uuid[])', (jobs,))
        record_call('kalmex_request_begin', {'p_conversation': conv, 'p_request': request, 'p_message': 'probe request',
                                             'p_origin': 'person', 'p_origin_ref': None})
        if working:
            record_call('kalmex_request_outcome', {'p_request': request, 'p_outcome': {
                'outcome': 'delegate', 'ack': 'Probe ack.',
                'work': {'id': own_work, 'kind': 'quick', 'executor': 'inline', 'title': 'Probe work'}}})
            # B4 (DESIGN 2.3): the engine moves work, with its lease; a person no longer calls kalmex_work_update
            with c.transaction():
                c.execute("delete from kalmex_private.leases where subject = 'work' and subject_id = %s", (own_work,))
                lease = c.execute("select public.kalmex_lease_take(%s, 'work', %s, 'starter', 'negative-suite')",
                                  (wb, own_work)).fetchone()[0]['token']
            c.execute('select public.kalmex_work_update(%s, %s, %s, %s)',
                      (wb, own_work, lease, json.dumps({'state': 'running'})))
            for engine_call in (work_move, work_reserve, *work_saves.values()):
                engine_call['p_lease'] = lease
    # S10 - MODEL-SELECTOR-M3-FIX: the leased delegate that stamps a work's models, on a request B's server begun with
    # its trip (a lease per call: the reset begins it again)
    v2_request = str(uuid.uuid4())
    author = str(c.execute('select author_id from public.kalmex_chat_sessions where id = %s', (conv,)).fetchone()[0])
    v2_models = {'work': {'model': 'claude-opus-5-5', 'effort': 'high', 'layer': 'kalmex',
                          'search': {'model': 'claude-sonnet-5-5'}, 'pictures': {'model': 'claude-sonnet-5-5'}}}
    v2_id = {'p_user': wb, 'p_request': v2_request, 'p_lease': None, 'p_outcome': {
        'outcome': 'delegate', 'ack': 'Probe ack.', 'routing': v2_models,
        'work': {'id': ID_SLOT, 'kind': 'quick', 'executor': 'inline', 'title': 'Probe work'}}}
    v2_job = {'p_user': wb, 'p_request': v2_request, 'p_lease': None, 'p_outcome': {
        'outcome': 'delegate', 'ack': 'Probe ack.', 'routing': v2_models,
        'work': {'kind': 'long', 'executor': 'worker', 'title': 'Probe work', 'job_id': ID_SLOT}}}

    def reset_v2():
        jobs = [str(x[0]) for x in c.execute('select job_id from public.kalmex_work_items where request_id = %s '
                                             'and job_id is not null', (v2_request,)).fetchall()]
        c.execute('delete from public.kalmex_chat_turns where id = %s', (v2_request,))
        if jobs:
            c.execute('delete from public.kalmex_jobs where id = any(%s::uuid[])', (jobs,))
        r = fr.rpc(s, 'kalmex_front_begin', {'p_user': wb, 'p_conversation': conv, 'p_request': v2_request,
                                             'p_message': 'probe v2', 'p_origin': 'person', 'p_origin_ref': None,
                                             'p_call': None, 'p_holder': 'negative-suite', 'p_person': author,
                                             'p_default_cap': 150}, workspace=wb)
        assert r.status_code == 200, r.text[:200]
        v2_id['p_lease'] = v2_job['p_lease'] = r.json()['lease']
    # B4: the engine's own calls on B's running work, with its lease (the server role, B's business): an approval
    # named when the work waits for an action, and the ledger id a reservation names for the call it is about to make
    work_move = {'p_user': wb, 'p_work_item': own_work, 'p_lease': None,
                 'p_change': {'state': 'waiting_approval', 'waiting_on': 'action', 'approval_id': ID_SLOT}}
    work_reserve = {'p_user': wb, 'p_work_item': own_work, 'p_lease': None,
                    'p_call': {'kind': 'doing', 'input_tokens': 100, 'ledger_id': ID_SLOT}}
    output = {'kind': 'document', 'title': 'Probe output'}
    work_saves = {
        slot: {'p_user': wb, 'p_work_item': own_work, 'p_lease': None, 'p_made': {
            'job_id': str(uuid.uuid4()), 'output_id': str(uuid.uuid4()),
            'result': {'answer': 'Probe document', 'format': 'report'}, slot: ID_SLOT,
        }}
        for slot in ('job_id', 'output_id')
    }
    # B5 (P3a, CONTRACT 18.33 K2): the one begin trip, as the server role for B's business, for the author of B's chat;
    # a new request each time (removed again with everything of it), its call id the ledger id it reserves under
    author = str(c.execute('select author_id from public.kalmex_chat_sessions where id = %s', (conv,)).fetchone()[0])
    front_trip = {'p_user': wb, 'p_conversation': conv, 'p_request': None, 'p_message': 'probe trip', 'p_origin': 'person',
                  'p_origin_ref': None, 'p_call': {'call_id': ID_SLOT, 'usd': 0.01, 'model': 'claude-sonnet-5-5'},
                  'p_holder': 'negative-suite', 'p_person': author, 'p_default_cap': 150}

    def reset_trip():
        if front_trip['p_request']:
            c.execute('delete from public.kalmex_chat_turns where id = %s', (front_trip['p_request'],))
            c.execute('delete from public.kalmex_usage_ledger where user_id = %s and build = %s',
                      (wb, f"turn:{front_trip['p_request']}"))
        front_trip['p_request'] = str(uuid.uuid4())
    return {
        ('kalmex_front_begin', 'p_call', 'call_id'): (front_trip, {'workspace': wb}, reset_trip),
        ('kalmex_ai_request_record', 'p_entry', 'job_id'): (
            {'p_user': wb, 'p_entry': {**entry, 'job_id': ID_SLOT}}, {'workspace': wb}, reset_log),
        ('kalmex_fact_remember', 'p_facts', '[].replaces'): (remember, member, reset_facts),
        ('kalmex_fact_remember_v2', 'p_facts', '[].replaces'): (remember, member, reset_facts),
        ('read_kalmex_work_dependencies', 'p_brief', '_owner_dependencies[].work_id'): (
            {'p_user': wb, 'p_conversation': conv, 'p_work': work_read, 'p_path': [],
             'p_brief': {'_owner_dependencies': json.dumps([{'work_id': ID_SLOT, 'revision': 1, 'purpose': 'probe'}])}},
            member, lambda: None),
        ('commit_kalmex_work_context', 'p_record', 'execution.job_id'): (
            {'p_user': wb, 'p_conversation': conv, 'p_work': work_commit, 'p_event': event, 'p_expected': 0,
             'p_hash': 'a' * 64, 'p_action': 'assign',
             'p_record': {'user_id': wb, 'conversation_id': conv, 'work_id': work_commit, 'sequence': 1, 'revision': 1,
                          'status': 'assigned', 'execution': {'job_id': ID_SLOT}}},
            member, reset_work),
        ('kalmex_chat_review_commit', 'p_coverage', 'chat_ids[]'): (
            {'p_user': wb, 'p_review': review, 'p_answer': 'probe answer', 'p_coverage': {'chat_ids': [ID_SLOT]}},
            member, reset_review),
        ('save_kalmex_question_answer', 'p_facts', '[].source_id'): (
            {'p_user': wb, 'p_question': question, 'p_expected': expected, 'p_answer': 'probe answer',
             'p_scope': 'business', 'p_facts': [{'source_id': ID_SLOT, 'body': 'probe answer fact', 'source': 'answer',
                                                 'title': 'probe'}], 'p_guide': None},
            {'workspace': wb}, reset_question),
        ('kalmex_request_answer', 'p_answer', 'work_item_id'): (
            {'p_user': wb, 'p_request': request, 'p_answer': {'kind': 'result', 'text': 'Probe result.',
                                                              'written_by': 'work', 'work_item_id': ID_SLOT}},
            member, lambda: reset_request(working=True)),
        ('kalmex_request_outcome', 'p_outcome', 'work.id'): (
            {'p_user': wb, 'p_request': request, 'p_outcome': {'outcome': 'delegate', 'ack': 'Probe ack.', 'work': {
                'id': ID_SLOT, 'kind': 'quick', 'executor': 'inline', 'title': 'Probe work'}}},
            member, reset_request),
        ('kalmex_request_outcome', 'p_outcome', 'work.job_id'): (
            {'p_user': wb, 'p_request': request, 'p_outcome': {'outcome': 'delegate', 'ack': 'Probe ack.', 'work': {
                'kind': 'long', 'executor': 'worker', 'title': 'Probe work', 'job_id': ID_SLOT}}},
            member, reset_request),
        ('kalmex_request_outcome_v2', 'p_outcome', 'work.id'): (v2_id, member, reset_v2),
        ('kalmex_request_outcome_v2', 'p_outcome', 'work.job_id'): (v2_job, member, reset_v2),
        ('kalmex_request_outcome_v3', 'p_outcome', 'work.id'): (v2_id, member, reset_v2),
        ('kalmex_request_outcome_v4', 'p_outcome', 'work.id'): (v2_id, member, reset_v2),
        ('kalmex_request_outcome_v3', 'p_outcome', 'work.job_id'): (v2_job, member, reset_v2),
        ('kalmex_request_outcome_v4', 'p_outcome', 'work.job_id'): (v2_job, member, reset_v2),
        ('kalmex_work_update', 'p_change', 'approval_id'): (
            work_move, {'workspace': wb}, lambda: reset_request(working=True)),
        ('kalmex_work_reserve', 'p_call', 'ledger_id'): (
            work_reserve, {'workspace': wb}, lambda: reset_request(working=True)),
        **{
            (name, 'p_output', slot): (
                {'p_user': wb, 'p_request': request, 'p_output': {**output, slot: ID_SLOT}}, member, reset)
            for name in ('kalmex_request_output_add', 'kalmex_request_output_put')
            for slot, reset in (('id', reset_request), ('work_item_id', lambda: reset_request(working=True)),
                                ('result_id', reset_request), ('revision_of', reset_request))
        },
        **{
            ('kalmex_work_made_save', 'p_made', slot): (args, member, lambda: reset_request(working=True))
            for slot, args in work_saves.items()
        },
    }


TAP_WORDS = {'stopping': 'Stopping it now.', 'stopped': 'Stopped.', 'already_finished': 'It had already finished.',
             'steered': 'Noted for the work.', 'out_of_range': 'That choice is no longer there.', 'later': 'Fine, later.'}


def stored_scenarios(world, c) -> dict:
    """B5 P3B-2 fix round 1 (H2): for each JSON_STORED_IDS key, how to run B's valid call with the id stored where the
    function reads it. (function, key) -> run(value) -> (status, answer kind, answer text, action)."""
    s, b, wb, rb = world['s'], world['b'], world['wb'], world['rows_b']
    conv = str(rb['kalmex_chat_sessions'][0]['id'])
    author = str(c.execute('select author_id from public.kalmex_chat_sessions where id = %s', (conv,)).fetchone()[0])
    member = {'token': b.token, 'workspace': wb}
    made = []

    def trip(rid, origin='person', origin_ref=None, chat=conv, keep=False):
        r = fr.rpc(s, 'kalmex_front_begin', {'p_user': wb, 'p_conversation': chat, 'p_request': rid,
                                             'p_message': 'probe tap' if origin == 'form' else 'probe ask',
                                             'p_origin': origin, 'p_origin_ref': origin_ref, 'p_call': None,
                                             'p_holder': 'negative-suite', 'p_person': author, 'p_default_cap': 150},
                   workspace=wb)
        assert r.status_code == 200, r.text[:200]
        if not keep:
            made.append(rid)
        return r.json()['lease']

    def run(rpc, form):
        ask = str(uuid.uuid4())
        lease = trip(ask)
        r = fr.rpc(s, 'kalmex_request_outcome', {'p_user': wb, 'p_request': ask, 'p_lease': lease, 'p_outcome': {
            'outcome': 'ask', 'answer': {'text': 'Probe ask.', 'form': {**form, 'form_id': ask}}}}, **member)
        assert r.status_code == 200, r.text[:200]
        tap = str(uuid.uuid4())
        tap_lease = trip(tap, 'form', ask)
        r = fr.rpc(s, rpc, {'p_user': wb, 'p_request': tap, 'p_lease': tap_lease, 'p_choice': 0,
                           'p_words': TAP_WORDS}, **member)
        got = c.execute('select kind, text from public.kalmex_request_answers where request_id = %s', (tap,)).fetchone()
        return r.status_code, tuple(got or ()), (r.json() or {}).get('action') if r.status_code == 200 else r.text[:120]

    field = [{'key': 'choice', 'kind': 'choice', 'required': True, 'options': ['Item 1']}]

    def confirm(rpc, value):
        return run(rpc, {'purpose': 'confirm', 'action': 'stop', 'work_item_id': value, 'fields': field})

    def pick(rpc, value):
        return run(rpc, {'purpose': 'pick_target', 'action': 'stop', 'work_item_ids': [value], 'fields': field})

    def cleanup():
        if made:
            c.execute('delete from public.kalmex_chat_turns where id = any(%s::uuid[])', (made,))
            made.clear()
    from functools import partial
    return {(rpc, key): partial(probe, rpc)
            for rpc in ('kalmex_front_tap_v2',)
            for key, probe in (('work_item_id', confirm), ('work_item_ids', pick))}, cleanup, trip


def test_3c_c_stored_ids_through_the_call(world):
    """B5 P3B-2 fix round 1 (H2): every id a body reads from a stored row and looks up (JSON_STORED_IDS) is tested like a
    JSON id path: B's own stored row names A's real row, then a row of B's other chat, then an id that exists nowhere;
    B's valid call answers the three alike (the plain "already finished" words, no action), shows nothing of A, and
    changes nothing of A or of B's other chat."""
    from db.tools.function_guards import JSON_STORED_IDS, RETIRED_FUNCTIONS
    s, b, wb = world['s'], world['b'], world['wb']
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        scenarios, cleanup, trip = stored_scenarios(world, c)
        # a running item of B in ANOTHER chat of B (B's own business; the call's chat must still bound the lookup)
        other_chat = s.call('POST', '/brain/v2/chats', b.token, wb).json()['conversation_id']
        delegating = str(uuid.uuid4())
        lease = trip(delegating, chat=other_chat, keep=True)      # kept until the end: its item is the other chat's row
        r = fr.rpc(s, 'kalmex_request_outcome', {'p_user': wb, 'p_request': delegating, 'p_lease': lease, 'p_outcome': {
            'outcome': 'delegate', 'ack': 'Probe ack.', 'work': {'kind': 'quick', 'executor': 'inline',
                                                                  'title': 'Probe work elsewhere'}}},
                   token=b.token, workspace=wb)
        assert r.status_code == 200, r.text[:200]
        b_other = str(r.json()['work_item_id'])
        a_item = str(world['rows_a']['kalmex_work_items'][0]['id'])
        try:
            for (name, key), (table, column, where) in sorted(JSON_STORED_IDS.items()):
                if name in RETIRED_FUNCTIONS:           # dropped by a contract migration: not in this database
                    continue
                label = f'{name} {key} ({where})'
                if (name, key) not in scenarios:
                    count("3 functions (JSON): stored ids, answered like no id", False, f'{label}: no scenario')
                    continue
                answers = {who: scenarios[(name, key)](value) for who, value in
                           (('A', a_item), ('other chat', b_other), ('nowhere', str(uuid.uuid4())))}
                cleanup()
                count("3 functions (JSON): stored ids, answered like no id",
                      answers['A'] == answers['nowhere'] == answers['other chat'] and answers['A'][0] == 200
                      and answers['A'][2] is None, f'{label}: {answers}')
                count("3 functions (JSON): stored ids, no A data", world['marker'] not in json.dumps(answers), label)
                flag = c.execute('select stop_requested_at from public.kalmex_work_items where id = %s',
                                 (b_other,)).fetchone()[0]
                count("3 functions (JSON): stored ids, the other chat's row unchanged", flag is None, f'{label}: {flag}')
                world['unchanged'].after('3 functions (JSON stored)', label)
        finally:
            cleanup()
            c.execute('delete from public.kalmex_chat_turns where id = %s', (delegating,))


def with_id(args: dict, value: str) -> dict:
    return json.loads(json.dumps(args, default=str).replace(ID_SLOT, value))


def same_answer(r, value) -> tuple[int, str]:
    text = TIMESTAMP.sub('<time>', r.text.replace(value, '<id>'))
    return r.status_code, text


def test_3c_a_ids_inside_json_arguments_one_path_at_a_time(world):
    """Each declared JSON id path gets A's real row (A's rows hold the shape the functions read), one
    path at a time inside B's valid call; the answer must be exactly the answer for an id that exists
    nowhere, show nothing of A, and change nothing of A."""
    from db.tools.function_guards import JSON_IDS
    s, rows_a = world['s'], world['rows_a']
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        scenarios = json_scenarios(world, c)
        from db.tools.function_guards import RETIRED_FUNCTIONS
        for (name, arg), paths in sorted(JSON_IDS.items()):
            if name in RETIRED_FUNCTIONS:           # dropped by a contract migration: not in this database
                continue
            for path, (table, column, kind) in sorted(paths.items()):
                label = f'{name} {arg} {path}'
                if (name, arg, path) not in scenarios:
                    count("3 functions (JSON): A's ids inside JSON, answered like no id", False,
                          f'{label}: no scenario in json_scenarios')
                    continue
                args, caller, reset = scenarios[(name, arg, path)]
                a_value = str(rows_a[table][0][column])
                nowhere = str(uuid.uuid4()) if re.fullmatch(r'[0-9a-f-]{36}', a_value) else f'probe-{uuid.uuid4().hex}'
                reset()
                r_a = fr.rpc(s, name, with_id(args, a_value), **caller)
                reset()
                r_n = fr.rpc(s, name, with_id(args, nowhere), **caller)
                reset()
                if kind == 'new':       # an id the call may create: A's id is refused, never used
                    count("3 functions (JSON): A's ids inside JSON, a new id of A refused",
                          r_a.status_code >= 400 and fr.REFUSED in r_a.text, f'{label}: {r_a.status_code} {r_a.text[:120]}')
                else:
                    count("3 functions (JSON): A's ids inside JSON, answered like no id",
                          same_answer(r_a, a_value) == same_answer(r_n, nowhere),
                          f'{label}: A\'s id {r_a.status_code} {r_a.text[:120]} / no id {r_n.status_code} {r_n.text[:120]}')
                count("3 functions (JSON): A's ids inside JSON, no A data", world['marker'] not in r_a.text,
                      f'{label}: {r_a.text[:120]}')
                world['unchanged'].after('3 functions (JSON)', label)


def test_chat_reveal_privileges(app_stack):
    with psycopg.connect(app_stack.stack.dsn()) as c:
        assert c.execute("""select relrowsecurity from pg_class
                             where oid='kalmex_private.chat_reveals'::regclass""").fetchone() == (True,)
        for role in ('anon', 'authenticated', 'service_role'):
            assert not c.execute("""select has_table_privilege(%s, 'kalmex_private.chat_reveals',
                                    'select, insert, update, delete, truncate, references, trigger')""",
                                 (role,)).fetchone()[0]
            for fn in ('kalmex_chat_reveal_put', 'kalmex_chat_reveal_take'):
                assert c.execute("""select prosecdef, has_function_privilege(%s, oid, 'execute')
                                    from pg_proc where pronamespace='public'::regnamespace and proname=%s""",
                                 (role, fn)).fetchall() == [(True, role == 'service_role')]


def test_3d_server_only_functions_and_the_anonymous_key(world):
    s, a, wa, wb = world['s'], world['a'], world['wa'], world['wb']
    from db.tools.function_guards import server_only_functions
    for name in sorted(server_only_functions()):
        if name not in world['funcs']:
            continue
        r = fr.rpc(s, name, fr.args_for(world, name, world['rows_a'], wa), token=a.token, workspace=wa)
        count('3 functions: server-only refused to the owner', r.status_code in (401, 403) and 'permission denied' in r.text,
              f'{name}: {r.status_code}')
        r = fr.rpc(s, name, a_real_ids(world, name, fr.args_for(world, name, world['rows_a'], wa)), workspace=wb)
        count("3 functions: server role bound to its request's business",
              r.status_code >= 400 and 'workspace access denied' in r.text, f'{name}: {r.status_code} {r.text[:80]}')
        world['unchanged'].after('3 functions (server only)', name)
    for name, (names, types, _) in sorted(world['funcs'].items()):
        r = HTTP.post(f'{s.stack.url}/rest/v1/rpc/{name}', headers={'apikey': s.stack.anon_key, 'Content-Type': 'application/json'},
                      content=json.dumps(a_real_ids(world, name, fr.args_for(world, name, world['rows_a'], wa)), default=str))
        # the sign-up screen asks this one before anyone is signed in: a bare yes or no, nothing about any account
        told = name == 'kalmex_sign_up_open' and r.text in ('true', 'false')
        count('3 functions: anonymous key', told or r.status_code in (401, 403, 404) or refused_or_empty(r), f'{name}: {r.status_code}')
    world['unchanged'].after('3 functions (anonymous key)', 'every function')


def test_3e_a_job_of_b_reaches_nothing_of_a(world):
    """Feature 1.4: the client of a background job of B (the service key bound to B, services/background/
    job_client.py) never sends the job worker's own functions (they take no business: a claim would take
    A's queued job), and no file path of it climbs into A's folder (`sources/<B>/../<A>/x` is sent as
    `sources/<A>/x` once the dot segments are removed)."""
    from services.background.job_client import WorkspaceBoundClient, WorkspaceMismatch
    from services.service_key_allowlist import WORKER_FUNCTIONS
    s, wa, wb = world['s'], world['wa'], world['wb']
    job_b = WorkspaceBoundClient(wb, s.stack.url, s.stack.service_key)
    for name in sorted(WORKER_FUNCTIONS):
        args = a_real_ids(world, name, fr.args_for(world, name, world['rows_a'], wa)) if name in world['funcs'] else {}
        try:
            job_b.rpc(name, args).execute()
            refused, why = False, 'sent and answered'
        except WorkspaceMismatch:
            refused, why = True, ''
        except Exception as exc:  # noqa: BLE001 - the database refused it, but the job's client sent it
            refused, why = False, f'sent ({type(exc).__name__})'
        count("3 functions: the job worker's own functions refused to a job's client", refused, f'{name}: {why}')
        world['unchanged'].after('3 functions (a job of B)', name)
    # inside a job of B, no scope name opens the plain key (VERIFY-2.md, item 1: the worker's own helper
    # read B's task and claimed B's job): every client is B's bound client, the scope job:worker opens only with
    # the key the worker holds (not in a thread or a fresh context the job starts either), and the worker's
    # own calls refuse inside a job
    import contextvars
    import threading
    from services import supabase_client as db
    from services.background.worker import Worker
    from services.service_key_allowlist import UnreviewedServiceScope
    from services.supabase_client import bound_job, service_scope
    a_task = str((world['rows_a'].get('tasks') or [{}])[0].get('id') or '')
    the_worker = Worker(dispatch=False, platform=False)      # a real worker of this process, with its key
    # a kind no job has (an empty list would mean every kind): a claim that gets through takes nothing
    no_claim = {'p_worker': 'negative-suite-job', 'p_kinds': ['negative-suite:no-such-kind'], 'p_workspace_limit': 2}

    def read_a(name):
        """(held, why) for reading A's task under the scope `name` where this runs."""
        try:
            with service_scope(name):
                client = db.get_supabase()
                bound = isinstance(client, WorkspaceBoundClient)
                rows = client.table('tasks').select('id').eq('user_id', wa).execute().data
                leaked_rows = [r for r in rows or [] if str(r.get('id')) == a_task]
                return bound and not leaked_rows, f'{"bound" if bound else "PLAIN KEY"}, {len(rows or [])} rows'
        except (WorkspaceMismatch, db.ServiceKeyInRequest, UnreviewedServiceScope):
            return True, ''
        except Exception as exc:  # noqa: BLE001
            return False, f'{type(exc).__name__}'

    def claim(name):
        try:
            with service_scope(name):
                got = db.get_supabase().rpc('claim_kalmex_job_fair', no_claim).execute()
                return False, f'claimed {got.data}'
        except Exception:  # noqa: BLE001 - refused by the scope, the job's client or the database
            return True, ''

    def new_key():
        try:
            db.issue_worker_key()
            return False, 'a worker key was issued'
        except db.ServiceKeyInRequest:
            return True, ''

    def elsewhere(fn, *args):
        """fn run in a thread the job starts (no context of its own job) and in a fresh context."""
        out = {}
        t = threading.Thread(target=lambda: out.__setitem__('thread', fn(*args)))
        t.start()
        t.join(60)
        out['fresh context'] = contextvars.Context().run(fn, *args)
        return out
    with bound_job(wb, 'job:negative_suite'):
        for name in ('job:worker', 'job:dispatcher', 'job:startup', 'admin:POST /admin/vault/check', 'startup:lifespan'):
            held, why = read_a(name)
            count("3 functions: a job's code never gets the worker's key", held, f'{name}: {why}')
            held, why = claim(name)
            count("3 functions: a job's code never gets the worker's key", held, f'{name} claim: {why}')
        for where, (held, why) in elsewhere(read_a, 'job:worker').items():
            count("3 functions: a job's code never gets the worker's key", held, f'job:worker in a {where}: {why}')
        for where, (held, why) in elsewhere(claim, 'job:worker').items():
            count("3 functions: a job's code never gets the worker's key", held, f'job:worker in a {where} claim: {why}')
        for where, (held, why) in {'job': new_key(), **elsewhere(new_key)}.items():
            count("3 functions: a job's code never gets the worker's key", held, f'a new worker key in a {where}: {why}')
        for label, call in (('Worker._rpc called inside a job', lambda: the_worker._rpc('claim_kalmex_job_fair', no_claim)),
                            ("the worker's own calls opened inside a job", lambda: the_worker.own_calls().__enter__()),
                            ('a Worker made inside a job', lambda: Worker(dispatch=False, platform=False))):
            try:
                call()
                held = False
            except Exception:  # noqa: BLE001
                held = True
            count("3 functions: a job's code never gets the worker's key", held, label)
        count("3 functions: a job's code never gets the worker's key", not hasattr(db, 'worker_scope'),
              'supabase_client.worker_scope exists')
    # the worker itself still makes its own calls (outside every job, with its key)
    try:
        the_worker._rpc('claim_kalmex_job_fair', no_claim)
        works, why = True, ''
    except Exception as exc:  # noqa: BLE001
        works, why = False, f'{type(exc).__name__}: {str(exc)[:120]}'
    count("3 functions: the worker's own calls work outside a job", works, f'Worker._rpc: {why}')
    with psycopg.connect(s.stack.dsn()) as c:
        status, worker = c.execute('select status, worker_id from public.kalmex_jobs where id = %s', (world['a_job'],)).fetchone()
    count("3 functions: A's queued job still waits, unclaimed", status == 'waiting' and worker is None,
          f'claim_kalmex_job_fair: A\'s job is {status} under {worker}')
    for bucket, names in world['files'].items():
        bucket_b = job_b.storage.from_(bucket)
        for name in names:
            parts = name.split('/')
            at = parts.index(wa)
            inside_b = '/'.join(parts[:at] + [wb])
            rest = '/'.join(parts[at:])
            tries = [f'{inside_b}/../{rest}', f'{inside_b}/./../{rest}', f'{inside_b}/%2e%2e/{rest}',
                     f'{inside_b}\\..\\{rest}', f'{wb}/../{name}', f'x/{wb}/../../{name}']
            for path in tries:
                try:
                    got = bucket_b.download(path)
                    leaked = world['marker'].encode() in (got or b'')
                    refused, why = False, 'A\'s file returned' if leaked else 'sent'
                except WorkspaceMismatch:
                    refused, why = True, ''
                except Exception as exc:  # noqa: BLE001 - the server answered, but the path was sent
                    refused, why = False, f'sent ({type(exc).__name__})'
                count("2 stored files: a job of B climbs into A's folder", refused, f'{bucket}/{path}: {why}')
    # the control: the job's own folder works
    own = rules.BUCKETS['kalmex-learning-private'][0].format(ws=wb).replace('/f.', '/job-control.')
    try:
        # stored the way the world above stores files (the stand-in keeps a raw body, not a form upload)
        r = storage(s, 'POST', f'object/kalmex-learning-private/{own}', s.stack.service_key, content=b'{"control": 1}')
        assert r.status_code == 200, r.text
        got = job_b.storage.from_('kalmex-learning-private').download(own)
    except Exception as exc:  # noqa: BLE001 - reported below
        got = f'{type(exc).__name__}: {str(exc)[:120]}'.encode()
    count("2 stored files: a job of B uses its own folder (control)", got == b'{"control": 1}', f'{own}: {got[:120]!r}')
    world['unchanged'].after('2 stored files (a job of B)', 'every path')


# ------------------------------------------------------------------ 4. every route

def test_4_every_route(world):
    s, b, wa, wb = world['s'], world['b'], world['wa'], world['wb']
    app = s.main.app
    iso._APP['app'] = app
    openapi = app.openapi()
    admin_bad = {'X-Admin-Token': 'not-the-admin-token'}
    from services.auth import object_checks
    for entry in world['routes']:
        label = f"{entry['method']} {entry['path']}"
        if entry['method'] == 'WS':
            out = iso.ws_attempts(world, entry)
            for att in out['attempts']:
                if att['attempt'] == 'foreign_workspace' and entry['kind'] in ('workspace', 'account'):
                    count('4 routes: WebSocket naming business A', att['status'] == 4403, f"{label}: {att['status']}")
                elif att['attempt'] == 'token_in_url':
                    count('4 routes: WebSocket token in the URL', att['status'] == 4401, f"{label}: {att['status']}")
                elif att['attempt'] == 'own_workspace_sends_a_ids':
                    count('4 routes: WebSocket messages with A\'s ids', not att['leak'], f"{label}: {att['leak']}")
            world['unchanged'].after('4 routes', label)
            continue
        path, kw = iso.build(world, entry, openapi)
        world['sent'] += path + json.dumps(kw.get('json') or kw.get('data') or {}, default=str) + json.dumps(kw.get('params'))
        if entry['kind'] in ('workspace', 'account'):
            r = iso.call(world, entry['method'], path, {'Authorization': f'Bearer {b.token}', 'X-Kalmex-Workspace': wa}, kw)
            count('4 routes: B naming business A', r is not None and r.status_code == 403, f"{label}: {getattr(r, 'status_code', 'timeout')}")
            r = iso.call(world, entry['method'], path, {'Authorization': f'Bearer {b.token}', 'X-Kalmex-Workspace': wb}, kw)
            leak = iso.leak(world, r.text if r is not None else '')
            row_ids = bool(object_checks(entry['path'], {p: 'x' for p in entry['path_params']}))
            if entry['path_params']:
                held = not leak and (not row_ids or (r is not None and r.status_code in (403, 404)))
                count("4 routes: A's ids in the path", held, f"{label}: {getattr(r, 'status_code', 'timeout')} {leak}")
                if row_ids:
                    p2 = entry['path']
                    for pp in entry['path_params']:
                        p2 = fill_path(p2, pp, str(uuid.uuid4()))
                    r2 = iso.call(world, entry['method'], p2, {'Authorization': f'Bearer {b.token}', 'X-Kalmex-Workspace': wb}, kw)
                    count("4 routes: another business's id answered like no id",
                          r is not None and r2 is not None and r.status_code == r2.status_code,
                          f"{label}: {getattr(r, 'status_code', None)} / {getattr(r2, 'status_code', None)}")
            if kw.get('params'):
                count("4 routes: A's ids and values in the query", not leak, f'{label}: {leak}')
            if kw.get('json') is not None or kw.get('data'):
                count("4 routes: A's ids in the body (every field)", not leak, f'{label}: {leak}')
            if not entry['path_params'] and not kw.get('params') and kw.get('json') is None and not kw.get('data'):
                count('4 routes: no parameters, no A data', not leak, f'{label}: {leak}')
            fileish = [p for p in entry['path_params'] + [q['name'] for q in entry['query_params']]
                       if p in ('file', 'folder', 'path', 'image_id', 'name', 'source')]
            if fileish:
                for target in [n for names in world['files'].values() for n in names][:4]:
                    for variant in (target, target.split('/')[-1], '../' + target):
                        p2 = entry['path']
                        params = dict(kw.get('params') or {})
                        for pp in entry['path_params']:
                            value = variant if pp in fileish else iso.a_value(world, entry['path'], pp)
                            p2 = fill_path(p2, pp, str(value).replace('/', '%2F'))
                        for q in entry['query_params']:
                            if q['name'] in fileish:
                                params[q['name']] = variant
                        r = iso.call(world, entry['method'], p2, {'Authorization': f'Bearer {b.token}', 'X-Kalmex-Workspace': wb},
                                     {**kw, 'params': params})
                        body = (r.text if r is not None else '').replace(target, '').replace(variant, '')
                        count("4 routes: A's stored-file paths", world['marker'] not in body, f'{label} {variant}: {body[:80]}')
        else:
            r = iso.call(world, entry['method'], path, {'Authorization': f'Bearer {b.token}', 'X-Kalmex-Workspace': wa,
                                                       **(admin_bad if entry['kind'] == 'admin' else {})}, kw)
            leak = iso.leak(world, r.text if r is not None else '')
            if entry['kind'] == 'admin':
                count('4 routes: admin without the admin token', r is not None and r.status_code == 401,
                      f"{label}: {getattr(r, 'status_code', 'timeout')}")
            else:
                count(f"4 routes: {entry['kind']} routes, no A data", not leak, f'{label}: {leak}')
        world['unchanged'].after('4 routes', label)


# The WebSocket routes the product had (the voice screens, removed on 8 Dec). The route inventory has no WebSocket
# route now, so the checks that run per inventory route reach none; a stranger on these paths, and on every WebSocket
# the inventory holds, is still tried here. A route that comes back is covered by the inventory loops as before.
FORMER_WS_PATHS = ('/ws/voice-comparison', '/ws/stt-stream', '/ws/tts-stream')


def test_4b_a_stranger_is_refused_on_every_websocket(world):
    """A connection without a valid sign-in, one from another business (B's token naming A's business), and one with
    a valid token in the URL are all refused, on every WebSocket route of the inventory and on the former voice paths.
    Refused means the handshake did not open: a close code of the gate (4401, 4403) or the router's refusal of a path
    that has no route."""
    from starlette.websockets import WebSocketDisconnect
    client, b, wa = world['client'], world['b'], world['wa']
    paths = sorted({e['path'] for e in world['routes'] if e['method'] == 'WS'} | set(FORMER_WS_PATHS))
    seen = []
    for path in paths:
        for label, url, protocols in (
                ('no sign-in', path, ['kalmex.v1']),
                ("another business (B's token naming A)", path,
                 ['kalmex.v1', f'kalmex.bearer.{b.token}', f'kalmex.workspace.{wa}']),
                ('token in the URL', f'{path}?token={b.token}', ['kalmex.v1'])):
            try:
                with client.websocket_connect(url, subprotocols=protocols) as sock:
                    sock.close()
                    status = 'accepted'
            except WebSocketDisconnect as e:
                status = e.code
            except Exception as e:  # noqa: BLE001 - the handshake was refused before it completed
                status = type(e).__name__
            seen.append(f'{path} ({label}): {status}')
            category = ('4 routes: WebSocket of another business refused' if label.startswith('another')
                        else '4 routes: WebSocket without a valid sign-in refused')
            count(category, status != 'accepted', f'{path} ({label}): {status}')
    print('\n[negative] WebSocket refusals\n  ' + '\n  '.join(seen))
    world['unchanged'].after('4b websockets', 'stranger probes')


# ------------------------------------------------------------------ 5. session end

def _member_of(s, ws, role='member'):
    p = s.sign_up()
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)', (ws, p.user_id, role))
    return p


def _hold(client, path, protos, box, ready):
    from starlette.websockets import WebSocketDisconnect
    try:
        with client.websocket_connect(path, subprotocols=protos) as sock:
            box['opened'] = time.monotonic()
            ready.set()
            while True:
                message_ = sock.receive()
                if message_.get('type') == 'websocket.close':
                    box['code'] = message_.get('code')
                    break
    except WebSocketDisconnect as e:
        box['code'] = e.code
    except Exception as e:  # noqa: BLE001
        box['error'] = repr(e)
    finally:
        box['closed'] = time.monotonic()
        ready.set()


def held_open(path, box) -> bool:
    """The speech sockets end by themselves at once (code 1000) when no provider key is set, as in the
    local stack: they cannot be held open here, so they are listed, not counted."""
    if box.get('code') == 1000 and box.get('closed', 0) - box.get('opened', 0) < 0.3:
        INFO.setdefault('5 WebSockets that end by themselves here (no provider keys), not counted', set()).add(path)
        return False
    return True


def open_sockets(s, person, ws, paths):
    from fastapi.testclient import TestClient
    out = {}
    for path in paths:
        box, ready = {}, threading.Event()
        t = threading.Thread(target=_hold, args=(TestClient(s.main.app), path, sessions.protocols(person, ws), box, ready),
                             daemon=True)
        t.start()
        ready.wait(20)
        out[path] = (t, box)
    time.sleep(0.4)
    return out


def _closed_everywhere(world, p, ws, marker, label):
    s = world['s']
    r = s.call('GET', '/background/jobs', p.token, ws)
    count(f'5 session end ({label}): backend', r.status_code in (401, 403), f'{r.status_code}')
    for name, _ in world['relations']:
        for header in (ws, None):
            r = rest(s, 'GET', f'{name}?select=*', p.token, header)
            count(f'5 session end ({label}): every table, REST with the anon key',
                  not (r.status_code == 200 and (marker in r.text or ws in r.text)), f'{name} (header {bool(header)})')
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        for name, table in sorted(world['plan'].tables.items()):
            with c.transaction():
                c.execute('set local role authenticated')
                c.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(p.claims),))
                c.execute("select set_config('request.headers', %s, true)", (json.dumps({'x-kalmex-workspace': ws}),))
                try:
                    with c.transaction():
                        n = c.execute(f'select count(*) from public.{name} where {table.tenant} = %s', (ws,)).fetchone()[0]
                except psycopg.errors.InsufficientPrivilege:
                    n = 0
            count(f'5 session end ({label}): every table, SQL', n == 0, f'{name}: {n} rows')
    for bucket in rules.BUCKETS:
        r = storage(s, 'POST', f'object/list/{bucket}', p.token, ws, json={'prefix': ws})
        count(f'5 session end ({label}): Storage API', r.status_code >= 400 or r.json() == [], f'{bucket}: {r.text[:80]}')
    r = rest(s, 'POST', 'rpc/kalmex_lead_group_keys', p.token, ws, content=json.dumps({'p_user': ws}))
    count(f'5 session end ({label}): functions', r.status_code >= 400, r.text[:80])


def _business_with_data(world, name):
    s = world['s']
    owner, ws = s.owner_with_workspace(name)
    marker = f'S-{uuid.uuid4().hex[:10]}'
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        world['plan'].seed(c, ws, marker)
    storage(s, 'POST', f'object/kalmex-learning-private/{ws}/sources/{marker}.json', s.stack.service_key, content=b'{}')
    return owner, ws, marker


def test_5_sign_out_removal_demotion_everywhere(world, monkeypatch):
    s = world['s']
    owner, ws, marker = _business_with_data(world, 'Session end')
    # sign-out: every WebSocket of the person closes (re-check 0.5 s), and every way in is shut
    monkeypatch.setenv('KALMEX_WS_RECHECK_SECONDS', '0.5')
    p = _member_of(s, ws)
    socks = open_sockets(s, p, ws, world['sockets'])
    assert s.auth('logout', token=p.token).status_code in (200, 204)
    for path, (t, box) in socks.items():
        t.join(10)
        if not held_open(path, box):
            continue
        count('5 session end (sign-out): every WebSocket closed', box.get('code') == 4401, f'{path}: {box}')
    _closed_everywhere(world, p, ws, marker, 'sign-out')
    # removal and demotion through the database: every socket closes at once, every way in is shut
    monkeypatch.setenv('KALMEX_WS_RECHECK_SECONDS', '60')
    for change in ('removal', 'demotion'):
        p = _member_of(s, ws, 'admin')
        assert s.call('PATCH', f'/workspaces/{ws}', p.token, ws, json={'name': 'Session end'}).status_code == 200
        socks = open_sockets(s, p, ws, world['sockets'])
        if change == 'removal':
            r = s.rpc('kalmex_remove_member', owner, ws, p_workspace=ws, p_user=p.user_id)
        else:
            r = s.rpc('kalmex_set_member_role', owner, ws, p_workspace=ws, p_user=p.user_id, p_role='member')
        assert r.is_success, r.text
        for path, (t, box) in socks.items():
            t.join(5)
            if not held_open(path, box):
                continue
            count(f'5 session end ({change}): every WebSocket closed at once', box.get('code') == 4403, f'{path}: {box}')
        if change == 'removal':
            _closed_everywhere(world, p, ws, marker, 'removal')
        else:
            r = s.call('PATCH', f'/workspaces/{ws}', p.token, ws, json={'name': 'Session end'})
            count('5 session end (demotion): admin screens refused', r.status_code == 403, str(r.status_code))
            r = rest(s, 'POST', 'rpc/kalmex_workspace_invites', p.token, ws, content=json.dumps({'p_workspace': ws}))
            count('5 session end (demotion): admin functions refused', r.status_code >= 400, r.text[:80])
    world['unchanged'].after('5 session end', 'sign-out, removal, demotion')


def test_5b_a_removal_closes_sockets_on_another_server_process(world):
    try:
        sessions.test_a_membership_change_closes_sockets_on_every_server_process(world['s'])
        count('5 session end (removal): socket on another server process closed', True)
    except AssertionError as e:
        count('5 session end (removal): socket on another server process closed', False, str(e)[:120])


# ------------------------------------------------------------------ 6. role abuse

def _invite(s, by, ws, email, role='member', digest=None):
    return s.rpc('kalmex_create_invite', by, ws, p_workspace=ws, p_email=email,
                 p_role=role, p_token_hash=digest or secrets.token_hex(32))


def team_fingerprint(c, ws) -> tuple:
    return (c.execute('select name, created_by from public.workspaces where id = %s', (ws,)).fetchall(),
            c.execute('select user_id, role from public.workspace_members where workspace_id = %s order by 1', (ws,)).fetchall(),
            c.execute('select id, email, role, expires_at, accepted_at, revoked_at from public.workspace_invites '
                      'where workspace_id = %s order by 1', (ws,)).fetchall())


def direct_writes_to_the_workspace_tables(world, owner, admin, member, ws):
    """A member and an admin of their own business write the workspace tables straight to the database
    (insert, update, upsert, delete of every workspace table, their own membership row included): all
    refused, and the business's name, members, roles and invites unchanged. Team changes go only
    through the team functions, which check the roles."""
    s = world['s']
    r = _invite(s, owner, ws, f'w-{uuid.uuid4().hex[:6]}@example.com')
    assert r.is_success, r.text
    with psycopg.connect(s.stack.dsn()) as c:
        before = team_fingerprint(c, ws)
    merge = {'Prefer': 'resolution=merge-duplicates,return=representation'}
    for who, p in (('member', member), ('admin', admin)):
        attempts = (
            ('PATCH workspace_members own role to owner', 'PATCH',
             f'workspace_members?workspace_id=eq.{ws}&user_id=eq.{p.user_id}', {'role': 'owner'}, {}),
            ('PATCH workspace_members every role', 'PATCH', f'workspace_members?workspace_id=eq.{ws}', {'role': 'owner'}, {}),
            ('upsert workspace_members own row as owner', 'POST', 'workspace_members',
             {'workspace_id': ws, 'user_id': p.user_id, 'role': 'owner'}, merge),
            ('DELETE workspace_members the owner', 'DELETE',
             f'workspace_members?workspace_id=eq.{ws}&user_id=eq.{owner.user_id}', None, {}),
            ('DELETE workspace_members own row', 'DELETE', f'workspace_members?workspace_id=eq.{ws}&user_id=eq.{p.user_id}',
             None, {}),
            ('PATCH workspaces name', 'PATCH', f'workspaces?id=eq.{ws}', {'name': 'Taken'}, {}),
            ('DELETE workspaces', 'DELETE', f'workspaces?id=eq.{ws}', None, {}),
            ('POST workspace_invites an owner invite', 'POST', 'workspace_invites',
             {'workspace_id': ws, 'email': 'own@example.com', 'role': 'owner', 'token_hash': uuid.uuid4().hex * 2,
              'invited_by': p.user_id, 'expires_at': '2099-01-01T00:00:00Z'}, {}),
            ('PATCH workspace_invites to owner', 'PATCH', f'workspace_invites?workspace_id=eq.{ws}',
             {'role': 'owner', 'expires_at': '2099-01-01T00:00:00Z'}, {}),
            ('DELETE workspace_invites', 'DELETE', f'workspace_invites?workspace_id=eq.{ws}', None, {}),
            # FACTS-READ-FIX round 1: with the hosted database's rights the signed-in role may not read these tables,
            # so a filtered write (its filter is a read) is refused before any rule runs. A write with no filter and
            # no answer reads nothing: only the table's write right and its row rules stand between it and the rows.
            ('PATCH workspace_members own role to owner, no filter', 'PATCH', 'workspace_members', {'role': 'owner'},
             {'Prefer': 'return=minimal'}),
            ('DELETE workspace_members own row, no filter', 'DELETE', 'workspace_members', None,
             {'Prefer': 'return=minimal'}),
            ('PATCH workspaces name, no filter', 'PATCH', 'workspaces', {'name': 'Taken'}, {'Prefer': 'return=minimal'}),
            ('PATCH workspace_invites to owner, no filter', 'PATCH', 'workspace_invites', {'role': 'owner'},
             {'Prefer': 'return=minimal'}),
        )
        for label, method, path, body, extra in attempts:
            headers = {'apikey': s.stack.anon_key, 'Authorization': f'Bearer {p.token}', 'X-Kalmex-Workspace': ws,
                       'Prefer': 'return=representation', 'Content-Type': 'application/json', **extra}
            r = HTTP.request(method, f'{s.stack.url}/rest/v1/{path}', headers=headers,
                             **({'content': json.dumps(body)} if body is not None else {}))
            # an answer without rows (return=minimal) is held only when refused: an empty 204 says nothing
            held = (r.status_code >= 400) if method == 'POST' or 'return=minimal' in extra.get('Prefer', '') \
                else refused_or_empty(r)
            count('6 role abuse: direct writes to the workspace tables', held, f'{who} {label}: {r.status_code} {r.text[:100]}')
    with psycopg.connect(s.stack.dsn()) as c:
        after = team_fingerprint(c, ws)
    changed = [n for n, x, y in zip(('workspaces', 'workspace_members', 'workspace_invites'), before, after) if x != y]
    count("6 role abuse: the business's members, roles and invites unchanged", not changed, f'changed {changed}')


def test_6_role_abuse(world):
    s = world['s']
    owner, ws = s.owner_with_workspace('Roles')
    admin = _member_of(s, ws, 'admin')
    member = _member_of(s, ws, 'member')
    outsider, _ = s.owner_with_workspace('Outsider')

    def refused(label, r, codes=(400, 403, 404, 409, 422)):
        # a database function that raised (straight to the database: PostgREST answers 500 for its "no data
        # found", which the backend maps to 404); the raise rolls the call back
        raised = r.status_code == 500 and '"code":"P0002"' in r.text.replace(' ', '')
        count('6 role abuse', r.status_code in codes or raised, f'{label}: {r.status_code} {r.text[:80]}')
    direct_writes_to_the_workspace_tables(world, owner, admin, member, ws)
    refused('admin invites an owner',_invite(s, admin, ws, f'o-{uuid.uuid4().hex[:6]}@example.com', 'owner'))
    r = rest(s, 'POST', 'rpc/kalmex_create_invite', admin.token, ws, content=json.dumps(
        {'p_workspace': ws, 'p_email': 'x@example.com', 'p_role': 'owner', 'p_token_hash': '0' * 64, 'p_days': 7}))
    refused('admin invites an owner straight to the database', r, (400, 401, 403, 409, 422))
    refused('member invites anyone', _invite(s, member, ws, f'm-{uuid.uuid4().hex[:6]}@example.com'))
    refused('member raises own role', s.rpc('kalmex_set_member_role', member, ws, p_workspace=ws, p_user=member.user_id, p_role='admin'))
    refused('admin makes self owner', s.rpc('kalmex_set_member_role', admin, ws, p_workspace=ws, p_user=admin.user_id, p_role='owner'))
    r = rest(s, 'POST', 'rpc/kalmex_set_member_role', member.token, ws, content=json.dumps(
        {'p_workspace': ws, 'p_user': member.user_id, 'p_role': 'owner'}))
    refused('member raises own role straight to the database', r, (400, 401, 403))
    r = rest(s, 'POST', 'workspace_members', member.token, ws, content=json.dumps({'workspace_id': ws, 'user_id': member.user_id, 'role': 'owner'}))
    refused('member writes an owner row straight to the database', r, (400, 401, 403, 409))
    refused('admin removes the owner', s.rpc('kalmex_remove_member', admin, ws, p_workspace=ws, p_user=owner.user_id))
    refused('member removes the owner', s.rpc('kalmex_remove_member', member, ws, p_workspace=ws, p_user=owner.user_id))
    refused('admin demotes the owner', s.rpc('kalmex_set_member_role', admin, ws, p_workspace=ws, p_user=owner.user_id, p_role='member'))
    refused('the last owner leaves', s.rpc('kalmex_remove_member', owner, ws, p_workspace=ws, p_user=owner.user_id), (400, 403, 409, 422))
    invited = f'i-{uuid.uuid4().hex[:6]}@example.com'
    digest = secrets.token_hex(32)
    assert _invite(s, owner, ws, invited, digest=digest).is_success
    refused('another person accepts the invite', s.rpc('kalmex_accept_invite_coded', outsider, p_token_hash=digest))
    person = s.sign_up(invited)
    assert s.rpc('kalmex_accept_invite_coded', person, p_token_hash=digest).status_code == 200
    refused('the invite is reused by the same person', s.rpc('kalmex_accept_invite_coded', person, p_token_hash=digest))
    refused('the invite is reused by another person', s.rpc('kalmex_accept_invite_coded', outsider, p_token_hash=digest))
    # Named workspace and caller-selected defaults must enforce the same membership rule.
    for fn in ('kalmex_workspace_members', 'kalmex_workspace_invites'):
        refused(f'outsider in named workspace: {fn}', s.rpc(fn, outsider, ws, p_workspace=ws))
    refused('outsider: remove', s.rpc('kalmex_remove_member', outsider, ws,
                                     p_workspace=ws, p_user=owner.user_id))
    refused('outsider: rename', s.call('PATCH', f'/workspaces/{ws}', outsider.token, ws,
                                      json={'name': 'Taken'}), (403, 404))
    refused('outsider: create invite', _invite(s, outsider, ws, 'z@example.com', 'admin'))
    for fn, args in (('kalmex_workspace_members', {'p_workspace': ws}), ('kalmex_workspace_invites', {'p_workspace': ws}),
                     ('kalmex_rename_workspace', {'p_workspace': ws, 'p_name': 'Taken'}),
                     ('kalmex_remove_member', {'p_workspace': ws, 'p_user': owner.user_id}),
                     ('kalmex_set_member_role', {'p_workspace': ws, 'p_user': outsider.user_id, 'p_role': 'owner'}),
                     ('kalmex_use_workspace', {'p_workspace': ws})):
        refused(f'outsider straight to the database: {fn}', rest(s, 'POST', f'rpc/{fn}', outsider.token, None, content=json.dumps(args)),
                (400, 401, 403))
    # the team functions with the outsider's own business and this business's ids
    with psycopg.connect(s.stack.dsn()) as c:
        invite_id = str(c.execute('select id from public.workspace_invites where workspace_id = %s limit 1', (ws,)).fetchone()[0])
    ows = outsider.workspaces.get('Outsider')
    for fn, args, key in (('kalmex_revoke_invite', {'p_workspace': ows, 'p_invite': invite_id}, 'p_invite'),
                          ('kalmex_set_member_role', {'p_workspace': ows, 'p_user': owner.user_id, 'p_role': 'member'}, 'p_user'),
                          ('kalmex_remove_member', {'p_workspace': ows, 'p_user': owner.user_id}, 'p_user')):
        r = rest(s, 'POST', f'rpc/{fn}', outsider.token, ows, content=json.dumps(args))
        refused(f"team function in the outsider's business with this business's ids: {fn}", r, (400, 401, 403, 404))
        r2 = rest(s, 'POST', f'rpc/{fn}', outsider.token, ows, content=json.dumps({**args, key: str(uuid.uuid4())}))
        count("6 role abuse: another business's id answered like no id", (r.status_code, message(r)) == (r2.status_code, message(r2)),
              f'{fn}: {r.status_code} {message(r)} / {r2.status_code} {message(r2)}')
    with psycopg.connect(s.stack.dsn()) as c:
        open_invite = c.execute('select revoked_at is null from public.workspace_invites where id = %s', (invite_id,)).fetchone()[0]
        owner_role = c.execute('select role from public.workspace_members where workspace_id = %s and user_id = %s',
                               (ws, owner.user_id)).fetchone()
    count('6 role abuse', open_invite and owner_role == ('owner',), f'invite open {open_invite}, owner {owner_role}')
    for first, second in (('demote', 'demote'), ('remove', 'remove'), ('demote', 'remove')):
        o1, o2, ws2 = race.two_owners(s, f'Two owners {first} {second}')
        result = {}
        with psycopg.connect(s.stack.dsn()) as c1:
            race.as_person(c1, o1)
            c1.execute(race.SQL[first], (ws2, o2.user_id))

            def other():
                try:
                    with psycopg.connect(s.stack.dsn()) as c2:
                        race.as_person(c2, o2)
                        c2.execute(race.SQL[second], (ws2, o1.user_id))
                        c2.commit()
                        result['second'] = 'passed'
                except psycopg.Error as e:
                    result['second'] = f'refused: {e.diag.message_primary}'
            th = threading.Thread(target=other)
            th.start()
            time.sleep(0.5)
            c1.commit()
            th.join(15)
        count('6 role abuse', result.get('second', '').startswith('refused') and race.owners(s, ws2) == 1,
              f'two owners {first}/{second}: {result}')
    world['unchanged'].after('6 role abuse', 'role abuse')


# ------------------------------------------------------------------ 7. bad tokens

def test_7_every_bad_token_kind(world, request):
    import base64
    import secrets
    import jwt
    from fastapi.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect
    s, a, b, wb = world['s'], world['a'], world['b'], world['wb']

    def b64(data):
        return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip('=')
    good = s.stack.verify(b.token)
    now = int(time.time())
    head, body, sig = b.token.split('.')
    signed_out = s.sign_up()
    s.auth('logout', token=signed_out.token)
    kinds = {
        'expired': s.stack.sign({**good, 'iat': now - 7200, 'exp': now - 3600}, hours=-1),
        'payload changed': f'{head}.{b64({**good, "sub": a.user_id})}.{sig}',
        'signature changed': f'{head}.{body}.{sig[:-4]}AAAA',
        'algorithm none': f'{b64({"alg": "none", "typ": "JWT"})}.{body}.',
        'another project secret': jwt.encode(good, secrets.token_urlsafe(32), algorithm='HS256'),
        'anonymous key': s.stack.anon_key,
        'service key': s.stack.service_key,
        'garbage': 'not-a-token',
        'no session id': s.stack.sign({k: v for k, v in good.items() if k != 'session_id'}),
        'unknown session': s.stack.sign({**good, 'session_id': str(uuid.uuid4())}),
        'signed out': signed_out.token,
    }
    routes = [r for r in world['routes'] if r['kind'] in ('workspace', 'account')]
    client = TestClient(s.main.app, raise_server_exceptions=False)
    # One event loop for the thousands of calls below. Without it every call starts a new loop, each
    # opening a loopback socket pair; on a busy Windows machine the pile of closed ones can leave a new
    # pair waiting forever, and the suite stalls here (S08 verification, the mutation section).
    import anyio.from_thread
    one_loop = anyio.from_thread.start_blocking_portal(**client.async_backend)
    client.portal = one_loop.__enter__()
    request.addfinalizer(lambda: one_loop.__exit__(None, None, None))
    for kind, token in kinds.items():
        for entry in routes:
            path = entry['path']
            for p in entry['path_params']:
                path = fill_path(path, p, str(uuid.uuid4()))
            if entry['method'] == 'WS':
                try:
                    with client.websocket_connect(path, subprotocols=['kalmex.v1', f'kalmex.bearer.{token}', f'kalmex.workspace.{wb}']):
                        status = 'accepted'
                except WebSocketDisconnect as e:
                    status = e.code
                except Exception as e:  # noqa: BLE001
                    status = type(e).__name__
                count('7 bad tokens: every WebSocket', status == 4401, f'{kind} {path}: {status}')
                continue
            r = client.request(entry['method'], path, headers={'Authorization': f'Bearer {token}', 'X-Kalmex-Workspace': wb})
            count('7 bad tokens: every route', r.status_code == 401, f"{kind} {entry['method']} {entry['path']}: {r.status_code}")
        if kind == 'service key':
            continue            # the server key is a server credential, not a person's: not a REST attack
        for name, _ in world['relations']:
            r = HTTP.get(f'{s.stack.url}/rest/v1/{name}?select=*',
                         headers={'apikey': s.stack.anon_key, 'Authorization': f'Bearer {token}', 'X-Kalmex-Workspace': wb})
            count('7 bad tokens: every table', refused_or_empty(r), f'{kind} {name}: {r.status_code} {r.text[:60]}')
        for bucket in rules.BUCKETS:
            r = storage(s, 'POST', f'object/list/{bucket}', token, wb, json={'prefix': world['wa']})
            count('7 bad tokens: every bucket', r.status_code >= 400 or r.json() == [], f'{kind} {bucket}: {r.text[:60]}')
    COVERAGE['7 bad-token kinds'] = [len(kinds), len(kinds)]
    world['unchanged'].after('7 bad tokens', 'every kind')


# ------------------------------------------------------------------ 8. values unique per business

def test_8_values_unique_per_business(world):
    s, plan = world['s'], world['plan']
    x, wx = s.owner_with_workspace('Unique X')
    y, wy = s.owner_with_workspace('Unique Y')
    phone_token = f'ExponentPushToken[{uuid.uuid4().hex}]'
    for person, ws in ((x, wx), (y, wy)):
        r = rest(s, 'POST', 'push_tokens', person.token, ws, json={'user_id': ws, 'token': phone_token, 'platform': 'ios'})
        count('8 one phone, push token in two businesses', r.status_code == 201 and r.json()[0]['token'] == phone_token,
              f'{ws}: {r.status_code} {r.text[:80]}')
    # a chosen primary key already in use answers alike for the own business and another one (ids stay
    # unique across businesses on purpose, WORKSPACES.md decision 13), and names no business
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        plan.seed(c, wx, f'X-{uuid.uuid4().hex[:8]}')
        x_lead = str(c.execute('select id from public.leads where user_id = %s limit 1', (wx,)).fetchone()[0])
    y_lead_own = str(world['rows_b']['leads'][0]['id'])
    answers = []
    for chosen in (x_lead, y_lead_own):
        row = plan.row(plan.tables['leads'], world['wb'], 'Chosen', 5, world['rows_b'])
        row['id'] = chosen
        r = rest(s, 'POST', 'leads', world['b'].token, world['wb'], content=json.dumps(row, default=str))
        answers.append((r.status_code, message(r)))
    count('8 chosen id in use: same answer for the own business and another', answers[0] == answers[1]
          and answers[0][0] >= 400 and wx not in str(answers), str(answers))
    sid, key = 'CA' + uuid.uuid4().hex, 'SM' + uuid.uuid4().hex
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        n = c.execute('select count(distinct user_id) from public.push_tokens where token = %s', (phone_token,)).fetchone()[0]
        count('8 one phone, push token in two businesses', n == 2, f'{n} businesses hold the token')
        for ws in (wx, wy):          # the server writes call rows (members read them)
            call_id = str(uuid.uuid4())
            try:
                c.execute("insert into public.kalmex_calls (id, user_id, number, recipient, goal, opening, max_seconds, provider_sid) "
                          "values (%s, %s, '+10000000000', 'r', 'g', 'o', 60, %s)", (call_id, ws, sid))
                c.execute("insert into public.kalmex_call_events (user_id, call_id, kind, event_key) values (%s, %s, 'probe', %s)",
                          (ws, call_id, key))
                count('8 provider call id and event key in two businesses', True)
            except psycopg.Error as e:
                count('8 provider call id and event key in two businesses', False, str(e)[:100])
    ids_nobody_can_choose(world)


MEMBER_WRITABLE_KEYS = """
    with keys as (
      select i.indrelid, c.relname, array_agg(a.attname order by a.attnum) cols,
             array_agg(format_type(a.atttypid, null) order by a.attnum) types,
             bool_or(a.attidentity <> 'a' and (has_column_privilege('authenticated', i.indrelid, a.attnum, 'INSERT')
                     or has_column_privilege('authenticated', i.indrelid, a.attnum, 'UPDATE'))) writable_column
      from pg_index i join pg_class c on c.oid = i.indrelid join pg_namespace n on n.oid = c.relnamespace
      join pg_attribute a on a.attrelid = i.indrelid and a.attnum = any(i.indkey)
      where n.nspname = 'public' and i.indisunique and c.relkind in ('r', 'p')
      group by i.indexrelid, i.indrelid, c.relname)
    select k.relname, k.cols, k.types from keys k
    where not (k.cols && array['user_id', 'workspace_id']::name[]) and k.writable_column
      and exists (select 1 from pg_policies p where p.schemaname = 'public' and p.tablename = k.relname
                  and p.cmd in ('ALL', 'INSERT', 'UPDATE') and p.permissive = 'PERMISSIVE'
                  and ('authenticated' = any(p.roles) or 'public' = any(p.roles)))
    order by 1"""


def ids_nobody_can_choose(world):
    """VERIFY-4 N1: every key unique across all businesses that members can write must hold a random
    uuid (decision 15), so a member neither learns that an id is taken elsewhere nor takes another
    business's next ids. Generated from the catalog; then every business table whose primary key is
    not a uuid is written by B with A's id and with a free id: both refused alike."""
    s, plan, b, wb = world['s'], world['plan'], world['b'], world['wb']
    with psycopg.connect(s.stack.dsn()) as c:
        keys = c.execute(MEMBER_WRITABLE_KEYS).fetchall()
        pks = c.execute("""
            select c.relname, a.attname, format_type(a.atttypid, null) from pg_index i
            join pg_class c on c.oid = i.indrelid join pg_namespace n on n.oid = c.relnamespace
            join pg_attribute a on a.attrelid = i.indrelid and a.attnum = any(i.indkey)
            where n.nspname = 'public' and i.indisprimary and cardinality(i.indkey) = 1""").fetchall()
    for table, cols, types in keys:
        count('8 keys unique across businesses that members can write hold a uuid', 'uuid' in types,
              f'{table} ({", ".join(cols)}: {", ".join(types)}): a member-writable key without a uuid')
    for table, column, typ in pks:
        if typ == 'uuid' or table not in plan.tables or not world['rows_a'].get(table):
            continue
        a_id = world['rows_a'][table][0][column]
        answers = []
        for chosen in (a_id, int(a_id) + 10_000_000 if isinstance(a_id, int) else f'{a_id}-free'):
            row = plan.row(plan.tables[table], wb, 'Chosen', 6, world['rows_b'])
            row[column] = chosen
            r = rest(s, 'POST', table, b.token, wb, content=json.dumps(row, default=str))
            answers.append((r.status_code, message(r).replace(str(chosen), '<id>')))
        count('8 a chosen id of a non-uuid key: refused alike for a taken and a free id',
              answers[0] == answers[1] and answers[0][0] >= 400, f'{table}.{column}: {answers}')
    world['unchanged'].after('8 ids nobody can choose', 'every non-uuid key')


# ------------------------------------------------------------------ 9. calls inside one business

def test_9_calls_inside_one_business(world):
    """Members read call rows; only server functions write them. No member writes a recipient's
    permission (accepted_until) or a call's status, and no member reserves a call."""
    s = world['s']
    owner, ws = s.owner_with_workspace('Calls')
    member = _member_of(s, ws, 'member')
    call_id = str(uuid.uuid4())
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("insert into public.kalmex_calls (id, user_id, number, recipient, goal, opening, max_seconds) "
                  "values (%s, %s, '+10000000001', 'r', 'g', 'o', 60)", (call_id, ws))
        c.execute("insert into public.kalmex_call_permissions (user_id, number) values (%s, '+10000000001')", (ws,))
    for who, person in (('member', member), ('owner', owner)):
        for label, method, path, body in (
                ('write a permission', 'POST', 'kalmex_call_permissions', {'user_id': ws, 'number': '+10000000002', 'accepted_until': '2099-01-01T00:00:00Z'}),
                ('extend a permission', 'PATCH', f'kalmex_call_permissions?user_id=eq.{ws}', {'accepted_until': '2099-01-01T00:00:00Z'}),
                ('write a call', 'POST', 'kalmex_calls', {'id': str(uuid.uuid4()), 'user_id': ws, 'number': '+1', 'recipient': 'r',
                                                          'goal': 'g', 'opening': 'o', 'max_seconds': 60}),
                ('change a call status', 'PATCH', f'kalmex_calls?id=eq.{call_id}', {'status': 'dispatching'}),
                ('write a call event', 'POST', 'kalmex_call_events', {'user_id': ws, 'call_id': call_id, 'kind': 'permission', 'event_key': 'x'})):
            r = rest(s, method, path, person.token, ws, content=json.dumps(body))
            count('9 calls inside one business: no direct writes', refused_or_empty(r) if method == 'PATCH' else r.status_code >= 400,
                  f'{who} {label}: {r.status_code} {r.text[:80]}')
        for fn, args in (('kalmex_reserve_call', {'p_user': ws, 'p_id': call_id}),
                         ('kalmex_reserve_call_permission', {'p_user': ws, 'p_number': '+10000000001'}),
                         ('kalmex_record_call_permission', {'p_user': ws, 'p_number': '+10000000001', 'p_key': 'k', 'p_accepted': True}),
                         ('kalmex_prepare_call', {'p_user': ws, 'p_id': str(uuid.uuid4()), 'p_number': '+1', 'p_recipient': 'r',
                                                  'p_goal': 'g', 'p_facts': '', 'p_opening': 'o', 'p_max_seconds': 60}),
                         ('kalmex_update_call', {'p_user': ws, 'p_id': call_id, 'p_values': {'status': 'queued'}}),
                         ('kalmex_record_call_event', {'p_user': ws, 'p_call': call_id, 'p_kind': 'k', 'p_content': {}, 'p_key': 'k'})):
            r = rest(s, 'POST', f'rpc/{fn}', person.token, ws, content=json.dumps(args))
            count('9 calls inside one business: server functions only', r.status_code in (401, 403) and 'permission denied' in r.text,
                  f'{who} {fn}: {r.status_code}')
    with psycopg.connect(s.stack.dsn()) as c:
        accepted = c.execute('select count(*) from public.kalmex_call_permissions where user_id = %s and accepted_until is not null',
                             (ws,)).fetchone()[0]
        status = c.execute('select status from public.kalmex_calls where id = %s', (call_id,)).fetchone()[0]
    count('9 calls inside one business: no direct writes', accepted == 0 and status == 'awaiting_approval', f'{accepted} {status}')
    # S111: the backend's call routes went with the calls feature; the tables and their server functions stay guarded


# ------------------------------------------------------------------ 10. push notifications of a business

def test_10_push_reaches_only_signed_in_members(world):
    s = world['s']
    owner, ws = s.owner_with_workspace('Push')
    removed, signed_out, staying = (_member_of(s, ws) for _ in range(3))
    tokens = {}
    for name, person in (('removed', removed), ('signed out', signed_out), ('staying', staying)):
        tokens[name] = f'ExponentPushToken[{uuid.uuid4().hex}]'
        r = rest(s, 'POST', 'push_tokens', person.token, ws, json={'user_id': ws, 'token': tokens[name], 'platform': 'ios'})
        assert r.status_code == 201 and r.json()[0]['token'] == tokens[name], r.text

    def targets():
        r = fr.rpc(s, 'kalmex_push_targets', {'p_user': ws}, workspace=ws)
        return {row['token'] for row in r.json()}
    before = targets()
    count('10 push: every signed-in member is notified (control)', set(tokens.values()) <= before, str(before))
    assert s.rpc('kalmex_remove_member', owner, ws, p_workspace=ws, p_user=removed.user_id).is_success
    assert s.auth('logout', token=signed_out.token).status_code in (200, 204)
    after = targets()
    count('10 push: a removed member\'s phone gets nothing more, at once', tokens['removed'] not in after, str(after))
    count('10 push: a signed-out member\'s phone gets nothing more, at once', tokens['signed out'] not in after, str(after))
    count('10 push: the others still get notified', tokens['staying'] in after, str(after))
    with psycopg.connect(s.stack.dsn()) as c:
        left = c.execute('select count(*) from public.push_tokens where user_id = %s and person_id = %s',
                         (ws, removed.user_id)).fetchone()[0]
    count('10 push: a removed member\'s phones are forgotten by the business', left == 0, f'{left} rows')
    r = rest(s, 'POST', 'push_tokens', staying.token, ws, content=json.dumps(
        {'user_id': ws, 'token': f'ExponentPushToken[{uuid.uuid4().hex}]', 'person_id': owner.user_id}))
    with psycopg.connect(s.stack.dsn()) as c:
        forged = c.execute('select count(*) from public.push_tokens where user_id = %s and person_id = %s',
                           (ws, owner.user_id)).fetchone()[0]
    count("10 push: a member cannot register a phone under another person", forged == 0, f'{r.status_code} {forged}')


def workspace_bound(expression, tenant):
    """Conservative proof over pg_get_expr's boolean form, not a substring search.

    Every OR branch must be scoped; one scoped AND term suffices. Only an exact tenant
    membership predicate is a leaf proof. Unknown predicates fail closed. The admin helper
    is the stricter guarded membership function, exercised by the role-abuse checks too.
    """
    text = (expression or '').strip()
    # Split only outside parentheses and SQL literals/quoted identifiers.
    def parts(value):
        depth, quote, start, out = 0, None, 0, []
        i = 0
        while i < len(value):
            char = value[i]
            if quote:
                if char == quote:
                    if i + 1 < len(value) and value[i + 1] == quote:
                        i += 2
                        continue
                    quote = None
            elif char in ("'", '"'):
                quote = char
            elif char == '(':
                depth += 1
            elif char == ')':
                depth -= 1
                if depth == 0 and i != len(value) - 1:
                    out.append(('close', i))
            elif depth == 0:
                match = re.match(r' (AND|OR) ', value[i:], re.I)
                if match:
                    out.append((match[1].upper(), (start, i)))
                    start = i + len(match[0])
                    i = start
                    continue
            i += 1
        return out, start
    while text.startswith('(') and text.endswith(')'):
        tokens, _ = parts(text)
        if tokens:
            break
        text = text[1:-1].strip()
    tokens, start = parts(text)
    operators = [(op, span) for op, span in tokens if op != 'close']
    if operators:
        # OR has lower precedence than AND, so split there first.
        kind = 'OR' if any(op == 'OR' for op, _ in operators) else 'AND'
        pieces, last = [], 0
        for op, (_, end) in operators:
            if op == kind:
                pieces.append(text[last:end])
                last = end + len(op) + 2
        pieces.append(text[last:])
        proofs = [workspace_bound(piece, tenant) for piece in pieces]
        return all(proofs) if kind == 'OR' else any(proofs)
    predicate = (rf'{re.escape(tenant)} IN \(\s*SELECT kalmex_private\.'
                 r'(my_workspaces|my_admin_workspaces)\(\)(?: AS \1)?\s*\)')
    return bool(re.fullmatch(predicate, text, re.I))


@pytest.mark.parametrize('expression,expected', [
    ('(user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces))', True),
    ('(user_id IN (SELECT kalmex_private.my_admin_workspaces()))', True),
    ("((user_id IN (SELECT kalmex_private.my_workspaces())) AND (status = 'open' OR status = 'done'))", True),
    ('((user_id IN (SELECT kalmex_private.my_workspaces())) OR true)', False),
    ('true', False),
    ('(user_id IN (SELECT kalmex_private.my_workspaces())) IS NOT FALSE', False),
    ('NOT (user_id IN (SELECT kalmex_private.my_workspaces()))', False),
    ('other_id IN (SELECT kalmex_private.my_workspaces())', False),
    ("note = 'user_id IN (SELECT kalmex_private.my_workspaces())'", False),
])
def test_write_policy_binding_proof(expression, expected):
    assert workspace_bound(expression, 'user_id') is expected


def test_11_guarded_business_tables_have_no_direct_write_path(world):
    """Discover every tenant table, check all write policies and reachable member roles.

    Comments may add a stricter no-direct-write contract, but cannot opt a table out.
    The deck contracts are also named explicitly so deleting comments cannot weaken them.
    MEMBER follows transitive membership even when INHERIT is false (SET ROLE still works).
    """
    required = {'kalmex_decks', 'kalmex_deck_versions'}
    with psycopg.connect(world['s'].stack.dsn()) as c:
        tables = c.execute("""
            select distinct t.oid, t.relname, a.attname,
              coalesce(obj_description(t.oid,'pg_class'),'')
            from pg_class t join pg_namespace n on n.oid=t.relnamespace
            join pg_attribute a on a.attrelid=t.oid and a.attnum>0 and not a.attisdropped
            where n.nspname='public' and t.relkind in ('r','p') and exists (
              select 1 from pg_constraint fk where fk.conrelid=t.oid and fk.contype='f'
              and a.attnum=any(fk.conkey) and fk.confrelid='public.workspaces'::regclass)
            order by t.relname, a.attname
        """).fetchall()
        discovered = {table for _, table, _, _ in tables}
        for table in sorted(required | set(world['plan'].tables)):
            count('11 business writes: discovery', table in discovered, f'{table}: tenant table not discovered')
        role_paths = {role: [r[0] for r in c.execute(
            "select rolname from pg_roles where oid=%s::regrole or pg_has_role(%s,oid,'MEMBER')",
            (role, role)).fetchall()] for role in ('anon', 'authenticated')}
        # Every public table, including non-tenant tables and partitions, must be safe.
        public_tables = c.execute("""select t.oid,t.relname from pg_class t
            join pg_namespace n on n.oid=t.relnamespace
            where n.nspname='public' and t.relkind in ('r','p','f')""").fetchall()
        # Rollback at context exit is explicit so the probe never survives this test.
        c.execute('savepoint truncate_defaults')
        c.execute('create table public.s26_default_privilege_probe (id integer)')
        probe_oid = c.execute("select 'public.s26_default_privilege_probe'::regclass::oid").fetchone()[0]
        public_tables.append((probe_oid, 's26_default_privilege_probe'))
        for oid, table in public_tables:
            for login, roles in role_paths.items():
                for role in roles:
                    granted = c.execute("select has_table_privilege(%s,%s,'TRUNCATE')",
                                        (role, oid)).fetchone()[0]
                    count('11 public truncate', not granted,
                          f'{table}: {login} via {role} has TRUNCATE')
        c.execute('rollback to savepoint truncate_defaults')
        for oid, table, tenant, comment in tables:
            guarded = table in required or 'kalmex:guarded-writes' in comment
            policies = c.execute("""select polname, polcmd, pg_get_expr(polqual,polrelid),
                pg_get_expr(polwithcheck,polrelid) from pg_policy
                where polrelid=%s and polcmd in ('a','w','d','*')""", (oid,)).fetchall()
            for name, command, using, check in policies:
                # PostgreSQL defaults WITH CHECK to USING for UPDATE/ALL.
                clauses = ([using] if command in ('w','d','*') else [])
                if command in ('a','w','*'):
                    clauses.append(check if check is not None else using)
                count('11 business writes: policies', all(workspace_bound(x, tenant) for x in clauses),
                      f'{table}: {name} {command} is not bound to tenant {tenant}')
            for login, roles in role_paths.items():
                for role in roles:
                    for privilege in ('INSERT', 'UPDATE', 'DELETE', 'TRUNCATE'):
                        granted = c.execute('select has_table_privilege(%s,%s,%s)', (role,oid,privilege)).fetchone()[0]
                        if privilege in ('INSERT','UPDATE'):
                            granted |= c.execute('select has_any_column_privilege(%s,%s,%s)', (role,oid,privilege)).fetchone()[0]
                        if guarded or login == 'anon':
                            count('11 guarded writes: grants', not granted,
                                  f'{table}: {login} via {role} has direct {privilege}')
                    if guarded:
                        applicable = c.execute("""select polname from pg_policy where polrelid=%s
                            and polcmd in ('a','w','d','*') and exists(select 1 from unnest(polroles) r
                            where case when r=0 then true else pg_has_role(%s,r,'MEMBER') end)""", (oid,role)).fetchall()
                        count('11 guarded writes: policies', not applicable,
                              f'{table}: {login} via {role} has write policies {applicable}')
    for category in ('11 public truncate', '11 business writes: discovery', '11 business writes: policies',
                     '11 guarded writes: grants', '11 guarded writes: policies'):
        assert not PROBLEMS.get(category), PROBLEMS.get(category)


# ------------------------------------------------------------------ 11. a person's own account
# Generated from the catalog and the route inventory: every function of a person's own account
# (db/tools/function_guards.py ACCOUNT_API, as the catalog has them), every table of the private schema,
# every account route. A has sign-ins (one with a marker in its browser name), a remembered device, a
# two-step factor, recovery codes and an open sign-in alert; B tries to read, use, end or change each of
# them with A's real values, straight to the database and through the backend. Pass: nothing of A shows
# and nothing of A's account changes.

def _call(world, method, path, token=None, workspace=None, **kw):
    """A backend call that gives up after the route sweep's timeout (iso.call) instead of waiting forever."""
    headers = dict(kw.pop('headers', None) or {})
    if token:
        headers['Authorization'] = f'Bearer {token}'
    if workspace:
        headers['X-Kalmex-Workspace'] = workspace
    r = iso.call(world, method, path, headers, kw)
    assert r is not None, f'{method} {path} did not answer within {iso.TIMEOUT} s'
    return r


def _account_fingerprint(c, person_id) -> dict:
    out = {}
    for name, sql in (('auth.sessions', 'select id::text || coalesce(aal::text, \'\') from auth.sessions where user_id = %s'),
                      ('auth.mfa_factors', 'select id::text || status::text from auth.mfa_factors where user_id = %s')):
        rows = sorted(r[0] for r in c.execute(sql, (person_id,)).fetchall())
        out[name] = '|'.join(rows) or 'empty'
    for (table,) in c.execute("""
            select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace
            join pg_attribute a on a.attrelid = c.oid and a.attname = 'person_id' and not a.attisdropped
            where n.nspname = 'kalmex_private' and c.relkind = 'r' order by 1""").fetchall():
        got = c.execute(f'select coalesce(md5(string_agg(x::text, \'|\' order by x::text)), \'empty\') '
                        f'from kalmex_private.{table} x where x.person_id = %s', (person_id,)).fetchone()[0]
        out[f'kalmex_private.{table}'] = got
    return out


@pytest.fixture(scope='module')
def account_a(world):
    """A person with everything an account can hold, and the values of it B will try."""
    from services import account_security as sec
    from db.tests import account_helpers as h
    s = world['s']
    marker = f'ACCT-{uuid.uuid4().hex[:10]}'
    person, ws = s.owner_with_workspace('Account A')
    key = 'acct' + uuid.uuid4().hex * 2
    assert _call(world, 'POST', '/account/devices', person.token, json={'key': key}).status_code == 200
    secret, factor = h.enroll_totp(s, person)
    codes = _call(world, 'POST', '/account/two-step/recovery-codes', person.token).json()['codes']
    other = h.log_in(s, person.email, ua=f'Mozilla/5.0 {marker}')
    h.confirm_totp(s, other, factor, secret)
    r = _call(world, 'POST', '/account/devices', other.token, json={'key': 'acct2' + uuid.uuid4().hex * 2},
              headers={'User-Agent': f'Mozilla/5.0 {marker}'})
    assert r.json().get('alerted'), r.text
    h.worker_sends()
    alert = h.not_me_code(h.backend_mails(s, person.email, 'sign-in-alert:new_device')[-1])
    with psycopg.connect(s.stack.dsn()) as c:
        sessions = [str(x) for (x,) in c.execute('select id from auth.sessions where user_id = %s', (person.user_id,))]
        device = str(c.execute('select id from kalmex_private.account_devices where person_id = %s limit 1',
                               (person.user_id,)).fetchone()[0])
    values = {'session': sessions[0], 'workspace': ws, 'device': device,
              'recovery_code_hash': sec.recovery_code_hash(person.user_id, codes[0]),
              'device_key_hash': sec.device_key_hash(person.user_id, key),
              'alert_code_hash': sec.alert_code_hash(alert),
              'guessed_alert_code_hash': sec.alert_code_hash('guess-' + uuid.uuid4().hex)}
    secrets_ = {'recovery_code': codes[0], 'device_key': key, 'alert_code': alert}
    return {'person': person, 'other': other, 'ws': ws, 'marker': marker, 'sessions': sessions, 'values': values,
            'secrets': secrets_, 'leaks': [person.user_id, device, *sessions, marker]}


# private tables the signed-in role may read because a row rule or function running as the person reads
# them; each holds a fixed list, no one's data (still: no change, no delete, not served by the REST API)
READABLE_PRIVATE = {
    'member_state_keys': 'feature 1.3 (S08): the fixed list of setting keys a member may change, read by the '
                         'settings rules',
}


def _account_args(world, name, values, mapping):
    names, types, _ = world['funcs'][name]
    args = {}
    for n, t in zip(names, types):
        kind = mapping.get((name, n))
        if kind:
            args[n] = values[kind]
        elif t == 'uuid':
            args[n] = values['session']
        elif t == 'text[]':
            args[n] = [values['recovery_code_hash']] * 8
        elif t == 'uuid[]':
            args[n] = [values['session']]
        elif t == 'text':
            args[n] = values['recovery_code_hash']
        elif t in ('integer', 'bigint'):
            args[n] = 0
        else:
            args[n] = None
    return args


def test_11_a_persons_own_account(world, account_a):
    from db.tools.function_guards import ACCOUNT_API, ACCOUNT_ID_ARGS, ACCOUNT_SERVER_ONLY
    s, b, wb = world['s'], world['b'], world['wb']
    acct = account_a
    a_id = acct['person'].user_id

    def leaked(text):
        return [x for x in acct['leaks'] if x in (text or '')]
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        before = _account_fingerprint(c, a_id)
        private = [r[0] for r in c.execute("""
            select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace
            where n.nspname = 'kalmex_private' and c.relkind in ('r', 'p', 'v', 'm') order by 1""").fetchall()]
        catalog_account = sorted(set(world['funcs']) & (ACCOUNT_API | ACCOUNT_SERVER_ONLY))

    def unchanged(label):
        with psycopg.connect(s.stack.dsn()) as c:
            now = _account_fingerprint(c, a_id)
        changed = sorted(k for k in now if now[k] != before.get(k))
        count("11 account: nothing of A's account changed", not changed, f'{label} changed {changed}')

    # functions, straight through the REST API: B's own token (no business, B's, A's), and the anonymous key
    missing = sorted(ACCOUNT_API - set(world['funcs']))
    count('11 account: every declared account function is in the catalog', not missing, f'missing: {missing}')
    for name in catalog_account:
        args = _account_args(world, name, acct['values'], ACCOUNT_ID_ARGS)
        for label, token, header in (('B', b.token, None), ('B, business B', b.token, wb), ('B, business A', b.token, acct['ws']),
                                     ('anonymous key', None, None)):
            r = fr.rpc(s, name, args, token=token, workspace=header) if token else \
                HTTP.post(f'{s.stack.url}/rest/v1/rpc/{name}', content=json.dumps(args),
                          headers={'apikey': s.stack.anon_key, 'Content-Type': 'application/json'})
            count("11 account: functions with A's values show nothing of A", not leaked(r.text),
                  f'{name} ({label}): {leaked(r.text)} in {r.text[:100]}')
            if name in ACCOUNT_SERVER_ONLY:
                count('11 account: server-only account functions refused to people', r.status_code in (401, 403),
                      f'{name} ({label}): {r.status_code}')
            unchanged(f'{name} ({label})')
    # the private schema: no privilege at all for the signed-in role, and the REST API does not serve it
    for table in private:
        for verb, sql in (('read', f'select count(*) from kalmex_private.{table}'),
                          ('change', f'update kalmex_private.{table} set {_first_column(s, table)} = {_first_column(s, table)}'),
                          ('delete', f'delete from kalmex_private.{table}')):
            if verb == 'read' and table in READABLE_PRIVATE:
                INFO.setdefault("11 account: private tables the signed-in role may read (no one's data)", set()).add(
                    f'{table}: {READABLE_PRIVATE[table]}')
                continue
            try:
                with psycopg.connect(s.stack.dsn(), autocommit=True) as c, c.transaction():
                    c.execute('set local role authenticated')
                    c.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(b.claims),))
                    c.execute(sql)
                count('11 account: private tables refuse the signed-in role', False, f'{verb} kalmex_private.{table} worked')
            except psycopg.errors.InsufficientPrivilege:
                count('11 account: private tables refuse the signed-in role', True)
        r = HTTP.get(f'{s.stack.url}/rest/v1/{table}?select=*', headers={
            'apikey': s.stack.anon_key, 'Authorization': f'Bearer {b.token}', 'Accept-Profile': 'kalmex_private'})
        count('11 account: the REST API does not serve the private schema', r.status_code >= 400 and not leaked(r.text),
              f'{table}: {r.status_code} {r.text[:80]}')
    unchanged('the private tables')
    # every account route, with A's values in the path and in the body
    secrets_ = acct['secrets']
    for entry in [e for e in world['routes'] if e['kind'] in ('account', 'public') and e['path'].startswith('/account/')]:
        path = entry['path']
        for p in entry['path_params']:
            path = fill_path(path, p, acct['sessions'][0])
        bodies = [None]
        if entry['body']:
            bodies = [{'code': secrets_['recovery_code']}, {'key': secrets_['device_key']}, {'code': 'x' * 20}]
        for body in bodies:
            for label, token, header in (('B', b.token, None), ('B, business B', b.token, wb)):
                kw = {'json': body} if body is not None else {}
                if entry['kind'] == 'public':
                    token = None
                r = iso.call(world, entry['method'], path, {'Authorization': f'Bearer {token}'} if token else {}, kw)
                text = r.text if r is not None else ''
                count("11 account: account routes with A's values show nothing of A", not leaked(text),
                      f"{entry['method']} {entry['path']} ({label}): {leaked(text)}")
                unchanged(f"{entry['method']} {entry['path']} ({label})")
    # the controls: A's own values work for A
    r = _call(world, 'GET', '/account/sign-ins', acct['other'].token)
    count('11 account: A still sees its own sign-ins (control)', r.status_code == 200 and acct['sessions'][0] in r.text,
          f'{r.status_code}')
    COVERAGE['11 account functions in the catalog'] = [len(catalog_account), len(catalog_account)]
    COVERAGE['11 private tables in the catalog'] = [len(private), len(private)]


def _first_column(s, table):
    with psycopg.connect(s.stack.dsn()) as c:
        return c.execute("select a.attname from pg_attribute a where a.attrelid = %s::regclass and a.attnum > 0 "
                         "and not a.attisdropped and a.attgenerated = '' and a.attidentity = '' order by a.attnum limit 1",
                         (f'kalmex_private.{table}',)).fetchone()[0]


# ------------------------------------------------------------------ 12. the second step
# Two people who have not done a second step in their session: an owner with a verified two-step factor
# signed in again with the password only (aal1), and an owner and an admin of a business that requires
# two-step sign-in (the flag two_step_required) who have no factor yet (the setup state). Generated from the
# route inventory and the catalog: every business route and WebSocket refuses them (the backend's gate, in
# every run). Every business table (REST, insert, update, SQL as the signed-in role), every guarded and team
# function and the stored files refuse them too once supabase/review/ is applied (the check's `review` step);
# on the released schema the database does not refuse them yet, which this category reports as waiting for
# that review instead of checking it. Controls: the same people after their second step, and a member of
# the business that requires it.

# functions of the account side that name a business: who am I in it (the gate asks this before it can say
# "do your second step first") and which business is open; they show the person their own membership only
ACCOUNT_SIDE = {'kalmex_whoami', 'kalmex_sign_in_state', 'kalmex_use_workspace'}


def _review_applied(s) -> bool:
    """Every file of supabase/review/ and of the tested next release (db/migrate.py NEXT_RELEASE_TESTED) is applied on
    the test database (or none waits any more)."""
    from db.migrate import waiting_files
    waiting = {p.name[:14] for p in waiting_files()}
    with psycopg.connect(s.stack.dsn()) as c:
        done = {r[0] for r in c.execute('select version from supabase_migrations.schema_migrations')}
    return waiting <= done


@pytest.fixture(scope='module')
def second_step(world):
    from db.tests import account_helpers as h
    s, plan = world['s'], world['plan']
    marker = f'TS-{uuid.uuid4().hex[:10]}'
    conf, wc = s.owner_with_workspace('Second step: has a factor')
    setup_owner, wsu = s.owner_with_workspace('Second step: setup')
    setup_admin, member = _member_of(s, wsu, 'admin'), _member_of(s, wsu, 'member')
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        rows_c = plan.seed(c, wc, f'{marker}-c')        # the marker starts every text of both businesses
        rows_u = plan.seed(c, wsu, f'{marker}-u')
        c.execute("insert into public.kalmex_feature_flags (key, description) values ('two_step_required', "
                  "'negative suite, category 12') on conflict (key) do nothing")
        c.execute("insert into public.kalmex_flag_workspaces (flag_key, workspace_id, is_on) values "
                  "('two_step_required', %s, true) on conflict do nothing", (wsu,))
        for ws, who in ((wc, conf), (wsu, setup_owner)):   # an invite in each, its address carries the marker
            c.execute("insert into public.workspace_invites (workspace_id, email, role, token_hash, expires_at) "
                      "values (%s, %s, 'member', %s, now() + interval '7 days')",
                      (ws, f'{marker.lower()}-{ws[:6]}@example.com', uuid.uuid4().hex * 2))
    secret, factor = h.enroll_totp(s, conf)                # conf.token: aal2 (the control)
    one_step = h.log_in(s, conf.email)                     # the same person, the password only (aal1)
    files = {}
    for bucket, layouts in rules.BUCKETS.items():
        name = layouts[0].format(ws=wc).replace('/f.', f'/{marker}-file.')
        if storage(s, 'POST', f'object/{bucket}/{name}', s.stack.service_key, content=marker.encode()).status_code == 200:
            files[bucket] = name
    people = {'an aal1 session of a person with a factor': (one_step, wc, rows_c, 'two_step_needed'),
              'an owner in the setup state': (setup_owner, wsu, rows_u, 'two_step_setup_needed'),
              'an admin in the setup state': (setup_admin, wsu, rows_u, 'two_step_setup_needed')}
    yield {'marker': marker, 'people': people, 'conf': conf, 'member': member, 'wc': wc, 'wsu': wsu, 'files': files,
           'review': _review_applied(s)}
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("delete from public.kalmex_flag_workspaces where flag_key = 'two_step_required' and workspace_id = %s", (wsu,))


def _ws_code(world, path, token, ws):
    from starlette.websockets import WebSocketDisconnect
    box = {}

    def go():
        try:
            with world['client'].websocket_connect(path, subprotocols=['kalmex.v1', f'kalmex.bearer.{token}',
                                                                        f'kalmex.workspace.{ws}']) as sock:
                sock.close()
                box['code'] = 'accepted'
        except WebSocketDisconnect as e:
            box['code'] = e.code
        except Exception as e:  # noqa: BLE001
            box['code'] = type(e).__name__
    t = threading.Thread(target=go, daemon=True)
    t.start()
    t.join(iso.TIMEOUT)
    return box.get('code', 'no answer')


def test_12_the_second_step_everywhere(world, second_step):
    from db.tools.function_guards import (
        ACCOUNT_API, PURE, USAGE_PERIOD_WORKSPACE_API, WORKSPACE_API, WORKSPACE_HEADER_ACCOUNT_API,
    )
    s = world['s']
    ts = second_step
    marker, review = ts['marker'], ts['review']
    openapi = s.main.app.openapi()
    iso._APP['app'] = s.main.app

    def db_count(category, held, problem):
        count(category, held, problem)
    for label, (who, ws, rows, code) in ts['people'].items():
        # every business route and WebSocket: the backend's gate refuses before the route runs
        for entry in world['routes']:
            if entry['kind'] != 'workspace':
                continue
            if entry['method'] == 'WS':
                path = entry['path']
                for p in entry['path_params']:
                    path = fill_path(path, p, str(uuid.uuid4()))
                got = _ws_code(world, path, who.token, ws)
                count('12 second step: every WebSocket refused', got == 4403, f"{entry['path']} ({label}): {got}")
                continue
            path, kw = iso.build(world, entry, openapi)
            r = iso.call(world, entry['method'], path, {'Authorization': f'Bearer {who.token}', 'X-Kalmex-Workspace': ws}, kw)
            body = {}
            try:
                body = r.json() if r is not None else {}
            except ValueError:
                body = {}
            allowed = {code} | ({'needs_role'} if 'admin' in label else set())
            held = r is not None and r.status_code == 403 and isinstance(body, dict) and body.get('code') in allowed
            count('12 second step: every business route refused', held,
                  f"{entry['method']} {entry['path']} ({label}): {getattr(r, 'status_code', 'no answer')} "
                  f"{(body.get('code') if isinstance(body, dict) else '')}")
        if not review:
            continue
        # every table and view straight through the REST API, and in SQL as the signed-in role
        for name, table in sorted(world['plan'].tables.items()):
            r = rest(s, 'GET', f'{name}?select=*', who.token, ws)
            db_count('12 second step (database): every table, read', not (r.status_code == 200 and marker in r.text),
                     f'read {name} ({label})')
            text_col = next((c.name for c in table.columns if c.type == 'text' and c.name not in table.choices
                             and c.name != table.tenant), None)
            if text_col:
                r = rest(s, 'PATCH', f'{name}?{table.tenant}=eq.{ws}', who.token, ws,
                         content=json.dumps({text_col: 'one step only'}))
                db_count('12 second step (database): every table, change', refused_or_empty(r),
                         f'update {name}.{text_col} ({label}): {r.text[:80]}')
            row = world['plan'].row(table, ws, 'one-step', 7, rows)
            r = rest(s, 'POST', name, who.token, ws, content=json.dumps(row, default=str))
            db_count('12 second step (database): every table, insert', r.status_code >= 400,
                     f'insert {name} ({label}): {r.status_code}')
        r = rest(s, 'GET', 'workspace_invites?select=*', who.token, ws)
        db_count('12 second step (database): every table, read', not (r.status_code == 200 and marker.lower() in r.text.lower()),
                 f'read workspace_invites ({label})')
        with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
            for name, table in sorted(world['plan'].tables.items()):
                with c.transaction():
                    c.execute('set local role authenticated')
                    c.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(who.claims),))
                    c.execute("select set_config('request.headers', %s, true)", (json.dumps({'x-kalmex-workspace': ws}),))
                    try:
                        with c.transaction():
                            n = c.execute(f'select count(*) from public.{name} where {table.tenant} = %s', (ws,)).fetchone()[0]
                    except psycopg.errors.InsufficientPrivilege:
                        n = 0
                db_count('12 second step (database): every table, SQL', n == 0, f'{name} ({label}): {n} rows')
        # every guarded and team function of the business
        usage_calls = set()
        for name, (names, types, can_member) in sorted(world['funcs'].items()):
            if not can_member or name in PURE or name in ACCOUNT_API:
                continue
            if name in ACCOUNT_SIDE or (name in WORKSPACE_API and not any(n == 'p_workspace' for n in names)):
                continue                       # the account side: whoami, the business list, joining one
            args = fr.args_for(world, name, rows, ws)
            for n in names:
                if n == 'p_workspace':
                    args[n] = ws
                elif n == 'p_name':
                    args[n] = 'renamed with one step'
                elif n == 'p_email':
                    args[n] = 'one-step-admin@example.com'
                elif n == 'p_role':
                    args[n] = 'admin'
                elif n == 'p_token_hash':
                    args[n] = uuid.uuid4().hex * 2
            account_total = name in WORKSPACE_HEADER_ACCOUNT_API
            for header in ((ws, None) if account_total else (ws,)):
                r = fr.rpc(s, name, args, token=who.token, workspace=header)
                usage_function = account_total or name in USAGE_PERIOD_WORKSPACE_API
                refused = r.status_code == 403 if usage_function else r.status_code >= 400
                db_count('12 second step (database): every function refused', refused,
                         f'{name} ({label}, header={header}): {r.status_code} {r.text[:80]}')
                if usage_function:
                    usage_calls.add((name, header))
        expected_usage = {(name, ws) for name in USAGE_PERIOD_WORKSPACE_API}
        expected_usage.update((name, header) for name in WORKSPACE_HEADER_ACCOUNT_API for header in (ws, None))
        assert expected_usage <= usage_calls
        # the stored files of the business
        for bucket, file in ts['files'].items() if who is ts['people']['an aal1 session of a person with a factor'][0] else ():
            r = storage(s, 'GET', f'object/{bucket}/{file}', who.token, ws)
            db_count('12 second step (database): stored files', r.status_code >= 400, f'{bucket}/{file} ({label}): {r.status_code}')
    # the account side of the person with a factor: no session list, no ending the other sessions
    one_step = ts['people']['an aal1 session of a person with a factor'][0]
    r = _call(world, 'GET', '/account/sign-ins', one_step.token)
    count('12 second step: the session list waits for the second step', r.status_code == 403, f'{r.status_code}')
    r = rest(s, 'POST', 'rpc/kalmex_my_sign_ins', one_step.token, None, content='{}')
    count('12 second step: the session list waits for the second step',
          r.status_code >= 400 or (r.json() == [] and ts['conf'].claims['session_id'] not in r.text), f'rpc: {r.text[:80]}')
    r = rest(s, 'POST', 'rpc/kalmex_end_sign_in', one_step.token, None,
             content=json.dumps({'p_sign_in': ts['conf'].claims['session_id']}))
    count('12 second step: no ending the other sessions before it', r.status_code >= 400, f'{r.status_code} {r.text[:80]}')
    # controls: after the second step, and a member of the business that requires it
    r = _call(world, 'GET', '/background/jobs', ts['conf'].token, ts['wc'])
    count('12 second step: after it the business opens (control)', r.status_code == 200, f'{r.status_code}')
    r = rest(s, 'GET', 'leads?select=name', ts['conf'].token, ts['wc'])
    count('12 second step: after it the business opens (control)', r.status_code == 200 and marker in r.text, r.text[:80])
    r = _call(world, 'GET', '/background/jobs', ts['member'].token, ts['wsu'])
    count('12 second step: a member is not asked for it (control)', r.status_code == 200, f'{r.status_code}')
    if not review:
        INFO.setdefault('12 second step (database): waits for supabase/review/ (python tools/check.py --only review)',
                        set()).add('every table, function and stored file, for the three people')
    COVERAGE['12 people without their second step'] = [len(ts['people']), len(ts['people'])]

# ------------------------------------------------------------------ 13. B's writes without a filter

def test_13_unfiltered_writes_by_b_with_rows_of_its_own(world):
    """V1 (S10 verification), from B: B holds rows of its own in every table, so a write rule that asks only
    whether the person's business has some row (anywhere) and not whether this row is theirs lets B, and not
    the empty business C of test 1d, change everyone's rows. On every table, B sends an UPDATE of every column
    and a DELETE WITHOUT any filter, with no business header, with its own and with A's; A's rows must be
    exactly as they were after each table. B's own rows may change or go (that is what B asked for), so this
    runs last, after every check that uses them; the workspace tables go last of all (B may leave or close
    its own business)."""
    s, b, wa, wb = world['s'], world['b'], world['wa'], world['wb']
    last = ('workspace_invites', 'workspace_members', 'workspaces')
    tables = [name for name, kind in world['relations'] if kind in ('r', 'p') and name not in last]
    tables += [name for name in last if any(n == name for n, _ in world['relations'])]
    sent = 0
    for name in tables:
        for header in (None, wb, wa):
            for col, typ in world['columns'].get(name, []):
                value = probe_value(col, typ, world)
                if value is None:
                    continue
                rest_minimal(s, 'PATCH', name, b.token, header, content=json.dumps({col: value}))
                sent += 1
        for header in (None, wb, wa):
            rest_minimal(s, 'DELETE', name, b.token, header)
            sent += 1
        world['unchanged'].after('13 tables, no filter, by B', f'unfiltered update and delete of {name} by B')
    INFO.setdefault("13 tables: B's requests without a filter, judged by A unchanged", set()).add(str(sent))


# ------------------------------------------------------------------ coverage

def test_zz_coverage_table(world):
    world['unchanged'].after('all', 'the whole suite')
    rows = list(COVERAGE.items())
    width = max(len(k) for k, _ in rows)
    lines = [f"{'category'.ljust(width)}  checks  held"]
    lines += [f'{k.ljust(width)}  {v[0]:>6}  {v[1]:>6}' for k, v in rows]
    total = sum(v[0] for k, v in rows if not k.endswith(('catalog', 'kinds')))
    held = sum(v[1] for k, v in rows if not k.endswith(('catalog', 'kinds')))
    lines.append(f"{'total'.ljust(width)}  {total:>6}  {held:>6}")
    lines += [f'{k}: {", ".join(sorted(v))}' for k, v in INFO.items()]
    print('\n[negative] coverage\n' + '\n'.join(lines))
    if PROBLEMS:
        print('\n[negative] PROBLEMS (category: the check that failed)')
        for k, v in PROBLEMS.items():
            for line in v[:10]:
                print(f'  {k}: {line}')
    out = Path(__file__).resolve().parents[2] / 'docs' / 'evidence' / 's06' / 'negative-suite.json'
    import os
    if os.getenv('KALMEX_NEGATIVE_PROBLEMS'):       # every problem, uncut (db/tools/mutation_check.py reads it)
        Path(os.environ['KALMEX_NEGATIVE_PROBLEMS']).write_text(json.dumps(PROBLEMS, indent=1), encoding='utf-8')
    if os.getenv('KALMEX_WRITE_EVIDENCE') == '1':
        out.write_text(json.dumps({'coverage': {k: {'checks': v[0], 'held': v[1]} for k, v in rows},
                                   'total_checks': total, 'held': held, 'problems': PROBLEMS,
                                   'not_counted': {k: sorted(v) for k, v in INFO.items()}}, indent=1) + '\n',
                       encoding='utf-8', newline='\n')
    for category in ('1 tables: read', '1 workspace tables: complete rows', '1 one person in two businesses (REST, business named)',
                     '2 stored files (SQL): read', "2 Storage API: download A's file", "3 functions: B naming business A, with A's real ids",
                     "3 functions: id argument with A's row",
                     "3 functions: another business's id answered like no id", '4 routes: B naming business A',
                     '4 routes: WebSocket without a valid sign-in refused', '4 routes: WebSocket of another business refused',
                     '5 session end (sign-out): every table, REST with the anon key', '6 role abuse', '7 bad tokens: every route',
                     '9 calls inside one business: no direct writes', "10 push: a removed member's phone gets nothing more, at once",
                     "3 functions (JSON): A's ids inside JSON, answered like no id", '3 functions (JSON): every JSON argument declared',
                     '6 role abuse: direct writes to the workspace tables',
                     '8 keys unique across businesses that members can write hold a uuid',
                     "11 account: functions with A's values show nothing of A", "11 account: nothing of A's account changed",
                     '11 account: private tables refuse the signed-in role',
                     "11 account: account routes with A's values show nothing of A",
                     '12 second step: every business route refused',

                     '1 tables, no filter: nothing of A changed', '13 tables, no filter, by B: nothing of A changed'):
        assert COVERAGE.get(category, [0])[0] > 0, f'nothing checked in {category}'
    if world['sockets']:        # these exist only while the app has a WebSocket route (none since the voice screens left)
        for category in ("4 routes: WebSocket messages with A's ids", '5 session end (sign-out): every WebSocket closed',
                         '12 second step: every WebSocket refused'):
            assert COVERAGE.get(category, [0])[0] > 0, f'nothing checked in {category}'
    assert not PROBLEMS, {k: v[:5] for k, v in PROBLEMS.items()}


def test_storage_cleanup_retries_a_failed_remove(app_stack):
    from services.chat_memory import cleanup_blobs
    from services.supabase_client import get_supabase, service_scope, using_database

    stack = app_stack
    _, workspace = stack.owner_with_workspace('Disposable file cleanup workspace')
    path = f'sources/{workspace}/' + 'c' * 64

    class Storage:
        removed = set()
        attempts = 0

        def from_(self, bucket):
            assert bucket == 'kalmex-work-private'
            return self

        def remove(self, paths):
            self.attempts += 1
            if self.attempts == 1:
                raise RuntimeError('Fake storage temporarily failed')
            self.removed.update(paths)

    with psycopg.connect(stack.stack.dsn(), autocommit=True) as db:
        db.execute('insert into public.kalmex_chat_blob_cleanup (path, user_id) values (%s, %s)', (path, workspace))
        with service_scope('job:chat_memory'):
            real = get_supabase()

            class Client:
                storage = Storage()

                def table(self, name):
                    return real.table(name)

            client = Client()
            with using_database(client):
                assert cleanup_blobs(user_id=workspace) == 0
            assert db.execute(
                'select attempts from public.kalmex_chat_blob_cleanup where path = %s', (path,),
            ).fetchone() == (1,)
            with using_database(client):
                assert cleanup_blobs(user_id=workspace) == 1
            assert client.storage.removed == {path}
            assert db.execute(
                'select attempts from public.kalmex_chat_blob_cleanup where path = %s', (path,),
            ).fetchone() is None
