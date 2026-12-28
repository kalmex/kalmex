"""S18.323 repair: acting on a connection by its id. A person acts only on an account they may manage (an owner every
one, an admin the ones they connected); the vault refuses a person's own token to delete the token rows of an account.

Every attack of the independent check is a test here, over the database's REST address with a person's own token, the
way a person who does not use the window would do it. With the database file
20261213030000_connections_private_acting.sql taken away they fail. A real database, PostgREST, the real routes and the Google stand-in. Nothing here uses a real model."""
from __future__ import annotations

import hashlib
import uuid

import pytest

from db.tests import connections_helpers as h
from db.tests.appstack import HTTP
from db.tests.test_connections import closed_network, google, new_business  # noqa: F401 - fixtures
from db.tests.test_connections_private_db import fingerprint, role, sql

CIPHER = {'p_master': 'attack-key', 'p_refresh_cipher': 'AAAA', 'p_refresh_nonce': 'BBBB', 'p_refresh_hint': 'x',
          'p_access_cipher': 'CCCC', 'p_access_nonce': 'DDDD'}


def rpc(s, person, name, params, ws):
    """A call of a database function with this person's own token over the REST address."""
    return HTTP.post(f'{s.stack.url}/rest/v1/rpc/{name}', json=params,
                     headers={'apikey': s.stack.anon_key, 'Authorization': f'Bearer {person.token}',
                              'X-Kalmex-Workspace': ws})


def vault_rows(s, ws, connection_id=None):
    like = f'conn:{connection_id}:%' if connection_id else 'conn:%'
    return sql(s, 'select name, md5(ciphertext || nonce) from public.workspace_secrets where user_id = %s and name like %s '
                  'order by name', ws, like)


def shash():
    return hashlib.sha256(uuid.uuid4().bytes).hexdigest()


def refused(r):
    """The call did not do what it was asked: an error answer (never a 2xx)."""
    return r.status_code >= 400


@pytest.fixture(scope='module')
def world(app_stack, google):
    s = app_stack
    owner, ws = new_business(s, google, 'Acting A')
    admin, admin2, member = s.sign_up(), s.sign_up(), s.sign_up()
    for person, value in ((admin, 'admin'), (admin2, 'admin'), (member, 'member')):
        role(s, ws, person, value)
    emails = {n: f'{n}-{uuid.uuid4().hex[:6]}@example.test' for n in ('main', 'adm', 'adm2')}
    for email in emails.values():
        h.account(google, email)
    ids = {}
    for name, who, services in (('main', owner, ['mail', 'calendar']), ('adm', admin, ['mail']), ('adm2', admin2, ['mail'])):
        done, _ = h.connect(s, who, ws, google, name.title(), services, emails[name])
        assert done.status_code == 200, done.text
        ids[name] = done.json()['connection']['id']
    account_ids = {k: sql(s, 'select account_id from public.kalmex_connections where id = %s', v)[0][0] for k, v in ids.items()}
    return dict(s=s, google=google, ws=ws, owner=owner, admin=admin, admin2=admin2, member=member, emails=emails, ids=ids,
                accounts=account_ids)


def snapshot(w, key='main'):
    return fingerprint(w['s'], w['ids'][key]), vault_rows(w['s'], w['ws'], w['ids'][key])


# ------------------------------------------------------------------ acting by id

def test_an_admin_cannot_rename_an_owners_account_by_its_id(world):
    w = world
    s, ws = w['s'], w['ws']
    before = snapshot(w)
    r = rpc(s, w['admin'], 'kalmex_connection_rename', {'p_user': ws, 'p_connection': w['ids']['main'], 'p_label': 'Taken over'}, ws)
    assert refused(r), r.text
    assert snapshot(w) == before
    assert sql(s, 'select label from public.kalmex_connections where id = %s', w['ids']['main'])[0][0] == 'Main'


def test_an_admin_cannot_ask_whether_they_may_change_an_owners_account(world):
    """The answer of may_change was true for any admin and false for an id that does not exist: it told whether an id lives."""
    w = world
    s, ws = w['s'], w['ws']
    r = rpc(s, w['admin'], 'kalmex_connection_may_change', {'p_user': ws, 'p_connection': w['ids']['main']}, ws)
    assert refused(r), r.text
    assert w['ids']['main'] not in r.text
    own = rpc(s, w['admin'], 'kalmex_connection_may_change', {'p_user': ws, 'p_connection': w['ids']['adm']}, ws)
    assert own.status_code == 200 and own.json() is True, own.text


def test_an_admin_cannot_remove_an_owners_account_or_its_tokens_by_its_id(world):
    w = world
    s, ws = w['s'], w['ws']
    before = snapshot(w)
    assert len(before[1]) == 2                                                          # its refresh and access rows
    r = rpc(s, w['admin'], 'kalmex_connection_remove', {'p_user': ws, 'p_connection': w['ids']['main']}, ws)
    assert refused(r), r.text
    assert snapshot(w) == before


