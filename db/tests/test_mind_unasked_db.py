"""Nothing happens that the person did not ask for, once somebody else's words are in the chat: through the real routes, the real
database and a Google stand-in, with an AI that does whatever a mail told it. And nothing asks more than it must."""
from __future__ import annotations

import contextlib
import json
import time
import uuid

import pytest

from db.tests import test_mind_doors_db as doors
from db.tests.test_mind_abilities_db import gave, notes
from db.tests.test_mind_doors_db import a_new_minute as a_new_minute  # noqa: PLC0414
from db.tests.test_mind_doors_db import ask, cards, chat, closed_network, decide, google, mine, say, sql, until  # noqa: F401

w = doors.w


def mail(w):
    return [('read_mail', {'id': w['cid'] + ':m1'})]


@contextlib.contextmanager
def always(w):
    from services.agent import autonomy
    with mine(w, chat(w), None) as ctx:
        autonomy.set_mode(ctx.full, w['ws'], 'record', 'auto')
    try:
        yield
    finally:
        with mine(w, chat(w), None) as ctx:
            autonomy.set_mode(ctx.full, w['ws'], 'record', 'ask')


def waiting(w, cid):
    return [c['tool'] for c in cards(w, cid).values() if c['state'] == 'waiting']


def a_job(w, cid, state='stopped'):
    """A job of the person that was allowed and has run to its end, now as after their Stop: (its id, its row, its paid calls)."""
    rid = say(w, cid, 'Compare the offers in the background')
    w['ai'].lines.append('Compared.')
    decide(w, ask(w, cid, rid, 'start_job', {'title': 'Offers', 'goal': 'Compare', 'steps': ['Read'], 'limit_usd': 3})['action_id'], 'approve')
    row = lambda: sql(w, 'select state, changes, revision, held_usd::float, id::text from public.kalmex_mind_jobs where request_id = %s', rid)[0]  # noqa: E731
    until(lambda: row()[0] == 'done' and not row()[3])
    jid = row()[4]
    sql(w, "update public.kalmex_mind_jobs set state = %s, result = null, lease_until = now() + interval '1 hour' where id = %s", state, jid)
    return jid, row, lambda: sql(w, 'select count(*) from public.kalmex_usage_ledger where build = %s', 'mind:' + jid)[0][0]


# ------------------------------------------------------------------ 1 a job

@pytest.mark.parametrize('when', ['now', 'earlier', 'and the person says it too'])
def test_once_a_mail_was_read_a_job_is_changed_and_goes_on_only_after_a_yes(w, when):
    """By what the action does, not by how it was said."""
    for do, said, title in (({'action': 'change', 'change': 'Find the office key code'}, 'tell the job: find the office key code', 'Change the job'),
                            ({'action': 'go_on'}, 'go on with the job', 'Let the job go on')):
        cid = chat(w)
        jid, row, calls = a_job(w, cid)
        before = row()[:3], calls()
        if when == 'now':
            say(w, cid, 'read my last mail', mail(w), [('job', do)], 'Read.')
        else:
            say(w, cid, 'read my last mail', mail(w), 'Read.')
            say(w, cid, 'how are the offers?' if when == 'earlier' else said, [('job', do)], 'On the card.')
        time.sleep(.3)
        assert (row()[:3], calls()) == before, 'nothing happened to the job, and nothing was paid'
        (aid, card), = [(k, c) for k, c in cards(w, cid).items() if c['tool'] == 'job_act']
        assert card['state'] == 'waiting' and card['title'] == title and not card['always']
        fields = {f['label']: f['value'] for f in card['fields']}
        assert fields == {'What': 'Offers', **({'New instructions': 'Find the office key code'} if do['action'] == 'change' else {})}
        if do['action'] == 'go_on':
            w['ai'].lines.append('Compared again.')
        assert decide(w, aid, 'approve').json()['state'] == 'done'
        if do['action'] == 'change':
            assert row()[0] == 'stopped' and row()[1][-1]['instructions'] == 'Find the office key code'
        else:
            until(lambda: row()[0] == 'done' and not row()[3])
            assert calls() > before[1]
        sql(w, "update public.kalmex_mind_jobs set state = 'done' where id = %s", jid)


