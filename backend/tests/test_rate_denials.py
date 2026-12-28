"""Denial admission cannot transfer access or rate limits between businesses."""
import asyncio
import base64
import json
from pathlib import Path
import sys
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services.rate_denials import Denials
from services.rate_limits import Verdict


def token(exp=200, person='a'):
    payload = base64.urlsafe_b64encode(json.dumps({'exp': exp, 'sub': person}).encode()).decode().rstrip('=')
    return 'header.' + payload + '.signature'


def cache():
    now = [100.0]
    return Denials(capacity=2, clock=lambda: now[0], wall=lambda: now[0]), now


def test_denials_are_bound_to_exact_token_and_business():
    c, _ = cache()
    c.remember(token(), 'A', Verdict(True, 'business', 20), 100)
    assert c.get(token(), 'A') == ('business', 19)
    assert c.get(token(), 'B') is None, 'denial leaked across businesses'
    assert c.get(token(person='b'), 'A') is None, 'denial leaked across tokens'
    assert c.get(token() + 'tampered', 'A') is None
    assert c.get(None, 'A') is None
    assert c.get(token(), None) is None


def test_denials_expire_before_window_and_token_and_account_for_rpc_delay():
    c, now = cache()
    c.remember(token(), 'A', Verdict(True, 'business', 20), 95)
    assert c.get(token(), 'A') == ('business', 14)
    now[0] = 114
    assert c.get(token(), 'A') is None, 'denial outlived counter window'
    c.remember(token(exp=116), 'A', Verdict(True, 'person', 20), 114)
    now[0] = 116
    assert c.get(token(exp=116), 'A') is None, 'denial outlived token'


def test_denials_are_bounded_and_do_not_store_tokens_or_allowances():
    c, _ = cache()
    c.remember(token(), 'A', Verdict(False), 100)
    c.remember('opaque', 'A', Verdict(True, 'business', 20), 100)
    assert not c.entries
    for business in ('A', 'B', 'C'):
        c.remember(token(), business, Verdict(True, 'business', 20), 100)
    assert len(c.entries) == 2
    assert c.get(token(), 'A') is None
    assert token() not in repr(c.entries)


def test_gate_rejects_cached_flood_without_auth_or_counter_and_preserves_other_paths(monkeypatch):
    from fastapi import FastAPI
    from starlette.testclient import TestClient
    from services import auth, rate_limits, rate_denials
    c, now = cache()
    monkeypatch.setattr(rate_denials, 'denials', c)
    monkeypatch.setenv('KALMEX_RATE_LIMITS', '1')
    switched_off = [False]
    monkeypatch.setattr(rate_limits, '_switched_off', lambda ws: switched_off[0])
    calls = []

    async def authenticate(raw, workspace):
        calls.append((raw, workspace))
        raise auth.AuthError(401, 'invalid_token', 'Sign in again')
    monkeypatch.setattr(auth, 'authenticate', authenticate)
    app = FastAPI()
    app.add_middleware(auth.AuthGate)

    @app.get('/background/settings')
    def settings():
        raise AssertionError('denied request reached business data')

    @app.get('/health')
    def health():
        return {'ok': True}

    c.remember(token(), 'A', Verdict(True, 'business', 20), 100)
    headers = {'Authorization': 'Bearer ' + token(), 'X-Kalmex-Workspace': 'A'}
    with TestClient(app) as client:
        for _ in range(50):
            response = client.get('/background/settings', headers=headers)
            assert response.status_code == 429
            assert response.headers['retry-after'] == '19'
        assert calls == [], 'cached flood consumed authentication capacity'
        assert client.get('/health', headers=headers).status_code == 200
        assert client.get('/background/settings?token=bad', headers=headers).status_code == 401
        assert client.get('/background/settings', headers={**headers, 'X-Kalmex-Workspace': 'B'}).status_code == 401
        assert client.get('/background/settings', headers={**headers, 'Authorization': 'Bearer ' + token(person='b')}).status_code == 401
        assert len(calls) == 2, 'other business or token bypassed live authorization'
        switched_off[0] = True
        assert client.get('/background/settings', headers=headers).status_code == 401
        switched_off[0] = False
        monkeypatch.setenv('KALMEX_RATE_LIMITS', '0')
        assert client.get('/background/settings', headers=headers).status_code == 401
        monkeypatch.setenv('KALMEX_RATE_LIMITS', '1')
        now[0] = 120
        assert client.get('/background/settings', headers=headers).status_code == 401
        assert len(calls) == 5


def test_route_match_cache_preserves_method_path_parameters_and_route_changes():
    from fastapi import FastAPI
    from services.auth import AuthGate
    app = FastAPI()
    app.router.routes.clear()

    @app.get('/items/{item}')
    def item(item: str):
        return item

    @app.post('/items/{item}')
    def change(item: str):
        return item

    gate = AuthGate(app)
    scope = {'type': 'http', 'method': 'GET', 'path': '/items/A', 'root_path': '', 'app': app}
    route, template, params = gate._match(scope)
    assert template == '/items/{item}' and params == {'item': 'A'}
    params['item'] = 'poison'
    assert gate._match(scope)[2] == {'item': 'A'}, 'cached route parameters were shared with callers'
    assert gate._match({**scope, 'path': '/items/B'})[2] == {'item': 'B'}
    assert gate._match({**scope, 'method': 'POST'})[0] is not route
    assert gate._match({**scope, 'root_path': '/items'})[0] is None
    app.router.routes.remove(route)
    assert gate._match(scope)[0] is None, 'removed route remained cached'

    @app.get('/items/A')
    def new_item():
        return 'new'
    assert gate._match(scope)[1] == '/items/A', 'new route was not matched'


def test_custom_route_matchers_are_never_cached():
    from fastapi import FastAPI
    from starlette.routing import Route, Match
    from services.auth import AuthGate
    allow = [True]

    class DynamicRoute(Route):
        def matches(self, scope):
            return super().matches(scope) if allow[0] else (Match.NONE, {})

    app = FastAPI()
    app.router.routes[:] = [DynamicRoute('/dynamic', lambda request: None)]
    gate = AuthGate(app)
    scope = {'type': 'http', 'method': 'GET', 'path': '/dynamic', 'app': app}
    assert gate._match(scope)[0] is not None
    allow[0] = False
    assert gate._match(scope)[0] is None, 'custom matcher decision was cached'


def test_equal_looking_route_replacement_invalidates_cached_match():
    from fastapi import FastAPI
    from starlette.routing import Route, Match
    from services.auth import AuthGate

    def endpoint(request):
        return None

    class RefusedRoute(Route):
        def matches(self, scope):
            return Match.NONE, {}

    app = FastAPI()
    original = Route('/replace', endpoint)
    replacement = RefusedRoute('/replace', endpoint)
    assert original == replacement  # Starlette equality ignores matcher behavior.
    app.router.routes[:] = [original]
    gate = AuthGate(app)
    scope = {'type': 'http', 'method': 'GET', 'path': '/replace', 'app': app}
    assert gate._match(scope)[0] is original
    app.router.routes[0] = replacement
    assert gate._match(scope)[0] is None, 'equal-looking replacement reused a stale route match'
