"""S18.315 (M4): who sees which connected account, proved live: a real database, PostgREST, the real routes and the
Google stand-in. For an owner, an admin, a member and a person of two businesses: the window's route, `look`, the
abilities block (in a request and in background work), the system check, and the bytes the model reads.

The rule: an owner sees every account; an admin the accounts they connected themselves; everyone else none. The reason
anybody sees less is always the one fixed answer `owner_only`, whether or not an account exists. Nothing here uses a
real model."""
from __future__ import annotations

import asyncio
import json
import uuid

import psycopg
import pytest

from db.tests import connections_helpers as h
from db.tests.test_connections import closed_network, google, new_business  # noqa: F401 - fixtures

SENTENCE = 'Only an owner sees which accounts are connected.'
ITEMS = {'connections.accounts': 'list', 'connections.keys': 'list'}
PLANTED_ERROR = 'PLANTED-ERROR-TEXT-8472'
PLANTED_KEY = 'sk-planted-value-for-live-8472'


class In:
    """Run code as this person's request: the real gate's principal, client and context."""

    def __init__(self, person, ws):
        self.p, self.ws = person, ws

    def __enter__(self):
        from services import auth, supabase_client as db
        from services.tenancy import workspace_context
        self.who = auth.authenticate_sync(self.p.token, self.ws)
        self.t = auth._principal.set(self.who)
        self.a = db.request_access(db.RequestAccess(self.p.token, self.who.workspace_id, 'live-test'))
        self.a.__enter__()
        self.c = workspace_context(self.who.workspace_id, self.who.role, self.who.person_id)
        self.c.__enter__()
        return self.who

    def __exit__(self, *_):
        from services import auth
        self.c.__exit__(None, None, None)
        self.a.__exit__(None, None, None)
        auth._principal.reset(self.t)


def looked(person, ws, item):
    from services.registry import look
    from services.supabase_client import get_supabase
    with In(person, ws):
        got = look.run({'item': item, 'op': ITEMS[item]}, look.Context(client=get_supabase(), workspace_id=ws))
        return json.loads(got.content), got.content


def accounts_block(person, ws, *, request=True):
    """What the model reads of the connected accounts (the `<connected_accounts>` block), in a request or in work."""
    from services.brain import abilities
    abilities.CACHE.invalidate()
    if request:
        with In(person, ws):
            rows = asyncio.run(abilities.build(ws, person.user_id))
    else:
        with h.as_job(ws, author=person.user_id):
            rows = asyncio.run(abilities.build(ws, person.user_id, chat=False))
    return rows.accounts


def role(s, ws, person, value):
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s,%s,%s) '
                  'on conflict (workspace_id, user_id) do update set role = excluded.role', (ws, person.user_id, value))


def sql(s, query, *args):
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        cur = c.execute(query, args)
        return cur.fetchall() if cur.description else None


def check_line(s, person, ws):
    got = s.call('POST', '/system-check/run', person.token, ws)
    assert got.status_code == 200, got.text
    return next(r for r in got.json() if r['key'] == 'connections'), got.text


@pytest.fixture(scope='module')
def world(app_stack, google):
    s = app_stack
    owner, ws = new_business(s, google, 'Settings live A')
    admin, member, two = s.sign_up(), s.sign_up(), s.sign_up()
    ws_two = s.new_workspace(two, 'Settings live B')
    h.enable(s, ws_two)
    for person, value in ((admin, 'admin'), (member, 'member'), (two, 'member')):
        role(s, ws, person, value)
    emails = {name: f'{name}-{uuid.uuid4().hex[:6]}@example.test' for name in ('main', 'old', 'adm')}
    for email in emails.values():
        h.account(google, email)
    main, _ = h.connect(s, owner, ws, google, 'Main mailbox', ['mail', 'calendar'], emails['main'])
    old, _ = h.connect(s, owner, ws, google, 'Old mailbox', ['mail'], emails['old'])
    adm, _ = h.connect(s, admin, ws, google, 'Admin box', ['mail'], emails['adm'])
    ids = {'main': main.json()['connection']['id'], 'old': old.json()['connection']['id'],
           'adm': adm.json()['connection']['id']}
    sql(s, "update public.kalmex_connections set status='needs_reconnect', status_reason='revoked_or_expired', "
           "status_detail=%s where id=%s", PLANTED_ERROR, ids['old'])
    saved = s.call('PUT', '/workspace/connections', owner.token, ws,
                   json={'values': {'ANTHROPIC_API_KEY': PLANTED_KEY, 'TAVILY_API_KEY': 'tavily-planted-' + '4455'}})
    assert saved.status_code == 200, saved.text
    tokens = [t['value'] for e in emails.values() for t in h.tokens_of(google, e)]
    return dict(s=s, ws=ws, ws_two=ws_two, owner=owner, admin=admin, member=member, two=two, emails=emails, ids=ids,
                tokens=tokens)


