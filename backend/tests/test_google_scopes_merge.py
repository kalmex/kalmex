"""S10 - GOOGLE-SCOPES-MERGE: one account, several services. Connecting a second service keeps the first; one missing
permission blocks only its own service.

Why it failed (7 Dec 2026, staging): Calendar then Gmail on one Google account left one connection row with services
[calendar, drafts, mail] and the scopes of the second grant only; the check then marked the whole account
needs_reconnect / scope_missing, so mail was refused although its permission was there.

The general rule (backend/services/connectors/base.py): what the account has granted is what the provider's token
response confirms (the consent asks Google to include earlier grants), and each service's state follows its own scopes.

Without a database: the store below keeps the rows the way the database functions write them (kalmex_connection_complete:
services merged, scopes replaced by the token response's; kalmex_connection_scope_lost: scopes removed for one token
version only). Google answers through httpx's mock transport with token responses in the shape of Google's
documentation (Using OAuth 2.0 for Web Server Applications, read 7 Dec 2026: access_token, expires_in, refresh_token,
scope as space-separated strings, token_type, id_token) and its API refusal for a missing permission (403
insufficientPermissions). The real consent is proven only by the owner's reconnect on the test site.
"""
from __future__ import annotations

import asyncio
import base64
import json
import secrets
from types import SimpleNamespace
from urllib.parse import parse_qsl, urlsplit

import httpx
import pytest

CLIENT = 'kalmex-test.apps.googleusercontent.com'
WS = '0f0e0d0c-0b0a-4908-8706-050403020100'
READ = 'https://www.googleapis.com/auth/gmail.readonly'
COMPOSE = 'https://www.googleapis.com/auth/gmail.compose'
CAL = 'https://www.googleapis.com/auth/calendar.events'
INSUFFICIENT = {'error': {'code': 403, 'message': 'Request had insufficient authentication scopes.',
                          'errors': [{'message': 'Insufficient Permission', 'domain': 'global',
                                      'reason': 'insufficientPermissions'}], 'status': 'PERMISSION_DENIED'}}


def _id_token(sub, email):
    b = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip('=')
    return f"{b({'alg': 'RS256'})}.{b({'iss': 'https://accounts.google.com', 'aud': CLIENT, 'sub': sub, 'email': email})}.sig"


class Google:
    """Google's side for one account: what it granted this app, the consent, the token endpoint, the APIs."""

    def __init__(self):
        self.granted: list[str] = []       # what the account grants this app now
        self.combine = True                # honours include_granted_scopes (False: an earlier grant no longer counts)
        self.decline: set[str] = set()     # scopes the person unticks at the consent
        self.tokens: dict[str, tuple] = {}
        self.calls: list[str] = []
        self.asked: list[dict] = []

    def consent(self, url: str) -> str:
        q = dict(parse_qsl(urlsplit(url).query))
        self.asked.append(q)
        given = [s for s in q['scope'].split() if s not in self.decline]
        if q.get('include_granted_scopes') == 'true' and self.combine:
            given = list(dict.fromkeys(self.granted + given))
        self.granted = given
        return 'code-' + secrets.token_hex(4)

    def token_call(self, data: dict) -> dict:
        access, refresh = 'ya29.' + secrets.token_urlsafe(20), '1//0' + secrets.token_urlsafe(20)
        self.tokens[access] = tuple(self.granted)
        return {'access_token': access, 'expires_in': 3599, 'refresh_token': refresh, 'token_type': 'Bearer',
                'scope': ' '.join(self.granted), 'id_token': _id_token('1001', 'owner@example.test')}

    def api(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request.url.path)
        scopes = self.tokens.get(request.headers.get('Authorization', '').removeprefix('Bearer '), ())
        need = {'/v1/userinfo': None, '/gmail/v1/users/me/profile': READ, '/gmail/v1/users/me/drafts': COMPOSE,
                '/calendar/v3/calendars/primary/events': CAL}.get(request.url.path)
        if need and need not in scopes:
            return httpx.Response(403, json=INSUFFICIENT)
        return httpx.Response(200, json={'sub': '1001', 'email': 'owner@example.test', 'items': []})


