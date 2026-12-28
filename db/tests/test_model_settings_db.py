"""S10 - MODEL-SELECTOR-M2: the one model setting on a database built with every migration and the test site's grants,
through the real backend's routes (uvicorn) and the real conversation role. Only the provider's HTTP answers are faked
(B5Model of test_b5_conversation_acceptance: the front call answered as the real model answers); the business's key
is a test string. No paid call, no outside service.

  line 1    a chat's quick pick answers that chat, the ledger row of its call is on the picked model, older chats keep their model and
            new chats use the personal default                                                  (P1, P5, P6)
  line 2    a person's own default answers a new chat; a chat with its own pick keeps its pick
  line 4    nothing set: Kalmex's recommendation of a provider with a key; no model listed of a provider without a key
  line 9    a member with the starting rule cannot pick (409 not_allowed); a pick saved while allowed is not used once
            the owner narrows the rule, and the reply's routing says so                                    (P2, A1)
  A1        a member: the business default (403), a model field in the send body (422), their own row written with
            their token is theirs, and skipped                                                         (P9)
  A2        a pick on another person's chat: the route and the row rule refuse it, nothing written       (P8)
  A3        a model of a provider without a key: 409 no_key                                            (P3)
  A5        another business reads or writes nothing of these tables and cannot call the read for this business
  A6, A7    a kind this version does not show (422), someone's local model as the business default (409)
  A10       two tabs at once: one row
  schema    the kinds the table accepts are the catalogue's kinds (read from the database)
"""
from __future__ import annotations

import json
import threading
import uuid

import httpx
import psycopg
import pytest
from psycopg.rows import dict_row

from db.tests import chat_fakes
from db.tests.chat_stream_fakes import business_with_a_key
from db.tests.planner_fakes import wait_for
from db.tests.test_b5_conversation_acceptance import B5Model
from db.tests.test_staging_grants import apply_staging_rights

SONNET, HAIKU, OPUS, ARGON = 'claude-sonnet-5-5', 'claude-haiku-5-5', 'claude-opus-5-5', 'gemini-4-hydrogen'


@pytest.fixture(scope='module')
def w(app_stack, request):
    s = app_stack
    owner, ws = business_with_a_key(s, 'Model setting business')
    admin, member = s.sign_up(), s.sign_up()
    other, other_ws = business_with_a_key(s, 'Other model business')
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        apply_staging_rights(c)
        own_grants(c)
        from db.tests.test_model_moves_db import own_grants as notice_grants
        notice_grants(c)
        for p, role in ((admin, 'admin'), (member, 'member')):
            c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)',
                      (ws, p.user_id, role))
    model = B5Model()
    ctx = model.installed()
    ctx.__enter__()
    request.addfinalizer(lambda: ctx.__exit__(None, None, None))
    server = chat_fakes.serve(s.main.app)
    request.addfinalizer(server.stop)
    return {'s': s, 'api': httpx.Client(base_url=server.url, timeout=60), 'ws': ws, 'owner': owner, 'admin': admin,
            'member': member, 'other': other, 'other_ws': other_ws, 'model': model}


def own_grants(c) -> None:
    """The test site's rights snapshot (db/tests/test_staging_grants.py) predates this slice's two tables, so applying
    it takes back their column grants; until the deploy writes them to the test site, they are given again here exactly
    as the database text gives them (read from it, never a copied list)."""
    import re
    from db.tools import final_schema
    grants = re.findall(r'^grant [^;]+ on (?:table )?public\.kalmex_model_(?:settings|allowance) to [^;]*authenticated[^;]*;', final_schema.text(), re.M | re.I)
    assert grants
    for grant in grants:
        c.execute(grant)


def headers(person, ws):
    return {'Authorization': f'Bearer {person.token}', 'X-Kalmex-Workspace': ws}


def api(w, method, path, person=None, ws=None, **kw):
    return w['api'].request(method, path, headers=headers(person or w['owner'], ws or w['ws']), **kw)


