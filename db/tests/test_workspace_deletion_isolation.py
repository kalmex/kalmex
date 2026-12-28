"""Feedback item 23: deleting a business (owner only), restoring it (owner only, 30 days), and the
sign-up business made once.

Every check is a refusal or an invisibility: a member and an admin cannot delete; an owner of another
business cannot delete or restore this one, through the backend and straight to the database; a wrong
name is refused; after the delete the business is gone from every member's list and requests, a direct
read of its row and its rows in business tables come back empty, and whoami gives no role; a member
cannot restore; the owner restores and everything is back; after 30 days the restore is refused.
Nothing is erased in this round (docs/WORKSPACES.md, decision 14).
"""
import json
import uuid

import httpx
import psycopg
import pytest

from db.tests.test_settings_isolation import member_of

pytestmark = pytest.mark.isolation

HTTP = httpx.Client(timeout=30)


def rest(s, method, path, token, workspace=None, **kw):
    headers = {'apikey': s.stack.anon_key, 'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}
    if workspace:
        headers['X-Kalmex-Workspace'] = workspace
    return HTTP.request(method, f'{s.stack.url}/rest/v1/{path}', headers=headers, **kw)


def names(s, person):
    r = s.call('GET', '/workspaces', person.token)
    assert r.status_code == 200, r.text
    return {w['name']: str(w['id']) for w in r.json()['workspaces']}


@pytest.fixture(scope='module')
def world(app_stack):
    s = app_stack
    owner, ws = s.owner_with_workspace('Deletable')
    s.new_workspace(owner, 'Spare')       # a person's last business cannot be deleted
    other, ows = s.owner_with_workspace('Elsewhere')
    member = member_of(s, ws)
    admin = member_of(s, ws, 'admin')
    # a row of the business every member reads: a chat thread, shared with the team
    r = s.call('POST', '/brain/v2/chats', owner.token, ws)
    assert r.status_code == 201, r.text
    cid = r.json()['conversation_id']
    r = s.call('POST', f'/history/threads/{cid}/share', owner.token, ws, json={'shared': True})
    assert r.status_code == 200, r.text
    assert rest(s, 'GET', f'kalmex_chat_sessions?user_id=eq.{ws}&select=id', member.token, ws).json() == [{'id': cid}]
    return {'s': s, 'owner': owner, 'ws': ws, 'other': other, 'ows': ows, 'member': member, 'admin': admin}


def test_only_an_owner_of_this_business_can_delete(world):
    s, ws = world['s'], world['ws']
    for label, person in (('member', world['member']), ('admin', world['admin'])):
        r = s.call('DELETE', f'/workspaces/{ws}', person.token, ws, json={'name': 'Deletable'})
        assert r.status_code == 403, (label, r.text)
        r = rest(s, 'POST', 'rpc/kalmex_delete_workspace', person.token, ws, content=json.dumps({'p_workspace': ws, 'p_name': 'Deletable'}))
        assert r.status_code in (400, 401, 403), (label, r.text)
    # an owner of another business, naming this one
    other = world['other']
    r = s.call('DELETE', f'/workspaces/{ws}', other.token, ws, json={'name': 'Deletable'})
    assert r.status_code in (403, 404), r.text
    r = rest(s, 'POST', 'rpc/kalmex_delete_workspace', other.token, None, content=json.dumps({'p_workspace': ws, 'p_name': 'Deletable'}))
    assert r.status_code in (400, 401, 403), r.text
    nowhere = rest(s, 'POST', 'rpc/kalmex_delete_workspace', other.token, None, content=json.dumps({'p_workspace': str(uuid.uuid4()), 'p_name': 'Deletable'}))
    assert (r.status_code, r.json().get('message')) == (nowhere.status_code, nowhere.json().get('message')), 'another business answered like no business'
    # the wrong name
    r = s.call('DELETE', f'/workspaces/{ws}', world['owner'].token, ws, json={'name': 'Deletable Ltd'})
    assert r.status_code == 422, r.text
    assert 'Deletable' in names(s, world['member'])


def test_delete_hides_the_business_for_everyone_and_restore_brings_it_back(world):
    s, ws, owner, member = world['s'], world['ws'], world['owner'], world['member']
    with psycopg.connect(s.stack.dsn()) as c:
        before = c.execute('select count(*) from public.kalmex_chat_sessions where user_id = %s', (ws,)).fetchone()[0]
    assert before >= 1
    r = s.call('DELETE', f'/workspaces/{ws}', owner.token, ws, json={'name': ' deletable '})
    assert r.status_code == 200, r.text
    assert r.json()['erase_at'] > r.json()['deleted_at']
    for label, person in (('owner', owner), ('member', member), ('admin', world['admin'])):
        assert 'Deletable' not in names(s, person), label
        assert s.call('GET', '/background/jobs', person.token, ws).status_code in (403, 404), label
        who = rest(s, 'POST', 'rpc/kalmex_whoami', person.token, ws, content=json.dumps({'p_workspace': ws})).json()
        assert who.get('role') is None and who.get('workspace_id') is None, (label, who)
        # a direct read of its row: through the person's own list of businesses (how the app reads them) it is gone;
        # the table itself the signed-in role may not read at all on the hosted database, so it gives no row either
        rows = rest(s, 'POST', 'rpc/kalmex_list_workspaces', person.token, content='{}').json()
        assert ws not in {str(r['id']) for r in rows}, (label, rows)
        r = rest(s, 'GET', f'workspaces?id=eq.{ws}&select=id', person.token)
        assert r.status_code in (401, 403) and r.json().get('code') == '42501' and ws not in r.text, (label, r.text)
        rows = rest(s, 'GET', f'kalmex_chat_sessions?user_id=eq.{ws}&select=id', person.token, ws).json()
        assert rows == [], (label, rows)
    with psycopg.connect(s.stack.dsn()) as c:
        assert c.execute('select count(*) from public.kalmex_chat_sessions where user_id = %s', (ws,)).fetchone()[0] == before, 'nothing is erased in this round'
        assert c.execute('select deleted_at is not null from public.workspaces where id = %s', (ws,)).fetchone()[0]
        kinds = c.execute("select count(*) from public.workspace_access_events where workspace_id = %s and kind = 'removed'", (ws,)).fetchone()[0]
        assert kinds >= 3, 'every member is told to close their sockets'
    # the owner sees it in the deleted list; a member and another owner do not
    r = s.call('GET', '/workspaces/deleted', owner.token)
    assert [w['name'] for w in r.json()['workspaces']] == ['Deletable']
    assert s.call('GET', '/workspaces/deleted', member.token).json()['workspaces'] == []
    assert s.call('GET', '/workspaces/deleted', world['other'].token).json()['workspaces'] == []
    # a member, an admin and another owner cannot restore it
    for label, person in (('member', member), ('admin', world['admin']), ('other owner', world['other'])):
        r = s.call('POST', f'/workspaces/{ws}/restore', person.token)
        assert r.status_code in (403, 404), (label, r.text)
        r = rest(s, 'POST', 'rpc/kalmex_restore_workspace', person.token, None, content=json.dumps({'p_workspace': ws}))
        assert r.status_code in (400, 401, 403), (label, r.text)
    nowhere = rest(s, 'POST', 'rpc/kalmex_restore_workspace', world['other'].token, None, content=json.dumps({'p_workspace': str(uuid.uuid4())}))
    assert (r.status_code, r.json().get('message')) == (nowhere.status_code, nowhere.json().get('message'))
    # the owner restores: everyone has it again, with the rows
    r = s.call('POST', f'/workspaces/{ws}/restore', owner.token)
    assert r.status_code == 200, r.text
    assert r.json()['restored'] is True and r.json()['active']['id'] == ws
    for label, person in (('owner', owner), ('member', member)):
        assert names(s, person).get('Deletable') == ws, label
    assert s.call('GET', '/background/jobs', member.token, ws).status_code == 200
    assert s.call('GET', '/workspaces/deleted', owner.token).json()['workspaces'] == []


def test_after_thirty_days_the_restore_is_refused(world):
    s, ws, owner = world['s'], world['ws'], world['owner']
    assert s.call('DELETE', f'/workspaces/{ws}', owner.token, ws, json={'name': 'Deletable'}).status_code == 200
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("update public.workspaces set deleted_at = now() - interval '31 days' where id = %s", (ws,))
    assert s.call('GET', '/workspaces/deleted', owner.token).json()['workspaces'] == []
    r = s.call('POST', f'/workspaces/{ws}/restore', owner.token)
    assert r.status_code == 422, r.text
    assert 'Deletable' not in names(s, owner)


def test_a_person_cannot_repeat_a_business_name(world):
    s = world['s']
    person = s.sign_up()
    assert s.call('POST', '/workspaces', person.token, json={'name': 'Corner Shop'}).status_code == 201
    r = s.call('POST', '/workspaces', person.token, json={'name': '  corner shop '})
    # the refusal is coded since 1ef4d74b: its words are the registered line, the body no longer repeats the name
    assert r.status_code == 409 and r.json()['code'] == 'business_request_refused', r.text
    ws2 = s.new_workspace(person, 'Other Shop')
    r = s.call('PATCH', f'/workspaces/{ws2}', person.token, ws2, json={'name': 'CORNER SHOP'})
    assert r.status_code == 409, r.text
    # someone else may use the same name for their own business
    other = s.sign_up()
    assert s.call('POST', '/workspaces', other.token, json={'name': 'Corner Shop'}).status_code == 201


def test_the_sign_up_business_is_made_once(world):
    s = world['s']
    person = s.sign_up()
    first = s.call('POST', '/workspaces', person.token, json={'name': 'Signed Up', 'first': True})
    again = s.call('POST', '/workspaces', person.token, json={'name': 'Signed Up', 'first': True})
    assert first.status_code == 201 and again.status_code == 201, (first.text, again.text)
    assert first.json()['id'] == again.json()['id']
    assert list(names(s, person)) == ['Signed Up']
    # a plain creation still makes another business
    more = s.call('POST', '/workspaces', person.token, json={'name': 'Second'})
    assert more.status_code == 201 and more.json()['id'] != first.json()['id']