class Store:
    """The connection rows as the database functions write them."""

    def __init__(self):
        self.rows: dict[str, dict] = {}
        self.attempts: dict[str, dict] = {}
        self.statuses: list[tuple] = []
        self.lost: list[tuple] = []
        self.cache: dict = {}

    def begin(self, ws, provider, label, services, scopes, state_hash, connection_id=None, login_hint=None):
        self.attempts[state_hash] = {'attempt_id': secrets.token_hex(4), 'provider': provider, 'label': label,
                                     'services': list(services), 'connection_id': connection_id, 'scopes': list(scopes)}
        return 'attempt'

    def claim(self, ws, state_hash):
        return self.attempts.pop(state_hash)

    def complete(self, ws, attempt_id, cid, grant, status, reason, *rest):
        attempt = self._attempt
        row = self.rows.get(cid)
        if row is None:
            self.rows[cid] = {'id': cid, 'provider': 'google', 'label': attempt['label'], 'account_id': grant.account_id,
                              'account_name': grant.account_name, 'services': sorted(attempt['services']),
                              'scopes': list(grant.scopes), 'status': status, 'status_reason': reason,
                              'status_detail': None, 'failures': 0, 'token_version': 1, 'access_expires_at': None,
                              'created_at': '2026-12-07T07:46:00Z'}
        else:       # on conflict: scopes replaced by the token response's, services merged
            row.update(scopes=list(grant.scopes), services=sorted(set(row['services']) | set(attempt['services'])),
                       status=status, status_reason=reason, status_detail=None, failures=0,
                       token_version=row['token_version'] + 1, account_name=grant.account_name)
        from services.connectors import store
        store._cache[(str(ws), cid)] = (self.rows[cid]['token_version'], grant.access_token, grant.refresh_token)
        self.cache[cid] = store._cache[(str(ws), cid)]
        return cid

    def scope_lost(self, ws, cid, version, scopes):
        self.lost.append((cid, version, tuple(scopes)))
        row = self.rows[cid]
        if row['token_version'] != version or not set(row['scopes']) & set(scopes):
            return False
        row['scopes'] = [s for s in row['scopes'] if s not in scopes]
        return True

    def store_access(self, ws, cid, holder, sealed_access, expires_at, sealed_refresh=None, refresh_hint=None):
        row = self.rows[cid]
        row.update(token_version=row['token_version'] + 1, status='connected', status_reason=None, status_detail=None,
                   failures=0)
        refresh = sealed_refresh['ciphertext'] if sealed_refresh else self.cache[cid][2]
        self.cache[cid] = row['token_version'], sealed_access['ciphertext'], refresh
        return row['token_version']

    def set_status(self, ws, cid, status, reason='', detail='', holder=None):
        self.statuses.append((cid, status, reason))
        row = self.rows[cid]
        row.update(status=status if status != 'unavailable' else row['status'], status_reason=reason or None,
                   status_detail=detail or None, failures=row['failures'] + 1 if status == 'unavailable' else 0)
        return row['status']


