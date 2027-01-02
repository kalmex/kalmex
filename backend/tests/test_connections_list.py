"""The Connections window is drawn from the connection table itself.

One row per service of a provider that has at least one live tool on this build, each row's lines drawn from the same
abilities table that decides which tools that service gives Kalmex (services/brain/data/abilities.json `connectable`
and `connection_services`). The screen can never promise more or less than Kalmex does: a live tool without its line,
a line without its live tool, a listed service without its words, a "never" line on a service with a tool that acts,
or a service without a live tool on the list, each fails a test here. The words are true for this person and
this account too: whom a service's tools serve and which account Kalmex reads come from the rules the tools run by
(private_account_access.serves, use.chosen), never from a copy. Without a database.
"""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

import pytest

# the lines of the window -> the tools of the chat that do what each says
DOES = {'search_email': ('search_mail',), 'read_email': ('read_mail',), 'draft_message': ('write_draft', 'save_draft'), 'send_email': ('send_draft',),
        'get_calendar': ('get_calendar',), 'get_free_busy': ('get_calendar',), 'add_calendar_block': ('add_calendar_block',)}
# what each line's tools do beside reading, and the words that say so
ACTS = {'search_email': (),
        'read_email': (),
        'draft_message': ('write',),
        'send_email': ('send',),
        'get_calendar': (),
        'get_free_busy': (),
        'add_calendar_block': ('add',)}
SAYS = {'send': ('send', 'sends', 'sent', 'sending'),
        'delete': ('delete', 'deletes', 'deleted', 'remove', 'removes', 'removed'),
        'change': ('change', 'changes', 'changed', 'edit', 'edits', 'edited'),
        'label': ('label', 'labels', 'labelled', 'tag', 'tags'),
        'archive': ('archive', 'archives', 'archived'),
        'move': ('move', 'moves', 'moved'),
        'open': ('open', 'opens', 'opened'),
        'write': ('write', 'writes', 'written', 'draft', 'drafts'),
        'add': ('add', 'adds', 'added', 'book', 'books')}
CONDITIONAL = ('without', 'unless', 'except', 'until', 'only if', 'before', 'after')

ROOT = Path(__file__).resolve().parents[2]
EN = ROOT / 'frontend' / 'src' / 'shell' / 'i18n' / 'locales' / 'en.json'


def words():
    return json.loads(EN.read_text(encoding='utf-8'))


@pytest.fixture(autouse=True)
def signing_key(monkeypatch):
    monkeypatch.setenv('SUPABASE_SERVICE_ROLE_KEY', 'unit-test-service-key')


def listed():
    """{(provider, service): {'tools': [...], 'read_only': bool}} as the Connections window receives them."""
    from services.connectors import registry
    return {(p['provider'], s['key']): s for p in registry.providers() for s in p['services']}


def test_the_list_sends_keys_only_and_the_services_with_their_live_tools(monkeypatch):
    from services.connectors import registry
    monkeypatch.delenv('GOOGLE_OAUTH_CLIENT_ID', raising=False)
    monkeypatch.delenv('GOOGLE_OAUTH_CLIENT_SECRET', raising=False)
    answer = registry.providers()
    for p in answer:
        assert set(p) == {'provider', 'configured', 'revocable', 'services'}
        for s in p['services']:
            assert set(s) == {'key', 'tools', 'read_only', 'serves', 'reads', 'writes', 'asks', 'modes'} and s['tools']
            assert s['serves'] in ('owner', 'everyone') and s['reads'] == [] and s['writes'] is None   # no connection
            assert s['asks'][0] == s['key']
    google = next(p for p in answer if p['provider'] == 'google')
    assert google['configured'] is False
    # the server never names its own settings to a member, nor sends a name or a label in words
    text = json.dumps(answer)
    assert 'GOOGLE_OAUTH' not in text and 'KALMEX_BACKEND_URL' not in text and 'label' not in text
    assert 'problem' not in text and 'Gmail' not in text and 'Google' not in text


