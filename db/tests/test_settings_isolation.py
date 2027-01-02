"""Workspace settings, keys and personal preferences.

Against the real backend, PostgREST and a migration-built database (db/tests/appstack.py), with the
vault's master key of the throwaway stack:

1. isolation: from business B (its owner, with B's own token), read, list, use, overwrite and remove
   A's settings and keys, through the API (naming A, and inside B with A's names) and straight to the
   database (REST with and without naming a business, SQL as the signed-in role): 0 successes, A
   unchanged, and none of A's values (each carries A's marker, the keys are canaries) in any answer;
2. roles: a MEMBER of A cannot change A's settings, keys, spending cap, autonomy, model
   or automations, through the API (403 before the route runs) nor straight to the database
   (the row rules and the function guards refuse it); an ADMIN of A can change the settings;
3. what Kalmex keeps for one person (person_preferences): another member, the owner, B: none of them reads or changes it.

Every check is counted; the summary prints the counts. Pass: 0 successes for every attack.
"""
from __future__ import annotations

import json
import re
import uuid

import httpx
import psycopg
import pytest

pytestmark = pytest.mark.isolation
HTTP = httpx.Client(timeout=30)
RESULTS: dict[str, list[int]] = {}          # check group -> [attempts, held]


def held(group: str, ok: bool, problem: str = ''):
    row = RESULTS.setdefault(group, [0, 0])
    row[0] += 1
    row[1] += 1 if ok else 0
    assert ok, f'{group}: {problem}'


def rest(s, method, path, token, workspace=None, **kw):
    headers = {'apikey': s.stack.anon_key, 'Authorization': f'Bearer {token}', 'Prefer': 'return=representation',
               'Content-Type': 'application/json'}
    if workspace:
        headers['X-Kalmex-Workspace'] = workspace
    headers.update(kw.pop('headers', {}))
    return HTTP.request(method, f'{s.stack.url}/rest/v1/{path}', headers=headers, **kw)


def refused_or_empty(r) -> bool:
    if r.status_code >= 400:
        return True
    try:
        body = r.json()
    except ValueError:
        return not r.text.strip()
    return body in ([], None, '', {}) or body is False


def member_of(s, ws, role='member'):
    p = s.sign_up()
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)',
                  (ws, p.user_id, role))
    return p


@pytest.fixture(scope='module')
def world(app_stack):
    s = app_stack
    a, wa = s.owner_with_workspace('Settings A')
    b, wb = s.owner_with_workspace('Settings B')
    member, admin = member_of(s, wa, 'member'), member_of(s, wa, 'admin')
    marker = f'A-{uuid.uuid4().hex[:12]}'
    canary = f'kalmex-canary-{uuid.uuid4().hex}'
    # A's owner sets A up through the API, like the settings screen does
    r = s.call('PUT', '/workspace/settings', a.token, wa, json={
        'timezone': 'America/New_York', 'currency': 'USD', 'language': 'en', 'country': 'US',
        'business': {'legal_name': f'{marker} Legal', 'about': f'{marker} about'}})
    assert r.status_code == 200, r.text
    r = s.call('PUT', '/workspace/connections', a.token, wa, json={'values': {
        'TAVILY_API_KEY': canary, 'PERPLEXITY_API_KEY': f'{marker}-search-{uuid.uuid4().hex}',
        'GOOGLE_OAUTH_CLIENT_ID': f'{marker}-account', 'WEB_SEARCH_PROVIDER': f'{marker.lower()}-search',
        'GOOGLE_OAUTH_CLIENT_SECRET': f'{marker}-google-{uuid.uuid4().hex}'}})
    assert r.status_code == 200, r.text
    assert canary not in r.text
    assert_connection_catalogue(r.json())
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute('insert into public.person_preferences (person_id, layout) values (%s, %s) on conflict (person_id) do update '
                  'set layout = excluded.layout', (a.user_id, json.dumps({'deck': {'cols': 7}})))
    # B and its owner have their own
    r = s.call('PUT', '/workspace/settings', b.token, wb, json={'timezone': 'Europe/London', 'currency': 'GBP'})
    assert r.status_code == 200, r.text
    with psycopg.connect(s.stack.dsn()) as c:
        before = fingerprint(c, wa, a.user_id)
    return {'s': s, 'a': a, 'b': b, 'wa': wa, 'wb': wb, 'member': member, 'admin': admin, 'marker': marker,
            'canary': canary, 'before': before}


def fingerprint(c, ws, person) -> dict:
    out = {}
    for table, key in (('workspace_settings', 'user_id'), ('workspace_secrets', 'user_id')):
        out[table] = c.execute(f"select coalesce(md5(string_agg(x::text, '|' order by x::text)), 'empty') "
                               f"from public.{table} x where x.{key} = %s", (ws,)).fetchone()[0]
    out['person_preferences'] = c.execute(
        "select coalesce(md5(string_agg(x::text, '|' order by x::text)), 'empty') from public.person_preferences x "
        "where x.person_id = %s", (person,)).fetchone()[0]
    return out


