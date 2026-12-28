"""Feature flag routes: a workspace reads only its own flags and can never change one; only
Kalmex service admins (X-Admin-Token) change flags."""
import time
import uuid
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from routers import flags as flags_router
from services import feature_flags as ff
from services.feature_flags import Flag, FlagStore, Snapshot

A, B = str(uuid.uuid4()), str(uuid.uuid4())
ADMIN = 'test-admin-token-' + uuid.uuid4().hex


def snapshot():
    return Snapshot(flags={
        'only_a': Flag('only_a', workspaces_on=frozenset({A})),
        'soon': Flag('soon', coming_soon=True),
        'hidden': Flag('hidden'),
    }, groups={}, loaded_at=time.monotonic(), source='database')


@pytest.fixture
def client(monkeypatch):
    store = FlagStore(loader=snapshot, ttl=3600, first_wait=2, retry=0)
    monkeypatch.setattr(flags_router, 'store', store)
    monkeypatch.setenv('ADMIN_TOKEN', ADMIN)
    app = FastAPI()
    app.include_router(flags_router.router)
    who = {'ws': A}
    app.dependency_overrides[flags_router.current_user] = lambda: who['ws']
    db = MagicMock()
    db.rpc.return_value.execute.return_value.data = {'key': 'x'}
    monkeypatch.setattr(flags_router, '_db', lambda: db)
    c = TestClient(app)
    c.who, c.db, c.store = who, db, store
    return c


# ------------------------------------------------------------------ a workspace's own flags

def test_each_workspace_sees_only_its_own_flags(client):
    r = client.get('/flags')
    assert r.status_code == 200 and r.json() == {'flags': {'only_a': 'on', 'soon': 'coming_soon'}}
    assert r.headers['cache-control'] == 'no-store'
    client.who['ws'] = B
    assert client.get('/flags').json() == {'flags': {'soon': 'coming_soon'}}
    # a workspace named in the request changes nothing: the active workspace comes from the sign-in
    assert client.get(f'/flags?workspace={A}', headers={'X-Workspace': A}).json() == {'flags': {'soon': 'coming_soon'}}


def test_flags_fail_safe_when_the_flag_store_is_down(client, monkeypatch):
    def down():
        raise ConnectionError('database down')
    monkeypatch.setattr(flags_router, 'store', FlagStore(loader=down, first_wait=0.5, retry=0))
    r = client.get('/flags')
    assert r.status_code == 200 and r.json() == {'flags': {}}


def test_flags_need_a_sign_in():
    app = FastAPI()
    app.include_router(flags_router.router)
    r = TestClient(app).get('/flags')
    assert r.status_code == 401


# ------------------------------------------------------------------ negative: a workspace cannot change flags

WRITES = [('PUT', '/admin/flags/only_a', {'everyone': True}), ('PATCH', '/admin/flags/only_a', {'percent': 100}),
          ('DELETE', '/admin/flags/only_a', None), ('PUT', '/admin/flag-groups/beta', {'workspaces': [A]}),
          ('DELETE', '/admin/flag-groups/beta', None)]


@pytest.mark.parametrize('method,path,body', WRITES)
def test_a_signed_in_workspace_cannot_change_a_flag(client, method, path, body):
    token = 'test-signed-in-person'
    for headers in ({'Authorization': f'Bearer {token}'},
                    {'Authorization': f'Bearer {token}', 'X-Admin-Token': 'guess'},
                    {'Authorization': f'Bearer {token}', 'X-Admin-Token': ''},
                    {'Authorization': f'Bearer {token}', 'X-Admin-Token': ADMIN[:-1]}):
        r = client.request(method, path, json=body, headers=headers)
        assert r.status_code == 401, (method, path, headers, r.status_code)
    client.db.rpc.assert_not_called()
    assert client.get('/flags').json()['flags'] == {'only_a': 'on', 'soon': 'coming_soon'}


@pytest.mark.parametrize('method', ['POST', 'PUT', 'PATCH', 'DELETE'])
def test_the_workspace_flag_route_is_read_only(client, method):
    r = client.request(method, '/flags', json={'only_a': 'off', 'hidden': 'on'})
    assert r.status_code == 405
    client.db.rpc.assert_not_called()


