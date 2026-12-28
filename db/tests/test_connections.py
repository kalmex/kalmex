"""Feature 5.1, the connection framework: tests 1 to 4 of the build plan, against the Google stand-in.

  1  connect and disconnect, 5 times with a brand-new person: Connected in under 60 s; afterwards the vault
     holds nothing for that connection and the provider says its tokens are invalid
  2  a grant revoked at the provider shows "needs reconnecting": through the health check (the job kind of
     S11's worker) and at the next use (a chat question, a read of the mailbox); never "no mail"; one click
     to reconnect, the same connection back
  3  refresh under load: the access token forced to expire, 10 jobs at once on one connection (5 in this
     process, 5 in another one): exactly 1 refresh call, 10 of 10 get a working token, still connected
  4  no token outside the vault: logs, error tracking, every response, every table but the vault's values,
     the environment: 0 hits of any token the provider issued, or of a Google token shape

The S23 follow-up adds: 2c a revocation that lags at Google's APIs, found by the
scheduled check's refresh (W4); 2d Gmail's 403 and 429 refusals, lost access only for a missing permission (W2);
2e messages Gmail listed but did not return, partial or unavailable, never empty (W1); 3b a refreshed token the
database could not store (W7); 5c a code made without PKCE (W8).

The mail checks use the current Work reader with each owner's real database scope. They inspect the tool
result presented to the work model, the answer that passed release and its connection-specific card notes.

Real Google: pending. With KALMEX_WRITE_EVIDENCE=1 the measurements go to
docs/evidence/s23/test-<n>-*.json. Outbound network is closed: the backend reaches only this machine.
"""
from __future__ import annotations

import json
import logging
import os
import re
import socket
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

import httpx
import psycopg
import pytest

from db.tests import connections_helpers as h

ROOT = Path(__file__).resolve().parents[2]
# Google's token shapes. A refresh token (1//0...) or an authorization code (4/0...) is a value of its own: it starts
# where a value starts (after a quote, a space, '=', '&', a line break or the start of the text). The same characters
# inside a longer run of letters and digits are the middle of another value, and base64 (every sealed checkpoint and
# vault ciphertext in a table) holds '4/0' followed by 20 more characters in about 1 of 200 to 1 of 60 envelopes, so
# the unanchored rule flagged leftover rows of other tests (S04.14, SEC-5). 'ya29.' has a '.', which base64 never holds:
# it needs no anchor.
_VALUE_START = r'(?:(?<![A-Za-z0-9+/_-])|(?<=\\[nrt]))'      # not inside a run of base64 or word characters
GOOGLE_SHAPES = re.compile(r'ya29\.[A-Za-z0-9_.-]{20,}|' + _VALUE_START + r'(?:1//0[A-Za-z0-9_-]{20,}|4/0[A-Za-z0-9_-]{20,})')
SEEN: dict = {'responses': [], 'logs': []}
evidence = h.evidence


class Capture(logging.Handler):
    """Every log line the backend writes during these tests, formatted the way its handlers format them
    (the installed redaction included)."""

    def __init__(self):
        super().__init__(logging.DEBUG)
        self.setFormatter(logging.Formatter('%(asctime)s [%(levelname)s] %(name)s: %(message)s'))

    def emit(self, record):
        try:
            SEEN['logs'].append(self.format(record))
        except Exception:  # noqa: BLE001
            pass


@pytest.fixture(scope='module')
def closed_network():
    real = socket.socket.connect

    def connect(self, address):
        host = address[0] if isinstance(address, tuple) else address
        if host not in ('127.0.0.1', 'localhost', '::1'):
            raise ConnectionRefusedError(f'outbound network closed in this test ({host})')
        return real(self, address)
    socket.socket.connect = connect
    yield
    socket.socket.connect = real


@pytest.fixture(scope='module')
def google(app_stack, closed_network):
    handler = Capture()
    root = logging.getLogger()
    root.addHandler(handler)
    old_level = root.level
    root.setLevel(logging.DEBUG)
    g = h.standin(app_stack)
    original = app_stack.client.request

    def recording(method, url, *a, **kw):
        r = original(method, url, *a, **kw)
        SEEN['responses'].append(f'{method} {url} {r.status_code} {r.text}')
        return r
    app_stack.client.request = recording
    yield g
    app_stack.client.request = original
    h.stop(g)
    root.removeHandler(handler)
    root.setLevel(old_level)


def new_business(s, google, name):
    person, ws = s.owner_with_workspace(name)
    h.enable(s, ws)
    return person, ws


# ------------------------------------------------------------------ test 1

