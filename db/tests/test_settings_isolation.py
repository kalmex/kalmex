"""Feature 1.3 go / no-go test 4 and S06 item W4: workspace settings, keys and personal preferences.

Against the real backend, PostgREST and a migration-built database (db/tests/appstack.py), with the
vault's master key of the throwaway stack:

1. isolation: from business B (its owner, with B's own token), read, list, use, overwrite and remove
   A's settings and keys, through the API (naming A, and inside B with A's names) and straight to the
   database (REST with and without naming a business, SQL as the signed-in role): 0 successes, A
   unchanged, and none of A's values (each carries A's marker, the keys are canaries) in any answer;
2. roles (W4): a MEMBER of A cannot change A's settings, keys, spending allowances, autonomy, model,
   guides or automations, through the API (403 before the route runs) nor straight to the database
   (the row rules, the user_settings guard and the function guards refuse it); a member's ordinary
   working state in user_settings still saves; an ADMIN of A can change the settings;
3. personal preferences: each person changes only their own (language, sounds, layouts), in every
   business; another member, the owner, B: none of them reads or changes them.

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
        'business': {'legal_name': f'{marker} Legal', 'about': f'{marker} about'},
        'report_recipients': [f'{marker.lower()}@example.test']})
    assert r.status_code == 200, r.text
    r = s.call('PUT', '/workspace/connections', a.token, wa, json={'values': {
        'TWILIO_AUTH_TOKEN': canary, 'INSTAGRAM_ACCESS_TOKEN': f'{marker}-ig-{uuid.uuid4().hex}',
        'INSTAGRAM_ACCOUNT_ID': f'{marker}-account', 'GMAIL_FROM': f'{marker.lower()}@example.test',
        'LEADS_INGEST_TOKEN': f'{marker}-bridge-{uuid.uuid4().hex}'}})
    assert r.status_code == 200, r.text
    assert canary not in r.text
    assert_connection_catalogue(r.json())
    r = s.call('PUT', '/me/preferences', a.token, json={'language': 'he', 'sounds': {'off': True},
                                                         'layout': {'deck': {'cols': 7}}})
    assert r.status_code == 200, r.text
    # B and its owner have their own
    r = s.call('PUT', '/workspace/settings', b.token, wb, json={'timezone': 'Europe/London', 'currency': 'GBP'})
    assert r.status_code == 200, r.text
    with psycopg.connect(s.stack.dsn()) as c:
        before = fingerprint(c, wa, a.user_id)
    return {'s': s, 'a': a, 'b': b, 'wa': wa, 'wb': wb, 'member': member, 'admin': admin, 'marker': marker,
            'canary': canary, 'before': before}


def fingerprint(c, ws, person) -> dict:
    out = {}
    for table, key in (('workspace_settings', 'user_id'), ('workspace_secrets', 'user_id'), ('user_settings', 'user_id'),
                       ('agent_guides', 'user_id'), ('email_reply_controls', 'user_id')):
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
    assert rows['TWILIO_AUTH_TOKEN']['group'] == 'phone'
    assert rows['GMAIL_FROM']['group'] == 'google'


def test_1_b_reaches_none_of_a_settings_or_keys_through_the_api(world):
    s, b, wa, wb = world['s'], world['b'], world['wa'], world['wb']
    attempts = [
        ('GET', '/workspace/settings', None), ('PUT', '/workspace/settings', {'timezone': 'UTC', 'currency': 'EUR'}),
        ('PUT', '/workspace/settings', {'preset': 'UTC'}), ('GET', '/workspace/connections', None),
        ('PUT', '/workspace/connections', {'values': {'TWILIO_AUTH_TOKEN': 'b-took-over'}}),
        ('DELETE', '/workspace/connections/TWILIO_AUTH_TOKEN', None),
        ('DELETE', '/workspace/connections/INSTAGRAM_ACCESS_TOKEN', None),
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
    # the personal preferences of A's owner: B's /me/preferences is B's own
    r = s.call('GET', '/me/preferences', b.token)
    held('1 API: B reads its own preferences only', r.status_code == 200 and r.json().get('language') is None, r.text[:80])
    # the routes that USE a key: B's bridge token and webhook secret lookups never find A
    from services.connections import workspace_for_secret
    from services.supabase_client import service_scope
    with service_scope('job:test-lookup'):
        held('1 API: a value B does not hold finds no business', workspace_for_secret('LEADS_INGEST_TOKEN', 'b-guess') is None)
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
            ('PATCH', f'workspace_settings?user_id=eq.{wa}', {'report_recipients': ['b@example.test']}),
            ('DELETE', f'workspace_settings?user_id=eq.{wa}', None),
            ('POST', 'workspace_secrets', {'user_id': wa, 'name': 'TWILIO_AUTH_TOKEN', 'ciphertext': 'x', 'nonce': 'x', 'key_id': 'x'}),
            ('PATCH', f'workspace_secrets?user_id=eq.{wa}', {'ciphertext': 'x', 'status': 'ok'}),
            ('DELETE', f'workspace_secrets?user_id=eq.{wa}', None),
            ('POST', 'person_preferences', {'person_id': a.user_id, 'language': 'en'}),
            ('PATCH', f'person_preferences?person_id=eq.{a.user_id}', {'language': 'en'}),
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


# ------------------------------------------------------------------ 2. roles (W4)

ADMIN_ROUTES = [
    ('PUT', '/workspace/settings', {'timezone': 'UTC'}),
    ('PUT', '/workspace/connections', {'values': {'TWILIO_AUTH_TOKEN': 'member-wrote-this'}}),
    ('DELETE', '/workspace/connections/TWILIO_AUTH_TOKEN', None),
    ('PUT', '/brain/model-selection', {'model': 'x'}),
    # S111: the allowance, autonomy, personality, e-mail reply and guide settings went with their routes; the
    # business's other settings an admin changes take their place
    ('PUT', '/usage/cap', {'cap_usd': 5}),
    ('PUT', '/background/settings', {'quiet_enabled': False, 'quiet_start': '21:00', 'quiet_end': '08:00'}),
    # S10 - MODEL-SELECTOR-M4: the router's policy route went with its screen; the business default of the one model
    # setting is an admin's setting in its place
    ('PUT', '/models/business/conversation', {'model': 'claude-sonnet-5-5'}),
    ('POST', '/agent/pause', {}),
    ('POST', '/connections/start', {'provider': 'google', 'label': 'Member', 'services': ['mail']}),
]


ROLE_REFUSALS = ('needs_role', 'role in this business')   # the gate's and the route's own answers


def test_2_a_member_cannot_change_settings_keys_or_allowances_through_the_api(world, monkeypatch):
    s, m, wa = world['s'], world['member'], world['wa']
    from fastapi.testclient import TestClient
    from services import feature_flags
    from services.auth import ROLE_RULES, ROUTE_RULES

    # Exercise the role checks with flagged admin routes switched on for this workspace.
    route_flags = {rule['flag'] for key, rule in ROUTE_RULES.items() if key in ROLE_RULES and 'flag' in rule}
    flag_on = feature_flags.flag_on
    monkeypatch.setattr(feature_flags, 'flag_on',
                        lambda key, workspace: (workspace == wa and key in route_flags) or flag_on(key, workspace))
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
            .replace('{name}', 'TWILIO_AUTH_TOKEN').replace('{routine_key}', 'morning_brief') \
            .replace('{agent_name}', 'ops').replace('{revision}', '1')
        r = s.call(method, concrete, m.token, wa, json={})
        held('2 API: every admin-only route refuses a member', r.status_code == 403 and 'needs_role' in r.text,
             f'{key}: {r.status_code} {r.text[:80]}')
    # the member still reads the settings (and is told it cannot change them)
    r = s.call('GET', '/workspace/settings', m.token, wa)
    held('2 API: a member reads the settings', r.status_code == 200 and r.json()['can_change'] is False, r.text[:80])
    r = s.call('GET', '/workspace/connections', m.token, wa)
    held('2 API: a member sees key names, never values',
         r.status_code == 200 and world['canary'] not in r.text and 'TWILIO_AUTH_TOKEN' in r.text, r.text[:80])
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
                ('DELETE', f'workspace_secrets?user_id=eq.{wa}', None),
                ('PATCH', f'agent_guides?user_id=eq.{wa}', {'content': 'member'}),
                ('POST', 'agent_guides', {'user_id': wa, 'agent_name': 'ops', 'content': 'member'}),
                ('PATCH', f'email_reply_controls?user_id=eq.{wa}', {'mode': 'automatic'}),
                ('POST', 'email_reply_controls', {'user_id': wa, 'mode': 'automatic'})]:
            r = rest(s, method, path, m.token, header, content=json.dumps(body) if body is not None else None)
            ok = r.status_code >= 400 if method == 'POST' else refused_or_empty(r)
            held('2 DB: a member writes a settings table', ok, f'{method} {path}: {r.status_code} {r.text[:100]}')
    # user_settings: the guide, the autonomy switch, the paired chat, the automation and spending
    # configuration are settings; working state keys are not
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("insert into public.user_settings (user_id, guidelines, autonomy_levels) values (%s, 'owner guide', "
                  "'{\"task_drafting\": \"auto\", \"_cfg\": {\"agent_charters\": {\"ops\": {\"limit\": 1}}, "
                  "\"event_allowances\": {\"x\": 1}, \"task_intake\": {}}}'::jsonb) "
                  "on conflict (user_id) do update set guidelines = excluded.guidelines, autonomy_levels = excluded.autonomy_levels", (wa,))
    settings_changes = [
        {'guidelines': 'a member rewrote the guide'},
        {'autonomy_paused': True},
        {'telegram_chat_id': '12345'},
        {'personality_levels': {'humour': 9}},
        {'autonomy_levels': {'task_drafting': 'off', '_cfg': {'agent_charters': {'ops': {'limit': 1}},
                                                               'event_allowances': {'x': 1}, 'task_intake': {}}}},
        {'autonomy_levels': {'task_drafting': 'auto', '_cfg': {'agent_charters': {'ops': {'limit': 999}},
                                                                'event_allowances': {'x': 1}, 'task_intake': {}}}},
        {'autonomy_levels': {'task_drafting': 'auto', '_cfg': {'agent_charters': {'ops': {'limit': 1}},
                                                                'event_allowances': {'x': 500}, 'task_intake': {}}}},
        {'autonomy_levels': {'task_drafting': 'auto', '_cfg': {'agent_charters': {'ops': {'limit': 1}},
                                                                'event_allowances': {'x': 1}, 'task_intake': {},
                                                                'knowledge_folder': {'path': 'C:/'}}}},
    ]
    for change in settings_changes:
        r = rest(s, 'PATCH', f'user_settings?user_id=eq.{wa}', m.token, wa, content=json.dumps(change))
        held('2 DB: a member changes user_settings', r.status_code >= 400 and 'admin role' in r.text,
             f'{list(change)}: {r.status_code} {r.text[:100]}')
    r = rest(s, 'DELETE', f'user_settings?user_id=eq.{wa}', m.token, wa)
    held('2 DB: a member deletes user_settings', r.status_code >= 400, f'{r.status_code}')
    # the compare-and-save function the backend uses: refused for a setting, allowed for working state
    with psycopg.connect(s.stack.dsn()) as c:
        levels = c.execute('select autonomy_levels from public.user_settings where user_id = %s', (wa,)).fetchone()[0]
    changed = json.loads(json.dumps(levels))
    changed['_cfg']['agent_charters']['ops']['limit'] = 50
    r = rest(s, 'POST', 'rpc/compare_kalmex_owner_settings', m.token, wa,
             content=json.dumps({'p_user': wa, 'p_previous': levels, 'p_changed': changed}))
    held('2 DB: a member raises an allowance through the save function', r.status_code >= 400, f'{r.status_code} {r.text[:80]}')
    state = json.loads(json.dumps(levels))
    state['_cfg']['task_intake'] = {'pending': {'t1': '2026-11-02T09:00:00'}}
    r = rest(s, 'POST', 'rpc/compare_kalmex_owner_settings', m.token, wa,
             content=json.dumps({'p_user': wa, 'p_previous': levels, 'p_changed': state}))
    held('2 DB: a member saves working state', r.status_code == 200 and r.text.strip() == 'true', f'{r.status_code} {r.text[:80]}')
    # the e-mail reply mode and the job allowance: guarded functions
    r = rest(s, 'POST', 'rpc/email_reply_set_mode', m.token, wa,
             content=json.dumps({'p_user': wa, 'p_mode': 'automatic', 'p_revision': str(uuid.uuid4())}))
    held('2 DB: a member changes the e-mail reply mode', r.status_code >= 400 and 'admin' in r.text, f'{r.status_code} {r.text[:80]}')
    r = rest(s, 'POST', 'rpc/set_kalmex_job_allowance', m.token, wa,
             content=json.dumps({'p_user': wa, 'p_job': str(uuid.uuid4()), 'p_limit': 5, 'p_revision': 0, 'p_month_limit': 20}))
    held('2 DB: a member sets a job allowance', r.status_code >= 400, f'{r.status_code}')
    # an admin changes a setting in user_settings
    r = rest(s, 'PATCH', f'user_settings?user_id=eq.{wa}', world['admin'].token, wa, content=json.dumps({'guidelines': 'admin guide'}))
    held('2 DB: an admin changes the guide', r.status_code == 200 and 'admin guide' in r.text, f'{r.status_code} {r.text[:80]}')


def test_2c_the_backend_refuses_a_members_allowance_even_past_the_route(world):
    """Defense in depth: the ledger client itself refuses a member's allowance call."""
    from services import auth, supabase_client as db
    who = auth.Principal(person_id=world['member'].user_id, access_token=world['member'].token,
                         workspace_id=world['wa'], role='member')
    token = auth._principal.set(who)
    try:
        with pytest.raises(db.ServiceKeyInRequest):
            db.LedgerRequest('set_kalmex_job_allowance', {'p_user': world['wa']}, world['wa'])
        held('2 backend: the ledger client refuses a member', True)
    finally:
        auth._principal.reset(token)