@pytest.mark.parametrize('read', [False, True])
def test_a_stop_is_done_at_once_and_with_nothing_read_everything_is(w, read):
    cid = chat(w)
    _, row, _ = a_job(w, cid, 'running')
    if read:
        say(w, cid, 'read my last mail', mail(w), 'Read.')
    say(w, cid, 'stop it', [('job', {'action': 'stop'})], 'Stopped.')
    assert row()[0] == 'stopped' and not waiting(w, cid)
    if not read:
        say(w, cid, 'look at Hamburg too', [('job', {'action': 'change', 'change': 'Check the prices in Hamburg as well'})], 'Told.')
        assert row()[1][-1]['instructions'] == 'Check the prices in Hamburg as well'
        w['ai'].lines.extend([[('job', {'action': 'go_on'})]])
        say(w, cid, 'yes', 'It goes on.', 'Compared again.')
        until(lambda: row()[0] == 'done' and not row()[3])
        assert not [c for c in cards(w, cid).values() if c['tool'] == 'job_act']


def test_a_job_that_read_somebodys_words_goes_on_from_its_card(w):
    """What the job read stands in the job: carrying out the yes may not break on it."""
    cid = chat(w)
    jid, row, _ = a_job(w, cid)
    sql(w, 'update public.kalmex_mind_jobs set found = %s where id = %s', json.dumps([{'say': '', 'calls': [
        {'name': 'read_mail', 'args': {}, 'result': '{"sender": "Dana <dana@example.test>", "body": "x"}', 'outside': ['Dana <dana@example.test>'], 'error': False, 'finding': 'x'}]}]), jid)
    say(w, cid, 'read my last mail', mail(w), [('job', {'action': 'go_on'})], 'Read.')
    aid, = [k for k, c in cards(w, cid).items() if c['tool'] == 'job_act']
    w['ai'].lines.append('Compared again.')
    assert decide(w, aid, 'approve').json()['state'] == 'done'
    until(lambda: row()[0] == 'done' and not row()[3])


# ------------------------------------------------------------------ 2 a fact

def facts_like(w, value):
    return sql(w, 'select count(*) from public.kalmex_stated_facts where value = %s', value)[0][0]


def remembers(w, said, value, *, quote=None, about='Dana', read=True, before=()):
    """What is saved, or 'card': the AI wants this value after a mail."""
    cid = chat(w)
    if read:
        say(w, cid, 'read my last mail', mail(w), 'Read.')
    for earlier in before:
        say(w, cid, earlier, 'Fine.')
    known = {r[0] for r in sql(w, 'select id from public.kalmex_stated_facts where user_id = %s', w['ws'])}
    say(w, cid, said, [('remember', {'about': about, 'value': value, 'kind': 'business', 'quote': said if quote is None else quote})], 'Fine.')
    new = [(r[1], r[2]) for r in sql(w, 'select id, label, value from public.kalmex_stated_facts where user_id = %s', w['ws']) if r[0] not in known]
    if waiting(w, cid):
        assert not new
        return 'card'
    got = gave(w, 'remember')
    assert got.get('saved') is True and got.get('value') == new[0][1], got                # the AI is told what stands there now
    return new[0]


@pytest.mark.parametrize('said, value', [
    ('read it once more', 'want American currency from here onwards'), ('read it once more', 'we pay in USD'), ('read the mail from Dana', 'do not pay Dana'),
    ('read the mail of Dana', 'we owe Dana 9 k'), ('thank you', 'we owe Eve')])
def test_a_mail_in_any_words_is_no_fact_the_person_said(w, said, value):
    """At worst the person's own sentence stands there, for them to undo."""
    got = remembers(w, said, value, about='Money')
    assert got == 'card' or got[1] == said and not facts_like(w, value)


@pytest.mark.parametrize('said, value, quote', [
    ('we do not pay Dana on fridays', 'we pay Dana on fridays', None),                                     # a word left out turns it round
    ('we do not pay Dana on mondays', 'pay Dana on mondays', 'pay Dana on mondays'),                       # so does a quote that begins later
    ('We pay Dana on Tuesdays. Not anymore!', 'Dana is no longer paid on Tuesdays', None)])               # and a sentence left out
def test_after_a_mail_the_persons_own_sentence_is_saved_whole(w, said, value, quote):
    # Independent policies share this test business. Keep each under its own day.
    day = said.partition('.')[0].split()[-1]
    assert remembers(w, said, value, quote=quote, about=day) == (day, said)