@pytest.fixture
def world(monkeypatch):
    from services import vault
    from services.connectors import flow, google, store, use
    monkeypatch.setenv('SUPABASE_SERVICE_ROLE_KEY', 'unit-test-service-key')
    monkeypatch.setenv('GOOGLE_OAUTH_CLIENT_ID', CLIENT)
    monkeypatch.setenv('GOOGLE_OAUTH_CLIENT_SECRET', 'secret')
    monkeypatch.setenv('KALMEX_BACKEND_URL', 'https://api.test')
    g, s = Google(), Store()

    def begin(*args, **kwargs):
        return s.begin(*args, **kwargs)

    def claim(ws, state_hash):
        s._attempt = s.claim(ws, state_hash)
        return s._attempt

    monkeypatch.setattr(store, 'begin', begin)
    monkeypatch.setattr(store, 'claim', claim)
    monkeypatch.setattr(store, 'complete', s.complete)
    monkeypatch.setattr(store, 'rows', lambda ws, provider=None: [dict(r) for r in s.rows.values()])
    monkeypatch.setattr(store, 'row', lambda ws, cid: dict(s.rows[cid]) if cid in s.rows else None)
    monkeypatch.setattr(store, 'seal', lambda ws, cid, kind, value: {'key_id': 'k', 'ciphertext': value, 'nonce': 'n'})
    monkeypatch.setattr(store, 'forget', lambda *a, **k: None)
    monkeypatch.setattr(store, 'rename', lambda ws, cid, label: s.rows[cid].update(label=label))
    monkeypatch.setattr(store, 'scope_lost', s.scope_lost)
    monkeypatch.setattr(store, 'set_status', s.set_status)
    monkeypatch.setattr(store, 'store_access', s.store_access)
    monkeypatch.setattr(store, 'lease', lambda *a: True)
    from services.connectors import chat
    monkeypatch.setattr(chat, 'language', lambda ws=None: 'en')
    monkeypatch.setattr(vault, '_rows', lambda ws, names: [
        {'access': s.cache[cid][1]} for cid in s.rows if store.secret_name(cid, 'access') in names
    ])
    monkeypatch.setattr(vault, 'decrypt', lambda ws, name, entry: entry['access'])
    monkeypatch.setattr(store, '_cache', {})          # the process's token cache, as the real complete and refresh fill it
    monkeypatch.setattr(google.GoogleAdapter, '_token_call', lambda self, data: g.token_call(data))
    monkeypatch.setattr(google, '_client', lambda: httpx.Client(transport=httpx.MockTransport(g.api)))
    monkeypatch.setattr(use, '_fresh', lambda row: True)
    monkeypatch.setattr(flow, 'flag_on', lambda ws: True)
    return SimpleNamespace(google=g, store=s)


def connect(world, services):
    """Connect (the Connections window's button for these services), Google's consent, then the return page."""
    from services.connectors import flow
    started = flow.start(WS, 'google', '', services)
    code = world.google.consent(started['authorize_url'])
    state = dict(parse_qsl(urlsplit(started['authorize_url']).query))['state']
    return flow.complete(WS, state, code)


def reconnect(world, cid):
    from services.connectors import flow
    started = flow.start(WS, 'google', reconnect=cid)
    code = world.google.consent(started['authorize_url'])
    state = dict(parse_qsl(urlsplit(started['authorize_url']).query))['state']
    return started, flow.complete(WS, state, code)


def states(world, cid):
    from services.connectors import store
    return {k: v['status'] for k, v in store.public(world.store.rows[cid])['service_states'].items()}


def read(world, cid, service):
    """A tool's read of one service: the gate every tool passes (use.access_token with its service), then Google."""
    from services.connectors import use
    from services.connectors.base import ConnectionNeedsReconnect
    before = len(world.google.calls)
    try:
        use.access_token(WS, world.store.rows[cid], service=service)
        return 'read'
    except ConnectionNeedsReconnect as exc:
        assert len(world.google.calls) == before, 'a service without its permission reached Google'
        return f'needs_reconnect:{exc.info.reason}'


def check(world, cid):
    from services.connectors import health
    return health.check(WS, world.store.rows[cid])


# ------------------------------------------------------------------ connect A then B, one account

@pytest.mark.parametrize('first,second', [(['calendar'], ['mail', 'drafts']), (['mail', 'drafts'], ['calendar'])])
def test_a_second_service_connected_later_keeps_the_first(world, first, second):
    one = connect(world, first)
    two = connect(world, second)
    cid = one['connection']['id']
    assert two['connection']['id'] == cid, 'one account, one connection'
    # the consent asked Google to include the earlier grant; Google's token response confirmed all of it
    assert world.google.asked[-1]['include_granted_scopes'] == 'true'
    assert set(world.store.rows[cid]['scopes']) >= {READ, COMPOSE, CAL}
    assert two['outcome'] == 'connected' and two['missing'] == []
    assert states(world, cid) == {'calendar': 'connected', 'drafts': 'connected', 'mail': 'connected'}
    assert read(world, cid, 'mail') == 'read' and read(world, cid, 'calendar') == 'read'


@pytest.mark.parametrize('first,second,lost', [(['calendar'], ['mail', 'drafts'], ['calendar']),
                                               (['mail', 'drafts'], ['calendar'], ['drafts', 'mail'])])
