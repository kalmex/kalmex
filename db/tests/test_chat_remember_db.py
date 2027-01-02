"""Private data: the chat keeps, corrects and forgets facts through the one fact
store and its rights, on a database built with every migration, through the real backend, PostgREST and functions.
Fakes only: no model (a fact is kept as the chat's own tool keeps it, services/mind/facts.py; a forget is the
chat's card and its yes, services/mind/actions.py).

    K1  a fact is kept from the person's own message (its chat turn, the request begin's), with the person as
        its author; the Facts window shows it; a quote that is not in the message keeps nothing
    K2  a member's personal fact never reaches the owner (their Facts window, what their chat is given)
    K3  a correction (naming the fact it replaces) replaces it: one value in force, the earlier kept as history
    K4  a forget asks first: its card forgets nothing before the yes, nothing while everything is paused, and nothing of
        the owner's business fact by a member's yes; the owner's yes forgets it
    K5  nobody keeps a fact through another person's message
"""
from __future__ import annotations

import asyncio
from datetime import date, datetime, timezone

import pytest
from postgrest.exceptions import APIError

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


def kept(w, who, rid, about, value, quote, *, kind='business', replaces=None) -> dict:
    """One fact kept from this message, as the chat keeps it, with the person's own token."""
    from services.mind import facts
    return asyncio.run(facts.save(client_of(w[who], w['ws']), w['ws'], w[who].user_id, rid, {
        'about': about, 'value': value, 'quote': quote, 'kind': kind, 'replaces': replaces}))


def remember(w, who, message, about, value, quote, **more):
    return kept(w, who, say(w, who, message), about, value, quote, **more)


def written(w, who, rid, **fact) -> dict:
    """One fact through the guarded function every fact goes through, with the subject, source and dates this test names."""
    return client_of(w[who], w['ws']).rpc('kalmex_fact_remember_v2', {'p_user': w['ws'], 'p_turn': rid, 'p_facts': [
        {'scope': 'business', 'category': 'other', 'source': 'direct', **fact}]}).execute().data[0]


def as_loop(w, who):
    """The person's own request, as the chat runs it."""
    from db.tests.test_mind_db import as_person
    return as_person(w, w[who], 'member' if who == 'member' else 'owner')


def forget_card(w, who, cid, rid, facts) -> str:
    """The card that asks the person before a forget, as the chat's own tool makes it."""
    from services.mind import actions, context
    with as_loop(w, who) as client:
        async def go():
            ctx = context.Ctx(w['ws'], w[who].user_id, cid, turn_id=rid, client=client, request_id=rid, question='x')
            ctx.now = datetime.now(timezone.utc)
            return await actions.ask(ctx, 'forget', {'ids': list(facts)})
        return asyncio.run(go())['action_id']


def press(w, who, aid, decision='approve'):
    """The person's answer on the card, with the mark of the card they saw."""
    from services.mind import actions
    with as_loop(w, who) as client:
        row = actions.one(client, w['ws'], aid)
    return w['s'].call('POST', f'/brain/v2/actions/{aid}/decide', w[who].token, w['ws'], json={
        'decision': decision, **({'seen': actions.view(row)['seen'] if row else ''} if decision == 'approve' else {})})


def forget(w, who, facts):
    """Ask for the forget in a new message of the person and say yes: the card as it stands then."""
    rid = say(w, who, 'Forget this, please.')
    with db(w['s']) as c:
        cid = str(c.execute('select conversation_id from public.kalmex_requests where id = %s', (rid,)).fetchone()[0])
    return press(w, who, forget_card(w, who, cid, rid, facts)).json()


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


def test_k1_a_fact_is_kept_from_the_persons_own_message(w):
    got = remember(w, 'owner', 'Remember that the oven service is every Tuesday.', 'Oven service', 'every Tuesday',
                   'the oven service is every Tuesday')
    assert got['in_force'] is True and got['note']['value'] == 'every Tuesday', got
    seen = window(w, 'owner')
    assert seen['Oven service']['value'] == 'every Tuesday'
    assert seen['Oven service']['origin']['by']['id'] == w['owner'].user_id
    with pytest.raises(APIError):
        remember(w, 'owner', 'Remember the flour supplier.', 'Supplier', 'Mills', 'our supplier is Mills')
    assert 'Supplier' not in window(w, 'owner')


def test_k2_a_members_personal_fact_never_reaches_the_owner(w):
    from db.tests.facts_read import facts_text
    remember(w, 'member', 'Please remember I do not eat meat.', 'Food', 'does not eat meat', 'I do not eat meat', kind='me')
    assert 'Food' in window(w, 'member') and 'Food' not in window(w, 'owner')
    assert 'does not eat meat' in facts_text(client_of(w['member'], w['ws']), w['ws'], w['member'].user_id)
    assert 'does not eat meat' not in facts_text(client_of(w['owner'], w['ws']), w['ws'], w['owner'].user_id)


