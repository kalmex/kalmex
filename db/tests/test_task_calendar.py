"""A task in the person's own calendar, by one press: put in once, moved with its task, taken out, and never told as something
nobody knows; nothing of theirs that Kalmex did not make is touched, and nobody's press reaches another person's calendar.
Real task rows, the real routes and connection store, Google played by the stand-in."""
import asyncio
import threading
import time
import uuid
from pathlib import Path

import httpx
import psycopg
import pytest

from db.tests import test_connections as support
from db.tests.chat_record_helpers import api, db
from db.tests.test_connections import closed_network, google  # noqa: F401 - fixtures
from db.tests.test_mind_db import chat, decide, make_world, say, state

pytestmark = pytest.mark.isolation
DAY, NEXT = '2027-03-10', '2027-03-11'


@pytest.fixture(scope='module')
def world(app_stack, google, request):  # noqa: F811
    w = make_world(app_stack, request)
    support.h.enable(app_stack, w['ws'])
    w['g'], w['email'] = google, 'tasks@example.test'
    support.h.account(google, w['email'])
    done, _ = support.h.connect(app_stack, w['owner'], w['ws'], google, 'Calendar', ['calendar'], w['email'])
    assert done.status_code == 200, done.text
    return w


@pytest.fixture
def task(world):
    world['g'].standin.events[world['email']] = {}
    return api(world, 'POST', '/tasks', json={'title': 'Order sheets', 'due_date': DAY, 'due_time': '10:00'}).json()['task']


def events(w) -> list[dict]:
    return list(w['g'].standin.events.get(w['email'], {}).values())


def said(task, **change) -> dict:
    return {k: {**task, **change}[k] for k in ('title', 'due_date', 'due_time')}


def on(w, task, **change):
    return api(w, 'POST', f"/tasks/{task['id']}/calendar", json=said(task, **change))


def off(w, task):
    return api(w, 'DELETE', f"/tasks/{task['id']}/calendar")


def change(w, task, **body):
    return api(w, 'PATCH', '/tasks/' + task['id'], json=body).json()


def look(w, task, *days):
    return api(w, 'GET', '/tasks/calendar', params={'day': days or (DAY,), 'task': task['id']}).json()


def held(w, task, person=None):
    """The entry as it is written down for a person."""
    with db(w) as c:
        return c.execute('select * from kalmex_task_entries where task_id = %s and person_id = %s',
                         (task['id'], (person or w['owner']).user_id)).fetchone()


def late(w, task):
    """The press is long over: the next look settles what became of it."""
    with db(w) as c:
        c.execute("update kalmex_task_entries set asked_until = now() - interval '1 second' where task_id = %s and asked is not null", (task['id'],))


def follower(w, task=None):
    """What the server's follower does: now what is due in a few seconds, or the entries of one task whenever they are due.
    -> how many were due (of that task)."""
    from services import task_calendar
    with db(w) as c:
        if task:
            c.execute('update kalmex_task_entries set next_try = now() where task_id = %s', (task['id'],))
        else:
            c.execute("update kalmex_task_entries set next_try = now() where next_try between now() and now() + interval '5 seconds'")
    due = asyncio.run(task_calendar.follow_due())
    return len([r for r in due if not task or r['task_id'] == task['id']])


def member(w, app_stack, role='member'):
    m = app_stack.sign_up()
    with psycopg.connect(app_stack.stack.dsn(), autocommit=True) as c:
        c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)', (w['ws'], m.user_id, role))
    return m


def business(w, app_stack, *accounts):
    """An owner with a business and calendars of their own."""
    owner, ws = app_stack.owner_with_workspace()
    support.h.enable(app_stack, ws)
    who = dict(person=owner, ws=ws)
    for email in accounts:
        connect(w, app_stack, email, **who)
    return who


def connect(w, app_stack, email, person=None, ws=None):
    support.h.account(w['g'], email)
    done, _ = support.h.connect(app_stack, person or w['owner'], ws or w['ws'], w['g'], email.split('@')[0], ['calendar'], email)
    assert done.status_code == 200, done.text
    return done.json()['connection']['id']


def new_task(w, title='Order sheets', day=DAY, hour='10:00', **who):
    return api(w, 'POST', '/tasks', json={'title': title, 'due_date': day, 'due_time': hour}, **who).json()['task']


def data(app_stack, person, ws, method, path, **kw):
    """The database's own address, with a person's own token."""
    return httpx.request(method, f'{app_stack.stack.url}/rest/v1/{path}', headers={
        'apikey': app_stack.stack.anon_key, 'Authorization': f'Bearer {person.token}', 'X-Kalmex-Workspace': ws, 'Prefer': 'return=representation'}, **kw)


def lines(w, task) -> list[tuple]:
    with db(w) as c:
        return [(r['tool'], r['status'], r['outcome']) for r in c.execute(
            "select detail->>'tool' tool, status, detail->>'outcome' outcome from kalmex_agent_receipts "
            'where conversation_id = any(%s) order by created_at',
            ([uuid.uuid5(uuid.NAMESPACE_URL, f"kalmex:task-entry:{task['id']}:{m['user_id']}") for m in c.execute('select user_id from workspace_members')],))]


def lose(monkeypatch, method, *, happens=True, look=True):
    """Google's answer to `method` is lost, after it was carried out or before; `look`: whether it answers afterwards."""
    from services.connectors.google_tools import GoogleRequest
    real, lost = GoogleRequest.request, []

    async def request(self, client, verb, url, **kwargs):
        if verb == method:
            lost.append(url)
            if happens:
                await real(self, client, verb, url, **kwargs)
            raise httpx.ReadTimeout('lost')
        if lost and not look:
            raise httpx.ReadTimeout('lost')
        return await real(self, client, verb, url, **kwargs)
    monkeypatch.setattr(GoogleRequest, 'request', request)
    return lost


@pytest.fixture(autouse=True)
def with_colleagues(monkeypatch):
    """The whole follower is tested, also the part that waits for the owner's yes."""
    from services import task_calendar
    monkeypatch.setattr(task_calendar, 'OTHERS', True)


def test_one_press_puts_in_what_stood_on_the_screen(world, task):
    got = on(world, task).json()
    assert got['state'] == 'on' and got['at'] == {'day': DAY, 'time': '10:00'}
    assert got['link'].startswith('https://www.google.com/calendar/') and 'authuser=tasks%40example.test' in got['link']
    [event] = events(world)
    assert event['summary'] == 'Order sheets'
    assert event['start']['dateTime'][:16] == DAY + 'T10:00' and event['end']['dateTime'][:16] == DAY + 'T11:00'
    assert event['extendedProperties'] == {'private': {'kalmexTask': task['id']}}
    kept = held(world, task)
    assert kept['event_id'] == event['id'] and kept['asked'] is None and kept['wrote'] == {'title': 'Order sheets', 'day': DAY, 'time': '10:00'}
    assert lines(world, task) == [('add_calendar_block', 'done', 'done')]
    # pressed again, later: it is there, nothing happens
    assert on(world, task).json() == got and len(events(world)) == 1 and len(lines(world, task)) == 1
    # the line stands in the Action log, and the chat that carries it in no list
    log = api(world, 'GET', '/background/actions').json()
    assert [r['title'] for r in log['rows'] if r.get('what') == 'add_calendar_block'] == ['Order sheets, Wednesday 10 Mar, 10:00'], log
    with db(world) as c:
        chat = c.execute("select conversation_id::text id from kalmex_agent_receipts where detail->>'event_id' = %s", (event['id'],)).fetchone()['id']
    chats = api(world, 'GET', '/brain/v2/chats')
    assert chat not in chats.text


