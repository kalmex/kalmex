"""S18 - CHAT-REMEMBER (level A, private data): the new chat keeps, corrects and forgets facts through the one fact
store and its rights, on a database built with every migration, through the real backend, PostgREST and functions.
Fakes only: no model (the tools are called as the conversation calls them, services/stated_facts/chat.py).

    K1  remember keeps a fact from the person's own message (its chat turn, the request begin's), with the person as
        its author; the Facts window shows it; a quote that is not in the message keeps nothing and says so
    K2  a member's personal fact never reaches the owner (their Facts window, their business block, the lookup)
    K3  a correction (remember naming the fact it replaces) replaces it: one value in force, the earlier kept as history
    K4  forget runs only as What Kalmex may do allows deleting: ask first (the default) and Pause all forget nothing
        and say so; with deleting allowed it removes the fact; a member cannot forget the owner's business fact
    K5  nobody keeps a fact through another person's message, and nothing is kept while keeping facts is off
"""
from __future__ import annotations

import asyncio
import json

import pytest

from db.tests.test_facts_isolation import db  # noqa: F401
from db.tests.test_request_record import begin


def client_of(person, ws):
    from services.supabase_client import RequestAccess
    return RequestAccess(person.token, ws, '/test').client()


def new_chat(s, person, ws) -> str:
    r = s.call('POST', '/brain/v2/chats', person.token, ws)
    assert r.status_code == 201, r.text
    return r.json()['conversation_id']


def say(w, who, message):
    """A message of `who` in a new chat of theirs, begun as the new runtime begins it (its chat turn has the same id;
    one chat per message, as a chat takes one request at a time)."""
    person = w[who]
    cid = new_chat(w['s'], person, w['ws'])
    with db(w['s']) as c:
        rid, _ = begin(c, person, w['ws'], cid, message)
    return rid


def remember(w, who, message, **args):
    from services.stated_facts import chat
    rid = say(w, who, message)
    got = asyncio.run(chat.remember(client_of(w[who], w['ws']), w['ws'], w[who].user_id, rid, message, args))
    return json.loads(got)


def forget(w, who, ids):
    from services.stated_facts import chat
    return json.loads(asyncio.run(chat.forget(client_of(w[who], w['ws']), w['ws'], w[who].user_id, {'ids': ids})))


def window(w, who):
    r = w['s'].call('GET', '/facts', w[who].token, w['ws'])
    assert r.status_code == 200, r.text
    return {f['label']: f for f in r.json()['facts']}


@pytest.fixture(scope='module')
def w(app_stack):
    from services import feature_flags
    s = app_stack
    owner, ws = s.owner_with_workspace('Remember business')
    member = s.sign_up()
    with db(s) as c:
        c.execute("insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, 'member')",
                  (ws, member.user_id))
    feature_flags.store.refresh_now()
    return {'s': s, 'ws': ws, 'owner': owner, 'member': member, 'chats': {}}


def test_k1_remember_keeps_a_fact_from_the_persons_own_message(w):
    got = remember(w, 'owner', 'Remember that the oven service is every Tuesday.', fact='Oven service every Tuesday',
                   label='Oven service', value='every Tuesday', quote='the oven service is every Tuesday',
                   scope='business', subject='oven.service')
    assert got['saved'] is True and got['in_force'] is True, got
    seen = window(w, 'owner')
    assert seen['Oven service']['value'] == 'every Tuesday'
    assert seen['Oven service']['origin']['by']['id'] == w['owner'].user_id
    bad = remember(w, 'owner', 'Remember the flour supplier.', label='Supplier', value='Mills', scope='business',
                   quote='our supplier is Mills', subject='supplier')
    assert bad['saved'] is False and bad.get('note'), bad
    assert 'Supplier' not in window(w, 'owner')


def test_k2_a_members_personal_fact_never_reaches_the_owner(w):
    from db.tests.facts_read import facts_text
    got = remember(w, 'member', 'Please remember I do not eat meat.', label='Food', value='does not eat meat',
                   quote='I do not eat meat', scope='personal', subject='pref.food')
    assert got['saved'] is True, got
    assert 'Food' in window(w, 'member') and 'Food' not in window(w, 'owner')
    assert 'does not eat meat' in facts_text(client_of(w['member'], w['ws']), w['ws'], w['member'].user_id)
    assert 'does not eat meat' not in facts_text(client_of(w['owner'], w['ws']), w['ws'], w['owner'].user_id)