def test_admin_reads_are_refused_without_the_token(client):
    for path in ('/admin/flags', '/admin/flag-groups', '/admin/flag-changes', f'/admin/flags/only_a/check?workspace={A}'):
        assert client.get(path).status_code == 401, path
    client.db.rpc.assert_not_called()


def test_without_admin_token_on_the_server_every_admin_call_is_refused(client, monkeypatch):
    monkeypatch.delenv('ADMIN_TOKEN')
    assert client.patch('/admin/flags/only_a', json={'percent': 10}, headers={'X-Admin-Token': ''}).status_code == 401
    assert client.patch('/admin/flags/only_a', json={'percent': 10}, headers={'X-Admin-Token': ADMIN}).status_code == 401
    client.db.rpc.assert_not_called()


def test_the_real_app_has_no_flag_write_route_outside_admin(monkeypatch):
    monkeypatch.setenv('SUPABASE_URL', 'http://127.0.0.1:9')
    monkeypatch.setenv('SUPABASE_SERVICE_ROLE_KEY', 'not-used')
    import main
    writes = [(sorted(r.methods), r.path) for r in main.app.routes
              if 'flag' in getattr(r, 'path', '') and set(getattr(r, 'methods', set())) - {'GET', 'HEAD'}]
    assert writes and all(path.startswith('/admin/') for _, path in writes), writes
    for _, path in writes:
        route = next(r for r in main.app.routes if getattr(r, 'path', '') == path and set(r.methods) - {'GET', 'HEAD'})
        deps = [d.call for d in route.dependant.dependencies]
        assert flags_router.require_service_admin in deps, path


# ------------------------------------------------------------------ service admins

def admin(extra=None):
    return {'X-Admin-Token': ADMIN, 'X-Kalmex-Admin': 'Release <script>owner</script>', **(extra or {})}


def test_admin_creates_and_changes_flags_in_one_database_call_each(client):
    r = client.put('/admin/flags/new_inbox', json={'description': 'The new inbox', 'percent': 0,
                                                   'workspaces_on': [A.upper(), A]}, headers=admin())
    assert r.status_code == 200, r.text
    fn, params = client.db.rpc.call_args[0]
    assert fn == 'kalmex_flag_save' and params['p_replace'] is True
    assert params['p_flag'] == {'description': 'The new inbox', 'percent': 0, 'workspaces_on': [A]}
    assert params['p_actor'] == 'Release scriptownerscript'
    r = client.patch('/admin/flags/new_inbox', json={'percent': 10}, headers=admin())
    assert r.status_code == 200, r.text
    fn, params = client.db.rpc.call_args[0]
    assert fn == 'kalmex_flag_save' and params == {'p_key': 'new_inbox', 'p_flag': {'percent': 10},
                                                   'p_actor': 'Release scriptownerscript', 'p_replace': False}


@pytest.mark.parametrize('path,body,status', [
    ('/admin/flags/new_inbox', {'percent': 150}, 422),
    ('/admin/flags/new_inbox', {'percent': -1}, 422),
    ('/admin/flags/new_inbox', {'workspaces_on': ['not-a-workspace']}, 422),
    ('/admin/flags/new_inbox', {'groups': ['Bad Group']}, 422),
    ('/admin/flags/new_inbox', {'surprise': True}, 422),
    ('/admin/flags/New-Inbox', {'percent': 10}, 400),
    ('/admin/flags/new_inbox', {}, 400),
    ('/admin/flags/new_inbox', {'percent': None}, 400),
])
def test_admin_input_is_checked_before_the_database(client, path, body, status):
    r = client.patch(path, json=body, headers=admin())
    assert r.status_code == status, r.text
    client.db.rpc.assert_not_called()