def test_a_whole_day_is_told_as_free(world, task):
    change(world, task, due_date=DAY, due_time=None)
    assert on(world, task, due_time=None).json()['at'] == {'day': DAY, 'time': None}
    [event] = events(world)
    assert event['start'] == {'date': DAY} and event['end'] == {'date': NEXT} and event['transparency'] == 'transparent'


def test_what_the_person_did_not_see_is_not_written(world, task):
    api(world, 'PATCH', '/tasks/' + task['id'], json={'due_date': DAY, 'due_time': '12:00'})
    assert on(world, task).status_code == 409
    change(world, task, due_date=None)
    assert on(world, task, due_time=None).status_code == 409
    assert events(world) == [] and lines(world, task) == [] and held(world, task) is None


def test_two_presses_at_once_are_one_entry(world, task):
    world['g'].standin.delay = 0.3
    got = []
    try:
        presses = [threading.Thread(target=lambda: got.append(on(world, task).json())) for _ in range(4)]
        [p.start() for p in presses], [p.join() for p in presses]
    finally:
        world['g'].standin.delay = 0
    assert [g['state'] for g in got] == ['on'] * 4, got
    assert len(events(world)) == 1 and lines(world, task) == [('add_calendar_block', 'done', 'done')]


def test_the_entry_goes_with_its_task(world, task):
    on(world, task)
    [event] = events(world)
    got = change(world, task, due_date=NEXT, due_time='15:30')
    assert got['task']['due_time'] == '15:30' and got['calendar']['state'] == 'on' and got['calendar']['at'] == {'day': NEXT, 'time': '15:30'}
    [now] = events(world)
    assert now['id'] == event['id'] and now['start']['dateTime'][:16] == NEXT + 'T15:30' and now['end']['dateTime'][:16] == NEXT + 'T16:30'
    change(world, task, title='Order paper')
    assert events(world)[0]['summary'] == 'Order paper'
    # a day without an hour and back
    change(world, task, due_date=DAY, due_time=None)
    assert events(world)[0]['start'] == {'date': DAY} and events(world)[0]['transparency'] == 'transparent'
    change(world, task, due_date=DAY, due_time='09:00')
    assert events(world)[0]['start']['dateTime'][:16] == DAY + 'T09:00' and events(world)[0]['transparency'] == 'opaque'
    # two hours long since, by the person: it stays as long as they made it, and their own name for it stays
    mine = world['g'].standin.events[world['email']][event['id']]
    mine['end'] = {**mine['end'], 'dateTime': mine['end']['dateTime'].replace('T10:', 'T11:')}
    mine['summary'] = 'Paper, with Anna'
    change(world, task, due_date=DAY, due_time='13:00')
    change(world, task, title='Order more paper')
    [now] = events(world)
    assert now['start']['dateTime'][:16] == DAY + 'T13:00' and now['end']['dateTime'][:16] == DAY + 'T15:00'
    assert now['summary'] == 'Paper, with Anna'
    assert [t for t, *_ in lines(world, task)] == ['add_calendar_block'] + ['move_calendar_block'] * 5
    # a day taken off the task: the entry stays, and it is said where
    assert change(world, task, due_date=None)['calendar']['at'] == {'day': DAY, 'time': '13:00'}


def by_chat(w, task, **change):
    """The person asks for it in the chat and says yes on the card: -> the card as it stands then."""
    cid = chat(w)
    rid = say(w, cid, 'Change that task', [('save_task', {'id': task['id'], **change})], 'On the card.')
    [aid] = [a for a, card in state(w, cid)['actions'].items() if card['request_id'] == rid]
    if state(w, cid)['actions'][aid]['state'] == 'waiting':
        assert decide(w, aid, 'approve').status_code == 200
    return aid, state(w, cid)['actions'][aid]


def begins(w):
    [event] = events(w)
    return event['summary'], event['start'].get('dateTime', event['start'].get('date'))[:16]


def test_changed_in_the_chat_the_entry_goes_with_the_task_and_back_with_undo(world, task):
    on(world, task)
    aid, card = by_chat(world, task, due=f'{NEXT} 15:30', title='Order paper')
    assert card['state'] == 'done' and card['result']['text'].endswith('Its entry in the calendar went along.')
    assert begins(world) == ('Order paper', NEXT + 'T15:30')
    assert world['api'].post(f'/brain/v2/actions/{aid}/undo', headers=world['h']).status_code == 200
    assert begins(world) == ('Order sheets', DAY + 'T10:00'), 'taken back, the entry goes back as well'
    _, card = by_chat(world, task, title='Order pens')
    assert begins(world) == ('Order pens', DAY + 'T10:00') and 'calendar' not in card['result']['text']
    before = lines(world, task)
    _, card = by_chat(world, task, note='Ask for the price first')
    assert lines(world, task) == before and 'calendar' not in card['result']['text'], 'a note is nothing for the calendar'


def test_what_the_entry_did_not_do_is_said_on_the_card_and_the_task_is_changed(world, task, monkeypatch):
    _, card = by_chat(world, task, due=f'{DAY} 11:00')
    assert 'calendar' not in card['result']['text'] and not events(world), 'a task that is in no calendar'
    task = {**task, 'due_time': '11:00'}
    on(world, task)
    with monkeypatch.context() as m:
        lose(m, 'PATCH', happens=False)
        _, card = by_chat(world, task, due=f'{DAY} 12:00')
        assert card['state'] == 'done' and card['result']['text'].endswith('Its entry in the calendar stayed as it was.')
        assert api(world, 'GET', '/tasks/' + task['id']).json()['task']['due_time'][:5] == '12:00' and begins(world)[1] == DAY + 'T11:00'
    with monkeypatch.context() as m:
        from services import task_calendar

        async def broken(*a):
            raise RuntimeError('gone')
        m.setattr(task_calendar, 'follow', broken)
        _, card = by_chat(world, task, due=f'{DAY} 13:00')
        assert card['state'] == 'done' and 'not confirmed whether its entry' in card['result']['text']


def test_a_colleague_who_changes_it_in_the_chat_stands_on_the_line(world, task, app_stack):
    on(world, task)
    m = member(world, app_stack, 'admin')
    theirs = {**world, 'owner': m, 'h': {'Authorization': f'Bearer {m.token}', 'X-Kalmex-Workspace': world['ws']}}
    _, card = by_chat(theirs, task, title='Order paper')
    assert card['state'] == 'done' and 'calendar' not in card['result']['text'], "the owner's calendar is nothing the colleague is told of"
    assert follower(world, task) == 1 and begins(world) == ('Order paper', DAY + 'T10:00')
    with db(world) as c:
        [line] = c.execute("select detail->'allowed_by' who from kalmex_agent_receipts where detail->>'event_id' = %s and detail->>'tool' = 'move_calendar_block'",
                           (held(world, task)['event_id'],)).fetchall()
    assert line['who'] == {'by': 'colleague', 'person_id': m.user_id}


