"""A mail or a calendar entry whose end nobody confirmed, asked for once more: the first one is looked for, and goes out a second time only when it
surely is not there or the person said so on a card that tells them. In other words it can be one of its own, so it gets its card, which says what is
there already. Real routes, real database, a Google stand-in."""
from __future__ import annotations

import httpx
import pytest

from db.tests.test_connections import closed_network, google  # noqa: F401
from db.tests.test_mail_send_db import fault
from db.tests.test_mind_abilities_db import gave
from db.tests.test_mind_db import chat, decide, say, sql, state
from db.tests.test_mind_doors_db import BOX, OTHER, cards, gone, mine, tool
from db.tests.test_mind_doors_db import a_new_minute as a_new_minute  # noqa: PLC0414 - every test starts a new minute
from db.tests.test_mind_doors_db import w as w  # noqa: PLC0414 - module-scoped fixture

MAIL = {'to': ['zed@example.com'], 'text': 'We open at 9'}
CHECK = [('Check', 'The first try of this mail was not confirmed, and Kalmex can not see whether it was sent. If it was, this one is a second.')]


class Google:
    """What gets lost on the way to Google and back, and every call (`asked`). `sent`: the answer to a mail, which went out; `look`: every look in Sent; `block`, `find`: the same of a calendar entry."""

    def __init__(self):
        self.lost, self.asked = set(), []

    async def __call__(self, real, client, method, url, **kw):
        from services.connectors import gmail
        url = str(url)
        what = ('sent' if url.endswith('/messages/send') else 'block' if method == 'POST' and url.endswith('/events') else 'find' if '/events/' in url
                else 'look' if kw.get('params') == gmail.SENT_LOOK else '')
        self.asked.append((method, what or url))
        if what in ('look', 'find') and what in self.lost:
            raise httpx.ReadTimeout('no answer')
        got = await real(client, method, url, **kw)
        if what in self.lost:
            raise httpx.ReadTimeout('no answer')
        return got


@pytest.fixture
def line(w, monkeypatch):
    sql(w, "update public.kalmex_chat_approvals set decided_at = decided_at - interval '3 days', finished_at = finished_at - interval '3 days' where user_id = %s", w['ws'])      # what an earlier test left is no first try of this one
    g, real = Google(), httpx.AsyncClient.request

    async def request(client, method, url, **kw):
        return await g(real, client, method, url, **kw)
    monkeypatch.setattr(httpx.AsyncClient, 'request', request)
    return g


def unconfirmed(w, cid, aid, ago='10 minutes'):
    """The yes, whose end nobody confirms; it was some minutes ago."""
    assert decide(w, aid, 'approve').json()['state'] == 'unsure'
    sql(w, f"update public.kalmex_chat_approvals set decided_at = now() - interval '{ago}', finished_at = now() - interval '{ago}' where id = %s", aid)


def waiting(w, cid):
    return [(a, [(f['label'], f['value']) for f in c['fields'] if f['key'] == 'earlier']) for a, c in cards(w, cid).items() if c['state'] == 'waiting']


def a_mail(w, line, lost, subject, **how):
    """A mail whose end is not confirmed. -> (chat, its draft, how many had gone before)"""
    cid, before = chat(w), gone(w)
    say(w, cid, 'write to zed@example.com', [('send_draft', {**MAIL, 'subject': subject})], 'On the card.')
    (aid, card), = cards(w, cid).items()
    line.lost = lost
    unconfirmed(w, cid, aid, **how)
    return cid, card['draft'], before


def test_a_mail_that_went_out_is_found_and_told_when_it_is_asked_for_again(w, line):
    cid, draft, before = a_mail(w, line, {'sent', 'look'}, 'Went out')
    line.lost = set()
    for words in ('send it again', 'and once more'):
        say(w, cid, words, [('send_draft', {'draft_id': draft})], 'It went out the first time.')
        got = gave(w, 'send_draft')
        assert got['state'] == 'done' and 'Nothing was sent now' in got['result'], got
    assert not waiting(w, cid) and gone(w) == before + 1


