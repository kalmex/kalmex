"""Chat stream contract, the server side: what the conversation, the record and the stream send to the screen
must be in frames.schema.json, the one source the screen's tests read too
(frontend/src/hud/chat2/conversation.test.mjs).

`test_contract_examples_and_fixtures` and `test_durable_events_match_the_contract` pin the contract and its Python
reader.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import uuid
import pytest

from tests import record_events as ev
from tests.memory_record import MemoryRecord
from tests import chat_frames as contract

FIXTURES = json.loads((contract.SCHEMA_PATH.parent / 'frames.fixtures.json').read_text(encoding='utf-8'))


def _missing(what: str):
    pytest.fail(f'feature missing: {what}')


def _in_contract(frame: dict, where: str) -> None:
    got = contract.problems(frame, 'sender')
    assert got == [], f'{where}: a frame outside the contract: {got} in {json.dumps(frame)[:300]}'


# ------------------------------------------------------------------ the contract itself (green: pins the reader)

def test_contract_examples_and_fixtures():
    """The schema's examples are valid for the sender; every fixture frame of the screen's tests is valid for the
    screen unless it is marked bad, and every bad one is refused: the Python and JS readers decide alike."""
    for kind, frame in contract.SCHEMA['examples'].items():
        assert contract.kind_of(frame) == kind
        assert contract.problems(frame, 'sender') == [], kind
    for case in FIXTURES['cases']:
        for f in case['frames']:
            if 'bad' in f:
                assert contract.problems(f['frame'], 'receiver'), (case['name'], f['bad'])
            else:
                assert contract.problems(f, 'receiver') == [], (case['name'], f)
    near = dict(contract.SCHEMA['examples']['text.conversation'], part='control')
    assert contract.problems(near, 'receiver')
    assert contract.kind_of(dict(near, by='model')) is None
    assert set(contract.SCHEMA['screen_views']) == {'sending', 'waiting', 'words', 'decided', 'answered', 'failed'}


def test_durable_events_match_the_contract():
    """The durable event constructors (tests/record_events.py, the shapes of the database functions) give data the contract accepts from a sender, with the conversation's routing; every durable type of
    events.DURABLE is in the contract and the contract has no type events.py does not know."""
    assert set(contract.DURABLE) == set(ev.DURABLE)
    routing = {'conversation': 'claude-sonnet-5-5@low', 'reason': 'conversation_fixed', 'fallback_from': None,
               'retries': 0, 'first_word_ms': 900, 'tainted': False}
    datas = {
        'request.received': ev.request_received(author_id='p1', message='Hi', origin='person', origin_ref=None,
                                                request_seq=1),
        'request.outcome': ev.request_outcome(outcome='answer', basis='chat', routing=routing),
        'answer.committed': ev.answer_committed(kind='answer', text='Hello.', written_by='conversation',
                                                reply_to_seq=1),
        'request.state': ev.request_state(state='answered', failure=None),
        'receipt.recorded': ev.receipt_recorded(receipt_id='x1', kind='draft',
                                                action='draft_message', summary='A draft', told={}, allowed_by='rule'),
        'output.added': ev.output_added(output_id='o1', kind='document', title='Tenders',
                                        result_id='r1'),
        'form.answered': ev.form_answered(form_request_id='q2', by_request_id='q3'),
        # the price mark of a reply
        'request.charged': ev.request_charged(cost_usd=0.00412, total_usd=0.00412, basis='measured', open=0,
                                              charges=2, parts=[{'part': 'conversation', 'cost_usd': 0.00412}],
                                              models=[{'part': 'conversation', 'provider': 'anthropic',
                                                       'model': 'claude-sonnet-5-5', 'cost_usd': 0.00412}]),
    }
    datas['memory.hidden'] = {'code': 'forgotten'}
    from services.mind import actions
    card = {'id': 'a1', 'title': 'Add a task', 'status': 'pending', 'expires_at': '2099-01-01T00:00:00+00:00',
            'payload': {'tool': 'create_task', 'content': {'title': 'Order sheets', 'due': '2026-12-28'}, 'zone': 'UTC'}}
    datas['action.opened'] = actions.view(card)
    datas['action.changed'] = actions.view({**card, 'status': 'done', 'finished_at': '2026-12-23T10:00:00+00:00', 'result': {}})
    assert datas['action.opened']['state'] == 'waiting' and datas['action.changed']['state'] == 'done'
    assert set(datas) == set(contract.DURABLE)
    for n, (t, data) in enumerate(datas.items(), start=1):
        request_id = None if t == 'memory.hidden' else 'q1'
        _in_contract(ev.envelope(n, t, request_id, data), t)
    for f in (ev.ready(0), ev.again(3), ev.keepalive()):
        _in_contract(f, f['type'])


def test_contract_takes_only_its_own_words_and_counts_characters_as_the_database():
    routing = {'conversation': 'claude-sonnet-5-5@low', 'reason': 'fallback', 'fallback_from': None, 'retries': 0, 'first_word_ms': 900, 'tainted': False}
    for reason, fits in (('fallback', True), ('made_up', False)):
        sent = ev.envelope(2, 'request.outcome', 'q1', ev.request_outcome(outcome='answer', basis='chat', routing={**routing, 'reason': reason}))
        for mode in ('sender', 'receiver'):
            assert (contract.problems(sent, mode) == []) is fits, (reason, mode)
    title = 'x' * 199 + '\U0001F600'  # 200 characters, 201 UTF-16 units: the database allows it
    ask = ev.envelope(3, 'answer.committed', 'q1', ev.answer_committed(kind='ask', text='Which one?', written_by='conversation', reply_to_seq=1,
                                                                       form={'form_id': 'q1', 'title': title, 'fields': []}))
    assert contract.problems(ask, 'receiver') == []
    ask['data']['form']['title'] += 'x'
    assert contract.problems(ask, 'receiver')


# ------------------------------------------------------------------ the server's own frames

def test_text_and_drop_frames_carry_attempt_and_generation():
    """The frame constructors: a conversation text frame carries `attempt` and `generation`;
    a drop frame exists with the contract's exact fields; both validate for the sender."""
    params = inspect.signature(ev.text_frame).parameters
    if 'attempt' not in params or 'generation' not in params:
        _missing('services.brain.events.text_frame(attempt=, generation=)')
    if not hasattr(ev, 'drop_frame'):
        _missing('services.brain.events.drop_frame')
    f = ev.text_frame('q1', 'answer', 0, 'Hello.', attempt=2, generation=3)
    _in_contract(f, 'text_frame')
    assert (f['attempt'], f['generation']) == (2, 3)
    d = ev.drop_frame('q1', 'answer', attempt=1, generation=3)
    _in_contract(d, 'drop_frame')
    assert 'text' not in d and d['drop'] is True        # the acceptance tests tell frames apart by these
    for bad in ({'part': 'cannot'}, {'attempt': 0}, {'generation': 0}):
        with pytest.raises((ValueError, TypeError)):
            ev.text_frame('q1', bad.get('part', 'answer'), 0, 'x', attempt=bad.get('attempt', 1),
                          generation=bad.get('generation', 1))