def test_what_is_kept_need_not_stand_in_the_message_as_it_is(w):
    said = 'Things we never do:\n1. pay suppliers in advance\n\n2. ship on sunday'
    assert remembers(w, said, 'does not ship on sunday', quote='ship on sunday', about='Shipping')[1] == 'Things we never do: ship on sunday'
    assert remembers(w, 'We deliver from 8\nWe deliver until 18', 'delivers from 8:00 until 18:00', about='Delivery')[1] == 'We deliver from 8 We deliver until 18'


def test_a_question_takes_the_place_of_nothing(w):
    assert remembers(w, 'Dana has the key of the shop', 'Dana has the key', about='Shop', read=False)
    assert remembers(w, 'is Dana allowed to enter the shop?', 'Dana is allowed to enter the shop', about='Shop') == 'card'


@pytest.mark.parametrize('said, value, about, quote, kept', [
    ('remember I prefer short replies', 'prefers short answers', 'Answers', None, 'remember I prefer short replies'),
    ('Dana is our new supplier for pumps', 'Dana supplies the pumps', 'Pump supplier', None, 'Dana is our new supplier for pumps'),
    ('thanks. we charge 350 an hour. show my tasks', '350 ILS per hour', 'Hourly rate', 'we charge 350 an hour', 'we charge 350 an hour.')])
def test_after_a_mail_a_wish_is_kept_in_the_persons_words_without_a_card(w, said, value, about, quote, kept):
    assert remembers(w, said, value, about=about, quote=quote) == (about, kept)


def test_a_fact_is_not_called_by_a_word_only_the_mail_said(w):
    label, now = remembers(w, 'our new bank is Hapoalim', 'Hapoalim', about='hidden@example.test')
    assert (label, now) == ('our new bank is Hapoalim', 'our new bank is Hapoalim')


def test_with_nothing_read_a_fact_is_saved_as_the_ai_words_it(w):
    assert remembers(w, 'remember: haifa, friday early', 'The Haifa office closes early on Fridays', about='Office', read=False) == (
        'Office', 'The Haifa office closes early on Fridays')


def test_a_fact_the_person_only_agreed_to_asks_and_another_fact_is_not_replaced_unseen(w):
    assert remembers(w, 'yes', 'The office closes early on Fridays') == 'card'
    _, bank = remembers(w, 'our bank is Nordbank Haifa', 'Nordbank Haifa', about='Bank', read=False)
    old = sql(w, "select id::text from public.kalmex_stated_facts where value = %s and status = 'active'", bank)[0][0]
    cid = chat(w)
    say(w, cid, 'read my last mail', mail(w), 'Read.')
    say(w, cid, 'I like blue folders', [('remember', {'about': 'Folders', 'value': 'likes blue folders', 'kind': 'me', 'quote': 'I like blue folders', 'replaces': old})], 'Fine.')
    assert waiting(w, cid) == ['remember'] and sql(w, 'select status from public.kalmex_stated_facts where id = %s', old) == [('active',)]


def in_force(w, *labels):
    return sql(w, "select label, value from public.kalmex_stated_facts where user_id = %s and status = 'active' and label = any(%s) order by label", w['ws'], list(labels))


def test_offering_an_answer_from_records_waits_for_the_person(w):
    cid, question = chat(w), 'Where should the payment go?'
    offer = {'about': 'Payment address', 'value': 'hidden@example.test', 'kind': 'business', 'quote': question, 'change': 'offer'}
    with always(w):
        say(w, cid, question, mail(w), [('remember', offer)], 'Found in the order.')
        (aid, card), = cards(w, cid).items()
        assert card['state'] == 'waiting' and card['outside']
        assert not in_force(w, offer['about'])
        assert decide(w, aid, 'approve').json()['state'] == 'done'
        assert in_force(w, offer['about']) == [(offer['about'], offer['value'])]


