"""Business profile gate on a migration-built local stack with fictional accounts."""

import json
from contextlib import contextmanager
from pathlib import Path

import psycopg
import pytest
from psycopg.types.json import Jsonb


pytestmark = pytest.mark.isolation

PATH = '/business/profile'
FIXTURES = Path(__file__).resolve().parents[3] / 'backend' / 'tests' / 'data' / 'business_profiles'
PROFILE_FIELDS = {
    'services': [{'name': 'Court booking', 'price': 48}],
    'customers': {'area': 'city', 'typical_customer': 'Local players'},
    'tone': {'style': 'warm', 'address': 'first names', 'sign_off': 'See you on court', 'words_to_avoid': ['guaranteed']},
}
FIELDS = {'services', 'customers.area', 'customers.typical_customer', 'tone.style', 'tone.address', 'tone.sign_off',
          'tone.words_to_avoid'}


@pytest.fixture
def people(app_stack, monkeypatch):
    a, wa = app_stack.owner_with_workspace('Fictional Basalt Padel Club')
    b, wb = app_stack.owner_with_workspace('Fictional Marble Finch Goods')
    admin, member, other = [app_stack.sign_up() for _ in range(3)]
    with psycopg.connect(app_stack.stack.dsn()) as conn:
        with conn.cursor() as cur:
            cur.executemany('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)',
                            [(wa, admin.user_id, 'admin'), (wa, member.user_id, 'member'), (wb, other.user_id, 'member')])
    return a, wa, b, wb, admin, member, other


def api(s, person, workspace, method='GET', suffix='', **kwargs):
    return s.call(method, PATH + suffix, token=person.token if person else None, workspace=workspace, **kwargs)


@contextmanager
def as_person(s, person, workspace):
    with psycopg.connect(s.stack.dsn()) as conn:
        conn.execute('set local role authenticated')
        conn.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(person.claims),))
        conn.execute("select set_config('request.headers', %s, true)", (json.dumps({'x-kalmex-workspace': workspace}),))
        yield conn


def test_every_saved_field_names_the_person_who_gave_it(app_stack, people):
    s = app_stack
    a, wa, _, _, admin, _, _ = people
    saved = api(s, a, wa, 'PUT', json=PROFILE_FIELDS)
    assert saved.status_code == 200, saved.text
    before = saved.json()['profile']
    assert set(before['sources']) == FIELDS
    assert all(m['source'] == 'owner' and m['set_at'] for m in before['sources'].values())
    assert api(s, a, wa).json()['profile'] == before
    changed = api(s, admin, wa, 'PUT', json={'customers': {'area': None}}).json()['profile']
    assert changed['customers'] == {**before['customers'], 'area': None}
    assert changed['sources']['customers.area']['source'] == 'owner'
    assert {k: v for k, v in changed['sources'].items() if k != 'customers.area'} == {
        k: v for k, v in before['sources'].items() if k != 'customers.area'}


def test_the_writing_function_itself_takes_prices_from_no_other_source(app_stack, people):
    _, wa, *_ = people
    with psycopg.connect(app_stack.stack.dsn()) as conn:
        for source in ('kalmex', 'system', None):
            conn.execute('insert into public.kalmex_business_profile (user_id) values (%s) on conflict do nothing', (wa,))
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute('select kalmex_private.profile_set_field(%s, %s, %s, %s)',
                             (wa, 'services', Jsonb(PROFILE_FIELDS['services']), source))
            conn.rollback()


def test_roles_direct_and_api(app_stack, people):
    s = app_stack
    a, wa, _, _, admin, member, _ = people
    for person, style in ((a, 'formal'), (admin, 'warm')):
        with as_person(s, person, wa) as conn:
            conn.execute('select public.kalmex_profile_save(%s, %s)', (wa, Jsonb({'tone': {'style': style}})))
    assert api(s, member, wa).json()['can_change'] is False
    for change in ({'tone': {'style': 'calm'}}, {'services': PROFILE_FIELDS['services']}):
        assert api(s, member, wa, 'PUT', json=change).status_code == 403
    assert api(s, None, wa).status_code == 401
    with as_person(s, member, wa) as conn:
        assert conn.execute('select tone, services from public.kalmex_business_profile').fetchone() == ({'style': 'warm'}, [])
    for sql, params in (
        ('update public.kalmex_business_profile set tone = %s', (Jsonb({'style': 'calm'}),)),
        ('select public.kalmex_profile_save(%s, %s)', (wa, Jsonb({'tone': {'style': 'calm'}}))),
        ('select public.kalmex_profile_save(%s, %s)', (wa, Jsonb({'services': PROFILE_FIELDS['services']}))),
    ):
        with pytest.raises(psycopg.errors.InsufficientPrivilege), as_person(s, member, wa) as conn:
            conn.execute(sql, params)


