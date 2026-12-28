"""S18.323 CONNECTIONS-PRIVATE: the database itself hides connected accounts from people who may not see them.

A real database, PostgREST (the REST address a person's own token reaches), the real routes and the Google stand-in.
The rule of the product (services/connectors/store.visible): an owner reads every account of the business; an admin
the accounts they connected themselves; no other person reads one. The REST read of kalmex_connections (and of the
vault rows of an account) must give exactly the product's answer, for an owner, an admin, a second admin, a member, a
person of two businesses, a demoted owner, a removed person, a creator who left, an unknown person and anon.

The hard cases: an id made by hand, filters on hidden columns, an embedded select, a count, an error text; the sign-in
of an admin with an account somebody else connected (refused, nothing of that row changes); the health job, the system
check and the Google sign-in return keep working. Nothing here uses a real model."""
from __future__ import annotations

import json
import re
import uuid
from pathlib import Path

import httpx
import psycopg
import pytest

from db.tests import connections_helpers as h
from db.tests.appstack import HTTP
from db.tests.test_connections import closed_network, google, new_business  # noqa: F401 - fixtures

ROOT = Path(__file__).resolve().parents[2]
PLANTED_ERROR = 'PLANTED-ERROR-TEXT-5531'
TAKEN = 'This account is already connected by someone else in the business.'
TABLES = {'kalmex_connections': 'select=id,user_id,label,account_id,account_name,scopes,status_detail,created_by',
          'workspace_secrets': 'select=id,user_id,name,hint,status'}


def sql(s, query, *args):
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        cur = c.execute(query, args)
        return cur.fetchall() if cur.description else None


def role(s, ws, person, value):
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        if value is None:
            c.execute('delete from public.workspace_members where workspace_id = %s and user_id = %s', (ws, person.user_id))
        else:
            c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s,%s,%s) '
                      'on conflict (workspace_id, user_id) do update set role = excluded.role', (ws, person.user_id, value))


def rest(s, person, path, ws=None, *, count=False, method='GET', anon=False):
    """A request to the database's REST address with this person's own token (the way the backend reads for them)."""
    headers = {'apikey': s.stack.anon_key}
    if person is not None and not anon:
        headers['Authorization'] = f'Bearer {person.token}'
    if ws:
        headers['X-Kalmex-Workspace'] = ws
    if count:
        headers['Prefer'] = 'count=exact'
    return HTTP.request(method, f'{s.stack.url}/rest/v1/{path}', headers=headers)


def rows(r):
    return r.json() if r.status_code == 200 and isinstance(r.json(), list) else []


def window_ids(s, person, ws):
    """What the product's own window says this person sees (the ids of its accounts)."""
    r = s.call('GET', '/connections', person.token, ws)
    return {c['id'] for c in r.json().get('connections', [])} if r.status_code == 200 else set()


def fingerprint(s, connection_id):
    """Everything of one account a sign-in could change: its row and its sealed tokens."""
    row = sql(s, 'select token_version, status, status_reason, account_name, label, scopes, services, created_by, '
                 'updated_at, checked_at from public.kalmex_connections where id = %s', connection_id)
    vault = sql(s, "select string_agg(name || ':' || md5(ciphertext || nonce) || ':' || updated_at::text, '|' order by name) "
                   "from public.workspace_secrets where name like %s", f'conn:{connection_id}:%')
    return row, vault


