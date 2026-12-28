"""S18.375 CUSTOMERS: the customer list of a business, on a migration-built stack with fictional people.

Two businesses never see, find, change or delete each other's customers (routes, direct database access, the service
the chat tool uses). Members read, admins write, in the database itself. The hard cases of the card: a name only,
the same name twice, Hebrew and Arabic names, 2,000 customers, a capital email, a phone with letters or an extension,
a search of "%", "a,b" and "(", a deleted customer open elsewhere, the same save twice. The data export finds the table
and a business erase takes the rows.
"""
import json
import time
import uuid
from contextlib import contextmanager

import httpx
import psycopg
import pytest

from db.tests.test_settings_isolation import member_of

pytestmark = pytest.mark.isolation

HTTP = httpx.Client(timeout=30)


def rest(s, method, path, person, workspace, **kw):
    headers = {'apikey': s.stack.anon_key, 'Authorization': f'Bearer {person.token}', 'Content-Type': 'application/json',
               'X-Kalmex-Workspace': workspace, 'Prefer': 'return=representation'}
    return HTTP.request(method, f'{s.stack.url}/rest/v1/{path}', headers=headers, **kw)


@contextmanager
def as_person(s, person, workspace):
    with psycopg.connect(s.stack.dsn()) as conn:
        conn.execute('set local role authenticated')
        conn.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(person.claims),))
        conn.execute("select set_config('request.headers', %s, true)", (json.dumps({'x-kalmex-workspace': workspace}),))
        yield conn


def api(s, person, ws, method, path='', **kw):
    return s.call(method, '/customers' + path, token=person.token, workspace=ws, **kw)


def add(s, person, ws, **fields):
    r = api(s, person, ws, 'POST', json=fields)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body['added'], body
    return body['customer']


def names(r):
    assert r.status_code == 200, r.text
    return [c['name'] for c in r.json()['customers']]


@pytest.fixture(scope='module')
def world(app_stack):
    s = app_stack
    a, wa = s.owner_with_workspace('Fictional Basalt Studio')
    b, wb = s.owner_with_workspace('Fictional Marble Goods')
    member, admin = member_of(s, wa, 'member'), member_of(s, wa, 'admin')
    with psycopg.connect(s.stack.dsn()) as conn:
        for ws in (wa, wb):
            conn.execute("insert into public.workspace_settings (user_id,country) values (%s,'IL') "
                         "on conflict (user_id) do update set country='IL'", (ws,))
    dana = add(s, a, wa, name='Dana Levi', company='Levi Interiors', phone='050-555 0142', email='Dana@Example.com',
               address='Street 1, Haifa', notes='Prefers a call before an email.')
    other = add(s, b, wb, name='Dana Mizrahi', phone='052-555-0199', email='dana.m@example.com')
    return {'s': s, 'a': a, 'wa': wa, 'b': b, 'wb': wb, 'member': member, 'admin': admin, 'dana': dana, 'other': other}


# ------------------------------------------------------------------ two businesses

def test_a_business_sees_only_its_own_customers(world):
    s, a, wa, b, wb = (world[k] for k in ('s', 'a', 'wa', 'b', 'wb'))
    assert names(api(s, a, wa, 'GET', params={'q': 'dana'})) == ['Dana Levi']
    assert names(api(s, b, wb, 'GET', params={'q': 'dana'})) == ['Dana Mizrahi']
    # the other business's number and email find nothing here
    assert names(api(s, a, wa, 'GET', params={'q': '0525550199'})) == []
    assert names(api(s, a, wa, 'GET', params={'q': 'dana.m@example.com'})) == []


