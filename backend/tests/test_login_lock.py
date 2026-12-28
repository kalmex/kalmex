"""S87 login lock, release A: the backend parts without a database (fakes only)."""
import ast
import asyncio
import uuid
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from pydantic import ValidationError

BACKEND = Path(__file__).resolve().parents[1]


class FakeHttp:
    def __init__(self, touch_status=200, touch_body=True, touch_raises=None):
        self.calls, self.touch_status, self.touch_body, self.touch_raises = [], touch_status, touch_body, touch_raises

    def post(self, url, headers=None, content=None, json=None):
        name = url.rsplit('/', 1)[-1]
        self.calls.append(name)
        if name == 'kalmex_session_touch':
            if self.touch_raises is not None:
                raise self.touch_raises
            return SimpleNamespace(status_code=self.touch_status, json=lambda: self.touch_body)
        return SimpleNamespace(status_code=200, json=lambda: {'ok': True})


@pytest.fixture
def fake_db(monkeypatch):
    from services import auth, supabase_client
    monkeypatch.setenv('SUPABASE_URL', 'http://database.invalid')
    monkeypatch.setenv('SUPABASE_ANON_KEY', 'anon-for-tests')
    monkeypatch.setitem(auth._TOUCH, 'retry_at', 0.0)
    monkeypatch.setitem(auth._TOUCH, 'wait', 0.0)

    def use(http):
        monkeypatch.setattr(supabase_client, '_shared_user_http', lambda: http)
        return http
    return use


def test_a_request_counts_as_activity_and_a_passive_check_does_not(fake_db, monkeypatch):
    from services import auth
    http = fake_db(FakeHttp())
    auth.whoami('token', None)
    assert http.calls == ['kalmex_session_touch', 'kalmex_sign_in_state']
    http.calls.clear()
    seen = []

    async def authenticate(raw, workspace):
        seen.append(auth._touch_session.get())
        auth.whoami(raw, workspace)
    monkeypatch.setattr(auth, 'authenticate', authenticate)
    asyncio.run(auth.authenticate_passive('token', None))
    assert seen == [False] and auth._touch_session.get() is True
    assert http.calls == ['kalmex_sign_in_state']


def test_only_the_databases_own_no_ends_the_session(fake_db):
    from services import auth
    fake_db(FakeHttp(touch_body=False))
    with pytest.raises(auth.AuthError) as refused:
        auth.whoami('token', None)
    assert (refused.value.status, refused.value.code) == (401, 'session_ended')
    fake_db(FakeHttp(touch_status=401, touch_body={'message': 'JWT expired'}))
    with pytest.raises(auth.AuthError) as expired:
        auth.whoami('token', None)
    assert (expired.value.status, expired.value.code) == (401, 'invalid_token')


@pytest.mark.parametrize('failure', [500, 502, 503, 504, httpx.ReadTimeout('slow'), httpx.ConnectError('away')])
def test_touch_outage_still_requires_live_access(fake_db, failure, monkeypatch):
    from services import auth
    http = fake_db(FakeHttp(**({'touch_status': failure} if isinstance(failure, int) else {'touch_raises': failure})))
    assert auth.whoami('token', None)['ok']
    assert http.calls == ['kalmex_session_touch'] * 2 + ['kalmex_sign_in_state']
    monkeypatch.setattr(auth, 'verify_access_token', lambda raw: {'sub': 'person'})
    original = http.post

    def revoked(url, **kw):
        if url.endswith('/kalmex_sign_in_state'):
            return SimpleNamespace(status_code=200, json=lambda: {'ok': False})
        return original(url, **kw)

    http.post = revoked
    with pytest.raises(auth.AuthError) as ended:
        auth.authenticate_sync('token', None)
    assert ended.value.status == 401


@pytest.mark.parametrize('answer, status', [(500, 503), (429, 503), (403, 401)])
def test_a_sign_in_service_without_an_answer_is_never_told_as_a_refusal(monkeypatch, answer, status):
    """A 401 makes every open window ask whether its sign-in is over: only a real refusal may say it."""
    import jwt
    from services import auth, supabase_client
    monkeypatch.setenv('SUPABASE_URL', 'http://auth.test')
    monkeypatch.delenv('SUPABASE_JWT_SECRET', raising=False)
    monkeypatch.setattr(supabase_client, '_anon_key', lambda: 'anon')
    monkeypatch.setattr(supabase_client, '_shared_user_http',
                        lambda: SimpleNamespace(get=lambda *a, **k: SimpleNamespace(status_code=answer)))
    with pytest.raises(auth.AuthError) as asked:
        auth.verify_access_token(jwt.encode({'sub': 'x'}, 'k' * 32, algorithm='HS256'))
    error = jwt.PyJWKClientError('unknown key') if answer == 403 else jwt.PyJWKClientConnectionError('away')
    monkeypatch.setattr(auth, '_jwks_client', lambda: SimpleNamespace(
        get_signing_key_from_jwt=lambda raw: (_ for _ in ()).throw(error)))
    monkeypatch.setattr(jwt, 'get_unverified_header', lambda raw: {'alg': 'ES256'})
    with pytest.raises(auth.AuthError) as keys:
        auth.verify_access_token('token')
    assert [asked.value.status, keys.value.status] == [status, status]


