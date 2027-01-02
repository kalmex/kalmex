"""What a person may see of the business's accounts, keys, answer rules and sign-in, in its window and in what the chat is told: with fake
stores and request principals."""
from dataclasses import replace
from datetime import date
import json
from types import SimpleNamespace

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
import pytest

from routers import account_security, connections, facts, workspace_settings
from services import auth, business_context, connections as key_settings, private_account_access, vault
from services.brain import abilities
from services.connectors import store as account_store
from services.registry import reads
from services.stated_facts import store as fact_store
from services.tenancy import workspace_context
from tests.test_connections_aware import google

WS = 'business-a'
OWNER = auth.Principal('owner-a', 'fake-session', WS, 'owner')
MEMBER = auth.Principal('member-a', 'fake-session-2', WS, 'member')
OTHER = auth.Principal('owner-b', 'fake-session-3', 'business-b', 'owner')
TOKEN = 'fake-provider-token-for-test'
KEY = 'planted-api-' + 'key-for-test-8472'
RECOVERY = 'planted-recovery-code-for-test'
TODAY = date(2026, 12, 12)


class Store:
    def __init__(self):
        self.accounts = []
        self.keys = []
        self.facts = fact_store.Facts()
        self.unavailable = set()

    def read(self, key, ws):
        if key in self.unavailable:
            raise RuntimeError('fake store unavailable')
        return getattr(self, key) if ws == WS else []


@pytest.fixture
def world(monkeypatch):
    data = Store()
    gate = SimpleNamespace(who=OWNER)
    app = FastAPI()
    for module in (connections, workspace_settings, account_security, facts):
        app.include_router(module.router)
    db = SimpleNamespace(rpc=lambda name, params: SimpleNamespace(execute=lambda: SimpleNamespace(data=forget(name, params))))

    def forget(name, params):
        """The forget path's database functions (begin, the scan's reads, finish) as one stand-in: the fact leaves
        the fake store at begin."""
        if name == 'kalmex_fact_forget_begin':
            data.facts[:] = [row for row in data.facts if row['id'] != params['p_fact']]
            return 'forget-1'
        return {'kalmex_fact_forget_finish': {'removed': True}, 'kalmex_forget_hide': {'hidden': 0}}.get(name, [])

    @app.middleware('http')
    async def signed_in(request: Request, call_next):
        token = auth._principal.set(gate.who)
        try:
            return await call_next(request)
        finally:
            auth._principal.reset(token)

    def rename(ws, cid, label):
        assert ws == WS
        next(row for row in data.accounts if row['id'] == cid).update(label=label)

    def save(values, ws, person):
        assert ws == WS and person == OWNER.person_id
        data.keys[:] = [{'name': key, 'status': 'ok', 'hint': vault.hint(value),
                         'updated_at': '2026-12-12T12:00:00Z', 'ciphertext': value}
                        for key, value in values.items()]
        return {'changed': list(values)}

    def select_rows(ws, provider=None, *, client=None):
        return data.read('accounts', ws)

    def list_facts(_client, viewer, **_):
        return fact_store.Facts(data.read('facts', viewer.workspace_id))

    monkeypatch.setattr('services.supabase_client.get_supabase', lambda: db)
    monkeypatch.setattr(connections, '_modes', lambda ws: None)
    monkeypatch.setattr(account_store, 'rows', select_rows)
    monkeypatch.setattr(account_store, 'row',
                        lambda ws, cid: next((r for r in select_rows(ws) if r['id'] == cid), None))
    monkeypatch.setattr(account_store, 'rename', rename)
    monkeypatch.setattr(key_settings, 'set_values', save)
    monkeypatch.setattr(vault, 'listing', lambda ws, names=None, **_: data.read('keys', ws))
    monkeypatch.setattr(vault, 'configured', lambda: True)
    monkeypatch.setattr('services.workspace_settings.load', lambda ws: SimpleNamespace(connections={}))
    monkeypatch.setattr(fact_store, 'read', list_facts)
    monkeypatch.setattr(facts, '_db', lambda: db)
    monkeypatch.setattr(facts, '_my_threads', lambda who: set())
    monkeypatch.setattr(business_context, 'read', lambda *a: SimpleNamespace(today=lambda: TODAY))

    with TestClient(app) as api:
        yield data, gate, api


def told(who, workspace=WS):
    """The accounts as the chat is told them for this person (services/brain/abilities.py)."""
    token = auth._principal.set(who)
    try:
        with workspace_context(workspace, role=who.role, person_id=who.person_id):
            return abilities.connected_accounts(abilities._connections(workspace), owner=private_account_access.serves(who.role))
    finally:
        auth._principal.reset(token)


def account(by=OWNER.person_id, cid='conn-a', label='Old label'):
    return {**google(cid, label, '2026-12-12', ('mail',)), 'account_name': '', 'created_by': by,
            'account_id': 'private-provider-id', 'status_detail': TOKEN, 'access_token': TOKEN}


def rule(person, quote, *, shared=False):
    return {'id': person, 'person_id': person, 'user_id': WS, 'scope': 'personal', 'shared': shared,
            'status': 'active', 'subject': fact_store.STYLE_SUBJECT['chat'],
            'source_quote': quote, 'label': 'Answer style', 'value': quote}