def test_a_business_cannot_read_change_or_delete_the_others_customer_by_route(world):
    s, a, wa, b, wb, other = (world[k] for k in ('s', 'a', 'wa', 'b', 'wb', 'other'))
    cid = other['id']
    assert api(s, a, wa, 'GET', f'/{cid}').status_code == 404
    assert api(s, a, wa, 'PUT', f'/{cid}', json={'name': 'Taken'}).status_code == 404
    assert api(s, a, wa, 'DELETE', f'/{cid}').status_code == 404
    # named business B in the header: a is not a member there
    for method, kw in (('GET', {}), ('PUT', {'json': {'name': 'Taken'}}), ('DELETE', {})):
        assert api(s, a, wb, method, f'/{cid}', **kw).status_code in (401, 403, 404)
    assert api(s, a, wb, 'POST', json={'name': 'Planted'}).status_code in (401, 403, 404)
    assert api(s, a, wb, 'GET').status_code in (401, 403, 404)
    assert api(s, b, wb, 'GET', f'/{cid}').json()['customer']['name'] == 'Dana Mizrahi'


def test_a_business_cannot_touch_the_others_customer_in_the_database(world):
    s, a, wa, wb, other = (world[k] for k in ('s', 'a', 'wa', 'wb', 'other'))
    cid = other['id']
    with as_person(s, a, wa) as conn:
        assert conn.execute('select count(*) from public.kalmex_customers where id = %s', (cid,)).fetchone()[0] == 0
        assert conn.execute("update public.kalmex_customers set name = 'x' where id = %s", (cid,)).rowcount == 0
        assert conn.execute('delete from public.kalmex_customers where id = %s', (cid,)).rowcount == 0
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("insert into public.kalmex_customers (user_id, name) values (%s, 'Planted')", (wb,))
    with as_person(s, a, wa) as conn:        # a row cannot be moved into another business either
        own = conn.execute('select id from public.kalmex_customers limit 1').fetchone()[0]
        with pytest.raises(psycopg.Error):
            conn.execute('update public.kalmex_customers set user_id = %s where id = %s', (wb, own))
    with psycopg.connect(s.stack.dsn()) as conn:
        assert conn.execute('select name from public.kalmex_customers where id = %s', (cid,)).fetchone()[0] == 'Dana Mizrahi'


def test_the_chat_reader_sees_only_its_business(world):
    """services.customers is what search_crm and the planner call, with the person's own client."""
    from services import customers
    s, a, wa, b, wb = (world[k] for k in ('s', 'a', 'wa', 'b', 'wb'))
    client = _client(s, a, wa)
    assert [r['name'] for r in customers.find(client, wa, 'dana')['matches']] == ['Dana Levi']
    assert customers.find(client, wa, 'mizrahi')['matches'] == []
    assert 'Dana Levi' in customers.names(client, wa) and 'Dana Mizrahi' not in customers.names(client, wa)
    # asking for business B's id with A's token returns nothing: the row rules answer
    assert customers.find(client, wb, 'dana')['matches'] == []
    assert customers.names(client, wb) == []


def _client(s, person, ws):
    from postgrest import SyncPostgrestClient
    return SyncPostgrestClient(f'{s.stack.url}/rest/v1', headers={
        'apikey': s.stack.anon_key, 'Authorization': f'Bearer {person.token}', 'X-Kalmex-Workspace': ws})


# ------------------------------------------------------------------ rights

def test_every_member_reads_and_only_admins_write(world):
    s, a, wa, member, admin, dana = (world[k] for k in ('s', 'a', 'wa', 'member', 'admin', 'dana'))
    r = api(s, member, wa, 'GET')
    assert r.status_code == 200 and r.json()['can_change'] is False and 'Dana Levi' in names(r)
    assert api(s, member, wa, 'GET', f"/{dana['id']}").status_code == 200
    assert api(s, member, wa, 'POST', json={'name': 'Nope'}).status_code == 403
    assert api(s, member, wa, 'PUT', f"/{dana['id']}", json={'name': 'Nope'}).status_code == 403
    assert api(s, member, wa, 'DELETE', f"/{dana['id']}").status_code == 403
    with as_person(s, member, wa) as conn:       # and the database says the same
        assert conn.execute('select count(*) from public.kalmex_customers').fetchone()[0] >= 1
        assert conn.execute("update public.kalmex_customers set name = 'x'").rowcount == 0
        assert conn.execute('delete from public.kalmex_customers').rowcount == 0
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("insert into public.kalmex_customers (user_id, name) values (%s, 'Nope')", (wa,))
    made = add(s, admin, wa, name='Admin Made')
    assert api(s, admin, wa, 'DELETE', f"/{made['id']}").status_code == 200
    assert api(s, a, wa, 'GET').json()['can_change'] is True


