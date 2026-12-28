import asyncio
from types import SimpleNamespace

import pytest

from services import security_rates as rates


def test_edge_counter_fails_closed(monkeypatch):
    def broken(*args):
        raise OSError('counter down')
    monkeypatch.setattr(rates, 'edge_hit', broken)
    for kind in ('public', 'account', 'admin', 'callback'):
        assert asyncio.run(rates.edge_limited(kind, 'test'))


def test_business_fallback_has_person_business_and_time_bounds():
    rates._counts.clear(); rates._outages.clear()
    who = SimpleNamespace(workspace_id='business', person_id='person')
    limits = {'business': 3, 'person': 2}
    assert not rates.business_fallback(who, limits, 0)
    assert not rates.business_fallback(who, limits, 0)
    assert rates.business_fallback(who, limits, 0)
    who.person_id = 'other'
    assert rates.business_fallback(who, limits, 0)
    assert rates.business_fallback(who, limits, 31)
    rates.recovered('business')
    assert not rates.business_fallback(who, limits, 61)


def signin_client(address):
    # a public route counted by the gate's public bucket (S87 - SECURITY-LAND: the password route counts its own tries
    # in security_rates.SIGN_IN, so these edge tests use another public pre-sign-in route, the token check)
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from services.auth import AuthGate

    app = FastAPI()
    app.add_middleware(AuthGate)

    @app.post('/auth/verify')
    def signin():
        return {'served': True}

    async def with_peer(scope, receive, send):
        await app(dict(scope, client=(address, 12345)), receive, send)

    return TestClient(with_peer)


def test_edge_address_keys_requests_to_one_client(monkeypatch):
    from collections import OrderedDict

    monkeypatch.setenv('KALMEX_TRUST_PROXY', '1')
    monkeypatch.setattr(rates, 'monotonic', lambda: 60)
    monkeypatch.setattr(rates, '_edge_counts', OrderedDict())
    with signin_client('10.0.0.5') as client:
        statuses = [client.post('/auth/verify', headers={
            'X-Forwarded-For': f'2001:db8::{index:x}', 'X-Real-IP': '1.1.1.10',
        }).status_code for index in range(200)]
    assert statuses == [200] * 60 + [429] * 140
    assert list(rates._edge_counts) == [('public', '1.1.1.10')]
    scope = {'client': ('10.0.0.5', 12345), 'headers': [(b'x-real-ip', b'1.1.1.10')]}
    monkeypatch.delenv('KALMEX_TRUST_PROXY')
    assert rates.edge_identity(scope) == '10.0.0.5'
    monkeypatch.setenv('KALMEX_TRUST_PROXY', '1')
    scope['headers'].append((b'x-real-ip', b'1.1.1.11'))
    assert rates.edge_identity(scope) == '10.0.0.5'


def test_full_edge_table_still_serves_new_signin_visitor(monkeypatch):
    from collections import OrderedDict

    monkeypatch.delenv('KALMEX_TRUST_PROXY', raising=False)
    monkeypatch.setattr(rates, '_edge_counts', OrderedDict())
    monkeypatch.setattr(rates, 'monotonic', lambda: 60)
    for index in range(10000):
        assert not rates.edge_hit('public', f'2001:db8:{index:x}::/64')
    oldest = next(iter(rates._edge_counts))
    rates.local_hit(oldest, 60, counts=rates._edge_counts)
    next_oldest = next(iter(rates._edge_counts))
    with signin_client('1.1.1.10') as client:
        assert client.post('/auth/verify').json() == {'served': True}
    assert len(rates._edge_counts) == 10000


    assert oldest in rates._edge_counts
    assert next_oldest not in rates._edge_counts


def test_ipv6_rate_keys_share_a_prefix():
    from services.geo import client_ip

    first = {'client': ('2001:db8:1::1', 99)}
    second = {'client': ('2001:db8:1::9', 99)}
    assert client_ip(first) == '2001:db8:1::1'
    assert rates.edge_identity(first) == rates.edge_identity(second) == '2001:db8:1::/64'
    assert rates.edge_identity({'client': ('::ffff:192.0.2.1', 99)}) == '192.0.2.1'