def test_k3_a_correction_replaces_the_fact(w):
    sid = window(w, 'owner')['Oven service']['id'].replace('-', '')[:8]
    got = remember(w, 'owner', 'Correction: the oven service is every Wednesday now.', label='Oven service',
                   value='every Wednesday', quote='the oven service is every Wednesday now', scope='business',
                   subject='oven.service', replaces=sid)
    assert got['saved'] is True, got
    seen = window(w, 'owner')
    assert seen['Oven service']['value'] == 'every Wednesday' and seen['Oven service']['corrects'] is not None


def test_k4_forget_follows_what_kalmex_may_do(w):
    from services.stated_facts import chat
    s = w['s']
    fid = window(w, 'owner')['Oven service']['id']
    sid = fid.replace('-', '')[:8]
    got = forget(w, 'owner', [sid])                                  # the default: ask first, in the chat
    assert got['forgotten'] is False and got['note'] == chat.WORDS['no_question'] and 'Oven service' in window(w, 'owner')
    r = s.call('PUT', '/agent/settings/modes/delete', w['owner'].token, w['ws'], json={'mode': 'auto'})
    assert r.status_code == 200, r.text
    try:
        assert s.call('POST', '/agent/pause', w['owner'].token, w['ws']).status_code == 200
        got = forget(w, 'owner', [sid])
        assert got['forgotten'] is False and 'paused' in got['note'] and 'Oven service' in window(w, 'owner')
        assert s.call('POST', '/agent/resume', w['owner'].token, w['ws']).status_code == 200
        got = forget(w, 'member', [sid])                             # a member cannot forget the owner's fact
        assert got['forgotten'] is False and 'Oven service' in window(w, 'owner'), got
        got = forget(w, 'owner', [sid])
        assert got['forgotten'] is True and got['facts'] == 1 and window(w, 'owner')['Oven service']['status'] == 'forgotten', got
    finally:
        s.call('POST', '/agent/resume', w['owner'].token, w['ws'])
        s.call('PUT', '/agent/settings/modes/delete', w['owner'].token, w['ws'], json={'mode': 'ask'})


def test_k5_no_fact_through_another_persons_message(w):
    from services.stated_facts import chat
    rid = say(w, 'owner', 'Remember that the gate code is 4411.')
    got = json.loads(asyncio.run(chat.remember(client_of(w['member'], w['ws']), w['ws'], w['member'].user_id, rid,
                                               'Remember that the gate code is 4411.',
                                               {'label': 'Gate code', 'value': '4411', 'scope': 'business',
                                                'quote': 'the gate code is 4411', 'subject': 'gate.code'})))
    assert got['saved'] is False and 'Gate code' not in window(w, 'owner') and 'Gate code' not in window(w, 'member')


def test_k6_nobody_forgets_a_personal_fact_they_cannot_see(w):
    """The ids a forget names are resolved among the facts the asker may see: the owner cannot forget a member's
    unshared personal fact, even by its id, as he cannot read it."""
    s = w['s']
    fid = window(w, 'member')['Food']['id']
    r = s.call('PUT', '/agent/settings/modes/delete', w['owner'].token, w['ws'], json={'mode': 'auto'})
    assert r.status_code == 200, r.text
    try:
        got = forget(w, 'owner', [fid.replace('-', '')[:8], fid])
        assert got['forgotten'] is False and 'Food' in window(w, 'member'), got
    finally:
        s.call('PUT', '/agent/settings/modes/delete', w['owner'].token, w['ws'], json={'mode': 'ask'})


def test_k7_a_fact_with_an_amount_is_kept_and_a_retry_keeps_one(w):
    """CHECK-REMEMBER RM1 on the store's side, and RL2: a price the person said is kept as said; the same request
    asked again keeps one fact."""
    from services.stated_facts import chat
    message = 'Remember that a bike wash costs 40 ILS.'
    rid = say(w, 'owner', message)
    args = {'label': 'Bike wash price', 'value': '40 ILS', 'quote': 'a bike wash costs 40 ILS', 'scope': 'business',
            'subject': 'bike_wash.price'}
    for _ in range(2):
        got = json.loads(asyncio.run(chat.remember(client_of(w['owner'], w['ws']), w['ws'], w['owner'].user_id, rid,
                                                   message, args)))
        assert got['saved'] is True, got
    seen = window(w, 'owner')
    assert seen['Bike wash price']['value'] == '40 ILS'
    with db(w['s']) as c:
        n = c.execute("select count(*) from public.kalmex_stated_facts where user_id = %s and subject = 'bike_wash.price'",
                      (w['ws'],)).fetchone()[0]
    assert n == 1, n