def test_a_service_is_listed_only_with_a_live_tool_and_every_live_tool_is_listed():
    from services.brain import abilities
    from services.connectors import registry
    config = abilities.CONFIG
    extends = config['connection_extends']
    assert set(config['connectable']) | set(extends) == set(config['connection_services']),         'every tool a connection makes live or extends names its service'
    # drafts are part of the Gmail row: the draft tool extends mail, with the drafts permission; no row of its own
    assert config['connection_services']['draft_message'] == 'mail' and extends['draft_message'] == 'google'
    assert config['connection_needs'] == {'mail': ['drafts']}
    assert ('google', 'drafts') not in listed() and listed()[('google', 'mail')]['asks'] == ['mail', 'drafts']
    shown = listed()
    for provider, a in registry.ADAPTERS.items():
        live = abilities.connection_tools(provider)
        assert set(live) <= set(a.services), f'{provider}: a tool names a service the adapter does not have'
        for key in a.services:
            if live.get(key):
                assert shown[(provider, key)]['tools'] == live[key]
            else:
                assert (provider, key) not in shown, f'{provider}.{key} has no live tool and must not be listed'
    # every line stands for tools the chat has, live through a connection of that provider
    from services.mind import tools
    assert {name for s in shown.values() for name in s['tools']} == set(DOES)
    assert {name for names in DOES.values() for name in names} <= set(tools.TOOLS)
    for (provider, _), s in shown.items():
        for name in s['tools']:
            assert provider in (config['connectable'].get(name), extends.get(name))


def test_the_table_agrees_with_the_code_that_runs_the_tools():
    """A line that acts is of the kind the chat's own tool is, and what writes a mail goes through the drafts permission
    (google_tools.DRAFTS)."""
    from services.brain import abilities
    from services.connectors import google_tools
    from services.agent import kinds
    from services.mind.actions import MODE
    table = {name: service for service, names in abilities.connection_tools('google').items() for name in names}
    assert set(table) == set(DOES)
    for name in table:
        if kinds.KINDS[abilities.connection_kind(name)].outward:
            assert [MODE[tool] for tool in DOES[name]] == [abilities.connection_kind(name)], name
        else:
            assert abilities.connection_kind(name) == ('draft' if name == 'draft_message' else 'read')
    assert set(google_tools.WRITES) <= set(table) and set(google_tools.WRITES.values()) == {google_tools.DRAFTS}
    assert {n for needs in abilities.CONFIG['connection_needs'].values() for n in needs} == {google_tools.DRAFTS}


def test_every_listed_service_and_live_tool_has_its_words_and_no_word_names_more():
    en = words()
    shown = listed()
    tools_shown = {name for s in shown.values() for name in s['tools']}
    services_shown = {key for (_, key) in shown}
    for (_, key), s in shown.items():
        assert en.get(f'ws.conn.service.{key}', '').strip(), f'ws.conn.service.{key}'
        for name in s['tools']:
            assert en.get(f'ws.conn.tool.{name}', '').strip(), f'a live tool without its line: {name}'
        for name in s['modes']:              # an acting tool says when it runs by itself; switched off, it is not named
            assert en.get('ws.conn.toolAuto.' + name, '').strip(), f'ws.conn.toolAuto.{name}'
    family = lambda head: {k[len(head):] for k in en if k.startswith(head)}
    assert family('ws.conn.tool.') <= tools_shown, f'a line names a tool that is not live: {family("ws.conn.tool.") - tools_shown}'
    acting = {name for s in shown.values() for name in s['modes']}
    assert family('ws.conn.toolAuto.') | family('ws.conn.toolSecond.') <= acting, 'a setting word for a tool that does not act'
    assert family('ws.conn.service.') >= services_shown


def test_a_service_only_reads_when_none_of_its_live_tools_acts():
    from services.mind.actions import AWAY
    for s in listed().values():
        assert s['read_only'] == (not any(tool in AWAY for n in s['tools'] for tool in DOES[n]))
    # Gmail: reads, writes reply drafts and sends an e-mail on an approved card (the send is outward); Calendar adds
    # blocks (outward)
    from services.connectors.google import GMAIL_READ, GoogleAdapter
    assert listed()[('google', 'mail')]['read_only'] is False
    assert listed()[('google', 'calendar')]['read_only'] is False
    assert GoogleAdapter.services['mail'].scopes == (GMAIL_READ,) and GMAIL_READ.endswith('.readonly')


def test_a_line_names_only_the_acts_its_tools_do():
    """A tool's line may name only the acts that tool does (ACTS); a "never" line is never conditional ("without your yes" implies a path that sends) and denies
    only acts no tool of its service does."""
    en = words()
    said = lambda text, act: any(re.search(rf"\b{re.escape(w)}\b", text.lower()) for w in SAYS[act])
    shown = listed()
    for (_, key), s in shown.items():
        done = set()
        for name in s['tools']:
            assert name in ACTS, f'{name}: its acts are not in the list'
            done |= set(ACTS[name])
            for head in ('ws.conn.tool.', 'ws.conn.toolAuto.', 'ws.conn.toolOff.'):
                line = en.get(head + name)
                for act in SAYS if line else ():
                    if act not in ACTS[name]:
                        assert not said(line, act), f'{head}{name} names "{act}", which the tool does not do'
        never = en.get(f'ws.conn.never.{key}')
        if never:
            assert not any(re.search(rf"\b{re.escape(w)}\b", never.lower()) for w in CONDITIONAL), \
                f'ws.conn.never.{key} is conditional: it implies a path that does it'
            for act in done:
                assert not said(never, act), f'ws.conn.never.{key} denies "{act}", which a tool of it does'