@pytest.fixture(scope='module')
def world(app_stack, google):
    s = app_stack
    owner, ws = new_business(s, google, 'Private A')
    admin, admin2, member, two = s.sign_up(), s.sign_up(), s.sign_up(), s.sign_up()
    ws_two = s.new_workspace(two, 'Private B')                      # `two` owns B and is a member of A
    h.enable(s, ws_two)
    for person, value in ((admin, 'admin'), (admin2, 'admin'), (member, 'member'), (two, 'member')):
        role(s, ws, person, value)
    emails = {n: f'{n}-{uuid.uuid4().hex[:6]}@example.test' for n in ('main', 'old', 'adm', 'adm2', 'two')}
    for email in emails.values():
        h.account(google, email)
    ids = {}
    for name, who, where, services in (('main', owner, ws, ['mail', 'calendar']), ('old', owner, ws, ['mail']),
                                       ('adm', admin, ws, ['mail']), ('adm2', admin2, ws, ['mail']),
                                       ('two', two, ws_two, ['mail'])):
        done, _ = h.connect(s, who, where, google, name.title(), services, emails[name])
        assert done.status_code == 200, done.text
        ids[name] = done.json()['connection']['id']
    sql(s, "update public.kalmex_connections set status='needs_reconnect', status_reason='revoked_or_expired', "
           "status_detail=%s where id=%s", PLANTED_ERROR, ids['old'])
    saved = s.call('PUT', '/workspace/connections', owner.token, ws, json={'values': {'ANTHROPIC_API_KEY': 'sk-planted-' + '5531'}})
    assert saved.status_code == 200, saved.text
    tokens = [t['value'] for n in ('main', 'old', 'adm', 'adm2') for t in h.tokens_of(google, emails[n])]
    return dict(s=s, google=google, ws=ws, ws_two=ws_two, owner=owner, admin=admin, admin2=admin2, member=member, two=two,
                emails=emails, ids=ids, tokens=tokens)


def hidden_bytes(w, own=()):
    """Everything an account a person may not see would give away."""
    hidden = [w['emails'][k] for k in ('main', 'old', 'adm', 'adm2')] + [w['ids'][k] for k in ('main', 'old', 'adm', 'adm2')] \
        + ['"Main"', '"Old"', '"Adm"', '"Adm2"', PLANTED_ERROR]
    return [x for x in hidden + w['tokens'] if x not in own]


def expected(w):
    """Who reads which accounts: the product's rule, written out (an owner every one, an admin the ones they connected)."""
    ids = w['ids']
    return {'owner': {ids['main'], ids['old'], ids['adm'], ids['adm2']}, 'admin': {ids['adm']}, 'admin2': {ids['adm2']},
            'member': set(), 'two': set()}


# ------------------------------------------------------------------ who reads what: the database and the window agree

@pytest.mark.parametrize('who', ['owner', 'admin', 'admin2', 'member', 'two'])
def test_the_rest_read_gives_exactly_the_products_answer(world, who):
    w = world
    s, ws, person = w['s'], w['ws'], w[who]
    want = expected(w)[who]
    assert window_ids(s, person, ws) == want                                      # the product's answer
    for header in (ws, None):                                                     # a business named, or none named
        # a person of two businesses reads their own business's accounts when no business is named (and only those)
        here = want | ({w['ids']['two']} if who == 'two' and header is None else set())
        r = rest(s, person, f'kalmex_connections?{TABLES["kalmex_connections"]}', header)
        assert r.status_code == 200, r.text
        assert {x['id'] for x in rows(r)} == here, (who, header)
        count = rest(s, person, 'kalmex_connections?select=id', header, count=True)
        assert count.headers['content-range'].endswith(f'/{len(here)}'), count.headers['content-range']
        seen = [k for k in ('main', 'old', 'adm', 'adm2') if w['ids'][k] in want]
        own = [w['emails'][k] for k in seen] + [w['ids'][k] for k in seen] + [f'"{k.title()}"' for k in seen] \
            + ([PLANTED_ERROR] if 'old' in seen else [])
        assert not [x for x in hidden_bytes(w, own) if x in r.text], (who, r.text)


def test_the_person_of_two_businesses_reads_their_own_business_and_nothing_of_the_other(world):
    w = world
    s, two = w['s'], w['two']
    mine = {w['ids']['two']}
    assert {x['id'] for x in rows(rest(s, two, 'kalmex_connections?select=id', w['ws_two']))} == mine
    assert {x['id'] for x in rows(rest(s, two, 'kalmex_connections?select=id', w['ws']))} == set()
    assert {x['id'] for x in rows(rest(s, two, 'kalmex_connections?select=id'))} == mine      # no business named: still theirs
    assert window_ids(s, two, w['ws_two']) == mine and window_ids(s, two, w['ws']) == set()
    # the owner of A reads nothing of B
    assert {x['id'] for x in rows(rest(s, w['owner'], 'kalmex_connections?select=id'))} == {
        w['ids'][k] for k in ('main', 'old', 'adm', 'adm2')}


