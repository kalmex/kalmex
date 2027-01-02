"""The real backend on a migration-built database behind real PostgREST and the auth stand-in.

One stack per test session (db/tests/conftest.py: `app_stack`), shared by every test that calls the
backend: the backend process keeps clients and caches per process, so it is pointed at one database
once. Helpers sign people up through the Supabase Auth API shape, create workspaces through the
backend and call routes with a person's own token and active workspace.
"""
from __future__ import annotations

import os
import secrets
import sys
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / 'backend'
PASSWORD = 'correct horse battery staple'
HTTP = httpx.Client(timeout=30)     # pooled: a new httpx client per call costs about half a second


@dataclass
class Person:
    email: str
    token: str
    user_id: str
    refresh: str = ''
    workspaces: dict = field(default_factory=dict)     # name -> id

    @property
    def claims(self) -> dict:
        """The access token's claims (sub, role, session_id ...), as PostgREST hands them to SQL."""
        import base64
        import json
        body = self.token.split('.')[1]
        return json.loads(base64.urlsafe_b64decode(body + '=' * (-len(body) % 4)))


class AppStack:
    def __init__(self, stack, client, main):
        self.stack, self.client, self.main = stack, client, main
        self.admin_token = os.environ['ADMIN_TOKEN']

    # ---- accounts (the Supabase Auth API, as the web app calls it)
    def auth(self, path: str, body: dict | None = None, token: str | None = None, method: str = 'POST',
             params: dict | None = None):
        headers = {'apikey': self.stack.anon_key}
        if token:
            headers['Authorization'] = f'Bearer {token}'
        return HTTP.request(method, f'{self.stack.url}/auth/v1/{path}', json=body, headers=headers,
                            params=params)

    def sign_up(self, email: str | None = None, password: str = PASSWORD) -> Person:
        email = (email or f'p-{uuid.uuid4().hex[:10]}@example.com').lower()
        r = self.auth('signup', {'email': email, 'password': password})
        assert r.status_code == 200, r.text
        body = r.json()
        if 'access_token' not in body:            # confirmations on: the test follows the e-mail
            mail = self.stack.mails_to(email, 'signup')[-1]
            body = self.auth('verify', {'type': 'signup', 'token_hash': mail['token_hash']}).json()
        return Person(email, body['access_token'], body['user']['id'], body.get('refresh_token', ''))

    def log_in(self, email: str, password: str = PASSWORD) -> Person:
        # Through the backend's sign-in route, as the web app signs in
        r = self.call('POST', '/auth/password', json={'email': email, 'password': password})
        assert r.status_code == 200, r.text
        b = r.json()
        return Person(email, b['access_token'], b['user']['id'], b.get('refresh_token', ''))

    # ---- the backend
    def headers(self, token: str | None, workspace: str | None = None, extra: dict | None = None) -> dict:
        h = {}
        if token:
            h['Authorization'] = f'Bearer {token}'
        if workspace:
            h['X-Kalmex-Workspace'] = workspace
        h.update(extra or {})
        return h

    def call(self, method: str, path: str, token: str | None = None, workspace: str | None = None, **kw):
        headers = self.headers(token, workspace, kw.pop('headers', None))
        return self.client.request(method, path, headers=headers, **kw)

    def rpc(self, name: str, person: Person, workspace: str | None = None, **params):
        """Call a retained database function with the test person's actual database rights."""
        headers = self.headers(person.token, workspace, {'apikey': self.stack.anon_key})
        return HTTP.post(f'{self.stack.url}/rest/v1/rpc/{name}', headers=headers, json=params)

    def new_workspace(self, person: Person, name: str) -> str:
        r = self.call('POST', '/workspaces', person.token, json={'name': name})
        assert r.status_code == 201, r.text
        person.workspaces[name] = r.json()['id']
        return r.json()['id']

    def owner_with_workspace(self, name: str | None = None) -> tuple[Person, str]:
        p = self.sign_up()
        ws = self.new_workspace(p, name or f'Business {secrets.token_hex(3)}')
        return p, ws


def start(cluster, quiet=lambda *_: None):
    """Build the database, start PostgREST and the gateway, import the backend pointed at them."""
    from db import migrate
    from db.smoke.stack import Stack, postgrest_bin
    exe = postgrest_bin()
    if not exe:
        return None
    name = 'kalmex_app'
    cluster.create_db(name)
    migrate.apply_release(cluster.dsn(name), shim=True, log=quiet)
    s = Stack(cluster.port, name)
    s.start_postgrest(exe)
    s.start_gateway()
    env = {**s.backend_env(), 'ADMIN_TOKEN': secrets.token_urlsafe(24), 'KALMEX_OPERATOR_ID': 'local-test-operator', 'KALMEX_STRICT_SERVICE_SCOPE': '1',
           'KALMEX_APP_URL': 'http://localhost:5173'}
    old = {k: os.environ.get(k) for k in env}
    os.environ.update(env)
    if str(BACKEND) not in sys.path:
        sys.path.insert(0, str(BACKEND))
    cwd = os.getcwd()
    os.chdir(BACKEND)
    from fastapi.testclient import TestClient
    import main  # the real backend app (its background loops start only in the lifespan, not used here)
    app = AppStack(s, TestClient(main.app), main)
    from services import feature_flags, supabase_client
    other, supabase_client._client = supabase_client._client, None      # of another test server in this process; it gets it back
    assert feature_flags.store.refresh_now(60), feature_flags.store.last_error or 'the switches'      # as main.py does at its start: a first request waits only 1.5 s for them

    def stop():
        supabase_client._client = other
        os.chdir(cwd)
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        s.stop()
        cluster.drop_db(name)
    app.stop = stop
    return app