@pytest.mark.parametrize('stored, mode', [(None, 'ask'), ({'record': 'ask'}, 'ask'), ({'record': 'auto'}, 'auto'),
                                          ({'record': 'off'}, 'off')])
def test_an_acting_tool_is_listed_with_how_the_settings_let_it_act(stored, mode):
    """The calendar block's line follows the business's setting for its kind (Change records): the list sends
    the mode the tool runs under now, from the same settings the tool's gate reads (kinds.effective_modes)."""
    from services.connectors import registry
    from services.mind.actions import MODE
    google = next(p for p in registry.providers([], stored) if p['provider'] == 'google')
    by_key = {s['key']: s for s in google['services']}
    assert by_key['calendar']['modes'] == {'add_calendar_block': mode}
    # the Gmail row's one acting tool is the send, whose kind has no automatic mode: it is never listed as automatic
    assert by_key['mail']['modes'] == {'send_email': 'ask'}
    assert MODE['add_calendar_block'] == 'record' and MODE['send_draft'] == 'send'


def test_every_provider_and_service_the_backend_declares_has_its_name_in_the_words_file():
    en = words()
    folder = ROOT / 'backend' / 'services' / 'connectors'
    for f in folder.glob('*.py'):
        src = f.read_text(encoding='utf-8')
        for key in re.findall(r"^\s+provider = '(\w+)'", src, re.M):
            assert en.get(f'ws.conn.provider.{key}', '').strip(), f'ws.conn.provider.{key}'
        for key in re.findall(r"Service\('(\w+)'", src):
            assert en.get(f'ws.conn.service.{key}', '').strip(), f'ws.conn.service.{key}'


# ------------------------------------------------------------------ Connect with no name: named after the account

class FakeStore:
    def __init__(self, existing=()):
        self.rows = {r['id']: dict(r) for r in existing}
        self.begun = []
        self.renamed = []

    def begin(self, ws, provider, label, services, scopes, state_hash, connection_id=None, login_hint=None):
        self.begun.append({'label': label, 'services': list(services), 'scopes': list(scopes)})
        return 'attempt-1'

    def row(self, ws, cid):
        return self.rows.get(cid)

    def rename(self, ws, cid, label):
        if any(r['label'] == label and r['id'] != cid for r in self.rows.values()):
            raise RuntimeError('connection_label_taken: another connection of this business has that name')
        self.rows[cid]['label'] = label
        self.renamed.append(label)


def _configured(monkeypatch):
    monkeypatch.setenv('GOOGLE_OAUTH_CLIENT_ID', 'cid')
    monkeypatch.setenv('GOOGLE_OAUTH_CLIENT_SECRET', 'secret')
    monkeypatch.setenv('KALMEX_BACKEND_URL', 'https://backend.example')


def test_connect_needs_no_name_and_goes_straight_to_the_sign_in_for_that_service(monkeypatch):
    from services.connectors import flow, store
    _configured(monkeypatch)
    fake = FakeStore()
    monkeypatch.setattr(store, 'begin', fake.begin)
    ws = '0f0e0d0c-0b0a-4908-8706-050403020100'
    r = flow.start(ws, 'google', '', ['mail'])
    assert r['authorize_url'].startswith('https://accounts.google.com/') and 'gmail.readonly' in r['authorize_url']
    assert 'calendar' not in r['authorize_url'] and 'select_account' in r['authorize_url']
    begun = fake.begun[-1]
    assert begun['services'] == ['mail'] and re.fullmatch(r'google:[0-9a-f]{16}', begun['label'])
    # a name the person gives is still kept (the backend can store a label; the window never asks for one)
    assert flow.start(ws, 'google', 'Sales mailbox', ['mail'])['label'] == 'Sales mailbox'


def test_the_router_takes_a_start_without_a_name():
    from routers.connections import Start
    assert Start(provider='google', services=['mail']).label == ''