def test_accounts_rename_window_and_chat_share_the_read(world, monkeypatch):
    data, _, api = world
    calls = []
    reader = reads.connections_accounts

    def shared(client, ws, **kwargs):
        calls.append(ws)
        return reader(client, ws, **kwargs)
    monkeypatch.setattr(reads, 'connections_accounts', shared)
    data.accounts.append(account())
    response = api.patch('/connections/conn-a', json={'label': 'New label'})
    assert response.status_code == 200, response.text
    window = api.get('/connections')
    assert window.status_code == 200, window.text
    row, = window.json()['connections']
    assert row['label'] == 'New label' and told(OWNER) == {'mail': ['New label']}
    assert calls == [WS, WS]
    assert 'access_token' not in window.text and 'private-provider-id' not in window.text


def test_a_saved_key_is_shown_by_its_last_characters_only(world):
    data, gate, api = world
    name = 'ANTHROPIC_API_KEY'
    saved = api.put('/workspace/connections', json={'values': {name: KEY}})
    assert saved.status_code == 200, saved.text
    window = api.get('/workspace/connections')
    assert window.status_code == 200, window.text
    item = next(i for i in window.json()['connections'] if i['name'] == name)
    assert item['set'] and item['value_hint'] == vault.hint(KEY) and window.json()['can_change'] is True
    assert KEY not in saved.text + window.text and data.keys[0]['ciphertext'] == KEY
    gate.who = MEMBER
    member = api.get('/workspace/connections')
    assert KEY not in member.text and member.json().get('can_change') is not True


def test_answer_rules_are_personal_and_a_forgotten_one_is_gone(world):
    data, gate, api = world
    data.facts.extend([rule(OWNER.person_id, 'At most two sentences.'),
                       rule(MEMBER.person_id, 'Write exactly four words.', shared=True)])
    screen = api.get('/facts?view=mine')
    assert screen.status_code == 200, screen.text
    assert [r['your_words'] for r in screen.json()['answer_rules']] == ['At most two sentences.']
    gate.who = MEMBER
    member = api.get('/facts?view=mine')
    assert [r['your_words'] for r in member.json()['answer_rules']] == ['Write exactly four words.']
    assert 'At most two sentences.' not in member.text
    gate.who = OWNER
    assert api.post(f'/facts/{OWNER.person_id}/erase').status_code == 200
    assert api.get('/facts?view=mine').json()['answer_rules'] == []
    gate.who = MEMBER
    assert api.get('/facts?view=mine').json()['answer_rules'] == member.json()['answer_rules']


def test_security_window_after_two_step_and_recovery_code_change(world, monkeypatch):
    _, gate, api = world
    assert api.get('/account/security').json()['two_step_on'] is False
    gate.who = replace(OWNER, factors=('totp',), aal='aal2', two_step_required=True, recovery_codes_left=1)

    async def save(code, params):
        assert code == 'kalmex_save_recovery_codes'
        assert params['p_hashes'] and all(RECOVERY not in item for item in params['p_hashes'])

    monkeypatch.setenv('KALMEX_LINK_SECRET', 'local-test-signing-fixture')
    monkeypatch.setattr(account_security.sec, 'new_recovery_codes', lambda: [RECOVERY])
    monkeypatch.setattr(account_security, '_rpc', save)
    changed = api.post('/account/two-step/recovery-codes')
    assert changed.status_code == 201 and changed.json()['codes'] == [RECOVERY]
    window = api.get('/account/security')
    assert window.json()['two_step_on'] is True and window.json()['required_here'] is True
    assert RECOVERY not in window.text


def test_a_store_that_can_not_be_read_is_never_shown_as_empty(world):
    """Nothing saved and not readable are two answers."""
    data, _, api = world
    assert api.get('/connections').json()['connections'] == [] and api.get('/facts?view=mine').json()['answer_rules'] == []
    data.unavailable.update(('accounts', 'facts', 'keys'))
    for path in ('/connections', '/facts?view=mine', '/workspace/connections'):
        with pytest.raises(RuntimeError):
            api.get(path)


def test_private_connections_are_absent_from_window_check_and_chat(world, monkeypatch):
    data, gate, api = world
    data.accounts.append(account())
    gate.who = MEMBER
    response = api.get('/connections')
    assert response.status_code == 200 and response.json()['connections'] == []
    assert 'conn-a' not in response.text and 'Old label' not in response.text
    assert api.post('/connections/conn-a/check').status_code == 404
    monkeypatch.setattr('services.tenancy.author_role_now', lambda workspace, person: MEMBER.role)
    token = auth._principal.set(OWNER)              # work of a member that runs while the owner is signed in reads as the member
    try:
        with workspace_context(WS, role=MEMBER.role, person_id=MEMBER.person_id):
            assert abilities.connected_accounts(abilities._connections(WS)) == {}
        with workspace_context(WS, role=OWNER.role, person_id=OWNER.person_id):
            assert abilities.connected_accounts(abilities._connections(WS)) == {'mail': ['Old label']}
    finally:
        auth._principal.reset(token)


def test_an_owner_of_another_business_is_told_nothing_of_this_one(world, monkeypatch):
    data, _, _ = world
    data.accounts.append(account())
    monkeypatch.setattr('services.tenancy.author_role_now', lambda workspace, person: 'owner' if (workspace, person) == (WS, OWNER.person_id) else None)
    assert 'Old label' not in json.dumps(told(OTHER))
    assert told(OTHER, 'business-b') == {}