def test_anon_and_an_unknown_token_read_nothing(world):
    w = world
    s = w['s']
    for r in (rest(s, None, 'kalmex_connections?select=*'), rest(s, w['owner'], 'kalmex_connections?select=*', anon=True)):
        assert r.status_code >= 400 or rows(r) == [], r.text[:100]
        assert not [x for x in hidden_bytes(w) if x in r.text]
    forged = httpx.get(f'{s.stack.url}/rest/v1/kalmex_connections?select=*', headers={
        'apikey': s.stack.anon_key, 'Authorization': 'Bearer ' + w['owner'].token[:-4] + 'AAAA'})
    assert forged.status_code >= 400, forged.text[:100]


# ------------------------------------------------------------------ hand-made ids, filters, counts, errors, embedding

def test_a_hand_made_id_a_filter_on_a_hidden_column_and_a_count_tell_nothing(world):
    w = world
    s, admin, ws = w['s'], w['admin'], w['ws']
    made_up = str(uuid.uuid4())
    answers = []
    for target in (w['ids']['main'], made_up):
        for path in (f'kalmex_connections?id=eq.{target}', f'kalmex_connections?id=in.({target},{made_up})&select=id',
                     f'kalmex_connections?id=eq.{target}&select=label', f'kalmex_connections?id=eq.{target}&status=eq.needs_reconnect'):
            r = rest(s, admin, path, ws, count=True)
            assert r.status_code == 200 and rows(r) == [], (path, r.text)
            answers.append((path.replace(target, 'X').replace(made_up, 'X'), r.status_code, r.headers['content-range'], r.text))
    half = len(answers) // 2
    assert answers[:half] == answers[half:]                          # the hidden id answers as an id that does not exist
    for column, value in (('account_name', w['emails']['main']), ('label', 'Main'), ('account_id', 'x'),
                          ('status_detail', PLANTED_ERROR), ('scopes', '{x}')):
        op = 'cs' if column == 'scopes' else 'eq'
        r = rest(s, admin, f'kalmex_connections?{column}={op}.{value}&select=id', ws, count=True)
        assert rows(r) == [] and r.headers['content-range'].endswith('/0'), (column, r.text)
    # a filter that cannot be cast fails the same way for a visible and a hidden id
    bad = [rest(s, admin, f'kalmex_connections?id=eq.{t[:8]}&select=id', ws) for t in (w['ids']['main'], w['ids']['adm'])]
    assert bad[0].status_code == bad[1].status_code == 400
    plain = lambda text: re.sub(r'[0-9a-f]{8}', 'H', re.sub(r'"[^"]*"', '""', text))
    assert plain(bad[0].text) == plain(bad[1].text)
    # a person's own sign-in attempts name the connection they renew; an embedded select of the account is cut by the same rule
    start = s.call('POST', f"/connections/{w['ids']['adm']}/reconnect", admin.token, ws)
    assert start.status_code == 200, start.text
    r = rest(s, admin, 'kalmex_connection_attempts?select=id,connection_id,kalmex_connections(label,account_name)', ws)
    assert r.status_code == 200 and rows(r), r.text
    assert {x['kalmex_connections']['label'] for x in rows(r) if x.get('kalmex_connections')} == {'Adm'}
    member_embed = rest(s, w['member'], 'kalmex_connection_attempts?select=id,kalmex_connections(label)', ws)
    assert rows(member_embed) == []


def test_the_vault_rows_of_an_account_are_read_only_where_the_account_is(world):
    w = world
    s, ws = w['s'], w['ws']
    names = lambda person: {x['name'] for x in rows(rest(s, person, f'workspace_secrets?select=name&user_id=eq.{ws}', ws))}
    def of(key):
        return {f"conn:{w['ids'][key]}:refresh", f"conn:{w['ids'][key]}:access"}
    assert names(w['owner']) == {'ANTHROPIC_API_KEY'} | of('main') | of('old') | of('adm') | of('adm2')
    assert names(w['admin']) == {'ANTHROPIC_API_KEY'} | of('adm')
    assert names(w['admin2']) == {'ANTHROPIC_API_KEY'} | of('adm2')
    assert names(w['member']) == {'ANTHROPIC_API_KEY'} and names(w['two']) == {'ANTHROPIC_API_KEY'}   # the saved keys stay as before
    # an admin cannot delete or change the sealed tokens of an account that is not theirs
    before = fingerprint(s, w['ids']['main'])
    for method, path in (('DELETE', f"workspace_secrets?name=like.conn:{w['ids']['main']}:*"),
                         ('DELETE', f"workspace_secrets?name=eq.conn:{w['ids']['main']}:access&user_id=eq.{ws}")):
        r = rest(s, w['admin'], path, ws, method=method)
        assert r.status_code in (200, 204), r.text
    assert fingerprint(s, w['ids']['main']) == before