def test_1_connect_and_disconnect_five_new_people(app_stack, google):
    s = app_stack
    runs = []
    for i in range(5):
        person, ws = new_business(s, google, f'Connect {i}')
        email = f'owner{i}-{uuid.uuid4().hex[:6]}@example.test'
        h.account(google, email)
        done, seconds = h.connect(s, person, ws, google, 'Sales mailbox', ['mail', 'calendar'], email)
        assert done.status_code == 200, done.text
        conn = done.json()['connection']
        listed = s.call('GET', '/connections', person.token, ws).json()
        shown = [c for c in listed['connections'] if c['id'] == conn['id']]
        names = h.conn_secrets(s, ws, conn['id'])
        issued = h.tokens_of(google, email)
        run = {'person': i + 1, 'seconds_to_connected': round(seconds, 3), 'status': conn['status'],
               'account_shown': conn['account_name'] == email, 'listed_as': shown[0]['status'] if shown else None,
               'vault_values_while_connected': sorted(n.rsplit(':', 1)[1] for n in names)}
        assert conn['status'] == 'connected' and seconds < 60 and shown and shown[0]['status'] == 'connected'
        assert sorted(run['vault_values_while_connected']) == ['access', 'refresh']
        gone = s.call('DELETE', f"/connections/{conn['id']}", person.token, ws)
        assert gone.status_code == 200, gone.text
        run.update(provider_revoke=gone.json()['provider_revoke'], tokens_removed=gone.json()['tokens_removed'],
                   vault_values_after=len(h.conn_secrets(s, ws, conn['id'])),
                   row_after=s.call('GET', '/connections', person.token, ws).json()['connections'],
                   tokens_issued=len(issued),
                   provider_says_invalid=sum(1 for t in issued if h.provider_says_invalid(google, t)))
        with psycopg.connect(s.stack.dsn()) as c:
            run['other_vault_rows_of_the_business'] = c.execute(
                "select count(*) from public.workspace_secrets where user_id = %s and name like 'conn:%%'", (ws,)).fetchone()[0]
        assert run['provider_revoke'] == 'revoked' and run['tokens_removed'] == 2
        assert run['vault_values_after'] == 0 and run['row_after'] == [] and run['other_vault_rows_of_the_business'] == 0
        assert run['tokens_issued'] >= 2 and run['provider_says_invalid'] == run['tokens_issued']
        runs.append(run)
    print('\n[connections] test 1:', json.dumps([{k: v for k, v in r.items() if k != 'row_after'} for r in runs]))
    evidence('test-1-connect-disconnect.json', {
        'what': 'test 1: connect and disconnect Google, 5 brand-new people, each in a new business (API path the web '
                'app takes; the browser run of the same is test-1-browser.json)',
        'provider': 'the local Google stand-in (tools/oauth_standin/google.py); real Google pending',
        'runs': runs, 'max_seconds_to_connected': max(r['seconds_to_connected'] for r in runs),
        'pass': True})


def test_1b_several_accounts_of_one_service_each_its_own_connection(app_stack, google):
    s = app_stack
    person, ws = new_business(s, google, 'Two mailboxes')
    a, b = f'sales-{uuid.uuid4().hex[:6]}@example.test', f'owner-{uuid.uuid4().hex[:6]}@example.test'
    for e in (a, b):
        h.account(google, e)
    one, _ = h.connect(s, person, ws, google, 'Sales mailbox', ['mail'], a)
    two, _ = h.connect(s, person, ws, google, "Owner's mailbox", ['mail'], b)
    assert one.status_code == two.status_code == 200, (one.text, two.text)
    rows = s.call('GET', '/connections', person.token, ws).json()['connections']
    assert sorted(r['label'] for r in rows) == ["Owner's mailbox", 'Sales mailbox']
    assert len({r['id'] for r in rows}) == 2 and len(h.conn_secrets(s, ws)) == 4
    # the same name twice is refused; the same account again renews its connection, it is not doubled
    r = s.call('POST', '/connections/start', person.token, ws, json={'provider': 'google', 'label': 'Sales mailbox',
                                                                    'services': ['mail']})
    assert r.status_code == 409 and r.json()['code'] == 'label', r.text
    again, _ = h.connect(s, person, ws, google, 'Sales again', ['mail'], a)
    assert again.status_code == 200 and again.json()['connection']['id'] == one.json()['connection']['id'], again.text
    assert len(s.call('GET', '/connections', person.token, ws).json()['connections']) == 2
    # rename
    cid = one.json()['connection']['id']
    r = s.call('PATCH', f'/connections/{cid}', person.token, ws, json={'label': 'Sales'})
    assert r.status_code == 200 and r.json()['connection']['label'] == 'Sales', r.text
    for row in s.call('GET', '/connections', person.token, ws).json()['connections']:
        assert s.call('DELETE', f"/connections/{row['id']}", person.token, ws).status_code == 200
    assert h.conn_secrets(s, ws) == []


