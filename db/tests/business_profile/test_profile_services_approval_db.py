"""S18.297: the list of what the business sells is written only on the approval of an owner or an admin.

Why it failed (the class): a suggestion of Kalmex was applied on its own whenever the owner had not set the field himself;
for "services" (names and prices) that writes what the business sells without anyone approving it.
The general feature: a field that holds prices is written by a person's approval only, in the one function that writes it.
"""
import psycopg
import pytest
from psycopg.types.json import Jsonb

from db.tests.business_profile.test_business_profile_isolation import PATH, api, as_person, people, suggest  # noqa: F401

pytestmark = pytest.mark.isolation

SERVICES = [{'name': 'Coaching hour', 'price': 100}]
NEW = [{'name': 'Court booking', 'price': 55}]


def services_of(s, person, wa):
    return api(s, person, wa).json()['profile']['services']


def test_a_suggestion_for_the_list_never_writes_it_for_the_owner_or_an_admin(app_stack, people):
    s = app_stack
    a, wa, _, _, admin, _, _ = people
    assert services_of(s, a, wa) == []
    for who in (a, admin):
        got = suggest(s, who, wa, 'services', SERVICES)
        assert got['status'] == 'open' and got['id'], got
    assert services_of(s, a, wa) == [], 'nothing was written without an approval'
    assert len(api(s, a, wa, suffix='/suggestions').json()['suggestions']) == 2


def test_an_owner_or_an_admin_approves_and_a_member_cannot(app_stack, people):
    s = app_stack
    a, wa, _, _, admin, member, _ = people
    first = suggest(s, a, wa, 'services', SERVICES)['id']
    second = suggest(s, admin, wa, 'services', NEW)['id']
    assert api(s, member, wa, 'POST', f'/suggestions/{first}', json={'accept': True}).status_code == 403
    with pytest.raises(psycopg.errors.InsufficientPrivilege), as_person(s, member, wa) as conn:
        conn.execute('select public.kalmex_profile_decide(%s, true)', (first,))
    with pytest.raises(psycopg.errors.InsufficientPrivilege), as_person(s, member, wa) as conn:
        conn.execute('select public.kalmex_profile_suggest(%s, %s, %s, %s)', (wa, 'services', Jsonb(SERVICES), 'note'))
    assert services_of(s, a, wa) == []
    done = api(s, admin, wa, 'POST', f'/suggestions/{first}', json={'accept': True})
    assert done.status_code == 200 and done.json()['profile']['services'] == SERVICES
    assert done.json()['profile']['sources']['services']['source'] == 'owner'
    done = api(s, a, wa, 'POST', f'/suggestions/{second}', json={'accept': True})
    assert done.json()['profile']['services'] == NEW


def test_the_writing_function_itself_refuses_any_other_source(app_stack, people):
    a, wa, *_ = people
    with psycopg.connect(app_stack.stack.dsn()) as conn:
        conn.execute('insert into public.kalmex_business_profile (user_id) values (%s) on conflict do nothing', (wa,))
        for source in ('kalmex', 'system', None):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute('select kalmex_private.profile_set_field(%s, %s, %s, %s)', (wa, 'services', Jsonb(SERVICES), source))
            conn.rollback()
        conn.execute('insert into public.kalmex_business_profile (user_id) values (%s) on conflict do nothing', (wa,))
        conn.execute('select kalmex_private.profile_set_field(%s, %s, %s, %s)', (wa, 'goals', Jsonb([{'goal': 'Grow'}]), 'kalmex'))
        conn.rollback()


def test_every_other_field_is_still_applied_when_the_owner_set_none(app_stack, people):
    s = app_stack
    a, wa, _, _, admin, _, _ = people
    assert suggest(s, admin, wa, 'tools.other_names', ['Court diary'])['status'] == 'applied'
    assert api(s, a, wa).json()['profile']['sources']['tools.other_names']['source'] == 'kalmex'
