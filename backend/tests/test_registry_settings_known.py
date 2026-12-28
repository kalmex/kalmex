"""Screen and model parity with fake stores and request principals."""
import asyncio
from dataclasses import replace
from datetime import date
import json
from types import SimpleNamespace

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
import pytest

from routers import account_security, connections, facts, workspace_settings
from services import auth, business_context, connections as key_settings, vault
from services.brain import abilities
from services.connectors import store as account_store
from services.registry import look, reads
from services.stated_facts import store as fact_store
from tests.test_connections_aware import google

WS = 'business-a'
OWNER = auth.Principal('owner-a', 'fake-session', WS, 'owner')
MEMBER = auth.Principal('member-a', 'fake-session-2', WS, 'member')
OTHER = auth.Principal('owner-b', 'fake-session-3', 'business-b', 'owner')
TOKEN = 'fake-provider-token-for-test'
KEY = 'planted-api-' + 'key-for-test-8472'
RECOVERY = 'planted-recovery-code-for-test'
TODAY = date(2026, 12, 12)
ITEMS = {
    'connections.accounts': 'list',
    'connections.keys': 'list',
    'settings.answer_rules': 'list',
    'settings.security': 'one',
}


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
    monkeypatch.setattr('services.metrics_catalog.get_supabase', lambda: db)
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
    monkeypatch.setattr('services.stated_facts.mode', lambda ws: 'automatic')

    def get(item, *, who=None, workspace=None, reader='conversation'):
        who = who or gate.who
        token = auth._principal.set(who)
        try:
            got = look.run({'item': item, 'op': ITEMS[item]}, look.Context(
                client=db, workspace_id=workspace or who.workspace_id, reader=reader))
            assert not got.is_error, got.content
            return json.loads(got.content), got.content
        finally:
            auth._principal.reset(token)

    with TestClient(app) as api:
        yield data, gate, api, get


def account(by=OWNER.person_id, cid='conn-a', label='Old label'):
    return {**google(cid, label, '2026-12-12', ('mail',)), 'account_name': '', 'created_by': by,
            'account_id': 'private-provider-id', 'status_detail': TOKEN, 'access_token': TOKEN}


def rule(person, quote, *, shared=False):
    return {'id': person, 'person_id': person, 'user_id': WS, 'scope': 'personal', 'shared': shared,
            'status': 'active', 'subject': fact_store.STYLE_SUBJECT['chat'],
            'source_quote': quote, 'label': 'Answer style', 'value': quote}


def test_accounts_rename_window_and_lookup_share_the_read(world, monkeypatch):
    data, _, api, get = world
    calls = []
    reader = reads.connections_accounts

    def shared(client, ws, op, **kwargs):
        calls.append(op)
        return reader(client, ws, op, **kwargs)

    monkeypatch.setattr(reads, 'connections_accounts', shared)
    data.accounts.append(account())
    response = api.patch('/connections/conn-a', json={'label': 'New label'})
    assert response.status_code == 200, response.text
    window = api.get('/connections')
    assert window.status_code == 200, window.text
    row, = window.json()['connections']
    got, content = get('connections.accounts')
    assert got['rows'] == [{
        'provider': row['provider'], 'label': row['account_name'] or row['label'],
        'services': row['services'], 'status': row['status'], 'connected_at': row['created_at'],
        'service_states': {name: state['status'] for name, state in row['service_states'].items()},
    }]
    assert got['rows'][0]['label'] == 'New label'
    assert calls == ['screen', 'list']
    assert all(value not in content for value in (TOKEN, 'private-provider-id', *row['scopes']))


def test_keys_save_window_and_lookup_only_show_the_hint(world):
    data, _, api, get = world
    name = 'ANTHROPIC_API_KEY'
    saved = api.put('/workspace/connections', json={'values': {name: KEY}})
    assert saved.status_code == 200, saved.text
    window = api.get('/workspace/connections')
    assert window.status_code == 200, window.text
    item = next(i for i in window.json()['connections'] if i['name'] == name)
    assert item['set']
    rows, content = get('connections.keys')
    assert rows['rows'] == [{'name': 'Anthropic', 'window': True, 'last_characters': item['value_hint'].removeprefix('...'),
                             'saved_at': item['updated_at'], 'can_change': window.json()['can_change'],
                             'change_roles': ['owner', 'admin']}]
    assert KEY not in content and data.keys[0]['ciphertext'] == KEY
    member, _ = get('connections.keys', who=MEMBER)
    assert member['rows'][0]['can_change'] is False