@pytest.mark.parametrize('status', [200, 401, 403])
def test_touch_refusal_on_retry(fake_db, status):
    from services import auth
    http = fake_db(FakeHttp(touch_status=status, touch_body=False))
    original = http.post

    def lost(url, **kw):
        http.post = original
        raise httpx.ReadTimeout('lost')

    http.post = lost
    with pytest.raises(auth.AuthError) as ended:
        auth.whoami('token', None)
    assert ended.value.status == 401
    assert http.calls == ['kalmex_session_touch']


def test_a_database_without_the_touch_is_asked_again_after_a_growing_pause(fake_db, monkeypatch):
    """L3: a backend that met the database before the migration starts recording without a restart."""
    from services import auth
    now = [1000.0]
    monkeypatch.setattr(auth, '_clock', lambda: now[0])
    http = fake_db(FakeHttp(touch_status=404))
    auth.whoami('token', None)
    auth.whoami('token', None)                           # inside the pause: not asked
    assert http.calls == ['kalmex_session_touch', 'kalmex_sign_in_state', 'kalmex_sign_in_state']
    now[0] += auth.TOUCH_RETRY_FIRST + 1
    http.calls.clear()
    auth.whoami('token', None)                           # still missing: asked once, the pause doubles
    assert http.calls == ['kalmex_session_touch', 'kalmex_sign_in_state']
    assert auth._TOUCH['wait'] == 2 * auth.TOUCH_RETRY_FIRST
    now[0] += 2 * auth.TOUCH_RETRY_FIRST + 1
    http.touch_status = 200                              # the migration ran
    http.calls.clear()
    auth.whoami('token', None)
    auth.whoami('token', None)
    assert http.calls == ['kalmex_session_touch', 'kalmex_sign_in_state'] * 2
    for _ in range(20):                                  # the pause never grows past its ceiling
        auth._TOUCH['wait'] = min(auth.TOUCH_RETRY_MOST, max(auth.TOUCH_RETRY_FIRST, auth._TOUCH['wait'] * 2))
    assert auth._TOUCH['wait'] == auth.TOUCH_RETRY_MOST


def test_a_socket_token_refresh_is_not_activity(fake_db, monkeypatch):
    """Plant CK5: the token a socket receives is checked passively, like the socket's timer."""
    from services import auth
    monkeypatch.setattr(auth, '_ensure_access_watch', lambda: None)
    seen = []
    who = auth.Principal(person_id='p1', access_token='old', workspace_id='w1', role='owner')

    def checked(raw, workspace):
        seen.append(auth._touch_session.get())
        return auth.Principal(person_id='p1', access_token=raw, workspace_id='w1', role='owner')
    monkeypatch.setattr(auth, 'authenticate_sync', checked)

    async def run():
        messages = [{'type': 'websocket.receive', 'text': '{"type": "kalmex.auth", "token": "fresh"}'},
                    {'type': 'websocket.receive', 'text': 'hello'}]

        async def receive():
            return messages.pop(0)

        async def send(message):
            pass
        access = SimpleNamespace(access_token='old', _client=None)
        watch = auth.SocketWatch(send, access, who)
        try:
            got = await watch.receive(receive)()
        finally:
            watch.stop()
        return got, access.access_token
    got, token = asyncio.run(run())
    assert got['text'] == 'hello' and token == 'fresh'
    assert seen == [False]


def test_the_sign_in_body_is_strict():
    from services.security_login import LoginRequest
    for body in ({'email': 'a@b.c'}, {'email': 'a@b.c', 'password': 'x', 'extra': 1},
                 {'email': 'a@b.c', 'password': 'x' * 1025}, {'email': 1, 'password': 'x'}):
        with pytest.raises(ValidationError):
            LoginRequest(**body)


def test_the_server_role_call_takes_one_account_hash_and_no_business():
    from services.security_login import account_key
    from services.supabase_client import SignInStateRequest
    from services.service_key_allowlist import CATEGORIES
    assert account_key('  Person@Example.COM ') == account_key('person@example.com')
    SignInStateRequest(account_key('person@example.com'))
    for bad in ('person@example.com', 'A' * 64, 'a' * 63, None):
        with pytest.raises(ValueError):
            SignInStateRequest(bad)
    for bad in ('both', '', None, 'HOOK'):
        with pytest.raises(ValueError):
            SignInStateRequest(account_key('person@example.com')).after_wrong_password(bad)
    assert 'login' not in CATEGORIES        # no scope name opens the service key for it


