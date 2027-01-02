""""You may not see this", "there is nothing" and "it is broken" are three different answers, and
one read function gives all readers the same one (the window, what the chat is told, the system check).

Fake stores and request principals (the live database proof is db/tests/test_settings_known_live.py)."""
import asyncio
import json
from pathlib import Path

import pytest

from services import auth, workspace_check as sc
from services.brain import abilities
from services.connectors import store as account_store
from tests.test_registry_settings_known import MEMBER, OWNER, WS, account, told, world  # noqa: F401 - the fixture

ADMIN = auth.Principal('admin-a', 'fake-session-4', WS, 'admin')
OWNER_ONLY = 'Only an owner sees which accounts are connected.'
ROOT = Path(__file__).resolve().parents[2]



# ------------------------------------------------------------------ One visibility answer

def _window(api):
    got = api.get('/connections')
    assert got.status_code == 200, got.text
    return got.json()


def test_an_owner_sees_every_account_an_admin_only_their_own_a_member_none(world):
    data, gate, api = world
    data.accounts.extend([account(by=OWNER.person_id), account(by=ADMIN.person_id, cid='conn-b', label='Admin label')])
    assert {r['id'] for r in _window(api)['connections']} == {'conn-a', 'conn-b'}
    assert _window(api)['reason'] is None
    gate.who = ADMIN
    seen = _window(api)
    assert [r['id'] for r in seen['connections']] == ['conn-b'] and seen['reason'] == 'owner_only'
    assert told(ADMIN) == {'mail': ['Admin label'], 'not_shown': OWNER_ONLY}
    gate.who = MEMBER
    assert _window(api)['connections'] == [] and _window(api)['reason'] == 'owner_only'


@pytest.mark.parametrize('who', [ADMIN, MEMBER])
def test_the_answer_of_a_person_who_sees_nothing_is_the_same_whether_or_not_an_account_exists(world, who):
    data, gate, api = world
    gate.who = who
    empty_window, empty_told = _window(api), told(who)
    data.accounts.append(account(by=OWNER.person_id))
    assert _window(api) == empty_window and empty_window['reason'] == 'owner_only'
    assert told(who) == empty_told == {'not_shown': OWNER_ONLY}


def test_an_account_a_person_may_not_see_answers_by_id_as_one_that_does_not_exist(world, monkeypatch):
    data, gate, api = world
    data.accounts.append(account(by=OWNER.person_id))
    calls = []
    from services.connectors import flow
    monkeypatch.setattr(flow, 'disconnect', lambda *a, **k: calls.append('disconnect') or {'outcome': 'ok'})
    monkeypatch.setattr(flow, 'start', lambda *a, **k: calls.append('start') or {'authorize_url': 'https://x.test'})
    for who in (ADMIN, MEMBER):
        gate.who = who
        for method, path, body in (('patch', '/connections/conn-a', {'label': 'Mine now'}),
                                   ('delete', '/connections/conn-a', None),
                                   ('post', '/connections/conn-a/reconnect', None),
                                   ('post', '/connections/conn-a/check', None)):
            hidden = getattr(api, method)(path, **({'json': body} if body else {}))
            missing = getattr(api, method)(path.replace('conn-a', 'conn-none'), **({'json': body} if body else {}))
            if who is MEMBER and method != 'post' or (who is MEMBER and method == 'post' and 'check' not in path):
                assert hidden.status_code == 403            # the role door, as before
                continue
            assert (hidden.status_code, hidden.json()) == (missing.status_code, missing.json()) == (
                404, {'detail': 'not_found', 'code': 'not_found'}), (who.role, method, path)
    assert calls == [] and data.accounts[0]['label'] == 'Old label'


def test_an_admin_may_rename_disconnect_and_reconnect_the_account_they_connected(world, monkeypatch):
    data, gate, api = world
    data.accounts.append(account(by=ADMIN.person_id))
    from services.connectors import flow
    calls = []
    monkeypatch.setattr(flow, 'disconnect', lambda *a, **k: calls.append('disconnect') or {'outcome': 'ok'})
    monkeypatch.setattr(flow, 'start', lambda *a, **k: calls.append('start') or {'authorize_url': 'https://x.test'})
    gate.who = ADMIN
    renamed = api.patch('/connections/conn-a', json={'label': 'Mine'})
    assert renamed.status_code == 200 and renamed.json()['connection']['label'] == 'Mine'
    assert api.delete('/connections/conn-a').status_code == 200
    assert api.post('/connections/conn-a/reconnect').status_code == 200
    assert calls == ['disconnect', 'start']


def test_l2_a_rename_gives_no_address_to_somebody_who_may_not_see_the_account(world, monkeypatch):
    data, gate, api = world
    data.accounts.append(account(by=OWNER.person_id))
    data.accounts[0]['account_name'] = 'hidden.address@example.test'
    gate.who = ADMIN
    got = api.patch('/connections/conn-a', json={'label': 'Other'})
    assert got.status_code == 404 and 'hidden.address' not in got.text and data.accounts[0]['label'] == 'Old label'


