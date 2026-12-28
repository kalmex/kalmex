"""S15.30 (level A, private data): forget in the chat, Ask first, on a database built with every migration and the real
forget (begin, scan, finish): Kalmex's own question line under the answer, the person's yes in their next request, and
afterwards the fact's words in no answer, note or feed a model can read. Fakes only for the model: the tools are called as
the earlier chat called them (services/stated_facts/chat.py), the answer committed in the historical format.

    F1  ask, yes: the fact is forgotten by the real forget; the request that held the question line is hidden from every
        model reader afterwards; the facts window and the model's history hold no word of it
    F2  a message that is not a yes ends the question: a yes after it forgets nothing
    F3  another person of the business saying yes forgets nothing
    F4  the same yes twice: one forget, no error
    F5  a fact changed in another window between question and yes is not removed
"""
from __future__ import annotations

import asyncio
import json

import pytest

from db.tests.test_chat_remember_db import client_of, new_chat, w, window  # noqa: F401
from db.tests.test_facts_isolation import db  # noqa: F401
from db.tests.test_request_record import as_person, begin, call

QUOTE = 'the safe combination is 7351'
WORDS = 'Remember that the safe combination is 7351.'


def asked_line(w, who, cid, message, ids, *, erase=False):
    """Recreate a stored confirmation from the tool's removal and retention lists."""
    from services.stated_facts import chat
    s, ws, person = w['s'], w['ws'], w[who]
    with db(s) as c:
        rid, _ = begin(c, person, ws, cid, message)
    asked: list = []
    got = json.loads(asyncio.run(chat.forget(client_of(person, ws), ws, person.user_id, {'ids': ids, 'erase': erase}, chat=cid,
                                             request_id=rid, message=message, asked=asked)))
    assert got['forgotten'] is False and asked, got
    line = ', '.join(asked[0]['shown'] + [value + ' stays' for value in asked[0].get('staying', [])])
    text = f'That would forget it.\n\n{line}'
    start = len('That would forget it.\n\n')
    with db(s) as c, as_person(c, person, ws):
        call(c, 'kalmex_request_outcome', ws, rid, {'outcome': 'answer', 'answer': {
            'text': text, 'notes': [chat.forget_metrics(asked), {'own_lines': [[start, len(text)]]}]}})
    return rid, asked


def say_yes(w, who, cid, message, ids, tainted=False, *, confirmed=True):
    from services.stated_facts import chat
    s, ws, person = w['s'], w['ws'], w[who]
    with db(s) as c:
        rid, _ = begin(c, person, ws, cid, message)
    from services.brain.record import DbRecord
    client = client_of(person, ws)
    earlier = [r for r in DbRecord(client, ws, cid).chat_rows() if str(r['id']) != str(rid)]
    last = earlier[-1] if earlier else {}
    questions = [q for n in (last.get('answer') or {}).get('notes', []) for q in n.get(chat.FORGET_KEY, [])]
    held = dict(questions[-1], turn=last['id']) if confirmed and questions and str(last.get('author_id')) == str(person.user_id) else None
    got = json.loads(asyncio.run(chat.forget(client, ws, person.user_id, {'ids': ids}, chat=cid,
                                             request_id=rid, message=message, asked=[], tainted=tainted,
                                             confirmation=held)))
    routing = {'fact_receipt': True} if got.get('forgotten') else {}
    with db(s) as c, as_person(c, person, ws):
        call(c, 'kalmex_request_outcome', ws, rid, {'outcome': 'answer', 'routing': routing,
                                                   'answer': {'text': got.get('note') or 'Done.'}})
    return rid, got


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
    from db.tests.test_chat_remember_db import remember
    got = remember(w, 'owner', message, label=label, value=value, quote=quote, scope='business', subject=subject)
    assert got['saved'] is True, got
    return window(w, 'owner')[label]['id'].replace('-', '')[:8]


@pytest.fixture
def ask_first(w):
    s = w['s']
    r = s.call('PUT', '/agent/settings/modes/delete', w['owner'].token, w['ws'], json={'mode': 'ask'})
    assert r.status_code == 200, r.text


def feed_text(w, who, cid) -> str:
    """Everything the model's history of this chat gives back, as the model reads it."""
    from services.brain.model_feed import chat_rows
    return json.dumps(chat_rows(client_of(w[who], w['ws']), w['ws'], cid, 50), default=str)