# ------------------------------------------------------------------ roles change, people leave

@pytest.mark.parametrize('way', ['removed', 'left', 'account deleted'])
def test_whoever_leaves_a_business_takes_their_accounts_along(world, way):
    """Removed by an owner, gone by oneself, or with the person's own account: in the same step the business holds neither the
    account nor a key of it. What others connected there stays, and so does the person's own account in another business."""
    w = world
    s, ws, owner, google = w['s'], w['ws'], w['owner'], w['google']
    person = s.sign_up()
    role(s, ws, person, 'admin')
    home = s.new_workspace(person, 'Their own')
    h.enable(s, home)
    made = {}
    for name, where in (('here', ws), ('home', home)):
        email = f'{name}-{uuid.uuid4().hex[:6]}@example.test'
        h.account(google, email)
        done, _ = h.connect(s, person, where, google, f'Leaver {name} {way}', ['mail'], email)
        assert done.status_code == 200, done.text
        made[name] = done.json()['connection']['id']
    before = window_ids(s, owner, ws) - {made['here']}
    assert made['here'] in window_ids(s, owner, ws) and h.conn_secrets(s, ws, made['here'])
    if way == 'account deleted':
        sql(s, 'delete from auth.users where id = %s', person.user_id)
    else:
        by = owner if way == 'removed' else person
        r = s.rpc('kalmex_remove_member', by, ws, p_workspace=ws, p_user=person.user_id)
        assert r.is_success, r.text
    assert sql(s, 'select count(*) from public.kalmex_connections where id = %s', made['here'])[0][0] == 0
    assert h.conn_secrets(s, ws, made['here']) == []
    assert window_ids(s, owner, ws) == before and before
    if way != 'account deleted':
        assert window_ids(s, person, home) == {made['home']} and h.conn_secrets(s, home, made['home'])


def test_a_demoted_owner_a_removed_person_and_a_creator_who_left(world):
    w = world
    s, ws, owner, admin, member = w['s'], w['ws'], w['owner'], w['admin'], w['member']
    ids = w['ids']
    try:
        # a demoted owner reads the accounts they connected, then none
        role(s, ws, member, 'owner')                      # a business keeps one owner at least
        role(s, ws, owner, 'admin')
        assert {x['id'] for x in rows(rest(s, owner, 'kalmex_connections?select=id', ws))} == {ids['main'], ids['old']} \
            == window_ids(s, owner, ws)
        role(s, ws, owner, 'member')
        assert rows(rest(s, owner, 'kalmex_connections?select=id', ws)) == [] and window_ids(s, owner, ws) == set()
        assert not [x for x in rows(rest(s, owner, f'workspace_secrets?select=name&user_id=eq.{ws}', ws)) if x['name'].startswith('conn:')]
        # a member promoted to owner reads every account at once, with no new sign-in
        assert {x['id'] for x in rows(rest(s, member, 'kalmex_connections?select=id', ws))} == {
            ids[k] for k in ('main', 'old', 'adm', 'adm2')} == window_ids(s, member, ws)
        role(s, ws, owner, 'owner')
        role(s, ws, member, 'member')
        # a removed person reads nothing, with the business named or not, and the window refuses them
        role(s, ws, admin, None)
        for header in (ws, None):
            assert rows(rest(s, admin, 'kalmex_connections?select=id', header)) == []
            assert not [x for x in rows(rest(s, admin, 'workspace_secrets?select=name', header)) if x['name'].startswith('conn:')]
        assert s.call('GET', '/connections', admin.token, ws).status_code == 403
        # the account they connected went with them, its keys too: nobody reads it here any more
        assert sql(s, 'select count(*) from public.kalmex_connections where id = %s', ids['adm'])[0][0] == 0
        assert h.conn_secrets(s, ws, ids['adm']) == [] and h.conn_secrets(s, ws, ids['adm2'])
        assert window_ids(s, owner, ws) == {ids[k] for k in ('main', 'old', 'adm2')}
        # added again as an admin they connect it again, and read it
        role(s, ws, admin, 'admin')
        assert window_ids(s, admin, ws) == set()
        done, _ = h.connect(s, admin, ws, w['google'], 'Adm', ['mail'], w['emails']['adm'])
        assert done.status_code == 200, done.text
        ids['adm'] = done.json()['connection']['id']
        w['tokens'] += [t['value'] for t in h.tokens_of(w['google'], w['emails']['adm'])]
        assert {x['id'] for x in rows(rest(s, admin, 'kalmex_connections?select=id', ws))} == {ids['adm']}
        # a connection whose creator is not known any more is read by owners only
        sql(s, 'update public.kalmex_connections set created_by = null where id = %s', ids['adm'])
        assert rows(rest(s, admin, 'kalmex_connections?select=id', ws)) == [] and window_ids(s, admin, ws) == set()
        role(s, ws, owner, 'owner')
        assert ids['adm'] in window_ids(s, owner, ws)
    finally:
        role(s, ws, owner, 'owner')
        role(s, ws, member, 'member')
        role(s, ws, admin, 'admin')
        sql(s, 'update public.kalmex_connections set created_by = %s where id = %s', admin.user_id, ids['adm'])


