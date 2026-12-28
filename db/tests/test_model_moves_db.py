"""S10 - MODEL-SELECTOR-M5: the mover off retired models (checks/design-model-selector DESIGN.md Part 3.5) on a database
built with every migration, through the real backend's routes and PostgREST with each person's own token. The provider
lists are the recorded ones (db/tests/chat_stream_fakes.py StreamingProvider): no outside request, no model call.

  line 11   when the stored provider list retires a model, every level on it moves: the business default, a person's
            own default and a chat pick are cleared, one notice each; nothing else moves; no request runs on it
  door      the list store of POST /ai/models/refresh runs the mover with the caller's own token
  CAS       a setting changed to another model in between is never touched; a second run moves nothing
  work      a model retired while a work runs on it: the mover touches only the settings and its notices
  rights    a notice is read and closed only by its person (the business default's by the managers); nobody adds,
            removes or rewrites one; another business reads none and cannot run the mover for this one     (A5)
  view      GET /models shows the person's notices with the model that runs instead; closing one hides it; a notice
            of someone else answers 404
"""
from __future__ import annotations

import httpx
import psycopg
import pytest
from psycopg.rows import dict_row

from db.tests.chat_stream_fakes import StreamingProvider, business_with_a_key

GONE = 'claude-opus-4-1'           # a model the recorded list no longer names: the next store retires it
SONNET = 'claude-sonnet-5-5'


@pytest.fixture(scope='module')
def w(app_stack):
    s = app_stack
    owner, ws = business_with_a_key(s, 'Mover business')
    admin, member = s.sign_up(), s.sign_up()
    other, other_ws = business_with_a_key(s, 'Other mover business')
    with db(s) as c:
        own_grants(c)
        for p, role in ((admin, 'admin'), (member, 'member')):
            c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)',
                      (ws, p.user_id, role))
    return {'s': s, 'ws': ws, 'owner': owner, 'admin': admin, 'member': member, 'other': other,
            'other_ws': other_ws}


def own_grants(c) -> None:
    """Another suite of the run may apply the test site's rights snapshot (db/tests/test_staging_grants.py), which
    predates this table and takes back its grants; they are given again here exactly as the database text gives them
    (read from it, never a copied list)."""
    import re
    from db.tools import final_schema
    grants = re.findall(r'^grant [^;]+ on (?:table )?public\.kalmex_model_moves to [^;]*authenticated[^;]*;', final_schema.text(), re.M | re.I)
    assert grants
    for grant in grants:
        c.execute(grant)


def db(s):
    return psycopg.connect(s.stack.dsn(), autocommit=True, row_factory=dict_row)


def call(w, method, path, person, ws=None, **kw):
    return w['s'].call(method, path, person.token, ws or w['ws'], **kw)


def rest(w, person, ws, path, method='GET', prefer='return=representation', **kw):
    s = w['s']
    return httpx.request(method, f'{s.stack.url}/rest/v1/{path}', headers={
        'apikey': s.stack.anon_key, 'Content-Type': 'application/json', 'Prefer': prefer,
        'Authorization': f'Bearer {person.token}', 'X-Kalmex-Workspace': ws}, timeout=30, **kw)


def new_chat(w, person) -> str:
    r = call(w, 'POST', '/brain/v2/chats', person)
    assert r.status_code == 201, r.text
    return r.json()['conversation_id']


def setting(c, ws, level, kind, model, person=None, chat=None):
    c.execute('insert into public.kalmex_model_settings (user_id, level, person_id, chat_id, kind, model) '
              'values (%s, %s, %s, %s, %s, %s)', (ws, level, person, chat, kind, model))


def listed(c, ws, model, status='current'):
    c.execute("insert into public.ai_provider_models (user_id, provider, model, display_name, status, first_seen, "
              "last_seen) values (%s, 'anthropic', %s, %s, %s, now(), now()) "
              "on conflict (user_id, provider, model) do update set status = excluded.status, retired_at = null",
              (ws, model, model, status))


