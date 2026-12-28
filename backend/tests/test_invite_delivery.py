"""Core 0 has no team management routes. Invite links stay private for every role and business."""
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from main import app
from services import auth

WS = '11111111-1111-4111-8111-111111111111'
OTHER = '22222222-2222-4222-8222-222222222222'
REMOVED = [
    ('POST', '/workspaces/invites/accept'),
    ('GET', f'/workspaces/{WS}/team-events'),
    ('GET', f'/workspaces/{WS}/members'),
    ('PATCH', f'/workspaces/{WS}/members/{OTHER}'),
    ('DELETE', f'/workspaces/{WS}/members/{OTHER}'),
    ('GET', f'/workspaces/{WS}/invites'),
    ('POST', f'/workspaces/{WS}/invites'),
    ('DELETE', f'/workspaces/{WS}/invites/{OTHER}'),
    ('GET', '/brain/v2/team/work'),
    ('POST', '/brain/v2/team/work/stop'),
    ('PUT', '/models/business/conversation/allowance'),
]


def test_removed_routes_are_absent_even_for_the_owner(monkeypatch):
    who = auth.Principal(person_id=OTHER, access_token='test', workspace_id=WS, role='owner')
    check = AsyncMock(return_value=who)
    monkeypatch.setattr(auth, 'authenticate', check)
    headers = {'Authorization': 'Bearer test', 'X-Kalmex-Workspace': WS}
    client = TestClient(app)
    for method, path in REMOVED:
        response = client.request(method, path, headers=headers)
        assert response.status_code == 404, (method, path, response.text)
    check.assert_not_awaited()


@pytest.mark.parametrize('role', ['member', 'admin', 'owner'])
def test_invite_links_follow_role(monkeypatch, role):
    who = auth.Principal(person_id='person', access_token='test', workspace_id=WS, role=role)
    monkeypatch.setattr(auth, 'authenticate', AsyncMock(return_value=who))
    client = TestClient(app)
    headers = {'Authorization': 'Bearer test', 'X-Kalmex-Workspace': WS}
    for method in ('GET', 'POST'):
        response = client.request(method, f'/workspaces/{WS}/invites', headers=headers)
        assert response.status_code == 404
        assert 'link' not in response.json() and 'token' not in response.json()


def test_other_workspace_cannot_read_links(monkeypatch):
    who = auth.Principal(person_id='person', access_token='test', workspace_id=OTHER, role='owner')
    monkeypatch.setattr(auth, 'authenticate', AsyncMock(return_value=who))
    response = TestClient(app).get(f'/workspaces/{WS}/invites', headers={
        'Authorization': 'Bearer test', 'X-Kalmex-Workspace': OTHER,
    })
    assert response.status_code == 404
    assert 'link' not in response.json() and 'token' not in response.json()