def test_the_server_sets_the_id_the_creator_and_the_times(world):
    s, a, wa = world['s'], world['a'], world['wa']
    chosen = str(uuid.uuid4())
    r = rest(s, 'POST', 'kalmex_customers', a, wa, json={'id': chosen, 'user_id': wa, 'name': 'Own Id', 'created_by': None,
                                                         'created_at': '2001-01-01T00:00:00Z'})
    assert r.status_code == 201, r.text
    row = r.json()[0]
    assert row['id'] != chosen and row['created_by'] == a.user_id and not row['created_at'].startswith('2001')
    again = rest(s, 'PATCH', f"kalmex_customers?id=eq.{row['id']}", a, wa, json={'id': chosen, 'created_by': None, 'name': 'Own Id 2'})
    assert again.status_code == 200 and again.json()[0]['id'] == row['id'] and again.json()[0]['created_by'] == a.user_id
    assert again.json()[0]['updated_at'] > row['updated_at']


# ------------------------------------------------------------------ finding

def test_a_phone_is_found_by_its_digits_in_any_writing(world):
    s, a, wa = world['s'], world['a'], world['wa']
    for q in ('050-555 0142', '0505550142', '+972505550142', '+972 (50) 555-0142', '5550142', '555 01'):
        assert names(api(s, a, wa, 'GET', params={'q': q})) == ['Dana Levi'], q
    assert names(api(s, a, wa, 'GET', params={'q': '052-555-0199'})) == []


def test_a_phone_with_letters_or_an_extension_keeps_its_number(world):
    s, a, wa = world['s'], world['a'], world['wa']
    add(s, a, wa, name='Ext Person', phone='+972 52 555 0187 ext. 12')
    add(s, a, wa, name='Letters Person', phone='1-800-FLOWERS')
    assert names(api(s, a, wa, 'GET', params={'q': '0525550187'})) == ['Ext Person']
    assert names(api(s, a, wa, 'GET', params={'q': '1-800'})) == ['Letters Person']
    r = api(s, a, wa, 'POST', json={'name': 'No Digits', 'phone': 'call me'})
    assert r.status_code == 422 and r.json()['code'] == 'customer_invalid'


def test_search_signs_never_change_the_query(world):
    s, a, wa = world['s'], world['a'], world['wa']
    add(s, a, wa, name='Percent 100% Pty', company='Under_Score Ltd')
    add(s, a, wa, name='Comma, Person')
    total = api(s, a, wa, 'GET').json()['total']
    for q in ('%', '_', '(', ')', 'a,b', '"', '\\', '*', 'x" or "1"="1', 'name.eq.Dana', ',,,', '%%', ').or(name.neq.x'):
        r = api(s, a, wa, 'GET', params={'q': q})
        assert r.status_code == 200, (q, r.text)
        assert r.json()['total'] < total, q          # never the whole list
    assert names(api(s, a, wa, 'GET', params={'q': '100%'})) == ['Percent 100% Pty']
    assert names(api(s, a, wa, 'GET', params={'q': 'under_score'})) == ['Percent 100% Pty']
    assert names(api(s, a, wa, 'GET', params={'q': 'comma,'})) == ['Comma, Person']
    assert names(api(s, a, wa, 'GET', params={'q': '_'})) == ['Percent 100% Pty']


def test_hebrew_and_arabic_names_and_the_same_name_twice(world):
    s, a, wa = world['s'], world['a'], world['wa']
    add(s, a, wa, name='דנה לוי', company='לוי עיצוב')
    add(s, a, wa, name='سارة أحمد')
    one = add(s, a, wa, name='Sam Twin', phone='054-111-2222')
    two = add(s, a, wa, name='Sam Twin', phone='054-333-4444')
    assert one['id'] != two['id']
    assert names(api(s, a, wa, 'GET', params={'q': 'דנה'})) == ['דנה לוי']
    assert names(api(s, a, wa, 'GET', params={'q': 'עיצוב'})) == ['דנה לוי']
    assert names(api(s, a, wa, 'GET', params={'q': 'سارة'})) == ['سارة أحمد']
    assert names(api(s, a, wa, 'GET', params={'q': 'sam twin'})) == ['Sam Twin', 'Sam Twin']
    assert names(api(s, a, wa, 'GET', params={'q': 'twin 054-333'})) == ['Sam Twin']


