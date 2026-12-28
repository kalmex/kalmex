"""Go / no-go test 4 of feature 1.2: account journeys, end to end.

With e-mail confirmations on (as on Supabase), through the Supabase Auth API shape (the local stand-in,
db/smoke/stack.py) and the real backend, with every e-mail captured instead of sent:

  1 sign up              -> a confirmation e-mail, no session yet, password sign-in refused
  2 confirm the e-mail   -> the link's token gives a session
  3 log in               -> the backend accepts the token; the first business is created
  4 log out              -> the same, still unexpired access token is refused by the backend
  5 reset the password   -> recovery e-mail, new password works, the old one does not
  6 create another business and switch back; rename it as its owner.
"""
import uuid

import pytest

NEW_PASSWORD = 'a brand new passphrase 42'


@pytest.fixture
def confirmations_on(app_stack):
    app_stack.stack.autoconfirm = False
    yield app_stack
    app_stack.stack.autoconfirm = True


def test_owner_account_journeys(confirmations_on):
    s = confirmations_on
    passed = []
    email = f'owner-{uuid.uuid4().hex[:8]}@example.com'

    # 1. sign up
    r = s.auth('signup', {'email': email, 'password': 'first password 1'})
    assert r.status_code == 200 and 'access_token' not in r.json(), r.text
    assert s.stack.mails_to(email, 'signup'), 'no confirmation e-mail'
    r = s.auth('token', {'email': email, 'password': 'first password 1'}, params={'grant_type': 'password'})
    assert r.status_code == 400 and r.json()['error_code'] == 'email_not_confirmed'
    passed.append('sign up')

    # 2. confirm the e-mail
    mail = s.stack.mails_to(email, 'signup')[-1]
    r = s.auth('verify', {'type': 'signup', 'token_hash': mail['token_hash']})
    assert r.status_code == 200 and r.json()['user']['email_confirmed_at'], r.text
    r = s.auth('verify', {'type': 'signup', 'token_hash': mail['token_hash']})
    assert r.status_code == 403, 'a confirmation link works once'
    passed.append('confirm e-mail')

    # 3. log in, and the first business
    owner = s.log_in(email, 'first password 1')
    r = s.call('GET', '/account/me', owner.token)
    assert r.status_code == 200 and r.json()['active'] is None
    r = s.call('GET', '/background/jobs', owner.token)
    assert r.status_code == 403 and r.json()['code'] == 'no_workspace'
    ws = s.new_workspace(owner, 'Journey Studio')
    assert s.call('GET', '/background/jobs', owner.token, ws).status_code == 200
    passed.append('log in')

    # 4. log out: the access token has not expired, but its session has ended
    r = s.auth('logout', token=owner.token)
    assert r.status_code == 204
    r = s.call('GET', '/background/jobs', owner.token, ws)
    assert r.status_code == 401 and r.json()['code'] == 'session_ended', r.text
    passed.append('log out')

    # 5. reset the password
    assert s.auth('recover', {'email': email}).status_code == 200
    mail = s.stack.mails_to(email, 'recovery')[-1]
    recovery = s.auth('verify', {'type': 'recovery', 'token_hash': mail['token_hash']}).json()
    r = s.auth('user', {'password': NEW_PASSWORD}, token=recovery['access_token'], method='PUT')
    assert r.status_code == 200, r.text
    r = s.auth('token', {'email': email, 'password': 'first password 1'}, params={'grant_type': 'password'})
    assert r.status_code == 400, 'the old password still works'
    owner = s.log_in(email, NEW_PASSWORD)
    assert s.call('GET', '/background/jobs', owner.token, ws).status_code == 200
    passed.append('reset password')

    second = s.new_workspace(owner, 'Second studio')
    for active in (second, ws):
        response = s.call('POST', '/workspaces/switch', owner.token, json={'workspace_id': active})
        assert response.json()['active']['id'] == active
        assert s.call('GET', '/account/me', owner.token).json()['active']['id'] == active
    name = 'Renamed studio'
    assert s.call('PATCH', f'/workspaces/{ws}', owner.token, ws, json={'name': name}).status_code == 200
    assert s.call('GET', f'/workspaces/{ws}', owner.token, ws).json()['name'] == name
    passed.append('create, switch and rename')
    assert len(passed) == 6
