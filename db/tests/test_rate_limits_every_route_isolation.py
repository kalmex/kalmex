"""Feature 12.1: every workspace route has the rate limit (generated from the route inventory).

The independent check of S11 planted "a route skips the rate limit" and no test saw it (VERIFY.md, V3).
This one does, without any timing: with the business limit at 3 requests a minute, the business uses up its
minute, then sends one request to EVERY workspace route of the inventory (db/tools/route_inventory.py, built
from the app itself, so a new route is in it the moment it exists), HTTP and WebSocket. Each must be refused
with 429 (a socket: closed with 4429) before anything of the route runs; the limit runs before the object
check, so an unknown path id still answers 429, not 404. If the one-minute window turns over during the
sweep, the minute is used up again and the route asked once more: a route counts as missing the limit only
when it answers something else twice, right after the limit was reached.

Report: docs/evidence/s11/test-12.1-2b-every-route-limited.json (with KALMEX_EVIDENCE_DIR).
"""
from __future__ import annotations

import time
import uuid

import pytest

from db.tests.s11_evidence import write
from db.tools.route_inventory import fill_path

pytestmark = pytest.mark.isolation
LIMIT = 3
CHEAP = '/background/settings'


def test_every_workspace_route_answers_429_over_the_limit(app_stack, monkeypatch):
    from starlette.websockets import WebSocketDisconnect
    from db.tools.route_inventory import inventory
    from fastapi.testclient import TestClient
    s = app_stack
    monkeypatch.setenv('KALMEX_RATE_LIMITS', '1')
    monkeypatch.setenv('KALMEX_RATE_BUSINESS_RPM', str(LIMIT))
    monkeypatch.setenv('KALMEX_RATE_PERSON_RPM', str(LIMIT))
    person, ws = s.owner_with_workspace('Every route limited')
    headers = {'Authorization': f'Bearer {person.token}', 'X-Kalmex-Workspace': ws}
    client = TestClient(s.main.app, raise_server_exceptions=False)
    routes = [e for e in inventory(s.main.app) if e['kind'] == 'workspace']

    def use_up_the_minute():
        for _ in range(LIMIT + 2):
            r = client.get(CHEAP, headers=headers)
            if r.status_code == 429:
                return True
        return False

    def ask(entry) -> object:
        path = entry['path']
        for p in entry['path_params']:
            path = fill_path(path, p, str(uuid.uuid4()))
        if entry['method'] == 'WS':
            try:
                with client.websocket_connect(path, subprotocols=['kalmex.v1', f'kalmex.bearer.{person.token}',
                                                                  f'kalmex.workspace.{ws}']) as sock:
                    sock.close()
                    return 'accepted'
            except WebSocketDisconnect as e:
                return e.code
            except Exception as e:  # noqa: BLE001 - a refused handshake surfaces differently per route
                return type(e).__name__
        kw = {'json': {}} if entry['method'] in ('POST', 'PUT', 'PATCH') else {}
        return client.request(entry['method'], path, headers=headers, **kw).status_code

    t0 = time.time()
    assert use_up_the_minute(), 'the business limit never answered 429'
    missing, answers = [], {}
    for entry in routes:
        got = ask(entry)
        if got not in (429, 4429):
            assert use_up_the_minute()          # the window may have turned over: use it up and ask again
            got = ask(entry)
        answers[f"{entry['method']} {entry['path']}"] = got
        if got not in (429, 4429):
            missing.append(f"{entry['method']} {entry['path']}: {got}")
    report = {'limit_per_minute': LIMIT, 'workspace_routes': len(routes),
              'http_routes': sum(1 for e in routes if e['method'] != 'WS'),
              'websockets': sum(1 for e in routes if e['method'] == 'WS'),
              'answered_429': sum(1 for v in answers.values() if v in (429, 4429)),
              'without_the_limit': missing, 'seconds': round(time.time() - t0, 1)}
    # the model router's routes (S10; POST /ai/run went with the job types in S10 - MODEL-SELECTOR-M3)
    ai = {k: v for k, v in answers.items() if k.split(' ', 1)[1].startswith('/ai/')}
    report['model_router_routes'] = ai
    write('test-12.1-2b-every-route-limited.json', report)
    # the inventory found the app's routes (S111: 126 workspace routes after the imported product's were cut; over
    # 300 before), so the check below cannot pass on an empty list
    assert len(routes) >= 119, report
    assert not missing, missing
    assert 'POST /ai/run' not in ai and len(ai) >= 7 and all(v == 429 for v in ai.values()), ai