def test_the_chat_is_told_the_fixed_sentence_for_a_non_owner_and_never_a_foreign_account(world):
    data, _, _ = world
    data.accounts.extend([account(by=OWNER.person_id), account(by=ADMIN.person_id, cid='conn-b', label='Admin label')])
    assert sorted(told(OWNER)['mail']) == ['Admin label', 'Old label'] and 'not_shown' not in told(OWNER)
    assert told(ADMIN) == {'mail': ['Admin label'], 'not_shown': OWNER_ONLY}
    assert told(MEMBER) == {'not_shown': OWNER_ONLY}
    data.accounts.clear()
    assert told(MEMBER) == {'not_shown': OWNER_ONLY}              # the same with no account at all


# ------------------------------------------------------------------ The system check

def _check(monkeypatch, role, *, failing=True, person=None, stored_bad=False, rows=True):
    from services.connectors import health
    secret_row = {'id': 'c1', 'provider': 'google', 'label': 'hidden@example.test', 'created_by': 'someone-else'}
    monkeypatch.setattr(account_store, 'rows', lambda ws: [secret_row] if rows else [])
    # the server's own yes or no on the stored states of every account of the business
    monkeypatch.setattr(account_store, 'owner_look', lambda ws: stored_bad)
    monkeypatch.setattr(health, 'check', lambda ws, row, **kw: {
        'status': 'needs_reconnect', 'probe_ok': not failing, 'probe_reason': 'revoked_or_expired'})
    return asyncio.run(sc.line('connections', sc.Sources('ws-a', verify_providers=True, role=role, person_id=person)))


def test_the_system_check_gives_a_non_owner_no_provider_and_no_reason_of_a_hidden_account(monkeypatch):
    owner = _check(monkeypatch, 'owner')
    assert owner['providers'] == ['google'] and owner['reasons'] == ['revoked_or_expired']
    for role in ('admin', 'member', None):
        row = _check(monkeypatch, role, person='p-9')
        assert row == {'key': 'connections', 'state': 'fail', 'fix': 'connections', 'code': 'owner_look'}, role


def test_the_system_check_says_an_owner_must_look_only_when_it_fails(monkeypatch):
    assert _check(monkeypatch, 'member', failing=False) == {'key': 'connections', 'state': 'pass', 'fix': 'connections'}


def test_the_system_check_of_a_person_who_reads_no_account_still_says_an_owner_must_look(monkeypatch):
    """The database hides the owner's failing account from a member and from an admin; the server's one yes or
    no on the stored states keeps the line true, and carries no provider, reason or account."""
    for role in ('admin', 'member', None):
        row = _check(monkeypatch, role, failing=False, person='p-9', stored_bad=True, rows=False)
        assert row == {'key': 'connections', 'state': 'fail', 'fix': 'connections', 'code': 'owner_look'}, role
        assert _check(monkeypatch, role, failing=False, person='p-9', stored_bad=False, rows=False) == {
            'key': 'connections', 'state': 'pass', 'fix': 'connections'}, role


def test_the_system_check_of_an_owner_never_asks_for_the_yes_or_no(monkeypatch):
    def forbidden(ws):
        raise AssertionError('an owner reads the accounts themselves')
    monkeypatch.setattr(account_store, 'owner_look', forbidden)
    from services.connectors import health
    monkeypatch.setattr(account_store, 'rows', lambda ws: [])
    assert asyncio.run(sc.line('connections', sc.Sources('ws-a', verify_providers=True, role='owner'))) == {
        'key': 'connections', 'state': 'pass', 'fix': 'connections'}


# ------------------------------------------------------------------ Accounts that need reconnecting are in the block

def test_the_block_lists_the_account_that_needs_reconnecting_with_its_state():
    from tests.test_connections_aware import google
    rows = [google('1', 'orders@north.example.test', '2026-12-01'),
            google('2', 'old-shop@north.example.test', '2026-12-02', status='needs_reconnect')]
    got = abilities.connected_accounts(rows)
    assert got['mail'] == ['orders@north.example.test'] == got['calendar']
    assert got['needs_reconnecting'] == {'calendar': ['old-shop@north.example.test'],
                                          'mail': ['old-shop@north.example.test']}
    assert got['new_calendar_blocks_go_to'] == 'orders@north.example.test'


def test_the_block_reads_its_rows_from_the_one_visible_read(world):
    data, _, _ = world
    from tests.test_connections_aware import google
    data.accounts.extend([{**google('1', 'a@x.test', '2026-12-01'), 'created_by': OWNER.person_id},
                          {**google('2', 'b@x.test', '2026-12-02', status='needs_reconnect'), 'created_by': OWNER.person_id}])
    got = told(OWNER)
    assert got['mail'] == ['a@x.test'] and got['needs_reconnecting']['mail'] == ['b@x.test']


# ------------------------------------------------------------------ the one sentence, by one key in the window and the chat

def test_the_window_and_the_chat_say_the_same_sentence():
    locale = json.loads((ROOT / 'frontend/src/shell/i18n/locales/en.json').read_text(encoding='utf-8'))
    assert locale['ws.conn.ownerOnly'] == OWNER_ONLY == abilities.OWNER_ONLY