def test_database_refusals_become_clear_answers(client):
    class Refused(Exception):
        def __init__(self, code, message):
            super().__init__(message)
            self.code, self.message = code, message
    client.db.rpc.return_value.execute.side_effect = Refused('P0002', 'no flag named nope')
    assert client.patch('/admin/flags/nope', json={'percent': 5}, headers=admin()).status_code == 404
    client.db.rpc.return_value.execute.side_effect = Refused('23503', 'unknown group(s): beta')
    r = client.put('/admin/flags/x_flag', json={'groups': ['beta']}, headers=admin())
    assert r.status_code == 400 and 'unknown group' in r.json()['detail']
    client.db.rpc.return_value.execute.side_effect = ConnectionError('refused')
    assert client.get('/admin/flags', headers=admin()).status_code == 503


def test_admin_check_says_why(client):
    r = client.get(f'/admin/flags/only_a/check?workspace={A}', headers=admin())
    assert r.json()['state'] == 'on' and 'switched on for this workspace' in r.json()['reason']
    r = client.get(f'/admin/flags/only_a/check?workspace={B}', headers=admin())
    assert r.json()['state'] == 'off'
    assert client.get('/admin/flags/only_a/check?workspace=nope', headers=admin()).status_code == 400


def test_a_change_is_served_at_once_by_the_instance_that_made_it(client, monkeypatch):
    state = {'everyone': False}

    def loader():
        return Snapshot(flags={'go': Flag('go', everyone=state['everyone'])}, loaded_at=time.monotonic(), source='database')
    store = FlagStore(loader=loader, ttl=3600, first_wait=2, retry=0)
    monkeypatch.setattr(flags_router, 'store', store)
    assert client.get('/flags').json()['flags'] == {}
    state['everyone'] = True                      # what the database holds after the admin call
    r = client.patch('/admin/flags/go', json={'everyone': True}, headers=admin())
    assert r.status_code == 200 and r.json()['refreshed_here'] is True
    assert client.get('/flags').json()['flags'] == {'go': 'on'}


@pytest.mark.parametrize('role', ['member', 'owner'])
def test_only_the_owner_sees_private_connection_controls(monkeypatch, role):
    from routers import connections
    from services.auth import Principal, current_principal, current_user

    app = FastAPI()
    app.include_router(connections.router)
    who = Principal(person_id='person', workspace_id=A, role=role, access_token='offline')
    app.dependency_overrides[current_principal] = lambda: who
    app.dependency_overrides[current_user] = lambda: A
    monkeypatch.setattr(connections.store, 'rows', lambda ws: [])
    monkeypatch.setattr(connections, '_modes', lambda ws: {})
    monkeypatch.setattr(connections.flow, 'flag_on', lambda ws: True)
    with TestClient(app) as client:
        response = client.get('/connections')
    assert response.status_code == 200
    assert response.json()['owner'] is (role == 'owner')


def test_removed_endpoints_return_not_found(monkeypatch):
    monkeypatch.setenv('SUPABASE_URL', 'http://127.0.0.1:9')
    monkeypatch.setenv('SUPABASE_SERVICE_ROLE_KEY', 'offline-test-key')
    monkeypatch.setenv('KALMEX_OPERATOR_ID', 'offline-operator')
    # the web start now demands these too (fake values, no real service behind them)
    monkeypatch.setenv('SUPABASE_ANON_KEY', 'offline-anon')
    monkeypatch.setenv('ALLOWED_ORIGIN', 'http://127.0.0.1:5173')
    monkeypatch.setenv('KALMEX_VAULT_KEYS', '2026-12:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=')
    import main

    lab = '/brain/voice-lab/sessions'
    session = lab + '/00000000-0000-4000-8000-000000000001'
    endpoints = [('GET', '/tts/health'), ('POST', '/tts'), ('GET', '/brain/conversation/voice-options'),
                 ('POST', lab), ('DELETE', session),
                 *(('POST', session + '/' + action) for action in ('utterances', 'command', 'intent'))]
    with TestClient(main.app) as client:
        assert client.get('/health').status_code == 200
        for method, path in endpoints:
            assert client.request(method, path).status_code == 404, (method, path)
        for path in ('/ws/tts-stream', '/ws/stt-stream', '/ws/voice-comparison'):
            assert client.get(path).status_code == 404, path
            with pytest.raises(WebSocketDisconnect) as closed:
                with client.websocket_connect(path):
                    pytest.fail(f'{path} accepted the handshake')
            assert closed.value.code == 1000, path
