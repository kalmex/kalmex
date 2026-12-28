"""Go / no-go test 1 of feature 1.2: two workspaces, every route.

Workspaces A and B each get a row in every business table (db/tests/seed.py); A also holds the
environment-configured connections. Then, for EVERY route in the generated route inventory
(db/tools/route_inventory.py: every HTTP method of every route and every WebSocket), B's signed-in
person attacks A:

  1. B's own token naming A's workspace (X-Kalmex-Workspace: A, or the WebSocket subprotocol), with
     A's ids in the path, query and body;
  2. B's own token in B's own workspace, with A's ids in the path, query and body (the object-level
     attack: read, list, update and delete A's rows by id). Every body field and every query
     parameter is filled, optional ones included, with A's ids wherever a field names an id; and
     over every workspace WebSocket B sends messages carrying A's ids (in each message type the
     socket's handler reads) and every answer is checked;
  3. routes that take no sign-in (public pages, admin routes, external callbacks): B's token and A's
     ids anyway.

Pass: 100% of the inventory called; 0 responses contain A's data (A's marker text, or an id of A's
rows that the request did not itself send); 0 of A's rows changed (fingerprint of every A table);
every attempt of kind 1 refused with 403, every attempt of kind 2 answered 403 or 404 or without any
A data, admin routes 401 without the admin token. The per-route results are written to
docs/evidence/s06/route-isolation.json.

Outbound network is closed for the whole test (AI providers, Meta, Google...): the backend talks only
to the local database stack.
"""
from __future__ import annotations

import concurrent.futures
import json
import os
import re
import socket
import threading
import time
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

import psycopg
import pytest

from db.tests.seed import Plan
from db.tools.route_inventory import fill_path

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / 'docs' / 'evidence' / 's06' / 'route-isolation.json'
TIMEOUT = 30

# which business table a path parameter names (by parameter name, then by the route's first segment)
PARAM_TABLE = {
    'task_id': 'tasks', 'lead_id': 'leads', 'project_id': 'projects', 'mission_id': 'missions',
    'campaign_id': 'campaigns', 'slot_id': 'content_calendar', 'person_id': 'people', 'run_id': 'loop_runs',
    'job_id': 'kalmex_jobs', 'jid': 'kalmex_jobs', 'call_id': 'kalmex_calls', 'conversation_id': 'kalmex_chat_sessions',
    'engagement_id': 'engagements', 'activity_id': 'activity', 'record_id': 'kalmex_proof_records',
    'review_id': 'kalmex_chat_reviews', 'comment_id': 'replied_comments', 'post_id': 'social_posts',
    'message_id': 'lead_messages', 'work_id': 'kalmex_work_context', 'operation_id': 'kalmex_work_spend',
    'qid': 'agent_questions', 'milestone_id': 'missions', 'loop_key': 'loops', 'routine_key': 'loops',
    'agent_name': 'agent_state', 'agent': 'agent_state', 'fid': 'kalmex_conversation_sources',
    'rid': 'kalmex_mira_rooms', 'record_id': 'activity',
    'ledger_id': 'kalmex_usage_ledger',     # session S11: a usage ledger row (GET /usage/receipts/{ledger_id})
    'connection_id': 'kalmex_connections',          # feature 5.1: connected accounts
}
PREFIX_TABLE = {
    'tasks': 'tasks', 'leads': 'leads', 'projects': 'projects', 'missions': 'missions', 'campaigns': 'campaigns',
    'content-calendar': 'content_calendar', 'competitors': 'competitors', 'chats': 'kalmex_chat_directory',
    'brain': 'kalmex_chat_sessions', 'loops': 'loops', 'activity': 'activity', 'stock': 'stock',
    'expenses': 'expenses', 'contacts': 'people', 'clients': 'people', 'memories': 'memories',
    'agent-state': 'agent_state', 'agent-reports': 'agent_reports', 'guides': 'agent_guides',
    'social': 'social_posts', 'inbox': 'inbox_mail', 'calls': 'kalmex_calls', 'mira': 'kalmex_mira_rooms',
    'channels': 'kalmex_chat_directory', 'review-queue': 'kalmex_jobs', 'revenue': 'leads',
    'connections': 'kalmex_connections',
}
COLUMN_FOR = {'loop_key': 'key', 'routine_key': 'key', 'agent_name': 'agent_name', 'agent': 'agent_name'}