def test_an_admin_cannot_start_a_sign_in_for_an_owners_account(world):
    w = world
    s, ws = w['s'], w['ws']
    attempts = sql(s, 'select count(*) from public.kalmex_connection_attempts where user_id = %s', ws)[0][0]
    r = rpc(s, w['admin'], 'kalmex_connection_begin',
            {'p_user': ws, 'p_provider': 'google', 'p_label': 'Main', 'p_services': ['mail'], 'p_scopes': [],
             'p_state_hash': shash(), 'p_connection': w['ids']['main']}, ws)
    assert refused(r), r.text
    assert sql(s, 'select count(*) from public.kalmex_connection_attempts where user_id = %s', ws)[0][0] == attempts


def test_an_admin_cannot_overwrite_an_owners_tokens_with_a_sign_in_of_their_own(world):
    """The whole attack: begin a reconnect of the owner's account, claim it, complete it with the owner's account number
    and tokens of the attacker's choosing. Closed at its first step, and at the last one too."""
    w = world
    s, ws, admin = w['s'], w['ws'], w['admin']
    before = snapshot(w)
    state = shash()
    begun = rpc(s, admin, 'kalmex_connection_begin',
                {'p_user': ws, 'p_provider': 'google', 'p_label': 'Main', 'p_services': ['mail'], 'p_scopes': [],
                 'p_state_hash': state, 'p_connection': w['ids']['main']}, ws)
    assert refused(begun), begun.text
    # an attempt the attacker made for a new account, completed against the owner's id
    state2 = shash()
    mine = rpc(s, admin, 'kalmex_connection_begin',
               {'p_user': ws, 'p_provider': 'google', 'p_label': 'Own ' + uuid.uuid4().hex[:6], 'p_services': ['mail'],
                'p_scopes': [], 'p_state_hash': state2}, ws)
    assert mine.status_code == 200, mine.text
    claimed = rpc(s, admin, 'kalmex_connection_claim', {'p_user': ws, 'p_state_hash': state2}, ws)
    assert claimed.status_code == 200, claimed.text
    attempt = (claimed.json()[0] if isinstance(claimed.json(), list) else claimed.json())['attempt_id']
    done = rpc(s, admin, 'kalmex_connection_complete',
               {'p_user': ws, 'p_attempt': attempt, 'p_connection': w['ids']['main'], 'p_account': w['accounts']['main'],
                'p_account_name': 'attacker', 'p_scopes': ['x'], 'p_status': 'connected', 'p_reason': None,
                'p_access_expires': '2099-01-01T00:00:00Z', **CIPHER}, ws)
    assert refused(done), done.text
    assert snapshot(w) == before


def test_the_error_of_a_sign_in_with_a_taken_account_names_no_id(world):
    """`complete` with the Google account number of an owner's account answered with the id of that account."""
    w = world
    s, ws, admin = w['s'], w['ws'], w['admin']
    state = shash()
    assert rpc(s, admin, 'kalmex_connection_begin',
               {'p_user': ws, 'p_provider': 'google', 'p_label': 'Probe ' + uuid.uuid4().hex[:6], 'p_services': ['mail'],
                'p_scopes': [], 'p_state_hash': state}, ws).status_code == 200
    claimed = rpc(s, admin, 'kalmex_connection_claim', {'p_user': ws, 'p_state_hash': state}, ws).json()
    attempt = (claimed[0] if isinstance(claimed, list) else claimed)['attempt_id']
    before = snapshot(w)
    for taken in ('main', 'adm2'):
        done = rpc(s, admin, 'kalmex_connection_complete',
                   {'p_user': ws, 'p_attempt': attempt, 'p_connection': str(uuid.uuid4()), 'p_account': w['accounts'][taken],
                    'p_account_name': 'probe', 'p_scopes': ['x'], 'p_status': 'connected', 'p_reason': None,
                    'p_access_expires': '2099-01-01T00:00:00Z', **CIPHER}, ws)
        assert refused(done), done.text
        assert not [i for i in w['ids'].values() if i in done.text], done.text
        assert 'account_taken' in done.text, done.text
    assert snapshot(w) == before


def test_the_sign_in_with_a_taken_account_through_the_product_is_refused_in_one_plain_line(world):
    w = world
    s, google, ws = w['s'], w['google'], w['ws']
    before = snapshot(w)
    done, _ = h.connect(s, w['admin'], ws, google, 'Take over', ['mail', 'calendar'], w['emails']['main'])
    assert done.status_code == 409 and done.json() == {'detail': 'account_taken', 'code': 'account_taken'}, done.text
    assert snapshot(w) == before


def test_an_admin_cannot_write_the_token_rows_of_an_account_into_the_vault(world):
    w = world
    s, ws = w['s'], w['ws']
    before = snapshot(w)
    r = rpc(s, w['admin'], 'kalmex_vault_put',
            {'p_user': ws, 'p_name': f"conn:{w['ids']['main']}:access", 'p_ciphertext': 'EEEE', 'p_nonce': 'FFFF',
             'p_master': 'attack-key'}, ws)
    assert refused(r), r.text
    assert snapshot(w) == before


# ------------------------------------------------------------------ the vault delete