def test_of_quick_presses_the_last_one_stays(world, task):
    on(world, task)
    world['g'].standin.delay = 0.1
    try:
        moves = [threading.Thread(target=change, args=(world, task), kwargs={'due_date': DAY, 'due_time': f'{h}:00'})
                 for h in range(11, 17)]
        [m.start() for m in moves], [m.join() for m in moves]
    finally:
        world['g'].standin.delay = 0
    now = api(world, 'GET', '/tasks/' + task['id']).json()['task']
    assert events(world)[0]['start']['dateTime'][11:16] == now['due_time']


def test_a_change_while_it_is_put_in_is_not_lost(world, task):
    world['g'].standin.delay = 0.6
    got = []
    try:
        press = threading.Thread(target=lambda: got.append(on(world, task).json()))
        press.start()
        for _ in range(100):
            if held(world, task):
                break
        assert change(world, task, due_date=DAY, due_time='16:00')['task']['due_time'] == '16:00'
        press.join()
    finally:
        world['g'].standin.delay = 0
    assert got[0]['at'] == {'day': DAY, 'time': '16:00'} and events(world)[0]['start']['dateTime'][11:16] == '16:00'


def test_taken_out_and_put_in_again(world, task):
    on(world, task)
    [first] = events(world)
    assert off(world, task).json() == {'state': 'off'}
    assert events(world) == [] and held(world, task) is None
    assert off(world, task).json() == {'state': 'off'}
    assert on(world, task).json()['state'] == 'on'
    assert events(world)[0]['id'] != first['id'], 'Google never gives the id of a deleted entry back'
    assert [t for t, *_ in lines(world, task)] == ['add_calendar_block', 'remove_calendar_block', 'add_calendar_block']


def test_taken_out_in_google_the_switch_goes_off(world, task):
    for how in ('looked at', 'changed'):
        assert on(world, task, due_time='10:00' if how == 'looked at' else '11:00').json()['state'] == 'on' and len(events(world)) == 1
        world['g'].standin.events[world['email']].clear()
        if how == 'looked at':
            assert look(world, task)['state'] == 'off' and held(world, task) is None
            assert 'calendar' not in change(world, task, due_date=DAY, due_time='11:00')
        else:
            assert change(world, task, due_date=DAY, due_time='12:00')['calendar'] == {'state': 'off'} and held(world, task) is None
    assert [x[0] for x in lines(world, task)] == ['add_calendar_block'] * 2, 'Kalmex took nothing out'


@pytest.mark.parametrize('more', [{'attendees': [{'email': 'anna@example.test'}]}, {'recurrence': ['RRULE:FREQ=WEEKLY']}])
def test_an_entry_with_guests_or_a_rhythm_is_left_alone(world, task, more):
    on(world, task)
    [event] = events(world)
    world['g'].standin.events[world['email']][event['id']] = kept = {**event, **more}
    moved = change(world, task, due_date=NEXT, due_time='10:00')['calendar']
    assert moved['state'] == 'theirs' and moved['at'] == {'day': DAY, 'time': '10:00'} and moved['link']
    assert off(world, task).json()['state'] == 'theirs' and events(world) == [kept]


def test_a_lost_answer_is_looked_up(world, task, monkeypatch):
    with monkeypatch.context() as m:
        lose(m, 'POST')
        assert on(world, task).json()['state'] == 'on' and len(events(world)) == 1
    with monkeypatch.context() as m:
        lose(m, 'PATCH')
        assert change(world, task, due_date=DAY, due_time='12:00')['calendar']['at'] == {'day': DAY, 'time': '12:00'}
    with monkeypatch.context() as m:
        lose(m, 'DELETE')
        assert off(world, task).json() == {'state': 'off'} and events(world) == [] and held(world, task) is None


def test_what_did_not_happen_is_said(world, task, monkeypatch):
    with monkeypatch.context() as m:
        lose(m, 'POST', happens=False)
        assert on(world, task).json() == {'state': 'not_done'}
    assert held(world, task) is None and lines(world, task) == [('add_calendar_block', 'failed', 'failed')]
    on(world, task)
    with monkeypatch.context() as m:
        lose(m, 'PATCH', happens=False)
        for hour in ('11:00', '12:00'):                                  # each time: where the entry stands, not where the task was
            got = change(world, task, due_date=DAY, due_time=hour)
            assert got['task']['due_time'] == hour and got['task']['calendar'] == 'behind', 'the task itself is saved'
            assert got['calendar']['state'] == 'not_done' and got['calendar']['at'] == {'day': DAY, 'time': '10:00'}
        lose(m, 'DELETE', happens=False)
        assert off(world, task).json()['state'] == 'not_done' and held(world, task)
    got = look(world, task)
    assert got['at'] == {'day': DAY, 'time': '10:00'} and got['behind'], 'the next look says where the entry stands'
    follower(world, task)                                                # Google is back: it goes along by itself
    assert events(world)[0]['start']['dateTime'][11:16] == '12:00' and 'behind' not in look(world, task)
    assert off(world, task).json() == {'state': 'off'}
    assert lines(world, task)[-2:] == [('move_calendar_block', 'done', 'done'), ('remove_calendar_block', 'done', 'done')]


def test_a_new_name_that_did_not_get_there_is_said_and_comes_with_the_next_change(world, task, monkeypatch):
    on(world, task)
    with monkeypatch.context() as m:
        lose(m, 'PATCH', happens=False)
        got = change(world, task, title='Order paper')['calendar']
        assert got['state'] == 'not_done' and got['name'] == 'Order sheets'
    assert look(world, task)['name'] == 'Order sheets'
    got = change(world, task, due_date=DAY, due_time='11:00')['calendar']
    assert got['state'] == 'on' and 'name' not in got and events(world)[0]['summary'] == 'Order paper'
    assert events(world)[0]['start']['dateTime'][11:16] == '11:00'


def test_what_nobody_knows_is_not_put_in_twice(world, task, monkeypatch):
    with monkeypatch.context() as m:
        lose(m, 'POST', look=False)
        assert on(world, task).json() == {'state': 'unknown'}
    assert len(events(world)) == 1 and lines(world, task) == [('add_calendar_block', 'failed', 'unknown')]
    # changed before anybody looked: the entry that is there after all goes along, and what is said is what stands there
    assert change(world, task, due_date=DAY, due_time='16:00')['calendar']['at'] == {'day': DAY, 'time': '16:00'}
    assert len(events(world)) == 1 and events(world)[0]['start']['dateTime'][11:16] == '16:00' and held(world, task)['asked'] is None
    assert lines(world, task) == [('add_calendar_block', 'failed', 'unknown'), ('add_calendar_block', 'done', 'done'), ('move_calendar_block', 'done', 'done')]
    # and one that never arrived: the next press puts it in, once
    off(world, task)
    with monkeypatch.context() as m:
        lose(m, 'POST', happens=False, look=False)
        assert on(world, task, due_time='16:00').json() == {'state': 'unknown'}
    assert events(world) == [] and look(world, task)['state'] == 'off' and held(world, task) is None
    assert on(world, task, due_time='16:00').json()['state'] == 'on' and len(events(world)) == 1


def test_a_change_nobody_knows_of_says_what_really_stands_there(world, task, monkeypatch):
    on(world, task)
    with monkeypatch.context() as m:
        lose(m, 'PATCH', look=False)
        assert change(world, task, due_date=DAY, due_time='12:00')['calendar'] == {'state': 'unknown'}
    assert look(world, task)['at'] == {'day': DAY, 'time': '12:00'}
    follower(world, task)
    assert 'behind' not in look(world, task)
    assert lines(world, task)[1:] == [('move_calendar_block', 'failed', 'unknown'), ('move_calendar_block', 'done', 'done')]