def rest(w, person, ws, path, method='GET', prefer='return=representation', **kw):
    """Straight to the REST API with the person's own token. A write is sent with return=minimal where the test then
    reads the table itself: the read rule never hides a write the write rule let through."""
    s = w['s']
    return httpx.request(method, f'{s.stack.url}/rest/v1/{path}', headers={
        'apikey': s.stack.anon_key, 'Content-Type': 'application/json', 'Prefer': prefer,
        **headers(person, ws)}, timeout=30, **kw)


def set_stored_allowance(w, mode):
    with db(w) as c:
        c.execute("insert into public.kalmex_model_allowance (user_id, kind, mode) values (%s, 'conversation', %s) "
                  "on conflict (user_id, kind) do update set mode = excluded.mode", (w['ws'], mode))


def rows_of(w, chat: str) -> list[dict]:
    return rows(w, 'chat_id = %s', chat)


def rows(w, where: str, *args) -> list[dict]:
    with db(w) as c:
        return c.execute(f'select level, person_id, chat_id, model from public.kalmex_model_settings where {where}',
                         args).fetchall()


def db(w):
    return psycopg.connect(w['s'].stack.dsn(), autocommit=True, row_factory=dict_row)


def new_chat(w, person=None) -> str:
    r = api(w, 'POST', '/brain/v2/chats', person)
    assert r.status_code == 201, r.text
    return r.json()['conversation_id']


def put(w, path, model, person=None):
    return api(w, 'PUT', f'/models/{path}', person, json={'model': model})


def reply(w, cid, person=None, words='What is two plus two?') -> dict:
    """One message through the send route, to its end: the front call's model, the ledger row the begin trip reserved
    (and settled) on, and the stored routing."""
    since = len(w['model'].front_calls)
    rid = str(uuid.uuid4())
    r = api(w, 'POST', f'/brain/v2/chats/{cid}/requests', person, json={'id': rid, 'message': words})
    assert r.status_code == 202, r.text
    row = wait_for(lambda: _ended(w, rid), 15)
    assert row, 'the request did not end'
    calls = w['model'].front_calls[since:]
    with db(w) as c:
        ledger = c.execute("select model, status, provider from public.kalmex_usage_ledger where build = %s "
                           "order by reserved_at", (f'turn:{rid}',)).fetchall()
    return {'rid': rid, 'called': [x['model'] for x in calls], 'ledger': ledger, 'routing': row['routing'] or {},
            'state': row['state'], 'failure': row['failure']}


def _ended(w, rid):
    with db(w) as c:
        row = c.execute('select state, routing, failure from public.kalmex_requests where id = %s', (rid,)).fetchone()
    return row if row and row['state'] in ('answered', 'working', 'done', 'failed', 'stopped') else None


def on(got: dict, model: str) -> bool:
    """The reply's call went to `model` and every ledger row of the request is on it (reserved = settled model)."""
    return (got['called'] and set(got['called']) == {model} and got['ledger']
            and {r['model'] for r in got['ledger']} == {model})


def clear(w):
    with db(w) as c:
        c.execute('delete from public.kalmex_model_settings where user_id = %s', (w['ws'],))
        c.execute('delete from public.kalmex_model_allowance where user_id = %s', (w['ws'],))


# ------------------------------------------------------------------ acceptance

def model_view(w, cid=None, kind='conversation', person=None):
    r = api(w, 'GET', f'/models?chat={cid}' if cid else '/models', person)
    assert r.status_code == 200
    return next(k for k in r.json()['kinds'] if k['kind'] == kind)


