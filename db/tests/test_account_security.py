"""Account security and easy sign-in, on the full local stack (real backend, real database,
real PostgREST, the Supabase Auth stand-in with its fake Google and Apple).

  1  Google and Apple: sign up and sign in with each, land in the right business, and the same e-mail
     signing in two ways is one person (identities linked); a sign-in never joins the business that invited
     its address; the callback carries a one-time code only (PKCE), which only the browser that started the
     sign-in can trade; another sign-in's provider code and a wrong nonce are refused
  2  two-step: an owner (and an admin) of a business that requires it cannot use the business until a
     time-based code or a passkey is set up; a later sign-in must do its second step; recovery codes
     are made once, shown once and stand in for a lost device once
  3  sign out everywhere: three sign-ins of one person end at once, and their tokens fail against the
     backend, every REST table, the functions and SQL, their sockets close within a second (also on a
     second server process), and their refresh tokens are dead; the session list shows the device and a
     coarse country, never a network address, and waits for the session's second step
  4  new device: the account's owner gets an e-mail for a device never seen before (and for a sign-in no
     device claims), not for a known one; its "this was not me" link signs out every session, removes the
     two-step factors added since that sign-in and clears the password (a reset e-mail goes out), so the
     intruder cannot come straight back
  5  rate limits (sign-in attempts, two-step codes, recovery codes, invites) and leaked passwords; a
     stranger's tries cannot lock the owner out: the e-mail sign-in link and another factor still work
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
import threading
import time
import uuid
from urllib.parse import parse_qs, urlparse

import httpx
import psycopg
import pytest

from db.smoke import second_step as two
from db.tests import account_helpers as h
from db.tests.appstack import PASSWORD, Person
from db.tests.session_socket import SOCKET
from db.tests.test_session_revocation import open_socket, protocols, rest

HTTP = httpx.Client(timeout=30)


@pytest.fixture
def geo(app_stack, monkeypatch):
    from fastapi.testclient import TestClient

    async def private_ingress(scope, receive, send):
        await app_stack.main.app({**scope, 'client': ('10.0.0.5', 12345)}, receive, send)

    monkeypatch.setattr(app_stack, 'client', TestClient(private_ingress))
    monkeypatch.setenv('KALMEX_GEOIP_CSV', str(h.GEO_CSV))
    monkeypatch.setenv('KALMEX_TRUST_PROXY', '1')
    from services import geo as g
    g.reset()
    yield
    g.reset()


@pytest.fixture
def providers(app_stack):
    old = app_stack.stack.providers
    app_stack.stack.providers = ('google', 'apple')
    yield app_stack
    app_stack.stack.providers = old


def call(s, method, path, token, workspace=None, **kw):
    return s.call(method, path, token, workspace, **kw)


# ------------------------------------------------------------------ 2. two-step sign-in

def test_2_an_owner_cannot_finish_setup_without_a_second_step(app_stack):
    s = app_stack
    owner, ws = s.owner_with_workspace('Two-step owner')
    h.set_flag(s, 'two_step_required', [ws])
    try:
        r = call(s, 'GET', '/background/jobs', owner.token, ws)
        assert r.status_code == 403 and r.json()['code'] == 'two_step_setup_needed', r.text
        me = call(s, 'GET', '/account/me', owner.token, ws).json()
        assert me['two_step']['state'] == 'setup' and me['two_step']['required_here'], me
        # the business's socket is refused as well
        t, box = open_socket(s, owner, ws)
        t.join(5)
        assert box.get('code') == 4403, box
        # codes cannot be made before the second step
        assert call(s, 'POST', '/account/two-step/recovery-codes', owner.token, ws).status_code == 403
        secret, factor = h.enroll_totp(s, owner)
        assert owner.claims['aal'] == 'aal2'
        assert call(s, 'GET', '/background/jobs', owner.token, ws).status_code == 200
        codes = call(s, 'POST', '/account/two-step/recovery-codes', owner.token, ws).json()['codes']
        assert len(codes) == 10 and len(set(codes)) == 10
        assert call(s, 'GET', '/account/security', owner.token, ws).json()['recovery_codes_left'] == 10
        # a later sign-in (another device) must do its own second step
        later = h.log_in(s, owner.email, ua=h.FIREFOX_MAC)
        r = call(s, 'GET', '/background/jobs', later.token, ws)
        assert r.status_code == 403 and r.json()['code'] == 'two_step_needed', r.text
        assert call(s, 'GET', '/account/me', later.token, ws).json()['two_step']['state'] == 'confirm'
        ch = h.auth(s, f'factors/{factor}/challenge', {}, token=later.token).json()
        wrong = h.auth(s, f'factors/{factor}/verify', {'challenge_id': ch['id'], 'code': '000000' if two.totp_code(secret) != '000000' else '111111'},
                       token=later.token)
        assert wrong.status_code == 422
        h.confirm_totp(s, later, factor, secret)
        assert call(s, 'GET', '/background/jobs', later.token, ws).status_code == 200
        # lost the phone: a recovery code from a third, password-only sign-in
        lost = h.log_in(s, owner.email, ua=h.SAFARI_IPHONE)
        r = call(s, 'POST', '/account/two-step/recover', lost.token, ws, json={'code': 'wrong-code-0000'})
        assert r.status_code == 400
        r = call(s, 'POST', '/account/two-step/recover', lost.token, ws, json={'code': codes[3].upper()})
        assert r.status_code == 200, r.text
        assert call(s, 'POST', '/account/two-step/recover', lost.token, ws, json={'code': codes[3]}).status_code == 400
        # the factors are gone, the other sign-ins ended, and setup starts again
        assert call(s, 'GET', '/background/jobs', later.token, ws).status_code == 401
        assert call(s, 'GET', '/background/jobs', owner.token, ws).status_code == 401
        r = call(s, 'GET', '/background/jobs', lost.token, ws)
        assert r.status_code == 403 and r.json()['code'] == 'two_step_setup_needed'
        h.worker_sends()
        assert h.backend_mails(s, owner.email, 'sign-in-alert:recovery_code'), 'no alert for the recovery code'
    finally:
        h.clear_flag(s, 'two_step_required')


def test_2b_admins_too_members_may_choose_and_other_businesses_unaffected(app_stack):
    s = app_stack
    owner, ws = s.owner_with_workspace('Two-step team')
    admin, member = s.sign_up(), s.sign_up()
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, 'admin'), "
                  "(%s, %s, 'member')", (ws, admin.user_id, ws, member.user_id))
    other_owner, other = s.owner_with_workspace('No two-step here')
    h.set_flag(s, 'two_step_required', [ws])
    try:
        assert call(s, 'GET', '/background/jobs', admin.token, ws).json()['code'] == 'two_step_setup_needed'
        assert call(s, 'GET', '/background/jobs', member.token, ws).status_code == 200
        assert call(s, 'GET', '/background/jobs', other_owner.token, other).status_code == 200
        # a member who turns it on is asked for it on the next sign-in
        h.enroll_totp(s, member)
        assert call(s, 'GET', '/background/jobs', member.token, ws).status_code == 200
        again = h.log_in(s, member.email)
        assert call(s, 'GET', '/background/jobs', again.token, ws).json()['code'] == 'two_step_needed'
    finally:
        h.clear_flag(s, 'two_step_required')


def test_2c_a_passkey_is_a_second_step_too(app_stack):
    s = app_stack
    owner, ws = s.owner_with_workspace('Passkey owner')
    h.set_flag(s, 'two_step_required', [ws])
    try:
        key = h.SoftPasskey()
        factor = h.enroll_passkey(s, owner, key)
        assert owner.claims['aal'] == 'aal2' and call(s, 'GET', '/background/jobs', owner.token, ws).status_code == 200
        later = h.log_in(s, owner.email)
        assert call(s, 'GET', '/background/jobs', later.token, ws).status_code == 403
        # a passkey answer for another site, or signed by another key, is refused
        assert h.confirm_passkey(s, later, factor, key, origin='http://evil.example').status_code == 422
        from cryptography.hazmat.primitives.asymmetric import ec
        assert h.confirm_passkey(s, later, factor, key, key=ec.generate_private_key(ec.SECP256R1())).status_code == 422
        r = h.confirm_passkey(s, later, factor, key)
        assert r.status_code == 200, r.text
        later.token = r.json()['access_token']
        assert call(s, 'GET', '/background/jobs', later.token, ws).status_code == 200
        assert call(s, 'GET', '/account/security', later.token, ws).json()['factors'] == ['webauthn']
    finally:
        h.clear_flag(s, 'two_step_required')


# ------------------------------------------------------------------ 3. sign out everywhere

def _ended_everywhere(s, person, ws, marker) -> list[str]:
    problems = []
    for path in ('/background/jobs', '/account/me', '/account/sign-ins'):
        r = call(s, 'GET', path, person.token, ws)
        if r.status_code != 401:
            problems.append(f'backend {path}: {r.status_code}')
    for table in ('tasks', 'workspaces', 'workspace_members', 'workspace_team_events'):
        for header in (ws, None):
            r = rest(s, 'GET', f'{table}?select=*', person.token, header)
            if r.status_code == 200 and (r.json() or marker in r.text):
                problems.append(f'REST {table}: {len(r.json())} rows')
    for fn, args in (('kalmex_workspace_members', {'p_workspace': ws}), ('kalmex_my_sign_ins', {}), ('kalmex_list_workspaces', {})):
        r = rest(s, 'POST', f'rpc/{fn}', person.token, ws, content=json.dumps(args))
        if r.status_code < 400 and r.json() not in ([], None, ''):
            problems.append(f'rpc {fn}: {r.text[:80]}')
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c, c.transaction():
        c.execute('set local role authenticated')
        c.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(person.claims),))
        n = c.execute('select count(*) from public.tasks where user_id = %s', (ws,)).fetchone()[0]
        if n:
            problems.append(f'SQL: {n} tasks')
    r = h.auth(s, 'token', {'refresh_token': person.refresh}, params={'grant_type': 'refresh_token'})
    if r.status_code == 200:
        problems.append('the refresh token still works')
    return problems


def test_3_sign_out_everywhere_ends_every_session_at_once(app_stack, geo, monkeypatch):
    monkeypatch.setenv('KALMEX_WS_RECHECK_SECONDS', '60')            # the close below is not the timer
    monkeypatch.setenv('KALMEX_WS_ACCESS_EVENTS_SECONDS', '0.5')
    s = app_stack
    first, ws = s.owner_with_workspace('Everywhere')
    marker = f'E-{uuid.uuid4().hex[:8]}'
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute('insert into public.tasks (user_id, title) values (%s, %s)', (ws, marker))
    devices = [h.log_in(s, first.email, ua=ua, ip=ip) for ua, ip in
               ((h.CHROME_WINDOWS, '8.8.8.10'), (h.FIREFOX_MAC, '1.1.1.20'), (h.SAFARI_IPHONE, '9.9.9.30'))]
    s.auth('logout', token=first.token, params={'scope': 'local'})        # the sign-up session itself
    for d, (ua, ip) in zip(devices, ((h.CHROME_WINDOWS, '8.8.8.10'), (h.FIREFOX_MAC, '1.1.1.20'),
                                     (h.SAFARI_IPHONE, '9.9.9.30'))):
        assert call(s, 'POST', '/account/devices', d.token, json={'key': 'dv' + uuid.uuid4().hex * 2},
                    headers={'User-Agent': ua, 'X-Real-IP': ip}).status_code == 200
        assert call(s, 'GET', '/background/jobs', d.token, ws).status_code == 200
        assert rest(s, 'GET', 'tasks?select=title', d.token, ws).json() == [{'title': marker}], 'the token should work before'
        assert rest(s, 'POST', 'rpc/kalmex_workspace_members', d.token, ws, json={'p_workspace': ws}).json(), 'and its functions'
    r = call(s, 'GET', '/account/sign-ins', devices[0].token, ws)
    listed = r.json()['sign_ins']
    assert len(listed) == 3, listed
    assert {x['device'] for x in listed} == {'Chrome on Windows', 'Firefox on macOS', 'Safari on iPhone'}, listed
    assert {x['country'] for x in listed} == {'DE', 'IL', 'NL'}, listed
    assert [x['current'] for x in listed].count(True) == 1
    # a coarse country only: no network address through the route or straight through the REST API
    direct = rest(s, 'POST', 'rpc/kalmex_my_sign_ins', devices[0].token, None, content='{}')
    assert direct.status_code == 200 and len(direct.json()) == 3, direct.text
    for text in (r.text, direct.text):
        assert not any(ip in text for ip in ('8.8.8', '1.1.1', '9.9.9')), text
    assert all('ip' not in x for x in direct.json()), direct.json()[0].keys()
    sockets = [open_socket(s, d, ws) for d in devices]
    for _, box in sockets:
        assert 'code' not in box, box
    started = time.monotonic()
    r = s.auth('logout', token=devices[1].token, params={'scope': 'global'})       # from the second device
    assert r.status_code in (200, 204)
    problems = []
    for d in devices:
        problems += _ended_everywhere(s, d, ws, marker)
    for t, box in sockets:
        t.join(10)
    took = [box.get('closed', 0) - started for _, box in sockets]
    print(f'\n[sign out everywhere] 3 sessions ended; sockets closed after {[round(x, 2) for x in took]} s '
          f'with codes {[box.get("code") for _, box in sockets]}; problems: {problems}')
    assert not problems, problems
    assert all(box.get('code') == 4401 for _, box in sockets), [box for _, box in sockets]
    assert max(took) < 3, took
    with psycopg.connect(s.stack.dsn()) as c:
        assert c.execute('select count(*) from auth.sessions where user_id = %s', (first.user_id,)).fetchone()[0] == 0


def test_3b_sign_out_everywhere_closes_sockets_on_another_server_process(app_stack):
    import os
    import socket as sk
    import subprocess
    import sys
    from pathlib import Path
    from websockets.exceptions import ConnectionClosed
    from websockets.sync.client import connect
    s = app_stack
    owner, ws = s.owner_with_workspace('Everywhere, two processes')
    other = h.log_in(s, owner.email)
    with sk.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    backend = Path(__file__).resolve().parents[2] / 'backend'
    env = {**os.environ, **s.stack.backend_env(), 'KALMEX_WS_RECHECK_SECONDS': '60',
           'KALMEX_WS_ACCESS_EVENTS_SECONDS': '0.5', 'PYTHONPATH': os.pathsep.join((str(backend.parent), str(backend)))}
    second = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'db.tests.session_socket:app', '--factory', '--host', '127.0.0.1', '--port', str(port),
                               '--lifespan', 'off', '--log-level', 'warning'], cwd=str(backend), env=env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            try:
                with sk.create_connection(('127.0.0.1', port), timeout=1):
                    break
            except OSError:
                time.sleep(0.5)
        else:
            raise AssertionError('the second backend process did not start')
        sock = connect(f'ws://127.0.0.1:{port}{SOCKET}', subprotocols=protocols(other, ws), open_timeout=20)
        time.sleep(1.5)
        ended = time.monotonic()
        assert s.auth('logout', token=owner.token, params={'scope': 'global'}).status_code in (200, 204)
        code = None
        try:
            while time.monotonic() - ended < 15:
                sock.recv(timeout=15)
        except ConnectionClosed as e:
            code = e.rcvd.code if e.rcvd else None
        except TimeoutError:
            code = 'still open'
        took = time.monotonic() - ended
        print(f'\n[sign out everywhere] the other process closed the socket {took:.2f} s later with code {code}')
        assert code == 4401, code
        assert took < 3
    finally:
        second.terminate()
        try:
            second.wait(10)
        except Exception:
            second.kill()


def test_3c_sign_out_one_other_device(app_stack):
    s = app_stack
    a, ws = s.owner_with_workspace('One device')
    phone = h.log_in(s, a.email, ua=h.SAFARI_IPHONE)
    stranger, _ = s.owner_with_workspace('Stranger')
    ids = {x['current']: x['id'] for x in call(s, 'GET', '/account/sign-ins', phone.token).json()['sign_ins']
           if x['device'] == 'Safari on iPhone' or x['current']}
    # another person cannot end it (it is not theirs): the same answer as an id that exists nowhere
    assert call(s, 'DELETE', f'/account/sign-ins/{ids[True]}', stranger.token).status_code == 404
    assert call(s, 'DELETE', f'/account/sign-ins/{uuid.uuid4()}', stranger.token).status_code == 404
    assert call(s, 'GET', '/background/jobs', phone.token, ws).status_code == 200
    own = [x for x in call(s, 'GET', '/account/sign-ins', a.token).json()['sign_ins'] if not x['current']]
    assert len(own) == 1
    assert call(s, 'DELETE', f"/account/sign-ins/{own[0]['id']}", a.token).status_code == 200
    assert call(s, 'GET', '/background/jobs', phone.token, ws).status_code == 401
    assert call(s, 'GET', '/background/jobs', a.token, ws).status_code == 200


def test_3d_the_session_list_waits_for_the_second_step(app_stack):
    s = app_stack
    a, ws = s.owner_with_workspace('Second step first')
    secret, factor = h.enroll_totp(s, a)
    one_step = h.log_in(s, a.email, ua=h.FIREFOX_MAC)          # the password only (aal1)
    r = call(s, 'GET', '/account/sign-ins', one_step.token)
    assert r.status_code == 403, r.text
    assert rest(s, 'POST', 'rpc/kalmex_my_sign_ins', one_step.token, None, content='{}').json() == []
    assert call(s, 'DELETE', f"/account/sign-ins/{a.claims['session_id']}", one_step.token).status_code == 403
    r = rest(s, 'POST', 'rpc/kalmex_end_sign_in', one_step.token, None,
             content=json.dumps({'p_sign_in': a.claims['session_id']}))
    assert r.status_code >= 400, r.text
    assert call(s, 'GET', '/background/jobs', a.token, ws).status_code == 200            # the other session lives on
    # its own session it may always end (signing out)
    assert call(s, 'DELETE', f"/account/sign-ins/{one_step.claims['session_id']}", one_step.token).status_code == 200
    later = h.log_in(s, a.email)
    h.confirm_totp(s, later, factor, secret)
    assert len(call(s, 'GET', '/account/sign-ins', later.token).json()['sign_ins']) == 2


# ------------------------------------------------------------------ 4. new device alert

def test_4_a_new_device_alerts_the_owner_and_not_me_signs_out_everywhere(app_stack, geo):
    s = app_stack
    owner, ws = s.owner_with_workspace('Alerts')
    k1, k2 = 'k1' + uuid.uuid4().hex * 2, 'k2' + uuid.uuid4().hex * 2
    r = call(s, 'POST', '/account/devices', owner.token, json={'key': k1})
    assert r.status_code == 200 and r.json() == {'known': False, 'first': True, 'alerted': False}, r.text
    h.worker_sends()
    assert not h.backend_mails(s, owner.email, 'sign-in-alert')
    old_secret, old_factor = h.enroll_totp(s, owner)          # the owner's own factor, from before
    time.sleep(1.1)
    laptop = h.log_in(s, owner.email, ua=h.FIREFOX_MAC, ip='1.1.1.7')
    h.confirm_totp(s, laptop, old_factor, old_secret)
    r = call(s, 'POST', '/account/devices', laptop.token, json={'key': k2},
             headers={'User-Agent': h.FIREFOX_MAC, 'X-Real-IP': '1.1.1.7'})
    assert r.json() == {'known': False, 'first': False, 'alerted': True}, r.text
    # the intruder adds their own way back in: a passkey of their own, and a new password
    intruder_key = h.SoftPasskey()
    h.enroll_passkey(s, laptop, intruder_key)
    h.worker_sends()
    mails = h.backend_mails(s, owner.email, 'sign-in-alert:new_device')
    assert len(mails) == 1, mails
    assert 'Firefox on macOS' in mails[0]['text'] and 'Israel' in mails[0]['text'], mails[0]['text']
    # the same browser again: known, no second e-mail; naming the device twice in one session: no second e-mail
    again = h.log_in(s, owner.email)
    assert call(s, 'POST', '/account/devices', again.token, json={'key': k1}).json()['alerted'] is False
    assert call(s, 'POST', '/account/devices', laptop.token, json={'key': k2}).json()['alerted'] is False
    h.worker_sends()
    assert len(h.backend_mails(s, owner.email, 'sign-in-alert')) == 1
    # "this was not me": every session ends at once, the reported device is forgotten, the link works once
    assert h.auth(s, 'user', {'password': 'intruder password 9'}, token=laptop.token, method='PUT').status_code == 200
    code = h.not_me_code(mails[0])
    resets_before = len([m for m in s.stack.mailbox if m['to'] == owner.email and m['kind'] == 'recovery'])
    r = s.call('POST', '/account/not-me', json={'code': code})
    assert r.status_code == 200, r.text
    assert r.json()['factors_removed'] == 1 and r.json()['reset_email'] is True, r.json()
    for p in (owner, laptop, again):
        assert call(s, 'GET', '/background/jobs', p.token, ws).status_code == 401
    assert s.call('POST', '/account/not-me', json={'code': code}).status_code == 404
    h.worker_sends()
    with psycopg.connect(s.stack.dsn()) as c:
        left = {str(x) for (x,) in c.execute('select id from auth.mfa_factors where user_id = %s', (owner.user_id,))}
    assert left == {old_factor}, left                     # the intruder's passkey is gone, the owner's code stays
    # no password works now, the intruder's neither: the reset e-mail chooses a new one
    for pw in (PASSWORD, 'intruder password 9'):
        assert h.auth(s, 'token', {'email': owner.email, 'password': pw}, params={'grant_type': 'password'}).status_code == 400
    resets = [m for m in s.stack.mailbox if m['to'] == owner.email and m['kind'] == 'recovery']
    assert len(resets) == resets_before + 1, resets
    opened = h.auth(s, 'verify', {'type': 'recovery', 'token_hash': resets[-1]['token_hash']})
    assert opened.status_code == 200, opened.text
    # the reset link alone is not enough while the owner's own code remains: confirm it, then the password changes
    link = Person(owner.email, opened.json()['access_token'], owner.user_id, opened.json().get('refresh_token', ''))
    assert h.auth(s, 'user', {'password': 'new owner password 7'}, token=link.token, method='PUT').status_code == 403
    h.confirm_totp(s, link, old_factor, old_secret)
    assert h.auth(s, 'user', {'password': 'new owner password 7'}, token=link.token, method='PUT').status_code == 200
    back = h.log_in(s, owner.email, password='new owner password 7', ua=h.FIREFOX_MAC)
    assert call(s, 'POST', '/account/devices', back.token, json={'key': k2}).json()['alerted'] is True
    h.confirm_totp(s, back, old_factor, old_secret)       # the owner's own second step still works


def test_4b_a_sign_in_no_device_claims_alerts_too(app_stack):
    s = app_stack
    owner, ws = s.owner_with_workspace('Unclaimed')
    call(s, 'POST', '/account/devices', owner.token, json={'key': 'kx' + uuid.uuid4().hex * 2})
    time.sleep(1.1)
    stolen = h.log_in(s, owner.email, ua='curl/8.4.0')          # straight to the sign-in service, no app
    from services import account_security
    from services.supabase_client import service_scope
    with service_scope('job:sign_in_alerts'):
        account_security.check_unclaimed_once(settle_seconds=0)
        account_security.check_unclaimed_once(settle_seconds=0)
    h.worker_sends()
    mails = h.backend_mails(s, owner.email, 'sign-in-alert:no_app')
    assert len(mails) == 1, mails
    assert 'curl' in mails[0]['text']
    assert s.call('POST', '/account/not-me', json={'code': h.not_me_code(mails[0])}).status_code == 200
    assert call(s, 'GET', '/background/jobs', stolen.token, ws).status_code == 401


def test_4c_the_alert_kill_switch(app_stack):
    s = app_stack
    owner, ws = s.owner_with_workspace('Quiet')
    call(s, 'POST', '/account/devices', owner.token, ws, json={'key': 'ka' + uuid.uuid4().hex * 2})
    h.set_flag(s, 'new_device_alerts_off', [ws])
    try:
        other = h.log_in(s, owner.email)
        r = call(s, 'POST', '/account/devices', other.token, ws, json={'key': 'kb' + uuid.uuid4().hex * 2})
        h.worker_sends()
        assert r.json()['alerted'] is False and not h.backend_mails(s, owner.email, 'sign-in-alert')
    finally:
        h.clear_flag(s, 'new_device_alerts_off')


# ------------------------------------------------------------------ 1. Google and Apple

def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    return verifier, base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')


def start_social(s, provider, redirect='http://127.0.0.1:5173/auth/callback', challenge=None) -> dict:
    """A browser starts a sign-in (Supabase's /authorize with its PKCE challenge): -> the provider's page."""
    params = {'provider': provider, 'redirect_to': redirect}
    if challenge:
        params.update(code_challenge=challenge, code_challenge_method='s256')
    r = HTTP.get(f'{s.stack.url}/auth/v1/authorize', params=params)
    assert r.status_code == 302, r.text
    page = HTTP.get(r.headers['location'])
    assert page.status_code == 200 and 'local stand-in' in page.text
    return {'state': re.search(r'name="state" value="([^"]+)"', page.text).group(1),
            'nonce': re.search(r'name="nonce" value="([^"]+)"', page.text).group(1), 'redirect': redirect}


def answer_social(s, provider, flow, email, name='Social Person', verified=True, cancel=False, state=None, nonce=None):
    """The provider's answer, and the browser carrying it to Supabase's callback: -> the address it lands on."""
    form = {'state': flow['state'], 'nonce': flow['nonce'] if nonce is None else nonce, 'email': email, 'name': name,
            'decision': 'deny' if cancel else 'allow'}
    if verified:
        form['email_verified'] = 'true'
    r = HTTP.post(f'{s.stack.url}/fake-idp/{provider}/approve', data=form)
    if provider == 'apple':          # the provider's page posts itself back (form_post)
        fields = dict(re.findall(r'name="([^"]+)" value="([^"]*)"', r.text))
    else:
        fields = {k: v[0] for k, v in parse_qs(urlparse(r.headers['location']).query).items()}
    if state is not None:
        fields['state'] = state
    r = HTTP.post(f'{s.stack.url}/auth/v1/callback', data=fields) if provider == 'apple' else \
        HTTP.get(f'{s.stack.url}/auth/v1/callback', params=fields)
    assert r.status_code == 302, r.text
    target = urlparse(r.headers['location'])
    assert f'{target.scheme}://{target.netloc}{target.path}' == flow['redirect']
    return target


def social(s, provider, email, name='Social Person', verified=True, redirect='http://127.0.0.1:5173/auth/callback',
           cancel=False) -> dict:
    """The web app's PKCE sign-in: authorize with a challenge, the provider, the callback (a code in the
    query, no tokens anywhere in the address), then the code and the verifier traded for a session."""
    verifier, challenge = pkce_pair()
    target = answer_social(s, provider, start_social(s, provider, redirect, challenge), email, name, verified, cancel)
    assert 'access_token' not in target.query and 'access_token' not in target.fragment, target
    got = {k: v[0] for k, v in parse_qs(target.query).items()}
    if 'code' not in got:
        return got
    r = h.auth(s, 'token', {'auth_code': got['code'], 'code_verifier': verifier}, params={'grant_type': 'pkce'})
    assert r.status_code == 200, r.text
    return r.json()


def test_1_google_and_apple_sign_up_and_in_and_land_in_the_right_business(providers):
    s = providers
    settings = HTTP.get(f'{s.stack.url}/auth/v1/settings').json()['external']
    assert settings['google'] and settings['apple']
    for provider in ('google', 'apple'):
        email = f'{provider}-{uuid.uuid4().hex[:8]}@example.com'
        first = social(s, provider, email)
        assert first.get('access_token'), first
        token = first['access_token']
        me = call(s, 'GET', '/account/me', token).json()
        assert me['email'] == email and me['workspaces'] == [] and me['active'] is None      # the app asks for a name
        r = call(s, 'POST', '/workspaces', token, json={'name': f'{provider} business'})
        ws = r.json()['id']
        again = social(s, provider, email)
        me2 = call(s, 'GET', '/account/me', again['access_token']).json()
        assert me2['person_id'] == me['person_id'] and me2['active']['id'] == ws, me2
        assert call(s, 'GET', '/background/jobs', again['access_token'], ws).status_code == 200
    # the person cancels at the provider: back on the web app with the reason, no session
    out = social(s, 'google', f'cancel-{uuid.uuid4().hex[:6]}@example.com', cancel=True)
    assert out.get('error') == 'access_denied' and 'access_token' not in out


def test_1b_the_same_email_two_ways_is_one_person(providers):
    s = providers
    p, ws = s.owner_with_workspace('Linked')
    via_google = social(s, 'google', p.email)
    me = call(s, 'GET', '/account/me', via_google['access_token']).json()
    assert me['person_id'] == p.user_id and me['active']['id'] == ws
    via_apple = social(s, 'apple', p.email)
    assert call(s, 'GET', '/account/me', via_apple['access_token']).json()['person_id'] == p.user_id
    user = h.auth(s, 'user', token=via_apple['access_token'], method='GET').json()
    assert sorted(i['provider'] for i in user['identities']) == ['apple', 'email', 'google']
    assert h.log_in(s, p.email).user_id == p.user_id         # the password still works
    # an address nobody confirmed: Google links it and the unconfirmed password is removed
    q = s.sign_up()
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute('update auth.users set email_confirmed_at = null where id = %s', (q.user_id,))
    assert call(s, 'GET', '/account/me', social(s, 'google', q.email)['access_token']).json()['person_id'] == q.user_id
    r = h.auth(s, 'token', {'email': q.email, 'password': PASSWORD}, params={'grant_type': 'password'})
    assert r.status_code == 400
    # an address the provider did not verify is not linked to anyone
    other = s.sign_up()
    out = social(s, 'google', other.email, verified=False)
    assert 'access_token' not in out and out.get('error'), out


def test_1c_a_sign_in_through_google_joins_no_business_that_invited_its_address(providers):
    s = providers
    owner, ws = s.owner_with_workspace('Invites by Google')
    email = f'invited-{uuid.uuid4().hex[:8]}@example.com'
    digest = hashlib.sha256(email.encode()).hexdigest()
    invite = s.rpc('kalmex_create_invite', owner, ws, p_workspace=ws, p_email=email,
                   p_role='member', p_token_hash=digest)
    assert invite.is_success, invite.text
    token = social(s, 'google', email)['access_token']
    me = call(s, 'GET', '/account/me', token).json()
    assert ws not in json.dumps(me), me
    assert call(s, 'GET', '/background/jobs', token, ws).status_code == 403
    with psycopg.connect(s.stack.dsn()) as c:
        assert not c.execute('select 1 from public.workspace_members where workspace_id = %s and user_id = %s',
                             (ws, me['person_id'])).fetchone()
        assert c.execute('select accepted_at from public.workspace_invites where token_hash = %s', (digest,)).fetchall() == [(None,)]


def test_1d_social_sign_in_stays_hidden_until_configured(app_stack):
    s = app_stack
    assert s.stack.providers == ()
    ext = HTTP.get(f'{s.stack.url}/auth/v1/settings').json()['external']
    assert ext['google'] is False and ext['apple'] is False
    r = HTTP.get(f'{s.stack.url}/auth/v1/authorize', params={'provider': 'google'})
    assert r.status_code == 400


def test_1e_only_the_browser_that_started_a_sign_in_can_finish_it(providers):
    """PKCE: the callback hands the browser a one-time code, never tokens; trading it needs the verifier
    that only the starting browser kept. A forged or forwarded callback (an intruder's own sign-in code,
    sent to someone else to sign them into the intruder's account) is refused."""
    s = providers
    intruder_verifier, intruder_challenge = pkce_pair()
    intruder = f'intruder-{uuid.uuid4().hex[:6]}@example.com'
    target = answer_social(s, 'google', start_social(s, 'google', challenge=intruder_challenge), intruder)
    code = parse_qs(target.query)['code'][0]
    assert 'access_token' not in target.geturl()
    # another browser: its own verifier (it started a sign-in of its own), or none at all
    victim_verifier, _ = pkce_pair()
    for verifier in (victim_verifier, '', None):
        body = {'auth_code': code, **({'code_verifier': verifier} if verifier is not None else {})}
        r = h.auth(s, 'token', body, params={'grant_type': 'pkce'})
        assert r.status_code == 403 and r.json()['error_code'] == 'bad_code_verifier', r.text
    # the browser that started it: once
    r = h.auth(s, 'token', {'auth_code': code, 'code_verifier': intruder_verifier}, params={'grant_type': 'pkce'})
    assert r.status_code == 200 and r.json()['user']['email'] == intruder, r.text
    r = h.auth(s, 'token', {'auth_code': code, 'code_verifier': intruder_verifier}, params={'grant_type': 'pkce'})
    assert r.status_code == 404, r.text
    # a made-up code
    assert h.auth(s, 'token', {'auth_code': str(uuid.uuid4()), 'code_verifier': intruder_verifier},
                  params={'grant_type': 'pkce'}).status_code == 404


def test_1f_another_sign_ins_provider_code_or_nonce_is_refused(providers):
    s = providers
    for provider in ('google', 'apple'):
        # two sign-ins at once: the intruder's own, and the person's
        _, c1 = pkce_pair()
        _, c2 = pkce_pair()
        theirs, mine = start_social(s, provider, challenge=c1), start_social(s, provider, challenge=c2)
        # the provider's answer to the intruder's sign-in, carried into the person's sign-in
        target = answer_social(s, provider, theirs, f'intruder-{uuid.uuid4().hex[:6]}@example.com', state=mine['state'])
        got = parse_qs(target.query)
        assert 'code' not in got and got['error_description'] == ['Unable to exchange external code'], got
        # an ID token made for another nonce (another sign-in's, or a guessed one)
        _, c3 = pkce_pair()
        flow = start_social(s, provider, challenge=c3)
        target = answer_social(s, provider, flow, f'nonce-{uuid.uuid4().hex[:6]}@example.com', nonce=theirs['nonce'])
        got = parse_qs(target.query)
        assert 'code' not in got and got['error_description'] == ['Nonces mismatch'], got
        _, c4 = pkce_pair()
        flow = start_social(s, provider, challenge=c4)
        target = answer_social(s, provider, flow, f'nonce-{uuid.uuid4().hex[:6]}@example.com', nonce='')
        assert 'code' not in parse_qs(target.query)


# ------------------------------------------------------------------ 5. rate limits and leaked passwords

def test_5_sign_in_attempts_are_limited_per_person(app_stack):
    s = app_stack
    p = s.sign_up()
    for _ in range(10):
        r = h.auth(s, 'token', {'email': p.email, 'password': 'not the password'}, params={'grant_type': 'password'})
        assert r.status_code == 400
    r = h.auth(s, 'token', {'email': p.email, 'password': PASSWORD}, params={'grant_type': 'password'})
    assert r.status_code == 429 and 'Too many sign-in attempts' in r.text, r.text
    # another person is not affected
    q = s.sign_up()
    assert h.log_in(s, q.email).user_id == q.user_id
    # a stranger's tries do not keep the person out: the e-mail sign-in link still signs in
    assert h.auth(s, 'otp', {'email': p.email, 'create_user': False}).status_code == 200
    link = [m for m in s.stack.mailbox if m['to'] == p.email and m['kind'] == 'magiclink'][-1]
    r = h.auth(s, 'verify', {'type': 'email', 'token_hash': link['token_hash']})
    assert r.status_code == 200 and r.json()['user']['id'] == p.user_id, r.text
    assert h.auth(s, 'verify', {'type': 'email', 'token_hash': link['token_hash']}).status_code == 403    # once
    # an address without an account: the same refusal Supabase gives (the web app shows the same words)
    assert h.auth(s, 'otp', {'email': f'nobody-{uuid.uuid4().hex[:6]}@example.com', 'create_user': False}).status_code == 422


def test_5b_two_step_codes_and_recovery_codes_are_limited(app_stack):
    s = app_stack
    p = s.sign_up()
    secret, factor = h.enroll_totp(s, p)
    later = h.log_in(s, p.email)
    bad = '000000' if two.totp_code(secret) != '000000' else '111111'
    for _ in range(10):
        ch = h.auth(s, f'factors/{factor}/challenge', {}, token=later.token).json()
        assert h.auth(s, f'factors/{factor}/verify', {'challenge_id': ch['id'], 'code': bad}, token=later.token).status_code == 422
    ch = h.auth(s, f'factors/{factor}/challenge', {}, token=later.token).json()
    r = h.auth(s, f'factors/{factor}/verify', {'challenge_id': ch['id'], 'code': two.totp_code(secret)}, token=later.token)
    assert r.status_code == 429, r.text
    # the lock holds that factor only: the person's passkey still does the second step
    key = h.SoftPasskey()
    passkey = h.enroll_passkey(s, p, key)
    r = h.confirm_passkey(s, later, passkey, key)
    assert r.status_code == 200 and r.json()['access_token'], r.text
    later.token = r.json()['access_token']
    assert later.claims['aal'] == 'aal2'
    for _ in range(5):
        assert call(s, 'POST', '/account/two-step/recover', later.token, json={'code': 'aaaa-bbbb-cccc'}).status_code == 400
    assert call(s, 'POST', '/account/two-step/recover', later.token, json={'code': 'aaaa-bbbb-cccc'}).status_code == 429


def test_5c_invites_are_limited_per_business(app_stack):
    s = app_stack
    owner, ws = s.owner_with_workspace('Many invites')
    checks = [s.rpc('kalmex_take_invite_allowance', owner, ws, p_user=ws) for _ in range(21)]
    assert all(r.is_success for r in checks)
    assert [r.json() for r in checks] == [True] * 20 + [False]


def test_5d_leaked_passwords_are_refused(app_stack):
    s = app_stack
    r = s.auth('signup', {'email': f'leak-{uuid.uuid4().hex[:6]}@example.com', 'password': 'password123'})
    assert r.status_code == 422 and r.json()['weak_password']['reasons'] == ['pwned'], r.text
    p = s.sign_up()
    r = h.auth(s, 'user', {'password': 'qwerty123'}, token=p.token, method='PUT')
    assert r.status_code == 422 and 'pwned' in r.text


def test_the_database_decides_a_flag_like_the_backend(app_stack):
    """kalmex_private.flag_on (the gate's answer for two_step_required) and services/feature_flags.decide
    give the same answer: kill switch, a business switched off and on by name, everyone, groups, and the
    percentage place of many businesses."""
    from services.feature_flags import ON, evaluate, parse_snapshot
    s = app_stack
    real = [s.owner_with_workspace(f'Flag drift {i}')[1] for i in range(4)]
    others = [str(uuid.uuid4()) for _ in range(300)]
    flags = [('drift_pct', dict(percent=37)), ('drift_salt', dict(percent=50, salt='other-salt')),
             ('drift_all', dict(everyone=True)), ('drift_killed', dict(everyone=True, enabled=False)),
             ('drift_group', dict(groups=['drift_beta'])), ('drift_named', dict(percent=100))]
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        for key, f in flags:
            c.execute('insert into public.kalmex_feature_flags (key, percent, salt, everyone, enabled, groups) '
                      'values (%s, %s, %s, %s, %s, %s) on conflict (key) do nothing',
                      (key, f.get('percent', 0), f.get('salt', ''), f.get('everyone', False), f.get('enabled', True),
                       f.get('groups', [])))
        c.execute("insert into public.kalmex_flag_groups (key) values ('drift_beta') on conflict do nothing")
        c.execute("insert into public.kalmex_flag_group_members (group_key, workspace_id) values ('drift_beta', %s) "
                  'on conflict do nothing', (real[0],))
        c.execute("insert into public.kalmex_flag_workspaces (flag_key, workspace_id, is_on) values "
                  "('drift_named', %s, false), ('drift_pct', %s, true), ('drift_all', %s, false) on conflict do nothing",
                  (real[1], real[2], real[3]))
        snap = parse_snapshot(c.execute('select public.kalmex_flags_snapshot()').fetchone()[0])
        differ, on = [], 0
        for key, _ in flags:
            for ws in real + others:
                py = evaluate(snap.flags.get(key), ws, snap.groups_of(ws)) == ON
                db = c.execute('select kalmex_private.flag_on(%s, %s::uuid)', (key, ws)).fetchone()[0]
                on += py
                if py != db:
                    differ.append((key, ws, py, db))
        assert c.execute("select kalmex_private.flag_on('no_such_flag', %s::uuid)", (real[0],)).fetchone()[0] is False
        c.execute("delete from public.kalmex_feature_flags where key like 'drift_%%'")
        c.execute("delete from public.kalmex_flag_groups where key = 'drift_beta'")
    print(f'\n[flags] {len(flags) * len(real + others)} decisions compared, {on} on, {len(differ)} different')
    assert not differ, differ[:10]


@pytest.mark.needs_source('tools/auth/apple_client_secret.py')
def test_the_apple_client_secret_tool():
    """tools/auth/apple_client_secret.py makes the JWT Apple accepts as the web client's secret."""
    import importlib.util
    from pathlib import Path
    import jwt
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    spec = importlib.util.spec_from_file_location('apple_secret', Path(__file__).resolve().parents[2] / 'tools' / 'auth' /
                                                  'apple_client_secret.py')
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    key = ec.generate_private_key(ec.SECP256R1())
    p8 = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    secret = tool.make_secret('TEAM123456', 'KEY1234567', 'com.example.kalmex.web', p8, days=180)
    assert jwt.get_unverified_header(secret)['kid'] == 'KEY1234567'
    claims = jwt.decode(secret, key.public_key(), algorithms=['ES256'], audience='https://appleid.apple.com',
                        )
    assert claims['iss'] == 'TEAM123456' and claims['sub'] == 'com.example.kalmex.web'
    assert claims['exp'] - claims['iat'] == 180 * 86400
    with pytest.raises(ValueError):
        tool.make_secret('T', 'K', 'S', p8, days=200)
