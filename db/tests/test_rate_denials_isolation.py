"""Real database isolation remains intact while a business has a cached denial."""
import time

import httpx
import pytest

pytestmark = pytest.mark.isolation


def test_denied_business_cannot_poison_another_or_gain_access(app_stack, monkeypatch):
    from services import rate_denials, rate_limits
    s = app_stack
    a, wa = s.owner_with_workspace('Admission A')
    b, wb = s.owner_with_workspace('Admission B')
    cache = rate_denials.Denials()
    monkeypatch.setattr(rate_denials, 'denials', cache)
    monkeypatch.setenv('KALMEX_RATE_LIMITS', '1')
    # Set a proven denial directly to avoid a minute-boundary race in this
    # security test. The unchanged flood suites exercise real counter filling.
    cache.remember(a.token, wa, rate_limits.Verdict(True, 'business', 60), time.monotonic())
    assert s.call('GET', '/background/settings', a.token, wa).status_code == 429
    assert s.call('GET', '/background/settings', b.token, wb).status_code == 200
    assert s.call('GET', '/background/settings', b.token, wa).status_code == 403
    assert s.call('GET', '/background/settings', a.token, wb).status_code == 403
    h = {'apikey': s.stack.anon_key, 'Authorization': 'Bearer ' + b.token, 'X-Kalmex-Workspace': wb}
    with httpx.Client(timeout=20) as client:
        response = client.post(s.stack.url + '/rest/v1/rpc/kalmex_rate_hit', headers=h, json={'p_user': wa})
        assert response.status_code == 403
        assert client.get(s.stack.url + '/rest/v1/rate_counts', headers=h).status_code >= 400
    # Revocation never becomes an authorization grant: while the refusal is
    # cached it remains 429; after eviction the live session check returns 401.
    assert s.auth('logout', token=a.token).status_code in (200, 204)
    assert s.call('GET', '/background/settings', a.token, wa).status_code == 429
    cache.entries.clear()
    assert s.call('GET', '/background/settings', a.token, wa).status_code == 401