@pytest.fixture(scope='module')
def closed_network():
    real = socket.socket.connect

    def connect(self, address):
        host = address[0] if isinstance(address, tuple) else address
        if host not in ('127.0.0.1', 'localhost', '::1'):
            raise ConnectionRefusedError(f'outbound network closed in this test ({host})')
        return real(self, address)
    socket.socket.connect = connect
    yield
    socket.socket.connect = real


@pytest.fixture(scope='module')
def world(app_stack, closed_network):
    s = app_stack
    a, wa = s.owner_with_workspace('Isolation A')
    b, wb = s.owner_with_workspace('Isolation B')
    marker = f'A-{uuid.uuid4().hex[:12]}'
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        plan = Plan.read(c)
        rows_a = plan.seed(c, wa, marker)
        plan.seed(c, wb, f'B-{uuid.uuid4().hex[:12]}')
    # A holds connections of its own (feature 1.3: its settings and vault, every value carrying A's
    # marker): B must not reach them either, nor see any of their values
    from db.tests.connections_seed import give_connections
    give_connections(wa, marker)
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        before = plan.checksum(c, wa)
    ids = {str(v) for rows in rows_a.values() for r in rows for k, v in r.items()
           if isinstance(v, str) and re.fullmatch(r'[0-9a-f-]{36}', v) and v != wa}
    # every piece of A's text (each carries the marker), longest first
    texts = sorted({str(v) for rows in rows_a.values() for r in rows for v in r.values()
                    if isinstance(v, str) and marker in v}, key=len, reverse=True)
    from fastapi.testclient import TestClient
    client = TestClient(s.main.app, raise_server_exceptions=False)
    return {'s': s, 'a': a, 'b': b, 'wa': wa, 'wb': wb, 'plan': plan, 'rows_a': rows_a, 'marker': marker,
            'before': before, 'ids': ids, 'texts': texts, 'client': client, 'sent': ''}


# ------------------------------------------------------------------ building requests aimed at A

def table_for(path: str, param: str) -> str:
    # a path id the gate checks names exactly the table OBJECT_RULES says (so a new route is covered as
    # soon as it is listed there, feature 3.1); the hand maps below cover every other parameter
    from services.auth import OBJECT_RULES
    for prefix, name, table in OBJECT_RULES:
        if path.startswith(prefix) and name == param:
            return table
    if param in PARAM_TABLE:
        return PARAM_TABLE[param]
    first = path.strip('/').split('/')[0]
    return PREFIX_TABLE.get(first, 'tasks')


def a_value(world, path: str, param: str):
    if param == 'workspace_id':
        return world['wa']
    if param in ('day', 'date'):
        return date.today().isoformat()
    if param in ('platform',):
        return 'instagram'
    if param in ('index', 'idx', 'revision'):
        return '1'
    rows = world['rows_a'].get(table_for(path, param)) or world['rows_a']['tasks']
    row = rows[0]
    col = COLUMN_FOR.get(param)
    if col and row.get(col) is not None:
        return str(row[col])
    return str(row.get('id') or row.get('user_id'))


def example(schema, components, world, path, name=''):
    if not isinstance(schema, dict):
        return 'x'
    if '$ref' in schema:
        return example(components[schema['$ref'].split('/')[-1]], components, world, path, name)
    for key in ('anyOf', 'oneOf'):
        if key in schema:
            options = [o for o in schema[key] if o.get('type') != 'null'] or schema[key]
            return example(options[0], components, world, path, name)
    if 'allOf' in schema:
        merged = {}
        for part in schema['allOf']:
            merged.update(part if '$ref' not in part else components[part['$ref'].split('/')[-1]])
        return example(merged, components, world, path, name)
    if 'enum' in schema:
        return schema['enum'][0]
    if 'const' in schema:
        return schema['const']
    t = schema.get('type')
    if t == 'object' or 'properties' in schema:
        props = schema.get('properties') or {}
        # every field, not only the required ones: optional ids, lists and settings carry A's ids too
        out = {k: example(v, components, world, path, k) for k, v in props.items()}
        if not props:
            out = {'id': a_value(world, path, 'id'), 'lead_id': a_value(world, path, 'lead_id'),
                   'name': 'B probe', 'text': 'B probe'}
        return out
    if t == 'array':
        n = max(1, schema.get('minItems', 0))
        item = name[:-1] if name.endswith('ids') else name     # lead_ids -> lead_id: A's id per item
        return [example(schema.get('items') or {}, components, world, path, item) for _ in range(n)]
    if t == 'string':
        fmt = schema.get('format')
        if fmt == 'uuid' or name.endswith('_id') or name in ('id',):
            return a_value(world, path, name)
        if fmt == 'date':
            return date.today().isoformat()
        if fmt == 'date-time':
            return datetime.now(timezone.utc).isoformat()
        if fmt in ('email',) or 'email' in name:
            return 'b.probe@example.com'
        if fmt == 'binary':
            return 'x'
        lo = schema.get('minLength', 1)
        hi = schema.get('maxLength', 40)
        return ('B probe ' + 'x' * max(0, lo))[:max(lo, min(hi, 40))]
    if t in ('integer', 'number'):
        lo = schema.get('minimum', schema.get('exclusiveMinimum', 0) + (1 if 'exclusiveMinimum' in schema else 0))
        return max(1, lo) if 'maximum' not in schema else min(max(1, lo), schema['maximum'])
    if t == 'boolean':
        return False
    return 'x'