def server_move(w, ws=None) -> dict:
    """The mover as the server runs it (the trusted caller: the list store's job, the release), every level."""
    import json
    with db(w['s']) as c:
        got = c.execute('select public.kalmex_model_retired_move_v2(%s) as m', (ws or w['ws'],)).fetchone()['m']
    return got if isinstance(got, dict) else json.loads(got)


def retire(w, ws=None):
    with db(w['s']) as c:
        c.execute("update public.ai_provider_models set status = 'retired', retired_at = now() "
                  "where user_id = %s and model = %s", (ws or w['ws'], GONE))


def refresh(w, person):
    fake = StreamingProvider()
    with fake.installed():
        r = call(w, 'POST', '/ai/models/refresh', person)
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def planted(w):
    """Every level of the business on GONE (and one setting on a model still offered), GONE still listed: the next
    store of the lists retires it."""
    ws, owner, member = w['ws'], w['owner'], w['member']
    chat = new_chat(w, member)
    with db(w['s']) as c:
        for b in (ws, w['other_ws']):
            c.execute('delete from public.kalmex_model_settings where user_id = %s', (b,))
            c.execute('delete from public.kalmex_model_moves where user_id = %s', (b,))
        listed(c, ws, GONE)
        setting(c, ws, 'business', 'jobs', GONE)
        setting(c, ws, 'person', 'conversation', GONE, owner.user_id)
        setting(c, ws, 'person', 'jobs', SONNET, member.user_id)
        setting(c, ws, 'chat', 'conversation', GONE, member.user_id, chat)
        # the other business holds the same model at every level: never touched from here
        listed(c, w['other_ws'], GONE)
        setting(c, w['other_ws'], 'business', 'jobs', GONE)
    return {'chat': chat}


def settings_of(w, ws):
    with db(w['s']) as c:
        return c.execute('select level, kind, model, person_id::text as person from public.kalmex_model_settings '
                         'where user_id = %s order by level, kind', (ws,)).fetchall()


def moves_of(w, ws):
    with db(w['s']) as c:
        return c.execute('select level, kind, model, provider, person_id::text as person, chat_id::text as chat, '
                         'seen_at from public.kalmex_model_moves where user_id = %s order by level, kind',
                         (ws,)).fetchall()


def test_line_11_storing_the_list_moves_every_level_with_one_notice_each(w, planted):
    """Line 11 and its door: an admin's Read again stores the recorded list, which no longer names GONE; the store
    marks it retired and the mover, with the admin's own token, moves the business default only (S10 -
    MODEL-SELECTOR-MOVER-GUARD: never another person's picks); the server's run moves every level left, one notice
    each; the setting on a model still offered stays, and the other business is not touched."""
    refresh(w, w['admin'])
    assert [m['level'] for m in moves_of(w, w['ws'])] == ['business']
    assert server_move(w) == {'moved': 2}
    assert settings_of(w, w['ws']) == [{'level': 'person', 'kind': 'jobs', 'model': SONNET,
                                        'person': w['member'].user_id}]
    moves = moves_of(w, w['ws'])
    assert [(m['level'], m['kind'], m['model'], m['provider']) for m in moves] == [
        ('business', 'jobs', GONE, 'anthropic'), ('chat', 'conversation', GONE, 'anthropic'),
        ('person', 'conversation', GONE, 'anthropic')]
    assert {m['person'] for m in moves} == {None, w['owner'].user_id, w['member'].user_id}
    assert [m['chat'] for m in moves if m['level'] == 'chat'] == [planted['chat']]
    assert all(m['seen_at'] is None for m in moves)
    assert settings_of(w, w['other_ws']) == [{'level': 'business', 'kind': 'jobs', 'model': GONE, 'person': None}]
    assert moves_of(w, w['other_ws']) == []