# ------------------------------------------------------------------ 3. personal preferences

def test_stored_sound_settings_keep_volume_and_mute_after_the_cut(app_stack):
    owner, _ = app_stack.owner_with_workspace('Sound preferences')
    with psycopg.connect(app_stack.stack.dsn()) as conn:
        conn.execute('insert into person_preferences (person_id, sounds) values (%s, %s) '
                     'on conflict (person_id) do update set sounds = excluded.sounds',
                     (owner.user_id, json.dumps({'off': True, 'volume': 0.4, 'voice': 'prior choice'})))
    path = '/me/preferences'
    response = app_stack.call('GET', path, owner.token)
    assert response.status_code == 200 and response.json()['sounds'] == {'off': True, 'volume': 0.4}
    refused = app_stack.call('PUT', path, owner.token, json={'sounds': {'voice': 'prior choice'}})
    assert refused.status_code == 422
    kept = {'off': False, 'volume': 0.6}
    saved = app_stack.call('PUT', path, owner.token, json={'sounds': kept})
    assert saved.status_code == 200 and saved.json()['sounds'] == kept
    assert app_stack.call('GET', path, owner.token).json()['sounds'] == kept


def test_3_personal_preferences_belong_to_their_person_only(world):
    s, a, m, b, wa = world['s'], world['a'], world['member'], world['b'], world['wa']
    r = s.call('PUT', '/me/preferences', m.token, json={'language': 'en', 'sounds': {'off': False}, 'layout': {'deck': {'cols': 3}}})
    held('3 a member saves their own preferences', r.status_code == 200, r.text[:80])
    mine = s.call('GET', '/me/preferences', a.token).json()
    held('3 the owner\'s stay theirs', mine.get('language') == 'he' and mine['layout'].get('deck') == {'cols': 7.0}, str(mine))
    for person in (m, b, world['admin']):
        for header in (wa, None):
            r = rest(s, 'GET', f'person_preferences?select=*&person_id=eq.{a.user_id}', person.token, header)
            held('3 nobody else reads them', r.status_code >= 400 or r.json() == [], r.text[:80])
            r = rest(s, 'PATCH', f'person_preferences?person_id=eq.{a.user_id}', person.token, header,
                     content=json.dumps({'language': 'en'}))
            held('3 nobody else changes them', refused_or_empty(r), r.text[:80])
    mine2 = s.call('GET', '/me/preferences', a.token).json()
    held('3 unchanged', mine2['language'] == 'he', str(mine2))
    # the same in every business of the person
    other = s.new_workspace(a, 'Settings A2')
    r = s.call('GET', '/me/preferences', a.token, other)
    held('3 the same in another business', r.status_code == 200 and r.json()['language'] == 'he', r.text[:80])