def test_google_answering_without_the_earlier_grant_blocks_only_the_earlier_service(world, first, second, lost):
    """The test account's case: Google's token response of the second sign-in did not include the first grant. The
    stored scopes are that response's (never what Kalmex asked for); the earlier service needs reconnecting, the new
    one works, the account is connected."""
    cid = connect(world, first)['connection']['id']
    world.google.combine = False
    two = connect(world, second)
    row = world.store.rows[cid]
    assert row['status'] == 'connected' and row['status_reason'] is None
    assert sorted(two['missing']) == lost and two['outcome'] == 'needs_reconnect'
    assert {k for k, v in states(world, cid).items() if v == 'needs_reconnect'} == set(lost)
    for service in second:
        assert read(world, cid, service) == 'read'
    for service in lost:
        assert read(world, cid, service) == 'needs_reconnect:scope_missing'
    # the scheduled check reads only the granted services and leaves the account connected
    result = check(world, cid)
    assert result['status'] == 'connected' and world.store.rows[cid]['status'] == 'connected'
    assert not any(p.endswith('/events') for p in world.google.calls) or 'calendar' not in lost
    # Reconnect asks Google only for the lost services, with the earlier grants included; afterwards all work
    world.google.combine = True
    started, done = reconnect(world, cid)
    asked = world.google.asked[-1]
    assert sorted(started['services']) == lost and asked['include_granted_scopes'] == 'true'
    from services.connectors.registry import adapter
    assert set(asked['scope'].split()) == set(adapter('google').scopes_for(lost))
    assert done['outcome'] == 'connected'
    assert set(states(world, cid).values()) == {'connected'}


# ------------------------------------------------------------------ a permission removed later, for one service

def test_a_removed_permission_blocks_its_service_and_a_read_of_the_other_still_works(world):
    cid = connect(world, ['mail', 'drafts', 'calendar'])['connection']['id']
    # the calendar permission is gone at Google (its API answers 403 insufficientPermissions)
    world.google.granted = [s for s in world.google.granted if s != CAL]
    world.google.tokens = {k: tuple(s for s in v if s != CAL) for k, v in world.google.tokens.items()}
    result = check(world, cid)
    row = world.store.rows[cid]
    assert result['status'] == 'connected' and row['status'] == 'connected'
    assert not any(st[1] == 'needs_reconnect' for st in world.store.statuses), world.store.statuses
    assert CAL not in row['scopes'] and READ in row['scopes']
    assert states(world, cid) == {'calendar': 'needs_reconnect', 'drafts': 'connected', 'mail': 'connected'}
    assert read(world, cid, 'mail') == 'read'
    assert read(world, cid, 'calendar') == 'needs_reconnect:scope_missing'
    # a tool's own 403 on the calendar (GoogleRequest) never touches the account or the mail
    world.store.rows[cid]['scopes'].append(CAL)          # the record still says granted; Google refuses at use
    from services.connectors import google_tools
    from services.connectors.base import ConnectionNeedsReconnect
    box = google_tools.GoogleRequest(SimpleNamespace(workspace_id=WS), dict(world.store.rows[cid]), 'calendar')

    async def run():
        await box.open()
        async with httpx.AsyncClient(transport=httpx.MockTransport(world.google.api)) as client:
            return await box.checked(client, 'GET', 'https://g.test/calendar/v3/calendars/primary/events', 'calendar')
    with pytest.raises(ConnectionNeedsReconnect):
        asyncio.run(run())
    assert world.store.rows[cid]['status'] == 'connected' and CAL not in world.store.rows[cid]['scopes']
    assert read(world, cid, 'mail') == 'read'


def test_a_late_refusal_never_undoes_a_newer_sign_in(world):
    """A 403 about an older token (an older token_version) does not remove a permission a newer sign-in granted."""
    from services.connectors import use
    cid = connect(world, ['mail', 'calendar'])['connection']['id']
    old = dict(world.store.rows[cid])
    old_token = world.store.cache[cid][1]
    connect(world, ['calendar'])                     # a newer sign-in: version 2
    use.lost_permission(WS, old, ['calendar'], token=old_token)
    assert CAL in world.store.rows[cid]['scopes'] and not world.store.lost


# ------------------------------------------------------------------ the account itself, and the existing rows