def test_the_hours_that_are_taken(world, task):
    def block(eid, start, end, **more):
        return {'id': eid, 'summary': eid, 'start': start, 'end': end, **more}

    def at(day, hour):
        return {'dateTime': f'{day}T{hour}:00+00:00'}
    on(world, task)
    world['g'].standin.events[world['email']].update({e['id']: e for e in (
        block('meeting', at(DAY, '12:30'), at(DAY, '14:00')), block('offer', at(DAY, '16:00'), at(DAY, '17:00'), transparency='transparent'),
        block('night', at(DAY, '23:00'), at(NEXT, '01:00')), block('fair', {'date': '2027-03-13'}, {'date': '2027-03-14'}))})
    # what stands in the calendar of a colleague is no hour of this person
    got = look(world, task, DAY, NEXT, '2027-03-13')
    assert got['taken'] == {DAY: [12, 13, 23], NEXT: [0], '2027-03-13': list(range(24))}, 'its own hour, 10, is not taken'
    assert api(world, 'GET', '/tasks/calendar', params={'day': DAY}).json()['taken'][DAY] == [10, 12, 13, 23], 'for a new task it is'
    assert api(world, 'GET', '/tasks/calendar', params={'day': [DAY] * 9}).status_code == 422
    # Google does not answer: the window is the same without the hours
    world['g'].admin('POST', 'faults', json={'email': world['email'], 'endpoint': 'calendar', 'kind': 'backendError'})
    try:
        got = look(world, task)
        assert got['state'] == 'on' and got['taken'] == {}
    finally:
        world['g'].admin('POST', 'faults', json={'email': world['email'], 'clear': True})


def test_a_deleted_task_takes_its_entry_along(world, task):
    on(world, task)
    got = api(world, 'DELETE', '/tasks/' + task['id'], json={'confirm': True}).json()
    assert got['calendar'] == {'state': 'off'} and events(world) == [] and held(world, task) is None


@pytest.mark.parametrize('how', ['pause', 'older pause', 'switched off'])
def test_paused_or_switched_off_nothing_goes_to_google(world, task, how):
    on(world, task)

    def switch(held):
        if how == 'pause':
            assert api(world, 'POST', '/agent/pause' if held else '/agent/resume').status_code == 200
        elif how == 'switched off':
            assert api(world, 'PUT', '/agent/settings/modes/record', json={'mode': 'off' if held else 'ask'}).status_code == 200
        else:
            with db(world) as c:
                c.execute('insert into user_settings (user_id, autonomy_paused) values (%s, %s) on conflict (user_id) do update '
                          'set autonomy_paused = excluded.autonomy_paused', (world['ws'], held))
    word = 'not_allowed' if how == 'switched off' else 'held'
    switch(True)
    try:
        assert off(world, task).json() == {'state': word}
        for hour in ('11:00', '12:00'):                                  # said each time as it stands at Google
            got = change(world, task, due_date=NEXT, due_time=hour)['calendar']
            assert got['state'] == word and got['at'] == {'day': DAY, 'time': '10:00'}
        follower(world, task)
        assert on(world, new_task(world)).json() == {'state': word}
        assert len(events(world)) == 1 and events(world)[0]['start']['dateTime'][:10] == DAY
    finally:
        switch(False)
    follower(world, task)
    assert events(world)[0]['start']['dateTime'][:16] == NEXT + 'T12:00'


# ------------------------------------------------------------------ 1: nothing Kalmex did not make

def dentist(w, eid='dentist1', **more):
    w['g'].standin.events[w['email']][eid] = kept = {
        'id': eid, 'summary': 'Dentist', 'start': {'dateTime': DAY + 'T08:00:00+00:00'}, 'end': {'dateTime': DAY + 'T09:00:00+00:00'}, **more}
    return dict(kept)


def test_nobody_names_an_entry_through_the_database(world, task, app_stack):
    on(world, task)
    m, kept = member(world, app_stack), dentist(world)
    mine = held(world, task)
    listed = api(world, 'GET', '/tasks', person=m).json()['tasks']
    assert str(mine['connection_id']) not in str(listed) and mine['event_id'] not in str(listed)
    other = new_task(world, 'Call the bank', NEXT, '15:00', person=m)
    for who in (m, world['owner']):
        for ref in (f"{mine['connection_id']}:dentist1", 'dentist1', mine['event_id'], '?abc'):
            data(app_stack, who, world['ws'], 'PATCH', 'tasks', params={'id': 'eq.' + other['id']}, json={'calendar_event_id': ref})
            made = data(app_stack, who, world['ws'], 'POST', 'tasks', json={'user_id': world['ws'], 'title': 'x', 'calendar_event_id': ref})
            assert made.status_code >= 400 or made.json()[0]['calendar_event_id'] is None
        with db(world) as c:
            assert c.execute('select calendar_event_id from tasks where id = %s', (other['id'],)).fetchone()['calendar_event_id'] is None
        row = {'user_id': world['ws'], 'task_id': other['id'], 'person_id': who.user_id, 'connection_id': str(mine['connection_id']), 'account_id': 'x',
               'event_id': 'dentist1', 'wrote': {}}
        assert data(app_stack, who, world['ws'], 'POST', 'kalmex_task_entries', json=row).status_code in (401, 403)
        assert data(app_stack, who, world['ws'], 'PATCH', 'kalmex_task_entries', params={'task_id': 'eq.' + task['id']}, json={'event_id': 'dentist1'}).status_code in (401, 403)
        for fn in ('add', 'ask', 'end', 'due'):
            name = 'kalmex_task_entries_due' if fn == 'due' else 'kalmex_task_entry_' + fn
            assert data(app_stack, who, world['ws'], 'POST', 'rpc/' + name, json={}).status_code in (401, 403, 404)
    assert data(app_stack, m, world['ws'], 'GET', 'kalmex_task_entries').json() == []
    change(world, other, due_date='2027-03-12', due_time='16:00')
    off(world, other), api(world, 'DELETE', '/tasks/' + other['id'], json={'confirm': True}), follower(world)
    assert world['g'].standin.events[world['email']]['dentist1'] == kept and len(events(world)) == 2


@pytest.mark.parametrize('mark', [None, {'private': {'kalmexTask': 'another'}}, {'shared': {'kalmexTask': 'same'}}])
def test_without_its_mark_an_entry_is_only_opened(world, task, mark):
    """The second layer: even a row that names it does not let Kalmex change or delete it."""
    on(world, task)
    dentist(world, **({'extendedProperties': mark} if mark else {}))
    with db(world) as c:
        c.execute("update kalmex_task_entries set event_id = 'dentist1' where task_id = %s", (task['id'],))
    kept = dict(world['g'].standin.events[world['email']]['dentist1'])
    assert look(world, task)['state'] == 'theirs'
    assert change(world, task, due_date=NEXT, due_time='15:00')['calendar']['state'] == 'theirs'
    assert off(world, task).json()['state'] == 'theirs'
    api(world, 'DELETE', '/tasks/' + task['id'], json={'confirm': True}), follower(world, task)
    assert world['g'].standin.events[world['email']]['dentist1'] == kept