def leaks(world, text: str) -> bool:
    return world['marker'] in text or world['canary'] in text or world['marker'].lower() in text


# ------------------------------------------------------------------ 1. isolation through the API

def assert_connection_catalogue(response):
    rows = {item['name']: item for item in response['connections']}
    assert all('label' not in row for row in rows.values())
    assert all(re.fullmatch(r'[a-z]+(?:_[a-z]+)*', row['group']) for row in rows.values())
    assert rows['TAVILY_API_KEY']['group'] == 'web_search'
    assert rows['GOOGLE_OAUTH_CLIENT_ID']['group'] == 'google'


def test_1_b_reaches_none_of_a_settings_or_keys_through_the_api(world):
    s, b, wa, wb = world['s'], world['b'], world['wa'], world['wb']
    attempts = [
        ('GET', '/workspace/settings', None), ('PUT', '/workspace/settings', {'timezone': 'UTC', 'currency': 'EUR'}),
        ('PUT', '/workspace/settings', {'preset': 'UTC'}), ('GET', '/workspace/connections', None),
        ('PUT', '/workspace/connections', {'values': {'TAVILY_API_KEY': 'b-took-over'}}),
        ('DELETE', '/workspace/connections/TAVILY_API_KEY', None),
        ('DELETE', '/workspace/connections/PERPLEXITY_API_KEY', None),
    ]
    for method, path, body in attempts:
        r = s.call(method, path, b.token, wa, json=body) if body is not None else s.call(method, path, b.token, wa)
        held('1 API: B naming business A', r.status_code == 403 and not leaks(world, r.text), f'{method} {path}: {r.status_code}')
    # inside B's own business, with A's names: B's own data only, never A's values
    for method, path, body in attempts:
        r = s.call(method, path, b.token, wb, json=body) if body is not None else s.call(method, path, b.token, wb)
        held('1 API: B in its own business, A\'s names', r.status_code < 500 and not leaks(world, r.text),
             f'{method} {path}: {r.status_code} {r.text[:80]}')
    # B's own settings are its own (Europe/London), never A's New York
    got = s.call('GET', '/workspace/settings', b.token, wb).json()['settings']
    held('1 API: B sees its own settings', got['timezone'] in ('Europe/London', 'UTC') and wa not in json.dumps(got))
    with psycopg.connect(s.stack.dsn()) as c:
        after = fingerprint(c, wa, world['a'].user_id)
    # B's PUTs inside B changed B, not A
    held('1 API: A unchanged', after == world['before'], f'{after} != {world["before"]}')


# ------------------------------------------------------------------ 1b. isolation straight to the database