def test_a_name_only_and_a_capital_email(world):
    s, a, wa = world['s'], world['a'], world['wa']
    only = add(s, a, wa, name='Only A Name')
    row = api(s, a, wa, 'GET', f"/{only['id']}").json()['customer']
    assert (row['company'], row['phone'], row['email'], row['address'], row['notes']) == ('',) * 5
    assert names(api(s, a, wa, 'GET', params={'q': 'DANA@EXAMPLE.COM'})) == ['Dana Levi']
    assert names(api(s, a, wa, 'GET', params={'q': 'dana@example.com'})) == ['Dana Levi']


# ------------------------------------------------------------------ the same phone or email again

def test_the_same_phone_or_email_answers_with_the_existing_customer(world):
    s, a, wa = world['s'], world['a'], world['wa']
    r = api(s, a, wa, 'POST', json={'name': 'Dana L', 'phone': '+972505550142'})
    body = r.json()
    assert r.status_code == 200 and body['added'] is False
    assert body['existing']['name'] == 'Dana Levi' and body['existing']['same'] == 'phone'
    r = api(s, a, wa, 'POST', json={'name': 'Dana L2', 'email': 'DANA@example.COM'})
    assert r.json()['added'] is False and r.json()['existing']['same'] == 'email'
    assert names(api(s, a, wa, 'GET', params={'q': 'Dana L'})) == ['Dana Levi']      # nothing was added
    # Add anyway writes a second one, on purpose
    r = api(s, a, wa, 'POST', json={'name': 'Dana L3', 'email': 'dana@example.com', 'force': True})
    assert r.json()['added'] is True
    # the other business's customer with this email is no duplicate here
    assert api(s, a, wa, 'POST', json={'name': 'Mizrahi here', 'email': 'dana.m@example.com'}).json()['added'] is True


# ------------------------------------------------------------------ change, conflict, delete

def test_two_people_changing_one_customer_the_second_gets_the_conflict(world):
    s, a, wa, admin = world['s'], world['a'], world['wa'], world['admin']
    c = add(s, a, wa, name='Conflict One', notes='first')
    seen = api(s, a, wa, 'GET', f"/{c['id']}").json()['customer']
    first = api(s, a, wa, 'PUT', f"/{c['id']}", json={'notes': 'by a', 'version': seen['updated_at']})
    assert first.status_code == 200 and first.json()['customer']['notes'] == 'by a'
    second = api(s, admin, wa, 'PUT', f"/{c['id']}", json={'notes': 'by admin', 'version': seen['updated_at']})
    assert second.status_code == 409 and second.json()['code'] == 'customer_changed'
    assert api(s, a, wa, 'GET', f"/{c['id']}").json()['customer']['notes'] == 'by a'
    fresh = api(s, admin, wa, 'PUT', f"/{c['id']}", json={'notes': 'by admin', 'version': first.json()['customer']['updated_at']})
    assert fresh.status_code == 200


def test_a_deleted_customer_open_in_a_second_tab(world):
    s, a, wa = world['s'], world['a'], world['wa']
    c = add(s, a, wa, name='Gone Soon')
    seen = api(s, a, wa, 'GET', f"/{c['id']}").json()['customer']
    assert api(s, a, wa, 'DELETE', f"/{c['id']}").status_code == 200
    assert api(s, a, wa, 'PUT', f"/{c['id']}", json={'notes': 'late', 'version': seen['updated_at']}).status_code == 404
    assert api(s, a, wa, 'DELETE', f"/{c['id']}").status_code == 404
    assert api(s, a, wa, 'GET', f"/{c['id']}").status_code == 404
    with psycopg.connect(s.stack.dsn()) as conn:     # deleted for real
        assert conn.execute('select count(*) from public.kalmex_customers where id = %s', (c['id'],)).fetchone()[0] == 0