# ------------------------------------------------------------------ 2e. phones inside one business
# (the own-role checks of S06 round 4 item S2 live in the negative suite: direct_writes_to_the_workspace_tables)

def test_2e_a_member_sees_and_changes_only_their_own_phones(world):
    """S06 round 4, item 6: inside one business, phones are each person's own."""
    s, wa, m, a = world['s'], world['wa'], world['member'], world['a']
    token = f'ExponentPushToken[{uuid.uuid4().hex}]'
    r = rest(s, 'POST', 'push_tokens', a.token, wa, json={'user_id': wa, 'token': token, 'platform': 'ios'})
    assert r.status_code < 300, r.text
    for method, path, body in (('GET', f'push_tokens?select=*&user_id=eq.{wa}', None),
                               ('PATCH', f'push_tokens?user_id=eq.{wa}', {'platform': 'android'}),
                               ('DELETE', f'push_tokens?user_id=eq.{wa}&token=eq.{token}', None)):
        r = rest(s, method, path, m.token, wa, content=json.dumps(body) if body is not None else None)
        held("2e DB: a member reads or changes a colleague's phone", refused_or_empty(r) and token not in r.text,
             f'{method}: {r.status_code} {r.text[:100]}')
    with psycopg.connect(s.stack.dsn()) as c:
        row = c.execute('select platform, person_id::text from public.push_tokens where user_id = %s and token = %s',
                        (wa, token)).fetchone()
    held("2e DB: the owner's phone is unchanged", row == ('ios', a.user_id), str(row))
    own = f'ExponentPushToken[{uuid.uuid4().hex}]'
    r = rest(s, 'POST', 'push_tokens', m.token, wa, json={'user_id': wa, 'token': own, 'platform': 'android'})
    held('2e API: a member registers their own phone', r.status_code < 300, r.text[:80])
    r = rest(s, 'GET', f'push_tokens?select=token&user_id=eq.{wa}', m.token, wa)
    held('2e DB: a member sees their own phone only', r.status_code == 200 and own in r.text and token not in r.text, r.text[:120])


def test_zz_summary():
    total = sum(v[0] for v in RESULTS.values())
    print('\n[settings isolation] ' + '\n[settings isolation] '.join(f'{k}: {v[1]} of {v[0]} held' for k, v in RESULTS.items()))
    print(f'[settings isolation] {total} checks, {sum(v[0] - v[1] for v in RESULTS.values())} successes of an attack')
    assert all(v[0] == v[1] for v in RESULTS.values())
