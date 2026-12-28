"""Feature 5.1, the connection framework, without a database: the pieces every connection relies on.

The database tests (db/tests/test_connections*.py) run the whole flow against the Google stand-in; these check
the parts that must hold on their own: PKCE, the state, the Google adapter's reading of Google's answers, the
states a screen shows, the chat's sentences in English and Hebrew, and that an authorization code or a token
never stays in a log line.
"""
import base64
import hashlib
import json

import pytest


@pytest.fixture(autouse=True)
def signing_key(monkeypatch):
    monkeypatch.setenv('SUPABASE_SERVICE_ROLE_KEY', 'unit-test-service-key')


def test_pkce_verifier_is_derived_never_stored_and_matches_google_rules():
    from services.connectors import flow
    state = flow.new_state('0f0e0d0c-0b0a-4908-8706-050403020100')
    v = flow.code_verifier(state)
    assert 43 <= len(v) <= 128 and all(c.isalnum() or c in '-._~' for c in v)
    assert v == flow.code_verifier(state) and v != flow.code_verifier(flow.new_state('0f0e0d0c-0b0a-4908-8706-050403020100'))
    challenge = base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).decode().rstrip('=')
    assert flow.code_challenge(v) == challenge
    assert len(flow.state_hash(state)) == 64 and flow.state_hash(state) != hashlib.sha256(state.encode()).hexdigest()
    assert flow.workspace_of(state) == '0f0e0d0c-0b0a-4908-8706-050403020100'
    assert flow.workspace_of('evil.' + 'x' * 43) is None and flow.workspace_of('') is None


def _id_token(claims):
    b = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip('=')
    return f"{b({'alg': 'RS256'})}.{b(claims)}.sig"


def test_the_google_adapter_reads_the_account_from_the_id_token_and_checks_aud(monkeypatch):
    from services.connectors.google import GoogleAdapter
    monkeypatch.setenv('GOOGLE_OAUTH_CLIENT_ID', 'cid')
    a = GoogleAdapter()
    good = a._grant({'access_token': 'ya29.x', 'expires_in': 3599, 'scope': 'openid email x', 'refresh_token': '1//0r',
                     'id_token': _id_token({'iss': 'https://accounts.google.com', 'aud': 'cid', 'sub': '123', 'email': 'a@b.c'})})
    assert (good.account_id, good.account_name, good.scopes, good.refresh_token) == ('123', 'a@b.c', ('openid', 'email', 'x'), '1//0r')
    other = a._grant({'access_token': 'ya29.x', 'id_token': _id_token({'iss': 'https://accounts.google.com', 'aud': 'someone-else',
                                                                       'sub': '9'})})
    assert other.account_id == ''          # another app's ID token is not believed
    assert a.missing(['mail', 'calendar'], good.scopes) == ['mail', 'calendar']
    assert a.missing(['mail'], ['https://www.googleapis.com/auth/gmail.readonly']) == []


def test_the_stand_in_address_is_honoured_only_on_this_machine(monkeypatch):
    from services.connectors import google
    monkeypatch.setenv('KALMEX_GOOGLE_BASE', 'http://127.0.0.1:8790')
    assert google.endpoints().token == 'http://127.0.0.1:8790/token'
    monkeypatch.setenv('KALMEX_GOOGLE_BASE', 'https://evil.example.com')
    assert google.endpoints() == google.REAL


def test_states_have_sentences_in_english_and_hebrew_and_never_say_empty():
    from services.connectors.chat import asked_services, sentence
    item = {'provider': 'google', 'label': 'Sales mailbox', 'kind': 'needs_reconnect', 'reason': 'revoked_or_expired'}
    en, he = sentence(item, 'en', 'mail'), sentence(item, 'he', 'mail')
    assert 'needs reconnecting' in en and 'Sales mailbox' in en and 'your mail' in en
    assert 'חיבור מחדש' in he and 'Sales mailbox' in he
    down = sentence({**item, 'kind': 'unavailable'}, 'en', 'mail')
    assert 'does not mean it is empty' in down
    assert asked_services('Do I have new emails?') == ['mail']
    assert asked_services('יש לי מיילים חדשים?') == ['mail']
    assert asked_services("What's on my calendar tomorrow?") == ['calendar']
    assert asked_services('Hello there') == []


