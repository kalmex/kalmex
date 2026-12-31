"""The list of what the business sells is written only on the approval of an owner or an admin.

A field that holds prices is written by a person's approval only, in the one function that writes it.
"""
import psycopg
import pytest
from psycopg.types.json import Jsonb

from db.tests.business_profile.test_business_profile_isolation import api, as_person, people  # noqa: F401

pytestmark = pytest.mark.isolation

SERVICES = [{'name': 'Coaching hour', 'price': 100}]
NEW = [{'name': 'Court booking', 'price': 55}]


def services_of(s, person, wa):
    return api(s, person, wa).json()['profile']['services']


def waiting(s, wa, value) -> str:
    """A suggestion of Kalmex for the list that waits for a decision, as its row holds it."""
    with psycopg.connect(s.stack.dsn()) as conn:
        return str(conn.execute("insert into public.kalmex_profile_suggestions (user_id, field, value, source_note) "
                                "values (%s, 'services', %s, 'note') returning id", (wa, Jsonb(value))).fetchone()[0])


def test_an_owner_or_an_admin_approves_and_a_member_cannot(app_stack, people):
    s = app_stack
    a, wa, _, _, admin, member, _ = people
    first, second = waiting(s, wa, SERVICES), waiting(s, wa, NEW)
    assert {x['id'] for x in api(s, a, wa, suffix='/suggestions').json()['suggestions']} == {first, second}
    assert api(s, member, wa, 'POST', f'/suggestions/{first}', json={'accept': True}).status_code == 403
    with pytest.raises(psycopg.errors.InsufficientPrivilege), as_person(s, member, wa) as conn:
        conn.execute('select public.kalmex_profile_decide(%s, true)', (first,))
    assert services_of(s, a, wa) == [], 'nothing was written without an approval'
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
