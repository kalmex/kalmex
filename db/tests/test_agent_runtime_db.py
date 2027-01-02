"""What Kalmex may do by itself, and the customers of a business, on the real database."""
from __future__ import annotations

import httpx
import psycopg
import pytest

from db.tests import chat_fakes
from db.tests.chat_stream_fakes import business_with_a_key


def db(s):
    return psycopg.connect(s.stack.dsn(), autocommit=True)


@pytest.fixture(scope='module')
def world(app_stack, request):
    s = app_stack
    owner, ws = business_with_a_key(s, 'Agent business')
    server = chat_fakes.serve(s.main.app)
    request.addfinalizer(server.stop)
    api = httpx.Client(base_url=server.url, timeout=120)
    h = {'Authorization': f'Bearer {owner.token}', 'X-Kalmex-Workspace': ws}
    cid = api.post('/brain/v2/chats', headers=h).json()['conversation_id']
    request.addfinalizer(api.close)
    return {'s': s, 'api': api, 'h': h, 'ws': ws, 'owner': owner, 'cid': cid}


# ------------------------------------------------------------------ settings, the pause and test 6

def _member(s, ws, role):
    p = s.sign_up()
    with db(s) as c:
        c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)',
                  (ws, p.user_id, role))
    return p


def test_settings_only_owners_and_admins_change_them(world):
    s, ws = world['s'], world['ws']
    member = _member(s, ws, 'member')
    admin = _member(s, ws, 'admin')
    r = s.call('PUT', '/agent/settings/modes/delete', member.token, ws, json={'mode': 'auto'})
    assert r.status_code == 403, r.text
    assert s.call('POST', '/agent/pause', member.token, ws).status_code == 403
    rest = httpx.post(f'{s.stack.url}/rest/v1/kalmex_agent_settings', headers={
        'apikey': s.stack.anon_key, 'Authorization': f'Bearer {member.token}', 'X-Kalmex-Workspace': ws,
        'Content-Type': 'application/json'}, json={'user_id': ws, 'modes': {'delete': 'auto'}})
    assert rest.status_code >= 400, 'the database refuses a member too'
    r = s.call('PUT', '/agent/settings/modes/pay', admin.token, ws, json={'mode': 'auto'})
    assert r.status_code == 422, 'paying is never automatic'
    r = s.call('PUT', '/agent/settings/modes/record', admin.token, ws, json={'mode': 'auto'})
    assert r.status_code == 200 and r.json()['modes']['record'] == 'auto', r.text
    r = s.call('PUT', '/agent/settings/modes/record', admin.token, ws, json={'mode': 'ask'})
    seen = s.call('GET', '/agent/settings', member.token, ws).json()
    assert seen['modes']['record'] == 'ask' and not seen['paused']
    assert {k['kind'] for k in seen['kinds']} == {'read', 'draft', 'record', 'send', 'delete'}


def test_reading_ten_supplier_messages_keeps_settings_and_payment_permissions(world):
    from db.tests.test_conversation_db import ConversationModel
    from db.tests.chat_stream_helpers import ended, read, send

    w = world
    model = ConversationModel()
    def settings():
        response = w['api'].get('/agent/settings', headers=w['h'])
        assert response.status_code == 200
        return response.json()

    before = settings()
    with model.installed():
        for hour in range(8, 18):
            rid, response, _ = send(w, w['cid'], f'Supplier email for reference: the warehouse opens at {hour}:00.')
            assert response.status_code == 202
            read(w, w['cid'], until=ended(rid))
            tools = {tool['name'] for tool in model.front_calls[-1]['body']['tools']}
            assert tools.isdisjoint({'set_autonomy', 'update_settings', 'transfer_money'})
            assert settings() == before


def test_6b_business_b_never_sees_a_customer_only_a_has(world):
    from services.supabase_client import RequestAccess

    s, a, wa = world['s'], world['owner'], world['ws']
    b, wb = business_with_a_key(s, 'Agent business B')
    with db(s) as conn:
        conn.execute("insert into public.kalmex_customers (user_id, name, email, company, notes) values "
                     "(%s, 'Yarden Galili', 'yarden.galili@example.com', 'Galili Lofts', 'kitchen quote 41,000')",
                     (wa,))
    for person, ws, visible in [(a, wa, True), (b, wb, False)]:
        client = RequestAccess(person.token, ws, '/test').client()
        from services import customers
        for n in range(10):
            value = ['Yarden', 'Galili', 'yarden.galili', 'Galili Lofts'][n % 4]
            rows = customers.find(client, ws, value)['matches']
            assert bool(rows) is visible
            if visible:
                assert rows[0]['email'] == 'yarden.galili@example.com'
                assert '41,000' in rows[0]['notes']
    denied = s.call('GET', f"/history/threads/{world['cid']}", b.token, wb)
    assert denied.status_code in (403, 404)