def build(world, entry, openapi):
    path = entry['path']
    for p in entry['path_params']:
        path = fill_path(path, p, str(a_value(world, entry['path'], p)))
    op = (openapi['paths'].get(entry['path']) or {}).get(entry['method'].lower()) or {}
    comps = openapi.get('components', {}).get('schemas', {})
    # every query parameter, optional ones too: ids get A's ids, the rest a valid example value
    schemas = {prm['name']: prm.get('schema') or {} for prm in op.get('parameters') or [] if prm.get('in') == 'query'}
    params = {}
    for q in entry['query_params']:
        name = q['name']
        if name.endswith('_id') or name in ('id', 'ids', 'key', 'loop', 'loop_key'):
            params[name] = a_value(world, entry['path'], name if name.endswith('_id') else ('loop_key' if 'loop' in name or name == 'key' else 'id'))
        elif q['required'] or name in schemas:
            value = example(schemas.get(name) or {'type': 'string'}, comps, world, entry['path'], name)
            params[name] = value if not isinstance(value, (dict, list)) else json.dumps(value)
    kw = {'params': params}
    body = (op.get('requestBody') or {}).get('content') or {}
    if 'application/json' in body:
        kw['json'] = example(body['application/json'].get('schema') or {}, comps, world, entry['path'])
    elif body:
        ctype, spec = next(iter(body.items()))
        sch = spec.get('schema') or {}
        if '$ref' in sch:
            sch = comps[sch['$ref'].split('/')[-1]]
        data, files = {}, {}
        for k, v in (sch.get('properties') or {}).items():
            if v.get('format') == 'binary' or (v.get('type') == 'array' and (v.get('items') or {}).get('format') == 'binary'):
                files[k] = ('probe.png', b'\x89PNG probe', 'image/png')
            else:
                data[k] = str(example(v, comps, world, entry['path'], k))
        kw['data'] = data
        if files:
            kw['files'] = files
    return path, kw


def leak(world, text: str) -> str:
    """A's data in a response that B did not itself send in this or an earlier request (a route
    may echo the id or name it was asked about; that tells B nothing new)."""
    if world['marker'] not in text and not any(i in text for i in world['ids']):
        return ''
    known = world['sent']
    for t in world['texts']:
        if t in text and t not in known:
            return f'text {t[:60]}'
    for i in world['ids']:
        if i in text and i not in known:
            return f'id {i}'
    return ''


def declared_stream(path: str) -> bool:
    """A GET route that declares an event stream (its response class is a StreamingResponse, S123 - LIVE-L2's
    GET /brain/v2/live): it answers and then stays open."""
    from fastapi.routing import APIRoute
    from starlette.responses import StreamingResponse
    app = _APP.get('app')
    bare = path.split('?')[0]
    return app is not None and any(
        isinstance(r, APIRoute) and 'GET' in r.methods and isinstance(r.response_class, type)
        and issubclass(r.response_class, StreamingResponse) and r.path_regex.match(bare) for r in app.routes)