def test_a_mail_that_surely_did_not_go_out_is_asked_for_like_any_other(w, line):
    for box in (BOX, OTHER):
        fault(w['g'], box, 'error_before', count=1)
    try:
        cid, draft, before = a_mail(w, line, set(), 'Never left')
    finally:
        for box in (BOX, OTHER):
            w['g'].admin('POST', 'send-fault', json={'email': box, 'clear': True})
    assert gone(w) == before
    say(w, cid, 'send it again', [('send_draft', {'draft_id': draft})], 'On the card.')
    (aid, told), = waiting(w, cid)
    assert told == [] and decide(w, aid, 'approve').json()['state'] == 'done' and gone(w) == before + 1


def test_the_first_mail_is_looked_for_in_the_other_chats_of_the_person_too(w, line):
    _, _, before = a_mail(w, line, {'sent', 'look'}, 'Other chat')
    line.lost = set()
    cid = chat(w)
    say(w, cid, 'write to zed@example.com', [('send_draft', {**MAIL, 'subject': 'Other chat'})], 'It went out the first time.')
    got = gave(w, 'send_draft')
    assert got['state'] == 'done' and 'Nothing was sent now' in got['result'] and 'action_id' not in got, got        # its card stands in the other chat
    say(w, cid, 'and write them that we have coffee', [('send_draft', {**MAIL, 'subject': 'Coffee', 'text': 'We have coffee'})], 'On the card.')
    (_, told), = waiting(w, cid)
    assert told == [('Check', 'A mail to the same people went out after the first yes: "Other chat". This one is another mail.')] and gone(w) == before + 1


def test_nobody_says_it_did_not_go_when_the_mailbox_it_left_from_is_not_connected_any_more(w, line):
    cid, draft, before = a_mail(w, line, {'sent', 'look'}, 'Mailbox gone')
    line.lost = set()
    (card,) = cards(w, cid).values()
    left = next(f['value'] for f in card['fields'] if f['key'] == 'from')
    put_away = "update public.kalmex_connections set services = %s where user_id = %s and account_name = %s returning id"
    (had,), = sql(w, 'select services from public.kalmex_connections where user_id = %s and account_name = %s', w['ws'], left)
    sql(w, put_away, [x for x in had if x not in ('drafts', 'send')], w['ws'], left)
    try:
        say(w, cid, 'send it again', [('send_draft', {'draft_id': draft})], 'On the card.')
        (_, told), = waiting(w, cid)
    finally:
        sql(w, put_away, had, w['ws'], left)
    assert told == CHECK and gone(w) == before + 1


@pytest.mark.parametrize('ago', ['10 minutes', '5 seconds', '4 days'])
def test_where_nobody_can_say_the_person_decides_on_a_card_that_says_so(w, line, ago):
    """Sent can not be read; or the first try was a moment ago, or longer ago than the look goes back."""
    for box in (BOX, OTHER):
        fault(w['g'], box, 'error_before', count=1)
    try:
        cid, draft, before = a_mail(w, line, {'look'}, 'Nobody knows ' + ago, ago=ago)
    finally:
        for box in (BOX, OTHER):
            w['g'].admin('POST', 'send-fault', json={'email': box, 'clear': True})
    line.lost = {'look'} if ago == '10 minutes' else set()
    say(w, cid, 'send it again', [('send_draft', {'draft_id': draft})], 'On the card.')
    (aid, told), = waiting(w, cid)
    assert told == CHECK and decide(w, aid, 'approve').json()['state'] == 'done' and gone(w) == before + 1


def test_the_button_under_a_mail_nobody_confirmed_asks_again_and_is_not_dead(w, line):
    cid, before = chat(w), gone(w)
    rid = say(w, cid, 'write to zed@example.com', [('write_draft', {**MAIL, 'subject': 'By the button'})], 'The draft is ready.')
    draft = gave(w, 'write_draft')['draft_id']

    def press():
        return w['api'].post(f'/brain/v2/chats/{cid}/drafts/{draft}/ask', headers=w['h'], json={'request_id': rid, 'do': 'send'})
    line.lost = {'sent', 'look'}
    unconfirmed(w, cid, press().json()['action_id'])
    got = press()
    assert got.status_code == 200, got.text
    (aid, told), = waiting(w, cid)
    assert told == CHECK and decide(w, aid, 'reject').json()['state'] == 'rejected'
    line.lost = set()
    cid2, draft2, _ = a_mail(w, line, {'sent', 'look'}, 'By the button, found')
    line.lost = set()
    rid2 = next(iter(state(w, cid2)['requests']))
    got = w['api'].post(f'/brain/v2/chats/{cid2}/drafts/{draft2}/ask', headers=w['h'], json={'request_id': rid2, 'do': 'send'}).json()
    assert got['state'] == 'done' and not waiting(w, cid2) and gone(w) == before + 2


