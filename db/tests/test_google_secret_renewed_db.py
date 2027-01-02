"""The secret of a business's own Google app was renewed at Google: what Connections says of the account, and what brings it back. The
Google here is the stand-in of tools/oauth_standin; the way out is the one README, "Optional Gmail and Google Calendar", names."""
from __future__ import annotations

import pytest

from db.tests import connections_helpers as h
from db.tests.test_connections import closed_network, google  # noqa: F401 (google needs the other)
from db.tests.test_request_record import db

APP = ('GOOGLE_OAUTH_CLIENT_ID', 'GOOGLE_OAUTH_CLIENT_SECRET')


@pytest.fixture
def renewed(app_stack, google, monkeypatch):  # noqa: F811
    """-> (call, the account, its address) of a business whose account was connected with its own app; then Google renewed the secret."""
    s, there = app_stack, google.standin
    old = there.client_secret
    for name in APP:
        monkeypatch.delenv(name)
    monkeypatch.setenv('KALMEX_SELF_HOST', '1')
    person, ws = s.owner_with_workspace('Own app')

    def call(method, path, **kw):
        return s.call(method, path, person.token, ws, **kw)

    def paste(secret):
        assert call('PUT', '/workspace/connections', json={'values': dict(zip(APP, (h.CLIENT_ID, secret)))}).status_code == 200

    def connect(reconnect=None):
        return h.connect(s, person, ws, google, '', ['mail', 'calendar'], 'owner@example.test', reconnect=reconnect)[0]

    def account():
        with db(s) as c:                                    # its short key has run out: the next look asks Google for a new one
            c.execute("update public.kalmex_connections set access_expires_at = now() - interval '1 minute' where user_id = %s", (ws,))
        mine, = call('GET', '/connections').json()['connections']
        call('POST', f"/connections/{mine['id']}/check")
        mine, = call('GET', '/connections').json()['connections']
        return mine
    h.account(google, 'owner@example.test')
    paste(old)
    assert connect().status_code == 200 and account()['status'] == 'connected'
    there.client_secret = 'renewed-at-google'
    yield paste, connect, account
    there.client_secret = old


def test_only_signing_in_with_the_new_secret_brings_the_account_back(renewed):
    paste, connect, account = renewed
    first = account()
    assert first['status_reason'] == 'app_refused'
    paste('renewed-at-google')
    assert account()['status_reason'] == 'app_refused', 'the account keeps the values it was connected with: looking again does not help'
    assert connect(reconnect=first['id']).status_code == 409, 'and signing in again to it goes through those values too'
    assert connect().status_code == 200
    now = account()
    assert (now['id'], now['status'], now['status_reason']) == (first['id'], 'connected', None), 'the same account, added once more, takes the new values'