def test_1c_refusals_members_cancel_used_codes_declined_permissions(app_stack, google):
    s = app_stack
    person, ws = new_business(s, google, 'Refusals')
    email = f'r-{uuid.uuid4().hex[:6]}@example.test'
    h.account(google, email)
    # a member cannot connect, rename or disconnect, and sees no private account
    member = s.sign_up()
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, 'member')",
                  (ws, member.user_id))
    r = s.call('POST', '/connections/start', member.token, ws, json={'provider': 'google', 'label': 'X', 'services': ['mail']})
    assert r.status_code == 403, r.text
    # the person says no at Google: nothing is stored, the attempt is used up
    r = s.call('POST', '/connections/start', person.token, ws, json={'provider': 'google', 'label': 'No', 'services': ['mail']})
    answer = h.back_to_the_app(s, h.consent(google, r.json()['authorize_url'], email, decision='deny'))
    assert answer.get('error') == 'access_denied'
    done = s.call('POST', '/connections/oauth/complete', person.token, ws, json=answer)
    assert done.status_code == 200 and done.json()['outcome'] == 'cancelled' and done.json()['connection'] is None
    again = s.call('POST', '/connections/oauth/complete', person.token, ws, json=answer)
    assert again.status_code == 410, again.text
    # the same answer posted twice (a browser that sends it again): the second is refused, one connection
    r = s.call('POST', '/connections/start', person.token, ws, json={'provider': 'google', 'label': 'Twice', 'services': ['mail']})
    answer = h.back_to_the_app(s, h.consent(google, r.json()['authorize_url'], email))
    first = s.call('POST', '/connections/oauth/complete', person.token, ws, json=answer)
    second = s.call('POST', '/connections/oauth/complete', person.token, ws, json=answer)
    assert first.status_code == 200 and second.status_code == 410, (first.text, second.text)
    cid = first.json()['connection']['id']
    for path, method in ((f'/connections/{cid}', 'PATCH'), (f'/connections/{cid}', 'DELETE'),
                         (f'/connections/{cid}/reconnect', 'POST')):
        r = s.call(method, path, member.token, ws, **({'json': {'label': 'Taken'}} if method == 'PATCH' else {}))
        assert r.status_code == 403, (method, path, r.text)
    assert s.call('GET', '/connections', member.token, ws).status_code == 200
    # S18.315: mail and calendar accounts are the owner's; a member neither lists nor checks them
    assert s.call('GET', '/connections', member.token, ws).json()['connections'] == []
    assert s.call('POST', f'/connections/{cid}/check', member.token, ws).status_code == 404
    # straight to the database, a member is refused by the functions themselves
    from db.tests import test_function_row_ids as fr
    r = fr.rpc(s, 'kalmex_connection_remove', {'p_user': ws, 'p_connection': cid}, token=member.token, workspace=ws)
    assert r.status_code >= 400 and 'admin' in r.text, r.text
    s.call('DELETE', f'/connections/{cid}', person.token, ws)
    # a permission declined at the consent screen: connected for what was given, needs reconnecting for the rest
    r = s.call('POST', '/connections/start', person.token, ws, json={'provider': 'google', 'label': 'Partly',
                                                                    'services': ['mail', 'calendar']})
    query = dict(__import__('urllib.parse', fromlist=['parse_qsl']).parse_qsl(r.json()['authorize_url'].split('?', 1)[1]))
    granted = [sc for sc in query['scope'].split() if 'calendar' not in sc]
    answer = h.back_to_the_app(s, h.consent(google, r.json()['authorize_url'], email, granted=granted))
    done = s.call('POST', '/connections/oauth/complete', person.token, ws, json=answer)
    assert done.status_code == 200 and done.json()['outcome'] == 'needs_reconnect' and done.json()['missing'] == ['calendar']
    # the account works: only the declined service needs reconnecting
    assert done.json()['connection']['status'] == 'connected', done.json()['connection']
    assert done.json()['connection']['service_states'] == {'calendar': {'status': 'needs_reconnect', 'reason': 'scope_missing'},
                                                           'mail': {'status': 'connected', 'reason': ''}}
    s.call('DELETE', f"/connections/{done.json()['connection']['id']}", person.token, ws)


# ------------------------------------------------------------------ test 2

def read_mail_packet(s, person, ws):
    """Read through the same live tool as the conversation."""
    import asyncio
    from services.agent import tool_context
    from services.agent.connectors import ConnectionProblem, LIVE
    from services.supabase_client import RequestAccess, request_access
    from services.tenancy import workspace_context

    with request_access(RequestAccess(person.token, ws, '/test')), workspace_context(ws, 'owner', person.user_id):
        try:
            result = asyncio.run(LIVE.call('search_email', {'query': 'in:inbox'},
                                           tool_context.build(ws, person.user_id, '')))
        except ConnectionProblem as exc:
            return {'available': False, 'error_code': 'connection_' + exc.notice['kind'],
                    'reason': str(exc), 'data': None}
        return {'available': True, 'completeness': 'partial' if result.get('complete') is False else '',
                'data': result['messages'], 'warnings': [result['not_read']] if 'not_read' in result else []}


# ------------------------------------------------------------------ test 3

WORKER = r'''
import json, os, sys, threading, time
sys.path.insert(0, os.environ['KALMEX_BACKEND_DIR'])
os.chdir(os.environ['KALMEX_BACKEND_DIR'])
from services.connectors import use, store
from services.supabase_client import service_scope
from services.tenancy import workspace_context
ws, cid, n, start = sys.argv[1], sys.argv[2], int(sys.argv[3]), float(sys.argv[4])
out = [None] * n
def job(i):
    while time.time() < start:
        time.sleep(0.001)
    with service_scope('job:connection_load'), workspace_context(ws):
        try:
            token = use.access_token(ws, store.row(ws, cid))
            out[i] = {'ok': bool(token), 'token': token[-12:]}
        except Exception as e:
            out[i] = {'ok': False, 'error': type(e).__name__}
ts = [threading.Thread(target=job, args=(i,)) for i in range(n)]
[t.start() for t in ts]; [t.join() for t in ts]
print(json.dumps(out))
'''


