"""No live providers: explicit checks, failures and authorization."""
import asyncio
import os
import sys
from pathlib import Path
import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from routers import self_host
from services.auth import AuthGate, ROUTE_RULES, ROLE_RULES


@pytest.mark.parametrize('provider', ['anthropic', 'openai', 'google'])
@pytest.mark.parametrize('code,status', [(200, 'ok'), (401, 'rejected'), (403, 'rejected'), (429, 'unavailable'), (500, 'unavailable'), (302, 'unavailable')])
def test_one_free_request_no_key_response(provider, code, status):
    calls = []
    def respond(request):
        calls.append(request)
        assert request.method == 'GET'
        assert request.url.path.endswith('/models')
        return httpx.Response(code, json={'error': 'fake-secret-never-echo'}, headers={'location': 'https://example.invalid'})
    result = asyncio.run(self_host.check_key(provider, 'fake-secret-never-echo', transport=httpx.MockTransport(respond)))
    assert result == {'provider': provider, 'status': status}
    assert len(calls) == 1


def test_network_timeout_is_redacted():
    def respond(request):
        raise httpx.ReadTimeout('fake-secret-never-echo')
    assert asyncio.run(self_host.check_key('anthropic', 'fake-secret-never-echo', transport=httpx.MockTransport(respond))) == {'provider': 'anthropic', 'status': 'unavailable'}


def test_not_public_and_owner_only():
    assert ROUTE_RULES['POST /self-host/check-key']['kind'] == 'workspace'
    assert ROLE_RULES['POST /self-host/check-key'] == 'owner'
    app = FastAPI()
    app.include_router(self_host.router)
    app.add_middleware(AuthGate)
    with TestClient(app) as client:
        assert client.post('/self-host/check-key', json={'provider': 'anthropic', 'key': 'fake-key'}).status_code == 401


def test_hosted_disabled(monkeypatch):
    monkeypatch.delenv('KALMEX_SELF_HOST', raising=False)
    # the router refuses with the shared refusal (a code, never words of its own: lines and rules slice 1)
    with pytest.raises(self_host.Refused) as error:
        asyncio.run(self_host.check(self_host.CheckKey(provider='openai', key='fake-key'), 'fake-workspace'))
    assert (error.value.status_code, error.value.code) == (404, 'not_found')


def test_secret_repr_is_masked():
    assert 'fake-key' not in repr(self_host.CheckKey(provider='openai', key='fake-key'))


def test_malformed_input_never_echoes_a_key():
    app = FastAPI()
    app.include_router(self_host.router)
    app.dependency_overrides[self_host.current_user] = lambda: 'fake-workspace'
    owner_dependency = self_host.router.routes[0].dependencies[0].dependency
    app.dependency_overrides[owner_dependency] = lambda: None
    with TestClient(app) as client:
        for body in ({'provider': 'fake-secret', 'key': 'fake-secret'},
                     {'provider': 'anthropic', 'key': {'value': 'fake-secret'}}):
            response = client.post('/self-host/check-key', json=body)
            assert response.status_code == 422
            assert 'fake-secret' not in response.text
