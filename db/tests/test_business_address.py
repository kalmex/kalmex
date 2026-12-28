"""The business's structured postal address (Settings > Business profile, 2 Nov 2026).

1. migration: a business saved with one address line (and a city) before 20261102120000 keeps it, as the
   street (and the city, and its country); a business without one gets no address; the old line stays;
2. round trip: through the real backend, PUT /workspace/settings with an address stores the fixed keys,
   writes the one-line copy into the business basics, reads back the same; gentle checks (city and country
   only once anything is filled in, no postal-code format, unknown keys refused); an empty address clears;
3. isolation and row rules: from business B (its owner) and as a MEMBER of A, read or change A's address
   through the API, PostgREST (naming A, naming B, naming none) and SQL as the signed-in role: 0 successes,
   A's address unchanged and its marker in no answer. An ADMIN of A may change it.
"""
from __future__ import annotations

import json
import re
import uuid

import httpx
import psycopg
import pytest

from db import migrate

HTTP = httpx.Client(timeout=30)
BEFORE = '20261029120100'            # the last migration before the structured address


def quiet(*_):
    pass


# ------------------------------------------------------------------ 1. migration of an old address

@pytest.mark.needs_source('supabase/migrations/20261023000300_workspace_function_guards.sql')
def test_1_an_old_single_line_address_becomes_the_street(new_db):
    _, dsn = new_db
    migrate.apply_release(dsn, shim=True, log=quiet, until=BEFORE)
    with psycopg.connect(dsn, autocommit=True) as c:
        old = c.execute("insert into public.workspaces(name) values ('Old Address') returning id").fetchone()[0]
        city_only = c.execute("insert into public.workspaces(name) values ('City Only') returning id").fetchone()[0]
        none = c.execute("insert into public.workspaces(name) values ('No Address') returning id").fetchone()[0]
        c.execute("insert into public.workspace_settings(user_id, country, business) values (%s, 'US', %s)",
                  (old, json.dumps({'address': '  12 Harbor Road, Suite 4  ', 'city': 'Boston', 'phone': '555'})))
        c.execute("insert into public.workspace_settings(user_id, business) values (%s, %s)", (city_only, json.dumps({'city': 'Haifa'})))
        c.execute("insert into public.workspace_settings(user_id, business) values (%s, %s)", (none, json.dumps({'phone': '1'})))
    migrate.apply_release(dsn, shim=True, log=quiet)
    with psycopg.connect(dsn) as c:
        get = lambda ws: c.execute('select address, business from public.workspace_settings where user_id = %s', (ws,)).fetchone()
        address, business = get(old)
        assert address == {'street': '12 Harbor Road, Suite 4', 'city': 'Boston', 'country': 'US'}
        assert business['address'] == '  12 Harbor Road, Suite 4  ', 'the old line stays where it was'
        assert get(city_only)[0] == {'city': 'Haifa'}
        assert get(none)[0] is None
    # a row an older release writes after the migration (one line, no address) is read the same way by the
    # backend: backend/tests/test_addresses.py, test_an_old_single_line_is_the_street


# ------------------------------------------------------------------ the stack for 2 and 3

def rest(s, method, path, token, workspace=None, body=None):
    headers = {'apikey': s.stack.anon_key, 'Authorization': f'Bearer {token}', 'Prefer': 'return=representation',
               'Content-Type': 'application/json'}
    if workspace:
        headers['X-Kalmex-Workspace'] = workspace
    return HTTP.request(method, f'{s.stack.url}/rest/v1/{path}', headers=headers,
                        content=json.dumps(body) if body is not None else None)


def member_of(s, ws, role):
    p = s.sign_up()
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)', (ws, p.user_id, role))
    return p


@pytest.fixture(scope='module')
def world(app_stack):
    s = app_stack
    a, wa = s.owner_with_workspace('Address A')
    b, wb = s.owner_with_workspace('Address B')
    member, admin = member_of(s, wa, 'member'), member_of(s, wa, 'admin')
    marker = f'A-{uuid.uuid4().hex[:12]}'
    address = {'street': f'{marker} 1 Main Street', 'unit': 'Apt 4', 'city': 'Springfield', 'region': 'IL',
               'postal_code': ' 62701 ', 'country': 'us'}
    r = s.call('PUT', '/workspace/settings', a.token, wa, json={'country': 'US', 'business': {'phone': '555 0100'}, 'address': address})
    assert r.status_code == 200, r.text
    r = s.call('PUT', '/workspace/settings', b.token, wb, json={'address': {'street': 'B Street 2', 'city': 'Leeds', 'country': 'GB'}})
    assert r.status_code == 200, r.text
    return {'s': s, 'a': a, 'b': b, 'wa': wa, 'wb': wb, 'member': member, 'admin': admin, 'marker': marker}


def stored(world):
    with psycopg.connect(world['s'].stack.dsn()) as c:
        return c.execute('select address, business from public.workspace_settings where user_id = %s', (world['wa'],)).fetchone()


# ------------------------------------------------------------------ 2. round trip

def test_2_the_address_round_trips_with_its_one_line_copy(world):
    s, a, wa, marker = world['s'], world['a'], world['wa'], world['marker']
    got = s.call('GET', '/workspace/settings', a.token, wa).json()['settings']
    assert got['address'] == {'street': f'{marker} 1 Main Street', 'unit': 'Apt 4', 'city': 'Springfield', 'region': 'IL',
                              'postal_code': '62701', 'country': 'US'}
    assert got['business']['address'] == f'{marker} 1 Main Street, Apt 4, Springfield, IL 62701, United States'
    assert got['business']['phone'] == '+15550100'          # stored with the country's code
    address, business = stored(world)
    assert address == got['address'] and business['address'] == got['business']['address']