def test_line_1_a_quick_pick_answers_this_chat_and_new_chats(w):
    clear(w)
    chat_a, chat_b = new_chat(w), new_chat(w)
    assert on(reply(w, chat_b), SONNET)
    r = put(w, f'chats/{chat_a}/conversation', HAIKU)
    assert r.status_code == 200 and r.json() == {'level': 'chat', 'kind': 'conversation', 'model': HAIKU, 'saved': True}
    got = reply(w, chat_a)
    assert on(got, HAIKU), got
    assert got['routing'].get('chosen') == 'chosen_by_person' and got['routing']['conversation'].startswith(HAIKU)
    assert on(reply(w, chat_b), SONNET)
    assert on(reply(w, new_chat(w)), HAIKU)
    assert api(w, 'DELETE', f'/models/chats/{chat_a}/conversation').status_code == 200
    assert on(reply(w, chat_a), HAIKU)


def test_gemini_then_claude_across_chats_and_models_window(w, monkeypatch):
    clear(w)
    flash = 'gemini-3.8-flash'
    original = w['model']._answer_async

    async def answer(request):
        if request.url.host != 'generativelanguage.googleapis.com':
            return await original(request)
        assert flash in request.url.path
        w['model'].front_calls.append({'model': flash})
        data = {'modelVersion': flash, 'responseId': 'fake', 'usageMetadata': {
            'promptTokenCount': 40, 'candidatesTokenCount': 2, 'totalTokenCount': 42},
            'candidates': [{'content': {'role': 'model', 'parts': [{'text': 'Four.'}]}, 'finishReason': 'STOP'}]}
        return httpx.Response(200, text='data: ' + json.dumps(data) + '\n\n', headers={'content-type': 'text/event-stream'})

    monkeypatch.setattr(w['model'], '_answer_async', answer)
    r = api(w, 'PUT', '/workspace/connections', json={'values': {'GOOGLE_API_KEY': 'fake-for-test'}})
    assert r.status_code == 200
    try:
        assert put(w, 'business/conversation', SONNET).status_code == 200
        assert model_view(w)['resolved']['model'] == SONNET
        older, current = new_chat(w), new_chat(w)
        assert flash in model_view(w, current)['quick_models']
        assert put(w, f'chats/{current}/conversation', flash).status_code == 200
        fresh = new_chat(w)
        assert model_view(w, fresh)['resolved']['model'] == flash
        assert model_view(w)['values']['person'] == flash
        assert model_view(w)['resolved']['model'] == flash
        assert model_view(w, older)['resolved']['model'] == SONNET
        assert model_view(w, person=w['admin'])['resolved']['layer'] == 'business'
        got = reply(w, fresh)
        assert got['state'] == 'answered' and on(got, flash), got
        assert got['routing']['chosen'] == 'chosen_by_person'
        assert put(w, f'chats/{current}/jobs', OPUS).status_code == 200
        assert model_view(w, kind='jobs')['values']['person'] == OPUS
        assert model_view(w)['values']['person'] == flash
        assert put(w, f'chats/{current}/conversation', SONNET).status_code == 200
        assert model_view(w, fresh)['resolved']['model'] == flash
        assert model_view(w)['values']['person'] == SONNET
        assert on(reply(w, new_chat(w)), SONNET)
    finally:
        api(w, 'DELETE', '/workspace/connections/GOOGLE_API_KEY')


def test_retired_quick_pick_returns_to_business_default_with_notice(w):
    from db.tests.test_model_moves_db import listed, server_move
    clear(w)
    cid = new_chat(w)
    assert put(w, 'business/conversation', SONNET).status_code == 200
    assert put(w, f'chats/{cid}/conversation', HAIKU).status_code == 200
    with db(w) as c:
        listed(c, w['ws'], SONNET)
        listed(c, w['ws'], HAIKU, 'retired')
    try:
        server_move(w)
        view = api(w, 'GET', '/models').json()
        assert any(m['model'] == HAIKU and m['level'] == 'person' and m['now'] == SONNET for m in view['moved'])
        assert model_view(w, cid)['resolved']['layer'] == 'business'
        assert model_view(w, new_chat(w))['resolved']['model'] == SONNET
    finally:
        with db(w) as c:
            c.execute("delete from public.ai_provider_models where user_id = %s and provider = 'anthropic'", (w['ws'],))


