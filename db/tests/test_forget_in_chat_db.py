"""Private data: a forget in the chat, on a database built with every migration and the real forget (the card and its yes,
services/mind/actions.py; begin, scan and finish from the Facts window). Afterwards the fact's words stand in no answer,
note or feed a model can read. No model: the card is made as the chat's own tool makes it.

    F1  the card, the yes, then the erase for good: every message that showed the words is hidden from every model reader;
        the facts window and the model's history hold no word of it
    F2  a card that is refused forgets nothing, also when a yes comes after it
    F3  another person of the business saying yes on the card forgets nothing
    F4  the same yes twice: one forget, no error
    F5  a fact changed in another window between the card and the yes is not removed
"""
from __future__ import annotations

import json

import pytest

from db.tests.test_chat_remember_db import client_of, forget_card, new_chat, press, w, window  # noqa: F401
from db.tests.test_facts_isolation import db  # noqa: F401
from db.tests.test_request_record import as_person, begin, call

QUOTE = 'the safe combination is 7351'
WORDS = 'Remember that the safe combination is 7351.'


def asked(w, who, cid, message, fids, shows='', **more):
    """The person asks to forget, the chat answers beside the card: (the message, its card). An answer that shows the fact
    says so, as the chat's own answers do."""
    with db(w['s']) as c:
        rid, _ = begin(c, w[who], w['ws'], cid, message)
    aid = forget_card(w, who, cid, rid, fids)
    if shows:
        more['routing'] = {'model_sources': {'request': [], 'fact': list(fids)}}
    answer(w, who, rid, f'Forget {shows}? See the card.' if shows else 'See the card.', **more)
    return rid, aid


def answer(w, who, rid, text, **more):
    with db(w['s']) as c, as_person(c, w[who], w['ws']):
        call(c, 'kalmex_request_answer', w['ws'], rid, {'kind': 'answer', 'text': text, **more})


def told(w, who, cid, note):
    """A later message whose answer only says that the forget happened."""
    with db(w['s']) as c:
        rid, _ = begin(c, w[who], w['ws'], cid, 'Is it done?')
    answer(w, who, rid, note, routing={'fact_receipt': True})
    return rid


def assert_receipt(w, cid, rid, note):
    from services.brain.record import DbRecord
    person, ws = w['owner'], w['ws']
    events = DbRecord(client_of(person, ws), ws, cid).events_after(0)
    assert any(e['request_id'] == rid and e['type'] == 'answer.committed' and note in json.dumps(e['data'])
               for e in events)
    with db(w['s']) as c:
        assert not c.execute('select 1 from kalmex_private.fact_trail where reader_id=%s', (rid,)).fetchone()
        with as_person(c, person, ws):
            assert not c.execute('select 1 from kalmex_private.hidden_derivatives() h where h=%s', (rid,)).fetchone()


def keep(w, label, value, quote, subject, message):
    from db.tests.test_chat_remember_db import say, written
    got = written(w, 'owner', say(w, 'owner', message), label=label, value=value, quote=quote, subject=subject)
    assert got['status'] == 'active', got
    return window(w, 'owner')[label]['id']


def feed_text(w, who, cid) -> str:
    """Everything the model's history of this chat gives back, as the model reads it."""
    from services.brain.model_feed import chat_rows
    return json.dumps(chat_rows(client_of(w[who], w['ws']), w['ws'], cid, 50), default=str)