def secrets_of(w, *, own=()):
    """Everything an account a person may not see would give away."""
    hidden = [w['emails'][k] for k in ('main', 'old')] + ['Main mailbox', 'Old mailbox', w['ids']['main'], w['ids']['old'],
                                                          PLANTED_ERROR, PLANTED_KEY, 'tavily-planted-' + '4455', 'googleapis']
    return [x for x in hidden + w['tokens'] if x not in own]


def test_the_owner_sees_every_account_and_the_one_that_needs_reconnecting(world):
    w = world
    s, owner, ws = w['s'], w['owner'], w['ws']
    window = s.call('GET', '/connections', owner.token, ws).json()
    assert {c['account_name'] for c in window['connections']} == set(w['emails'].values())
    assert window['reason'] is None
    body, raw = looked(owner, ws, 'connections.accounts')
    assert body['recorded'] and len(body['rows']) == 3 and 'only' not in body
    assert not [t for t in w['tokens'] + [PLANTED_ERROR, PLANTED_KEY, w['ids']['main']] if t in raw]
    for request in (True, False):
        block = accounts_block(owner, ws, request=request)
        assert sorted(block['mail']) == sorted([w['emails']['main'], w['emails']['adm']])
        assert block['needs_reconnecting'] == {'mail': [w['emails']['old']]}          # M2: both are named
        assert 'not_shown' not in block
    line, _ = check_line(s, owner, ws)
    assert line['state'] == 'failed' and line['providers'] == ['google'] and 'code' not in line
    assert line['reasons'] == ['revoked_or_expired']
    assert s.call('GET', '/metrics/connections.connected', owner.token, ws).json()['value'] == 2


def test_an_admin_sees_and_may_change_only_the_account_they_connected(world):
    w = world
    s, admin, owner, ws = w['s'], w['admin'], w['owner'], w['ws']
    window = s.call('GET', '/connections', admin.token, ws).json()
    assert [c['account_name'] for c in window['connections']] == [w['emails']['adm']]
    assert window['reason'] == 'owner_only' and window['can_change'] is True
    body, raw = looked(admin, ws, 'connections.accounts')
    assert [r['label'] for r in body['rows']] == [w['emails']['adm']] and body['only'] == 'yours'
    assert not [x for x in secrets_of(w, own=(w['emails']['adm'],)) if x in raw]
    for request in (True, False):
        block = accounts_block(admin, ws, request=request)
        assert block['mail'] == [w['emails']['adm']] and block['not_shown'] == SENTENCE and 'needs_reconnecting' not in block
    line, text = check_line(s, admin, ws)
    assert line == {'key': 'connections', 'state': 'failed', 'action': 'connections', 'words': 'Connections', 'code': 'owner_look'}
    assert 'google' not in json.dumps(line) and 'revoked' not in text
    # the owner's accounts answer by id exactly as an id that does not exist
    missing = str(uuid.uuid4())
    for method, path, extra in (('PATCH', '/connections/{}', {'json': {'label': 'Taken over'}}),
                                ('DELETE', '/connections/{}', {}), ('POST', '/connections/{}/reconnect', {}),
                                ('POST', '/connections/{}/check', {})):
        hidden = s.call(method, path.format(w['ids']['main']), admin.token, ws, **extra)
        none = s.call(method, path.format(missing), admin.token, ws, **extra)
        assert (hidden.status_code, hidden.json()) == (none.status_code, none.json()) == (404, {'detail': 'not_found', 'code': 'not_found'})
    assert s.call('PATCH', f"/connections/{w['ids']['adm']}", admin.token, ws, json={'label': 'Mine'}).json()[
        'connection']['label'] == 'Mine'
    assert s.call('POST', f"/connections/{w['ids']['adm']}/check", admin.token, ws).status_code == 200
    owner_view = s.call('GET', '/connections', owner.token, ws).json()['connections']
    assert 'Main mailbox' in [c['label'] for c in owner_view]          # nothing of the owner's was touched


