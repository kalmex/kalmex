"""B5 chat stream contract, the server side: what P3a, the record and the stream send to the screen
must be in docs/evidence/b5/frames.schema.json, the one source the screen's tests read too
(frontend/src/hud/chat2/p4a.test.mjs). Written before P3a and P4a are built; `docs/evidence/b5/P3A-FRAMES-NOTE.md`
names what each test binds.

Green now (they pin the contract and its Python reader): `test_contract_examples_and_fixtures`,
`test_b3_durable_events_match_the_contract`. Red until P3a ("feature missing: ..."): the rest.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import uuid
import pytest

from services.brain import events as ev
from tests.memory_record import MemoryRecord
from tests import b5_frames as contract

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
    assert set(contract.SCHEMA['screen_views']) == {'sending', 'waiting', 'words', 'decided', 'working', 'confirm',
                                                    'tapped', 'answered', 'failed'}


def test_b3_durable_events_match_the_contract():
    """The durable event constructors (services.brain.events, the shapes the database functions write too) give data
    the contract accepts from a sender, with B5's routing; every durable type of events.DURABLE is in the contract and
    the contract has no type events.py does not know."""
    assert set(contract.DURABLE) == set(ev.DURABLE)
    routing = {'conversation': 'claude-sonnet-5-5@low', 'reason': 'conversation_fixed', 'fallback_from': None,
               'retries': 0, 'first_word_ms': 900, 'tainted': False}
    datas = {
        'request.received': ev.request_received(author_id='p1', message='Hi', origin='person', origin_ref=None,
                                                request_seq=1),
        'request.outcome': ev.request_outcome(outcome='answer', basis='social', routing=routing),
        'ack.committed': ev.ack_committed(text='On it.', reply_to_seq=1),
        'answer.committed': ev.answer_committed(kind='answer', text='Hello.', written_by='conversation',
                                                reply_to_seq=1),
        'request.state': ev.request_state(state='answered', failure=None),
        'work.created': ev.work_created(work_item_id='w1', kind='long', title='Solar tenders', executor='worker',
                                        budget_usd=2.0),
        'work.planned': ev.work_planned(work_item_id='w1', steps=[{'id': 's1', 'n': 1, 'title': 'Search',
                                                                   'state': 'queued'}]),
        'work.step': ev.work_step(work_item_id='w1', step={'id': 's1', 'n': 1, 'title': 'Search', 'state': 'done'}),
        'work.state': ev.work_state(work_item_id='w1', state='running', stopping=False, reason_code=None,
                                    spent_usd=0.01, budget_usd=2.0, executor='worker'),
        'receipt.recorded': ev.receipt_recorded(receipt_id='x1', work_item_id='w1', step_id=None, kind='draft',
                                                action='draft_message', summary='A draft', told={}, allowed_by='rule'),
        'output.added': ev.output_added(output_id='o1', work_item_id='w1', kind='document', title='Tenders',
                                        result_id='r1'),
        'form.answered': ev.form_answered(form_request_id='q2', by_request_id='q3'),
        'notice': ev.notice(code='plain'),
        'approval.opened': {'approval_id': 'a1'},
        'approval.decided': {'approval_id': 'a1', 'state': 'approved'},
        'plan.proposed': {'plan_id': 'p1', 'work_item_id': 'w1', 'version': 1, 'state': 'proposed'},
        'plan.decided': {'plan_id': 'p1', 'work_item_id': 'w1', 'version': 1, 'state': 'approved'},
        # S18 - REGISTRY-SLICE-1: the slip record of a lookup and the price mark of a reply
        'lookup.done': ev.lookup_done(item='costs.charges', op='one', asked={'of': 'last'}, recorded=True,
                                      figures={'cost_usd': 0.00412, 'models': ['claude-sonnet-5-5']}),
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
    assert set(datas) == set(ev.DURABLE)
    for n, (t, data) in enumerate(datas.items(), start=1):
        request_id = None if t == 'memory.hidden' else 'q1'
        _in_contract(ev.envelope(n, t, request_id, data), t)
    for f in (ev.ready(0), ev.again(3), ev.keepalive()):
        _in_contract(f, f['type'])


def test_contract_historical_reason_is_for_the_screen_only():
    """History accepts stored routing data. Current senders must specify a current routing reason."""
    routing = {'conversation': None, 'served_by': 'model-x', 'reason': 'old_runtime'}
    outcome = ev.envelope(2, 'request.outcome', 'q1', ev.request_outcome(outcome='answer', basis=None, routing=routing))
    assert contract.problems(outcome, 'receiver') == []
    # fix round 2: a sender-complete routing, so the reason alone is what a sender is refused for
    complete = {'conversation': 'claude-sonnet-5-5@low', 'reason': 'old_runtime', 'fallback_from': None, 'retries': 0,
                'first_word_ms': 900, 'tainted': False}
    sent = ev.envelope(2, 'request.outcome', 'q1',
                       ev.request_outcome(outcome='answer', basis='social', routing=complete))
    got = contract.problems(sent, 'sender')
    assert len(got) == 1 and 'routing.reason' in got[0] and 'old_runtime' in got[0], got
    fallback = dict(sent, data=dict(sent['data'], routing=dict(complete, reason='fallback')))
    assert contract.problems(fallback, 'sender') == []
    assert contract.problems(sent, 'receiver') == []
    # a receiver_enum on a field with no enum is refused when the schema loads
    assert contract.language_problems({'fields': {'x': {'type': 'string', 'receiver_enum': ['a']}}})
    assert contract.language_problems({k: v for k, v in contract.SCHEMA.items() if k != 'language'}) == []
    unknown = ev.envelope(2, 'request.outcome', 'q1', ev.request_outcome(outcome='answer', basis=None,
                                                                          routing={**routing, 'reason': 'made_up'}))
    assert contract.problems(unknown, 'receiver'), 'only the named legacy value is accepted'
    reason = contract.DURABLE['request.outcome']['data']['routing']['fields']['reason']
    assert reason['receiver_enum'] == ['old_runtime'] and 'old_runtime' not in reason['enum']
    title = 'x' * 79 + '\U0001F600'  # 80 characters, 81 UTF-16 units: the database allows it
    work = ev.envelope(3, 'work.created', 'q1', ev.work_created(work_item_id='w1', kind='long', title=title,
                                                                executor='worker', budget_usd=None))
    assert contract.problems(work, 'receiver') == []
    assert contract.problems(dict(work, data=dict(work['data'], title=title + 'x')), 'receiver')


# ------------------------------------------------------------------ P3a binds (red until P3a)

def test_p3a_text_and_drop_frames_carry_attempt_and_generation():
    """P3a's frame constructors: a conversation text frame carries `attempt` and `generation` (review 2 section 3,
    attack 107); a drop frame exists with the contract's exact fields; both validate for the sender."""
    params = inspect.signature(ev.text_frame).parameters
    if 'attempt' not in params or 'generation' not in params:
        _missing('services.brain.events.text_frame(attempt=, generation=)')
    if not hasattr(ev, 'drop_frame'):
        _missing('services.brain.events.drop_frame')
    f = ev.text_frame('q1', 'answer', 0, 'Hello.', by='conversation', attempt=2, generation=3)
    _in_contract(f, 'text_frame')
    assert (f['attempt'], f['generation']) == (2, 3)
    d = ev.drop_frame('q1', 'answer', attempt=1, generation=3)
    _in_contract(d, 'drop_frame')
    assert 'text' not in d and d['drop'] is True        # the acceptance tests tell frames apart by these
    for bad in ({'part': 'cannot'}, {'attempt': 0}, {'generation': 0}):
        with pytest.raises((ValueError, TypeError)):
            ev.text_frame('q1', bad.get('part', 'answer'), 0, 'x', by='conversation', attempt=bad.get('attempt', 1),
                          generation=bad.get('generation', 1))