def test_f1_the_yes_forgets_the_erase_deletes_and_no_model_reader_holds_the_words(w):
    s, ws, person = w['s'], w['ws'], w['owner']
    fid = keep(w, 'Safe combination', '7351', QUOTE, 'safe.combination', WORDS)
    cid = new_chat(s, person, ws)
    # an answer that asked in its own words, as an earlier version stored it: its note names the fact
    with db(s) as c:
        older, _ = begin(c, person, ws, cid, 'Can you forget it?')
    answer(w, 'owner', older, 'That would forget it.\n\nSafe combination: 7351', notes=[{'forget_confirm': [{'ids': [fid], 'marks': ['-']}]}])
    question, aid = asked(w, 'owner', cid, 'Please forget the safe combination.', [fid], 'Safe combination: 7351')
    assert window(w, 'owner')['Safe combination']['status'] == 'active', 'asking removes nothing'
    done = press(w, 'owner', aid)
    assert done.status_code == 200 and done.json()['state'] == 'done', done.text
    assert window(w, 'owner')['Safe combination']['status'] == 'forgotten'
    feed = feed_text(w, 'owner', cid)
    assert '7351' not in feed and 'safe combination' not in feed.lower(), feed
    assert s.call('POST', f'/facts/{fid}/erase', person.token, ws).status_code == 200
    rid = told(w, 'owner', cid, 'Permanently erased 1 fact.')
    assert_receipt(w, cid, rid, 'Permanently erased 1 fact.')
    assert 'Safe combination' not in window(w, 'owner')
    with db(s) as c:
        marks = c.execute("select role,kind,fact_id from public.kalmex_turn_marks where user_id=%s and label=%s",
                          (ws, 'Safe combination')).fetchall()
        assert ('source', 'erased', None) in marks and all(kind == 'erased' and fact is None for _, kind, fact in marks), marks
        hidden = {str(r) for r, in c.execute("select reader_id from kalmex_private.model_hidden where user_id = %s", (ws,))}
        left = c.execute("select count(*) from public.kalmex_stated_facts where user_id = %s and subject = 'safe.combination'",
                         (ws,)).fetchone()[0]
    assert left == 0
    assert {older, question} <= hidden, 'a message whose answer showed the words is hidden from the model like the one that stated the fact'
    feed = feed_text(w, 'owner', cid)
    assert '7351' not in feed and 'safe combination' not in feed.lower(), feed
    # a new chat's business block and recall: nothing either
    assert '7351' not in s.call('GET', '/facts', person.token, ws).text


def test_f2_a_refused_card_forgets_nothing_also_after_a_later_yes(w):
    fid = keep(w, 'Spare key place', 'under the blue pot', 'the spare key is under the blue pot', 'spare.key',
               'Remember that the spare key is under the blue pot.')
    _, aid = asked(w, 'owner', new_chat(w['s'], w['owner'], w['ws']), 'Forget the spare key place.', [fid])
    assert press(w, 'owner', aid, 'reject').json()['state'] == 'rejected'
    assert press(w, 'owner', aid).json()['state'] == 'rejected'
    assert window(w, 'owner')['Spare key place']['status'] == 'active'


def test_f3_another_person_saying_yes_forgets_nothing(w):
    fid = keep(w, 'Alarm word', 'pelican', 'the alarm word is pelican', 'alarm.word',
               'Remember that the alarm word is pelican.')
    _, aid = asked(w, 'owner', new_chat(w['s'], w['owner'], w['ws']), 'Forget the alarm word.', [fid])
    assert press(w, 'member', aid).status_code in (403, 404)
    assert window(w, 'owner')['Alarm word']['status'] == 'active'
    assert press(w, 'owner', aid).json()['state'] == 'done'          # its author's yes still counts


def test_f4_the_same_yes_twice_forgets_once_without_an_error(w):
    fid = keep(w, 'Parking spot', 'number 14', 'the parking spot is number 14', 'parking.spot',
               'Remember that the parking spot is number 14.')
    _, aid = asked(w, 'owner', new_chat(w['s'], w['owner'], w['ws']), 'Forget the parking spot.', [fid])
    first, second = press(w, 'owner', aid), press(w, 'owner', aid)
    assert first.json()['state'] == 'done' and (second.status_code, second.json().get('code')) in ((200, None), (409, 'card_changed'))
    assert window(w, 'owner')['Parking spot']['status'] == 'forgotten'
    with db(w['s']) as c:
        assert c.execute('select count(*) from kalmex_private.forgets where %s::uuid = any(facts)', (fid,)).fetchone()[0] == 1