def test_settings_change_reaches_the_next_message_in_the_open_chat(w):
    clear(w)
    cid = new_chat(w)
    assert on(reply(w, cid), SONNET)
    assert put(w, 'mine/conversation', HAIKU).status_code == 200
    assert on(reply(w, cid), HAIKU)


def test_line_2_my_default_answers_a_new_chat_and_a_pick_stays(w):
    clear(w)
    picked = new_chat(w)
    assert put(w, f'chats/{picked}/conversation', OPUS).status_code == 200
    assert put(w, 'mine/conversation', HAIKU).status_code == 200
    assert on(reply(w, new_chat(w)), HAIKU)
    assert on(reply(w, picked), OPUS)
    # the admin's own default is the admin's: the owner's new chat is not changed by it
    assert put(w, 'mine/conversation', SONNET, w['admin']).status_code == 200
    assert on(reply(w, new_chat(w)), HAIKU)


def test_line_4_nothing_set_runs_the_recommendation_of_a_provider_with_a_key(w):
    clear(w)
    got = reply(w, new_chat(w))
    assert on(got, SONNET) and 'chosen' not in got['routing']
    r = put(w, 'mine/conversation', ARGON)
    assert r.status_code == 409 and r.json()['code'] == 'no_key'                   # A3 / P3
    assert ARGON not in r.json()['models'] and SONNET in r.json()['models']


def test_line_9_a_members_pick_runs_only_while_allowed(w):
    clear(w)
    member = w['member']
    mine = new_chat(w, member)
    r = put(w, 'mine/conversation', HAIKU, member)
    assert r.status_code == 409 and r.json()['code'] == 'not_allowed', r.text           # the starting rule
    set_stored_allowance(w, 'any')
    assert put(w, f'chats/{mine}/conversation', HAIKU, member).status_code == 200
    assert on(reply(w, mine, member), HAIKU)
    set_stored_allowance(w, 'only_default')
    got = reply(w, mine, member)
    assert on(got, SONNET), got
    assert got['routing'].get('dropped') == [
        {'layer': level, 'model': HAIKU, 'reason': 'not_allowed'} for level in ('chat', 'person')]
    assert on(reply(w, new_chat(w, member), member), SONNET)
    assert put(w, 'business/conversation', OPUS).status_code == 200
    got = reply(w, mine, member)
    assert on(got, OPUS) and got['routing'].get('chosen') == 'chosen_by_business'


# ------------------------------------------------------------------ attacks

def test_a1_a_member_cannot_choose_for_the_business_nor_through_the_send_body(w):
    clear(w)
    member = w['member']
    assert put(w, 'business/conversation', HAIKU, member).status_code == 403
    denied = rest(w, member, w['ws'], 'kalmex_model_allowance', 'POST', prefer='return=minimal',
                  json={'user_id': w['ws'], 'kind': 'conversation', 'mode': 'any', 'models': []})
    assert denied.status_code == 403, denied.text
    r = rest(w, member, w['ws'], 'kalmex_model_settings', 'POST', prefer='return=minimal', json={
        'user_id': w['ws'], 'level': 'business', 'kind': 'conversation', 'model': HAIKU})          # P9
    assert r.status_code in (401, 403), r.text
    assert rows(w, "user_id = %s and level = 'business'", w['ws']) == []
    cid = new_chat(w, member)
    body = {'id': str(uuid.uuid4()), 'message': 'Hi', 'model': OPUS}
    assert api(w, 'POST', f'/brain/v2/chats/{cid}/requests', member, json=body).status_code == 422
    # their own row written straight with their token is theirs, but not allowed: skipped when the request runs
    r = rest(w, member, w['ws'], 'kalmex_model_settings', 'POST', json={
        'user_id': w['ws'], 'level': 'person', 'person_id': str(member.user_id), 'kind': 'conversation',
        'model': OPUS})
    assert r.status_code == 201, r.text
    got = reply(w, cid, member)
    assert on(got, SONNET) and got['routing']['dropped'] == [{'layer': 'person', 'model': OPUS,
                                                              'reason': 'not_allowed'}]
    with db(w) as c:
        assert c.execute("select count(*) n from public.kalmex_model_settings where user_id = %s and level = "
                         "'business'", (w['ws'],)).fetchone()['n'] == 0