SAY = 'Hello there. This is a short answer of two sentences.'


def test_p3a_stream_replays_attempt_and_generation():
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


def test_p3a_route_takes_the_screen_messages():
    """The routes P3a owns accept exactly what the screen sends (send.person with client_free_ms, send.form with
    values.choice, warm) and refuse a form tap that names its own target: the server reads the target and the action
    from its own stored ask, never from the tap."""
    from routers import brain_v2
    fields = getattr(brain_v2.NewRequest, 'model_fields', {})
    if 'client_free_ms' not in fields:
        _missing('brain_v2.NewRequest.client_free_ms')
    if 'values' not in fields:
        _missing('brain_v2.NewRequest.values')
    paths = {(m, r.path) for r in brain_v2.router.routes for m in getattr(r, 'methods', ())}
    if ('POST', '/brain/v2/chats/{cid}/warm') not in paths:
        _missing('POST /brain/v2/chats/{cid}/warm')
    rid, form = str(uuid.uuid4()), str(uuid.uuid4())
    for kind, body in (('send.person', {'id': rid, 'message': 'Hi', 'client_free_ms': 40}),
                       ('send.person', {'id': rid, 'message': 'Keep',
                                        'confirmation': {'question': form, 'kind': 'style_confirm', 'accept': False}}),
                       ('send.person', {'id': rid, 'message': 'Use your defaults',
                                        'ask_reply': {'question': form, 'rows': ['height'], 'pick': True}}),
                       ('send.person', {'id': rid, 'message': 'open youtube', 'opened': {'address': 'https://www.youtube.com/', 'tab': True}}),
                       ('send.form', {'id': rid, 'message': 'Stop Solar tenders', 'origin': 'form',
                                      'origin_ref': form, 'values': {'choice': 0}}),
                       ('send.retry', {'id': rid, 'message': 'Hi', 'origin': 'retry', 'origin_ref': form})):
        assert contract.message_kind('POST', '/brain/v2/chats/c1/requests', body) == kind
        brain_v2.NewRequest(**body)
    from pydantic import ValidationError
    for bad in ({'confirmation': {'question': form, 'kind': 'style_confirm', 'accept': True}},
                {'ask_reply': {'question': form, 'rows': [], 'pick': True}},
                {'values': {'choice': 0, 'work_item_id': 'w9'}}, {'values': {'choice': -1}}, {'client_free_ms': -5},
                {'work_item_id': 'w9'}, {'opened': {'address': 'https://www.youtube.com/', 'tab': True}}):
        with pytest.raises(ValidationError):
            brain_v2.NewRequest(**{'id': rid, 'message': 'Stop', 'origin': 'form', 'origin_ref': form,
                                   'values': {'choice': 0}, **bad})