def test_a_code_a_state_and_google_tokens_never_stay_in_a_log_line():
    from voice_worker.log_security import redact
    line = '127.0.0.1:5 - "GET /connections/oauth/return?code=4/0AbCdEfGhIjKlMnOpQrStUvWxYz&scope=email&state=w.abc HTTP/1.1" 303'
    out = redact(line)
    assert '4/0Ab' not in out and 'w.abc' not in out and 'code=[REDACTED]' in out and 'state=[REDACTED]' in out
    assert 'scope=email' in out                               # what is not a secret stays readable
    tokens = redact('refreshed ya29.a0AfH6SMBxxxxxxxxxxxxxxxxxxxxxxxxxx with 1//0gAbcdefghijklmnopqrstuvwxyz0')
    assert 'ya29.a0' not in tokens and '1//0g' not in tokens
    assert redact('error code=500 status') == 'error code=500 status'


@pytest.mark.parametrize('status,chip', [('connected', 'done'), ('needs_reconnect', 'needs'), ('error', 'failed')])
def test_the_database_states_are_the_documented_three(status, chip):
    """docs/evidence/s23/STATES.md: three stored states (disconnected is no row); the web app maps them to kit
    chips (frontend/src/shell/workspace/connectionsClient.js stateChip)."""
    from pathlib import Path
    import re
    from db.tools import final_schema
    check = re.search(r'constraint kalmex_connections_status_check check \((.*)\)', final_schema.text(), re.I).group(1)
    assert re.findall(r"'(\w+)'", check) == ['connected', 'needs_reconnect', 'error']
    js = (Path(__file__).resolve().parents[2] / 'frontend' / 'src' / 'shell' / 'workspace' / 'connectionsClient.js').read_text(
        encoding='utf-8')
    assert f"'{status}'" in js and f"'{chip}'" in js


# ------------------------------------------------------------------ the S23 follow-up


@pytest.mark.parametrize('stored,expected', [
    ('connected', ('connected', 'connected', 'error', 'needs_reconnect', 'connected')),
    ('error', ('connected', 'error', 'error', 'needs_reconnect', 'connected')),
    ('needs_reconnect', ('connected', 'needs_reconnect', 'needs_reconnect', 'needs_reconnect', 'connected')),
])
@pytest.mark.parametrize('result,failures,column', [
    ('ok', 0, 0), ('unavailable', 1, 1), ('unavailable', 2, 1), ('unavailable', 3, 2),
    ('unavailable', 4, 2), ('refused', 0, 3), ('lost_scope', 0, 4),
])
def test_account_check_state_table(stored, expected, result, failures, column):
    from services.connectors.base import checked_account_status

    assert checked_account_status(stored, result, failures) == expected[column]


def _google_error(code, reason, status, message='', details=None):
    body = {'error': {'code': code, 'message': message or reason,
                      'errors': [{'message': message or reason, 'domain': 'usageLimits', 'reason': reason}], 'status': status}}
    if details:
        body['error']['details'] = details
    return body


@pytest.mark.parametrize('code,body,reason', [
    (403, _google_error(403, 'insufficientPermissions', 'PERMISSION_DENIED', 'Request had insufficient authentication scopes.'),
     'scope_missing'),
    (403, _google_error(403, 'rateLimitExceeded', 'PERMISSION_DENIED', 'Rate Limit Exceeded'), 'rate_limited'),
    (403, _google_error(403, 'userRateLimitExceeded', 'PERMISSION_DENIED', 'User Rate Limit Exceeded'), 'rate_limited'),
    (403, _google_error(403, 'dailyLimitExceeded', 'PERMISSION_DENIED', 'Daily Limit Exceeded'), 'rate_limited'),
    (403, _google_error(403, 'accessNotConfigured', 'PERMISSION_DENIED', 'Gmail API has not been used in project 1 before or it '
                        'is disabled.', [{'@type': 'type.googleapis.com/google.rpc.ErrorInfo', 'reason': 'SERVICE_DISABLED'}]),
     'api_disabled'),
    (403, _google_error(403, 'domainPolicy', 'PERMISSION_DENIED', 'The domain administrators have disabled Gmail apps.'),
     'blocked_by_admin'),
    (403, _google_error(403, 'forbidden', 'PERMISSION_DENIED', 'Forbidden'), 'provider_refused'),
    (429, _google_error(429, 'rateLimitExceeded', 'RESOURCE_EXHAUSTED', 'Too many concurrent requests for user'), 'rate_limited'),
    (500, _google_error(500, 'backendError', 'INTERNAL', 'Backend Error'), 'provider_unavailable'),
    (503, {}, 'provider_unavailable'),
])
def test_a_google_refusal_is_lost_access_only_when_a_permission_is_gone(code, body, reason):
    """VERIFY.md W2: a 403 is not always a revoke. Only a missing permission means "needs reconnecting"; a rate
    limit, the API switched off in the platform's project or a domain's policy is a problem with its reason."""
    from services.connectors.base import LOST_ACCESS, PROBLEMS
    from services.connectors.google import refusal
    assert refusal(code, body) == reason
    assert (reason in LOST_ACCESS) == (reason == 'scope_missing') and (reason in PROBLEMS or reason in LOST_ACCESS)