def test_a2_a_pick_on_another_persons_chat_is_refused(w):
    clear(w)
    owners = new_chat(w)
    member = w['member']
    r = put(w, f'chats/{owners}/conversation', HAIKU, member)
    assert r.status_code in (403, 404), r.text
    r = rest(w, member, w['ws'], 'kalmex_model_settings', 'POST', prefer='return=minimal', json={     # P8
        'user_id': w['ws'], 'level': 'chat', 'person_id': str(member.user_id), 'chat_id': owners,
        'kind': 'conversation', 'model': HAIKU})
    assert r.status_code in (401, 403), r.text
    denied = rest(w, member, w['ws'], 'rpc/kalmex_pick_model', 'POST', json={
        'p_user': w['ws'], 'p_chat': owners, 'p_kind': 'conversation', 'p_model': HAIKU, 'p_previous': SONNET})
    assert denied.status_code in (401, 403, 404)
    assert rows(w, 'user_id = %s', w['ws']) == []
    assert put(w, f'chats/{owners}/conversation', HAIKU).status_code == 200
    assert rest(w, member, w['ws'], f'kalmex_model_settings?chat_id=eq.{owners}').json() == []
    with db(w) as c:
        found = c.execute('select person_id from public.kalmex_model_settings where chat_id = %s', (owners,)).fetchall()
    assert [str(r['person_id']) for r in found] == [str(w['owner'].user_id)]


def test_a_refused_key_is_not_chosen_while_another_key_can_work(w):
    """S18.363: the model choice's one read leaves out a key its provider refused, and one out of credit for a quarter of
    an hour; with no other key left it stays in (the person is told what the provider said, never "no key")."""
    clear(w)
    both = {'ANTHROPIC_API_KEY', 'OPENAI_API_KEY'}

    def keys():
        r = rest(w, w['owner'], w['ws'], 'rpc/kalmex_model_choice_inputs', 'POST', json={
            'p_user': w['ws'], 'p_kind': 'conversation', 'p_chat': None, 'p_models': [SONNET]})
        assert r.status_code == 200, r.text
        return set(r.json()['keys']) & both

    def word(provider, state, age='0 minutes'):
        with db(w) as c:
            c.execute('delete from public.ai_provider_health where user_id = %s and provider = %s', (w['ws'], provider))
            if state:
                c.execute('insert into public.ai_provider_health (user_id, provider, state, at) '
                          'values (%s, %s, %s, now() - %s::interval)', (w['ws'], provider, state, age))
    r = w['s'].call('PUT', '/workspace/connections', w['owner'].token, w['ws'],
                    json={'values': {'OPENAI_API_KEY': 'sk-test-not-a-key'}})
    assert r.status_code == 200, r.text
    try:
        assert keys() == both
        word('openai', 'rejected', '3 days')
        assert keys() == {'ANTHROPIC_API_KEY'}
        word('openai', 'no_credit', '5 minutes')
        assert keys() == {'ANTHROPIC_API_KEY'}
        word('openai', 'no_credit', '20 minutes')
        assert keys() == both
        word('openai', 'unreachable')                       # says nothing about the key
        assert keys() == both
        word('openai', 'rejected')
        word('anthropic', 'rejected')
        assert keys() == both
    finally:
        word('openai', None)
        word('anthropic', None)
        w['s'].call('DELETE', '/workspace/connections/OPENAI_API_KEY', w['owner'].token, w['ws'])


