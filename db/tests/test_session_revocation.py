"""A signed-out or revoked session fails everywhere, not only at the backend gate.

1. Straight to the database: after signing out, the same unexpired access token with the public anon
   key reads no row, writes nothing, calls no function and sees no stored file (REST API and SQL).
2. Open WebSockets: a socket of a session that signs out is closed by the server (4401) within the
   re-check interval; removing a member or changing their role in the database closes that
   person's sockets for that business at once (4403), well before any re-check.
"""
import json
import threading
import time
import uuid

import httpx
import psycopg
import pytest
from starlette.websockets import WebSocketDisconnect

from db.tests.seed import Plan
from db.tests import session_socket
from db.tests.session_socket import SOCKET

HTTP = httpx.Client(timeout=30)


def rest(s, method, path, token, workspace=None, **kw):
    headers = {'apikey': s.stack.anon_key, 'Authorization': f'Bearer {token}', 'Prefer': 'return=representation',
               'Content-Type': 'application/json'}
    if workspace:
        headers['X-Kalmex-Workspace'] = workspace
    return HTTP.request(method, f'{s.stack.url}/rest/v1/{path}', headers=headers, **kw)





def protocols(person, workspace):
    return ['kalmex.v1', f'kalmex.bearer.{person.token}', f'kalmex.workspace.{workspace}']


def test_a_signed_out_token_reaches_nothing_in_the_database(app_stack):
    s = app_stack
    p, ws = s.owner_with_workspace('Signed out')
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        plan = Plan.read(c)
        rows = plan.seed(c, ws, f'S-{uuid.uuid4().hex[:8]}')
        c.execute("insert into storage.buckets(id, name) values ('kalmex-learning-private', 'kalmex-learning-private') "
                  "on conflict do nothing")
        c.execute("insert into storage.objects(bucket_id, name) values ('kalmex-learning-private', %s)",
                  (f'{ws}/sources/kept.json',))
    task = rows['tasks'][0]['id']
    # signed in: the token works straight against the REST API
    assert len(rest(s, 'GET', f'tasks?id=eq.{task}', p.token, ws).json()) == 1
    for fn in ('kalmex_open_items', 'kalmex_chat_session_list'):
        r = rest(s, 'POST', f'rpc/{fn}', p.token, ws, content=json.dumps({'p_user': ws}))
        assert r.status_code == 200 and r.json() is not None, (fn, r.text)
    claims = p.claims
    assert s.auth('logout', token=p.token).status_code in (200, 204)
    # signed out, token not expired: every way in is closed
    problems = []
    for table in ('tasks', 'kalmex_chat_directory', 'kalmex_stated_facts', 'kalmex_chat_sessions', 'workspaces', 'workspace_members'):
        for named in (ws, None):
            r = rest(s, 'GET', f'{table}?select=*', p.token, named)
            if r.status_code == 200 and r.json():
                problems.append(f'read {table} (header {bool(named)}): {len(r.json())} rows')
    r = rest(s, 'POST', 'tasks', p.token, ws, content=json.dumps({'user_id': ws, 'title': 'after sign-out'}))
    if r.status_code < 400:
        problems.append(f'insert: {r.status_code}')
    r = rest(s, 'PATCH', f'tasks?id=eq.{task}', p.token, ws, content=json.dumps({'title': 'changed after sign-out'}))
    if r.status_code < 400 and r.json():
        problems.append('update went through')
    for fn, args in (('kalmex_open_items', {'p_user': ws}), ('kalmex_chat_session_list', {'p_user': ws}),
                     ('kalmex_list_workspaces', {}), ('kalmex_create_workspace', {'p_name': 'After sign-out'}),
                     ('kalmex_use_workspace', {'p_workspace': ws})):
        r = rest(s, 'POST', f'rpc/{fn}', p.token, ws, content=json.dumps(args))
        if r.status_code < 400 and r.json() not in ([], None, ''):
            problems.append(f'rpc {fn}: {r.status_code} {r.text[:100]}')
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        with c.transaction():
            c.execute('set local role authenticated')
            c.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(claims),))
            n = c.execute("select count(*) from storage.objects where name like %s", (f'{ws}/%',)).fetchone()[0]
            if n:
                problems.append(f'storage: {n} files visible')
            n = c.execute('select count(*) from public.tasks where user_id = %s', (ws,)).fetchone()[0]
            if n:
                problems.append(f'sql: {n} tasks visible')
        owners = c.execute("select count(*) from public.workspace_members where user_id = %s", (p.user_id,)).fetchone()[0]
    print(f'\n[sessions] after sign-out: {len(problems)} ways in')
    assert not problems, problems
    assert owners == 1                             # nothing was created or changed by the old token
    # the backend refuses it too
    assert s.call('GET', '/background/jobs', p.token, ws).status_code == 401