def test_answer_rules_forget_window_and_lookup_are_personal(world):
    data, gate, api, get = world
    data.facts.extend([rule(OWNER.person_id, 'At most two sentences.'),
                       rule(MEMBER.person_id, 'Write exactly four words.', shared=True)])
    screen = api.get('/facts?view=mine')
    assert screen.status_code == 200, screen.text
    got, content = get('settings.answer_rules')
    assert got['rows'] == screen.json()['answer_rules']
    assert got['rows'][0]['your_words'] == 'At most two sentences.'
    assert 'Write exactly four words.' not in content
    member, member_content = get('settings.answer_rules', who=MEMBER)
    assert member['rows'][0]['your_words'] == 'Write exactly four words.'
    assert 'At most two sentences.' not in member_content
    assert api.post(f'/facts/{OWNER.person_id}/erase').status_code == 200
    assert api.get('/facts?view=mine').json()['answer_rules'] == []
    assert get('settings.answer_rules')[0]['why'] == 'none'
    gate.who = MEMBER
    assert api.get('/facts?view=mine').json()['answer_rules'] == member['rows']


def test_security_window_after_two_step_and_recovery_code_change(world, monkeypatch):
    _, gate, api, get = world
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
    window = api.get('/account/security').json()
    got, content = get('settings.security')
    assert got['row'] == {k: window[k] for k in ('two_step_on', 'required_here')} == {
        'two_step_on': True, 'required_here': True}
    assert RECOVERY not in content and 'recovery_codes' not in content and 'totp' not in content


@pytest.mark.parametrize(('item', 'store'), [
    ('connections.accounts', 'accounts'), ('connections.keys', 'keys'), ('settings.answer_rules', 'facts'),
])
def test_empty_is_none_and_failed_store_is_unavailable(world, item, store):
    data, _, _, get = world
    empty, _ = get(item)
    assert empty['recorded'] is False and empty['why'] == 'none' and 'rows' not in empty
    data.unavailable.add(store)
    failed, _ = get(item)
    assert failed['recorded'] is False and failed['why'] == 'unavailable' and 'rows' not in failed


def test_security_read_failure_is_unavailable(world, monkeypatch):
    _, _, _, get = world

    def unavailable(who):
        raise RuntimeError('fake sign-in state unavailable')

    monkeypatch.setattr(auth, 'two_step_required_for', unavailable)
    got, _ = get('settings.security')
    assert got['recorded'] is False and got['why'] == 'unavailable' and 'row' not in got


def test_private_connections_are_absent_from_window_check_abilities_and_lookup(world, monkeypatch):
    data, gate, api, get = world
    data.accounts.append(account())
    gate.who = MEMBER
    response = api.get('/connections')
    assert response.status_code == 200 and response.json()['connections'] == []
    assert 'conn-a' not in response.text and 'Old label' not in response.text
    assert api.post('/connections/conn-a/check').status_code == 404
    got, raw = get('connections.accounts')
    assert got['why'] == 'owner_only' and 'count' not in got and 'Old label' not in raw
    from services import metrics_catalog
    from services.tenancy import workspace_context

    monkeypatch.setattr('services.tenancy.author_role_now', lambda workspace, person: MEMBER.role)
    token = auth._principal.set(OWNER)
    try:
        with workspace_context(WS, role=MEMBER.role, person_id=MEMBER.person_id):
            assert abilities.connected_accounts(asyncio.run(abilities.LiveSources().connections(WS))) == {}
        with workspace_context(WS, role=OWNER.role, person_id=OWNER.person_id):
            assert abilities.connected_accounts(asyncio.run(abilities.LiveSources().connections(WS))) == {
                'mail': ['Old label']}
    finally:
        auth._principal.reset(token)
    with workspace_context(WS, role=MEMBER.role, person_id=MEMBER.person_id):
        result = metrics_catalog.read('connections.connected', WS)
    assert result['state'] == 'not_available' and 'value' not in result
    with workspace_context(WS, role=OWNER.role, person_id=OWNER.person_id):
        assert metrics_catalog.read('connections.connected', WS)['value'] == 1


@pytest.mark.parametrize('item', ITEMS)
def test_other_business_and_background_reads_disclose_nothing(world, item):
    data, _, _, get = world
    data.accounts.append(account())
    data.facts.append(rule(OWNER.person_id, 'Only use one line.'))
    unauthorized, _ = get(item, who=OTHER, workspace=WS)
    background, _ = get(item, reader='work')
    assert unauthorized['why'] == background['why'] == 'none'