# ------------------------------------------------------------------ the routes' answers (B5-OUT1, green on the branch)

_SEND_ROUTES = ('send.person', 'send.retry', 'send.form', 'stop')


def test_screen_answers_list_every_answer_of_the_routes():
    """O-T2, the Python side: every entry of the send route's ANSWERS (also `_work_call`'s, which answers through the
    same table), every ApprovalError code of the decide route, and the 202 shape are listed in `screen_answers`."""
    import re as _re
    from pathlib import Path
    from routers import brain_v2
    for code, (status, detail) in brain_v2.ANSWERS.items():
        for route in _SEND_ROUTES:
            assert contract.listed(route, status, detail), f'{route}: {status} {detail} ({code}) is not in screen_answers'
    for route in ('send.person', 'send.retry', 'send.form'):
        for writer in ('started', 'alive', 'null'):
            assert contract.listed(route, '2xx', f'writer {writer}'), f'{route}: the 202 writer {writer}'
    source = (Path(__file__).resolve().parents[1] / 'services' / 'chat_approvals.py').read_text(encoding='utf-8')
    codes = set(_re.findall(r"ApprovalError\('([a-z_]+)',\s*'[^']*',\s*(\d+)", source))
    assert codes, 'no ApprovalError found in services/chat_approvals.py'
    for code, status in codes:
        assert contract.listed('decide', int(status), code), f'decide: {status} {code} is not in screen_answers'
    for route in ('send.person', 'send.form', 'stop', 'decide'):
        assert contract.listed(route, 'other', 'any') and contract.listed(route, 'none', 'any'), route


def test_screen_answers_reader_refuses_a_broken_section():
    good = contract.SCREEN_ANSWERS
    assert contract.answer_problems(good) == []
    broken = json.loads(json.dumps(good))
    broken['routes']['send.form'][0]['event'] = 'maybe'
    assert contract.answer_problems(broken)
    broken = json.loads(json.dumps(good))
    broken['routes']['send.form'] = [r for r in broken['routes']['send.form'] if r['status'] != 'other']
    assert any('no row other any' in p for p in contract.answer_problems(broken))
    broken = json.loads(json.dumps(good))
    broken['routes']['nowhere'] = {'same_as': 'send.person'}
    assert contract.answer_problems(broken)


def test_order_rule_of_a_tap_is_in_the_contract():
    assert any('origin form' in r['rule'] and 'same transaction' in r['rule'] and 'form.answered' in r['rule']
               for r in contract.ORDER_RULES)