@pytest.mark.parametrize('taken, expected', [((), 'owner@example.com'), (('owner@example.com',), 'owner@example.com (2)')])
def test_a_new_connection_started_without_a_name_is_named_after_its_account(monkeypatch, taken, expected):
    from services.connectors import flow, store
    state = flow.new_state('0f0e0d0c-0b0a-4908-8706-050403020100')
    provisional = flow.unnamed('google', state)
    fake = FakeStore([{'id': 'c1', 'provider': 'google', 'label': provisional}]
                     + [{'id': f'o{i}', 'provider': 'google', 'label': n} for i, n in enumerate(taken)])
    monkeypatch.setattr(store, 'row', fake.row)
    monkeypatch.setattr(store, 'rename', fake.rename)
    flow._named_after_account('ws', 'c1', provisional, 'owner@example.com')
    assert fake.rows['c1']['label'] == expected


def test_a_renewed_or_named_connection_keeps_its_name(monkeypatch):
    from services.connectors import flow, store
    state = flow.new_state('0f0e0d0c-0b0a-4908-8706-050403020100')
    fake = FakeStore([{'id': 'c1', 'provider': 'google', 'label': 'Sales mailbox'}])
    monkeypatch.setattr(store, 'row', fake.row)
    monkeypatch.setattr(store, 'rename', fake.rename)
    flow._named_after_account('ws', 'c1', flow.unnamed('google', state), 'owner@example.com')
    assert fake.rows['c1']['label'] == 'Sales mailbox' and not fake.renamed


# ------------------------------------------------------------------ true for this person and this account

W = '0f0e0d0c-0b0a-4908-8706-050403020100'


def _account(cid, minute):
    return {'id': cid, 'provider': 'google', 'label': cid[-1] + '@example.test', 'account_name': cid[-1] + '@example.test',
            'services': ['mail', 'drafts', 'calendar'], 'status': 'connected', 'failures': 0,
            'created_at': f'2026-12-01T10:0{minute}:00Z'}


def test_every_google_service_is_behind_the_one_door():
    """The services the window marks 'owner' are the services whose tools go through google_tools.allowed, and the
    door judges the run's author: a person named by a caller that is not the run's author is refused."""
    from services import private_account_access as pa
    from services.connectors import google_tools
    from services.tenancy import workspace_context
    assert {key for (_, key) in listed()} | {google_tools.DRAFTS} <= pa.OWNER_ONLY_SERVICES
    assert {key for (_, key), s in listed().items() if s['serves'] == 'owner'} == {key for (_, key) in listed()}
    for role in ('owner', 'admin', 'member', None):
        assert pa.serves(role) is (role == 'owner')
    with workspace_context(W, 'member', 'p-member'):
        with pytest.raises(PermissionError):
            pa.require_owner(W, 'mailbox', person_id='p-owner')       # a member's run naming the owner


def test_the_accounts_the_window_names_are_the_ones_the_tools_use():
    """`reads` and `writes` come from google_tools.read_from and write_to, the rules the tools run by."""
    from services.connectors import google_tools, registry
    rows = [_account('first', 1), dict(_account('second', 2), status='needs_reconnect')]
    google = next(p for p in registry.providers(rows) if p['provider'] == 'google')
    by_key = {s['key']: s for s in google['services']}
    for key in ('mail', 'calendar'):
        assert by_key[key]['reads'] == [r['id'] for r in google_tools.read_from(rows, key)] == ['first', 'second']
    assert by_key['calendar']['writes'] == google_tools.write_to(rows, 'calendar')['id'] == 'first'
    # the one acting tool of the Gmail row is the send: it writes to the account the drafts permission names
    assert by_key['mail']['writes'] == google_tools.write_to(rows, google_tools.DRAFTS)['id'] == 'first'
    assert all(s['reads'] == [] and s['writes'] is None for s in next(
        p for p in registry.providers([]) if p['provider'] == 'google')['services'])


@pytest.mark.parametrize('role, owner', [('owner', True), ('admin', False), ('member', False)])
def test_the_list_says_whether_the_asker_is_one_the_owner_only_tools_serve(monkeypatch, role, owner):
    from routers import connections as route
    from services.auth import Principal
    from services.connectors import flow, store
    monkeypatch.setattr(store, 'rows', lambda ws, provider=None: [])
    monkeypatch.setattr(flow, 'flag_on', lambda ws: True)
    who = Principal(person_id='p', access_token='t', workspace_id='ws', role=role)
    answer = asyncio.run(route.list_connections(workspace='ws', who=who))
    assert answer['owner'] is owner and answer['can_change'] is (role != 'member')