def test_3_refresh_under_load_one_refresh_call(app_stack, google):
    s = app_stack
    person, ws = new_business(s, google, 'Load')
    email = f'load-{uuid.uuid4().hex[:6]}@example.test'
    h.account(google, email)
    done, _ = h.connect(s, person, ws, google, 'Busy mailbox', ['mail'], email)
    cid = done.json()['connection']['id']
    from services.connectors import store, use
    # force expiry: the provider ends every access token, and Kalmex's row says the token expired
    google.admin('POST', 'expire-access', json={'email': email})
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("update public.kalmex_connections set access_expires_at = now() - interval '1 minute' where id = %s", (cid,))
    store.forget()
    before = google.admin('GET', 'calls', params={'grant_type': 'refresh_token', 'email': email})['count']
    start = time.time() + 4.0
    env = dict(os.environ, KALMEX_BACKEND_DIR=str(ROOT / 'backend'), PYTHONIOENCODING='utf-8')
    other = subprocess.Popen([sys.executable, '-c', WORKER, ws, cid, '5', str(start)], env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8')
    here = [None] * 5

    def job(i):
        while time.time() < start:
            time.sleep(0.001)
        with h.as_job(ws, 'job:connection_load'):
            try:
                token = use.access_token(ws, store.row(ws, cid))
                here[i] = {'ok': bool(token), 'token': token[-12:]}
            except Exception as e:  # noqa: BLE001
                here[i] = {'ok': False, 'error': type(e).__name__}
    threads = [threading.Thread(target=job, args=(i,)) for i in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    out, err = other.communicate(timeout=120)
    assert other.returncode == 0, err[-2000:]
    there = json.loads(out.strip().splitlines()[-1])
    results = here + there
    after = google.admin('GET', 'calls', params={'grant_type': 'refresh_token', 'email': email})['count']
    tokens = {r.get('token') for r in results if r and r.get('ok')}
    with h.as_job(ws, 'job:connection_load'):
        token = use.access_token(ws, store.row(ws, cid))
    works = httpx.get(f'{google.url}/gmail/v1/users/me/profile', headers={'Authorization': f'Bearer {token}'}).status_code
    with psycopg.connect(s.stack.dsn()) as c:
        status = c.execute('select status, token_version from public.kalmex_connections where id = %s', (cid,)).fetchone()
    report = {'jobs': 10, 'processes': 2, 'refresh_calls': after - before, 'jobs_ok': sum(1 for r in results if r and r['ok']),
              'distinct_tokens': len(tokens), 'gmail_with_the_token': works, 'status_after': status[0],
              'token_version_after': status[1]}
    print('\n[connections] test 3:', json.dumps(report))
    assert report['refresh_calls'] == 1 and report['jobs_ok'] == 10 and report['distinct_tokens'] == 1, report
    assert works == 200 and status[0] == 'connected'
    s.call('DELETE', f'/connections/{cid}', person.token, ws)
    evidence('test-3-refresh-under-load.json', {
        'what': 'test 3: access token forced to expire, 10 jobs at once on one connection (5 threads here, 5 in a second '
                'process): one refresh call at the provider', 'report': report, 'pass': True})


# ------------------------------------------------------------------ the S23 follow-up

def row_of(s, person, ws, cid):
    return [c for c in s.call('GET', '/connections', person.token, ws).json()['connections'] if c['id'] == cid][0]


def calls(google, email, grant_type):
    return google.admin('GET', 'calls', params={'grant_type': grant_type, 'email': email})['count']


def test_legacy_scope_row_shows_problem_after_three_outages(app_stack, google):
    s = app_stack
    person, ws = new_business(s, google, 'Legacy scope outage')
    email = 'legacy-scope@example.test'
    h.account(google, email)
    done, _ = h.connect(s, person, ws, google, 'Legacy mailbox', ['mail'], email)
    cid = done.json()['connection']['id']
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("update public.kalmex_connections set services = array['mail', 'calendar'], "
                  "status = 'needs_reconnect', status_reason = 'scope_missing' where id = %s", (cid,))
    google.admin('POST', 'faults', json={'email': email, 'endpoint': 'profile', 'kind': 'unavailable'})
    for failures, shown in enumerate(('connected', 'connected', 'error'), 1):
        checked = s.call('POST', f'/connections/{cid}/check', person.token, ws)
        assert checked.status_code == 200
        result = checked.json()['result']
        row = row_of(s, person, ws, cid)
        assert row['failures'] == failures
        assert row['service_states']['mail']['status'] == shown
        assert result['status'] == shown
        assert row['service_states']['calendar'] == {'status': 'needs_reconnect', 'reason': 'scope_missing'}
    assert row['service_states']['mail']['reason'] == 'provider_unavailable'
    google.admin('POST', 'faults', json={'email': email, 'clear': True})
    check = s.call('POST', f'/connections/{cid}/check', person.token, ws)
    assert check.status_code == 200 and check.json()['result']['status'] == 'connected'
    row = row_of(s, person, ws, cid)
    assert row['failures'] == 0 and row['service_states']['mail']['status'] == 'connected'


def test_permission_loss_uses_the_token_refreshed_in_another_process(app_stack, google):
    from services.connectors import store, use

    s = app_stack
    person, ws = new_business(s, google, 'Scope loss after refresh')
    email = 'scope-refresh@example.test'
    h.account(google, email)
    done, _ = h.connect(s, person, ws, google, 'Mailbox and calendar', ['mail', 'calendar'], email)
    cid = done.json()['connection']['id']
    with h.as_job(ws):
        stale = store.row(ws, cid)
        old_token = use.access_token(ws, stale)
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("update public.kalmex_connections set access_expires_at = now() - interval '1 minute' where id = %s",
                  (cid,))
    env = dict(os.environ, KALMEX_BACKEND_DIR=str(ROOT / 'backend'), PYTHONIOENCODING='utf-8')
    refresh = subprocess.run([sys.executable, '-c', WORKER, ws, cid, '1', '0'], env=env,
                             capture_output=True, encoding='utf-8', timeout=60)
    assert refresh.returncode == 0, 'the refresh process exited unsuccessfully'
    with h.as_job(ws):
        assert store.row(ws, cid)['token_version'] == stale['token_version'] + 1

    # The refresh ran in the child. Read the newly issued fake token from the
    # provider fixture so the parent has never loaded it into its token cache.
    new_token, = [t['value'] for t in h.tokens_of(google, email) if t['kind'] == 'access' and t['value'] != old_token]
    initial = row_of(s, person, ws, cid)['scopes']
    with h.as_job(ws):
        use.lost_permission(ws, stale, ['calendar'], old_token)
    assert row_of(s, person, ws, cid)['scopes'] == initial
    with h.as_job(ws):
        use.lost_permission(ws, stale, ['calendar'], new_token)
    row = row_of(s, person, ws, cid)
    assert row['service_states'] == {
        'calendar': {'status': 'needs_reconnect', 'reason': 'scope_missing'},
        'mail': {'status': 'connected', 'reason': ''},
    }


def test_2e_messages_gmail_did_not_return_are_said_never_an_empty_or_complete_mailbox(app_stack, google):
    """W1: single messages can fail while the list works. The read is partial and says how many could not be read;
    the chat turn is told; when none could be read it is unavailable, never an empty mailbox; one
    message Gmail did not return raises instead of answering empty."""
    import asyncio
    from services.agent import tool_context
    from services.connectors import gmail
    from services.connectors import chat as connection_chat, use
    from services.connectors.base import ConnectionUnavailable
    from services.supabase_client import RequestAccess, request_access
    from services.tenancy import workspace_context
    s = app_stack
    person, ws = new_business(s, google, 'Single messages')
    email = f'single-{uuid.uuid4().hex[:6]}@example.test'
    mail = [{'id': f'm{i}{uuid.uuid4().hex[:6]}', 'from': f'Person {i} <p{i}@example.com>', 'subject': f'Question {i}',
             'snippet': f'Question number {i}', 'body': f'Question number {i}'} for i in range(4)]
    h.account(google, email, mail=mail)
    done, _ = h.connect(s, person, ws, google, 'Sales mailbox', ['mail'], email)
    cid = done.json()['connection']['id']
    report = {}
    google.admin('POST', 'faults', json={'email': email, 'endpoint': 'message', 'kind': 'unavailable',
                                         'ids': [mail[1]['id'], mail[2]['id']]})
    packet = read_mail_packet(s, person, ws)
    report['two_of_four_fail'] = {'available': packet['available'], 'completeness': packet['completeness'],
                                  'messages': len(packet['data'] or []), 'warnings': packet['warnings']}
    assert packet['available'] and packet['completeness'] == 'partial' and len(packet['data']) == 2, packet
    assert any('2 of 4 messages could not be read' in w for w in packet['warnings']), packet['warnings']
    with request_access(RequestAccess(person.token, ws, '/test')), workspace_context(ws, 'owner', person.user_id):
        with use.collect() as box:
            got = asyncio.run(gmail.search(tool_context.build(ws, person.user_id, ''), 'in:inbox', 10))
        answer = connection_chat.with_notices('Here is what came in.', box, ws)
    report['chat_turn'] = {'read': len(got), 'failed': got.failed, 'notices': [{k: n[k] for k in ('kind', 'read', 'asked')}
                                                                             for n in box], 'answer': answer}
    assert len(got) == 2 and got.failed == 2 and [n['kind'] for n in box] == ['partial']
    assert 'I could read only 2 of 4 messages in "Sales mailbox"' in answer and 'not complete' in answer, answer
    row = row_of(s, person, ws, cid)
    assert (row['status'], row['failures']) == ('connected', 0), row       # a partial read is not the connection's fault
    # none of them: unavailable, never an empty mailbox
    google.admin('POST', 'faults', json={'email': email, 'endpoint': 'message', 'kind': 'backendError'})
    packet = read_mail_packet(s, person, ws)
    report['all_fail'] = {'available': packet['available'], 'error_code': packet['error_code'], 'reason': packet['reason'],
                          'data': packet['data']}
    assert not packet['available'] and packet['error_code'] == 'connection_unavailable' and packet['data'] is None, packet
    assert row_of(s, person, ws, cid)['failures'] == 1
    # A failed read by id raises as well.
    with request_access(RequestAccess(person.token, ws, '/test')), workspace_context(ws, 'owner', person.user_id):
        with pytest.raises(ConnectionUnavailable):
            asyncio.run(gmail.read(tool_context.build(ws, person.user_id, ''), f"{cid}:{mail[0]['id']}"))
        report['read_message'] = 'raised ConnectionUnavailable'
    google.admin('POST', 'faults', json={'email': email, 'clear': True})
    packet = read_mail_packet(s, person, ws)
    assert packet['available'] and len(packet['data']) == 4 and packet['completeness'] != 'partial'
    s.call('DELETE', f'/connections/{cid}', person.token, ws)
    print('\n[connections] test 2e:', json.dumps(report, default=str))
    evidence('test-2e-single-messages.json', {
        'what': 'W1: Gmail lists 4 messages and does not return 2 of them (503): the read is partial and says 2 of 4 could '
                'not be read, the chat turn says the list is not complete; none returned: unavailable, never empty; a '
                'thread or a message Gmail did not return raises', 'report': report, 'pass': True})


def test_3b_a_refreshed_token_the_database_could_not_store_is_never_used_and_the_lease_is_let_go(app_stack, google,
                                                                                                 monkeypatch):
    """W7: the database did not answer when the new access token was to be stored. The caller is told at once (not a
    raw database error), the token is not used (a provider that rotates refresh tokens would lose the new one), and
    the lease is let go, so another process takes over in about a second instead of 30."""
    import httpx as _httpx
    from services.connectors import store, use
    from services.connectors.base import ConnectionUnavailable
    s = app_stack
    person, ws = new_business(s, google, 'Store fails')
    email = f'store-{uuid.uuid4().hex[:6]}@example.test'
    h.account(google, email)
    done, _ = h.connect(s, person, ws, google, 'Busy mailbox', ['mail'], email)
    cid = done.json()['connection']['id']
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("update public.kalmex_connections set access_expires_at = now() - interval '1 minute' where id = %s", (cid,))
    store.forget()
    real = store.store_access

    def down(*a, **kw):
        raise _httpx.ConnectError('the database did not answer (planted)')
    monkeypatch.setattr(store, 'store_access', down)
    t0 = time.perf_counter()
    with h.as_job(ws, 'job:connection_load'):
        with pytest.raises(ConnectionUnavailable) as got:
            use.access_token(ws, store.row(ws, cid))
    told = time.perf_counter() - t0
    assert got.value.info.reason == 'storage_unavailable', got.value.info
    other = str(uuid.uuid4())                     # another backend process wanting the lease
    t0 = time.perf_counter()
    with h.as_job(ws, 'job:connection_load'):
        while not store.lease(ws, cid, other, 2):
            assert time.perf_counter() - t0 < 10, 'the lease was not let go'
            time.sleep(0.1)
    waited = time.perf_counter() - t0
    monkeypatch.setattr(store, 'store_access', real)
    time.sleep(2.1)                                # the other process's lease (2 s) runs out
    live = [t for t in h.tokens_of(google, email) if t['kind'] == 'refresh' and t['live']]
    with h.as_job(ws, 'job:connection_load'):
        token = use.access_token(ws, store.row(ws, cid))
    report = {'caller_told_in_seconds': round(told, 3), 'another_process_took_the_lease_after_seconds': round(waited, 3),
              'refresh_token_still_live': bool(live), 'retry_works': bool(token),
              'status_after': row_of(s, person, ws, cid)['status']}
    print('\n[connections] test 3b:', json.dumps(report))
    assert told < 5 and waited < 2.5 and live and token and report['status_after'] == 'connected', report
    s.call('DELETE', f'/connections/{cid}', person.token, ws)
    evidence('test-3b-store-fails.json', {
        'what': 'W7: the database did not store a refreshed token: the caller gets ConnectionUnavailable (storage_unavailable) '
                'at once, the token is not used, the lease is let go (another process takes it in about a second, it was '
                'about 30), the refresh token stays live and the retry works', 'report': report, 'pass': True})


def test_5c_a_code_made_without_pkce_is_refused(app_stack, google):
    """W8 (RFC 9700 2.1.1): a code whose authorization request had no code_challenge, posted with a victim's state
    (the victim's Kalmex sends its code_verifier): the stand-in refuses it like Google should, nothing is stored. A
    code made without PKCE and exchanged without a verifier still works (Google allows that for a web server app)."""
    from urllib.parse import urlencode
    s = app_stack
    person, ws = new_business(s, google, 'Injected code')
    victim, attacker = f'victim-{uuid.uuid4().hex[:6]}@example.test', f'attacker-{uuid.uuid4().hex[:6]}@example.test'
    h.account(google, victim)
    h.account(google, attacker)
    r = s.call('POST', '/connections/start', person.token, ws, json={'provider': 'google', 'label': 'Victim mailbox',
                                                                    'services': ['mail']})
    state = dict(__import__('urllib.parse', fromlist=['parse_qsl']).parse_qsl(r.json()['authorize_url'].split('?', 1)[1]))['state']
    plain = {'client_id': h.CLIENT_ID, 'redirect_uri': f'{h.BACKEND_URL}/connections/oauth/return', 'response_type': 'code',
             'scope': 'openid email https://www.googleapis.com/auth/gmail.readonly', 'access_type': 'offline',
             'prompt': 'consent', 'state': 'attacker-state'}
    back = h.consent(google, f'{google.url}/o/oauth2/v2/auth?{urlencode(plain)}', attacker)
    code = dict(__import__('urllib.parse', fromlist=['parse_qsl']).parse_qsl(back.split('?', 1)[1]))['code']
    before = calls(google, attacker, 'authorization_code')
    done = s.call('POST', '/connections/oauth/complete', person.token, ws, json={'state': state, 'code': code})
    report = {'complete': {'status': done.status_code, 'code': done.json().get('code')},
              'connections_after': len(s.call('GET', '/connections', person.token, ws).json()['connections']),
              'vault_values_after': len(h.conn_secrets(s, ws)),
              'refused_at_the_provider': calls(google, attacker, 'authorization_code') - before}
    downgrade = [c for c in google.admin('GET', 'calls', params={'grant_type': 'authorization_code', 'email': attacker})['calls']
                 if c.get('pkce') == 'downgrade']
    report['provider_said'] = 'invalid_grant (code_verifier for a code issued without a code_challenge)' if downgrade else ''
    assert done.status_code == 409 and done.json()['code'] == 'code_refused', done.text
    assert report['connections_after'] == 0 and report['vault_values_after'] == 0 and downgrade, report
    # control: the same kind of code, exchanged without a verifier, is accepted (a web server app may skip PKCE)
    back = h.consent(google, f'{google.url}/o/oauth2/v2/auth?{urlencode(plain)}', attacker)
    code = dict(__import__('urllib.parse', fromlist=['parse_qsl']).parse_qsl(back.split('?', 1)[1]))['code']
    r = httpx.post(f'{google.url}/token', data={'grant_type': 'authorization_code', 'code': code, 'client_id': h.CLIENT_ID,
                                                'client_secret': os.environ['GOOGLE_OAUTH_CLIENT_SECRET'],
                                                'redirect_uri': plain['redirect_uri']}, timeout=20)
    report['without_pkce_and_without_a_verifier'] = r.status_code
    assert r.status_code == 200
    httpx.post(f'{google.url}/revoke', data={'token': r.json()['access_token']}, timeout=20)
    print('\n[connections] test 5c:', json.dumps(report))
    evidence('test-5c-code-without-pkce.json', {
        'what': "W8: an attacker's code made without PKCE posted with the victim's state: refused by the stand-in (RFC 9700 "
                '2.1.1), nothing stored; a code without PKCE exchanged without a verifier still works (control)',
        'report': report, 'pass': True})


# ------------------------------------------------------------------ test 4 (runs last in this file)

def _scope_of(authorize_url: str) -> set:
    from urllib.parse import parse_qsl, urlsplit
    q = dict(parse_qsl(urlsplit(authorize_url).query))
    return set(q['scope'].split()), q.get('include_granted_scopes')


def test_2f_two_services_on_one_account_each_keeps_its_own_state(app_stack, google):
    """S10 - GOOGLE-SCOPES-MERGE, the dry run of 7 Dec: Calendar then Gmail on one Google account. Connecting the second
    keeps the first (the consent asks Google to include the earlier grant); when Google's answer does not include it,
    only the earlier service needs reconnecting and Reconnect asks for it alone; a permission one service loses later
    blocks only that service; a mail read keeps working throughout."""
    import asyncio
    from services.connectors import health
    from db.tests import test_function_row_ids as fr
    s = app_stack
    person, ws = new_business(s, google, 'Two services')
    email = f'two-{uuid.uuid4().hex[:6]}@example.test'
    h.account(google, email)
    states = lambda cid: {k: v['status'] for k, v in row_of(s, person, ws, cid)['service_states'].items()}
    report = {}
    # 1. Calendar, then Gmail: one connection, every permission confirmed by Google, every service connected
    first, _ = h.connect(s, person, ws, google, '', ['calendar'], email)
    second, _ = h.connect(s, person, ws, google, '', ['mail', 'drafts'], email)
    cid = first.json()['connection']['id']
    assert second.json()['connection']['id'] == cid and second.json()['outcome'] == 'connected', second.text
    assert states(cid) == {'calendar': 'connected', 'drafts': 'connected', 'mail': 'connected'}
    assert read_mail_packet(s, person, ws)['available']
    report['calendar_then_gmail'] = states(cid)
    # 2. Google's answer without the earlier grant (the person removed the app at Google, then connected Gmail again):
    #    the stored scopes are that answer's; calendar needs reconnecting, mail reads, the account is connected
    google.admin('POST', 'revoke-access', json={'email': email})
    again, _ = h.connect(s, person, ws, google, '', ['mail', 'drafts'], email)
    assert again.json()['outcome'] == 'needs_reconnect' and again.json()['missing'] == ['calendar'], again.text
    row = row_of(s, person, ws, cid)
    assert row['status'] == 'connected' and states(cid) == {'calendar': 'needs_reconnect', 'drafts': 'connected',
                                                             'mail': 'connected'}, row
    assert read_mail_packet(s, person, ws)['available']
    with h.as_job(ws):
        asyncio.run(health.connection_health(ws))
    assert row_of(s, person, ws, cid)['status'] == 'connected' and states(cid)['calendar'] == 'needs_reconnect'
    report['without_the_earlier_grant'] = states(cid)
    # 3. Reconnect asks only for calendar, with the earlier grants included; afterwards every service is connected
    r = s.call('POST', f'/connections/{cid}/reconnect', person.token, ws)
    asked, include = _scope_of(r.json()['authorize_url'])
    assert include == 'true' and {sc for sc in asked if 'googleapis' in sc} == {
        'https://www.googleapis.com/auth/calendar.events'}, asked
    answer = h.back_to_the_app(s, h.consent(google, r.json()['authorize_url'], email))
    done = s.call('POST', '/connections/oauth/complete', person.token, ws, json=answer)
    assert done.json()['outcome'] == 'connected', done.text
    assert set(states(cid).values()) == {'connected'}
    report['after_reconnect'] = states(cid)
    # 4. Calendar's permission refused later at Google: the check marks calendar only, mail still reads
    google.admin('POST', 'faults', json={'email': email, 'endpoint': 'calendar', 'kind': 'insufficientPermissions'})
    with h.as_job(ws):
        asyncio.run(health.connection_health(ws))
    google.admin('POST', 'faults', json={'email': email, 'clear': True})
    row = row_of(s, person, ws, cid)
    assert row['status'] == 'connected' and states(cid) == {'calendar': 'needs_reconnect', 'drafts': 'connected',
                                                             'mail': 'connected'}, row
    assert read_mail_packet(s, person, ws)['available']
    report['calendar_permission_refused_later'] = states(cid)
    # 5. the new function is the server's only: a person, another business and a stale token version change nothing
    with psycopg.connect(s.stack.dsn()) as c:
        version, before = c.execute('select token_version, scopes from public.kalmex_connections where id = %s',
                                    (cid,)).fetchone()
    args = {'p_user': ws, 'p_connection': cid, 'p_version': version, 'p_scopes': ['https://www.googleapis.com/auth/gmail.readonly']}
    member_call = fr.rpc(s, 'kalmex_connection_scope_lost', args, token=person.token, workspace=ws)
    assert member_call.status_code >= 400, member_call.text
    stale = fr.rpc(s, 'kalmex_connection_scope_lost', dict(args, p_version=version - 1), workspace=ws)
    assert stale.status_code == 200 and stale.json() is False, stale.text
    other, ws2 = new_business(s, google, 'Other business')
    elsewhere = fr.rpc(s, 'kalmex_connection_scope_lost', dict(args, p_user=ws2), workspace=ws2)
    assert elsewhere.status_code >= 400 or elsewhere.json() is False, elsewhere.text
    with psycopg.connect(s.stack.dsn()) as c:
        after = c.execute('select scopes from public.kalmex_connections where id = %s', (cid,)).fetchone()[0]
    assert after == before
    s.call('DELETE', f'/connections/{cid}', person.token, ws)
    print('\n[connections] test 2f:', json.dumps(report))
    evidence('test-2f-two-services-one-account.json', {
        'what': 'S10 - GOOGLE-SCOPES-MERGE: Calendar then Gmail on one Google account (stand-in), each service in its own '
                'state', 'report': report, 'pass': True})


def test_4_no_token_outside_the_vault(app_stack, google):
    s = app_stack
    # one more full round with everything that touches a token: connect, use, refresh, check, chat, disconnect
    person, ws = new_business(s, google, 'Scan')
    email = f'scan-{uuid.uuid4().hex[:6]}@example.test'
    h.account(google, email)
    done, _ = h.connect(s, person, ws, google, 'Scanned mailbox', ['mail'], email)
    cid = done.json()['connection']['id']
    read_mail_packet(s, person, ws)
    google.admin('POST', 'expire-access', json={'email': email})
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("update public.kalmex_connections set access_expires_at = now() - interval '1 minute' where id = %s", (cid,))
    read_mail_packet(s, person, ws)                                  # a refresh
    s.call('POST', f'/connections/{cid}/check', person.token, ws)
    # every token the provider ever issued in this module, every account
    issued = set()
    for e in [a for a in google.standin.accounts]:
        issued |= {t['value'] for t in h.tokens_of(google, e)}
    codes = set(google.standin.codes)
    live_db_text = []
    with psycopg.connect(s.stack.dsn()) as c:
        tables = c.execute("""select n.nspname, c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace
                              where c.relkind in ('r', 'p') and n.nspname in ('public', 'auth', 'storage', 'kalmex_private',
                              'kalmex_release') order by 1, 2""").fetchall()
        for schema, table in tables:
            rows = c.execute(f'select x::text from {schema}.{table} x').fetchall()
            live_db_text.append((f'{schema}.{table}', '\n'.join(r[0] for r in rows)))
    from services import error_ring
    error_ring.install()
    ring = json.dumps(list(error_ring._RING), default=str)
    places = {'logs': '\n'.join(SEEN['logs']), 'error tracking': ring, 'API responses': '\n'.join(SEEN['responses']),
              'environment variables': '\n'.join(f'{k}={v}' for k, v in os.environ.items())}
    for name, text in live_db_text:
        places[f'table {name}'] = text
    hits = {}
    for place, text in places.items():
        found = sum(1 for v in issued | codes if v and v in text)
        shapes = len(GOOGLE_SHAPES.findall(text))
        if found or shapes:
            hits[place] = {'issued values': found, 'token shapes': shapes}
    report = {'tokens_and_codes_issued': len(issued) + len(codes), 'places_scanned': len(places),
              'log_lines': len(SEEN['logs']), 'responses': len(SEEN['responses']), 'tables': len(live_db_text),
              'hits': hits}
    print('\n[connections] test 4:', json.dumps(report))
    s.call('DELETE', f'/connections/{cid}', person.token, ws)
    evidence('test-4-no-token-outside-the-vault.json', {
        'what': 'test 4: every token and code the provider issued during tests 1 to 4, and Google token shapes, searched '
                'in the backend log lines, the error ring, every API response, every row of every table (the vault '
                'holds only ciphertext) and the environment', 'report': report, 'pass': not hits})
    assert len(issued) >= 4, f'only {len(issued)} tokens were issued: nothing was really scanned for'
    assert not hits, hits


def test_4b_the_token_shape_rule_ignores_base64_and_still_catches_a_token_in_text(monkeypatch):
    """SEC-5: test 4 read one token shape in a work item although Kalmex issued none. Cause, reproduced here with
    the real resume codec (services/vault.py seal_resume, the writer of kalmex_work_items.checkpoint): its base64
    ciphertext holds '4/0' + 20 more characters in about 1 of 60 to 1 of 600 envelopes, so with the rows other test
    files leave in the database the old unanchored rule fired now and then. The rule is anchored; a token in text, in
    a URL, a header, a JSON string or after a line break is still found."""
    import secrets
    sys.path.insert(0, str(ROOT / 'backend'))
    from services import vault
    unanchored = re.compile(r'ya29\.[A-Za-z0-9_.-]{20,}|1//0[A-Za-z0-9_-]{20,}|4/0[A-Za-z0-9_-]{20,}')
    monkeypatch.setattr(vault, 'active_key', lambda: vault.MasterKey(key_id='t1', key=secrets.token_bytes(32)))
    old_hits = new_hits = 0
    for i in range(1500):
        env = vault.seal_resume('w', 'work', f'id{i}', 'checkpoint', {'messages': [{'content': 'x' * 8000}], 'i': i})
        text = json.dumps(env)
        old_hits += bool(unanchored.search(text))
        new_hits += bool(GOOGLE_SHAPES.search(text))
    assert old_hits >= 1, 'the cause is not reproduced: the old rule found nothing in 1500 sealed checkpoints'
    assert new_hits == 0, f'{new_hits} of 1500 sealed checkpoints still match'
    body = secrets.token_urlsafe(40)
    for text in (f'code=4/0{body}&scope=email', f'"refresh_token": "1//0{body}"', f'Bearer ya29.a0{body}', f'x ya29.a0{body}',
                 f'{{"a": "line\\n4/0{body}"}}', f'4/0{body}', f'a=1//0{body}', f'path 4/0{body} end'):
        assert GOOGLE_SHAPES.search(text), text[:20]
    # the same characters in the middle of another value are not a token
    for text in (f'AAAA4/0{body}', f'dGVzdA+4/0{body}', f'x1//0{body}'):
        assert not GOOGLE_SHAPES.search(text), text[:20]