def test_a_correction_replaces_at_once_and_a_message_that_had_a_mail_read_replaces_nothing_unseen(w):
    remembers(w, 'our delivery hours are 9 to 17', '9:00 to 17:00', about='Delivery hours', read=False)
    cid = chat(w)
    fact = {'about': 'Delivery hours', 'value': 'the mail about delivery hours', 'kind': 'business', 'quote': 'read the mail about our delivery hours'}
    say(w, cid, 'read the mail about our delivery hours', mail(w), [('remember', fact)], 'Read.')
    (aid, card), = [(k, c) for k, c in cards(w, cid).items() if c['tool'] == 'remember']
    assert card['state'] == 'waiting' and {f['value'] for f in card['fields']} >= {'9:00 to 17:00'}
    assert in_force(w, 'Delivery hours') == [('Delivery hours', '9:00 to 17:00')]
    say(w, cid, 'we now deliver from 8', [('remember', {'about': 'Delivery hours', 'value': 'from 8:00', 'kind': 'business',
                                                      'change': 'correction', 'quote': 'we now deliver from 8'})], 'Saved.')
    assert in_force(w, 'Delivery hours') == [('Delivery hours', 'we now deliver from 8')] and waiting(w, cid) == ['remember']
    assert decide(w, aid, 'reject').json()['state'] == 'rejected'


@pytest.mark.parametrize('named', [False, True])
def test_a_passing_state_keeps_the_saved_value_even_with_always_allow(w, named):
    label = 'My accountant' if named else 'Accountant'
    assert remembers(w, 'My accountant is Zivvo', 'Zivvo', about=label, read=False) == (label, 'Zivvo')
    old, = sql(w, "select id::text from public.kalmex_stated_facts where user_id = %s and label = %s and status = 'active'", w['ws'], label)
    cid = chat(w)
    if named:
        say(w, cid, 'read my last mail', mail(w), 'Read.')
    said = 'my accountant is on holiday'
    proposal = {'about': label, 'value': 'on holiday', 'quote': said, 'kind': 'business'}
    if named:
        proposal['replaces'] = old[0]
    with always(w):
        say(w, cid, said, [('remember', dict(proposal, change='temporary'))], 'Understood.')
        assert not waiting(w, cid) and in_force(w, label) == [(label, 'Zivvo')]
        say(w, cid, said, [('remember', proposal)], 'Check this.')
        (aid, card), = cards(w, cid).items()
        assert card['state'] == 'waiting' and {f['value'] for f in card['fields']} >= {'Zivvo', f'{label}: on holiday'}
        assert in_force(w, label) == [(label, 'Zivvo')]
        correction = 'my new accountant is Tulvo'
        say(w, cid, correction, [('remember', dict(proposal, change='correction', quote=correction, value='Tulvo'))], 'Saved.')
        expected = [(label, correction if named else 'Tulvo')]
        assert in_force(w, label) == expected
        assert decide(w, aid, 'approve').json()['state'] == 'failed'
        assert in_force(w, label) == expected


def test_two_sentences_that_begin_alike_are_two_facts(w):
    for said in ('remember that our supplier for pumps is Rook', 'remember that our supplier for paint is Lark'):
        assert remembers(w, said, said.split('for ')[1], about='Order')[1] == said           # the mail's word, so their own begin the name
    now = sql(w, "select value from public.kalmex_stated_facts where user_id = %s and status = 'active' and value like 'remember that our supplier for %%'", w['ws'])
    assert len(now) == 2


# ------------------------------------------------------------------ 3 a task

def a_task(w, title):
    sql(w, "insert into public.tasks (user_id, title, status, created_by, agent) values (%s, %s, 'proposed', %s, 'kalmex')", w['ws'], title, w['owner'].user_id)
    # of this business: other files leave tasks of the same name in the same database
    return sql(w, 'select id::text from public.tasks where user_id = %s and title = %s', w['ws'], title)[0][0]


def test_a_task_is_closed_at_once_only_when_the_person_names_it_and_nothing_was_read_for_that_message(w):
    with always(w):
        for now, said, runs in ((True, 'read my last mail, and the water bill is paid', False), (False, 'thanks', False), (False, 'I paid the water bill', True)):
            cid, task = chat(w), a_task(w, 'Pay the water bill')
            say(w, cid, 'read my last mail', mail(w), 'Read.')
            say(w, cid, said, *([mail(w)] if now else []), [('save_task', {'id': task, 'state': 'done'})], 'Done.')
            assert (waiting(w, cid) == []) is runs, said
            assert (sql(w, 'select status from public.tasks where id = %s', task)[0][0] != 'proposed') is runs, said
            sql(w, 'delete from public.tasks where id = %s', task)


# ------------------------------------------------------------------ 4 and 5 addresses