def test_values_are_checked(world):
    s, a, wa = world['s'], world['a'], world['wa']
    for body in ({'name': '   '}, {'name': 'x' * 201}, {'name': 'Ok', 'email': 'not an email'}, {'name': 'Ok', 'email': 'a@b'},
                 {'name': 'Ok', 'notes': 'n' * 4001}):
        r = api(s, a, wa, 'POST', json=body)
        assert r.status_code == 422, (body, r.text)
    assert api(s, a, wa, 'POST', json={'name': 'Ok', 'unknown': 1}).status_code == 422
    assert api(s, a, wa, 'PUT', '/not-an-id', json={'name': 'x'}).status_code in (404, 422)


# ------------------------------------------------------------------ 2,000 customers

def test_two_thousand_customers_the_list_stays_quick(world):
    s, a, wa = world['s'], world['a'], world['wa']
    with psycopg.connect(s.stack.dsn(), autocommit=True) as conn:
        conn.execute("insert into public.kalmex_customers (user_id, name, company, phone, email) "
                     "select %s, 'Bulk ' || lpad(g::text, 5, '0'), 'Co ' || g, '050-' || lpad((1000000 + g)::text, 7, '0'), "
                     "'bulk' || g || '@example.com' from generate_series(1, 2000) g", (wa,))
    start = time.perf_counter()
    page = api(s, a, wa, 'GET').json()
    one = time.perf_counter() - start
    assert len(page['customers']) == 50 and page['total'] >= 2000 and page['more'] is True
    start = time.perf_counter()
    found = api(s, a, wa, 'GET', params={'q': 'bulk 01999'}).json()
    two = time.perf_counter() - start
    assert [c['name'] for c in found['customers']] == ['Bulk 01999']
    last = api(s, a, wa, 'GET', params={'offset': page['total'] - 10}).json()
    assert len(last['customers']) == 10 and last['more'] is False
    assert one < 2.0 and two < 2.0, (one, two)
    print('customers list ms', round(one * 1000), 'search ms', round(two * 1000))


# ------------------------------------------------------------------ export and deletion

def test_the_data_export_finds_the_table_and_a_business_erase_takes_the_rows(app_stack):
    from tools.recovery import backup
    s = app_stack
    a, wa = s.owner_with_workspace('Fictional Erasable Studio')
    add(s, a, wa, name='Export Me', phone='+972509990000')
    with psycopg.connect(s.stack.dsn(), autocommit=True) as conn:
        assert backup.catalog(conn).get('public.kalmex_customers') == 'user_id'
        rows = [r[0] for r in conn.execute('select to_jsonb(t) from public.kalmex_customers t where user_id = %s', (wa,))]
        assert rows and rows[0]['name'] == 'Export Me' and rows[0]['phone_digits'] == '972509990000'
        # a soft-deleted business hides its customers from everyone who was a member
        owner_two = s.new_workspace(a, 'Spare Business')
        r = s.call('DELETE', f'/workspaces/{wa}', a.token, wa, json={'name': 'Fictional Erasable Studio'})
        assert r.status_code == 200, r.text
        with as_person(s, a, wa) as c2:
            assert c2.execute('select count(*) from public.kalmex_customers').fetchone()[0] == 0
        assert api(s, a, wa, 'GET').status_code in (401, 403, 404)
        # the erase of the business takes the rows with it
        conn.execute('delete from public.workspaces where id = %s', (wa,))
        assert conn.execute('select count(*) from public.kalmex_customers where user_id = %s', (wa,)).fetchone()[0] == 0
        assert owner_two


