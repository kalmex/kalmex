"""The oldest web page the server still serves: an outdated page gets a clear "please update", never an
error, before any other check runs; everything else passes untouched."""
import os

import pytest
from fastapi import Depends, FastAPI, HTTPException, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.testclient import TestClient

from services import app_version as av

SETTINGS = {'KALMEX_MIN_APP_VERSION_WEB': '1.2.0', 'KALMEX_LATEST_APP_VERSION_WEB': '1.3.0'}

@pytest.fixture(autouse=True)
def settings(monkeypatch):
    for k in list(os.environ):
        if k.startswith(('KALMEX_MIN_APP_VERSION', 'KALMEX_LATEST_APP_VERSION')):
            monkeypatch.delenv(k)
    for k, v in SETTINGS.items():
        monkeypatch.setenv(k, v)


def signed_in():
    raise HTTPException(status_code=401, detail='Missing auth token')


@pytest.fixture
def client():
    app = FastAPI()
    from routers import app_version
    app.include_router(app_version.router)

    @app.get('/health')
    def health():
        return {'status': 'ok'}

    @app.get('/tasks')
    def tasks(user=Depends(signed_in)):
        return {'tasks': []}

    @app.get('/public')
    def public():
        return {'ok': True}

    @app.websocket('/ws/chat')
    async def chat(ws: WebSocket):
        await ws.accept()
        await ws.send_json({'hello': True})
        await ws.close()

    app.add_middleware(av.AppVersionGate)
    app.add_middleware(CORSMiddleware, allow_origins=['https://app.example.com'], allow_credentials=True,
                       allow_methods=['*'], allow_headers=['*'])
    return TestClient(app)


def test_versions_are_read_leniently():
    assert av.parse_version('1.2.0') == (1, 2, 0, 0)
    assert av.parse_version('v1.2') == (1, 2, 0, 0)
    assert av.parse_version('1.10.3-beta.2') == (1, 10, 3, 0)
    assert av.parse_version('2.0.1+build.77') == (2, 0, 1, 0)
    assert av.parse_version('1.2.3.4') == (1, 2, 3, 4)
    assert av.parse_version(' 3 ') == (3, 0, 0, 0)
    for bad in ('', None, 'one.two', '1..2', '1.2.3.4.5', 'latest'):
        assert av.parse_version(bad) is None, bad
    assert av.parse_version('1.10.0') > av.parse_version('1.9.9')
    assert av.parse_app_header('Web/1.0.0') == ('web', '1.0.0')
    assert av.parse_app_header('web') is None and av.parse_app_header('') is None


def test_check_says_what_to_do():
    assert av.check('web', '1.0.0')['status'] == 'update_required'
    assert av.check('web', '1.2.0')['status'] == 'update_available'
    assert av.check('web', '1.3.0')['status'] == 'ok'
    assert av.check('windows', '1.0.0')['status'] == 'unknown'
    assert av.check('web', 'garbage')['status'] == 'unknown'
    r = av.check('web', '1.0.0')
    assert r['title'] == 'Please update Kalmex'
    assert '1.0.0' in r['message'] and '1.2.0' in r['message'] and 'Reload the page' in r['message']


def test_without_a_minimum_every_page_passes(monkeypatch):
    for name in SETTINGS:
        monkeypatch.delenv(name)
    assert av.check('web', '0.0.1')['status'] == 'ok'


def test_an_outdated_app_gets_a_clear_please_update_before_sign_in(client):
    r = client.get('/tasks', headers={'X-Kalmex-App': 'web/1.0.0'})
    assert r.status_code == 426
    body = r.json()
    assert body == {'error': 'app_update_required', 'title': 'Please update Kalmex', 'message': body['message'],
                    'platform': 'web', 'version': '1.0.0', 'minimum_version': '1.2.0'}
    assert 'no longer works' in body['message']
    assert r.headers['x-kalmex-min-app-version'] == '1.2.0'
    assert r.headers['cache-control'] == 'no-store'
    # every route answers the same way, signed in or not, any method
    for method, path in (('GET', '/public'), ('POST', '/tasks'), ('GET', '/no/such/route')):
        r = client.request(method, path, headers={'X-Kalmex-App': 'web/1.1.0'})
        assert r.status_code == 426 and r.json()['error'] == 'app_update_required', (method, path)


def test_a_current_app_and_requests_without_the_header_pass_untouched(client):
    assert client.get('/public', headers={'X-Kalmex-App': 'web/1.2.0'}).json() == {'ok': True}
    assert client.get('/public', headers={'X-Kalmex-App': 'web/2.0.0'}).status_code == 200
    assert client.get('/tasks', headers={'X-Kalmex-App': 'web/1.2.0'}).status_code == 401   # the usual answer
    assert client.get('/public').status_code == 200
    # an unreadable version or platform is let through, never blocked
    for header in ('web/latest', 'web', 'blackberry/1.0', '/1.0'):
        assert client.get('/public', headers={'X-Kalmex-App': header}).status_code == 200, header


def test_health_and_the_check_itself_are_never_blocked(client):
    old = {'X-Kalmex-App': 'web/1.0.0'}
    assert client.get('/health', headers=old).status_code == 200
    r = client.get('/app/version-check', headers=old)
    assert r.status_code == 200 and r.json()['status'] == 'update_required'
    r = client.get('/app/version-check?platform=web&version=1.0.0')
    assert r.status_code == 200 and r.json()['status'] == 'update_required'
    assert client.get('/app/version-check?platform=web&version=1.3.0').json()['status'] == 'ok'
    assert client.get('/app/version-check').json()['status'] == 'unknown'


def test_the_browser_can_read_the_answer(client):
    r = client.get('/tasks', headers={'X-Kalmex-App': 'web/1.0.0', 'Origin': 'https://app.example.com'})
    assert r.status_code == 426
    assert r.headers['access-control-allow-origin'] == 'https://app.example.com'
    pre = client.options('/tasks', headers={'Origin': 'https://app.example.com', 'Access-Control-Request-Method': 'GET',
                                            'Access-Control-Request-Headers': 'x-kalmex-app'})
    assert pre.status_code == 200 and 'x-kalmex-app' in pre.headers['access-control-allow-headers'].lower()


def test_the_gate_sits_inside_cors_and_before_the_rest(monkeypatch):
    monkeypatch.setenv('SUPABASE_URL', 'http://127.0.0.1:9')
    monkeypatch.setenv('SUPABASE_SERVICE_ROLE_KEY', 'not-used')
    import main
    names = [m.cls.__name__ for m in main.app.user_middleware]
    assert names.index('CORSMiddleware') + 1 == names.index('AppVersionGate'), names
    # the real app: an outdated app asking for a signed-in route gets 426, not 401
    r = TestClient(main.app).get('/background/jobs', headers={'X-Kalmex-App': 'web/1.0.0'})
    assert r.status_code == 426 and r.json()['minimum_version'] == '1.2.0'
    assert TestClient(main.app).get('/background/jobs', headers={'X-Kalmex-App': 'web/1.2.0'}).status_code == 401