@pytest.mark.parametrize('who', ['member', 'two'])
def test_a_member_and_a_person_of_two_businesses_get_one_fixed_answer_and_no_byte_of_an_account(world, who):
    w = world
    s, person, ws = w['s'], w[who], w['ws']
    window = s.call('GET', '/connections', person.token, ws)
    assert window.status_code == 200 and window.json()['connections'] == [] and window.json()['reason'] == 'owner_only'
    assert not [x for x in secrets_of(w) if x in window.text]
    for item in ITEMS:
        body, raw = looked(person, ws, item)
        assert not [x for x in secrets_of(w) if x in raw and x != PLANTED_KEY], (item, raw)
    body, _ = looked(person, ws, 'connections.accounts')
    assert body['recorded'] is False and body['why'] == 'owner_only'
    for request in (True, False):
        block = accounts_block(person, ws, request=request)
        assert block == {'not_shown': SENTENCE}
        assert not [x for x in secrets_of(w) if x in json.dumps(block)]
    line, text = check_line(s, person, ws)
    assert line == {'key': 'connections', 'state': 'failed', 'action': 'connections', 'words': 'Connections', 'code': 'owner_look'}
    assert not [x for x in secrets_of(w) if x in text] and 'google' not in json.dumps(line)
    assert s.call('GET', '/metrics/connections.connected', person.token, ws).json()['state'] == 'not_available'
    assert s.call('POST', f"/connections/{w['ids']['main']}/check", person.token, ws).status_code == 404


def test_the_answer_is_the_same_when_no_account_exists(world, app_stack, google):
    s = app_stack
    owner, ws = new_business(s, google, 'Settings live empty')
    member = s.sign_up()
    role(s, ws, member, 'member')
    empty = s.call('GET', '/connections', member.token, ws).json()
    assert empty['connections'] == [] and empty['reason'] == 'owner_only'
    assert looked(member, ws, 'connections.accounts')[0]['why'] == 'owner_only'
    assert accounts_block(member, ws) == {'not_shown': SENTENCE}
    # the owner of a business with nothing connected hears "nothing recorded", which is true
    assert looked(owner, ws, 'connections.accounts')[0]['why'] == 'none'
    assert s.call('GET', '/connections', owner.token, ws).json()['reason'] is None


def test_a_person_of_two_businesses_is_an_owner_only_where_they_own(world):
    w = world
    s, two = w['s'], w['two']
    assert s.call('GET', '/connections', two.token, w['ws_two']).json()['reason'] is None
    body, _ = looked(two, w['ws_two'], 'connections.accounts')
    assert body['why'] == 'none'                      # theirs, with nothing connected
    assert accounts_block(two, w['ws_two']) == {}


def test_keys_are_named_as_the_keys_window_names_them_and_show_no_value(world):
    w = world
    for person in (w['owner'], w['member']):
        body, raw = looked(person, w['ws'], 'connections.keys')
        names = {r['name']: r for r in body['rows']}
        assert set(names) == {'Anthropic', 'Tavily (web search)'} and names['Anthropic']['window'] is True
        assert names['Tavily (web search)']['window'] is False
        assert PLANTED_KEY not in raw and 'tavily-planted-' + '4455' not in raw and '_API_KEY' not in raw


def test_a_role_change_takes_effect_on_the_next_read_in_a_request_and_in_work(world):
    w = world
    s, ws, owner, member = w['s'], w['ws'], w['owner'], w['member']
    try:
        role(s, ws, member, 'owner')
        role(s, ws, owner, 'member')
        assert looked(owner, ws, 'connections.accounts')[0]['why'] == 'owner_only'
        assert accounts_block(owner, ws) == {'not_shown': SENTENCE} == accounts_block(owner, ws, request=False)
        assert len(looked(member, ws, 'connections.accounts')[0]['rows']) == 3
        assert 'not_shown' not in accounts_block(member, ws, request=False)
    finally:
        role(s, ws, owner, 'owner')
        role(s, ws, member, 'member')
