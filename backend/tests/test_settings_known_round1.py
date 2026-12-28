"""S18.315 fix round 1: "you may not see this", "there is nothing" and "it is broken" are three different answers, and
one read function gives all readers the same one (the window, the chat's look, the abilities block, the system check).

Fake stores and request principals (the live database proof is db/tests/test_settings_known_live.py)."""
import asyncio
import json
from pathlib import Path

import pytest

from services import auth, metrics_catalog, private_account_access, workspace_check as sc
from services.brain import abilities
from services.connectors import store as account_store
from services.registry import look, reads
from tests.test_registry_settings_known import MEMBER, OWNER, OTHER, WS, account, world  # noqa: F401 - the fixture

ADMIN = auth.Principal('admin-a', 'fake-session-4', WS, 'admin')
OWNER_ONLY = 'Only an owner sees which accounts are connected.'
ROOT = Path(__file__).resolve().parents[2]


# ------------------------------------------------------------------ H1: an `open` line never takes a real item's record

def test_an_open_line_with_the_name_of_a_real_item_does_not_take_its_record(monkeypatch):
    real = look.registry()
    assert 'connections.accounts' in real['items']
    planted = {**real, 'open': [*real['open'], {'what': 'planted line', 'step': 'none', 'item': 'connections.accounts'}]}
    monkeypatch.setattr(look, 'registry', lambda: planted)
    connected = next(m for m in metrics_catalog.catalog() if m['id'] == 'connections.connected')
    assert connected['record'] == 'connections.accounts'


# ------------------------------------------------------------------ H2: one visibility answer

def _window(api):
    got = api.get('/connections')
    assert got.status_code == 200, got.text
    return got.json()


def test_an_owner_sees_every_account_an_admin_only_their_own_a_member_none(world):
    data, gate, api, get = world
    data.accounts.extend([account(by=OWNER.person_id), account(by=ADMIN.person_id, cid='conn-b', label='Admin label')])
    assert {r['id'] for r in _window(api)['connections']} == {'conn-a', 'conn-b'}
    assert _window(api)['reason'] is None
    gate.who = ADMIN
    seen = _window(api)
    assert [r['id'] for r in seen['connections']] == ['conn-b'] and seen['reason'] == 'owner_only'
    got, raw = get('connections.accounts')
    assert [r['label'] for r in got['rows']] == ['Admin label'] and got['only'] == 'yours' and 'Old label' not in raw
    gate.who = MEMBER
    assert _window(api)['connections'] == [] and _window(api)['reason'] == 'owner_only'


@pytest.mark.parametrize('who', [ADMIN, MEMBER])
def test_the_answer_of_a_person_who_sees_nothing_is_the_same_whether_or_not_an_account_exists(world, who):
    data, gate, api, get = world
    gate.who = who
    empty_window, empty_look = _window(api), get('connections.accounts')[0]
    data.accounts.append(account(by=OWNER.person_id))
    full_window, full_look = _window(api), get('connections.accounts')[0]
    assert full_window == empty_window
    assert {k: v for k, v in full_look.items() if k != 'as_of'} == {k: v for k, v in empty_look.items() if k != 'as_of'}
    assert full_look['recorded'] is False and full_look['why'] == 'owner_only'


def test_a_person_of_two_businesses_reads_nothing_of_the_other_business(world):
    data, gate, _, get = world
    data.accounts.append(account())
    got, raw = get('connections.accounts', who=OTHER, workspace=WS)
    assert got['recorded'] is False and 'Old label' not in raw


def test_an_account_a_person_may_not_see_answers_by_id_as_one_that_does_not_exist(world, monkeypatch):
    data, gate, api, _ = world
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
    data, gate, api, _ = world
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
    data, gate, api, _ = world
    data.accounts.append(account(by=OWNER.person_id))
    data.accounts[0]['account_name'] = 'hidden.address@example.test'
    gate.who = ADMIN
    got = api.patch('/connections/conn-a', json={'label': 'Other'})
    assert got.status_code == 404 and 'hidden.address' not in got.text and data.accounts[0]['label'] == 'Old label'


def test_the_abilities_block_gives_a_non_owner_the_fixed_sentence_and_never_a_foreign_account(world, monkeypatch):
    data, gate, api, _ = world
    data.accounts.extend([account(by=OWNER.person_id), account(by=ADMIN.person_id, cid='conn-b', label='Admin label')])
    from services.tenancy import workspace_context
    monkeypatch.setattr('services.tenancy.author_role_now', lambda ws, person: {
        OWNER.person_id: 'owner', ADMIN.person_id: 'admin', MEMBER.person_id: 'member'}[person])

    def block(who):
        token = auth._principal.set(who)
        try:
            with workspace_context(WS, role=who.role, person_id=who.person_id):
                rows = asyncio.run(abilities.LiveSources().connections(WS))
                return abilities.connected_accounts(rows, owner=private_account_access.serves(who.role))
        finally:
            auth._principal.reset(token)

    assert block(OWNER)['mail'] == ['Old label', 'Admin label'] or sorted(block(OWNER)['mail']) == ['Admin label', 'Old label']
    assert 'not_shown' not in block(OWNER)
    admin = block(ADMIN)
    assert admin['mail'] == ['Admin label'] and admin['not_shown'] == OWNER_ONLY
    assert block(MEMBER) == {'not_shown': OWNER_ONLY}
    data.accounts.clear()
    assert block(MEMBER) == {'not_shown': OWNER_ONLY}              # the same with no account at all


