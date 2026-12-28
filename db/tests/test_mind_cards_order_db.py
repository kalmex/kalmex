"""The cards of one answer stand in the order the AI asked for them, however long each call took; and a card the person does not
want after all is closed. Real routes, a scripted AI."""
import asyncio
import json
import re

import pytest

from db.tests.test_mind_abilities_db import gave
from db.tests.test_mind_doors_db import a_new_minute as a_new_minute  # noqa: F401
from db.tests.test_mind_doors_db import cards, chat, closed_network, decide, google, say, sql, w  # noqa: F401

ASKED = ('Call Vaskel', 'Order ink', 'Clean the press')
SAID = 'task call vaskel friday 9, task order ink monday, task clean the press thursday'


@pytest.fixture
def slow(monkeypatch):
    """The first call takes longest, so its card is written last."""
    from services.mind import task_fields
    real = task_fields.checked

    async def checked(ctx, args, task):
        await asyncio.sleep({title: .6 - .3 * n for n, title in enumerate(ASKED)}.get(task.get('title'), 0))
        return await real(ctx, args, task)
    monkeypatch.setattr(task_fields, 'checked', checked)


def three(w, cid):
    rid = say(w, cid, SAID, [('save_task', {'title': t}) for t in ASKED], 'Three tasks are ready.')
    return rid, [(k, c) for k, c in cards(w, cid).items() if c['request_id'] == rid]


def titles(found):
    return tuple(next(f['value'] for f in c['fields'] if f['key'] == 'title') for _, c in found)


def open_list(w):
    """What the AI was given of the things that wait, with the newest message."""
    from services import ai
    text = ' '.join(p.text for p in w['ai'].asked[-1].messages[-1].parts if isinstance(p, ai.Text))
    return json.loads(re.search(r'Each waits for the person[^:]*: (\[.*?\])\]', text)[1])


def test_the_cards_of_an_answer_stand_as_they_were_asked_for(w, slow):
    cid = chat(w)
    rid, found = three(w, cid)
    assert titles(found) == ASKED
    written = sql(w, "select payload #>> '{content,title}' from public.kalmex_chat_approvals where turn_id = %s order by created_at", rid)
    assert [t for t, in written] == list(reversed(ASKED)), 'they were written side by side, the other way round'
    # the next message of the person: the newest answer first, its cards as they stand on the screen
    say(w, cid, 'and a task to buy paper', [('save_task', {'title': 'Buy paper'})], 'Ready.')
    say(w, cid, 'what is open?', 'Four tasks.')
    assert [i['title'] for i in open_list(w)] == ['Buy paper', *ASKED]
    say(w, cid, 'what is on today?', [('today', {})], 'Four tasks.')
    assert [i['details'][0] for i in gave(w, 'today')['waiting_for_your_yes'] if i['in_this_chat']] == ['Buy paper', *ASKED]
    # a card that was decided keeps its place
    assert decide(w, found[1][0], 'approve').json()['state'] == 'done'
    assert titles([(k, c) for k, c in cards(w, cid).items() if c['request_id'] == rid]) == ASKED


def test_two_rounds_of_one_answer_stand_one_after_the_other(w, slow):
    cid = chat(w)
    rid = say(w, cid, SAID, [('save_task', {'title': ASKED[0]}), ('save_task', {'title': ASKED[1]})], [('save_task', {'title': ASKED[2]})], 'Ready.')
    assert titles([(k, c) for k, c in cards(w, cid).items() if c['request_id'] == rid]) == ASKED


def test_screen_counts_cards_across_chats_even_when_three_share_a_request(w):
    def waiting():
        result = w['api'].get('/background/open-items', headers=w['h'])
        assert result.status_code == 200
        page = result.json()
        assert page['count'] == len(page['rows']) and not page['cut']
        return {row['id']: (row['chat_id'], row['request_id']) for row in page['rows']}

    before = waiting()
    here, there = chat(w), chat(w)
    rid, found = three(w, here)
    other = say(w, there, 'task buy paper', [('save_task', {'title': 'Buy paper'})], 'Ready.')
    aid, = cards(w, there)
    expected = {**before, **{key: (here, rid) for key, _ in found}, aid: (there, other)}
    assert len(expected) == len(before) + 4
    assert waiting() == expected
    for decision, (key, _) in zip(('reject', 'approve'), found):
        assert decide(w, key, decision).status_code == 200
        del expected[key]
        assert waiting() == expected


def test_a_waiting_card_the_person_does_not_want_is_closed(w, slow):
    cid = chat(w)
    _, found = three(w, cid)
    ink = found[1][0]
    before = set(cards(w, cid))
    say(w, cid, 'forget the second one', [('close_card', {'action_id': ink})], 'It is gone.')
    now = cards(w, cid)
    assert set(now) == before, 'no new card'
    assert [now[k]['state'] for k, _ in found] == ['waiting', 'rejected', 'waiting']
    assert gave(w, 'close_card')['state'] == 'rejected'
    assert decide(w, ink, 'approve').json()['state'] == 'rejected', 'a late yes does nothing'
    # once more, and one that was carried out: it says how it stands and changes nothing
    assert decide(w, found[0][0], 'approve').json()['state'] == 'done'
    for aid, state in ((ink, 'rejected'), (found[0][0], 'done')):
        say(w, cid, 'forget it', [('close_card', {'action_id': aid})], 'So it stands.')
        assert gave(w, 'close_card')['state'] == state and cards(w, cid)[aid]['state'] == state
    say(w, cid, 'forget it', [('close_card', {'action_id': '00000000-0000-4000-8000-000000000000'})], 'There is none.')
    assert 'error' in gave(w, 'close_card')


def test_a_card_of_another_chat_is_not_closed_from_here(w):
    first, second = chat(w), chat(w)
    say(w, first, 'task order ink', [('save_task', {'title': 'Order ink'})], 'Ready.')
    aid, = cards(w, first)
    say(w, second, 'forget it', [('close_card', {'action_id': aid})], 'There is none.')
    assert 'error' in gave(w, 'close_card') and cards(w, first)[aid]['state'] == 'waiting'


@pytest.mark.parametrize('state', ['removed', 'done'])
def test_a_task_that_does_not_exist_is_not_added_to_be_removed(w, state):
    cid = chat(w)
    say(w, cid, 'forget the ink', [('save_task', {'title': 'Order ink', 'state': state})], 'Which one?')
    assert 'error' in gave(w, 'save_task') and not cards(w, cid)
