"""Regression tests for password sign-in request handling with local fakes."""
import asyncio
import ipaddress
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import httpx
import pytest

from test_login_lock import AuthService, Count, route


@pytest.fixture
def header_receiver(monkeypatch):
    received = []

    class Provider(BaseHTTPRequestHandler):
        def do_POST(self):
            assert json.loads(self.rfile.read(int(self.headers['Content-Length'])))['password'] == 'right password'
            received.append(self.headers)
            response = b'{"access_token":"new-access","refresh_token":"new-refresh"}'
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(response)))
            self.end_headers()
            self.wfile.write(response)

        def log_message(self, *args):
            pass

    monkeypatch.setenv('NO_PROXY', '127.0.0.1')
    with HTTPServer(('127.0.0.1', 0), Provider) as server:
        monkeypatch.setenv('SUPABASE_URL', f'http://127.0.0.1:{server.server_port}')
        worker = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
        worker.start()
        try:
            yield received
        finally:
            server.shutdown()
            worker.join()


@pytest.mark.parametrize('route', [True], indirect=True)
@pytest.mark.parametrize('agent,expected', [
    (b'\xc3\xa9 Browser', 'Browser'), (b'Browser \xc3\xa9', 'Browser'),
    (b'\xc3\xa9', None), (b'   ', None), (b'Browser\t   Android', 'Browser Android'),
    (b'a' * 5000, 'a' * 512), (b'', None), (None, None),
])
def test_password_sign_in_accepts_any_agent(route, agent, expected, header_receiver):
    headers = [] if agent is None else [(b'user-agent', agent)]
    assert route(scope={'headers': headers})[0] == 200
    assert [headers.get('User-Agent') for headers in header_receiver] == [expected]


def test_unexpected_provider_error_writes_nothing(route):
    AuthService.answer = RuntimeError('local transport failure')
    assert route()[0] == 503
    assert Count.log == [('status', None)]


def _fresh_sign_in_rates(monkeypatch, **settings):
    """The one per-address sign-in count (services/security_rates.SIGN_IN), fresh for one test."""
    from services import security_rates
    for kind in security_rates.SIGN_IN:
        monkeypatch.setitem(security_rates.SIGN_IN, kind, security_rates.AddressRate(**settings))


def test_rate_limit_keeps_room_for_new_visitors_and_never_drops_a_limited_address():
    # S87 - SECURITY-LAND: the lock branch's own counter dropped the oldest address even when it was limited, which
    # handed it a fresh count; security B's rule (round 3: churning keys never resets a limited visitor) holds now:
    # a full table makes room with the oldest address below its limit, and a limited address stays limited
    from services.security_rates import AddressRate

    now = [1.0]
    rate = AddressRate(per_address=2, total=5, capacity=2, clock=lambda: now[0])
    assert rate.take('192.0.2.1') and rate.take('192.0.2.1')
    assert not rate.take('192.0.2.1')
    assert rate.take('192.0.2.2') and rate.take('192.0.2.3')      # full: the oldest below its limit (.2) made room
    assert not rate.take('192.0.2.1')                              # still limited, never dropped for a fresh count
    assert rate.take('192.0.2.4')                                  # the fifth request of the minute
    assert not rate.take('192.0.2.5')                              # the total of the minute
    now[0] += 60
    assert rate.take('192.0.2.1')


def test_per_address_limit_resets_with_the_window():
    from services.security_rates import AddressRate

    now = [1.0]
    rate = AddressRate(per_address=1, clock=lambda: now[0])
    assert rate.take('192.0.2.1')
    assert not rate.take('192.0.2.1')
    now[0] = 60
    assert rate.take('192.0.2.1')


@pytest.mark.parametrize('distinct_prefixes', [1, 100])
def test_status_reads_have_ipv6_limits_without_consuming_password_quota(route, monkeypatch, distinct_prefixes):
    from services import security_login

    monkeypatch.setenv('KALMEX_TRUST_PROXY', '1')
    _fresh_sign_in_rates(monkeypatch, per_address=60, total=6000, clock=lambda: 1.0)
    network = int(ipaddress.IPv6Address('2a00:1450:4001::'))       # a public range: the proxy's value is believed

    def scope(address):
        return {'client': ('10.0.0.1', 80), 'headers': [(b'x-real-ip', str(address).encode())]}

    async def run():
        body = security_login.LoginStatusRequest(email='person@example.com', status_only=True)
        answers = []
        for index in range(6100):
            address = ipaddress.IPv6Address(network + (index % distinct_prefixes << 64) + index)
            response = await security_login.password_login(body, scope(address))
            answers.append(response.status_code)
        return answers

    answers = asyncio.run(run())
    assert answers.count(200) == (60 if distinct_prefixes == 1 else 600)
    assert answers.count(429) == len(answers) - answers.count(200)
    AuthService.answer = (200, {'access_token': 'new-access', 'refresh_token': 'new-refresh'})
    assert route(scope=scope('2a00:1450:4321::1'))[0] == 200