def test_the_dashboard_figure_follows_the_same_answer(world, monkeypatch):
    data, gate, api, _ = world
    data.accounts.extend([account(by=OWNER.person_id), account(by=ADMIN.person_id, cid='conn-b', label='Admin label')])
    from services.tenancy import workspace_context
    with workspace_context(WS, role='owner', person_id=OWNER.person_id):
        assert metrics_catalog.read('connections.connected', WS)['value'] == 2
    with workspace_context(WS, role='admin', person_id=ADMIN.person_id):
        assert metrics_catalog.read('connections.connected', WS)['value'] == 1
    with workspace_context(WS, role='member', person_id=MEMBER.person_id):
        assert metrics_catalog.read('connections.connected', WS)['state'] == 'not_available'


# ------------------------------------------------------------------ M1: the system check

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
    """S18.323: the database hides the owner's failing account from a member and from an admin; the server's one yes or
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


# ------------------------------------------------------------------ M2: accounts that need reconnecting are in the block

def test_the_block_lists_the_account_that_needs_reconnecting_with_its_state():
    from tests.test_connections_aware import google
    rows = [google('1', 'orders@north.example.test', '2026-12-01'),
            google('2', 'old-shop@north.example.test', '2026-12-02', status='needs_reconnect')]
    got = abilities.connected_accounts(rows)
    assert got['mail'] == ['orders@north.example.test'] == got['calendar']
    assert got['needs_reconnecting'] == {'calendar': ['old-shop@north.example.test'],
                                          'mail': ['old-shop@north.example.test']}
    assert got['new_calendar_blocks_go_to'] == 'orders@north.example.test'


def test_the_block_reads_its_rows_from_the_one_visible_read(world, monkeypatch):
    data, gate, _, _ = world
    from tests.test_connections_aware import google
    data.accounts.extend([{**google('1', 'a@x.test', '2026-12-01'), 'created_by': OWNER.person_id},
                          {**google('2', 'b@x.test', '2026-12-02', status='needs_reconnect'), 'created_by': OWNER.person_id}])
    from services.tenancy import workspace_context
    token = auth._principal.set(OWNER)
    try:
        with workspace_context(WS, role='owner', person_id=OWNER.person_id):
            monkeypatch.setattr('services.tenancy.author_role_now', lambda ws, person: 'owner')
            rows = asyncio.run(abilities.LiveSources().connections(WS))
    finally:
        auth._principal.reset(token)
    got = abilities.connected_accounts(rows)
    assert got['mail'] == ['a@x.test'] and got['needs_reconnecting']['mail'] == ['b@x.test']


# ------------------------------------------------------------------ L1, L3: names

def test_l1_a_saved_key_is_named_as_the_keys_window_names_it(world):
    data, _, _, get = world
    data.keys.extend([{'name': name, 'status': 'ok', 'hint': '...1234', 'updated_at': '2026-12-12T12:00:00Z'}
                      for name in ('ANTHROPIC_API_KEY', 'OPENAI_API_KEY', 'TAVILY_API_KEY')])
    got, raw = get('connections.keys')
    by_name = {r['name']: r for r in got['rows']}
    assert set(by_name) == {'Anthropic', 'OpenAI', 'Tavily (web search)'}
    assert by_name['Anthropic']['window'] and by_name['OpenAI']['window'] and not by_name['Tavily (web search)']['window']
    assert '_API_KEY' not in raw


def test_l1_the_registry_names_equal_the_keys_window_names():
    locale = json.loads((ROOT / 'frontend/src/shell/i18n/locales/en.json').read_text(encoding='utf-8'))
    words = look.words()
    for name in words['keys_window']:
        # the window's label is now "<name> API key" (key ws.settings.conn.*): the registry's name is the window's name in it
        assert words['key_names'][name] in locale[f'ws.settings.conn.{name}']


def test_l3_the_chat_names_the_window_as_the_menu_does():
    from services.stated_facts import store as fact_store
    locale = json.loads((ROOT / 'frontend/src/shell/i18n/locales/en.json').read_text(encoding='utf-8'))
    assert fact_store.SOURCE_WORDS['screen'] == f"in {locale['ws.biz.facts']}"
    for text in (json.dumps(look.words()), (ROOT / 'backend/services/agent/read_words_en.json').read_text(encoding='utf-8')):
        assert 'Facts window' not in text


# ------------------------------------------------------------------ the one sentence, by one key in the window and the chat

def test_the_window_and_the_chat_say_the_same_sentence():
    locale = json.loads((ROOT / 'frontend/src/shell/i18n/locales/en.json').read_text(encoding='utf-8'))
    assert locale['ws.conn.ownerOnly'] == OWNER_ONLY == json.loads(
        (ROOT / 'backend/services/brain/data/en.json').read_text(encoding='utf-8'))['connected_accounts.owner_only']
    assert OWNER_ONLY in json.dumps(look.words())