def test_f5_a_fact_changed_in_another_window_is_not_removed(w):
    from db.tests.test_chat_remember_db import remember
    fid = keep(w, 'Lunch place', 'the bakery', 'we have lunch at the bakery', 'lunch.place',
               'Remember that we have lunch at the bakery.')
    _, aid = asked(w, 'owner', new_chat(w['s'], w['owner'], w['ws']), 'Forget the lunch place.', [fid])
    got = remember(w, 'owner', 'Correction: we have lunch at the diner now.', 'Lunch place', 'the diner',
                   'we have lunch at the diner now', replaces=fid)
    assert got['in_force'] is True, got
    card = press(w, 'owner', aid).json()
    now = window(w, 'owner')['Lunch place']
    assert (now['value'], now['status']) == ('the diner', 'active')
    # the card says so: it never tells of a fact as forgotten that is still in force under other words
    assert card['state'] == 'failed' and 'changed' in card['result']['text'] and 'nothing was forgotten' in card['result']['text'], card
    # the new value is forgotten on a card of its own; the old card was right about a fact that is gone by then
    _, again = asked(w, 'owner', new_chat(w['s'], w['owner'], w['ws']), 'Forget the lunch place.', [now['id']])
    assert press(w, 'owner', again).json()['state'] == 'done' and window(w, 'owner')['Lunch place']['status'] == 'forgotten'


def test_soft_hides_a_reader_without_rewriting_the_record(w):
    s, ws, person = w['s'], w['ws'], w['owner']
    keep(w, 'Shift', 'morning', 'shift is morning', 'shift', 'Remember the shift is morning.')
    fact = window(w, 'owner')['Shift']
    fid, source = fact['id'], fact['origin']['turn_id']
    cid = new_chat(s, person, ws)
    with db(s) as c:
        reader, _ = begin(c, person, ws, cid, 'Which shift?')
        with as_person(c, person, ws):
            call(c, 'kalmex_request_answer', ws, reader, {'kind': 'answer', 'text': 'The morning shift.',
                 'routing': {'model_sources': {'request': [], 'fact': [fid]}}})

    def snapshot():
        with db(s) as c:
            return (c.execute('select message,removed_at from public.kalmex_requests where id in (%s,%s) order by id',
                              (reader, source)).fetchall(),
                    c.execute('select text,notes from public.kalmex_request_answers where request_id in (%s,%s) order by request_id',
                              (reader, source)).fetchall(),
                    c.execute('select seq,type,data from public.kalmex_request_events where request_id in (%s,%s) order by request_id,seq',
                              (reader, source)).fetchall(),
                    c.execute('select title from public.kalmex_chat_directory where id in (%s,%s) order by id',
                              (cid, fact['origin']['thread_id'])).fetchall())

    before = snapshot()
    assert 'morning' in feed_text(w, 'owner', cid)
    route = '/facts/' + fid + '/'
    assert s.call('POST', route + 'forget', person.token, ws).status_code == 200
    assert snapshot() == before
    assert 'morning' not in feed_text(w, 'owner', cid)
    assert not s.call('GET', '/history/threads/' + cid, person.token, ws).json()['marks']
    assert s.call('POST', route + 'restore', person.token, ws).status_code == 200
    assert 'morning' in feed_text(w, 'owner', cid)
    with db(s) as c:
        assert c.execute('select 1 from kalmex_private.model_hidden where reader_id=%s', (reader,)).fetchone()


