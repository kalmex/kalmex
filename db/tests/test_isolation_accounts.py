"""Isolation sweep: one account never reads another account's data.

The CI job `isolation` runs every isolation test in the repo (file name with "isolation", or marked
`isolation`), each file in its own process. Session S06 adds the two-workspace suites
(test_workspace_isolation_routes.py, test_isolation_negative_suite.py); this file is the baseline:
two people, each with a business of their own.

Two people sign up through the Supabase Auth API shape and each creates a business (feature 1.2: the
web app sends the sign-in token in the Authorization header and the business in X-Kalmex-Workspace;
a token in the URL is refused). Person A stores data through the app's own
write routes, every value carrying a canary string. Then person B calls every GET route of the real
backend app (no path parameters), and every GET route with one id parameter using the ids A created.
A's canary must never appear in B's answers. A failure names each route that leaked.

A sanity half keeps the sweep honest: A must see the canary on the routes that list A's data, or the
seeding did not work and the sweep would prove nothing.

Runs on a fresh migration-built database behind real PostgREST, like the backend smoke test (needs
PostgreSQL with pgvector and PostgREST; pending without them unless KALMEX_DB_TESTS_REQUIRED=1).
"""
import json
import os
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest

from db import migrate
from db.smoke.stack import Stack, postgrest_bin

pytestmark = pytest.mark.isolation

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / 'backend'
CANARY = 'kalmexcanary' + uuid.uuid4().hex[:12]
PASSWORD = 'correct horse battery staple'
CALL_SECONDS = 60
WORKERS = 2

# Person A writes through these routes (method, path, JSON body); each value carries the canary. {ws} is A's business
# and {cid} the chat the step before created. (S111: the projects and expenses routes went with their screens; the
# business's name and a named chat take their place.)
SEED = [
    ('PATCH', '/workspaces/{ws}', {'name': f'{CANARY} business'}),
    ('POST', '/brain/v2/chats', None),
    ('PATCH', '/chats/{cid}/title', {'title': f'{CANARY} chat'}),
]
# A must see the canary here (proves the seed landed and the sweep can see a leak).
OWN_LISTS = ['/workspaces', '/history/threads']      # the chat list moved from GET /chats (2be3e38e, old chat removal)
# Routes the sweep does not call, each with the reason. Keep this list short: every route here is a
# route nobody checks for leaks.
SKIP = {
    '/system-check/stream': 'an endless event stream',
    '/system-check/run': 'runs the live system probes',
}


@pytest.fixture(scope='module')
def stack(cluster):
    exe = postgrest_bin()
    if not exe:
        if os.getenv('KALMEX_DB_TESTS_REQUIRED') == '1':
            pytest.fail('PostgREST not found (set KALMEX_POSTGREST_BIN)')
        pytest.skip('pending: needs PostgREST (set KALMEX_POSTGREST_BIN)')
    name = 'kalmex_isolation'
    cluster.create_db(name)
    migrate.apply_release(cluster.dsn(name), shim=True, log=lambda *_: None)
    s = Stack(cluster.port, name)
    s.start_postgrest(exe)
    s.start_gateway()
    yield s
    s.stop()
    cluster.drop_db(name)


@pytest.fixture(scope='module')
def app(stack):
    env = stack.backend_env()     # the URL, the anon and service keys and the JWT secret, like Supabase
    env['KALMEX_CONVERSATION_ROLLOUT'] = 'on'     # the chat's routes answer too, so the sweep covers them
    old = {k: os.environ.get(k) for k in env}
    os.environ.update(env)          # no account is "the owner": each is its own scope (nothing reads one)
    sys.path.insert(0, str(BACKEND))
    cwd = os.getcwd()
    os.chdir(BACKEND)
    import main  # the real backend app; background loops start only in the lifespan, not used here
    yield main.app
    os.chdir(cwd)
    for k, v in old.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


def sign_up(app, stack) -> dict:
    email = f'iso-{uuid.uuid4().hex[:10]}@example.com'
    r = httpx.post(stack.url + '/auth/v1/signup', json={'email': email, 'password': PASSWORD},
                   headers={'apikey': stack.anon_key}, timeout=30)
    assert r.status_code == 200, r.text
    person = {'token': r.json()['access_token'], 'id': r.json()['user']['id'], 'ws': None}
    status, text, _ = call(app, 'POST', '/workspaces', person, {'name': 'Isolation ' + email[4:10]})
    assert status == 201, f'creating the business failed: {status} {text[:200]}'
    person['ws'] = json.loads(text)['id']
    return person


def call(app, method: str, path: str, person: dict, body=None):
    """One request through the real app, as this person in their business (the Authorization and
    X-Kalmex-Workspace headers, as the web app sends them). Returns (status, text, seconds); status 0 =
    no answer within CALL_SECONDS."""
    from fastapi.testclient import TestClient
    out = {}
    headers = {'Authorization': f"Bearer {person['token']}"}
    if person.get('ws'):
        headers['X-Kalmex-Workspace'] = person['ws']

    def run():
        client = TestClient(app, raise_server_exceptions=False)   # no `with`: the lifespan never starts
        try:
            r = client.request(method, path, json=body, headers=headers)
            out['r'] = (r.status_code, r.text)
        except Exception as exc:      # a crash inside a route is not a leak; record it
            out['r'] = (599, f'{type(exc).__name__}: {exc}')
    t0 = time.time()
    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(CALL_SECONDS)
    return (*out.get('r', (0, 'no answer')), time.time() - t0)