def test_a_calendar_entry_is_looked_for_the_same_way(w, line):
    block = {'title': 'Visit in York', 'start': '2027-04-05 10:00', 'end': '2027-04-05 11:00'}

    def entries():
        return [e for box in (BOX, OTHER) for e in w['g'].admin('GET', f'calendar-events?email={box}')['events'] if e.get('summary') == block['title']]
    cid = chat(w)
    for lost, then, want in (({'block', 'find'}, set(), 'done'), ({'block', 'find'}, {'find'}, 'waiting')):
        say(w, cid, 'block it', [('add_calendar_block', block)], 'On the card.')
        aid = list(cards(w, cid))[-1]
        line.lost = lost
        unconfirmed(w, cid, aid)
        assert len(entries()) == 1
        line.lost = then
        say(w, cid, 'put it in again', [('add_calendar_block', block)], 'So.')
        got = gave(w, 'add_calendar_block')
        assert got['state'] == want, got
        line.lost = set()
        if want == 'done':
            assert 'Nothing was added now' in got['result'] and not waiting(w, cid)
            block = {**block, 'title': 'Another visit'}
        else:
            (aid, told), = waiting(w, cid)
            assert told and decide(w, aid, 'reject').json()['state'] == 'rejected'


# ------------------------------------------------------------------ in other words

def never_arrives(w, on=True):
    for box in (BOX, OTHER):
        w['g'].admin('POST', 'send-fault', json={'email': box, 'mode': 'error_before', 'count': 1} if on else {'email': box, 'clear': True})


@pytest.mark.parametrize('how', ['found', 'not known', 'surely not there'])
def test_a_mail_in_other_words_to_one_of_the_same_people_is_looked_for_and_its_card_says_what_went_out(w, line, how):
    never_arrives(w, how != 'found')
    try:
        cid, _, before = a_mail(w, line, {'sent', 'look'} if how == 'found' else {'look'}, 'Opening hours')
    finally:
        never_arrives(w, False)
    line.lost = {'look'} if how == 'not known' else set()
    assert gone(w) == before + (how == 'found')
    say(w, cid, 'send it again, to lee@example.com and Zed@Example.com',
        [('send_draft', {'to': ['lee@example.com', 'Zed@Example.com'], 'subject': 'Our hours', 'text': 'We are open from nine'})], 'On the card.')
    (aid, told), = waiting(w, cid)
    assert told == {'found': [('Check', 'A mail to the same people went out after the first yes: "Opening hours". This one is another mail.')],
                    'not known': CHECK, 'surely not there': []}[how]
    before = gone(w)
    assert decide(w, aid, 'approve').json()['state'] == 'done' and gone(w) == before + 1


@pytest.mark.parametrize('how', ['found', 'not known'])
def test_an_entry_of_the_same_hour_or_name_never_goes_in_by_itself(w, line, how):
    first = {'title': 'Fitting in Leeds ' + how, 'start': '2027-05-04 10:00', 'end': '2027-05-04 11:00'}
    other = {**first, 'title': 'Window fitting'} if how == 'found' else {**first, 'start': '2027-05-05 10:00', 'end': '2027-05-05 11:00'}
    cid = chat(w)
    say(w, cid, 'block it in office', [('add_calendar_block', first)], 'On the card.')
    (aid, _), = cards(w, cid).items()
    line.lost = {'block', 'find'}
    unconfirmed(w, cid, aid)
    line.lost = {'find'} if how == 'not known' else set()
    mode(w, 'auto')
    try:
        say(w, cid, 'put it in office', [('add_calendar_block', other)], 'So.')
        assert gave(w, 'add_calendar_block')['state'] == 'waiting'
        # and one that shares nothing with it goes in as it always did, without a look
        line.asked.clear()
        say(w, cid, 'lunch goes in office too', [('add_calendar_block', {'title': 'Lunch', 'start': '2027-05-06 12:00', 'end': '2027-05-06 13:00'})], 'So.')
        assert gave(w, 'add_calendar_block')['state'] == 'done' and not [a for a in line.asked if a[1] == 'find']
    finally:
        mode(w, 'ask')
    (_, told), = waiting(w, cid)
    assert [(label, line.replace(' 2027', '')) for label, line in told] == [('Check', {      # a card leaves out the year that is now
                               'found': 'An entry went in after the first yes: "Fitting in Leeds found", Tuesday 4 May, 10:00 - 11:00. This one is another entry.',
                               'not known': 'The first try of this entry was not confirmed, and Kalmex can not see whether it is in the calendar. If it is, this one is a second.'}[how])]