def test_2b_gentle_checks_and_clearing(world):
    from services import addresses
    s, b, wb = world['s'], world['b'], world['wb']
    kept = s.call('GET', '/workspace/settings', b.token, wb).json()['settings']['address']
    put = lambda body: s.call('PUT', '/workspace/settings', b.token, wb, json=body)
    for bad, field in (({'street': 'x', 'country': 'GB'}, 'address.city'), ({'street': 'x', 'city': 'Leeds'}, 'address.country'),
                       ({'city': 'Leeds', 'country': 'GBR'}, 'address.country'), ({'city': 'L', 'country': 'GB', 'floor': '3'}, 'address.floor')):
        r = put({'address': bad})
        # a refusal is a code and no words (services/refusals.py); the field each one breaks is read from the checker
        assert (r.status_code, r.json()) == (422, {'code': 'settings_invalid', 'detail': 'settings_invalid'}), (bad, r.text[:200])
        with pytest.raises(addresses.AddressError, match=re.escape(field)):
            addresses.clean(bad)
        assert s.call('GET', '/workspace/settings', b.token, wb).json()['settings']['address'] == kept, 'nothing was saved'
    # no postal-code format: any trimmed value; a region a country does not use is dropped
    r = put({'address': {'city': 'Berlin', 'postal_code': '  ab-12 ', 'country': 'DE', 'region': 'Berlin'}})
    assert r.status_code == 200, r.text
    got = r.json()['settings']
    assert got['address'] == {'city': 'Berlin', 'postal_code': 'ab-12', 'country': 'DE'}
    assert got['business']['address'] == 'ab-12 Berlin, Germany'
    # an empty address clears the address and its line
    r = put({'address': {'street': ' ', 'city': '', 'country': ''}})
    assert r.status_code == 200, r.text
    got = r.json()['settings']
    assert got['address'] == {} and 'address' not in got['business']


# ------------------------------------------------------------------ 3. isolation and row rules

@pytest.mark.isolation
def test_3_b_and_a_member_reach_none_of_a_address(world):
    s, a, b, wa, wb, member, marker = world['s'], world['a'], world['b'], world['wa'], world['wb'], world['member'], world['marker']
    before = stored(world)
    counts = [0, 0]

    def held(ok, problem):
        counts[0] += 1
        counts[1] += 1 if ok else 0
        assert ok, problem

    evil = {'street': 'taken over', 'city': 'Nowhere', 'country': 'US'}
    # the API: B naming A, B inside B, a member of A
    for who, ws, expect in ((b, wa, 403), (member, wa, 403)):
        r = s.call('PUT', '/workspace/settings', who.token, ws, json={'address': evil})
        held(r.status_code == expect, f'PUT as {who.user_id[:6]}: {r.status_code}')
    r = s.call('GET', '/workspace/settings', b.token, wa)
    held(r.status_code == 403 and marker not in r.text, f'B GET naming A: {r.status_code}')
    r = s.call('GET', '/workspace/settings', b.token, wb)
    held(r.status_code == 200 and marker not in r.text, 'B GET in B shows no A address')
    # PostgREST: read and change the column, with every header
    for who in (b, member):
        for header in (None, wa, wb):
            r = rest(s, 'GET', f'workspace_settings?select=address&user_id=eq.{wa}', who.token, header)
            if who is b:
                held(not (r.status_code == 200 and marker in r.text), f'B reads A address ({header}): {r.text[:80]}')
            r = rest(s, 'PATCH', f'workspace_settings?user_id=eq.{wa}', who.token, header, {'address': evil})
            held(r.status_code >= 400 or r.json() in ([], None), f'PATCH address ({header}): {r.status_code} {r.text[:80]}')
            r = rest(s, 'POST', 'workspace_settings?on_conflict=user_id', who.token, header, {'user_id': wa, 'address': evil})
            held(r.status_code >= 400, f'upsert address ({header}): {r.status_code}')
    # SQL as the signed-in role
    with psycopg.connect(s.stack.dsn()) as c:
        for who in (b, member):
            for header in ({}, {'x-kalmex-workspace': wa}):
                with c.transaction():
                    c.execute('set local role authenticated')
                    c.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(who.claims),))
                    c.execute("select set_config('request.headers', %s, true)", (json.dumps(header),))
                    n = c.execute("update public.workspace_settings set address = '{\"city\": \"x\"}' where user_id = %s", (wa,)).rowcount
                    held(n == 0, f'SQL update: {n}')
                    if who is b:
                        rows = c.execute('select address from public.workspace_settings where user_id = %s', (wa,)).fetchall()
                        held(rows == [], f'SQL read: {rows}')
    held(stored(world) == before, 'A unchanged')
    print(f'\naddress isolation: {counts[0]} attacks, {counts[1]} held, {counts[0] - counts[1]} succeeded')


@pytest.mark.isolation
def test_3b_an_admin_of_a_may_change_it(world):
    s, admin, wa = world['s'], world['admin'], world['wa']
    r = s.call('PUT', '/workspace/settings', admin.token, wa, json={'address': {'street': '5 Elm', 'city': 'Toronto', 'region': 'ON',
                                                                               'postal_code': 'M5V 2T6', 'country': 'CA'}})
    assert r.status_code == 200, r.text
    assert r.json()['settings']['business']['address'] == '5 Elm, Toronto, ON M5V 2T6, Canada'
