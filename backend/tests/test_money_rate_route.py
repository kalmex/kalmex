"""GET /money/rate: any pair, in the workspace's own currencies by default.

The web app asks /money/rate?currency=XXX&to=YYY; `rate` is units of `to` per one unit of `currency`,
`to` defaults to the workspace's report currency and `currency` to its own currency. `usd_per_unit`
stays for older callers. No network: the rate cache is seeded.
"""
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers.money import router
from services import currency, workspace_settings
from services.auth import current_user
from tests.workspace_helpers import use_workspace


@pytest.fixture(autouse=True)
def rates():
    currency._cache.clear()
    currency._cache['per_usd'] = (time.time(), {'USD': 1.0, 'ILS': 3.65, 'EUR': 0.8})
    workspace_settings.pin('owner', timezone='Asia/Jerusalem', currency='ILS', report_currency='USD')
    workspace_settings.pin('ny', timezone='America/New_York', currency='USD')
    yield
    currency._cache.clear()
    workspace_settings.unpin('owner')
    workspace_settings.unpin('ny')


def client(signed_in=True):
    app = FastAPI()
    app.include_router(router)
    if signed_in:
        app.dependency_overrides[current_user] = lambda: 'owner'
    return TestClient(app)


def test_rate_needs_a_signed_in_person():
    assert client(False).get('/money/rate').status_code == 401


def test_first_business_defaults_to_its_currency_in_dollars(monkeypatch):
    use_workspace(monkeypatch, 'owner')
    body = client().get('/money/rate').json()
    assert body['currency'] == 'ILS' and body['to'] == 'USD' and body['source'] == 'daily'
    assert abs(body['rate'] - 1 / 3.65) < 1e-12 and body['usd_per_unit'] == body['rate']
    alias = client().get('/money/rate?currency=nis').json()
    assert alias['currency'] == 'ILS' and alias['rate'] == body['rate']


def test_any_pair_and_a_new_york_workspace(monkeypatch):
    use_workspace(monkeypatch, 'ny')
    own = client().get('/money/rate').json()
    assert own == {'currency': 'USD', 'to': 'USD', 'rate': 1.0, 'usd_per_unit': 1.0, 'source': 'same currency'}
    euro = client().get('/money/rate?currency=EUR').json()
    assert euro['to'] == 'USD' and abs(euro['rate'] - 1.25) < 1e-12 and abs(euro['usd_per_unit'] - 1.25) < 1e-12
    cross = client().get('/money/rate?currency=EUR&to=ILS').json()
    assert abs(cross['rate'] - 3.65 / 0.8) < 1e-12 and abs(cross['usd_per_unit'] - 1.25) < 1e-12
    assert client().get('/money/rate?currency=dollarz').status_code == 422