def test_restore_conflict(w):
    s, ws, person = w['s'], w['ws'], w['owner']
    keep(w, 'Closing', 'six', 'close at six', 'closing', 'Remember we close at six.')
    fid = window(w, 'owner')['Closing']['id']
    route = f'/facts/{fid}/'
    assert s.call('POST', route+'forget', person.token, ws).status_code == 200
    keep(w, 'New closing', 'seven', 'close at seven', 'closing', 'Remember we close at seven.')
    other = window(w, 'owner')['New closing']['id']
    r = s.call('POST', route+'restore', person.token, ws)
    assert r.json()['conflict'] == other
    assert window(w, 'owner')['Closing']['status'] == 'forgotten'
    assert s.call('POST', route+'restore', person.token, ws, json={'replace': other}).status_code == 200
    with db(s) as c:
        assert c.execute("select id::text from public.kalmex_stated_facts where user_id=%s and subject='closing' and status='active'",
                         (ws,)).fetchall() == [(fid,)]
    assert s.call('POST', route+'forget', person.token, ws).status_code == 200
    plan = s.call('GET', f'/facts/{fid}?preview=true', person.token, ws).json()
    assert [x['id'] for x in plan['removing']] == [fid]
    assert s.call('POST', route+'erase', person.token, ws, json={'mark': plan['mark']}).status_code == 200
    with db(s) as c:
        assert c.execute('select status,value from public.kalmex_stated_facts where id=%s',
                         (other,)).fetchone() == ('replaced', 'seven')


def test_fallback_label_never_preserves_the_message(w):
    s, ws, person = w['s'], w['ws'], w['owner']
    secret = 'My passphrase is ivory kiwi'
    keep(w, secret, secret, secret, 'passphrase', secret)
    original = window(w, 'owner')[secret]
    cid = original['origin']['thread_id']
    assert s.call('POST', '/facts/' + original['id'] + '/erase', person.token, ws).status_code == 200
    marks = s.call('GET', '/history/threads/' + cid, person.token, ws).json()['marks']
    assert marks and marks[0]['kind'] == 'erased' and not marks[0]['label']
    assert 'kiwi' not in json.dumps(marks)


@pytest.mark.parametrize('forgotten', [True, False])
def test_gate_erase_from_each_end(w, forgotten):
    s, ws, person = w['s'], w['ws'], w['owner']
    subject = 'gate.time.' + str(forgotten).lower()
    for value in ('eight', 'nine'):
        keep(w, 'Gate time', value, 'gate opens at ' + value, subject, f'Remember the gate opens at {value}.')
    old = window(w, 'owner')['Gate time']['id']
    if forgotten:
        assert s.call('POST', f'/facts/{old}/forget', person.token, ws).status_code == 200
    message = 'Remember the gate opens at ten.'
    label = 'New gate time' if forgotten else 'Side gate time'
    keep(w, label, 'ten', 'gate opens at ten', subject, message)
    newer = window(w, 'owner')[label]
    target = old if forgotten else newer['id']
    plan = s.call('GET', f'/facts/{target}?preview=true', person.token, ws).json()
    assert {x['value'] for x in plan['removing']} == ({'eight', 'nine'} if forgotten else {'eight', 'nine', 'ten'})
    assert [x['value'] for x in plan['staying']] == (['ten'] if forgotten else [])
    assert s.call('POST', f'/facts/{target}/erase', person.token, ws, json={'mark': plan['mark']}).status_code == 200
    with db(s) as c:
        rows = c.execute('select id::text,status from public.kalmex_stated_facts where user_id=%s and subject=%s',
                         (ws, subject)).fetchall()
        assert rows == ([(newer['id'], 'active')] if forgotten else [])
        if forgotten:
            assert c.execute('select message,removed_at from public.kalmex_requests where id=%s',
                             (newer['origin']['turn_id'],)).fetchone() == (message, None)


def test_retry_pending_and_restore_do_not_confirm(w):
    from db.tests.test_chat_remember_db import say
    s, ws, person = w['s'], w['ws'], w['owner']
    turn = say(w, 'owner', 'The opening time is eleven.')
    item = dict(label='Opening', subject='opening.pending', scope='business', source='pasted',
                value='eleven', quote='opening time is eleven')
    with db(s) as c, as_person(c, person, ws):
        first, = call(c, 'kalmex_fact_remember', ws, turn, [item])
        assert first['status'] == 'unconfirmed' and first['reason']
        assert call(c, 'kalmex_fact_remember', ws, turn, [item]) == [first]
    url = '/facts/' + first['id']
    assert s.call('POST', url+'/forget', person.token, ws).status_code == 200
    assert s.call('POST', url+'/restore', person.token, ws).json()['status'] == 'unconfirmed'
    with db(s) as c:
        assert c.execute('select status,unconfirmed_reason,confirmed_at from public.kalmex_stated_facts '
                         'where source_turn_id=%s', (turn,)).fetchall() == [('unconfirmed', first['reason'], None)]