_SERVED: dict = {}
STREAM_SECONDS = 20


def call_stream(app, path: str, person: dict):
    """A GET route that declares an event stream (S123 - LIVE-L2: `response_class` a StreamingResponse, such as
    GET /brain/v2/live): it answers and then stays open, so it is opened on a served copy of the app, as a tab opens it,
    and its status and everything up to its first data frame are what the sweep checks for a leak. Returns (status,
    text, seconds); status 0 = no first frame within STREAM_SECONDS."""
    from db.tests import chat_fakes
    if 'server' not in _SERVED:
        _SERVED['server'] = chat_fakes.serve(app)
    headers = {'Authorization': f"Bearer {person['token']}"}
    if person.get('ws'):
        headers['X-Kalmex-Workspace'] = person['ws']
    t0, text = time.time(), ''
    try:
        with httpx.Client(base_url=_SERVED['server'].url, timeout=STREAM_SECONDS) as client:
            with client.stream('GET', path, headers=headers) as r:
                if r.status_code != 200:
                    return r.status_code, r.read().decode('utf-8', 'replace'), time.time() - t0
                for chunk in r.iter_text():
                    text += chunk
                    if 'data:' in text and '\n\n' in text[text.index('data:'):]:
                        return r.status_code, text, time.time() - t0
                    if time.time() - t0 > STREAM_SECONDS:
                        break
    except httpx.HTTPError:
        pass
    return 0, text or 'no first frame', time.time() - t0


def streams(app) -> set:
    """The GET routes that declare an event stream (their response class is a StreamingResponse)."""
    from fastapi.routing import APIRoute
    from starlette.responses import StreamingResponse
    return {r.path for r in app.routes if isinstance(r, APIRoute) and 'GET' in r.methods
            and isinstance(r.response_class, type) and issubclass(r.response_class, StreamingResponse)}


def routes(app):
    from fastapi.routing import APIRoute
    plain, by_id = [], []
    for r in app.routes:
        if not isinstance(r, APIRoute) or 'GET' not in r.methods or r.path in SKIP:
            continue
        params = r.path.count('{')
        if params == 0:
            plain.append(r.path)
        elif params == 1:
            by_id.append(r.path)
    return sorted(set(plain)), sorted(set(by_id))


def ids_in(value, out: set):
    if isinstance(value, dict):
        for k, v in value.items():
            if k in ('id', 'uuid') or k.endswith('_id'):
                if isinstance(v, (str, int)) and str(v):
                    out.add(str(v))
            ids_in(v, out)
    elif isinstance(value, list):
        for v in value:
            ids_in(v, out)
    return out


@pytest.fixture(scope='module')
def people(app, stack):
    a, b = sign_up(app, stack), sign_up(app, stack)
    created = set()
    named = {'ws': a['ws']}
    for method, path, body in SEED:
        path = path.format(**named)
        status, text, _ = call(app, method, path, a, body)
        # a create answers 201 since the chat screen's route (763b8006: POST /brain/v2/chats), every other seed 200
        want = 201 if method == 'POST' else 200
        assert status == want, f'seeding {method} {path} as person A failed: {status} (wanted {want}) {text[:300]}'
        try:
            answer = json.loads(text)
            ids_in(answer, created)
            if isinstance(answer, dict) and answer.get('conversation_id'):
                named['cid'] = answer['conversation_id']
                created.add(answer['conversation_id'])
        except ValueError:
            pass
    created.discard(a['id'])
    created.discard(a['ws'])
    return a, b, sorted(created)


def test_seeded_data_is_visible_to_its_own_account(app, people):
    a, _, _ = people
    missing = [p for p in OWN_LISTS if CANARY not in call(app, 'GET', p, a)[1]]
    assert not missing, f'person A cannot see its own data on {missing}: the sweep would prove nothing'


def test_no_route_shows_one_account_the_data_of_another(app, people):
    a, b, created = people
    plain, by_id = routes(app)
    calls = [(path, path, 'list') for path in plain]
    for template in by_id:
        for value in created:
            path = template[:template.index('{')] + value + template[template.index('}') + 1:]
            calls.append((template, path, 'id'))
    t0 = time.time()
    streaming = streams(app)
    with ThreadPoolExecutor(WORKERS) as pool:
        answers = list(pool.map(lambda c: (c, call_stream(app, c[1], b) if c[0] in streaming
                                           else call(app, 'GET', c[1], b)), calls))
    if 'server' in _SERVED:
        _SERVED.pop('server').stop()
    leaks, silent, slow = [], set(), []
    for (template, path, kind), (status, text, seconds) in answers:
        if status == 0:
            silent.add(template)
        elif CANARY in text:
            leaks.append(f'GET {template}' + (" with person A's id" if kind == 'id' else '') + f' (status {status})')
        if seconds > 10:
            slow.append(f'{template} {seconds:.0f}s')
    print(f'\n[isolation] {len(calls)} calls as person B over {len(plain)} list routes and {len(by_id)} id routes '
          f'({len(created)} ids of person A) in {time.time() - t0:.0f}s; skipped by rule: {len(SKIP)}; '
          f'slow: {slow or "none"}; no answer within {CALL_SECONDS}s: {sorted(silent) or "none"}')
    assert not leaks, ("LEAK: person B received person A's data from " + '; '.join(sorted(set(leaks))))
    assert not silent, f'routes gave no answer, so they were not checked for leaks: {sorted(silent)}'
