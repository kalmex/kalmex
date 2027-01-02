"""An address the server does not have answers 404 to everybody, and nobody's sign-in is asked for it."""
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from main import app
from services import auth

WS = '11111111-1111-4111-8111-111111111111'


def test_an_unknown_address_is_not_found_even_for_the_owner(monkeypatch):
    check = AsyncMock(return_value=auth.Principal(person_id='person', access_token='test', workspace_id=WS, role='owner'))
    monkeypatch.setattr(auth, 'authenticate', check)
    client = TestClient(app)
    for method, path in (('GET', f'/workspaces/{WS}/nothing'), ('POST', '/no/such/route'), ('DELETE', f'/tasks/{WS}/nothing')):
        response = client.request(method, path, headers={'Authorization': 'Bearer test', 'X-Kalmex-Workspace': WS})
        assert response.status_code == 404, (method, path, response.text)
    check.assert_not_awaited()
