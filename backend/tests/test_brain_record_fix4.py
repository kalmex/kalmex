"""B3 fix round 4: the server half of docs/evidence/b3/DELIVERY-DESIGN.md, row by row.

Every way a begin can end is played through the real route (`brain_v2.send`) and the real `DbRecord` over a data API
stand-in that stores in memory (MemoryRecord) and then fails the way postgrest-py fails: its `APIError` with the
database's code, with a gateway's HTTP status as the code (`generate_default_error_message`), a lost connection or a
read timeout, before the database stored anything or after it did. For each row: what the server stored, what the
route answered, and that a stored message gets exactly one writer from the outbox's resend. The classification table
itself (`FAULTS`) is walked case by case, every row of it reached, an error nobody listed included.

The screen's half (the outbox and what the person sees) is frontend/src/hud/chat2/delivery.test.mjs.
"""
from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException
from postgrest.exceptions import APIError, generate_default_error_message

from services.brain import stream
from services.brain.record import FAULTS, UNKNOWN, DbRecord, RecordRefused, fault_class, refusal
from tests.memory_record import MemoryRecord


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def api_error(code, message='refused', hint=None):
    return APIError({'code': code, 'message': message, 'hint': hint, 'details': None})


def gateway(status: int):
    """What postgrest-py raises when a gateway answers with its own page instead of the data API's JSON."""
    response = httpx.Response(status, content=b'<html><body>gateway page</body></html>',
                              request=httpx.Request('POST', 'http://data-api.test/rest/v1/rpc/kalmex_request_begin'))
    return APIError(generate_default_error_message(response))


# ------------------------------------------------------------------ the table, case by case