@pytest.mark.parametrize('setting', [None, '', '0', 'yes'])
def test_railway_requires_proxy_confirmation(setting, monkeypatch):
    monkeypatch.setenv('RAILWAY_ENVIRONMENT_NAME', 'staging')
    if setting is None:
        monkeypatch.delenv('KALMEX_TRUST_PROXY', raising=False)
    else:
        monkeypatch.setenv('KALMEX_TRUST_PROXY', setting)
    with pytest.raises(RuntimeError, match='KALMEX_TRUST_PROXY'):
        rates.require_proxy_configuration()
    monkeypatch.setenv('KALMEX_TRUST_PROXY', '1')
    rates.require_proxy_configuration()


def test_geo_and_rate_limits_use_the_same_address(monkeypatch):
    from services.geo import client_ip

    monkeypatch.setenv('KALMEX_TRUST_PROXY', '1')
    scope = {'client': ('10.0.0.5', 99), 'headers': [
        (b'x-forwarded-for', b'192.0.2.1'), (b'x-real-ip', b'1.1.1.6'),
    ]}
    assert client_ip(scope) == rates.edge_identity(scope) == '1.1.1.6'
    scope['headers'][1] = (b'x-real-ip', b'1.1.1.6, 192.0.2.1')
    assert client_ip(scope) == rates.edge_identity(scope) == '10.0.0.5'


def test_outage_deadline_applies_even_after_fixed_counter_window_resets(monkeypatch):
    from collections import OrderedDict

    monkeypatch.setattr(rates, '_counts', OrderedDict())
    monkeypatch.setattr(rates, '_outages', {})
    who = SimpleNamespace(workspace_id='business', person_id='person')
    limits = {'business': 60, 'person': 30}
    assert not rates.business_fallback(who, limits, 58)
    assert rates.business_fallback(who, limits, 89)


def test_table_churn_cannot_reset_a_limited_edge(monkeypatch):
    from collections import OrderedDict

    monkeypatch.setattr(rates, '_edge_counts', OrderedDict())
    monkeypatch.setattr(rates, 'monotonic', lambda: 60)
    for _ in range(rates.route_limit('public') + 1):
        blocked = rates.edge_hit('public', '192.0.2.1')
    assert blocked
    for n in range(10001):
        assert not rates.edge_hit('public', str(n))
    assert rates.edge_hit('public', '192.0.2.1')
    assert len(rates._edge_counts) == 10000


def test_edge_resolver_refuses_scoped_ip(monkeypatch):
    monkeypatch.setenv('KALMEX_TRUST_PROXY', '1')
    scope = {'client': ('10.0.0.4', 99), 'headers': [(b'x-real-ip', b'2606:4700::1%eth0')]}
    assert rates.client_ip(scope) == '10.0.0.4'


def test_account_counter_zero_fails_closed(monkeypatch):
    from unittest.mock import Mock
    from services import supabase_client

    access = Mock()
    access.client.return_value.rpc.return_value.execute.return_value.data = 0
    monkeypatch.setattr(supabase_client, 'RequestAccess', lambda *args: access)
    assert asyncio.run(rates.edge_limited('account', 'person', 'fake'))


def test_workspace_outage_is_closed_after_deadline(monkeypatch):
    from services import rate_limits

    def unavailable(*args):
        raise OSError('counter unavailable')
    monkeypatch.setattr(rate_limits, '_hit', unavailable)
    monkeypatch.setattr(rates, '_outages', {'business': 0})
    monkeypatch.setattr(rates, 'monotonic', lambda: 31)
    monkeypatch.setenv('KALMEX_RATE_LIMITS', '1')
    who = SimpleNamespace(workspace_id='business', person_id='person', access_token='fake')
    verdict = asyncio.run(rate_limits.check(who))
    assert verdict.limited and verdict.scope == 'counter'

@pytest.mark.parametrize('forwarded', [
    '10.0.0.1', '127.0.0.1', '169.254.1.1', '100.64.0.1', '203.0.113.1', '224.0.0.1', '0.0.0.0',
    'fd00::1', 'fec0::1', '::1', 'fe80::1', '2001:db8::1', '3fff::1', 'ff02::1', '::',
    '::ffff:10.0.0.1', '::ffff:100.64.0.1', '64:ff9b::7f00:1', '2002:7f00:1::',
    '192.0.2.1', '198.51.100.1', '::ffff:192.0.2.1', '2002:a00:1::',
])
def test_forwarded_non_public_addresses_use_peer(monkeypatch, forwarded):
    monkeypatch.setenv('KALMEX_TRUST_PROXY', '1')
    scope = {'client': ('10.0.0.5', 99), 'headers': [(b'x-real-ip', forwarded.encode())]}
    assert rates.client_ip(scope) == '10.0.0.5'