# ------------------------------------------------------------------ the sign-in return

def test_an_admin_who_signs_in_with_an_account_somebody_else_connected_is_refused_and_nothing_changes(world):
    w = world
    s, google, ws = w['s'], w['google'], w['ws']
    before = {k: fingerprint(s, w['ids'][k]) for k in ('main', 'old', 'adm2')}
    attempts = sql(s, 'select count(*) from public.kalmex_connections where user_id = %s', ws)[0][0]
    for who, taken in ((w['admin'], 'main'), (w['admin'], 'adm2'), (w['admin2'], 'old')):
        done, _ = h.connect(s, who, ws, google, 'Take over', ['mail', 'calendar'], w['emails'][taken])
        assert done.status_code == 409 and done.json() == {'detail': 'account_taken', 'code': 'account_taken'}, done.text
        assert not [x for x in hidden_bytes(w) if x in done.text]
    assert {k: fingerprint(s, w['ids'][k]) for k in before} == before                 # nothing of those rows changed
    assert sql(s, 'select count(*) from public.kalmex_connections where user_id = %s', ws)[0][0] == attempts
    en = json.loads((ROOT / 'frontend/src/shell/i18n/locales/en.json').read_text(encoding='utf-8'))
    keys = json.loads((ROOT / 'frontend/src/shell/backend/refusalKeys.json').read_text(encoding='utf-8'))
    assert en[keys['account_taken']] == TAKEN
    assert 'account_taken' in (ROOT / 'frontend/src/shell/workspace/connectionsClient.js').read_text(encoding='utf-8')


def test_the_sign_in_return_still_renews_what_a_person_may_see(world):
    w = world
    s, google, ws = w['s'], w['google'], w['ws']
    adm_before = fingerprint(s, w['ids']['adm'])
    # an admin signing in again with their own account renews it (the same row, a new token version)
    done, _ = h.connect(s, w['admin'], ws, google, 'Again', ['mail'], w['emails']['adm'])
    assert done.status_code == 200 and done.json()['connection']['id'] == w['ids']['adm'], done.text
    assert fingerprint(s, w['ids']['adm']) != adm_before
    assert sql(s, 'select created_by from public.kalmex_connections where id = %s', w['ids']['adm'])[0][0] == uuid.UUID(w['admin'].user_id)
    # an owner signing in with an account an admin connected renews that row, which stays the admin's
    done, _ = h.connect(s, w['owner'], ws, google, 'Owner again', ['mail'], w['emails']['adm2'])
    assert done.status_code == 200 and done.json()['connection']['id'] == w['ids']['adm2'], done.text
    assert sql(s, 'select created_by from public.kalmex_connections where id = %s', w['ids']['adm2'])[0][0] == uuid.UUID(w['admin2'].user_id)
    # a new account of an admin is theirs and nobody else's
    new = f'new-{uuid.uuid4().hex[:6]}@example.test'
    h.account(google, new)
    done, _ = h.connect(s, w['admin'], ws, google, 'Fresh', ['mail'], new)
    assert done.status_code == 200, done.text
    fresh = done.json()['connection']['id']
    assert fresh in window_ids(s, w['admin'], ws) and fresh not in window_ids(s, w['admin2'], ws) | window_ids(s, w['member'], ws)
    assert fresh in {x['id'] for x in rows(rest(s, w['owner'], 'kalmex_connections?select=id', ws))}
    assert s.call('DELETE', f'/connections/{fresh}', w['admin'].token, ws).status_code == 200