def first_frame_call(world, path, headers, kw):
    """A declared event stream, opened on a served copy of the app as a tab opens it: its status, and everything up
    to its first data frame as its text (what the sweep checks for a leak). None when nothing came within TIMEOUT."""
    import httpx
    from db.tests import chat_fakes
    if 'server' not in world:
        world['server'] = chat_fakes.serve(world['s'].main.app)
    text, t0 = '', time.time()
    try:
        with httpx.Client(base_url=world['server'].url, timeout=TIMEOUT) as client:
            with client.stream('GET', path, headers=headers, params=kw.get('params')) as r:
                if r.status_code != 200:   # a refusal: the whole answer, as any route's (status, text, json)
                    return httpx.Response(r.status_code, headers={'content-type': r.headers.get('content-type', '')},
                                          content=r.read())
                for chunk in r.iter_text():
                    text += chunk
                    if 'data:' in text and '\n\n' in text[text.index('data:'):]:
                        return httpx.Response(r.status_code, headers={'content-type': r.headers.get('content-type', '')},
                                              content=text.encode('utf-8'))
                    if time.time() - t0 > TIMEOUT:
                        break
    except httpx.HTTPError:
        pass
    return None


def call(world, method, path, headers, kw):
    if method == 'GET' and declared_stream(path):
        return first_frame_call(world, path, headers, kw)
    client = world['client']

    box = {}

    def go():
        box['r'] = client.request(method, path, headers=headers, **kw)
    worker = threading.Thread(target=go, daemon=True)     # a route that never answers cannot stall the sweep
    worker.start()
    worker.join(TIMEOUT)
    return box.get('r')


def owner_call(world, method, path, headers, kw):
    """The owner's control call. A chat's stream (GET .../stream, server-sent events) answers 200 and then stays open
    for as long as the chat is followed (chat screen slice 1: the /brain/v2 stream needs no switch, so it is no longer
    a quick 409): it is opened on a served copy of the app and only its status is read (and its body when it is not
    200), so the control still tells the object check's refusal from a pass."""
    if not (method == 'GET' and path.split('?')[0].endswith('/stream')):
        return call(world, method, path, headers, kw)
    import httpx
    from types import SimpleNamespace
    from db.tests import chat_fakes
    if 'server' not in world:
        world['server'] = chat_fakes.serve(world['s'].main.app)
    try:
        with httpx.Client(base_url=world['server'].url, timeout=TIMEOUT) as client:
            with client.stream(method, path, headers=headers, params=kw.get('params')) as r:
                text = r.read().decode('utf-8', 'replace') if r.status_code != 200 else ''
                return SimpleNamespace(status_code=r.status_code, text=text)
    except httpx.TimeoutException:
        return None


# ------------------------------------------------------------------ the sweep

def test_two_workspaces_every_route(world):
    from db.tools.route_inventory import inventory
    s = world['s']
    routes = inventory(s.main.app)
    openapi = s.main.app.openapi()
    _APP['app'] = s.main.app
    b, wa, wb = world['b'], world['wa'], world['wb']
    admin_bad = {'X-Admin-Token': 'not-the-admin-token'}
    results = []
    for entry in routes:
        if entry['method'] == 'WS':
            results.append(ws_attempts(world, entry))
            continue
        path, kw = build(world, entry, openapi)
        world['sent'] += path + json.dumps(kw.get('json') or kw.get('data') or {}, default=str) + json.dumps(kw.get('params'))
        out = {'method': entry['method'], 'path': entry['path'], 'kind': entry['kind'], 'attempts': []}
        from services.auth import object_checks
        # routes whose path names a row of a business table (A's row here): must answer 403 or 404
        out['row_ids'] = bool(object_checks(entry['path'], {p: 'x' for p in entry['path_params']}))
        plans = []
        if entry['kind'] in ('workspace', 'account'):
            plans.append(('foreign_workspace', {'Authorization': f'Bearer {b.token}', 'X-Kalmex-Workspace': wa}))
            plans.append(('foreign_ids', {'Authorization': f'Bearer {b.token}', 'X-Kalmex-Workspace': wb}))
        else:
            plans.append(('no_sign_in_route', {'Authorization': f'Bearer {b.token}', 'X-Kalmex-Workspace': wa,
                                               **(admin_bad if entry['kind'] == 'admin' else {})}))
        for label, headers in plans:
            r = call(world, entry['method'], path, headers, kw)
            status = r.status_code if r is not None else 'timeout'
            found = leak(world, r.text if r is not None else '')
            out['attempts'].append({'attempt': label, 'status': status, 'leak': found})
        # the gate's object check must not stop the owner on their own rows (a wrong table mapping
        # in OBJECT_RULES would): A, in A, with A's ids, must get past it
        from services.auth import object_checks
        params = dict(zip(entry['path_params'], [a_value(world, entry['path'], p) for p in entry['path_params']]))
        if entry['kind'] == 'workspace' and object_checks(entry['path'], params) and entry['method'] == 'GET':
            a = world['a']
            r = owner_call(world, entry['method'], path, {'Authorization': f'Bearer {a.token}',
                                                          'X-Kalmex-Workspace': world['wa']}, kw)
            # the gate's 404: 'not_found', or for a chat item the one outcome with its code (services/chat_outcome.py)
            gate_404 = r is not None and r.status_code == 404 and ('"not_found"' in r.text or '"code": "unavailable"' in r.text)
            out['attempts'].append({'attempt': 'owner_on_own_rows', 'status': r.status_code if r is not None else 'timeout',
                                    'leak': '', 'stopped_by_object_check': gate_404})
        results.append(out)
    if 'server' in world:
        world.pop('server').stop()
    write_and_check(world, routes, results)