def test_k8_two_facts_with_one_amount_in_one_message_are_two_facts(w):
    """CHECK-REMEMBER-FIX RM3: two facts with the same price in one message are both kept, each with its own id; the
    same fact asked again in that request is still kept once."""
    from services.stated_facts import chat
    message = 'Remember that gift wrapping costs 40 ILS and the cleaning fee is 40 ILS too.'
    rid = say(w, 'owner', message)
    client = client_of(w['owner'], w['ws'])
    wrap = {'label': 'Gift wrapping price', 'value': '40 ILS', 'quote': 'gift wrapping costs 40 ILS',
            'scope': 'business', 'subject': 'gift_wrapping.price'}
    clean = {'label': 'Cleaning fee', 'value': '40 ILS', 'quote': 'the cleaning fee is 40 ILS',
             'scope': 'business', 'subject': 'cleaning.fee'}
    ids = []
    for args in (wrap, clean, clean):
        got = json.loads(asyncio.run(chat.remember(client, w['ws'], w['owner'].user_id, rid, message, args)))
        assert got['saved'] is True, got
        ids.append(got['id'])
    assert ids[0] != ids[1] and ids[1] == ids[2], ids
    seen = window(w, 'owner')
    assert seen['Gift wrapping price']['value'] == '40 ILS' and seen['Cleaning fee']['value'] == '40 ILS'
    with db(w['s']) as c:
        n = c.execute("select count(*) from public.kalmex_stated_facts where user_id = %s and subject in "
                      "('gift_wrapping.price', 'cleaning.fee')", (w['ws'],)).fetchone()[0]
    assert n == 2, n


def test_k9_a_chat_style_change_is_confirmed_in_a_later_request_of_the_same_chat(w):
    """S18 - CAUSE-G-SHORT-ANSWERS check 1 H2: in the chat, a new answer style that would replace a saved one is held
    and asked about; the request keeps what it asked as a note of its answer (provider.asked_metrics), which the
    person's own token reads; their yes in a later request of the same chat replaces the style, and its words come
    from the request that stated it. Before, the confirmation was looked for in the old turns, which the person's
    token cannot read, so the rule could never be ended in words."""
    from db.tests.test_request_record import as_person, call
    from services.brain import answer_rules
    from services.stated_facts import chat as facts_chat
    from services.stated_facts.provider import asked_metrics
    s, ws, owner = w['s'], w['ws'], w['owner']
    client = client_of(owner, ws)
    cid = new_chat(s, owner, ws)

    def request(message, args, asked=None):
        with db(s) as c:
            rid, _ = begin(c, owner, ws, cid, message)
        got = json.loads(asyncio.run(facts_chat.remember(client, ws, owner.user_id, rid, message, args, chat=cid,
                                                         asked=asked)))
        notes = [asked_metrics(asked)] if asked else []
        with db(s) as c, as_person(c, owner, ws):
            call(c, 'kalmex_request_outcome', ws, rid, {'outcome': 'answer', 'answer': {'text': 'Noted.',
                                                                                        'notes': notes}})
        return rid, got
    style = {'label': 'How to answer me', 'scope': 'personal', 'style': 'chat', 'subject': 'answer_length'}
    wish = 'From now on keep your answers short: two sentences at most.'
    _, kept = request(wish, {**style, 'value': 'two sentences at most', 'quote': wish})
    assert kept['saved'] is True, kept
    again = 'You can write longer answers again.'
    asked: list = []
    first, held = request(again, {**style, 'value': 'longer answers', 'quote': again, 'replaces': kept['id']}, asked)
    assert held.get('needs_confirmation') and 'confirm' not in held and len(asked) == 1, held
    _, done = request('Yes, please replace it.', {**style, 'value': 'longer answers', 'quote': again,
                                                  'replaces': kept['id']})
    assert done['saved'] is True, done
    seen = window(w, 'owner')['How to answer me']
    assert seen['value'] == 'longer answers', seen
    with db(s) as c:
        row = c.execute("select source_turn_id, source_quote from public.kalmex_stated_facts where user_id = %s "
                        "and status = 'active' and subject like 'style.chat.%%'", (ws,)).fetchone()
    assert str(row[0]) == first and [r.kind for r in answer_rules.read(row[1])] == ['other'], row