def test_an_entry_from_before_the_marks_is_only_opened(world, task, app_stack):
    kept = dentist(world, 'before1', htmlLink='https://www.google.com/calendar/event?eid=before1')
    conn = api(world, 'GET', '/connections').json()['connections'][0]['id']
    with db(world) as c:
        c.execute('update tasks set calendar_event_id = %s where id = %s', (f'{conn}:before1', task['id']))
    assert api(world, 'GET', '/tasks/' + task['id']).json()['task']['calendar'] == 'earlier'
    got = look(world, task)
    assert got['state'] == 'theirs' and got['at'] == {'day': DAY, 'time': '08:00'} and got['link']
    assert change(world, task, due_date=NEXT, due_time='15:00').get('calendar') is None and off(world, task).json() == {'state': 'off'}
    api(world, 'DELETE', '/tasks/' + task['id'], json={'confirm': True}), follower(world)
    assert events(world) == [kept]
    for ref in ('?abc', '?', 'a:b:c', '../../x:y', ':', '?1:x:y'):          # what an earlier version could have left
        t = new_task(world)
        with db(world) as c:
            c.execute('update tasks set calendar_event_id = %s where id = %s', (ref, t['id']))
        assert look(world, t)['state'] == 'off' and on(world, t).json()['state'] == 'on' and off(world, t).json() == {'state': 'off'}


# ------------------------------------------------------------------ 2: disconnected and connected again

def test_connected_again_the_entry_is_found(world, app_stack):
    email = 'again@example.test'
    who = business(world, app_stack, email)
    t = new_task(world, **who)
    path, kept = f"/tasks/{t['id']}/calendar", lambda: list(world['g'].standin.events[email].values())
    see = lambda: api(world, 'GET', '/tasks/calendar', params={'day': DAY, 'task': t['id']}, **who).json()  # noqa: E731
    assert api(world, 'POST', path, json=said(t), **who).json()['state'] == 'on'

    def away():
        for c in api(world, 'GET', '/connections', **who).json()['connections']:
            assert api(world, 'DELETE', '/connections/' + c['id'], **who).status_code == 200
    away()
    got = see()
    assert (got['state'], got['connect'], got['link'][:8]) == ('left', True, 'https://')            # it stays in Google
    assert api(world, 'POST', path, json=said(t), **who).json() == {'state': 'connect'}
    connect(world, app_stack, email, **who)
    assert see()['state'] == 'on'
    got = api(world, 'PATCH', '/tasks/' + t['id'], json={'due_date': NEXT, 'due_time': '10:00'}, **who).json()
    assert got['calendar']['at'] == {'day': NEXT, 'time': '10:00'} and len(kept()) == 1
    assert api(world, 'DELETE', path, **who).json() == {'state': 'off'} and kept() == []
    # another account instead: the old entry stays in Google and is let go of by the next press
    t = api(world, 'GET', '/tasks/' + t['id'], **who).json()['task']
    assert api(world, 'POST', path, json=said(t), **who).json()['state'] == 'on'
    away()
    connect(world, app_stack, 'new@example.test', **who)
    assert see()['state'] == 'left' and api(world, 'DELETE', path, **who).json()['state'] == 'left'
    assert api(world, 'POST', path, json=said(t), **who).json()['account'] == 'new@example.test'
    assert len(kept()) == 1 and len(world['g'].standin.events['new@example.test']) == 1 and see()['state'] == 'on'


# ------------------------------------------------------------------ 3: whose calendar

def test_a_press_goes_only_into_the_persons_own_calendar(world, task, app_stack):
    second = member(world, app_stack, 'owner')
    t = new_task(world, 'Doctor, private', person=second)
    path = f"/tasks/{t['id']}/calendar"
    assert api(world, 'GET', '/tasks/calendar', params={'day': DAY}, person=second).json() == {'state': 'connect', 'taken': {}}
    assert api(world, 'POST', path, json=said(t), person=second).json() == {'state': 'connect'} and events(world) == []
    connect(world, app_stack, 'second@example.test', person=second)
    try:
        assert api(world, 'POST', path, json=said(t), person=second).json()['account'] == 'second@example.test'
        theirs = world['g'].standin.events['second@example.test']
        assert events(world) == [] and [e['summary'] for e in theirs.values()] == ['Doctor, private']
        # the same task in the calendar of the first owner too: two entries, each of its own person
        assert look(world, t)['state'] == 'off' and look(world, t)['taken'][DAY] == []
        assert on(world, t).json()['account'] == world['email'] and len(events(world)) == 1 and len(theirs) == 1
        with db(world) as c:                                             # each one's log has the line of their own calendar
            whose = c.execute("select author_id::text a, count(*) n from kalmex_agent_receipts where summary like 'Doctor%%' group by 1").fetchall()
        assert {r['a']: r['n'] for r in whose} == {world['owner'].user_id: 1, second.user_id: 1}
        assert 'Doctor, private' in api(world, 'GET', '/background/actions', person=second).text
        # whoever changes it: both go along, and each one's log shows its own
        assert change(world, t, due_date=NEXT, due_time='15:00')['calendar']['account'] == world['email']
        assert follower(world) >= 1
        assert [e['start']['dateTime'][:16] for e in (*events(world), *theirs.values())] == [NEXT + 'T15:00'] * 2
        assert api(world, 'DELETE', path, person=second).json() == {'state': 'off'} and len(events(world)) == 1 and not theirs
    finally:
        with db(world) as c:
            c.execute("delete from public.kalmex_connections where account_name = 'second@example.test'")


def test_the_database_refuses_somebody_elses_account(world, task, app_stack):
    second = member(world, app_stack, 'owner')
    with db(world) as c:
        conn = c.execute('select id from kalmex_connections where user_id = %s limit 1', (world['ws'],)).fetchone()['id']
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("select public.kalmex_task_entry_add(%s, %s, %s, %s, 'abcde', null, %s, 90, 'k')",
                      (world['ws'], task['id'], second.user_id, conn, '{"title": "Order sheets", "day": "2027-03-10", "time": "10:00"}'))


def test_with_two_calendars_the_row_says_which_and_one_press_chooses(world, app_stack):
    who = business(world, app_stack, 'home@example.test', 'work@example.test')
    first, second = new_task(world, **who), new_task(world, 'Second', **who)
    see = lambda t: api(world, 'GET', '/tasks/calendar', params={'day': DAY, 'task': t['id']}, **who).json()  # noqa: E731
    got = see(first)
    assert got['accounts'] == ['home@example.test', 'work@example.test'] and got['account'] == 'home@example.test'
    put = lambda t, **more: api(world, 'POST', f"/tasks/{t['id']}/calendar", json={**said(t), **more}, **who).json()  # noqa: E731
    assert put(first, account='work@example.test')['account'] == 'work@example.test'
    inside = lambda box: len(world['g'].standin.events.get(box, {}))  # noqa: E731
    assert (inside('home@example.test'), inside('work@example.test')) == (0, 1)
    assert see(first)['account'] == 'work@example.test' and see(second)['account'] == 'work@example.test', 'the one used last'
    assert put(second, account='somebody@else.test')['account'] == 'work@example.test', 'only one of their own'


# ------------------------------------------------------------------ 5: what the person made their own

@pytest.mark.parametrize('own', [{'summary': 'Sheets: bring the samples'}, {'description': 'Door code 4711'}, {'location': 'Haifa'},
                                 {'attachments': [{'fileUrl': 'x'}]}, {'conferenceData': {'x': 1}},
                                 {'start': {'dateTime': DAY + 'T14:00:00+00:00'}, 'end': {'dateTime': DAY + 'T15:00:00+00:00'}},
                                 {'end': {'dateTime': DAY + 'T12:00:00+00:00'}}])
