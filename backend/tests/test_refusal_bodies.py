"""Every route of the app refuses with a code, never words (lines and rules slice 1, fix round 2).

A middleware of this test reads every error response the app sends. The routes come from the app object itself (not
a file list), and each is driven into refusals: signed out, signed in with a body it cannot use, signed in with
ids that name nothing, and with the database and the outside world out of reach. An error body passes when it is a
JSON object whose `code` has a line in the shared selection (frontend/src/shell/backend/refusalKeys.json) and that
holds no sentence anywhere (a string with a space is a sentence; ids, codes and numbers are not).
"""
import json
import re
import socket
import uuid
from pathlib import Path

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
CATALOGUE = json.loads((ROOT / 'frontend/src/shell/backend/refusalKeys.json').read_text(encoding='utf-8'))
CODES = {code.rsplit(':', 1)[-1] for code in CATALOGUE if not code.startswith('auth:')}
WS = str(uuid.uuid4())


def words_in(value, where='body'):
    """Every sentence in a body, with where it sits."""
    if isinstance(value, str):
        return [where] if re.search(r'\s', value) else []
    if isinstance(value, dict):
        return [w for k, v in value.items() for w in words_in(v, f'{where}.{k}')]
    if isinstance(value, list):
        return [w for i, v in enumerate(value) for w in words_in(v, f'{where}[{i}]')]
    return []


class BodyCheck:
    """The test-time middleware: it keeps every error response the app sends."""

    def __init__(self, app):
        self.app = app
        self.seen = []

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        state = {'status': 0, 'body': b'', 'type': ''}

        async def keep(message):
            if message['type'] == 'http.response.start':
                state['status'] = message['status']
                state['type'] = dict(message.get('headers') or []).get(b'content-type', b'').decode()
            elif message['type'] == 'http.response.body':
                state['body'] += message.get('body', b'')
                if not message.get('more_body') and state['status'] >= 400:
                    self.seen.append((scope['method'], scope['path'], state['status'], state['type'], state['body']))
            await send(message)
        return await self.app(scope, receive, keep)


@pytest.fixture
def driven(monkeypatch):
    import sys
    from services import auth, security_rates
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from db.tools.route_inventory import load_app

    # nothing leaves this machine: a connection to anything but this machine is refused
    real_connect = socket.socket.connect

    def local_only(self, address):
        host = address[0] if isinstance(address, tuple) else str(address)
        if host not in ('127.0.0.1', 'localhost', '::1'):
            raise ConnectionRefusedError('outside requests are refused in this test')
        return real_connect(self, address)
    monkeypatch.setattr(socket.socket, 'connect', local_only)
    names = ('SUPABASE_URL', 'SUPABASE_SERVICE_ROLE_KEY', 'SUPABASE_ANON_KEY', 'ANTHROPIC_API_KEY')
    for name in names:
        monkeypatch.delenv(name, raising=False)
    # the real app through the route inventory's one loader of it (a wrapper of the old entry module, never a new
    # import of it); the stand-in addresses that loader sets are taken away again, and the test's end restores all
    app = load_app()
    for name in names:
        monkeypatch.delenv(name, raising=False)

    who = auth.Principal(person_id=str(uuid.uuid4()), access_token='test-token', workspace_id=WS, role='owner',
                         aal='aal2', email='refusal-test@example.test')

    async def signed_in(raw, workspace):
        if raw != 'test-token':
            raise auth.AuthError(401, 'invalid_token', 'The sign-in could not be read')
        return who
    monkeypatch.setattr(auth, 'authenticate', signed_in)
    monkeypatch.setattr(auth, 'authenticate_passive', signed_in)
    monkeypatch.setattr(auth, 'object_exists', lambda *a, **k: True)

    async def never_limited(*a, **k):
        return False
    monkeypatch.setattr(security_rates, 'edge_limited', never_limited)
    check = BodyCheck(app)
    return app, check, TestClient(check, raise_server_exceptions=False)


def routes(app):
    for route in app.routes:
        if isinstance(route, APIRoute):
            for method in sorted(route.methods - {'HEAD', 'OPTIONS'}):
                yield method, route.path


def filled(path):
    return re.sub(r'\{[^}]+\}', lambda m: str(uuid.uuid4()), path)


def test_every_route_refuses_with_a_code_and_never_words(driven):
    app, check, client = driven
    found = list(routes(app))
    assert len(found) > 100, len(found)          # the routes are read from the app, not from a list
    signed = {'Authorization': 'Bearer test-token', 'X-Kalmex-Workspace': WS}
    for method, path in found:
        url = filled(path)
        for headers, body in (({}, None), ({'Authorization': 'Bearer not-a-token'}, None), (signed, None),
                              (signed, {'unexpected': 'x'}), (signed, [])):
            kw = {'headers': headers}
            if method in ('POST', 'PUT', 'PATCH', 'DELETE') and body is not None:
                kw['json'] = body
            try:
                client.request(method, url, timeout=10, **kw)
            except Exception:                    # noqa: BLE001 - a route that cannot even answer is read below
                pass
    assert len(check.seen) > len(found), len(check.seen)
    bad = []
    for method, path, status, kind, raw in check.seen:
        try:
            body = json.loads(raw or b'null')
        except ValueError:
            bad.append(f'{method} {path} {status}: not JSON: {raw[:80]!r}')
            continue
        if not isinstance(body, dict):
            bad.append(f'{method} {path} {status}: not an object')
            continue
        if body.get('code') not in CODES:
            bad.append(f'{method} {path} {status}: code {body.get("code")!r} has no line in the shared selection')
        for where in words_in(body):
            bad.append(f'{method} {path} {status}: words in {where}')
    assert not bad, f'{len(bad)} refusals send words or an unknown code:\n' + '\n'.join(sorted(set(bad))[:80])


def test_the_check_catches_words_in_a_body():
    # a router that sends words is red (the delta check's plant): the same check over a body with a sentence
    assert words_in({'detail': 'This could not be done, try again later', 'code': 'request_invalid'}) == ['body.detail']
    assert words_in({'detail': 'request_invalid', 'code': 'request_invalid', 'fields': [{'loc': ['body', 'x']}]}) == []