# (row of DELIVERY-DESIGN.md, the fault, its class, the route's status)
CASES = [
    ('2 network drop before send', httpx.ConnectError('connection refused'), 'retry', 503),
    ('3 network drop after send', httpx.RemoteProtocolError('server disconnected'), 'retry', 503),
    ('3 network drop after send', ConnectionError('connection reset'), 'retry', 503),
    ('4 read timeout', httpx.ReadTimeout('read timed out'), 'retry', 503),
    ('4 read timeout', TimeoutError('timed out'), 'retry', 503),
    ('5 gateway 502', gateway(502), 'retry', 503),
    ('5 gateway 503', gateway(503), 'retry', 503),
    ('5 gateway 504', gateway(504), 'retry', 503),
    ('5 gateway 520', gateway(520), 'retry', 503),
    ('5 gateway 599', gateway(599), 'retry', 503),
    ('5 gateway 500', gateway(500), 'retry', 503),
    ('6 busy', api_error('53400', 'busy', 'busy'), 'busy', 429),
    ('6b gateway 429', gateway(429), 'retry', 503),
    ('6b gateway 408', gateway(408), 'retry', 503),
    ('7 transient 08006', api_error('08006', 'connection failure'), 'retry', 503),
    ('7 transient 40P01', api_error('40P01', 'deadlock detected'), 'retry', 503),
    ('7 transient 40001', api_error('40001', 'could not serialize access'), 'retry', 503),
    ('7 transient 55P03', api_error('55P03', 'lock not available'), 'retry', 503),
    ('7 transient 57014', api_error('57014', 'canceling statement due to statement timeout'), 'retry', 503),
    ('7 transient 57P01', api_error('57P01', 'terminating connection'), 'retry', 503),
    ('7 transient 57P03', api_error('57P03', 'the database system is starting up'), 'retry', 503),
    ('7 transient 53300', api_error('53300', 'too many connections'), 'retry', 503),
    ('7 transient PGRST000', api_error('PGRST000', 'could not connect'), 'retry', 503),
    ('7 transient PGRST003', api_error('PGRST003', 'timed out acquiring connection'), 'retry', 503),
    ('8 final P0001', api_error('P0001', 'unknown chat access kind write2'), 'invalid', 422),
    ('8 final 22023', api_error('22023', 'A request needs its id and its chat'), 'invalid', 422),
    ('8 final 22P02', api_error('22P02', 'invalid input syntax for type uuid'), 'invalid', 422),
    ('8 words refused 22001', api_error('22001', 'value too long'), 'not_kept', 422),
    ('8 words refused by a check', api_error('23514', 'new row for relation "x" violates check constraint "x_data_check"'),
     'not_kept', 422),
    ('8 final 23502', api_error('23502', 'null value'), 'invalid', 422),
    ('8 final 23505 conflict', api_error('23505', 'Message identity conflict'), 'conflict', 409),
    ('8 final 23505 one answer', api_error('23505', 'This request already has its answer', 'one answer'),
     'one_answer', 409),
    ('8 final 42501 model', api_error('42501', 'work model refused', 'model'), 'model_not_allowed', 409),
    ('8 final 42501', api_error('42501', 'not found in this business'), 'not_found', 404),
    # CONTRACT 18.48 L1: the trip's reservation not confirmed is sent again with a new call id
    ('8b 55000 reservation not confirmed', api_error('55000', 'The reservation was not confirmed', 'reservation'),
     'retry', 503),
    # CONTRACT 18.40, 18.49 O4: the ledger says it cannot count the call: final, its own plain line
    ('8c ledger cannot count', api_error('55000', 'The usage ledger cannot count', 'usage_unavailable'),
     'usage_unavailable', 503),
    ('8 final 55000', api_error('55000', 'This answer does not fit the request'), 'state', 409),
    ('8 final 23514 of a trigger', api_error('23514', 'a plan version is decided once'), 'state', 409),
    ('9 auth PGRST301', api_error('PGRST301', 'JWT expired'), 'auth', 401),
    ('9 auth PGRST303', api_error('PGRST303', 'JWT claims invalid'), 'auth', 401),
    ('9 auth gateway 401', gateway(401), 'auth', 401),
    ('11 unknown XX000', api_error('XX000', 'internal error'), 'retry', 503),
    ('11 unknown PGRST202', api_error('PGRST202', 'Could not find the function'), 'retry', 503),
    ('11 unknown PGRST999', api_error('PGRST999', 'something new'), 'retry', 503),
    ('11 unknown code ZZ999', api_error('ZZ999', 'a code nobody listed'), 'retry', 503),
    ('11 unknown gateway 403 page', gateway(403), 'retry', 503),
    ('11 unknown gateway 418 page', gateway(418), 'retry', 503),
    ('11 unknown, no code', api_error(None, 'no code at all'), 'retry', 503),
    ('11 unknown Python error', ValueError('a bug in the call'), 'retry', 503),
    ('11 unknown Python error', KeyError('p_user'), 'retry', 503),
]


@pytest.mark.parametrize('row,fault,cls,status', CASES, ids=[f'{c[0]}#{i}' for i, c in enumerate(CASES)])
def test_every_row_of_the_fault_table(row, fault, cls, status):
    from routers.brain_v2 import _refused
    got = refusal(fault)
    assert got.code == cls, (row, got.code)
    assert _refused(got).status_code == status, row


def test_the_cases_reach_every_row_of_the_table_and_the_default_is_unknown_not_final():
    """A row nobody tests cannot stay in the table, and the default is the safe one: no row means sent again."""
    reached = set()
    for _row, fault, _cls, _status in CASES:
        code, hint = str(getattr(fault, 'code', '') or ''), str(getattr(fault, 'hint', '') or '')
        first = next((i for i, (_w, match, _c) in enumerate(FAULTS) if match(code, hint, fault)), None)
        reached.add(first)
    assert reached == set(range(len(FAULTS))) | {None}, sorted(x for x in reached if x is not None)
    assert UNKNOWN == 'retry'
    assert fault_class(api_error('QQ123', 'never seen')) == 'retry'
    # only these classes are final, and each is named by an explicit row
    finals = {cls for _w, _m, cls in FAULTS} - {'retry', 'busy'}
    # B5-P3B-2 (CONTRACT 18.40, 18.49 O4): usage_unavailable is final too, by its explicit row
    assert finals == {'one_answer', 'conflict', 'not_found', 'state', 'invalid', 'auth', 'usage_unavailable', 'model_not_allowed',
                      'not_kept'}