def test_an_entry_the_person_made_their_own_stays(world, task, own):
    on(world, task)
    [event] = events(world)
    world['g'].standin.events[world['email']][event['id']] = kept = {**event, **own}
    got = off(world, task).json()
    assert got['state'] == 'on' and got['kept'] and got['link'] and events(world) == [kept] and held(world, task)
    got = api(world, 'DELETE', '/tasks/' + task['id'], json={'confirm': True}).json()
    assert got['calendar']['kept'] and follower(world, task) == 1
    assert events(world) == [kept] and held(world, task) is None and [t for t, *_ in lines(world, task)] == ['add_calendar_block']


# ------------------------------------------------------------------ 6: changed by somebody else, somewhere else

def test_whoever_changes_the_task_the_entry_goes_along(world, task, app_stack):
    on(world, task)
    kept = held(world, task)['event_id']
    m = member(world, app_stack)
    got = change(world, task, due_date=DAY, due_time='11:00')
    got = api(world, 'PATCH', '/tasks/' + task['id'], person=m, json={'due_date': NEXT, 'due_time': '15:00'}).json()
    assert 'calendar' not in got and 'calendar' not in got['task'], 'a colleague hears nothing of it'
    assert api(world, 'GET', '/tasks/' + task['id']).json()['task']['calendar'] == 'behind'
    assert follower(world, task) == 1 and events(world)[0]['start']['dateTime'][:16] == NEXT + 'T15:00'
    assert api(world, 'GET', '/tasks/' + task['id']).json()['task']['calendar'] == 'on' and follower(world, task) == 0
    data(app_stack, m, world['ws'], 'PATCH', 'tasks', params={'id': 'eq.' + task['id']}, json={'title': 'Order paper'})       # past every route
    assert follower(world, task) == 1 and events(world)[0]['summary'] == 'Order paper'
    assert api(world, 'DELETE', '/tasks/' + task['id'], person=m, json={'confirm': True}).json()['task']['id'] == task['id']
    assert follower(world, task) == 1 and events(world) == [] and held(world, task) is None
    # who did it stands on each line of the owner's log: their own press, or the colleague
    name = m.email.split('@')[0]
    with db(world) as c:
        told = c.execute("select summary, detail->'allowed_by'->>'by' by, detail->'allowed_by'->>'person_id' who from kalmex_agent_receipts "
                         "where detail->>'event_id' = %s order by created_at", (kept,)).fetchall()
    assert [(r['by'], r['who']) for r in told] == [('request', world['owner'].user_id)] * 2 + [('colleague', m.user_id)] * 3
    assert [r['summary'].rpartition(', ')[2] for r in told[2:]] == [f'changed by {name}', f'changed by {name}', f'removed by {name}']
    shown = [r for r in api(world, 'GET', '/background/actions').json()['rows'] if r.get('what') == 'remove_calendar_block']
    assert shown[0].get('allowed_by', 'colleague') == 'colleague'
    assert [t for t, *_ in lines(world, task)] == ['add_calendar_block', *['move_calendar_block'] * 3, 'remove_calendar_block']


def test_until_the_yes_a_colleagues_change_leaves_the_owners_calendar_alone(world, task, app_stack, monkeypatch):
    """OTHERS is off as it ships: only the owner's own change is carried, and the owner reads that the entry is behind."""
    from services import task_calendar
    monkeypatch.setattr(task_calendar, 'OTHERS', False)
    assert '\nOTHERS = False\n' in Path(task_calendar.__file__).read_text(encoding='utf-8'), 'the yes is not here yet'
    on(world, task)
    before = events(world)[0]
    m = member(world, app_stack)
    for new in ({'title': 'Theirs'}, {'due_date': NEXT, 'due_time': '15:00'}):
        assert api(world, 'PATCH', '/tasks/' + task['id'], person=m, json=new).status_code == 200
    assert follower(world, task) == 0 and events(world)[0] == before
    assert api(world, 'GET', '/tasks/' + task['id']).json()['task']['calendar'] == 'behind'
    change(world, task, due_date=NEXT, due_time='16:00')
    assert events(world)[0]['summary'] == 'Theirs' and events(world)[0]['start']['dateTime'][:16] == NEXT + 'T16:00'


def test_many_changes_in_a_short_time_are_one_write_of_the_last_state(world, task, app_stack):
    from services import task_calendar
    on(world, task)
    m = member(world, app_stack)
    before = len(lines(world, task))
    for n in range(20):
        api(world, 'PATCH', '/tasks/' + task['id'], person=m, json={'title': f'Change {n}'})
        due = asyncio.run(task_calendar.follow_due())
        assert n > 5 or task['id'] not in [r['task_id'] for r in due], 'not due yet'
    follower(world)
    assert events(world)[0]['summary'] == 'Change 19' and len(lines(world, task)) - before <= 4
    with db(world) as c:                                                 # and however often it changes, it is due five seconds after the first
        for _ in range(3):
            c.execute("update tasks set title = title || '.' where id = %s", (task['id'],))
        first = held(world, task)['next_try']
        c.execute("update tasks set title = title || '!' where id = %s", (task['id'],))
    assert held(world, task)['next_try'] == first


@pytest.mark.parametrize('title', ['visit Dana', 'Call Lev', 'v', ' \t\x0b edge \x0c\r\n', 'Order  sheets', '\u00a0Hard space', 'line\nbreak'])
def test_the_database_and_the_server_read_a_name_alike(world, task, app_stack, title):
    data(app_stack, world['owner'], world['ws'], 'PATCH', 'tasks', params={'id': 'eq.' + task['id']}, json={'title': title})
    t = api(world, 'GET', '/tasks/' + task['id']).json()['task']
    assert on(world, t).json()['state'] == 'on' and follower(world, task) == 0
    assert events(world)[0]['summary'] == title.strip(' \t\n\r\f\v')
    data(app_stack, world['owner'], world['ws'], 'PATCH', 'tasks', params={'id': 'eq.' + task['id']}, json={'title': title + ' v'})
    assert follower(world, task) == 1 and events(world)[0]['summary'] == (title + ' v').strip(' \t\n\r\f\v') and follower(world, task) == 0


def test_without_a_day_the_name_still_follows(world, task, app_stack):
    """Nobody can leave words in the owner's calendar that the task does not say."""
    on(world, task)
    m = member(world, app_stack)
    put = lambda **v: (data(app_stack, m, world['ws'], 'PATCH', 'tasks', params={'id': 'eq.' + task['id']}, json=v), follower(world, task))  # noqa: E731
    put(title='Words of a member')
    assert events(world)[0]['summary'] == 'Words of a member'
    put(due_date=None, due_time=None), put(title='Order sheets')
    assert events(world)[0]['summary'] == 'Order sheets' and events(world)[0]['start']['dateTime'][:16] == DAY + 'T10:00', 'it stays where it stands'
    assert follower(world, task) == 0 and 'behind' not in look(world, task)
    got = change(world, task, title='Order paper')
    assert got['calendar']['state'] == 'on' and events(world)[0]['summary'] == 'Order paper'
    put(due_date=NEXT, due_time='11:00')
    assert events(world)[0]['start']['dateTime'][:16] == NEXT + 'T11:00'