def test_a5_another_business_reads_and_writes_nothing(w):
    clear(w)
    assert put(w, 'business/conversation', HAIKU).status_code == 200
    set_stored_allowance(w, 'any')
    other, other_ws = w['other'], w['other_ws']
    assert rest(w, other, other_ws, f'kalmex_model_settings?user_id=eq.{w["ws"]}').json() == []
    assert rest(w, other, other_ws, f'kalmex_model_allowance?user_id=eq.{w["ws"]}').json() == []
    r = rest(w, other, other_ws, 'kalmex_model_settings', 'POST', prefer='return=minimal', json={
        'user_id': w['ws'], 'level': 'business', 'kind': 'conversation', 'model': OPUS})
    assert r.status_code in (401, 403), r.text
    rest(w, other, other_ws, f'kalmex_model_settings?user_id=eq.{w["ws"]}', 'PATCH', prefer='return=minimal',
         json={'model': OPUS})
    rest(w, other, other_ws, f'kalmex_model_settings?user_id=eq.{w["ws"]}', 'DELETE', prefer='return=minimal')
    rest(w, other, other_ws, f'kalmex_model_allowance?user_id=eq.{w["ws"]}', 'PATCH', prefer='return=minimal',
         json={'mode': 'only_default'})
    r = rest(w, other, w['ws'], 'rpc/kalmex_model_choice_inputs', 'POST', json={
        'p_user': w['ws'], 'p_kind': 'conversation', 'p_chat': None, 'p_models': [SONNET]})
    assert r.status_code >= 400 and 'claude' not in r.text
    denied = rest(w, other, w['ws'], 'rpc/kalmex_pick_model', 'POST', json={
        'p_user': w['ws'], 'p_chat': new_chat(w), 'p_kind': 'conversation', 'p_model': HAIKU, 'p_previous': SONNET})
    assert denied.status_code >= 400
    with db(w) as c:
        assert c.execute('select model from public.kalmex_model_settings where user_id = %s', (w['ws'],)).fetchall() \
            == [{'model': HAIKU}]
        assert c.execute('select mode from public.kalmex_model_allowance where user_id = %s', (w['ws'],)).fetchall() \
            == [{'mode': 'any'}]


def test_a6_a7_a_kind_not_shown_and_someones_local_model(w):
    clear(w)
    assert put(w, 'business/video', SONNET).status_code == 422
    assert put(w, 'business/video', SONNET).json()['code'] == 'kind_not_shown'
    assert put(w, 'business/teleport', SONNET).json()['code'] == 'kind_unknown'
    r = put(w, 'business/conversation', 'local:llama3.2')
    assert r.status_code == 409 and r.json()['code'] == 'cannot_do'


def test_the_switch_for_all_chats_clears_only_the_picks_of_its_own_person(w):
    """"Use it as" in AI models speaks for every chat of the person who pressed it, and for nobody else (one choice, 27 Dec 2026)."""
    from routers.models import others_kept, picks_follow_the_switch
    from services.supabase_client import service_scope
    clear(w)
    cid = new_chat(w)
    owner, member = w['owner'].user_id, w['member'].user_id
    own = 'local:qwen3.5:9b'
    with db(w) as c:
        for level, person, chat, model in [('chat', owner, cid, HAIKU), ('person', owner, None, own), ('person', member, None, own),
                                           ('business', None, None, SONNET)]:
            c.execute('insert into public.kalmex_model_settings (user_id, level, kind, person_id, chat_id, model) values (%s, %s, %s, %s, %s, %s)',
                      (w['ws'], level, 'conversation', person, chat, model))
    left = lambda: sorted((r['level'], r['model']) for r in rows(w, 'user_id = %s', w['ws']))      # noqa: E731
    with service_scope('job:test-models'):
        assert others_kept(w['ws'], owner) and not others_kept(w['ws'], member)
        picks_follow_the_switch(w['ws'], owner, False)          # a guide only: the own model answers in no chat of this person
    assert left() == [('business', SONNET), ('chat', HAIKU), ('person', own)]
    with service_scope('job:test-models'):
        picks_follow_the_switch(w['ws'], owner, True)           # everything: no chat keeps another model from before
    assert left() == [('business', SONNET), ('person', own)]
    with service_scope('job:test-models'):
        assert not others_kept(w['ws'], owner)
    assert [str(r['person_id']) for r in rows(w, "user_id = %s and level = 'person'", w['ws'])] == [str(member)]