def test_an_unnamed_class_is_answered_as_unknown_by_the_route():
    from routers.brain_v2 import ANSWERS, _refused
    assert _refused(RecordRefused('a class nobody named')).status_code == 503
    assert ANSWERS['retry'] == (503, 'try_again')


# ------------------------------------------------------------------ the route, over a data API that fails

class DataApi:
    """The data API stand-in: `kalmex_request_*` run on a MemoryRecord. `fail(exc, stored)` makes the next call raise
    `exc`, before the database stored anything (`stored=False`) or after it did (`stored=True`, the reply lost)."""

    def __init__(self, memory: MemoryRecord):
        self.memory, self.faults = memory, []

    def fail(self, exc, stored: bool):
        self.faults.append((exc, stored))

    def rpc(self, fn, params):
        api = self
        if fn == 'kalmex_model_choice_inputs':
            # the model setting's one read, before the trip: the faults of this table are the
            # record's, planted for the trip and the writes after it
            return SimpleNamespace(execute=lambda: SimpleNamespace(data=api.memory.model_choice_inputs(
                params['p_kind'], params['p_chat'], params['p_models'])))

        class Call:
            def execute(self):
                fault = api.faults.pop(0) if api.faults else None
                if fault and not fault[1]:
                    raise fault[0]
                data = api.run(fn, params)
                if fault:
                    raise fault[0]
                return SimpleNamespace(data=data)
        return Call()

    def run(self, fn, p):
        m = self.memory
        if fn == 'kalmex_request_begin':
            return m.begin(p['p_request'], p['p_message'], p['p_origin'], p['p_origin_ref'])
        if fn == 'kalmex_front_begin':
            return m.front_begin(p['p_request'], p['p_message'], p['p_origin'], p['p_origin_ref'], call=p['p_call'],
                                 holder=p['p_holder'], person=p.get('p_person'))
        if fn == 'kalmex_front_release':
            return m.front_release(p['p_request'], p['p_holder'])
        if fn == 'kalmex_request_live':
            return m.live(p['p_request'], p['p_part'], p['p_text'], p['p_by'], lease=p.get('p_lease'),
                          attempt=p.get('p_attempt'))
        if fn == 'kalmex_request_outcome_v4':
            assert p['p_lease'] == 'lease'
            return m.outcome(p['p_request'], p['p_outcome'])
        if fn == 'kalmex_request_fail':
            return m.fail(p['p_request'], p['p_failure'], lease=p.get('p_lease'))
        raise AssertionError(fn)


# B5 (P3a) runs the send route on the conversation role: the one begin trip (kalmex_front_begin) takes the
# writer lease and the route sends a trip whose answer was lost once more with the same holder (attack 103); a
# writer is alive while its lease serves (30 s, beaten every 5 s) instead of B3's save windows (P3A-DESIGN 3, 5).
@pytest.fixture
def route(monkeypatch):
    from routers import brain_v2
    started = []

    def fake_writer(writer):
        started.append(writer.rid)                # it dies at once without a beat (row 14 builds on that)
    monkeypatch.setattr(brain_v2, 'get_supabase', lambda: None)
    monkeypatch.setattr(brain_v2, '_person', lambda: 'person-memory')
    monkeypatch.setattr(brain_v2, '_start', fake_writer)
    from services.mind import talk
    talk._SENT.clear()
    clock = Clock()
    memory = MemoryRecord(conversation_id='c-fix4', clock=clock)
    api = DataApi(memory)
    monkeypatch.setattr(brain_v2, '_record', lambda user, cid: DbRecord(api, 'ws-memory', 'c-fix4'))
    return SimpleNamespace(brain_v2=brain_v2, started=started, clock=clock, memory=memory, api=api)


async def _post(r, value):
    try:
        out = await r.brain_v2.send(uuid.uuid4(), value, user='ws-memory')
        import json
        return out.status_code, json.loads(out.body)
    except HTTPException as exc:
        return exc.status_code, exc.detail