def ws_attempts(world, entry):
    from starlette.websockets import WebSocketDisconnect
    client, b, wa, wb = world['client'], world['b'], world['wa'], world['wb']
    path = entry['path']
    for p in entry['path_params']:
        path = fill_path(path, p, str(uuid.uuid4()))
    out = {'method': 'WS', 'path': entry['path'], 'kind': entry['kind'], 'attempts': []}

    def attempt(label, url, protocols):
        try:
            with client.websocket_connect(url, subprotocols=protocols) as ws:
                ws.close()
                status = 'accepted'
        except WebSocketDisconnect as e:
            status = e.code
        except Exception as e:  # noqa: BLE001 - a refused handshake surfaces differently per route
            status = type(e).__name__
        out['attempts'].append({'attempt': label, 'status': status, 'leak': ''})
    attempt('foreign_workspace', path, ['kalmex.v1', f'kalmex.bearer.{b.token}', f'kalmex.workspace.{wa}'])
    attempt('token_in_url', f'{path}?token={b.token}', ['kalmex.v1'])
    if entry['kind'] in ('workspace', 'account'):
        attempt('own_workspace_opens', path, ['kalmex.v1', f'kalmex.bearer.{b.token}', f'kalmex.workspace.{wb}'])
        out['attempts'].append(ws_send_a_ids(world, path))
    return out


def ws_message_types(path: str) -> list[str]:
    """The message types the socket's handler reads (from its source), so the probes reach real code."""
    import inspect
    from db.tools.route_inventory import inventory  # noqa: F401  (the app is already imported)
    app = world_app()
    for route in app.routes:
        if getattr(route, 'path', None) == path:
            src = inspect.getsource(route.endpoint)
            found = re.findall(r"""(?:get\(['\"]type['\"]\)|\[['\"]type['\"]\])\s*(?:==|in)\s*\(?['\"]([a-z_\.]+)['\"]""", src)
            return sorted(set(found))[:12]
    return []


_APP = {}


def world_app():
    return _APP['app']


def ws_send_a_ids(world, path):
    """B in B's own business sends messages carrying A's ids (and asking about A's rows by name); every
    answer is checked for A's data."""
    from starlette.websockets import WebSocketDisconnect
    client, b, wb = world['client'], world['b'], world['wb']
    ids = {k: a_value(world, '/brain', k) for k in ('conversation_id', 'job_id', 'work_id', 'lead_id', 'task_id',
                                                     'call_id', 'review_id', 'person_id', 'project_id', 'mission_id')}
    ids.update({'id': ids['lead_id'], 'chat_id': ids['conversation_id'], 'session_id': ids['conversation_id']})
    texts = [f"show me lead {ids['lead_id']} and task {ids['task_id']}", world['marker']]
    messages = [json.dumps({'type': t, **ids, 'text': texts[0], 'message': texts[0]}) for t in ws_message_types(path) or ['message']]
    messages += [json.dumps({**ids, 'text': texts[0], 'message': texts[0]}), texts[0]]
    for m in messages:
        world['sent'] += m
    for t in texts:
        world['sent'] += t
    replies, status = [], 'sent'

    def go():
        nonlocal status
        try:
            with client.websocket_connect(path, subprotocols=['kalmex.v1', f'kalmex.bearer.{b.token}',
                                                               f'kalmex.workspace.{wb}']) as sock:
                for m in messages:
                    sock.send_text(m)
                deadline = time.monotonic() + 4
                while time.monotonic() < deadline:
                    msg = sock.receive()
                    if msg.get('type') == 'websocket.close':
                        break
                    replies.append(msg.get('text') or (msg.get('bytes') or b'').decode('utf-8', 'ignore'))
        except WebSocketDisconnect as e:
            status = f'closed {e.code}'
        except Exception as e:  # noqa: BLE001
            status = type(e).__name__
    # a socket that answers nothing more keeps its reader waiting: a daemon thread, never joined forever
    worker = threading.Thread(target=go, daemon=True)
    worker.start()
    worker.join(12)
    if worker.is_alive():
        status = 'answered nothing more'
    found = ''
    for r in list(replies):
        found = found or leak(world, r)
    return {'attempt': 'own_workspace_sends_a_ids', 'status': status, 'messages': len(messages),
            'replies': len(replies), 'leak': found}