@pytest.mark.parametrize('forwarded', [
    '192.0.2.1', '198.51.100.1', '203.0.113.1', '2001:db8::1', '3fff::1',
    '2002:a00:1::',
])
def test_documentation_and_6to4_rejection_survives_ipaddress_version_differences(monkeypatch, forwarded):
    from ipaddress import IPv4Address, IPv6Address

    # The standard library has changed its global classification between versions.
    monkeypatch.setattr(IPv4Address, 'is_global', property(lambda _: True))
    monkeypatch.setattr(IPv6Address, 'is_global', property(lambda _: True))
    monkeypatch.setenv('KALMEX_TRUST_PROXY', '1')
    scope = {'client': ('10.0.0.5', 99), 'headers': [(b'x-real-ip', forwarded.encode())]}
    assert rates.client_ip(scope) == '10.0.0.5'


def test_forwarded_public_addresses_require_private_ingress(monkeypatch):
    monkeypatch.setenv('KALMEX_TRUST_PROXY', '1')
    for header, address in [('2606:4700::1111', '2606:4700::1111'), ('::ffff:1.1.1.1', '1.1.1.1')]:
        scope = {'client': ('fd00::5', 99), 'headers': [(b'x-real-ip', header.encode())]}
        assert rates.client_ip(scope) == address
        scope['client'] = ('8.8.8.8', 99)
        assert rates.client_ip(scope) == '8.8.8.8'


def test_full_table_keeps_limited_addresses_until_reset(monkeypatch):
    from collections import OrderedDict

    monkeypatch.setattr(rates, '_edge_counts', OrderedDict())
    monkeypatch.setattr(rates, '_MAX_ADDRESSES', 2)
    monkeypatch.setattr(rates, 'monotonic', lambda: 59)
    for address in ('first', 'second'):
        for _ in range(rates.route_limit('public')):
            assert not rates.edge_hit('public', address)
    assert rates.edge_hit('public', 'new')
    assert list(rates._edge_counts) == [('public', 'first'), ('public', 'second')]
    monkeypatch.setattr(rates, 'monotonic', lambda: 60)
    assert not rates.edge_hit('public', 'new')


def test_signin_policy_has_prefix_total_and_retry_after():
    now = 57.2
    rate = rates.AddressRate(per_address=1, total=11, clock=lambda: now)
    for subnet in range(10):
        assert rate.take(f'2606:4700:1:{subnet:x}::/64')
    assert rate.retry_after('2606:4700:1:10::/64') == 3
    assert rate.take('2606:4700:2::/64')
    assert rate.retry_after('1.1.1.1') == 3
    now = 60
    assert rate.retry_after('2606:4700:1::/64') == 0


def test_a_silent_database_at_the_gate_is_an_answer_the_screen_can_read(monkeypatch):
    """14 Dec: the sign-in check waited for a silent database and the request ended with no answer at all; the home
    stood empty. Now it is a 503 with Retry-After, and another fault is still raised as it was."""
    import httpx
    from services.auth import AuthGate

    seen = []

    async def silent(self, scope, receive, send):
        raise httpx.ReadTimeout('no answer')

    async def keep(message):
        seen.append(message)

    gate = AuthGate(None)
    monkeypatch.setattr(AuthGate, '_gate', silent)
    asyncio.run(gate({'type': 'http', 'method': 'GET', 'path': '/account/me'}, None, keep))
    assert seen[0]['status'] == 503 and (b'retry-after', b'2') in seen[0]['headers']
    assert b'service_unavailable' in seen[1]['body']

    async def wrong(self, scope, receive, send):
        raise ValueError('a fault of ours')
    monkeypatch.setattr(AuthGate, '_gate', wrong)
    with pytest.raises(ValueError):
        asyncio.run(gate({'type': 'http', 'method': 'GET', 'path': '/account/me'}, None, keep))