def _resend_until_202(r, value, gaps=(1.0, 2.0, 4.0, 5.0, 5.0)):
    """The outbox's resends (back-off 1, 2, 4, 5, 5 s) until the route answers 202: every answer on the way."""
    async def run():
        answers = []
        for gap in gaps:
            r.clock.now += gap
            answers.append(await _post(r, value))
            await asyncio.sleep(0.03)
            if answers[-1][0] == 202:
                break
        return answers
    return asyncio.run(run())


def _first(r, value):
    async def run():
        got = await _post(r, value)
        await asyncio.sleep(0.03)
        return got
    return asyncio.run(run())


def test_row_success(route):
    value = route.brain_v2.NewRequest(id=uuid.uuid4(), message='What is two plus two?')
    status, body = _first(route, value)
    assert status == 202 and body['writer'] == 'started' and body['replay'] is False
    assert route.started == [str(value.id)]
    assert route.memory.request(str(value.id))['state'] == 'received'


@pytest.mark.parametrize('row,fault,stored', [
    ('2 network drop before send', httpx.ConnectError('refused'), False),
    ('3 network drop after send', httpx.RemoteProtocolError('server disconnected'), True),
    ('4 read timeout, stored', httpx.ReadTimeout('read timed out'), True),
    ('4 read timeout, not stored', httpx.ReadTimeout('read timed out'), False),
    ('5 gateway 502 after the commit', gateway(502), True),
    ('5 gateway 503 after the commit', gateway(503), True),
    ('5 gateway 504 after the commit', gateway(504), True),
    ('5 gateway 520 after the commit', gateway(520), True),
    ('5 gateway 599 before the database', gateway(599), False),
    ('6b gateway 429 before the database', gateway(429), False),
    ('7 transient 57014 at the commit', api_error('57014', 'statement timeout'), False),
    ('7 transient 40P01', api_error('40P01', 'deadlock detected'), False),
    ('11 unknown XX000 after the commit', api_error('XX000', 'internal error'), True),
    ('11 unknown code before', api_error('ZZ999', 'never seen'), False),
    ('11 unknown Python error before', ValueError('a bug'), False),
])
def test_an_unknown_outcome_is_503_and_the_resend_gives_the_stored_or_new_message_exactly_one_writer(
        route, row, fault, stored):
    """Rows 2 to 5, 6b, 7 and 11: the route answers 503 (try again), never a final 4xx, and the outbox's resends with
    the same id end in exactly one writer, whether the first call was stored or not (the check's Y3: a gateway page
    after the commit was a final 422 with nothing on the screen)."""
    value = route.brain_v2.NewRequest(id=uuid.uuid4(), message='Find the solar tenders')
    rid = str(value.id)
    route.api.fail(fault, stored)
    route.api.fail(fault, stored)          # the route's own second trip (same holder) meets the same fault
    first = _first(route, value)
    assert first == (503, 'try_again'), (row, first)
    assert (route.memory.request(rid) is not None) is stored, row
    assert route.started == [], row
    answers = _resend_until_202(route, value)
    assert answers[-1][0] == 202 and answers[-1][1]['writer'] == 'started', (row, answers)
    assert all(a == (503, 'try_again') for a in answers[:-1]), (row, answers)
    assert route.started == [rid], (row, route.started)
    assert route.memory.request(rid)['state'] == 'received'
    assert sum(1 for e in route.memory.log if e['type'] == 'request.received') == 1


@pytest.mark.parametrize('row,fault,status', [
    ('8 final P0001', api_error('P0001', 'unknown chat access kind'), 422),
    ('8 final 22023', api_error('22023', 'A form or a retry names the request it belongs to'), 422),
    ('8 final 23505', api_error('23505', 'Message identity conflict'), 409),
    ('8 final 42501', api_error('42501', 'Conversation unavailable'), 404),
    ('9 auth PGRST301', api_error('PGRST301', 'JWT expired'), 401),
    ('9 auth gateway 401', gateway(401), 401),
    ('6 busy', api_error('53400', 'busy', 'busy'), 429),
])
def test_a_known_final_refusal_stores_nothing_and_starts_nothing(route, row, fault, status):
    """Rows 6, 8 and 9: the database refused (its transaction rolled back) or the token was refused before any write:
    nothing stored, no writer; the outbox shows the message failed with Retry (busy: it waits, not counted)."""
    value = route.brain_v2.NewRequest(id=uuid.uuid4(), message='Find the solar tenders')
    route.api.fail(fault, False)
    got = _first(route, value)
    assert got[0] == status, (row, got)
    assert route.memory.request(str(value.id)) is None and route.started == []