def test_an_account_nobody_can_see_in_another_business_is_not_a_clash(world):
    w = world
    s, google, ws_two = w['s'], w['google'], w['ws_two']
    # the same provider account may be connected in two businesses: the rule is per business
    done, _ = h.connect(s, w['two'], ws_two, google, 'Same account', ['mail'], w['emails']['adm'])
    assert done.status_code == 200, done.text
    assert s.call('DELETE', f"/connections/{done.json()['connection']['id']}?force=true", w['two'].token, ws_two).status_code == 200


# ------------------------------------------------------------------ the readers that keep working

def test_the_health_job_the_system_check_and_a_check_of_an_own_account_keep_working(world, app_stack):
    w = world
    s, ws = w['s'], w['ws']
    from services.connectors import health, store
    with h.as_job(ws):
        every = store.rows(ws)
        assert {r['id'] for r in every} == {w['ids'][k] for k in ('main', 'old', 'adm', 'adm2')}     # the job reads every account
        done = health.check_workspace(ws)
    assert done['checked'] == 4, done
    line = lambda person: next(r for r in s.call('POST', '/system-check/run', person.token, ws).json()
                                              if r['key'] == 'connections')
    assert line(w['owner'])['state'] == 'failed' and line(w['owner'])['providers'] == ['google']
    for person in (w['admin'], w['member']):
        got = line(person)
        assert got['state'] in ('ok', 'not_tested') or got.get('code') == 'owner_look'
        assert 'providers' not in got and 'reasons' not in got
    # the owner's list and an admin's check of their own account
    assert {c['id'] for c in s.call('GET', '/connections', w['owner'].token, ws).json()['connections']} == expected(w)['owner']
    assert s.call('POST', f"/connections/{w['ids']['adm2']}/check", w['admin2'].token, ws).status_code == 200
    assert s.call('POST', f"/connections/{w['ids']['adm2']}/check", w['admin'].token, ws).status_code == 404


def test_a_business_with_accounts_and_no_saved_key_still_checks_its_own_accounts(app_stack, google):
    """The release before this one asks the vault for the names it may read before it asks for a token: an admin who
    holds only the vault rows of their own account must still pass that step."""
    s = app_stack
    owner, ws = new_business(s, google, 'Private bare')
    admin = s.sign_up()
    role(s, ws, admin, 'admin')
    mine, theirs = f'a-{uuid.uuid4().hex[:6]}@example.test', f'b-{uuid.uuid4().hex[:6]}@example.test'
    h.account(google, mine)
    h.account(google, theirs)
    a, _ = h.connect(s, admin, ws, google, 'Admin box', ['mail'], mine)
    o, _ = h.connect(s, owner, ws, google, 'Owner box', ['mail'], theirs)
    assert a.status_code == 200 and o.status_code == 200
    names = [x['name'] for x in rows(rest(s, admin, f'workspace_secrets?select=name&user_id=eq.{ws}', ws))]
    assert names and all(n.startswith(f"conn:{a.json()['connection']['id']}:") for n in names)
    for person, connection in ((admin, a), (owner, o), (owner, a)):
        r = s.call('POST', f"/connections/{connection.json()['connection']['id']}/check", person.token, ws)
        assert r.status_code == 200 and r.json()['result']['status'] == 'connected', r.text