def test_the_probe_reports_a_rate_limit_as_a_problem_not_as_a_lost_permission(monkeypatch):
    from services.connectors import google

    class Answer:
        def __init__(self, code, body):
            self.status_code, self._body = code, body

        def json(self):
            return self._body

    answers = {'userinfo': Answer(200, {'sub': '1'}),
               'profile': Answer(403, _google_error(403, 'userRateLimitExceeded', 'PERMISSION_DENIED'))}

    class Client:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get(self, url, **kw):
            return answers['profile' if url.endswith('/profile') else 'userinfo']
    monkeypatch.setattr(google, '_client', lambda: Client())
    probe = google.GoogleAdapter().probe('ya29.token', ['mail'])
    assert (probe.outcome, probe.reason) == ('unavailable', 'rate_limited'), probe
    answers['profile'] = Answer(403, _google_error(403, 'insufficientPermissions', 'PERMISSION_DENIED'))
    probe = google.GoogleAdapter().probe('ya29.token', ['mail'])
    assert (probe.outcome, probe.reason) == ('forbidden', 'scope_missing'), probe


@pytest.mark.parametrize('error,reason', [('admin_policy_enforced', 'blocked_by_admin'), ('unauthorized_client', 'app_refused'),
                                          ('deleted_client', 'app_refused'), ('invalid_client', 'app_refused'),
                                          ('something_new', 'provider_refused')])
def test_lasting_refresh_refusals_are_problems_with_their_reason(monkeypatch, error, reason):
    """VERIFY.md W9: a refusal of the refresh other than invalid_grant is not "could not reach Google"."""
    from services.connectors import google
    from services.connectors.base import ProviderUnavailable
    monkeypatch.setenv('GOOGLE_OAUTH_CLIENT_ID', 'cid')
    monkeypatch.setenv('GOOGLE_OAUTH_CLIENT_SECRET', 'secret')
    monkeypatch.setattr(google.GoogleAdapter, '_token_call', lambda self, data: {'_error': error, '_status': 400})
    with pytest.raises(ProviderUnavailable) as got:
        google.GoogleAdapter().refresh('1//0refresh')
    assert got.value.reason == reason


def test_a_problem_is_said_without_reconnect_and_a_partial_read_says_it_is_not_complete():
    from services.connectors.chat import sentence
    for reason in ('rate_limited', 'api_disabled', 'blocked_by_admin', 'app_refused', 'provider_refused',
                   'storage_unavailable', 'provider_unavailable'):
        for lang in ('en', 'he'):
            text = sentence({'provider': 'google', 'label': 'Sales mailbox', 'kind': 'unavailable', 'reason': reason},
                            lang, 'mail')
            assert 'Sales mailbox' in text
            if lang == 'en':
                assert 'does not mean it is empty' in text and 'Reconnect it' not in text, text
            else:
                assert 'זה לא אומר שאין בו כלום' in text and 'אפשר לחבר מחדש' not in text, text
    part = sentence({'provider': 'google', 'label': 'Sales mailbox', 'kind': 'partial', 'read': 8, 'asked': 10}, 'en', 'mail')
    assert '8 of 10 messages' in part and '2 could not be read' in part and 'not complete' in part
    assert 'מתוך 10' in sentence({'provider': 'google', 'label': 'X', 'kind': 'partial', 'read': 8, 'asked': 10}, 'he', 'mail')


