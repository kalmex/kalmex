"""An own server: each Google account keeps the app it was connected with (Google's personal use lets in only the account that made
the app). A second account's app must never end the first one's access."""
import base64
import json

import pytest

from services.connectors import base, google
from services.connectors.base import NeedsReconnect

WS = '0f0e0d0c-0b0a-4908-8706-050403020100'


def _id_token(aud, sub):
    b = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip('=')
    return f"{b({})}.{b({'iss': 'https://accounts.google.com', 'aud': aud, 'sub': sub, 'email': sub + '@example.com'})}.sig"


class Google:
    """Google's token endpoint: a lasting token works only with the app it was given to."""
    def __init__(self):
        self.apps, self.given, self.revoked = {'app-1': 's1', 'app-2': 's2'}, {}, []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def post(self, url, data, headers=None):
        if 'client_id' not in data:
            self.revoked.append(data['token'])
            return Answer(200, {})
        app = data['client_id']
        if self.apps.get(app) != data['client_secret']:
            return Answer(401, {'error': 'invalid_client'})
        if data['grant_type'] == 'authorization_code':
            token = f"1//{data['code']}"
            self.given[token] = app
            return Answer(200, {'access_token': 'ya29.' + data['code'], 'refresh_token': token, 'id_token': _id_token(app, data['code'])})
        if self.given.get(data['refresh_token']) != app:
            return Answer(400, {'error': 'invalid_grant'})
        return Answer(200, {'access_token': 'ya29.new'})


class Answer:
    def __init__(self, status, body):
        self.status_code, self.body = status, body

    def json(self):
        return self.body


@pytest.fixture
def server(monkeypatch):
    monkeypatch.setenv('KALMEX_SELF_HOST', '1')
    for name in google.APP:
        monkeypatch.delenv(name, raising=False)
    there, saved = Google(), {}
    monkeypatch.setattr(google, '_client', lambda *a, **k: there)
    monkeypatch.setattr('services.connections.connection', lambda name, workspace_id=None: saved.get(name))
    use = lambda cid, secret: saved.update(dict(zip(google.APP, (cid, secret))))
    use('app-1', 's1')
    return there, use


def _exchange(a, code):
    with base.for_business(WS):
        return a.exchange(code=code, code_verifier='v', redirect_uri='http://localhost:8080/api/connections/oauth/return')


def _refresh(a, kept):
    with base.for_business(WS):
        return a.refresh(kept)


def test_a_second_accounts_app_leaves_the_first_account_connected(server):
    _, use = server
    a = google.GoogleAdapter()
    first = _exchange(a, 'one').refresh_token
    use('app-2', 's2')
    second = _exchange(a, 'two').refresh_token
    assert _refresh(a, first).access_token == _refresh(a, second).access_token == 'ya29.new'
    assert _refresh(a, first).refresh_token is None          # what is kept stays as it is


def test_a_token_kept_alone_takes_its_app_along_at_its_next_renewal(server):
    there, use = server
    a = google.GoogleAdapter()
    there.given['1//old'] = 'app-1'
    kept = _refresh(a, '1//old').refresh_token
    use('app-2', 's2')
    assert _refresh(a, kept).access_token == 'ya29.new'
    with pytest.raises(NeedsReconnect):
        _refresh(a, '1//old')          # alone it would have ended with the new app: the fault this file guards


def test_signing_in_again_goes_through_the_accounts_own_app(server):
    _, use = server
    a = google.GoogleAdapter()
    first = _exchange(a, 'one').refresh_token
    use('app-2', 's2')
    ask = lambda: a.authorize_url(state='s', code_challenge='c', scopes=['openid'], redirect_uri='http://localhost:8080/r')
    with base.for_business(WS):
        with a.app_of(first):
            assert 'client_id=app-1&' in ask()
        with a.app_of(''):
            assert 'client_id=app-2&' in ask()


def test_disconnecting_sends_google_the_token_and_nothing_else(server):
    there, _ = server
    a = google.GoogleAdapter()
    first = _exchange(a, 'one').refresh_token
    with base.for_business(WS):
        assert a.revoke(first).outcome == 'revoked'
    assert there.revoked == ['1//one']


def test_the_secret_and_the_token_are_masked_each_alone(server, monkeypatch):
    masked = []
    monkeypatch.setattr('services.vault._remember', lambda ws, value, name: masked.append((ws, value)))
    _exchange(google.GoogleAdapter(), 'one')
    assert {(WS, 's1'), (WS, '1//one')} <= set(masked)


def test_the_servers_own_app_changes_nothing(server, monkeypatch):
    monkeypatch.setenv(google.APP[0], 'app-1')
    monkeypatch.setenv(google.APP[1], 's1')
    a = google.GoogleAdapter()
    kept = _exchange(a, 'one').refresh_token
    assert kept == '1//one' and _refresh(a, kept).refresh_token is None


def test_signing_in_again_keeps_the_accounts_app_also_when_the_server_got_one_of_its_own(server, monkeypatch):
    a = google.GoogleAdapter()
    first = _exchange(a, 'one').refresh_token
    monkeypatch.setenv(google.APP[0], 'app-2')
    monkeypatch.setenv(google.APP[1], 's2')
    with base.for_business(WS), a.app_of(first):
        again = a.exchange(code='again', code_verifier='v', redirect_uri='http://localhost:8080/r').refresh_token
    assert _refresh(a, again).access_token == 'ya29.new'          # alone it would have been renewed with the server's app and refused


@pytest.mark.parametrize('broken', ['{', '{}', '[]', '{"id": "app-1", "token": "t"}', ''])
def test_what_can_not_be_read_asks_to_sign_in_again_and_can_be_removed(server, broken):
    there, _ = server
    a, kept = google.GoogleAdapter(), google.WITH_APP + broken
    with pytest.raises(NeedsReconnect):
        _refresh(a, kept)
    with base.for_business(WS):
        assert a.revoke(kept).outcome == 'already_invalid' and there.revoked == []
        with a.app_of(kept):
            assert a.configured()[0] in (True, False)


@pytest.mark.parametrize('own,outcome', [(True, 'revoked'), (False, 'kept_in_use_elsewhere')])
def test_an_access_given_to_the_businesss_own_app_is_ended_though_another_business_has_the_account(server, monkeypatch, own, outcome):
    from services.connectors import flow
    there, _ = server
    kept = _exchange(google.GoogleAdapter(), 'one').refresh_token if own else '1//one'
    for name, value in {'row': {'provider': 'google', 'token_version': 1}, 'may_change': True, 'shared': True, 'tokens': ('', kept), 'remove': 2}.items():
        monkeypatch.setattr(flow.store, name, lambda *a, value=value: value)
    assert flow.disconnect(WS, 'c1')['provider_revoke'] == outcome
    assert there.revoked == (['1//one'] if own else [])