def test_k3_a_correction_replaces_the_fact(w):
    old = window(w, 'owner')['Oven service']['id']
    got = remember(w, 'owner', 'Correction: the oven service is every Wednesday now.', 'Oven service', 'every Wednesday',
                   'the oven service is every Wednesday now', replaces=old)
    assert got['in_force'] is True and got['note']['old']['id'] == old, got
    seen = window(w, 'owner')
    assert seen['Oven service']['value'] == 'every Wednesday' and seen['Oven service']['corrects'] is not None


def test_k4_forget_asks_first_and_follows_what_kalmex_may_do(w):
    s = w['s']
    fid = window(w, 'owner')['Oven service']['id']
    rid = say(w, 'owner', 'Forget the oven service.')
    with db(s) as c:
        cid = str(c.execute('select conversation_id from public.kalmex_requests where id = %s', (rid,)).fetchone()[0])
    aid = forget_card(w, 'owner', cid, rid, [fid])
    assert window(w, 'owner')['Oven service']['status'] == 'active', 'asking forgets nothing'
    assert s.call('POST', '/agent/pause', w['owner'].token, w['ws']).status_code == 200
    try:
        assert press(w, 'owner', aid).json()['state'] == 'failed' and window(w, 'owner')['Oven service']['status'] == 'active'
    finally:
        assert s.call('POST', '/agent/resume', w['owner'].token, w['ws']).status_code == 200
    assert forget(w, 'member', [fid])['state'] == 'failed'           # a member cannot forget the owner's fact
    assert window(w, 'owner')['Oven service']['status'] == 'active'
    assert forget(w, 'owner', [fid])['state'] == 'done' and window(w, 'owner')['Oven service']['status'] == 'forgotten'


def test_k5_no_fact_through_another_persons_message(w):
    rid = say(w, 'owner', 'Remember that the gate code is 4411.')
    with pytest.raises(APIError):
        kept(w, 'member', rid, 'Gate code', '4411', 'the gate code is 4411')
    assert 'Gate code' not in window(w, 'owner') and 'Gate code' not in window(w, 'member')


def test_k6_nobody_forgets_a_personal_fact_they_cannot_see(w):
    """The ids a forget names are resolved among the facts the asker may see: the owner cannot forget a member's
    unshared personal fact, even by its id, as he cannot read it."""
    from services.mind import facts
    fid = window(w, 'member')['Food']['id']
    seen = facts.read(client_of(w['owner'], w['ws']), w['ws'], w['owner'].user_id, date.today())
    assert fid not in [str(r['id']) for r in seen] and facts.resolve([fid.replace('-', '')[:8], fid], seen) == []
    forget(w, 'owner', [fid])
    with pytest.raises(Exception, match='fact_forget_role'):
        asyncio.run(facts.forget(client_of(w['owner'], w['ws']), w['ws'], w['owner'].user_id, [fid], None))
    assert window(w, 'member')['Food']['status'] == 'active'


def in_store(w, *labels) -> int:
    with db(w['s']) as c:
        return c.execute('select count(*) from public.kalmex_stated_facts where user_id = %s and label = any(%s)',
                         (w['ws'], list(labels))).fetchone()[0]


def test_k7_a_fact_with_an_amount_is_kept_and_a_retry_keeps_one(w):
    """A price the person said is kept as said; the same request asked again keeps one fact."""
    rid = say(w, 'owner', 'Remember that a bike wash costs 40 ILS.')
    for _ in range(2):
        assert kept(w, 'owner', rid, 'Bike wash price', '40 ILS', 'a bike wash costs 40 ILS')['in_force'] is True
    assert window(w, 'owner')['Bike wash price']['value'] == '40 ILS' and in_store(w, 'Bike wash price') == 1


def test_k8_two_facts_with_one_amount_in_one_message_are_two_facts(w):
    """Two facts with the same price in one message are both kept, each with its own id; the
    same fact asked again in that request is still kept once."""
    rid = say(w, 'owner', 'Remember that gift wrapping costs 40 ILS and the cleaning fee is 40 ILS too.')
    wrap = ('Gift wrapping price', '40 ILS', 'gift wrapping costs 40 ILS')
    clean = ('Cleaning fee', '40 ILS', 'the cleaning fee is 40 ILS')
    ids = [kept(w, 'owner', rid, *fact)['id'] for fact in (wrap, clean, clean)]
    assert ids[0] != ids[1] and ids[1] == ids[2], ids
    seen = window(w, 'owner')
    assert seen['Gift wrapping price']['value'] == '40 ILS' and seen['Cleaning fee']['value'] == '40 ILS'
    assert in_store(w, 'Gift wrapping price', 'Cleaning fee') == 2