def test_guard_a_member_is_refused_and_nothing_changes(w, planted):
    """S10 - MODEL-SELECTOR-MOVER-GUARD: a member calling the mover (with GONE retired) is refused, and nobody's setting
    or notice changes: their own, the owner's and the business default alike."""
    retire(w)
    before = settings_of(w, w['ws'])
    r = rest(w, w['member'], w['ws'], 'rpc/kalmex_model_retired_move_v2', 'POST', json={'p_user': w['ws']})
    assert r.status_code in (401, 403), r.text
    assert settings_of(w, w['ws']) == before and moves_of(w, w['ws']) == []
    # the old mover, which moved every level for any member, is no person's to call any more
    for person in (w['member'], w['owner']):
        r = rest(w, person, w['ws'], 'rpc/kalmex_model_retired_move', 'POST', json={'p_user': w['ws']})
        assert r.status_code in (401, 403, 404), r.text
    assert settings_of(w, w['ws']) == before and moves_of(w, w['ws']) == []


def test_guard_an_owner_moves_only_the_business_default(w, planted):
    """An owner or admin moves the business default; another person's own picks are the server's only. The server
    then moves what is left; a second run moves nothing."""
    retire(w)
    r = rest(w, w['owner'], w['ws'], 'rpc/kalmex_model_retired_move_v2', 'POST', json={'p_user': w['ws']})
    assert r.status_code == 200 and r.json() == {'moved': 1}, r.text
    assert [m['level'] for m in moves_of(w, w['ws'])] == ['business']
    assert {(x['level'], x['model']) for x in settings_of(w, w['ws'])} == {('person', GONE), ('chat', GONE),
                                                                          ('person', SONNET)}
    assert server_move(w) == {'moved': 2} and server_move(w) == {'moved': 0}
    r = rest(w, w['other'], w['other_ws'], 'rpc/kalmex_model_retired_move_v2', 'POST', json={'p_user': w['ws']})
    assert r.status_code >= 400, 'another business never runs it for this one'


def test_cas_a_setting_changed_in_between_is_never_touched(w, planted):
    """Compare and set by the model a setting holds: a person who chose another model before the mover ran keeps it."""
    with db(w['s']) as c:
        c.execute("update public.ai_provider_models set status = 'retired' where user_id = %s and model = %s",
                  (w['ws'], GONE))
        c.execute("update public.kalmex_model_settings set model = %s where user_id = %s and level = 'person' "
                  "and kind = 'conversation'", (SONNET, w['ws']))
    assert server_move(w) == {'moved': 2}
    assert {'level': 'person', 'kind': 'conversation', 'model': SONNET, 'person': w['owner'].user_id} in \
        settings_of(w, w['ws'])


def test_work_the_mover_touches_only_the_settings_and_its_notices(w):
    """A model retired while a work runs on it: the work's own model (kalmex_work_items.models) is never moved; the
    mover's body writes only the setting and its notices (read from the database)."""
    with db(w['s']) as c:
        body = c.execute("select pg_get_functiondef('kalmex_private.kalmex_model_retired_move_v2(uuid)'::regprocedure) "
                         "as d").fetchone()['d']
    import re
    written = set(re.findall(r'(?:delete from|insert into|update)\s+public\.(\w+)', body))
    assert written == {'kalmex_model_settings', 'kalmex_model_moves'}, written