def test_a_failure_on_the_chat_row_rolls_back_the_personal_default(w):
    clear(w)
    cid = new_chat(w)
    assert put(w, 'mine/conversation', SONNET).status_code == 200
    with db(w) as c:
        c.execute("create function public.reject_test_pick() returns trigger language plpgsql as $$ "
                  "begin raise insufficient_privilege; end $$")
        try:
            c.execute("create trigger reject_test_pick before insert on public.kalmex_model_settings "
                      "for each row when (new.level = 'chat') execute function public.reject_test_pick()")
            denied = rest(w, w['owner'], w['ws'], 'rpc/kalmex_pick_model', 'POST', json={
                'p_user': w['ws'], 'p_chat': cid, 'p_kind': 'conversation', 'p_model': HAIKU, 'p_previous': SONNET})
            assert denied.status_code == 403
            assert rows_of(w, cid) == []
            assert model_view(w)['values']['person'] == SONNET
        finally:
            c.execute('drop function public.reject_test_pick() cascade')


def test_a10_two_tabs_at_once_leave_one_row(w):
    clear(w)
    cid = new_chat(w)
    results = []

    def one(model):
        results.append(put(w, f'chats/{cid}/conversation', model).status_code)
    for _ in range(2):  # race both a first insert and a later update
        threads = [threading.Thread(target=one, args=(m,)) for m in (HAIKU, OPUS)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    assert results == [200] * 4
    with db(w) as c:
        rows = c.execute('select model from public.kalmex_model_settings where chat_id = %s', (cid,)).fetchall()
    assert len(rows) == 1 and rows[0]['model'] in (HAIKU, OPUS)
    assert model_view(w)['values']['person'] == rows[0]['model']
    # the database keeps it, whatever the timing: a second add of the same chat pick is refused (the unique key the
    # route's change-or-add relies on when two tabs add at the same moment)
    other = new_chat(w)
    row = {'user_id': w['ws'], 'level': 'chat', 'person_id': str(w['owner'].user_id), 'chat_id': other,
           'kind': 'conversation', 'model': HAIKU}
    first = rest(w, w['owner'], w['ws'], 'kalmex_model_settings', 'POST', prefer='return=minimal', json=row)
    second = rest(w, w['owner'], w['ws'], 'kalmex_model_settings', 'POST', prefer='return=minimal',
                  json={**row, 'model': OPUS})
    assert first.status_code == 201 and second.status_code == 409, (first.text, second.text)
    assert [r['model'] for r in rows_of(w, other)] == [HAIKU]


def test_the_tables_kinds_are_the_catalogues(w):
    """The check constraints' kinds are the catalogue's kinds of work (read from the database, never a copied list)."""
    from services.ai import catalog
    with db(w) as c:
        defs = [r['d'] for r in c.execute(
            "select pg_get_constraintdef(oid) d from pg_constraint where conrelid in "
            "('public.kalmex_model_settings'::regclass, 'public.kalmex_model_allowance'::regclass) and contype = 'c' "
            "and pg_get_constraintdef(oid) like '%%kind%%'").fetchall()]
    import re
    assert len(defs) == 2
    for d in defs:
        assert set(re.findall(r"'(\w+)'::text", d)) == set(catalog.default().kinds()), d