def test_customer_listing_sizes_kind_filter_and_identity(app_stack):
    from services.agent.connectors import _crm
    from services.agent.tool_context import ToolContext
    s = app_stack
    owner, ws = s.owner_with_workspace('Fictional Cedar')
    ctx = ToolContext(ws, owner.user_id, '', client=_client(s, owner, ws))
    for n in range(16):
        if n:
            add(s, owner, ws, name=f'Entry {n:02}', kind='companies' if n % 2 else 'families')
        if n in (0, 1, 2, 10, 11, 15):
            listing = _crm(ctx, '')
            assert (listing['shown'], listing['total']) == (min(10, n), n)
            assert [r['name'] for r in listing['matches']] == [f'Entry {i:02}' for i in range(n, max(n-10, 0), -1)]
    assert listing['kind_counts'] == {'companies': 8, 'families': 7}
    assert _crm(ctx, 'Entry 03')['total'] == 1
    assert names(api(s, owner, ws, 'GET', params={'kind': 'companies', 'q': 'Entry 1'})) == [
        'Entry 01', 'Entry 11', 'Entry 13', 'Entry 15']
    with as_person(s, owner, ws) as conn:
        creator = conn.execute("insert into public.kalmex_customers (user_id,name,created_by) "
                               "values (%s,'Test',gen_random_uuid()) returning created_by", (ws,)).fetchone()[0]
        assert str(creator) == owner.user_id


def test_local_phone_and_refusal(world):
    s, a, ws = world['s'], world['a'], world['wa']
    row = add(s, a, ws, name='Taylor', phone='025550100')
    assert row['phone'] == '+97225550100'
    same = api(s, a, ws, 'POST', json={'name': 'Other', 'phone': '+972 2 555 0100 x12'}).json()
    assert same['existing']['id'] == row['id']
    for field, reason in [('email', 'form'), ('phone', 'digits')]:
        response = api(s, a, ws, 'POST', json={'name': 'Other', field: 'nonsense'}).json()
        assert (response['field'], response['reason']) == (field, reason)


@pytest.mark.needs_source('supabase/migrations/20261231100000_customer_details.sql')
def test_existing_phone_conversion(app_stack):
    from pathlib import Path
    from services.phones import DIALING_CODES
    s = app_stack
    owner, ws = s.owner_with_workspace('Fictional Ash')
    migration = Path(__file__).parents[2] / 'supabase/migrations/20261231100000_customer_details.sql'
    sql = migration.read_text(encoding='utf-8')
    assert json.loads(sql.split("codes jsonb := '")[1].split("'")[0]) == DIALING_CODES
    with psycopg.connect(s.stack.dsn()) as conn:
        conn.execute("insert into public.workspace_settings (user_id,country,business) values (%s,'IL',%s) "
                     "on conflict (user_id) do update set country='IL', business=excluded.business",
                     (ws, json.dumps({'phone': '025550100', 'about': 'Store'})))
        conn.execute("insert into public.kalmex_customers (user_id,name,phone) values "
                     "(%s,'Test','025550100 x12'),(%s,'Second','+1 416 555 0101')", (ws, ws))
        conn.execute(sql[sql.index('do $$'):])
        assert conn.execute('select phone from public.kalmex_customers where user_id=%s order by name',
                            (ws,)).fetchall() == [('+14165550101',), ('+97225550100 ext 12',)]
        assert conn.execute('select business from public.workspace_settings where user_id=%s',
                            (ws,)).fetchone()[0] == {'phone': '+97225550100', 'about': 'Store'}


def test_the_phone_of_the_business_is_kept_in_one_form(app_stack):
    s = app_stack
    owner, ws = s.owner_with_workspace('Fictional Beech')
    with psycopg.connect(s.stack.dsn()) as conn:
        conn.execute("insert into public.workspace_settings (user_id,country) values (%s,'IL') "
                     "on conflict (user_id) do update set country='IL'", (ws,))
    response = s.call('PUT', '/workspace/settings', token=owner.token, workspace=ws,
                      json={'business': {'phone': '025550100'}})
    assert response.json()['settings']['business']['phone'] == '+97225550100'
    bad = s.call('PUT', '/workspace/settings', token=owner.token, workspace=ws,
                 json={'business': {'phone': 'bad'}})
    assert bad.status_code == 422 and bad.json()['field'] == 'phone'
