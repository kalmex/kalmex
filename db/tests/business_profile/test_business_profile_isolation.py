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
PROPOSALS = {
    'services': [{'name': 'Coaching', 'price': 100}],
    'customers.area': 'region',
    'customers.typical_customer': 'Competitive players',
    'tone.style': 'direct',
    'tone.address': 'formal',
    'tone.sign_off': 'Regards',
    'tone.words_to_avoid': ['always'],
}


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


def suggest(s, workspace, field, value) -> str:
    """A suggestion that waits for a decision, as its row holds it."""
    with psycopg.connect(s.stack.dsn()) as conn:
        conn.execute('insert into public.kalmex_business_profile (user_id) values (%s) on conflict do nothing', (workspace,))
        return str(conn.execute('insert into public.kalmex_profile_suggestions (user_id, field, value, source_note) '
                                'values (%s, %s, %s, %s) returning id',
                                (workspace, field, Jsonb(value), 'Fictional onboarding note')).fetchone()[0])


@contextmanager
def as_person(s, person, workspace):
    with psycopg.connect(s.stack.dsn()) as conn:
        conn.execute('set local role authenticated')
        conn.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(person.claims),))
        conn.execute("select set_config('request.headers', %s, true)", (json.dumps({'x-kalmex-workspace': workspace}),))
        yield conn


def test_owner_edits_win(app_stack, people):
    s = app_stack
    a, wa, _, _, admin, _, _ = people
    saved = api(s, a, wa, 'PUT', json=PROFILE_FIELDS)
    assert saved.status_code == 200, saved.text
    before = saved.json()['profile']
    assert len(before['sources']) == len(PROPOSALS)
    assert all(m['source'] == 'owner' and m['set_at'] for m in before['sources'].values())
    for field, value in PROPOSALS.items():
        suggest(s, wa, field, value)
    assert api(s, a, wa).json()['profile'] == before
    opened = api(s, a, wa, suffix='/suggestions').json()['suggestions']
    assert len(opened) == len(PROPOSALS)
    tone = next(x for x in opened if x['field'] == 'tone.style')
    dismiss = next(x for x in opened if x['field'] == 'tone.sign_off')
    result = api(s, admin, wa, 'POST', f"/suggestions/{tone['id']}", json={'accept': True})
    assert result.status_code == 200, result.text
    assert result.json()['profile']['tone']['style'] == 'direct'
    assert result.json()['profile']['sources']['tone.style']['source'] == 'owner'
    assert api(s, a, wa, 'POST', f"/suggestions/{tone['id']}", json={'accept': False}).json()['decision']['status'] == 'accepted'
    result = api(s, a, wa, 'POST', f"/suggestions/{dismiss['id']}", json={'accept': False})
    assert result.json()['decision']['status'] == 'dismissed'
    assert result.json()['profile']['tone']['sign_off'] == PROFILE_FIELDS['tone']['sign_off']
    assert len(api(s, a, wa, suffix='/suggestions').json()['suggestions']) == len(PROPOSALS) - 2
    # What Kalmex itself writes into a fresh profile says so.
    other, ws = s.owner_with_workspace('Fictional Birch')
    with psycopg.connect(s.stack.dsn()) as conn:
        conn.execute('insert into public.kalmex_business_profile (user_id) values (%s) on conflict do nothing', (ws,))
        for words in (['Court diary'], ['Court notes']):
            conn.execute('select kalmex_private.profile_set_field(%s, %s, %s, %s)', (ws, 'tone.words_to_avoid', Jsonb(words), 'kalmex'))
    again = api(s, other, ws).json()['profile']
    assert again['sources']['tone.words_to_avoid']['source'] == 'kalmex'
    assert again['tone']['words_to_avoid'] == ['Court notes']
    clear = suggest(s, wa, 'customers.area', None)
    result = api(s, a, wa, 'POST', f'/suggestions/{clear}', json={'accept': True})
    assert result.json()['profile']['customers']['area'] is None
    assert result.json()['profile']['sources']['customers.area']['source'] == 'owner'