def _hold(client, path, protos, box, ready):
    try:
        with client.websocket_connect(path, subprotocols=protos) as sock:
            ready.set()
            box['opened'] = time.monotonic()
            while True:
                message = sock.receive()
                if message.get('type') == 'websocket.close':
                    box['code'] = message.get('code')
                    break
    except WebSocketDisconnect as e:
        box['code'] = e.code
    except Exception as e:  # noqa: BLE001
        box['error'] = repr(e)
    finally:
        box['closed'] = time.monotonic()
        ready.set()


def open_socket(s, person, workspace):
    from fastapi.testclient import TestClient
    client = TestClient(session_socket.app())
    box, ready = {}, threading.Event()
    t = threading.Thread(target=_hold, args=(client, SOCKET, protocols(person, workspace), box, ready), daemon=True)
    t.start()
    assert ready.wait(20), 'socket did not open'
    time.sleep(0.3)
    return t, box


def test_an_open_socket_closes_when_its_session_signs_out(app_stack, monkeypatch):
    monkeypatch.setenv('KALMEX_WS_RECHECK_SECONDS', '0.5')
    s = app_stack
    p, ws = s.owner_with_workspace('Socket sign-out')
    t, box = open_socket(s, p, ws)
    assert 'code' not in box, box
    signed_out = time.monotonic()
    assert s.auth('logout', token=p.token).status_code in (200, 204)
    t.join(15)
    print(f"\n[sessions] socket closed {box.get('closed', 0) - signed_out:.2f} s after sign-out with code {box.get('code')}")
    assert box.get('code') == 4401, box
    assert box['closed'] - signed_out < 5


@pytest.mark.parametrize('change', ['remove', 'role'])
def test_a_membership_change_closes_that_persons_sockets_at_once(app_stack, monkeypatch, change):
    monkeypatch.setenv('KALMEX_WS_RECHECK_SECONDS', '60')       # proves the close is not the timer
    s = app_stack
    owner, ws = s.owner_with_workspace(f'Socket {change}')
    member = s.sign_up()
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, 'member')",
                  (ws, member.user_id))
    t, box = open_socket(s, member, ws)
    assert 'code' not in box, box
    changed = time.monotonic()
    if change == 'remove':
        r = s.rpc('kalmex_remove_member', owner, ws, p_workspace=ws, p_user=member.user_id)
    else:
        r = s.rpc('kalmex_set_member_role', owner, ws, p_workspace=ws, p_user=member.user_id, p_role='admin')
    assert r.is_success, r.text
    t.join(10)
    print(f"\n[sessions] {change}: socket closed {box.get('closed', 0) - changed:.2f} s later with code {box.get('code')}")
    assert box.get('code') == 4403, box
    assert box['closed'] - changed < 3


def test_a_membership_change_closes_sockets_on_every_server_process(app_stack):
    """Two backend processes on one database: a removal committed from this process closes the member's
    socket on process 2 within about a second (the database announces the change; every process
    watches the announcements while it holds sockets), long before process 2's own re-check."""
    import os
    import socket as sk
    import subprocess
    import sys
    from pathlib import Path
    from websockets.exceptions import ConnectionClosed
    from websockets.sync.client import connect
    s = app_stack
    owner, ws = s.owner_with_workspace('Two processes')
    member = s.sign_up()
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, 'member')",
                  (ws, member.user_id))
    with sk.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    backend = Path(__file__).resolve().parents[2] / 'backend'
    env = {**os.environ, **s.stack.backend_env(), 'KALMEX_WS_RECHECK_SECONDS': '60',
           'KALMEX_WS_ACCESS_EVENTS_SECONDS': '0.5', 'PYTHONPATH': os.pathsep.join((str(backend.parent), str(backend)))}
    second = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'db.tests.session_socket:app', '--factory', '--host', '127.0.0.1', '--port', str(port),
                               '--lifespan', 'off', '--log-level', 'warning'], cwd=str(backend), env=env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            try:
                with sk.create_connection(('127.0.0.1', port), timeout=1):
                    break
            except OSError:
                time.sleep(0.5)
        else:
            raise AssertionError('the second backend process did not start')
        sock = connect(f'ws://127.0.0.1:{port}{SOCKET}', subprotocols=protocols(member, ws), open_timeout=20)
        time.sleep(1.5)                       # the second process starts watching the announcements
        changed = time.monotonic()
        r = s.rpc('kalmex_remove_member', owner, ws, p_workspace=ws, p_user=member.user_id)   # process 1
        assert r.is_success, r.text
        code = None
        try:
            while time.monotonic() - changed < 15:
                sock.recv(timeout=15)
        except ConnectionClosed as e:
            code = e.rcvd.code if e.rcvd else None
        except TimeoutError:
            code = 'still open'
        took = time.monotonic() - changed
        print(f'\n[sessions] another process closed the socket {took:.2f} s after the removal with code {code}')
        assert code == 4403, code
        assert took < 5
    finally:
        second.terminate()
        try:
            second.wait(10)
        except Exception:
            second.kill()