def test_global_status_quota_is_separate_from_password_attempts(route, monkeypatch):
    from services import security_login

    _fresh_sign_in_rates(monkeypatch, total=1, clock=lambda: 1.0)

    async def status(ip):
        body = security_login.LoginStatusRequest(email='person@example.com', status_only=True)
        return (await security_login.password_login(body, {'client': (ip, 80)})).status_code

    assert asyncio.run(status('192.0.2.1')) == 200
    assert asyncio.run(status('192.0.2.2')) == 429
    AuthService.answer = (200, {'access_token': 'new-access', 'refresh_token': 'new-refresh'})
    assert route(scope={'client': ('192.0.2.2', 80)})[0] == 200


def test_address_comes_from_socket_or_trusted_real_ip(monkeypatch):
    # security B's one reader (services/geo.client_ip): the proxy's single public X-Real-IP, from a private ingress
    from services.security_login import _address

    scope = {'client': ('10.0.0.5', 80), 'headers': [(b'x-real-ip', b'8.8.8.8')]}
    monkeypatch.delenv('KALMEX_TRUST_PROXY', raising=False)
    assert _address(scope) == '10.0.0.5'
    monkeypatch.setenv('KALMEX_TRUST_PROXY', '1')
    assert _address(scope) == '8.8.8.8'
    scope['headers'].append((b'x-real-ip', b'8.8.4.4'))
    assert _address(scope) == '10.0.0.5'
    assert _address({'client': ('testclient', 80)}) is None       # never a non-address to the auth service


def test_outbound_address_is_the_checked_socket_address(route, monkeypatch):
    monkeypatch.delenv('KALMEX_TRUST_PROXY', raising=False)
    AuthService.answer = (400, {'error_code': 'invalid_credentials'})
    scope = {'client': ('192.0.2.1', 80), 'headers': [(b'x-forwarded-for', b'198.51.100.2')]}
    assert route(scope=scope)[0] == 401
    assert AuthService.last_headers['x-forwarded-for'] == '192.0.2.1'


@pytest.mark.parametrize('failure', ['disconnect', 'send', None])
def test_undelivered_response_signs_out(route, failure):
    from services import security_login

    AuthService.answer = (200, {'access_token': 'new-access', 'refresh_token': 'new-refresh'})

    async def run():
        body = security_login.LoginRequest(email='person@example.com', password='password')
        response = await security_login.password_login(body)
        sent = []

        async def receive():
            if failure == 'disconnect':
                return {'type': 'http.disconnect'}
            await asyncio.Future()

        async def send(message):
            await asyncio.sleep(0)
            if failure == 'send':
                raise OSError('socket closed')
            sent.append(message)

        await response({'type': 'http'}, receive, send)
        assert len(sent) == (0 if failure else 2)

    asyncio.run(run())
    if failure:
        assert AuthService.posts[-1] == ('logout?scope=local', 'Bearer new-access')
    else:
        assert AuthService.posts[-1] == ('token?grant_type=password', None)

def test_the_route_enforces_quotas_before_it_reads_the_count(route, monkeypatch):
    _fresh_sign_in_rates(monkeypatch, per_address=1, total=2)
    AuthService.answer = (400, {'error_code': 'invalid_credentials'})
    first = {'client': ('192.0.2.1', 80)}
    second = {'client': ('192.0.2.2', 80)}
    third = {'client': ('192.0.2.3', 80)}
    assert route(scope=first)[0] == 401
    assert route(scope=first)[0] == 429
    assert route(scope=second)[0] == 401
    assert route(scope=third)[0] == 429
    assert [kind for kind, _ in Count.log] == ['status', 'wrong', 'status', 'wrong']


def test_housekeeping_stops_at_the_first_short_batch(monkeypatch):
    from services import security_login

    sizes = iter([100, 100, 12])
    monkeypatch.setattr(security_login.SignInStateRequest, 'prune', lambda: next(sizes))
    assert asyncio.run(security_login.prune_attempts()) == 212