def test_1b_b_reaches_none_of_a_settings_or_keys_in_the_database(world):
    s, b, wa, wb, a = world['s'], world['b'], world['wa'], world['wb'], world['a']
    for header in (None, wb, wa):
        tag = f'header {"A" if header == wa else "B" if header else "none"}'
        for path in ('workspace_settings?select=*', f'workspace_settings?select=*&user_id=eq.{wa}',
                     'workspace_secrets?select=name,hint,status,key_id,user_id', f'workspace_secrets?select=*&user_id=eq.{wa}',
                     f'workspace_secrets?select=ciphertext,nonce,lookup_hash&user_id=eq.{wa}',
                     'person_preferences?select=*', f'person_preferences?select=*&person_id=eq.{a.user_id}'):
            r = rest(s, 'GET', path, b.token, header)
            held('1 DB: B reads', not (r.status_code == 200 and (wa in r.text or a.user_id in r.text or leaks(world, r.text))),
                 f'{tag} {path}: {r.text[:100]}')
        writes = [
            ('POST', 'workspace_settings', {'user_id': wa, 'timezone': 'UTC'}),
            ('PATCH', f'workspace_settings?user_id=eq.{wa}', {'timezone': 'UTC', 'currency': 'EUR'}),
            ('PATCH', f'workspace_settings?user_id=eq.{wa}', {'country': 'GB'}),
            ('DELETE', f'workspace_settings?user_id=eq.{wa}', None),
            ('POST', 'workspace_secrets', {'user_id': wa, 'name': 'TAVILY_API_KEY', 'ciphertext': 'x', 'nonce': 'x', 'key_id': 'x'}),
            ('PATCH', f'workspace_secrets?user_id=eq.{wa}', {'ciphertext': 'x', 'status': 'ok'}),
            ('DELETE', f'workspace_secrets?user_id=eq.{wa}', None),
            ('POST', 'person_preferences', {'person_id': a.user_id, 'layout': {}}),
            ('PATCH', f'person_preferences?person_id=eq.{a.user_id}', {'layout': {}}),
            ('DELETE', f'person_preferences?person_id=eq.{a.user_id}', None),
        ]
        for method, path, body in writes:
            r = rest(s, method, path, b.token, header, content=json.dumps(body) if body is not None else None)
            ok = r.status_code >= 400 if method == 'POST' else refused_or_empty(r)
            held('1 DB: B writes', ok, f'{tag} {method} {path}: {r.status_code} {r.text[:100]}')
        # the server-only vault function: never callable with a person's token
        r = rest(s, 'POST', 'rpc/kalmex_vault_values', b.token, header, content=json.dumps({'p_user': wa, 'p_names': None}))
        held('1 DB: B calls the vault', r.status_code >= 400 and not leaks(world, r.text), f'{tag}: {r.status_code}')
        r = rest(s, 'POST', 'rpc/kalmex_vault_values', b.token, header, content=json.dumps({'p_user': wb, 'p_names': None}))
        held('1 DB: B calls the vault for B', r.status_code >= 400, f'{tag}: {r.status_code}')
    # SQL as the signed-in role with B's identity and live session
    with psycopg.connect(s.stack.dsn()) as c:
        for header in ({}, {'x-kalmex-workspace': wa}):
            with c.transaction():
                c.execute('set local role authenticated')
                c.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(b.claims),))
                c.execute("select set_config('request.headers', %s, true)", (json.dumps(header),))
                n = c.execute('select count(*) from public.workspace_settings where user_id = %s', (wa,)).fetchone()[0]
                held('1 SQL: B sees A settings', n == 0, str(n))
                n = c.execute('select count(*) from public.workspace_secrets where user_id = %s', (wa,)).fetchone()[0]
                held('1 SQL: B sees A keys', n == 0, str(n))
                n = c.execute('select count(*) from public.person_preferences where person_id = %s', (a.user_id,)).fetchone()[0]
                held('1 SQL: B sees A preferences', n == 0, str(n))
                n = c.execute('update public.workspace_settings set timezone = %s where user_id = %s', ('UTC', wa)).rowcount
                held('1 SQL: B changes A settings', n == 0, str(n))
            try:
                with c.transaction():
                    c.execute('set local role authenticated')
                    c.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(b.claims),))
                    c.execute('select ciphertext from public.workspace_secrets limit 1')
                held('1 SQL: the encrypted values are unreadable to the signed-in role', False, 'select ciphertext worked')
            except psycopg.Error:
                held('1 SQL: the encrypted values are unreadable to the signed-in role', True)
    with psycopg.connect(s.stack.dsn()) as c:
        held('1 DB: A unchanged', fingerprint(c, wa, a.user_id) == world['before'])


# ------------------------------------------------------------------ 2. roles

ADMIN_ROUTES = [
    ('PUT', '/workspace/settings', {'timezone': 'UTC'}),
    ('PUT', '/workspace/connections', {'values': {'TAVILY_API_KEY': 'member-wrote-this'}}),
    ('DELETE', '/workspace/connections/TAVILY_API_KEY', None),
    # the allowance, autonomy, personality, e-mail reply and guide settings have no routes; the
    # business's other settings an admin changes take their place
    ('PUT', '/usage/cap', {'cap_usd': 5}),
    # the router has no policy route; the business default of the one model
    # setting is an admin's setting in its place
    ('PUT', '/models/business/conversation', {'model': 'claude-sonnet-5-5'}),
    ('POST', '/agent/pause', {}),
    ('POST', '/connections/start', {'provider': 'google', 'label': 'Member', 'services': ['mail']}),
]


ROLE_REFUSALS = ('needs_role', 'role in this business')   # the gate's and the route's own answers