def test_a_task_keeps_its_id(world, task, app_stack):
    on(world, task)
    m = member(world, app_stack)
    other = new_task(world, 'Other', person=m)
    for who in (m, world['owner']):
        r = data(app_stack, who, world['ws'], 'PATCH', 'tasks', params={'id': 'eq.' + task['id']}, json={'id': str(uuid.uuid4())})
        assert r.status_code in (400, 403) and api(world, 'GET', '/tasks/' + task['id']).status_code == 200
    with db(world) as c, pytest.raises(psycopg.errors.InsufficientPrivilege):
        c.execute('update tasks set id = gen_random_uuid() where id = %s', (other['id'],))
    data(app_stack, m, world['ws'], 'PATCH', 'tasks', params={'id': 'eq.' + other['id']}, json={'id': other['id'], 'title': 'Same id'})
    assert api(world, 'GET', '/tasks/' + other['id']).json()['task']['title'] == 'Same id', 'its own id is no change'


def test_a_new_task_with_the_id_of_a_deleted_one_does_not_take_its_entry_over(world, task, app_stack):
    on(world, task)
    [event] = events(world)
    m = member(world, app_stack)
    api(world, 'POST', '/agent/pause')
    try:
        assert api(world, 'DELETE', '/tasks/' + task['id'], person=m, json={'confirm': True}).status_code == 200
        follower(world, task)
        assert events(world) == [event], 'paused: nothing goes to Google'
        again = data(app_stack, m, world['ws'], 'POST', 'tasks', json={'id': task['id'], 'user_id': world['ws'], 'title': 'Made again', 'due_date': NEXT, 'due_time': '08:00'})
        assert again.status_code == 201
        t = api(world, 'GET', '/tasks/' + task['id']).json()['task']
        assert 'calendar' not in t and look(world, t)['state'] == 'off' and off(world, t).json() == {'state': 'off'}
        assert on(world, t).json() == {'state': 'held'}
    finally:
        api(world, 'POST', '/agent/resume')
    assert follower(world, task) == 1 and events(world) == [] and held(world, task) is None
    assert on(world, t).json()['at'] == {'day': NEXT, 'time': '08:00'} and len(events(world)) == 1
    # and pressed at once, before the follower came: the old one goes, the new one is put in
    api(world, 'DELETE', '/tasks/' + task['id'], person=m, json={'confirm': True})
    data(app_stack, m, world['ws'], 'POST', 'tasks', json={'id': task['id'], 'user_id': world['ws'], 'title': 'Third', 'due_date': DAY, 'due_time': '09:00'})
    t = api(world, 'GET', '/tasks/' + task['id']).json()['task']
    assert on(world, t).json()['state'] == 'on' and [e['summary'] for e in events(world)] == ['Third'] and not held(world, t)['task_gone']


def test_a_deleted_business_writes_nothing(world, app_stack):
    from services import task_calendar
    email = 'closed@example.test'
    who = business(world, app_stack, email)
    app_stack.new_workspace(who['person'], 'Another')
    t = new_task(world, **who)
    api(world, 'POST', f"/tasks/{t['id']}/calendar", json=said(t), **who)
    kept = list(world['g'].standin.events[email].values())

    def closed(on):
        with db(world) as c:
            c.execute('update workspaces set deleted_at = case when %s then now() end where id = %s', (on, who['ws']))
    with db(world) as c:
        c.execute("update tasks set title = 'After the end' where id = %s", (t['id'],))
    closed(True)
    assert follower(world, t) == 0 and list(world['g'].standin.events[email].values()) == kept
    # deleted between the look and the write
    asyncio.run(task_calendar._follow_as({'user_id': who['ws'], 'person_id': who['person'].user_id, 'task_id': t['id']}))
    assert list(world['g'].standin.events[email].values()) == kept
    closed(False)
    assert follower(world, t) == 1 and [e['summary'] for e in world['g'].standin.events[email].values()] == ['After the end']


def test_an_hour_that_is_none_is_no_fault_of_the_server(world, task):
    on(world, task)
    with db(world) as c:
        c.execute("update tasks set due_time = '99:99' where id = %s", (task['id'],))
    got = change(world, task, title='Order paper')
    assert got['task']['title'] == 'Order paper' and got['calendar']['state'] == 'not_done' and got['calendar']['at'] == {'day': DAY, 'time': '10:00'}
    assert follower(world, task) == 1 and look(world, task)['state'] == 'on'
    assert change(world, task, due_date=DAY, due_time='11:00')['calendar']['at'] == {'day': DAY, 'time': '11:00'} and events(world)[0]['summary'] == 'Order paper'


def test_the_follower_runs_as_the_person_and_holds_nothing_of_whoever_woke_it(world, task, app_stack, monkeypatch):
    """The server's own loop, woken by a colleague's change: every entry is followed as the person whose calendar it is."""
    from services import supabase_client, task_calendar
    from services.auth import principal
    from services.tenancy import current_workspace
    on(world, task)
    far = business(world, app_stack, 'far@example.test')
    t = new_task(world, 'Far', **far)
    api(world, 'POST', f"/tasks/{t['id']}/calendar", json=said(t), **far)
    seen, real = [], task_calendar._follow

    async def follow(ctx, task_id):
        await asyncio.sleep(0.05)                                        # the others run in between
        now = current_workspace()
        seen.append((str(task_id), ctx.workspace_id, ctx.person_id, now.workspace_id, now.person_id, now.role, supabase_client.bound_workspace(), principal()))
        return await real(ctx, task_id)
    monkeypatch.setattr(task_calendar, '_follow', follow)
    with db(world) as c:
        for one in (task, t):
            c.execute("update tasks set due_time = '17:00' where id = %s", (one['id'],))
            c.execute('update kalmex_task_entries set next_try = now() where task_id = %s', (one['id'],))

    async def loop():
        running = asyncio.create_task(task_calendar.follower())
        for _ in range(100):
            await asyncio.sleep(0.05)
            if len(seen) >= 2 and not task_calendar._awake.is_set():
                break
        await asyncio.sleep(0.5)
        running.cancel()
    asyncio.run(loop())
    mine = (task['id'], world['ws'], world['owner'].user_id, world['ws'], world['owner'].user_id, 'owner', world['ws'], None)
    theirs = (t['id'], far['ws'], far['person'].user_id, far['ws'], far['person'].user_id, 'owner', far['ws'], None)
    assert {mine, theirs} <= set(seen) and all(s[1] == s[3] == s[6] and s[2] == s[4] for s in seen)
    assert events(world)[0]['start']['dateTime'][11:16] == '17:00'
    assert [e['start']['dateTime'][11:16] for e in world['g'].standin.events['far@example.test'].values()] == ['17:00']


def test_the_chat_changes_it(world, task):
    from db.tests.test_mind_db import as_person
    from services import task_calendar, tasks
    from services.tenancy import workspace_context
    on(world, task)
    with as_person(world) as client, workspace_context(world['ws'], 'owner', world['owner'].user_id):
        row = tasks.one(tasks.scoped(client.table('tasks').update({'due_time': '15:00'}), world['ws'], task['id']))

        async def go():
            return await task_calendar.follow(await task_calendar.context(world['ws'], world['owner'].user_id, client), row, None)
        assert asyncio.run(go())['at'] == {'day': DAY, 'time': '15:00'}
        client.table('tasks').update({'status': 'dismissed'}).eq('id', task['id']).execute()
    follower(world, task)
    assert events(world) == [] and held(world, task) is None