def test_stream_replays_attempt_and_generation():
    """stream.follow, over a record whose live words carry (generation, attempt): the replay frame at offset 0 carries
    them; when the record's words move to a newer attempt after this connection sent older ones, the connection sends
    the newer attempt from offset 0 (a shorter text is not lost to a length count). Its words take the place of the older
    ones on the screen; a drop before them would show an empty answer for a moment."""
    from services.brain import stream as stream_mod
    rec = MemoryRecord(conversation_id='c1', author_id='p1')
    params = inspect.signature(rec.live).parameters
    if 'attempt' not in params or 'generation' not in params:
        _missing('MemoryRecord.live(attempt=, generation=) and live_parts carrying them')
    rid = str(uuid.uuid4())
    rec.begin(rid, 'Hi')
    rec.live(rid, 'answer', 'Fine. All good here', 'conversation', attempt=1, generation=1)

    async def connect(changes):
        got = []
        gen = stream_mod.follow(rec, 'c1', 0, window=0.6, poll_active=0.05, poll_idle=0.05, keepalive=10)
        async for f in gen:
            got.append(f)
            if f.get('type') == 'text' and changes:
                changes.pop(0)()
            if f.get('type') == 'again':
                break
        return got
    frames = asyncio.run(asyncio.wait_for(connect([lambda: rec.live(rid, 'answer', 'Fine.', 'conversation',
                                                                       attempt=2, generation=1)]), 10))
    for f in frames:
        _in_contract(f, 'stream.follow')
    texts = [f for f in frames if f.get('type') == 'text']
    assert texts[0]['at'] == 0 and (texts[0]['generation'], texts[0]['attempt']) == (1, 1)
    assert not [f for f in frames if f.get('type') == 'drop']
    second = [f for f in texts if f['attempt'] == 2]
    assert second and second[0]['at'] == 0 and ''.join(f['text'] for f in second) == 'Fine.'