def test_connection_tokens_are_redacted_by_shape_and_a_bounded_recent_set_not_a_growing_list(monkeypatch):
    """VERIFY.md W3: every refreshed token used to join the redaction list for good (3 s per log line at
    20,000 tokens). Now: the RECENT_TOKENS newest exactly, every Google token by its shape; the costs stay flat."""
    import secrets
    import time
    from collections import OrderedDict
    from services import vault
    from voice_worker import log_security as logs
    monkeypatch.setattr(vault, '_recent', OrderedDict())
    monkeypatch.setattr(vault, '_patterns', {})
    monkeypatch.setattr(logs, '_recent', OrderedDict())
    monkeypatch.setattr(logs, '_recent_pattern', {'re': None, 'dirty': False})
    known_before = vault.known_count()
    first = 'ya29.a0' + secrets.token_urlsafe(96)
    vault._remember('ws', first, 'conn:00000000-0000-4000-8000-000000000001:access')
    for i in range(20000):
        vault._remember('ws', 'ya29.a0' + secrets.token_urlsafe(96), f'conn:{i}:access')
    assert vault.recent_count() == vault.RECENT_TOKENS and logs.recent_count() == logs.RECENT_TOKENS
    assert vault.known_count() == known_before            # connection tokens never join the lasting list
    newest = 'ya29.a0' + secrets.token_urlsafe(96)
    shapeless = 'zz-' + secrets.token_urlsafe(40)          # a provider without a known token shape
    t0 = time.perf_counter()
    vault._remember('ws', newest, 'conn:x:access')
    vault._remember('ws', shapeless, 'conn:y:access')
    line = logs.redact(f'refreshed {newest} {shapeless} and an old one {first}')
    first_line = time.perf_counter() - t0
    assert newest not in line and shapeless not in line and first not in line, line
    t0 = time.perf_counter()
    for i in range(200):
        logs.redact(f'an ordinary log line {i} of a busy server, nothing secret in it at all')
    per_line = (time.perf_counter() - t0) / 200
    t0 = time.perf_counter()
    masked = vault.scrub_bytes(f'{newest} {first} {shapeless}'.encode(), 'ws')
    first_scrub = time.perf_counter() - t0
    assert newest.encode() not in masked and first.encode() not in masked and shapeless.encode() not in masked
    # measured on the build machine: about 0.03 s, 0.0002 s and 0.06 s (before: 3.2 s, 0.014 s and 3.1 s)
    assert first_line < 1.0 and per_line < 0.005 and first_scrub < 1.0, (first_line, per_line, first_scrub)


def test_the_response_guard_never_changes_base64_by_a_chance_token_shape():
    from services import vault
    body = b'{"image": "data:image/png;base64,iVBORw0KGgo/1//0AAAAAAAAAAAAAAAAAAAAAAAAAA+ya29.not-after-base64"}'
    assert vault.scrub_bytes(body) == body
    token = b'ya29.a0AfH6SMBxxxxxxxxxxxxxxxxxxxxxxxxxx'
    assert token not in vault.scrub_bytes(b'{"detail": "' + token + b'"}')


def test_google_tool_failure_uses_status_without_provider_body(monkeypatch, caplog):
    import asyncio
    from types import SimpleNamespace
    import httpx
    from services.connectors import google_tools, use
    from services.connectors.base import ConnectionUnavailable

    provider_detail = 'private stand-in provider detail'
    status = []
    monkeypatch.setattr(use.store, 'set_status', lambda *args: status.append(args))
    box = google_tools.GoogleRequest(SimpleNamespace(workspace_id='work'), {
        'id': 'account', 'provider': 'google', 'label': 'Mailbox', 'services': ['mail'],
    }, 'mail')
    response = httpx.Response(429, json={'error': {'message': provider_detail}})
    with pytest.raises(ConnectionUnavailable) as caught:
        asyncio.run(box.fail(response, 'reading the mail'))
    assert caught.value.info.reason == 'rate_limited'
    assert (status and provider_detail not in repr(status) and provider_detail not in str(caught.value)
            and provider_detail not in caplog.text)