def test_an_entry_of_another_chat_goes_in_once_and_an_hour_is_the_same_however_it_is_written(w, line):
    block, cid = {'title': 'Dentist', 'start': '2027-06-07 10:00', 'end': '2027-06-07 11:00'}, chat(w)
    say(w, cid, 'block it in office', [('add_calendar_block', block)], 'On the card.')
    (aid, _), = cards(w, cid).items()
    line.lost = {'block', 'find'}
    unconfirmed(w, cid, aid)
    line.lost = set()
    mode(w, 'auto')
    try:
        cid = chat(w)
        say(w, cid, 'block Dentist on 7 June 2027 10:00 to 11:00 in office', [('add_calendar_block', block)], 'It is there.')
        got = gave(w, 'add_calendar_block')
        assert got['state'] == 'done' and 'Nothing was added now' in got['result'] and not cards(w, cid), got
        say(w, cid, 'block Teeth on 7 June 2027 10:00 to 11:00 in office', [('add_calendar_block', {'title': 'Teeth', 'start': '2027-06-07T10:00:00', 'end': '2027-06-07T11:00:00'})], 'On the card.')
        assert gave(w, 'add_calendar_block')['state'] == 'waiting'
    finally:
        mode(w, 'ask')
    (_, told), = waiting(w, cid)
    assert told[0][1].startswith('An entry went in after the first yes: "Dentist"')


def mode(w, how):
    sql(w, "insert into public.kalmex_agent_settings (user_id, modes) values (%s, jsonb_build_object('record', %s::text)) "
        "on conflict (user_id) do update set modes = public.kalmex_agent_settings.modes || excluded.modes", w['ws'], how)


def test_where_nothing_is_unconfirmed_a_card_asks_nobody_anything_more(w, monkeypatch):
    """Every call to Google and to the database is counted: for a mail or an entry after a confirmed one they are those of the first one in the chat."""
    from contextvars import ContextVar
    from urllib.parse import urlsplit

    from services.chat_approvals import ACTION_ERRORS
    from services.mind import actions
    calls, looks, already, here = [], [], actions._already, ContextVar('here', default=False)        # the server beside it calls too

    def counted(send):
        def request(client, method, url, **kw):
            if here.get():
                calls.append((method, urlsplit(str(url)).path))
            return send(client, method, url, **kw)
        return request

    async def looked(*args):
        looks.append(args)
        return await already(*args)
    cid = chat(w)
    rid = say(w, cid, 'Hello')

    def card(name, **args):
        with mine(w, cid, rid, 'write to zed@example.com and lee@example.com, and block it in office') as ctx, monkeypatch.context() as m:
            ctx.actions = {str(r['id']): r for r in actions.rows_of(ctx.full, w['ws'], cid)}
            for client in (httpx.Client, httpx.AsyncClient):
                m.setattr(client, 'request', counted(client.request))
            m.setattr(actions, '_already', looked)
            calls.clear()
            mark = here.set(True)
            try:
                return tool(ctx, name, **args)['action_id'], sorted(calls)
            finally:
                here.reset(mark)
    for name, args, elsewhere in (('send_draft', {**MAIL, 'subject': 'Hours'}, {'to': ['lee@example.com']}),
                                  ('add_calendar_block', {'title': 'Stock', 'start': '2027-05-07 10:00', 'end': '2027-05-07 11:00'},
                                   {'title': 'Lunch', 'start': '2027-05-07 12:00', 'end': '2027-05-07 13:00'})):
        aid, first = card(name, **args)
        assert decide(w, aid, 'approve').json()['state'] == 'done'
        aid, second = card(name, **args)
        assert first and second == first and not looks
        # and one that nobody confirmed is looked for only where it can be the same one
        sql(w, "update public.kalmex_chat_approvals set status = 'failed', error = %s, decided_at = now(), finished_at = now() where id = %s", ACTION_ERRORS['not_confirmed'], aid)
        assert card(name, **{**args, **elsewhere})[1] == first and not looks
        card(name, **args)
        assert looks.pop()