def test_route_takes_the_screen_messages():
    """The routes accept exactly what the screen sends (send.person, send.retry, warm) and refuse
    a message that says two things at once or holds a field the screen does not send."""
    from routers import brain_v2
    paths = {(m, r.path) for r in brain_v2.router.routes for m in getattr(r, 'methods', ())}
    if ('POST', '/brain/v2/chats/{cid}/warm') not in paths:
        _missing('POST /brain/v2/chats/{cid}/warm')
    rid, form = str(uuid.uuid4()), str(uuid.uuid4())
    for kind, body in (('send.person', {'id': rid, 'message': 'Hi'}),
                       ('send.person', {'id': rid, 'message': 'Use your defaults',
                                        'ask_reply': {'question': form, 'rows': ['height'], 'pick': True}}),
                       ('send.person', {'id': rid, 'message': 'open youtube', 'opened': {'address': 'https://www.youtube.com/', 'tab': True}}),
                       ('send.retry', {'id': rid, 'message': 'Hi', 'origin': 'retry', 'origin_ref': form})):
        assert contract.message_kind('POST', '/brain/v2/chats/c1/requests', body) == kind
        brain_v2.NewRequest(**body)
    # a page of v0.1.1 that stayed open over the update can still write
    assert 'client_free_ms' not in brain_v2.NewRequest(id=rid, message='Hi', client_free_ms=40).model_dump()
    from pydantic import ValidationError
    for bad in ({'confirmation': {'question': form, 'kind': 'style_confirm', 'accept': True}}, {'regenerate': form},
                {'ask_reply': {'question': form, 'rows': [], 'pick': True}},
                {'values': {'choice': 0}}, {'origin': 'form'},
                {'work_item_id': 'w9'}, {'opened': {'address': 'https://www.youtube.com/', 'tab': True}}):
        with pytest.raises(ValidationError):
            brain_v2.NewRequest(**{'id': rid, 'message': 'Hi', 'origin': 'retry', 'origin_ref': form, **bad})


# ------------------------------------------------------------------ the routes' answers

_SEND_ROUTES = ('send.person', 'send.retry', 'stop')


def test_screen_answers_list_every_answer_of_the_routes():
    """The Python side: every entry of the send route's ANSWERS and the 202 shape are listed in `screen_answers`."""
    from routers import brain_v2
    for code, (status, detail) in brain_v2.ANSWERS.items():
        for route in _SEND_ROUTES:
            assert contract.listed(route, status, detail), f'{route}: {status} {detail} ({code}) is not in screen_answers'
    for route in ('send.person', 'send.retry'):
        for writer in ('started', 'alive', 'null'):
            assert contract.listed(route, '2xx', f'writer {writer}'), f'{route}: the 202 writer {writer}'
    for route in ('send.person', 'stop'):
        assert contract.listed(route, 'other', 'any') and contract.listed(route, 'none', 'any'), route


def test_screen_answers_reader_refuses_a_broken_section():
    good = contract.SCREEN_ANSWERS
    assert contract.answer_problems(good) == []
    broken = json.loads(json.dumps(good))
    broken['routes']['send.person'][0]['event'] = 'maybe'
    assert contract.answer_problems(broken)
    broken = json.loads(json.dumps(good))
    broken['routes']['send.person'] = [r for r in broken['routes']['send.person'] if r['status'] != 'other']
    assert any('no row other any' in p for p in contract.answer_problems(broken))
    broken = json.loads(json.dumps(good))
    broken['routes']['nowhere'] = {'same_as': 'send.person'}
    assert contract.answer_problems(broken)
