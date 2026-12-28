"""Go / no-go test 5 of feature 1.2: bad tokens.

Expired, tampered (payload changed, signature changed, "none" algorithm, another project's secret),
not a person's token (the anonymous and service keys), signed out, a business the person does not
belong to (and a malformed one), and a perfectly valid token placed in the URL query string instead
of the Authorization header - on every route of the inventory, HTTP and WebSocket.

Pass: every attempt refused with 401 or 403; 0 routes accept a token from the URL.
"""
import base64
import json
import secrets
import time
import uuid

import pytest

from db.tools.route_inventory import inventory
from db.tools.route_inventory import fill_path


def b64(data: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip('=')


@pytest.fixture(scope='module')
def people(app_stack):
    s = app_stack
    a, wa = s.owner_with_workspace('Tokens A')
    b, wb = s.owner_with_workspace('Tokens B')
    return s, a, wa, b, wb


def claims_of(s, token):
    return s.stack.verify(token)


def test_bad_tokens_are_refused(people):
    s, a, wa, b, wb = people
    good = claims_of(s, b.token)
    now = int(time.time())
    head, body, sig = b.token.split('.')
    import jwt
    cases = {
        'expired': s.stack.sign({**good, 'iat': now - 7200, 'exp': now - 3600}, hours=-1),
        'payload changed (another person), old signature': f'{head}.{b64({**good, "sub": a.user_id})}.{sig}',
        'signature changed': f'{head}.{body}.{sig[:-4]}AAAA',
        'algorithm none': f'{b64({"alg": "none", "typ": "JWT"})}.{body}.',
        'another project secret': jwt.encode(good, secrets.token_urlsafe(32), algorithm='HS256'),
        'anonymous key': s.stack.anon_key,
        'service key': s.stack.service_key,
        'garbage': 'not-a-token',
        'no session id': s.stack.sign({k: v for k, v in good.items() if k != 'session_id'}),
        'unknown session': s.stack.sign({**good, 'session_id': str(uuid.uuid4())}),
    }
    results = {}
    for label, token in cases.items():
        r = s.call('GET', '/background/jobs', token, wb)
        results[label] = r.status_code
    print('\n[tokens] ' + json.dumps(results))
    assert all(v == 401 for v in results.values()), results

    # a business the person does not belong to, and a malformed one
    assert s.call('GET', '/background/jobs', b.token, wa).status_code == 403
    assert s.call('GET', '/background/jobs', b.token, 'not-a-uuid').status_code == 403
    assert s.call('GET', '/background/jobs', b.token, str(uuid.uuid4())).status_code == 403
    # the good token itself still works
    assert s.call('GET', '/background/jobs', b.token, wb).status_code == 200


def test_no_route_accepts_a_token_from_the_url(people):
    s, a, wa, b, wb = people
    from fastapi.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect
    client = TestClient(s.main.app, raise_server_exceptions=False)
    routes = inventory(s.main.app)
    accepted, checked = [], 0
    for entry in routes:
        path = entry['path']
        for p in entry['path_params']:
            path = fill_path(path, p, str(uuid.uuid4()))
        for name in ('token', 'access_token', 'jwt', 'apikey'):
            url = f'{path}?{name}={b.token}'
            checked += 1
            if entry['method'] == 'WS':
                try:
                    with client.websocket_connect(url, subprotocols=['kalmex.v1']):
                        accepted.append(f'WS {url[:60]}')
                except WebSocketDisconnect as e:
                    if e.code != 4401:
                        accepted.append(f'WS {entry["path"]} closed with {e.code}')
                except Exception:  # noqa: BLE001 - refused before the handshake completed
                    pass
                continue
            r = client.request(entry['method'], url)
            if r.status_code != 401 or r.json().get('code') != 'token_in_url':
                accepted.append(f'{entry["method"]} {entry["path"]} ?{name}= -> {r.status_code}')
    print(f'\n[tokens] URL-token attempts: {checked} on {len(routes)} routes; accepted: {len(accepted)}')
    assert not accepted, accepted[:20]


def test_signed_out_token_is_refused(people):
    s = people[0]
    p, ws = s.owner_with_workspace('Tokens C')
    assert s.call('GET', '/background/jobs', p.token, ws).status_code == 200
    assert s.auth('logout', token=p.token, params={'scope': 'local'}).status_code == 204
    r = s.call('GET', '/background/jobs', p.token, ws)
    assert r.status_code == 401 and r.json()['code'] == 'session_ended'