def test_roles_direct_and_api(app_stack, people):
    s = app_stack
    a, wa, _, _, admin, member, _ = people
    for person, style in ((a, 'formal'), (admin, 'warm')):
        with as_person(s, person, wa) as conn:
            conn.execute('select public.kalmex_profile_save(%s, %s)', (wa, Jsonb({'tone': {'style': style}})))
    item = suggest(s, wa, 'tone.style', 'calm')
    assert api(s, member, wa).json()['can_change'] is False
    assert api(s, member, wa, suffix='/suggestions').json()['suggestions'][0]['id'] == item
    assert api(s, member, wa, 'PUT', json={'tone': {'style': 'calm'}}).status_code == 403
    assert api(s, member, wa, 'POST', f'/suggestions/{item}', json={'accept': True}).status_code == 403
    assert api(s, None, wa).status_code == 401
    with as_person(s, member, wa) as conn:
        assert conn.execute('select tone from public.kalmex_business_profile').fetchone()[0] == {'style': 'warm'}
        assert str(conn.execute('select id from public.kalmex_profile_suggestions').fetchone()[0]) == item
    for sql, params in (
        ('update public.kalmex_business_profile set tone = %s', (Jsonb({'style': 'calm'}),)),
        ('select public.kalmex_profile_save(%s, %s)', (wa, Jsonb({'tone': {'style': 'calm'}}))),
        ('insert into public.kalmex_profile_suggestions (user_id, field, value, source_note) values (%s, %s, %s, %s)',
         (wa, 'tone.style', Jsonb('calm'), 'Fictional note')),
        ('select public.kalmex_profile_decide(%s, true)', (item,)),
    ):
        with pytest.raises(psycopg.errors.InsufficientPrivilege), as_person(s, member, wa) as conn:
            conn.execute(sql, params)


def test_other_workspace_cannot_read_change_or_decide(app_stack, people):
    s = app_stack
    a, wa, b, wb, _, _, other = people
    assert api(s, a, wa, 'PUT', json={'tone': {'style': 'warm'}}).status_code == 200
    item = suggest(s, wa, 'tone.style', 'calm')
    for person in (b, other):
        assert api(s, person, wa).status_code == 403
        assert api(s, person, wa, suffix='/suggestions').status_code == 403
        assert api(s, person, wa, 'PUT', json={'tone': {'style': 'calm'}}).status_code == 403
        assert api(s, person, wb).json()['profile']['tone'] == {}
        assert api(s, person, wb, suffix='/suggestions').json()['suggestions'] == []
        assert api(s, person, wa, 'POST', f'/suggestions/{item}', json={'accept': True}).status_code == 403
        assert api(s, person, wb, 'POST', f'/suggestions/{item}', json={'accept': True}).status_code in (403, 404)
        with as_person(s, person, wb) as conn:
            assert not conn.execute('select 1 from public.kalmex_business_profile where user_id = %s', (wa,)).fetchall()
            assert not conn.execute('select 1 from public.kalmex_profile_suggestions where user_id = %s', (wa,)).fetchall()
        for sql, params in (
            ('select public.kalmex_profile_save(%s, %s)', (wa, Jsonb({'tone': {'style': 'calm'}}))),
            ('insert into public.kalmex_profile_suggestions (user_id, field, value, source_note) values (%s, %s, %s, %s)',
             (wa, 'tone.style', Jsonb('calm'), 'Fictional note')),
            ('select public.kalmex_profile_decide(%s, true)', (item,)),
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege), as_person(s, person, wb) as conn:
                conn.execute(sql, params)
    assert api(s, a, wa).json()['profile']['tone']['style'] == 'warm'
    assert api(s, a, wa, suffix='/suggestions').json()['suggestions'][0]['id'] == item


def test_reader_sees_every_saved_price(app_stack, people):
    from services import business_profile, locale_format, workspace_settings
    from services.supabase_client import RequestAccess, request_access

    a, wa, _, _, _, _, _ = people
    data = json.loads((FIXTURES / 'padel.json').read_text(encoding='utf-8'))['profile']
    assert api(app_stack, a, wa, 'PUT', json=data).status_code == 200
    for price in range(107, 117):
        services = [{**data['services'][0], 'price': price}]
        result = api(app_stack, a, wa, 'PUT', json={'services': services})
        assert result.status_code == 200, result.text
        with request_access(RequestAccess(a.token, wa, PATH)):
            shown = locale_format.fmt_money(price, settings=workspace_settings.load(wa), compact=True)
            assert business_profile.read(wa, ['services']) == {'services': services}
            assert shown in business_profile.text_for(wa, ['services'])
            assert business_profile.missing(wa, ['tone.style']) == []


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