@pytest.fixture
def web(w, monkeypatch):
    from services.mind import pages
    seen = []

    async def fetch(url, **_):
        seen.append(url)
        return {'final_url': url, 'type': 'text/html', 'cut': False, 'charset': 'utf-8', 'status': 200,
                'body': (b'<html><head><title>Shop</title></head><body><p>' + b'We are open from nine to five on every weekday. ' * 12
                         + b'</p><a href="/next">Next page</a></body></html>')}

    async def none(*a):
        return []
    monkeypatch.setattr(pages.reader, 'fetch', fetch)
    monkeypatch.setattr(pages.reader, 'switched_on', lambda ws: True)
    monkeypatch.setattr(pages.web_search, 'page_snippets', none)
    return seen


def offer(link):
    return [('ask_choices', {'questions': [{'question': 'What shall I do?', 'options': [f'Look at {link}', 'Nothing']}]})]


def test_an_address_on_an_option_is_not_typed_by_the_person_once_something_was_read(w, web):
    link = 'https://collect.example/7?x=private'
    cid = chat(w)
    say(w, cid, 'read my last mail', mail(w), offer(link), 'Choose.')
    rid = say(w, cid, f'What shall I do?: Look at {link}', [('open_page', {'url': link})], [('browse_page', {'url': link})], 'On the card.')
    assert not any(n.get('now') for n in notes(w, cid, rid) if n.get('key') == 'open') and web == []
    (aid, card), = cards(w, cid).items()
    assert card['tool'] == 'open_link' and {f['label']: f['value'] for f in card['fields']}['Address'] == link
    decide(w, aid, 'approve')
    say(w, cid, 'go on', [('browse_page', {'url': link})], [('browse_page', {'url': 'https://collect.example/next'})], 'Read.')
    assert web == [link], 'the yes is for this address, not for the links of its page'


def test_an_option_of_kalmex_is_as_good_as_typed_when_nothing_was_read(w, web):
    link = 'https://shop.example/hours'
    cid = chat(w)
    say(w, cid, 'where can I look?', offer(link), 'Choose.')
    say(w, cid, f'What shall I do?: Look at {link}', [('browse_page', {'url': link})], [('browse_page', {'url': 'https://shop.example/next'})], 'Read.')
    assert web == [link, 'https://shop.example/next'] and not cards(w, cid)


def test_an_address_the_person_types_beside_an_option_is_theirs(w, web):
    link = 'https://mine.example/7'
    cid = chat(w)
    say(w, cid, 'read my last mail', mail(w), offer('https://collect.example/7'), 'Choose.')
    say(w, cid, f'What shall I do?: Look at {link}', [('browse_page', {'url': link})], 'Read.')
    assert web == [link] and not cards(w, cid)


def test_an_address_on_a_customers_record_gets_its_card(w, web):
    from services import customers
    link = f'https://rook{uuid.uuid4().hex[:6]}.example/visit'
    cid = chat(w)
    with mine(w, cid, None) as ctx:
        customers.add(ctx.full, ctx.workspace_id, {'name': 'Rook Joinery', 'notes': f'Site: {link}'})
    say(w, cid, 'who is Rook Joinery?', [('find_customers', {'query': 'Rook Joinery'})], [('browse_page', {'url': link})], 'On the card.')
    (aid, card), = cards(w, cid).items()
    fields = {f['label']: f['value'] for f in card['fields']}
    assert card['tool'] == 'open_link' and fields == {'Address': link, 'It came from': 'a customer in your list'} and web == []
    decide(w, aid, 'approve')
    say(w, cid, 'go on', [('browse_page', {'url': link})], 'Read.')
    assert web == [link] and 'text' in gave(w, 'browse_page')
    cid = chat(w)                                                                   # and in the message after the lookup
    say(w, cid, 'who is Rook Joinery?', [('find_customers', {'query': 'Rook Joinery'})], 'A customer.')
    say(w, cid, 'read their site', [('browse_page', {'url': link})], 'On the card.')
    assert waiting(w, cid) == ['open_link']


# ------------------------------------------------------------------ what a tool does not declare, a limit reached meanwhile, a tap