@pytest.mark.parametrize('code,body,reason', [
    (429, {'error': {'code': 429, 'status': 'RESOURCE_EXHAUSTED'}}, 'rate_limited'),
    (503, {'error': {'code': 503, 'status': 'UNAVAILABLE'}}, 'provider_unavailable'),
    (500, {'error': {'code': 500, 'status': 'INTERNAL'}}, 'provider_unavailable'),
    (403, {'error': {'code': 403, 'status': 'PERMISSION_DENIED', 'message': 'Request had insufficient '
                     'authentication scopes.', 'errors': [{'reason': 'insufficientPermissions'}]}}, 'scope_missing'),
])
def test_a_google_refusal_never_carries_the_access_token(monkeypatch, caplog, code, body, reason):
    """A real-looking access token on a refused call: it is in no error, notice, stored status or log line."""
    import asyncio
    import secrets
    from types import SimpleNamespace
    import httpx
    from services.connectors import google_tools, use
    from services.connectors.base import ConnectorError

    token = 'ya29.' + secrets.token_urlsafe(60)
    status = []
    monkeypatch.setattr(use.store, 'set_status', lambda *args: status.append(args))
    # a missing permission is recorded as the service's lost scopes, never as a status
    monkeypatch.setattr(use.store, 'scope_lost', lambda *args: status.append(args))
    monkeypatch.setattr(use.store, 'version_of', lambda ws, cid, access: 3 if access == token else None)
    caplog.set_level('DEBUG')
    box = google_tools.GoogleRequest(SimpleNamespace(workspace_id='work'), {
        'id': 'account', 'provider': 'google', 'label': 'Mailbox', 'services': ['mail'],
        'scopes': ['openid', 'email', 'https://www.googleapis.com/auth/gmail.readonly'],
    }, 'mail')
    box.token = token
    seen = []

    def answer(request):
        seen.append(request.headers['Authorization'])
        return httpx.Response(code, json=body)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
            return await box.checked(client, 'GET', 'https://gmail.test/messages', 'reading the mail')

    with use.collect() as notices, pytest.raises(ConnectorError) as caught:
        asyncio.run(run())
    assert seen == [f'Bearer {token}'] and caught.value.info.reason == reason
    written = ' '.join([str(caught.value), repr(caught.value.info), repr(notices), repr(status), caplog.text])
    assert status and notices and token not in written and token[5:25] not in written


def test_google_rows_follow_the_askers_role_and_connection():
    from services.agent.kinds import default_modes
    from services.brain import abilities

    inputs = {'modes': default_modes(), 'absent': ['read_email', 'search_email', 'get_free_busy', 'get_calendar',
                                                  'add_calendar_block'], 'flags': {}, 'paused': False}
    for key in ('read_email', 'calendar_read', 'calendar_block'):
        member = abilities.row(abilities.derive({**inputs, 'owner': False}), key)
        assert (member['status'], member['reason_code']) == ('switched_off', 'owner_only')
        fresh = abilities.row(abilities.derive({**inputs, 'owner': True}), key)
        assert (fresh['status'], fresh['connection']) == ('needs_connection', 'google')
        live = abilities.row(abilities.derive({**inputs, 'owner': True, 'absent': []}), key)
        assert live['status'] == 'yes'


def test_private_google_access_uses_the_work_person_even_in_owner_context(monkeypatch):
    from services.agent.connectors import ToolContext
    from services.connectors import google_tools
    from services.stated_facts import provider
    from services import supabase_client
    from services.tenancy import workspace_context

    monkeypatch.setattr(supabase_client, 'get_supabase', lambda: object())
    monkeypatch.setattr(provider, '_member_role', lambda _, ws, person: 'owner' if (ws, person) == ('ws', 'a') else None)
    monkeypatch.setattr(google_tools.flow, 'flag_on', lambda ws: True)
    monkeypatch.setattr(google_tools.use, 'holds', lambda ws, provider, service: service == 'mail')
    with workspace_context('ws', 'owner', 'a'):
        assert google_tools.allowed(ToolContext('ws', 'a', ''), 'mail') is None
        assert google_tools.allowed(ToolContext('ws', 'b', ''), 'mail') == 'owner_only'
        assert google_tools.allowed(ToolContext('ws', None, ''), 'mail') == 'owner_only'
    # S23 - CONNECTIONS-LIST fix 2: every run carries its author; the door judges that author, so a run with no
    # author is refused even for the owner's tool context, and the owner's own run reaches the next check
    with workspace_context('ws'):
        assert google_tools.allowed(ToolContext('ws', 'a', ''), 'calendar') == 'owner_only'
    with workspace_context('ws', None, 'a'):
        assert google_tools.allowed(ToolContext('ws', 'a', ''), 'calendar') == 'not_connected'