def test_rights_a_notice_is_its_persons_and_the_business_defaults_the_managers(w, planted):
    """The row rules: a member reads their own notice (their chat pick's), never the owner's own or the business
    default's; the owner reads theirs and the business default's; an admin the business default's; another business
    reads none. Nobody adds or removes one; only seen_at can be written, and only on one's own."""
    retire(w)
    server_move(w)
    def seen_by(person, ws=None):
        r = rest(w, person, ws or w['ws'], 'kalmex_model_moves?select=level,kind')
        assert r.status_code == 200, r.text
        return sorted((x['level'], x['kind']) for x in r.json())
    assert seen_by(w['member']) == [('chat', 'conversation')]
    assert seen_by(w['owner']) == [('business', 'jobs'), ('person', 'conversation')]
    assert seen_by(w['admin']) == [('business', 'jobs')]
    assert seen_by(w['other'], w['other_ws']) == []
    assert seen_by(w['other'], w['ws']) == [] or rest(w, w['other'], w['ws'], 'kalmex_model_moves').status_code != 200
    owner_move = [m for m in moves_of(w, w['ws']) if m['level'] == 'person'][0]
    with db(w['s']) as c:
        ids = {r['level']: str(r['id']) for r in c.execute(
            'select id, level from public.kalmex_model_moves where user_id = %s', (w['ws'],)).fetchall()}
    # a member cannot add one, remove one, close another's or rewrite a model
    r = rest(w, w['member'], w['ws'], 'kalmex_model_moves', 'POST', json={
        'user_id': w['ws'], 'level': 'business', 'kind': 'jobs', 'model': SONNET, 'provider': 'anthropic'})
    assert r.status_code in (401, 403), r.text
    r = rest(w, w['member'], w['ws'], f"kalmex_model_moves?id=eq.{ids['business']}", 'DELETE')
    assert r.status_code in (401, 403) or r.json() == [], r.text
    r = rest(w, w['member'], w['ws'], f"kalmex_model_moves?id=eq.{ids['person']}", 'PATCH',
             json={'seen_at': '2026-11-28T10:00:00+00:00'})
    assert r.status_code == 200 and r.json() == [], r.text
    r = rest(w, w['member'], w['ws'], f"kalmex_model_moves?id=eq.{ids['chat']}", 'PATCH', json={'model': SONNET})
    assert r.status_code in (401, 403), r.text
    assert len(moves_of(w, w['ws'])) == 3 and all(m['seen_at'] is None for m in moves_of(w, w['ws']))
    assert owner_move['model'] == GONE
    # another business cannot run the mover for this one (the guard), nor read or close its notices
    r = rest(w, w['other'], w['other_ws'], 'rpc/kalmex_model_retired_move_v2', 'POST', json={'p_user': w['ws']})
    assert r.status_code >= 400, r.text
    r = rest(w, w['other'], w['other_ws'], f"kalmex_model_moves?id=eq.{ids['person']}", 'PATCH',
             json={'seen_at': '2026-11-28T10:00:00+00:00'})
    assert r.status_code >= 400 or r.json() == [], r.text


def test_view_the_notices_in_the_model_screens_and_closing_one(w, planted):
    """GET /models shows each person their own notices with the model that runs the kind now; POST
    /models/moves/{id}/seen closes one (seen once); someone else's notice answers 404 and stays open."""
    refresh(w, w['admin'])
    server_move(w)
    r = call(w, 'GET', f"/models?chat={planted['chat']}", w['member'])
    assert r.status_code == 200, r.text
    moved = r.json()['moved']
    assert [(m['level'], m['kind'], m['model'], m['now'], m['here']) for m in moved] == [
        ('chat', 'conversation', GONE, SONNET, True)], moved
    mine = moved[0]['id']
    r = call(w, 'GET', '/models', w['owner'])
    owner_ids = {m['level']: m['id'] for m in r.json()['moved']}
    assert set(owner_ids) == {'person', 'business'}
    assert call(w, 'POST', f"/models/moves/{owner_ids['business']}/seen", w['member']).status_code == 404
    r = call(w, 'POST', f'/models/moves/{mine}/seen', w['member'])
    assert r.status_code == 200 and r.json() == {'id': mine, 'seen': True}, r.text
    assert call(w, 'POST', f'/models/moves/{mine}/seen', w['member']).status_code == 404, 'seen once'
    assert call(w, 'GET', '/models', w['member']).json()['moved'] == []
    assert {m['level'] for m in call(w, 'GET', '/models', w['owner']).json()['moved']} == {'person', 'business'}
    with db(w['s']) as c:
        assert c.execute('select count(*) as n from public.kalmex_model_moves where user_id = %s and seen_at is null',
                         (w['ws'],)).fetchone()['n'] == 2