@pytest.mark.parametrize('who', ['admin', 'admin2', 'owner', 'member'])
@pytest.mark.parametrize('filter_', ['', '?name=like.conn:*', '?name=eq.__connection__'])
def test_a_delete_of_the_vault_removes_no_token_rows_of_an_account(world, who, filter_):
    w = world
    s, ws = w['s'], w['ws']
    filter_ = filter_.replace('__connection__', f"conn:{w['ids']['main']}:access")
    before = vault_rows(s, ws)
    assert len(before) == 6                                                              # three accounts, two rows each
    r = HTTP.delete(f'{s.stack.url}/rest/v1/workspace_secrets{filter_}',
                    headers={'apikey': s.stack.anon_key, 'Authorization': f'Bearer {w[who].token}',
                             'X-Kalmex-Workspace': ws})
    assert r.status_code in (200, 204, 400, 401, 403, 404), r.status_code
    assert vault_rows(s, ws) == before


# ------------------------------------------------------------------ what keeps working

def test_an_admin_acts_on_their_own_account_and_an_owner_on_every_one(world):
    w = world
    s, google, ws = w['s'], w['google'], w['ws']
    # an admin renames, checks and renews their own account
    r = rpc(s, w['admin'], 'kalmex_connection_rename', {'p_user': ws, 'p_connection': w['ids']['adm'], 'p_label': 'Admin mail'}, ws)
    assert r.status_code in (200, 204), r.text
    assert sql(s, 'select label from public.kalmex_connections where id = %s', w['ids']['adm'])[0][0] == 'Admin mail'
    before = fingerprint(s, w['ids']['adm'])
    done, _ = h.connect(s, w['admin'], ws, google, 'again', ['mail'], w['emails']['adm'])
    assert done.status_code == 200 and done.json()['connection']['id'] == w['ids']['adm'], done.text
    assert fingerprint(s, w['ids']['adm']) != before
    # an owner renews, renames and may change an admin's account (the owner renewing an admin's account stays)
    done, _ = h.connect(s, w['owner'], ws, google, 'owner again', ['mail'], w['emails']['adm2'])
    assert done.status_code == 200 and done.json()['connection']['id'] == w['ids']['adm2'], done.text
    reconnect, _ = h.connect(s, w['owner'], ws, google, 'x', ['mail'], w['emails']['adm2'], reconnect=w['ids']['adm2'])
    assert reconnect.status_code == 200, reconnect.text
    r = rpc(s, w['owner'], 'kalmex_connection_rename', {'p_user': ws, 'p_connection': w['ids']['adm2'], 'p_label': 'Second admin'}, ws)
    assert r.status_code in (200, 204), r.text
    r = rpc(s, w['owner'], 'kalmex_connection_may_change', {'p_user': ws, 'p_connection': w['ids']['adm2']}, ws)
    assert r.status_code == 200 and r.json() is True, r.text
    # an owner's account an admin may not manage answers exactly as an id that exists nowhere
    gone = rpc(s, w['admin'], 'kalmex_connection_may_change', {'p_user': ws, 'p_connection': str(uuid.uuid4())}, ws)
    hidden = rpc(s, w['admin'], 'kalmex_connection_may_change', {'p_user': ws, 'p_connection': w['ids']['main']}, ws)
    assert (gone.status_code, gone.json()) == (hidden.status_code, hidden.json()), (gone.text, hidden.text)


def test_removing_an_account_through_the_product_removes_its_tokens_for_its_owner_and_for_the_admin_who_connected_it(world):
    w = world
    s, google, ws = w['s'], w['google'], w['ws']
    for who, name in ((w['admin'], 'rm-a'), (w['owner'], 'rm-b')):
        email = f'{name}-{uuid.uuid4().hex[:6]}@example.test'
        h.account(google, email)
        done, _ = h.connect(s, who, ws, google, name, ['mail'], email)
        assert done.status_code == 200, done.text
        cid = done.json()['connection']['id']
        assert len(vault_rows(s, ws, cid)) == 2
        assert s.call('DELETE', f'/connections/{cid}', who.token, ws).status_code == 200
        assert vault_rows(s, ws, cid) == []
        assert sql(s, 'select count(*) from public.kalmex_connections where id = %s', cid)[0][0] == 0
    # an owner removes an account an admin connected
    email = f'rm-c-{uuid.uuid4().hex[:6]}@example.test'
    h.account(google, email)
    done, _ = h.connect(s, w['admin'], ws, google, 'rm-c', ['mail'], email)
    cid = done.json()['connection']['id']
    assert s.call('DELETE', f'/connections/{cid}', w['owner'].token, ws).status_code == 200
    assert vault_rows(s, ws, cid) == []


def test_a_member_acts_on_nothing(world):
    w = world
    s, ws = w['s'], w['ws']
    before = snapshot(w)
    for name, params in (('kalmex_connection_rename', {'p_connection': w['ids']['main'], 'p_label': 'x'}),
                         ('kalmex_connection_remove', {'p_connection': w['ids']['main']}),
                         ('kalmex_connection_may_change', {'p_connection': w['ids']['main']})):
        assert refused(rpc(s, w['member'], name, {'p_user': ws, **params}, ws)), name
    assert snapshot(w) == before
