"""Helpers of the connection framework's tests: the Google stand-in, the flag, and a person
connecting a Google account the way the web app and the browser do.

    google = standin(app_stack)                         # tools/oauth_standin/google.py, in this process
    enable(app_stack, ws)                               # the feature flag `connections` for one business
    done = connect(app_stack, person, ws, google, 'Sales mailbox', ['mail'], 'sales@example.test')

`connect` makes every step a browser makes: Connect (POST /connections/start), the provider's consent page
(the stand-in's form, one Allow), the provider's redirect to the backend's return address, that route's
redirect to the web app with the answer in the fragment, and the web app's POST /connections/oauth/complete
with the person's own token.
"""
from __future__ import annotations

import json
import os
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import httpx
import psycopg

EVIDENCE = Path(__file__).resolve().parents[2] / 'docs' / 'evidence' / 's23'
BACKEND_URL = 'http://testserver'          # the TestClient's own address: the redirect address points here
APP_URL = 'http://localhost:5173'          # KALMEX_APP_URL of the app stack
CLIENT_ID = 'kalmex-standin.apps.googleusercontent.com'


def standin(s):
    """A running Google stand-in, the backend pointed at it (the platform app's id, secret and addresses)."""
    from tools.oauth_standin.google import GoogleStandIn, serve
    secret = 'standin-' + uuid.uuid4().hex
    google = serve(GoogleStandIn(CLIENT_ID, secret, [f'{BACKEND_URL}/connections/oauth/return']))
    os.environ.update(GOOGLE_OAUTH_CLIENT_ID=CLIENT_ID, GOOGLE_OAUTH_CLIENT_SECRET=secret,
                      KALMEX_BACKEND_URL=BACKEND_URL, KALMEX_GOOGLE_BASE=google.url, KALMEX_APP_URL=APP_URL)
    return google


def stop(google):
    for k in ('GOOGLE_OAUTH_CLIENT_ID', 'GOOGLE_OAUTH_CLIENT_SECRET', 'KALMEX_GOOGLE_BASE'):
        os.environ.pop(k, None)
    google.stop()


def enable(s, *workspaces):
    """The flag `connections` on for these businesses only (other tests of the run are not touched)."""
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("insert into public.kalmex_feature_flags (key, description) values ('connections', "
                  "'feature 5.1: connected accounts') on conflict (key) do nothing")
        for ws in workspaces:
            c.execute('insert into public.kalmex_flag_workspaces (flag_key, workspace_id, is_on) values '
                      "('connections', %s, true) on conflict (flag_key, workspace_id) do update set is_on = true", (ws,))
    from services import feature_flags
    feature_flags.store.refresh_now()


def account(google, email: str, mail=None) -> dict:
    body = {'email': email, 'test_user': True}
    if mail is not None:
        body['mail'] = mail
    return google.admin('POST', 'accounts', json=body)


def consent(google, authorize_url: str, email: str, *, decision='allow', granted=None) -> str:
    """The provider's consent page: the person picks the account and presses Allow (or Cancel). -> the
    address the provider sends the browser back to."""
    page = httpx.get(authorize_url, timeout=20)
    assert page.status_code == 200, page.text[:300]
    query = dict(parse_qsl(urlsplit(authorize_url).query))
    scopes = query['scope'].split()
    form = {**query, 'account': email, 'decision': decision, 'granted': list(scopes if granted is None else granted)}
    r = httpx.post(f'{google.url}/o/oauth2/v2/auth/decide', data=form, timeout=20)
    assert r.status_code == 302, r.text[:300]
    return r.headers['location']


def back_to_the_app(s, provider_redirect: str) -> dict:
    """The backend's return route answers with a redirect to the web app, the answer in the fragment."""
    parts = urlsplit(provider_redirect)
    r = s.client.get(parts.path + '?' + parts.query, follow_redirects=False)
    assert r.status_code == 303, r.text[:300]
    location = r.headers['location']
    assert location.startswith(f'{APP_URL}/connections/return#'), location
    assert '?' not in location.split('#')[0], 'the answer must travel in the fragment only'
    return dict(parse_qsl(location.split('#', 1)[1]))


def connect(s, person, ws, google, label, services, email, *, reconnect=None, decision='allow', granted=None):
    """-> (the complete call's response, seconds from Connect to Connected)."""
    t0 = time.perf_counter()
    if reconnect:
        r = s.call('POST', f'/connections/{reconnect}/reconnect', person.token, ws)
    else:
        r = s.call('POST', '/connections/start', person.token, ws,
                   json={'provider': 'google', 'label': label, 'services': services})
    assert r.status_code == 200, r.text
    answer = back_to_the_app(s, consent(google, r.json()['authorize_url'], email, decision=decision, granted=granted))
    done = s.call('POST', '/connections/oauth/complete', person.token, ws, json=answer)
    return done, time.perf_counter() - t0


def conn_secrets(s, ws, connection_id=None) -> list[str]:
    with psycopg.connect(s.stack.dsn()) as c:
        if connection_id:
            return [r[0] for r in c.execute("select name from public.workspace_secrets where user_id = %s and name like %s",
                                            (ws, f'conn:{connection_id}:%')).fetchall()]
        return [r[0] for r in c.execute("select name from public.workspace_secrets where user_id = %s and name like 'conn:%%'",
                                        (ws,)).fetchall()]


def tokens_of(google, email) -> list[dict]:
    return google.admin('GET', 'tokens', params={'email': email})['tokens']


def provider_says_invalid(google, token: dict) -> bool:
    """Ask the provider the way a client asks Google: tokeninfo for an access token, a refresh for a
    refresh token. True when it says the token is not valid."""
    if token['kind'] == 'access':
        r = httpx.get(f'{google.url}/tokeninfo', params={'access_token': token['value']}, timeout=20)
        return r.status_code == 400 and r.json().get('error') == 'invalid_token'
    r = httpx.post(f'{google.url}/token', data={'grant_type': 'refresh_token', 'refresh_token': token['value'],
                                               'client_id': CLIENT_ID,
                                               'client_secret': os.environ['GOOGLE_OAUTH_CLIENT_SECRET']}, timeout=20)
    return r.status_code == 400 and r.json().get('error') == 'invalid_grant'


@contextmanager
def as_job(ws, name='job:connection_health', author=None):
    """Run code the way S11's worker runs a job of this business: its scope, the service key bound to the
    business (services/background/job_client.py) and the business's context with the job's author, the role read
    now (services/background/worker.py, services/tenancy.run_as_author; no author: a job no person made)."""
    from services.supabase_client import bound_job
    from services.tenancy import author_role_now, workspace_context
    with bound_job(ws, name):
        role = author_role_now(ws, author) if author else None
        with workspace_context(ws, role, str(author) if author else None):
            yield


def flag_cache_forget():
    from services.connectors import store
    store.forget()


def evidence(name: str, data: dict):
    """With KALMEX_WRITE_EVIDENCE=1: docs/evidence/s23/<name>."""
    if os.getenv('KALMEX_WRITE_EVIDENCE') == '1':
        EVIDENCE.mkdir(parents=True, exist_ok=True)
        (EVIDENCE / name).write_text(json.dumps(data, indent=1, default=str) + '\n', encoding='utf-8', newline='\n')