def test_a_refused_account_still_blocks_every_service(world):
    cid = connect(world, ['mail', 'calendar'])['connection']['id']
    world.store.rows[cid].update(status='needs_reconnect', status_reason='revoked_or_expired')
    assert set(states(world, cid).values()) == {'needs_reconnect'}
    assert read(world, cid, 'mail') == 'needs_reconnect:revoked_or_expired'
    from services.connectors import flow
    assert sorted(flow.start(WS, 'google', reconnect=cid)['services']) == ['calendar', 'mail']


def test_the_test_accounts_row_comes_right_without_a_manual_edit(world):
    """The row of 7 Dec 08:00 on staging: services [calendar, drafts, mail], scopes of the Gmail grant only, the whole
    connection marked needs_reconnect / scope_missing. After the fix: mail and drafts read at once, calendar needs
    reconnecting; the next check (or Check now, or the first use) writes connected; Reconnect asks for calendar only."""
    cid = connect(world, ['mail', 'drafts'])['connection']['id']
    # the staging row as read on 7 Dec (read-only query of kalmex_connections), token values left out
    world.store.rows[cid].update(services=['calendar', 'drafts', 'mail'], status='needs_reconnect',
                                 status_reason='scope_missing', status_detail='a permission Kalmex needs was taken away',
                                 scopes=[COMPOSE, READ, 'openid', 'https://www.googleapis.com/auth/userinfo.email'])
    assert states(world, cid) == {'calendar': 'needs_reconnect', 'drafts': 'connected', 'mail': 'connected'}
    assert read(world, cid, 'mail') == 'read'
    assert read(world, cid, 'calendar') == 'needs_reconnect:scope_missing'
    from services.agent import connection_state
    from services.connectors import flow as flow_module
    facts = connection_state.facts(WS)
    assert [(f['services'], f['state']) for f in facts] == [(['calendar'], 'needs_reconnect')]
    assert check(world, cid)['status'] == 'connected' and world.store.rows[cid]['status'] == 'connected'
    assert sorted(flow_module.start(WS, 'google', reconnect=cid)['services']) == ['calendar']


def test_the_chat_before_a_turn_reads_mail_of_an_account_whose_calendar_needs_reconnecting(world, monkeypatch):
    from services.connectors import chat
    monkeypatch.setattr(chat, 'language', lambda ws=None: 'en')
    monkeypatch.setattr(chat, '_checked', lambda ws, row: row)
    cid = connect(world, ['mail', 'drafts'])['connection']['id']
    world.store.rows[cid].update(services=['calendar', 'drafts', 'mail'], status='needs_reconnect',
                                 status_reason='scope_missing')
    assert chat.answer('Any new mail today?', WS) is None             # the turn reads the mail as usual
    said, notices = chat.answer("What's on my calendar tomorrow?", WS)
    assert notices[0]['kind'] == 'needs_reconnect' and notices[0]['service'] == 'calendar'
    assert 'your calendar' in said and 'your mail' not in said


def test_a_permission_declined_at_the_consent_is_that_services_only(world):
    """Google's granular consent: the person unticks Calendar. The account is connected (its own state is never
    'needs_reconnect' for a missing permission); Calendar needs reconnecting; mail reads."""
    world.google.decline = {CAL}
    done = connect(world, ['mail', 'calendar'])
    cid = done['connection']['id']
    row = world.store.rows[cid]
    assert (row['status'], row['status_reason']) == ('connected', None), row
    assert done['outcome'] == 'needs_reconnect' and done['missing'] == ['calendar']
    assert states(world, cid) == {'calendar': 'needs_reconnect', 'mail': 'connected'}
    assert read(world, cid, 'mail') == 'read'


def test_every_service_that_lost_its_permission_is_found_by_one_check(world):
    cid = connect(world, ['mail', 'drafts', 'calendar'])['connection']['id']
    gone = {COMPOSE, CAL}
    world.google.granted = [s for s in world.google.granted if s not in gone]
    world.google.tokens = {k: tuple(s for s in v if s not in gone) for k, v in world.google.tokens.items()}
    assert check(world, cid)['status'] == 'connected'
    assert states(world, cid) == {'calendar': 'needs_reconnect', 'drafts': 'needs_reconnect', 'mail': 'connected'}
    assert read(world, cid, 'mail') == 'read'