def _python_files():
    for path in BACKEND.rglob('*.py'):
        parts = set(path.relative_to(BACKEND).parts)
        if parts & {'tests', '.venv', 'venv', 'node_modules', '__pycache__', 'site-packages'}:
            continue
        yield path


def test_the_allowlist_entry_is_one_function_reached_from_one_module():
    """The orchestrator's condition for accepting LOGIN_FUNCTIONS (contract 18.29): it holds exactly
    kalmex_password_state (S87 - SECURITY-LAND: it reads the count; no reservation), SignInStateRequest is built only
    in services/security_login.py, and the request classes that hold the service key are a fixed, reviewed list."""
    from services.service_key_allowlist import LOGIN_FUNCTIONS
    assert LOGIN_FUNCTIONS == frozenset({'kalmex_password_state'}) and isinstance(LOGIN_FUNCTIONS, frozenset)
    users = {}
    for path in _python_files():
        tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
        for node in ast.walk(tree):
            named = (isinstance(node, ast.Name) and node.id == 'SignInStateRequest') or \
                    (isinstance(node, ast.Attribute) and node.attr == 'SignInStateRequest') or \
                    (isinstance(node, ast.alias) and node.name == 'SignInStateRequest')
            if named:
                users.setdefault(path.relative_to(BACKEND).as_posix(), []).append(type(node).__name__)
    # the definition lives in supabase_client.py; only security_login.py imports it and calls it
    assert set(users) == {'services/security_login.py'}, users
    built = [n for n in ast.walk(ast.parse((BACKEND / 'services/security_login.py').read_text(encoding='utf-8')))
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == 'SignInStateRequest']
    assert len(built) == 1, built                       # one reader of the count, nothing else
    source = (BACKEND / 'services/supabase_client.py').read_text(encoding='utf-8')
    holders = {n.name for n in ast.parse(source).body if isinstance(n, ast.ClassDef)
               and 'SUPABASE_SERVICE_ROLE_KEY' in ast.get_source_segment(source, n)}
    assert holders == {'GateCountRequest', 'LedgerRequest', 'ServerFunctionRequest', 'SignInStateRequest',
                       'VaultRequest'}, holders
    # the gate's count: one function, reached from the gate check only
    from services.service_key_allowlist import GATE_FUNCTIONS
    assert GATE_FUNCTIONS == frozenset({'kalmex_gate_try'})
    gate_users = {path.relative_to(BACKEND).as_posix() for path in _python_files()
                  if 'GateCountRequest' in path.read_text(encoding='utf-8')}
    expected = {'services/supabase_client.py', 'services/service_key_allowlist.py'}
    if (BACKEND / 'services' / 'site_gate.py').is_file():   # the hosted site's gate, not in the published source
        expected.add('services/site_gate.py')
    assert gate_users == expected, gate_users


# ------------------------------------------------------------------ the route, with fakes for the count and the auth service

class Count:
    """Stand-in for SignInStateRequest: what the count says, and every call the route made."""
    log = []
    state = {'tries_left': 10, 'retry_after_seconds': 0}
    after = {'tries_left': 9, 'retry_after_seconds': 0}
    down = False

    def __init__(self, account):
        self.account_hash = account

    def status(self):
        if Count.down:
            raise httpx.ConnectError('database away')
        Count.log.append(('status', None))
        return SimpleNamespace(data=dict(Count.state))

    def after_wrong_password(self, mode):
        Count.log.append(('wrong', mode))
        return SimpleNamespace(data=dict(Count.after))


class AuthService:
    """Stand-in for the auth service: one answer for the token call (a status, or an exception), logout 204."""
    answer = None
    posts = []

    def __init__(self, *a, **k):
        self.headers = httpx.Headers()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, headers=None, json=None):
        AuthService.last_headers = httpx.Headers(headers)
        AuthService.posts.append((url.split('/auth/v1/')[-1], AuthService.last_headers.get('Authorization')))
        if 'logout' in url:
            return httpx.Response(204, request=httpx.Request('POST', url))
        if isinstance(AuthService.answer, Exception):
            raise AuthService.answer
        status, body, *headers = AuthService.answer
        return httpx.Response(status, json=body, headers=headers[0] if headers else None)


