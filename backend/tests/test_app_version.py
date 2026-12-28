"""The phone app's minimum version: an outdated app gets a clear "please update", never an
error, before any other check runs; everything else passes untouched."""
import os

import pytest
from fastapi import Depends, FastAPI, HTTPException, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.testclient import TestClient

from services import app_version as av

SETTINGS = {'KALMEX_MIN_APP_VERSION_IOS': '1.2.0', 'KALMEX_MIN_APP_VERSION_ANDROID': '1.2.0',
            'KALMEX_LATEST_APP_VERSION_IOS': '1.3.0',
            'KALMEX_APP_UPDATE_URL_IOS': 'https://apps.apple.com/app/kalmex/id000000000',
            'KALMEX_APP_UPDATE_URL_ANDROID': 'https://play.google.com/store/apps/details?id=com.kalmex.app'}


@pytest.fixture(autouse=True)
def settings(monkeypatch):
    for k in list(os.environ):
        if k.startswith(('KALMEX_MIN_APP_VERSION', 'KALMEX_LATEST_APP_VERSION', 'KALMEX_APP_UPDATE_URL')):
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
    assert av.parse_app_header('iOS/1.0.0') == ('ios', '1.0.0')
    assert av.parse_app_header('ios') is None and av.parse_app_header('') is None


def test_check_says_what_to_do():
    assert av.check('ios', '1.0.0')['status'] == 'update_required'
    assert av.check('ios', '1.2.0')['status'] == 'update_available'
    assert av.check('ios', '1.3.0')['status'] == 'ok'
    assert av.check('android', '1.1.9')['status'] == 'update_required'
    assert av.check('web', '0.0.1')['status'] == 'ok'                      # no minimum for the web
    assert av.check('windows', '1.0.0')['status'] == 'unknown'
    assert av.check('ios', 'garbage')['status'] == 'unknown'
    r = av.check('ios', '1.0.0')
    assert r['title'] == 'Please update Kalmex'
    assert '1.0.0' in r['message'] and '1.2.0' in r['message'] and 'App Store' in r['message']
    assert r['update_url'] == SETTINGS['KALMEX_APP_UPDATE_URL_IOS']
    assert 'Google Play' in av.check('android', '1.0')['message']


def test_an_outdated_app_gets_a_clear_please_update_before_sign_in(client):
    r = client.get('/tasks', headers={'X-Kalmex-App': 'ios/1.0.0'})
    assert r.status_code == 426
    body = r.json()
    assert body == {'error': 'app_update_required', 'title': 'Please update Kalmex', 'message': body['message'],
                    'platform': 'ios', 'version': '1.0.0', 'minimum_version': '1.2.0',
                    'update_url': SETTINGS['KALMEX_APP_UPDATE_URL_IOS'], 'lang': 'en'}
    assert 'no longer works' in body['message']
    assert r.headers['x-kalmex-min-app-version'] == '1.2.0'
    assert r.headers['cache-control'] == 'no-store'
    # in the app's language: Hebrew words for a Hebrew app (right to left on the screen)
    r = client.get('/tasks', headers={'X-Kalmex-App': 'ios/1.0.0', 'Accept-Language': 'he-IL,he;q=0.9,en;q=0.5'})
    assert r.status_code == 426 and r.json()['lang'] == 'he' and r.headers['content-language'] == 'he'
    assert 'נא לעדכן' in r.json()['title'] and '1.2.0' in r.json()['message']
    r = client.get('/app/version-check?platform=android&version=1.0.0&lang=he')
    assert r.json()['lang'] == 'he' and 'Google Play' in r.json()['message']
    assert client.get('/app/version-check?platform=ios&version=1.0.0&lang=fr').json()['lang'] == 'en'
    # every route answers the same way, signed in or not, any method
    for method, path in (('GET', '/public'), ('POST', '/tasks'), ('GET', '/no/such/route')):
        r = client.request(method, path, headers={'X-Kalmex-App': 'android/1.1.0'})
        assert r.status_code == 426 and r.json()['error'] == 'app_update_required', (method, path)


def test_a_current_app_and_requests_without_the_header_pass_untouched(client):
    assert client.get('/public', headers={'X-Kalmex-App': 'ios/1.2.0'}).json() == {'ok': True}
    assert client.get('/public', headers={'X-Kalmex-App': 'ios/2.0.0'}).status_code == 200
    assert client.get('/tasks', headers={'X-Kalmex-App': 'ios/1.2.0'}).status_code == 401   # the usual answer
    assert client.get('/public').status_code == 200
    assert client.get('/public', headers={'X-Kalmex-App': 'web/0.0.1'}).status_code == 200
    # an unreadable version or platform is let through, never blocked
    for header in ('ios/latest', 'ios', 'blackberry/1.0', '/1.0'):
        assert client.get('/public', headers={'X-Kalmex-App': header}).status_code == 200, header


