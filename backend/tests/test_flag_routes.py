"""GET /flags shows the switches that are on and changes none."""
import time
import uuid

import pytest
from fastapi import FastAPI, WebSocket
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from routers import flags as flags_router
from services.feature_flags import Flag, FlagStore, Snapshot

A = str(uuid.uuid4())


@pytest.fixture
def client(monkeypatch):
    copy = Snapshot(flags={'soft_delete': Flag('soft_delete', everyone=True), 'hidden': Flag('hidden')}, loaded_at=time.monotonic(), listed=True)
    monkeypatch.setattr(flags_router, 'store', FlagStore(loader=lambda: copy, ttl=3600, first_wait=2, retry=0))
    app = FastAPI()
    app.include_router(flags_router.router)
    app.dependency_overrides[flags_router.current_user] = lambda: A
    return TestClient(app)


def test_the_page_sees_what_is_on_and_no_name_of_what_is_off(client):
    r = client.get('/flags')
    assert r.status_code == 200 and r.headers['cache-control'] == 'no-store'
    assert r.json() == {'flags': {'agent_page_reading': 'on', 'agent_web_search': 'on', 'soft_delete': 'on'}}


def test_flags_fail_safe_when_the_database_is_down(client, monkeypatch):
    def down():
        raise ConnectionError('database down')
    monkeypatch.setattr(flags_router, 'store', FlagStore(loader=down, first_wait=0.5, retry=0))
    r = client.get('/flags')
    assert r.status_code == 200 and r.json() == {'flags': {}}


def test_flags_need_a_sign_in():
    app = FastAPI()
    app.include_router(flags_router.router)
    assert TestClient(app).get('/flags').status_code == 401


def test_no_route_of_the_app_changes_a_switch(monkeypatch):
    monkeypatch.setenv('SUPABASE_URL', 'http://127.0.0.1:9')
    monkeypatch.setenv('SUPABASE_SERVICE_ROLE_KEY', 'not-used')
    import main
    assert [sorted(r.methods) for r in main.app.routes if 'flag' in getattr(r, 'path', '')] == [['GET']]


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


def test_no_socket_opens_not_even_on_a_route_somebody_adds():
    from services.auth import AuthGate
    surface = FastAPI()
    surface.add_middleware(AuthGate)

    @surface.websocket('/held')
    async def held(socket: WebSocket):
        await socket.accept()

    client = TestClient(surface)
    for path in ('/held', '/nowhere'):
        with pytest.raises(WebSocketDisconnect) as closed:
            with client.websocket_connect(path):
                pytest.fail(f'{path} accepted the handshake')
        assert closed.value.code == 1000, path