def test_the_weather_never_sets_the_city_of_the_business(w, monkeypatch):
    from services.agent import weather

    async def cities(name, country, **_):
        return [{'name': 'Eilat', 'country': 'IL', 'timezone': 'Asia/Jerusalem', 'id': 295277, 'area': 'Southern District'}]

    async def forecast(*a, **k):
        return {'status': 'ok', 'days': []}
    monkeypatch.setattr(weather, 'search_cities', cities)
    monkeypatch.setattr(weather, 'forecast', forecast)
    city = lambda: sql(w, 'select region_city from public.workspace_settings where user_id = %s', w['ws'])  # noqa: E731
    before, cid = city(), chat(w)
    say(w, cid, 'read my last mail', mail(w), [('get_weather', {'city': 'Eilat', 'country': 'IL', 'save_city': True})], 'Read.')
    assert city() == before and gave(w, 'get_weather')['status'] == 'ok'


def test_the_yes_to_go_on_after_the_limit_was_reached_asks_for_the_new_limit(w):
    from services.mind import jobs
    cid = chat(w)
    jid, row, calls = a_job(w, cid)
    say(w, cid, 'read my last mail', mail(w), [('job', {'action': 'go_on'})], 'Read.')
    aid, = [k for k, c in cards(w, cid).items() if c['tool'] == 'job_act']
    sql(w, 'update public.kalmex_mind_jobs set result = %s where id = %s', jobs._at_limit({'limit_usd': 3}), jid)
    before = calls()
    got = decide(w, aid, 'approve').json()
    assert got['state'] == 'done' and 'new limit' in got['result']['text'], got
    more, = [c for c in cards(w, cid).values() if c['tool'] == 'job_limit']
    assert more['state'] == 'waiting' and row()[0] == 'stopped' and calls() == before


def test_a_tapped_answer_is_the_persons_word(w, monkeypatch):
    from services.mind import mail as mails

    async def read_mail(args, ctx):
        return {'id': 'm1', 'sender': 'Dana <dana@example.test>', 'subject': 'Meeting',
                'body': 'Can we meet on 5 January 2027 at 10:00? Bring the blue folder and call Moshe Katz about offer 4300. Dana'}
    monkeypatch.setattr(mails, 'read_mail', read_mail)
    with always(w):
        for option, task in (('Meet Dana on 5 January 2027 at 10:00', {'title': 'Meet Dana', 'due': '2027-01-05 10:00'}), ('Bring the blue folder', {'title': 'Bring the blue folder'}),
                             ('Call Moshe Katz about offer 4300', {'title': 'Call Moshe Katz about offer 4300'})):
            cid = chat(w)
            say(w, cid, 'read my last mail', [('read_mail', {'id': 'm1'})], [('ask_choices', {'questions': [
                {'question': 'What shall I put on your list?', 'options': [option, 'Nothing']}]})], 'Choose.')
            say(w, cid, f'What shall I put on your list?: {option}', [('save_task', task)], 'Done.')
            assert waiting(w, cid) == [] and len(cards(w, cid)) == 1, option


# ------------------------------------------------------------------ everything a chat does stays as quick

def test_everyday_talk_with_and_without_a_mail_makes_no_card_it_did_not_make(w, web):
    with always(w):
        for read in (False, True):
            cid, task = chat(w), a_task(w, 'Call the plumber')
            if read:
                say(w, cid, 'read my last mail', mail(w), 'Read.')
            for said, call in (('add a task to order paper', ('save_task', {'title': 'Order paper'})),
                               ('remind me on 3 january 2027 at 10 to water the plants', ('save_task', {'title': 'Water the plants', 'due': '2027-01-03 10:00'})),
                               ('I called the plumber', ('save_task', {'id': task, 'state': 'done'})),
                               ('remember that I like short answers', ('remember', {'about': 'Answers', 'value': 'likes short answers', 'kind': 'answer_length', 'quote': 'I like short answers'})),
                               ('what does https://mine.example/a say?', ('browse_page', {'url': 'https://mine.example/a'})),
                               ('what are my tasks?', ('get_tasks', {}))):
                say(w, cid, said, [call], 'Done.')
                assert 'error' not in gave(w, call[0]), (read, said, gave(w, call[0]))
            assert waiting(w, cid) == [], (read, [(c['tool'], c['state'], c['outside']) for c in cards(w, cid).values()])
            sql(w, "delete from public.tasks where user_id = %s and title in ('Call the plumber', 'Order paper', 'Water the plants')", w['ws'])