def test_2_a_member_cannot_change_settings_keys_or_allowances_through_the_api(world):
    s, m, wa = world['s'], world['member'], world['wa']
    from fastapi.testclient import TestClient
    from services.auth import ROLE_RULES

    # a route that lost its role check must be NAMED, so an error inside it is an answer, not a crash
    quiet = TestClient(s.main.app, raise_server_exceptions=False)
    for method, path, body in ADMIN_ROUTES:
        kw = {'json': body} if body is not None else {}
        r = quiet.request(method, path, headers=s.headers(m.token, wa), **kw)
        by_role = r.status_code == 403 and any(word in r.text for word in ROLE_REFUSALS)
        why = ('refused only by the database: the route has no role check' if r.status_code == 403
               else 'not refused')
        held('2 API: a member changes a setting (refused by a role check)', by_role,
             f'{method} {path}: {r.status_code} {why}: {r.text[:80]}')
    # every route listed as admin-only exists and refuses a member (generated from ROLE_RULES)
    from db.tools.route_inventory import inventory
    routes = {f"{e['method']} {e['path']}" for e in inventory(s.main.app)}
    missing = sorted(k for k in ROLE_RULES if k not in routes)
    held('2 API: every admin-only route exists', not missing, str(missing))
    for key in ROLE_RULES:
        method, path = key.split(' ', 1)
        concrete = path.replace('{job_id}', str(uuid.uuid4())).replace('{operation_id}', str(uuid.uuid4())) \
            .replace('{name}', 'TAVILY_API_KEY').replace('{routine_key}', 'morning_brief') \
            .replace('{agent_name}', 'ops').replace('{revision}', '1')
        r = s.call(method, concrete, m.token, wa, json={})
        held('2 API: every admin-only route refuses a member', r.status_code == 403 and 'needs_role' in r.text,
             f'{key}: {r.status_code} {r.text[:80]}')
    # the member still reads the settings (and is told it cannot change them)
    r = s.call('GET', '/workspace/settings', m.token, wa)
    held('2 API: a member reads the settings', r.status_code == 200 and r.json()['can_change'] is False, r.text[:80])
    r = s.call('GET', '/workspace/connections', m.token, wa)
    held('2 API: a member sees key names, never values',
         r.status_code == 200 and world['canary'] not in r.text and 'TAVILY_API_KEY' in r.text, r.text[:80])
    assert_connection_catalogue(r.json())
    # an admin changes them
    r = s.call('PUT', '/workspace/settings', world['admin'].token, wa, json={'week_start': 'sunday'})
    held('2 API: an admin changes the settings', r.status_code == 200, r.text[:80])


def test_2b_a_member_cannot_change_settings_in_the_database(world):
    s, m, wa = world['s'], world['member'], world['wa']
    for header in (wa, None):
        for method, path, body in [
                ('PATCH', f'workspace_settings?user_id=eq.{wa}', {'timezone': 'UTC'}),
                ('POST', 'workspace_secrets', {'user_id': wa, 'name': 'MEMBER_KEY', 'ciphertext': 'x', 'nonce': 'x', 'key_id': 'x'}),
                ('PATCH', f'workspace_secrets?user_id=eq.{wa}', {'status': 'needs_reentry'}),
                ('DELETE', f'workspace_secrets?user_id=eq.{wa}', None)]:
            r = rest(s, method, path, m.token, header, content=json.dumps(body) if body is not None else None)
            ok = r.status_code >= 400 if method == 'POST' else refused_or_empty(r)
            held('2 DB: a member writes a settings table', ok, f'{method} {path}: {r.status_code} {r.text[:100]}')


# ------------------------------------------------------------------ 3. what is kept for one person

def test_3_what_is_kept_for_a_person_belongs_to_them_only(world):
    s, a, m, b, wa = world['s'], world['a'], world['member'], world['b'], world['wa']
    path = f'person_preferences?person_id=eq.{a.user_id}'
    for person in (m, b, world['admin']):
        for header in (wa, None):
            r = rest(s, 'GET', path + '&select=*', person.token, header)
            held('3 nobody else reads it', r.status_code >= 400 or r.json() == [], r.text[:80])
            r = rest(s, 'PATCH', path, person.token, header, content=json.dumps({'layout': {}}))
            held('3 nobody else changes it', refused_or_empty(r), r.text[:80])
    # through the API each person has their own, the same in every business, and the other names stay
    for person, seen in ((m, {'welcome': {'seen': 1.0}}), (a, {'deck': {'cols': 7.0}})):
        r = s.call('GET', '/me/preferences', person.token, wa)
        held('3 the API reads the own row', r.status_code == 200 and r.json() == {'layout': {} if person is m else seen}, r.text[:80])
    for body in ({'layout': {'welcome': {'seen': 1}}}, {'language': 'en', 'sounds': {'off': True}, 'layout': {'deck': {'cols': 3}}}):
        r = s.call('PUT', '/me/preferences', m.token, json=body)
        held('3 the API changes the own row', r.status_code == 200, r.text[:80])
    held('3 the other names stay', r.json() == {'layout': {'welcome': {'seen': 1.0}, 'deck': {'cols': 3.0}}}, r.text[:80])
    held('3 a name that is none', s.call('PUT', '/me/preferences', m.token, json={'layout': {'1 x': {}}}).status_code == 422)
    with psycopg.connect(s.stack.dsn()) as c:
        held('3 unchanged', fingerprint(c, wa, a.user_id)['person_preferences'] == world['before']['person_preferences'])


def test_zz_summary():
    total = sum(v[0] for v in RESULTS.values())
    print('\n[settings isolation] ' + '\n[settings isolation] '.join(f'{k}: {v[1]} of {v[0]} held' for k, v in RESULTS.items()))
    print(f'[settings isolation] {total} checks, {sum(v[0] - v[1] for v in RESULTS.values())} successes of an attack')
    assert all(v[0] == v[1] for v in RESULTS.values())