def test_row_validation_a_wrong_message_never_reaches_the_record():
    """Row 10: the route's own checks (422 before any call)."""
    from pydantic import ValidationError
    from routers.brain_v2 import NewRequest
    for bad in ({'id': str(uuid.uuid4()), 'message': ''}, {'id': str(uuid.uuid4()), 'message': 'x' * 32001},
                {'id': 'not-an-id', 'message': 'Hello'}, {'id': str(uuid.uuid4()), 'message': 'Hi', 'origin': 'robot'}):
        with pytest.raises(ValidationError):
            NewRequest(**bad)


def test_row_writer_died_after_its_202_a_nudge_takes_the_request_over_once(route):
    """Row 14: the writer started by the 202 died without a beat. A nudge while its lease still serves is told
    `alive`; once the lease ran out (30 s) the replay takes the request over and the route starts one new writer, and
    says so; a nudge right after is told the new writer is alive."""
    value = route.brain_v2.NewRequest(id=uuid.uuid4(), message='Find the solar tenders')
    rid = str(value.id)
    assert _first(route, value)[0] == 202
    route.clock.now += 15.0
    assert _first(route, value)[1]['writer'] == 'alive'
    route.clock.now += 16.0
    status, body = _first(route, value)
    assert status == 202 and body['replay'] is True and body['writer'] == 'started'
    assert route.started == [rid, rid]
    route.clock.now += 1.0
    assert _first(route, value)[1]['writer'] == 'alive'


def test_row_writer_alive_a_nudge_starts_nothing(route):
    """Row 15: a writer that beats its lease (every 5 s) is alive; a nudge is told so and starts nothing."""
    value = route.brain_v2.NewRequest(id=uuid.uuid4(), message='Think long about this')
    rid = str(value.id)
    assert _first(route, value)[0] == 202
    for _ in range(8):
        route.clock.now += 5.0
        route.memory.beat(rid, route.memory.leases[rid]['token'])        # the writer's beat
        status, body = _first(route, value)
        assert status == 202 and body['writer'] == 'alive', body
    assert route.started == [rid]


def test_a_nudge_of_a_request_that_already_ended_is_202_with_no_writer(route):
    value = route.brain_v2.NewRequest(id=uuid.uuid4(), message='What is two plus two?')
    rid = str(value.id)
    _first(route, value)
    route.memory.outcome(rid, {'outcome': 'answer', 'answer': {'text': 'Four.'}},
                         lease=route.memory.leases[rid]['token'])
    status, body = _first(route, value)
    assert status == 202 and body['writer'] is None and route.started == [rid]


# ------------------------------------------------------------------ the writer's own calls (rows 18 to 20)

def test_row_writer_calls_a_failed_save_is_skipped_and_the_next_one_saves():
    clock = Clock()
    memory = MemoryRecord(conversation_id='c-save', clock=clock)
    api = DataApi(memory)
    record = DbRecord(api, 'ws-memory', 'c-save')
    rid = str(uuid.uuid4())
    memory.begin(rid, 'Describe the harbour')
    live = stream.live_start(rid, 'c-save')
    try:
        live.add('The harbour is quiet.')
        saver = stream.Saver(record, live)
        api.fail(gateway(504), False)
        asyncio.run(saver.save(force=True))                 # row 18: skipped, nothing raised to the writer
        assert memory.request(rid)['live_text'] is None
        asyncio.run(saver.save(force=True))
        assert memory.request(rid)['live_text'] == 'The harbour is quiet.'
    finally:
        stream.live_end(rid)