def test_f1_ask_then_yes_forgets_and_no_model_reader_holds_the_words(w, ask_first):
    sid = keep(w, 'Safe combination', '7351', QUOTE, 'safe.combination', WORDS)
    cid = new_chat(w['s'], w['owner'], w['ws'])
    question, asked = asked_line(w, 'owner', cid, 'Please erase the safe combination permanently.', [sid], erase=True)
    assert 'Safe combination' in window(w, 'owner'), 'asking removes nothing'
    rid, got = say_yes(w, 'owner', cid, 'Yes', [sid])
    assert got['forgotten'] is True and got['facts'] == 1, got
    assert_receipt(w, cid, rid, 'Permanently erased 1 fact.')
    assert 'Safe combination' not in window(w, 'owner')
    with db(w['s']) as c:
        marks = c.execute("select role,kind,fact_id from public.kalmex_turn_marks where user_id=%s and label=%s",
                          (w['ws'], 'Safe combination')).fetchall()
        assert sorted(marks) == [('request', 'erased', None), ('source', 'erased', None)]
    with db(w['s']) as c:
        hidden = c.execute("select count(*) from kalmex_private.model_hidden where user_id = %s and reader_id = %s",
                           (w['ws'], question)).fetchone()[0]
        left = c.execute("select count(*) from public.kalmex_stated_facts where user_id = %s and subject = 'safe.combination'",
                         (w['ws'],)).fetchone()[0]
    assert left == 0
    assert hidden >= 1, 'the request that held the question line is hidden from the model like every request that states the fact'
    feed = feed_text(w, 'owner', cid)
    assert '7351' not in feed and 'safe combination' not in feed.lower(), feed
    # a new chat's business block and recall: nothing either
    r = w['s'].call('GET', '/facts', w['owner'].token, w['ws'])
    assert '7351' not in r.text


def test_f2_a_message_that_is_not_a_yes_ends_the_question(w, ask_first):
    sid = keep(w, 'Spare key place', 'under the blue pot', 'the spare key is under the blue pot', 'spare.key',
               'Remember that the spare key is under the blue pot.')
    cid = new_chat(w['s'], w['owner'], w['ws'])
    asked_line(w, 'owner', cid, 'Forget the spare key place.', [sid])
    _, got = say_yes(w, 'owner', cid, 'Whatever', [sid], confirmed=False)
    assert got['forgotten'] is False
    _, got = say_yes(w, 'owner', cid, 'Yes', [sid])
    assert got['forgotten'] is False and 'Spare key place' in window(w, 'owner'), got


def test_f3_another_person_saying_yes_forgets_nothing(w, ask_first):
    sid = keep(w, 'Alarm word', 'pelican', 'the alarm word is pelican', 'alarm.word',
               'Remember that the alarm word is pelican.')
    cid = new_chat(w['s'], w['owner'], w['ws'])
    asked_line(w, 'owner', cid, 'Forget the alarm word.', [sid])
    from services.stated_facts import chat
    member = w['member']
    got = json.loads(asyncio.run(chat.forget(client_of(member, w['ws']), w['ws'], member.user_id, {'ids': [sid]},
                                             chat=cid, request_id='00000000-0000-0000-0000-000000000009', message='Yes',
                                             asked=[])))
    assert got['forgotten'] is False and 'Alarm word' in window(w, 'owner'), got


def test_f4_the_same_yes_twice_forgets_once_without_an_error(w, ask_first):
    sid = keep(w, 'Parking spot', 'number 14', 'the parking spot is number 14', 'parking.spot',
               'Remember that the parking spot is number 14.')
    cid = new_chat(w['s'], w['owner'], w['ws'])
    asked_line(w, 'owner', cid, 'Forget the parking spot.', [sid])
    _, first = say_yes(w, 'owner', cid, 'Yes', [sid])
    _, second = say_yes(w, 'owner', cid, 'Yes', [sid])
    assert first['forgotten'] is True and second['forgotten'] is False, (first, second)
    assert window(w, 'owner')['Parking spot']['status'] == 'forgotten'


def test_f5_a_fact_changed_in_another_window_is_not_removed(w, ask_first):
    from db.tests.test_chat_remember_db import remember
    sid = keep(w, 'Lunch place', 'the bakery', 'we have lunch at the bakery', 'lunch.place',
               'Remember that we have lunch at the bakery.')
    cid = new_chat(w['s'], w['owner'], w['ws'])
    asked_line(w, 'owner', cid, 'Forget the lunch place.', [sid])
    got = remember(w, 'owner', 'Correction: we have lunch at the diner now.', label='Lunch place', value='the diner',
                   quote='we have lunch at the diner now', scope='business', subject='lunch.place', replaces=sid)
    assert got['saved'] is True, got
    _, got = say_yes(w, 'owner', cid, 'Yes', [sid])
    assert got['forgotten'] is False and 'Lunch place' in window(w, 'owner'), got