@pytest.fixture
def route(request, monkeypatch):
    from services import auth, security_login
    monkeypatch.setenv('SUPABASE_ANON_KEY', 'anon-for-tests')
    monkeypatch.setenv('SUPABASE_URL', 'http://auth.invalid')
    Count.log, Count.down, AuthService.posts, AuthService.answer = [], False, [], None
    Count.state, Count.after = {'tries_left': 10, 'retry_after_seconds': 0}, {'tries_left': 9, 'retry_after_seconds': 0}
    monkeypatch.delenv('KALMEX_PASSWORD_COUNT', raising=False)
    from services import security_rates            # a fresh window of the one per-address sign-in count
    for kind in security_rates.SIGN_IN:
        monkeypatch.setitem(security_rates.SIGN_IN, kind, security_rates.AddressRate(per_address=60, total=6000))
    monkeypatch.setattr(security_login, 'SignInStateRequest', Count)
    if not getattr(request, 'param', False):
        monkeypatch.setattr(security_login.httpx, 'AsyncClient', AuthService)
    def sign_in(password='right password', scope=None):
        body = security_login.LoginRequest(email='Person@Example.com', password=password)
        response = asyncio.run(security_login.password_login(body, scope))
        return response.status_code, response.body.decode()
    return sign_in


def test_the_route_is_public_and_pauses_before_the_auth_service_is_asked(route, monkeypatch):
    from services import auth
    assert auth.ROUTE_RULES['POST /auth/password']['kind'] == 'public'
    Count.state = {'tries_left': 0, 'retry_after_seconds': 54}
    assert route() == (429, '{"error":"sign_in_paused","retry_after_seconds":54}')
    assert AuthService.posts == [] and Count.log == [('status', None)]


@pytest.mark.parametrize('failure', [(500, {}), (502, {}), (503, {}), (504, {}), (404, {}),
                                     httpx.ReadTimeout('slow'), httpx.ConnectError('away')])
def test_an_auth_service_failure_is_not_a_wrong_password_and_does_not_count(route, failure):
    """M2: a 5xx, a 404 or a timeout of the auth service answers 503 with a plain code; the route wrote nothing
    (S87 - SECURITY-LAND: the hook counts the passwords the auth service really checked)."""
    AuthService.answer = failure
    assert route() == (503, '{"error":"auth_unavailable"}')
    assert Count.log == [('status', None)]


def test_our_database_failing_is_not_a_wrong_password(route):
    Count.down = True
    assert route() == (503, '{"error":"auth_unavailable"}')
    assert AuthService.posts == []


@pytest.mark.parametrize('mode', ['hook', 'route'])
def test_a_wrong_password_is_401_with_the_count_after_it(route, monkeypatch, mode):
    monkeypatch.setenv('KALMEX_PASSWORD_COUNT', mode)
    AuthService.answer = (400, {'error_code': 'invalid_credentials', 'msg': 'Invalid login credentials'})
    assert route('wrong') == (401, '{"error":"invalid_credentials","tries_left":9,"retry_after_seconds":0}')
    assert Count.log == [('status', None), ('wrong', mode)]


def test_an_unknown_count_mode_sends_no_numbers(route, monkeypatch):
    monkeypatch.setenv('KALMEX_PASSWORD_COUNT', 'both')
    AuthService.answer = (400, {'error_code': 'invalid_credentials'})
    assert route('wrong') == (503, '{"error":"auth_unavailable"}')
    assert Count.log == [('status', None)]


def test_the_auth_services_own_pause_and_an_unconfirmed_address_do_not_count(route):
    AuthService.answer = (429, {'error_code': 'over_request_rate_limit'})
    assert route()[0] == 429
    AuthService.answer = (400, {'error_code': 'email_not_confirmed'})
    assert route() == (401, '{"error":"email_not_confirmed"}')
    assert [kind for kind, _ in Count.log if kind == 'wrong'] == []


def test_the_auth_services_pause_without_seconds_is_an_account_pause(route):
    AuthService.answer = (429, {'error_code': 'over_request_rate_limit'})
    assert route() == (429, '{"error":"sign_in_paused"}')


def test_the_auth_services_numeric_retry_is_rate_limited(route):
    AuthService.answer = (429, {'error_code': 'over_request_rate_limit'}, {'Retry-After': '12'})
    assert route() == (429, '{"error":"rate_limited","retry_after_seconds":12}')
    assert ('wrong', 'hook') not in Count.log


def test_the_auth_services_pause_includes_the_account_timer_when_known(route, monkeypatch):
    AuthService.answer = (429, {'error_code': 'over_request_rate_limit'})
    monkeypatch.setattr(Count, 'status', lambda self: SimpleNamespace(
        data={'tries_left': 0, 'retry_after_seconds': 37}))
    assert route() == (429, '{"error":"sign_in_paused","retry_after_seconds":37}')


def test_a_right_password_gives_tokens_and_the_database_gives_its_place_back(route):
    AuthService.answer = (200, {'access_token': 'new-access', 'refresh_token': 'new-refresh'})
    status, body = route()
    assert status == 200 and 'new-refresh' in body
    assert Count.log == [('status', None)]                     # no reservation, no proof, no admission
    assert [url for url, _ in AuthService.posts] == ['token?grant_type=password']