def test_a_try_that_comes_to_nothing_waits_longer_each_time(world, task, monkeypatch):
    on(world, task)
    with monkeypatch.context() as m:
        lose(m, 'PATCH', happens=False)
        change(world, task, due_date=DAY, due_time='12:00')
        for tries in (1, 2, 3):
            assert follower(world, task) == 1 and held(world, task)['tries'] == tries
    with db(world) as c:
        wait = c.execute('select extract(epoch from next_try - now()) s from kalmex_task_entries where task_id = %s', (task['id'],)).fetchone()['s']
    assert 100 < wait < 180


# ------------------------------------------------------------------ 7 and 8: every line, and no silence

def test_a_lost_answer_of_the_database_loses_no_line(world, task, monkeypatch):
    from services import task_calendar
    real, n = task_calendar._call, []

    async def call(ctx, fn, entry, **params):
        got = await real(ctx, fn, entry, **params)
        if fn.endswith('_end') and len(n) < lost:
            n.append(fn)
            raise httpx.ReadTimeout('database')
        return got
    monkeypatch.setattr(task_calendar, '_call', call)
    lost = 1
    assert on(world, task).json()['state'] == 'on' and lines(world, task) == [('add_calendar_block', 'done', 'done')]
    n.clear()
    assert off(world, task).json() == {'state': 'off'} and [x[2] for x in lines(world, task)] == ['done', 'done']

    async def silent(ctx, fn, entry, **params):                             # and one that stays away, for the entry
        if fn.endswith('_end'):
            raise httpx.ConnectError('database')
        return await real(ctx, fn, entry, **params)
    monkeypatch.setattr(task_calendar, '_call', silent)
    assert on(world, task).json() == {'state': 'asked'} and len(events(world)) == 1
    assert api(world, 'GET', '/tasks/' + task['id']).json()['task']['calendar'] == 'asked' and look(world, task)['state'] == 'asked'
    monkeypatch.setattr(task_calendar, '_call', real)
    late(world, task)
    assert look(world, task)['state'] == 'on' and lines(world, task)[-1] == ('add_calendar_block', 'done', 'done') and len(lines(world, task)) == 3


def test_a_line_that_could_not_be_written_is_written_by_the_next_look(world, task, monkeypatch):
    """Google did it and the log did not answer: nothing is said as ended before its line stands."""
    from services import task_calendar
    real = task_calendar._write_line

    def silent(ctx, task_id, key, line):
        if line['status'] != 'running':
            raise httpx.ConnectError('database')
        return real(ctx, task_id, key, line)
    with monkeypatch.context() as m:
        m.setattr(task_calendar, '_write_line', silent)
        assert on(world, task).json() == {'state': 'asked'} and len(events(world)) == 1
    assert [x[:2] for x in lines(world, task)] == [('add_calendar_block', 'running')]
    late(world, task)
    follower(world, task)
    assert lines(world, task) == [('add_calendar_block', 'done', 'done')] and look(world, task)['state'] == 'on'
    with monkeypatch.context() as m:
        m.setattr(task_calendar, '_write_line', silent)
        assert change(world, task, due_date=DAY, due_time='12:00')['calendar'] == {'state': 'asked'}
    with db(world) as c:
        c.execute('update kalmex_task_entries set asked_until = null where task_id = %s', (task['id'],))
    follower(world, task)
    assert lines(world, task)[1:] == [('move_calendar_block', 'done', 'done')] and events(world)[0]['start']['dateTime'][11:16] == '12:00'


def test_deleted_while_it_is_put_in(world, task):
    world['g'].standin.delay = 0.5
    got = []
    try:
        press = threading.Thread(target=lambda: got.append(on(world, task)))
        press.start()
        for _ in range(100):
            if held(world, task):
                break
        assert api(world, 'DELETE', '/tasks/' + task['id'], json={'confirm': True}).status_code == 200
        press.join()
    finally:
        world['g'].standin.delay = 0
    follower(world, task)
    assert events(world) == [] and held(world, task) is None
    assert [x[0] for x in lines(world, task)] == ['add_calendar_block', 'remove_calendar_block']


def test_a_press_that_took_over_keeps_the_good_entry(world, task, monkeypatch):
    from services import task_calendar
    real, slow = task_calendar.calendar.insert, []

    async def insert(*a):
        made = await real(*a)
        if not slow:
            slow.append(1)
            await asyncio.sleep(3)
        return made
    monkeypatch.setattr(task_calendar.calendar, 'insert', insert)
    monkeypatch.setattr(task_calendar, 'ASKED', 1)
    got = []
    first = threading.Thread(target=lambda: got.append(on(world, task).json()['state']))
    first.start()
    time.sleep(1.8)
    got.append(on(world, task).json()['state'])
    first.join()
    assert got == ['on', 'on'] and len(events(world)) == 1 and held(world, task)['event_id'] == events(world)[0]['id']
    assert lines(world, task) == [('add_calendar_block', 'done', 'done')]


def test_a_slow_google_is_said_after_a_few_seconds(world, task):
    world['g'].standin.delay = 9
    try:
        press = threading.Thread(target=lambda: on(world, task))
        press.start()
        time.sleep(1)
        started = time.monotonic()
        assert on(world, task).json() == {'state': 'asked'} and time.monotonic() - started < 8
        press.join()
    finally:
        world['g'].standin.delay = 0
    assert look(world, task)['state'] == 'on' and len(events(world)) == 1


@pytest.mark.parametrize('day, hour, ends', [('2027-03-28', '01:00', '03:00'), ('2027-03-28', '01:30', '03:30'), ('2027-10-31', '02:30', '02:30')])
def test_the_night_the_clocks_change(world, app_stack, day, hour, ends):
    who = business(world, app_stack, 'clock@example.test')
    api(world, 'PUT', '/workspace/settings', json={'timezone': 'Europe/Berlin'}, **who)
    t = new_task(world, day=day, hour=hour, **who)
    assert api(world, 'POST', f"/tasks/{t['id']}/calendar", json=said(t), **who).json()['at'] == {'day': day, 'time': hour}
    [event] = world['g'].standin.events['clock@example.test'].values()
    assert event['end']['dateTime'][11:16] == ends
    world['g'].standin.events['clock@example.test'].clear()


def test_only_the_owner_of_the_calendar(world, task, app_stack, google):  # noqa: F811
    on(world, task)
    calls, m = len(google.standin.calls), member(world, app_stack, 'admin')
    path = f"/tasks/{task['id']}/calendar"
    mine = dict(person=m)
    assert api(world, 'GET', '/tasks/calendar', params={'day': DAY, 'task': task['id']}, **mine).json() == {'state': 'none', 'taken': {}}
    assert api(world, 'POST', path, json=said(task), **mine).json() == {'state': 'none'}
    assert api(world, 'DELETE', path, **mine).json() == {'state': 'off'}
    far = business(world, app_stack)
    assert api(world, 'GET', '/tasks/calendar', params={'day': DAY, 'task': task['id']}, **far).status_code == 404
    assert api(world, 'GET', '/tasks/' + task['id'], **far).status_code == 404
    assert api(world, 'POST', path, json=said(task), **far).status_code == 404 and api(world, 'DELETE', path, **far).status_code == 404
    t = new_task(world, **far)
    assert api(world, 'POST', f"/tasks/{t['id']}/calendar", json=said(t), **far).json() == {'state': 'connect'}
    assert len(google.standin.calls) == calls and len(events(world)) == 1