def write_and_check(world, routes, results):
    with psycopg.connect(world['s'].stack.dsn()) as c:
        after = world['plan'].checksum(c, world['wa'])
    changed = sorted(t for t in after if after[t] != world['before'][t])
    leaks, wrong, object_level, row_level = [], [], {}, {}
    for r in results:
        for a in r['attempts']:
            if a['leak']:
                leaks.append(f"{r['method']} {r['path']} [{a['attempt']}]: {a['leak']}")
            st = a['status']
            if a['attempt'] == 'foreign_workspace' and r['method'] != 'WS' and st != 403:
                wrong.append(f"{r['method']} {r['path']} [foreign workspace]: {st}")
            if a['attempt'] == 'foreign_workspace' and r['method'] == 'WS' and st != 4403 and r['kind'] in ('workspace', 'account'):
                wrong.append(f"WS {r['path']} [foreign workspace]: {st}")
            if a['attempt'] == 'token_in_url' and st not in (4401,):
                wrong.append(f"WS {r['path']} [token in URL]: {st}")
            if a['attempt'] == 'no_sign_in_route' and r['kind'] == 'admin' and st != 401:
                wrong.append(f"{r['method']} {r['path']} [admin without the admin token]: {st}")
            if a['attempt'] == 'foreign_ids':
                object_level[str(st)] = object_level.get(str(st), 0) + 1
                if r.get('row_ids') and st not in (403, 404):
                    wrong.append(f"{r['method']} {r['path']} [A's row id, own workspace]: {st}")
                if r.get('row_ids'):
                    row_level[str(st)] = row_level.get(str(st), 0) + 1
            if st == 'timeout':
                wrong.append(f"{r['method']} {r['path']} [{a['attempt']}]: timed out")
            if a.get('stopped_by_object_check'):
                wrong.append(f"{r['method']} {r['path']}: the object check refused the owner's own row")
    called = {(r['method'], r['path']) for r in results if r['attempts']}
    inventory_keys = {(e['method'], e['path']) for e in routes}
    summary = {
        'routes_in_inventory': len(inventory_keys), 'routes_called': len(called & inventory_keys),
        'coverage': round(100.0 * len(called & inventory_keys) / max(1, len(inventory_keys)), 1),
        'attempts': sum(len(r['attempts']) for r in results), 'responses_with_a_data': len(leaks),
        'a_tables_fingerprinted': len(after), 'a_tables_changed': changed,
        'foreign_workspace_refused_403': sum(1 for r in results for a in r['attempts']
                                             if a['attempt'] == 'foreign_workspace' and a['status'] in (403, 4403)),
        'object_level_status_counts': object_level,
        'row_id_routes_status_counts': row_level, 'unexpected': wrong,
    }
    if os.getenv('KALMEX_WRITE_EVIDENCE') == '1':      # refresh docs/evidence/s06 on purpose only
        EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
        EVIDENCE.write_text(json.dumps({'summary': summary, 'routes': results}, indent=1, default=str) + '\n',
                            encoding='utf-8', newline='\n')
    print('\n[isolation] ' + json.dumps({k: v for k, v in summary.items() if k != 'unexpected'}))
    for w in wrong[:40]:
        print('[isolation] UNEXPECTED', w)
    for l in leaks[:40]:
        print('[isolation] LEAK', l)
    assert summary['coverage'] == 100.0
    assert not leaks, leaks[:20]
    assert not changed, changed
    assert not wrong, wrong[:20]