def test_health_and_the_check_itself_are_never_blocked(client):
    old = {'X-Kalmex-App': 'ios/1.0.0'}
    assert client.get('/health', headers=old).status_code == 200
    r = client.get('/app/version-check', headers=old)
    assert r.status_code == 200 and r.json()['status'] == 'update_required'
    r = client.get('/app/version-check?platform=android&version=1.0.0')
    assert r.status_code == 200 and r.json()['status'] == 'update_required'
    assert r.json()['update_url'] == SETTINGS['KALMEX_APP_UPDATE_URL_ANDROID']
    assert client.get('/app/version-check?platform=ios&version=1.3.0').json()['status'] == 'ok'
    assert client.get('/app/version-check').json()['status'] == 'unknown'


def test_the_browser_can_read_the_answer(client):
    r = client.get('/tasks', headers={'X-Kalmex-App': 'web/0.1.0', 'Origin': 'https://app.example.com'})
    assert r.status_code == 200 or r.status_code == 401        # web has no minimum here
    os.environ['KALMEX_MIN_APP_VERSION_WEB'] = '2.0.0'
    try:
        r = client.get('/tasks', headers={'X-Kalmex-App': 'web/1.0.0', 'Origin': 'https://app.example.com'})
        assert r.status_code == 426
        assert r.headers['access-control-allow-origin'] == 'https://app.example.com'
        pre = client.options('/tasks', headers={'Origin': 'https://app.example.com', 'Access-Control-Request-Method': 'GET',
                                                'Access-Control-Request-Headers': 'x-kalmex-app'})
        assert pre.status_code == 200 and 'x-kalmex-app' in pre.headers['access-control-allow-headers'].lower()
        assert 'Reload the page' in r.json()['message']
    finally:
        del os.environ['KALMEX_MIN_APP_VERSION_WEB']


def test_an_outdated_app_socket_gets_the_same_answer_to_its_handshake(client):
    from starlette.testclient import WebSocketDenialResponse
    with pytest.raises(WebSocketDenialResponse) as denied:
        with client.websocket_connect('/ws/chat', headers={'X-Kalmex-App': 'ios/1.0.0'}) as ws:
            ws.receive_json()
    assert denied.value.status_code == 426
    assert denied.value.json()['error'] == 'app_update_required'
    with client.websocket_connect('/ws/chat', headers={'X-Kalmex-App': 'ios/1.2.0'}) as ws:
        assert ws.receive_json() == {'hello': True}


def test_without_handshake_answers_the_socket_closes_with_a_clear_code():
    import asyncio
    sent = []

    async def inner(scope, receive, send):
        raise AssertionError('the outdated app reached the app')

    async def receive():
        return {'type': 'websocket.connect'}

    async def send(message):
        sent.append(message)
    scope = {'type': 'websocket', 'path': '/ws/chat', 'headers': [(b'x-kalmex-app', b'android/1.0.0')]}
    asyncio.run(av.AppVersionGate(inner)(scope, receive, send))
    assert sent == [{'type': 'websocket.accept'},
                    {'type': 'websocket.close', 'code': 4426, 'reason': 'app_update_required'}]


def test_the_gate_sits_inside_cors_and_before_the_rest(monkeypatch):
    monkeypatch.setenv('SUPABASE_URL', 'http://127.0.0.1:9')
    monkeypatch.setenv('SUPABASE_SERVICE_ROLE_KEY', 'not-used')
    import main
    names = [m.cls.__name__ for m in main.app.user_middleware]
    assert names.index('CORSMiddleware') + 1 == names.index('AppVersionGate'), names
    # the real app: an outdated app asking for a signed-in route gets 426, not 401
    r = TestClient(main.app).get('/background/jobs', headers={'X-Kalmex-App': 'ios/1.0.0'})
    assert r.status_code == 426 and r.json()['minimum_version'] == '1.2.0'
    assert TestClient(main.app).get('/background/jobs', headers={'X-Kalmex-App': 'ios/1.2.0'}).status_code == 401


def _web_settings(monkeypatch):
    """The settings the web start now demands first (fake names, no real service behind them)."""
    for name, value in {'SUPABASE_URL': 'http://127.0.0.1:9', 'SUPABASE_SERVICE_ROLE_KEY': 'test-service',
                        'SUPABASE_ANON_KEY': 'test-anon', 'ALLOWED_ORIGIN': 'http://127.0.0.1:5173',
                        'KALMEX_OPERATOR_ID': 'test-operator',
                        'KALMEX_VAULT_KEYS': '2026-12:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA='}.items():
        monkeypatch.setenv(name, value)


def test_railway_lifespan_stops_before_background_start(monkeypatch):
    import asyncio
    import logging
    from unittest.mock import Mock
    import main
    from services import security_rates

    log = Mock()
    monkeypatch.setattr(logging.getLogger(security_rates.__name__), 'error', log)

    async def start():
        async with main._lifespan_body(None):
            pytest.fail('Startup must stop before tasks run')
    monkeypatch.setenv('RAILWAY_ENVIRONMENT_NAME', 'fake')
    monkeypatch.delenv('KALMEX_TRUST_PROXY', raising=False)
    _web_settings(monkeypatch)
    with pytest.raises(RuntimeError, match='KALMEX_TRUST_PROXY'):
        asyncio.run(start())
    assert 'KALMEX_TRUST_PROXY' in log.call_args.args[1]