def test_receipt_survives_even_a_recorded_reader(w):
    s, ws, person = w['s'], w['ws'], w['owner']
    fid = keep(w, 'Latch', 'silver', 'latch is silver', 'latch', 'Remember our latch is silver.')
    cid = new_chat(s, person, ws)
    _, aid = asked(w, 'owner', cid, 'Forget the latch.', [fid])
    assert press(w, 'owner', aid).json()['state'] == 'done'
    rid = told(w, 'owner', cid, 'Forgot 1 fact.')
    with db(s) as c:
        c.execute('''insert into kalmex_private.fact_trail(user_id,fact_id,reader_id,reader,read_by)
                     values (%s,%s,%s,'request',%s)''', (ws, fid, rid, person.user_id))
        c.execute('''update public.kalmex_requests set routing=routing || '{"fact_links":1}' where id=%s''', (rid,))
    assert s.call('POST', f'/facts/{fid}/erase', person.token, ws).status_code == 200
    with db(s) as c:
        assert c.execute("select 1 from kalmex_private.model_hidden where reader_id=%s and rule='R2'", (rid,)).fetchone()
    assert_receipt(w, cid, rid, 'Forgot 1 fact.')


def test_short_chat_lock_and_stale_erase_preview(w):
    from concurrent.futures import ThreadPoolExecutor
    import time
    s, ws, person = w['s'], w['ws'], w['owner']
    keep(w, 'Shutter', 'green', 'shutter is green', 'shutter.color', 'Remember the shutter is green.')
    fact = window(w, 'owner')['Shutter']
    url = '/facts/' + fact['id']
    plan = s.call('GET', url+'?preview=true', person.token, ws).json()
    with db(s) as c, ThreadPoolExecutor(1) as pool:
        for action in ('forget', 'restore', 'forget'):
            key = fact['origin']['thread_id']
            c.execute('select pg_advisory_lock(hashtextextended(%s,0))', (key,))
            try:
                response = pool.submit(s.call, 'POST', url+'/'+action, person.token, ws)
                time.sleep(0.35)
                assert not response.done()
            finally:
                c.execute('select pg_advisory_unlock(hashtextextended(%s,0))', (key,))
            assert response.result(timeout=6).status_code == 200
    assert s.call('POST', url+'/erase', person.token, ws, json={'mark': plan['mark']}).status_code >= 400
    assert s.call('GET', url, person.token, ws).json()['status'] == 'forgotten'


@pytest.mark.parametrize('who', ['member', 'owner'])
def test_a_person_forgets_a_fact_they_stated_through_the_card(w, who):
    """The product's own road for the soft forget (kalmex_fact_forget_soft, p_person = the signed-in person): an
    ordinary member (role 'member') and the owner each state a fact and forget it by their yes on the card."""
    from db.tests.test_chat_remember_db import remember
    got = remember(w, who, f'Remember that the road word of {who} is heron.', f'Road {who}', 'heron',
                   f'the road word of {who} is heron')
    assert got['in_force'] is True, got
    fid = window(w, who)[f'Road {who}']['id']
    with db(w['s']) as c:
        role, = c.execute('select role from public.workspace_members where workspace_id=%s and user_id=%s',
                          (w['ws'], w[who].user_id)).fetchone()
    assert role == who
    cid = new_chat(w['s'], w[who], w['ws'])
    _, aid = asked(w, who, cid, f'Forget the road word of {who}.', [fid])
    done = press(w, who, aid)
    assert done.json()['state'] == 'done', done.text
    assert window(w, who)[f'Road {who}']['status'] == 'forgotten'
