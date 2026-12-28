from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient

from routers import workspaces
from services.auth import current_principal
from services.refusals import Refused, refusal_response, refusal_validation


@pytest.fixture
def api(monkeypatch):
    app = FastAPI()
    app.include_router(workspaces.router)
    app.add_exception_handler(Refused, refusal_response)
    app.add_exception_handler(RequestValidationError, refusal_validation)
    app.dependency_overrides[current_principal] = lambda: SimpleNamespace()
    db = Mock()
    monkeypatch.setattr(workspaces, 'get_supabase', lambda: db)
    return TestClient(app), db


@pytest.mark.parametrize(('sqlstate', 'detail', 'reason', 'http'), [
    ('23514', 'first_business_used', 'first_business_used', 409),
    ('23514', 'unknown', 'business_request_refused', 409),
    ('22023', None, 'business_name_invalid', 422),
    ('54000', None, 'business_limit', 429),
    ('42501', None, 'business_request_refused', 403),
])
def test_business_refusal_uses_sql_codes_and_never_echoes_details(api, sqlstate, detail, reason, http):
    client, db = api
    name = 'Private business name'
    address = 'private-person@example.test'
    error = RuntimeError(name + ' ' + address)
    error.code = sqlstate
    error.details = detail
    db.rpc.return_value.execute.side_effect = error
    response = client.post('/workspaces', json={'name': name})
    assert response.status_code == http
    assert response.json()['code'] == reason
    assert name not in response.text and address not in response.text
    assert db.rpc.call_args.args[0] == 'kalmex_create_workspace_with_settings'


def test_invalid_business_request_does_not_echo_input(api):
    client, db = api
    invalid_name = 'private business' * 10
    response = client.post('/workspaces', json={'name': invalid_name})
    assert response.status_code == 422
    assert response.json()['code'] == 'request_invalid'
    assert invalid_name not in response.text
    db.rpc.assert_not_called()


def test_signed_out_invite_does_not_echo_the_token():
    from main import app
    input_value = 'test-' + 'x' * 24
    response = TestClient(app).post('/workspaces/invites/accept', json={'token': input_value})
    assert response.status_code == 404
    assert input_value not in response.text


CID = '00000000-0000-4000-8000-000000000001'
TID = '00000000-0000-4000-8000-000000000002'
AID = '00000000-0000-4000-8000-000000000003'
SESSIONS = '/brain/conversation/sessions'
RETIRED = [
    ('GET', '/brain/conversation/availability'),
    ('POST', SESSIONS),
    ('GET', SESSIONS),
    ('GET', f'{SESSIONS}/{CID}'),
    ('GET', f'{SESSIONS}/{CID}/jobs/{TID}'),
    ('POST', f'{SESSIONS}/{CID}/turns/stream'),
    ('GET', f'{SESSIONS}/{CID}/turns/{TID}/stream'),
    ('GET', f'{SESSIONS}/{CID}/approvals'),
    ('POST', f'{SESSIONS}/{CID}/approvals/{AID}/decide'),
    ('POST', f'{SESSIONS}/{CID}/turns'),
    ('GET', f'{SESSIONS}/{CID}/receipts'),
    ('POST', f'/history/threads/{CID}/turns/{TID}/retry'),
    ('GET', '/chats'),
    ('GET', '/chats/search'),
]


@pytest.mark.parametrize('method,path', RETIRED)
def test_retired_route_returns_404(method, path):
    from main import app

    response = TestClient(app.router).request(method, path)
    assert response.status_code == 404, (method, path, response.status_code)