def test_row_writer_calls_an_outcome_whose_reply_was_lost_keeps_its_stored_answer():
    """Row 19: the commit landed and its reply was lost (unknown outcome); the runtime then fails the request: the
    fail is refused as `state` (final) and the one stored answer stands. Row 20: a second answer is `one_answer`."""
    clock = Clock()
    memory = MemoryRecord(conversation_id='c-commit', clock=clock)
    api = DataApi(memory)
    record = DbRecord(api, 'ws-memory', 'c-commit')
    rid = str(uuid.uuid4())
    memory.begin(rid, 'What is two plus two?')
    api.fail(gateway(502), True)
    with pytest.raises(RecordRefused) as lost:
        record.outcome(rid, {'outcome': 'answer', 'answer': {'text': 'Four.'}}, lease='lease')
    assert lost.value.code == 'retry'
    assert memory.request(rid)['state'] == 'answered'
    with pytest.raises(RecordRefused) as refused:
        record.fail(rid, {'code': 'failed'})
    assert refused.value.code == 'state'
    with pytest.raises(RecordRefused) as second:
        record.outcome(rid, {'outcome': 'answer', 'answer': {'text': 'Five.'}}, lease='lease')
    assert second.value.code == 'one_answer'
    assert memory.answers[rid]['text'] == 'Four.' and len(memory.answers) == 1


def test_row_writer_calls_neither_the_outcome_nor_the_fail_landed_the_nudge_takes_the_request_over():
    """Row 19, the other side: neither write reached the database; the request is received with no writer, and the
    screen's nudge (row 14) takes it over once no save came for 12 s."""
    clock = Clock()
    memory = MemoryRecord(conversation_id='c-neither', clock=clock)
    api = DataApi(memory)
    record = DbRecord(api, 'ws-memory', 'c-neither')
    rid = str(uuid.uuid4())
    memory.begin(rid, 'What is two plus two?')
    api.fail(gateway(503), False)
    api.fail(httpx.ConnectError('refused'), False)
    with pytest.raises(RecordRefused):
        record.outcome(rid, {'outcome': 'answer', 'answer': {'text': 'Four.'}}, lease='lease')
    with pytest.raises(RecordRefused):
        record.fail(rid, {'code': 'failed'})
    assert memory.request(rid)['state'] == 'received'
    clock.now += 13.0
    assert record.begin(rid, 'What is two plus two?')['writer'] == 'yours'


# ------------------------------------------------------------------ fix round 5

def test_a_request_with_a_current_lease_starts_only_one_writer(route):
    value = route.brain_v2.NewRequest(id=uuid.uuid4(), message='Think long about this')
    async def send_twice():
        first = await _post(route, value)
        route.clock.now += 15.0
        return first, await _post(route, value)
    first, nudge = asyncio.run(send_twice())
    assert first[0] == 202 and first[1]['writer'] == 'started'
    assert nudge[0] == 202 and nudge[1]['replay'] and nudge[1]['writer'] == 'alive'
    assert route.started == [str(value.id)]


def test_a_fault_no_row_names_is_logged_by_its_type_and_code_only(caplog):
    """A fault the table does not name is sent again (retry) and logged, so a missing migration or a bug is seen in
    the log and does not pass for an outage. The line names the fault's type and code, never its message or an id."""
    import logging
    secret_words = 'my private message about a6f0c1d2-0000-4000-8000-000000000001'
    with caplog.at_level(logging.WARNING, logger='services.brain.record'):
        assert refusal(api_error('PGRST202', secret_words)).code == 'retry'
        assert refusal(KeyError(secret_words)).code == 'retry'
        assert refusal(api_error('08006', secret_words)).code == 'retry'          # named by a row: no line
        assert refusal(api_error('42501', secret_words)).code == 'not_found'      # named, final: no line
    lines = [r.getMessage() for r in caplog.records if r.name == 'services.brain.record']
    assert lines == ['record fault named by no row, answered as retry: type=APIError code=PGRST202',
                     'record fault named by no row, answered as retry: type=KeyError code=-'], lines
    assert all('private' not in line and 'a6f0c1d2' not in line for line in lines)