def test_soft_hides_a_reader_without_rewriting_the_record(w, ask_first):
    s, ws, person = w['s'], w['ws'], w['owner']
    keep(w, 'Shift', 'morning', 'shift is morning', 'shift', 'Remember the shift is morning.')
    fact = window(w, 'owner')['Shift']
    fid, source = fact['id'], fact['origin']['turn_id']
    cid = new_chat(s, person, ws)
    with db(s) as c:
        reader, _ = begin(c, person, ws, cid, 'Which shift?')
        with as_person(c, person, ws):
            call(c, 'kalmex_request_outcome', ws, reader, {'outcome': 'answer', 'answer': {'text': 'The morning shift.'},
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


def test_restore_conflict(w, ask_first):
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


def test_fallback_label_never_preserves_the_message(w, ask_first):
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
def test_gate_erase_from_each_end(w, ask_first, forgotten):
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
    if forgotten:
        cid = new_chat(s, person, ws)
        question, _ = asked_line(w, 'owner', cid, 'Erase the earlier gate time.', [old[:8]], erase=True)
        with db(s) as c:
            text, = c.execute('select text from public.kalmex_request_answers where request_id=%s', (question,)).fetchone()
            assert all(line in text for line in ['Gate time: eight', 'Gate time: nine', 'New gate time: ten stays'])
    assert s.call('POST', f'/facts/{target}/erase', person.token, ws, json={'mark': plan['mark']}).status_code == 200
    with db(s) as c:
        rows = c.execute('select id::text,status from public.kalmex_stated_facts where user_id=%s and subject=%s',
                         (ws, subject)).fetchall()
        assert rows == ([(newer['id'], 'active')] if forgotten else [])
        if forgotten:
            assert c.execute('select message,removed_at from public.kalmex_requests where id=%s',
                             (newer['origin']['turn_id'],)).fetchone() == (message, None)


def test_retry_pending_and_restore_do_not_confirm(w, ask_first):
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


def test_receipt_survives_even_a_recorded_reader(w, ask_first):
    s, ws, person = w['s'], w['ws'], w['owner']
    sid = keep(w, 'Latch', 'silver', 'latch is silver', 'latch', 'Remember our latch is silver.')
    fid = window(w, 'owner')['Latch']['id']
    cid = new_chat(s, person, ws)
    asked_line(w, 'owner', cid, 'Forget the latch.', [sid])
    rid, got = say_yes(w, 'owner', cid, 'Yes', [sid])
    assert got['forgotten']
    with db(s) as c:
        c.execute('''insert into kalmex_private.fact_trail(user_id,fact_id,reader_id,reader,read_by)
                     values (%s,%s,%s,'request',%s)''', (ws, fid, rid, person.user_id))
        c.execute('''update public.kalmex_requests set routing=routing || '{"fact_links":1}' where id=%s''', (rid,))
    assert s.call('POST', f'/facts/{fid}/erase', person.token, ws).status_code == 200
    with db(s) as c:
        assert c.execute("select 1 from kalmex_private.model_hidden where reader_id=%s and rule='R2'", (rid,)).fetchone()
    assert_receipt(w, cid, rid, 'Forgot 1 fact.')


def test_short_chat_lock_and_stale_erase_preview(w, ask_first):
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
def test_s18_404_a_person_forgets_a_fact_they_stated_through_the_chat_confirm_road(w, ask_first, who):
    """The product's own road for the soft forget (kalmex_fact_forget_soft, p_person = the signed-in person): an
    ordinary member (role 'member') and the owner each state a fact and forget it after the question line and a yes."""
    from db.tests.test_chat_remember_db import remember
    subject = f'road.{who}'
    got = remember(w, who, f'Remember that the road word of {who} is heron.', label=f'Road {who}', value='heron',
                   quote=f'the road word of {who} is heron', scope='business', subject=subject)
    assert got['saved'] is True, got
    sid = window(w, who)[f'Road {who}']['id'].replace('-', '')[:8]
    with db(w['s']) as c:
        role, = c.execute('select role from public.workspace_members where workspace_id=%s and user_id=%s',
                          (w['ws'], w[who].user_id)).fetchone()
    assert role == who
    cid = new_chat(w['s'], w[who], w['ws'])
    asked_line(w, who, cid, f'Forget the road word of {who}.', [sid])
    _, done = say_yes(w, who, cid, 'Yes', [sid])
    assert done['forgotten'] is True, done
    assert window(w, who)[f'Road {who}']['status'] == 'forgotten'