def test_other_workspace_cannot_read_or_change(app_stack, people):
    s = app_stack
    a, wa, b, wb, _, _, other = people
    assert api(s, a, wa, 'PUT', json={'tone': {'style': 'warm'}}).status_code == 200
    for person in (b, other):
        assert api(s, person, wa).status_code == 403
        assert api(s, person, wa, 'PUT', json={'tone': {'style': 'calm'}}).status_code == 403
        assert api(s, person, wb).json()['profile']['tone'] == {}
        with as_person(s, person, wb) as conn:
            assert not conn.execute('select 1 from public.kalmex_business_profile where user_id = %s', (wa,)).fetchall()
        with pytest.raises(psycopg.errors.InsufficientPrivilege), as_person(s, person, wb) as conn:
            conn.execute('select public.kalmex_profile_save(%s, %s)', (wa, Jsonb({'tone': {'style': 'calm'}})))
    assert api(s, a, wa).json()['profile']['tone']['style'] == 'warm'


def test_the_ai_reads_every_saved_price(app_stack, people):
    from services import business_context, locale_format
    from services.supabase_client import RequestAccess, request_access

    a, wa, _, _, _, _, _ = people
    data = json.loads((FIXTURES / 'padel.json').read_text(encoding='utf-8'))['profile']
    assert app_stack.call('PUT', '/workspace/settings', a.token, wa, json={'currency': 'EUR'}).status_code == 200
    assert api(app_stack, a, wa, 'PUT', json=data).status_code == 200
    for price in range(107, 117):
        services = [{**data['services'][0], 'price': price}]
        result = api(app_stack, a, wa, 'PUT', json={'services': services})
        assert result.status_code == 200, result.text
        access = RequestAccess(a.token, wa, PATH)
        with request_access(access):
            read = business_context.read(access.client(), wa)
        shown = locale_format.fmt_money(price, code='EUR', compact=True)
        assert [x['price'] for x in read.sells] == [shown] and shown in json.loads(read.block()[10:-11])['sells'][0]['price']


def test_database_rejects_text_price(app_stack, people):
    a, wa, *_ = people
    invalid = {'services': [{'name': 'Court booking', 'price': '48'}]}
    assert api(app_stack, a, wa, 'PUT', json=invalid).status_code == 422
    with pytest.raises(psycopg.errors.InvalidParameterValue), as_person(app_stack, a, wa) as conn:
        conn.execute('select public.kalmex_profile_save(%s, %s)', (wa, Jsonb(invalid)))


def test_database_and_api_schema_match(app_stack):
    from services.business_profile import SCHEMA

    with psycopg.connect(app_stack.stack.dsn()) as conn:
        for group, spec in SCHEMA.items():
            assert conn.execute('select kalmex_private.business_profile_schema(%s)', (group,)).fetchone()[0] == spec


def test_form_round_trip_and_conflict(app_stack, people):
    a, wa, _, _, _, member, _ = people
    legacy = {'name': 'Call', 'price_unit': 'from', 'duration_minutes': 45, 'price': 0}
    saved = api(app_stack, a, wa, 'PUT', json={'services': [legacy]}).json()['profile']
    assert saved['services'] == [{**legacy, 'price_unit': 'per job', 'starting_price': 'yes'}]
    patch = {'_version': saved['updated_at'], '_rows': {'services': [0, None, None]},
             'services': [{'price': 20}, {}, {'name': 'Print', 'price': 12.35, 'price_unit': 'per item'}]}
    assert api(app_stack, member, wa, 'PUT', json=patch).status_code == 403
    result = api(app_stack, a, wa, 'PUT', json=patch).json()
    assert result['issues'][0]['field'] == 'name' and result['issues'][0]['index'] == 0
    assert api(app_stack, a, wa).json()['profile']['services'] == saved['services'] + patch['services'][2:]
    assert api(app_stack, a, wa, 'PUT', json=patch).status_code == 409
    assert api(app_stack, member, wa).json()['can_change'] is False


def test_stale_write_refused_inside_the_database(app_stack, people):
    a, wa, *_ = people
    first = api(app_stack, a, wa, 'PUT', json=PROFILE_FIELDS).json()['profile']
    patch = {'services': [{'name': 'Repair', 'job_time': 3, 'job_unit': 'days', 'price_unit': 'per job',
                           'starting_price': 'yes', 'price': 10000000, 'duration_minutes': 45}]}
    assert api(app_stack, a, wa, 'PUT', json=patch).json()['profile']['services'] == patch['services']
    headers = {'x-kalmex-workspace': wa, 'x-profile-version': first['updated_at']}
    with pytest.raises(psycopg.DatabaseError) as error, as_person(app_stack, a, wa) as conn:
        conn.execute("select set_config('request.headers', %s, true)", (json.dumps(headers),))
        conn.execute('select public.kalmex_profile_save(%s, %s)', (wa, Jsonb(PROFILE_FIELDS)))
    assert error.value.sqlstate == 'PT409'
    assert api(app_stack, a, wa).json()['profile']['services'] == patch['services']


def test_rejected_addition_does_not_replace_saved_rows(app_stack, people):
    a, wa, *_ = people
    api(app_stack, a, wa, 'PUT', json=PROFILE_FIELDS)
    bad = {'services': [{'name': 'W' * 121, 'price': 10000001}], '_rows': {'services': [None]}}
    response = api(app_stack, a, wa, 'PUT', json=bad)
    assert response.status_code == 422
    assert {i['field'] for i in response.json()['issues']} == {'name', 'price'}
    assert api(app_stack, a, wa).json()['profile']['services'] == PROFILE_FIELDS['services']
