"""S18 - B5, piece P3a (the role core): one test per table of docs/evidence/b5/P3A-DESIGN.md, walking every cell.

Fakes only: the record in memory (MemoryRecord, the database's rules), the provider at HTTP level (tests/b5_fakes.py
FrontFake, which enforces the provider's rules), the ledger as a recording fake (tests/b5_support.Ledger). No
network, no paid call. The database side of the same tables is db/tests/test_b5_p3a_db.py.
"""
from __future__ import annotations

import json
import uuid
import pytest

from services.brain.record import RecordRefused

from tests.memory_record import MemoryRecord
from tests.b5_fakes import outcome, text, tool
from tests.b5_support import SAY, Ledger


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def trip(rec, rid, *, call=True, holder='h1', ledger=None, message='Hello', origin='person', origin_ref=None,
         usd=0.02, person=None):
    """The trip as the route makes it: the server role, for the signed-in person (the chat's author)."""
    c = {'call_id': str(uuid.uuid4()), 'usd': usd, 'model': 'claude-sonnet-5-5'} if call else None
    return rec.front_begin(rid, message, origin, origin_ref, call=c, holder=holder, ledger=ledger,
                           person=person or rec.author_id), c


# ------------------------------------------------------------------ table 3.1: the one begin trip

@pytest.mark.parametrize('cell', ['new', 'same_holder_again', 'other_holder_while_alive', 'after_lapse',
                                  'released_holder', 'month_refusal', 'reserve_fails', 'busy', 'cap', 'form_once',
                                  'stale_with_lease', 'stale_without_lease'])
def test_p3a_trip_table(cell):
    """Every cell of the trip's table (P3A-DESIGN 3, 3.1): the begin, the lease and the reservation are one step, all or
    nothing; a replay by the same holder gets the same lease; another holder while the lease serves starts nothing; a
    holder that was released never serves; a month refusal keeps the begin and the lease; a reservation that fails
    leaves nothing written; busy at four received; the amount is capped; a form is answered once; the stale rule asks
    the lease."""
    clock = Clock()
    rec = MemoryRecord(conversation_id='c-trip', author_id='p1', clock=clock)
    ledger = Ledger(refuse=cell == 'month_refusal', plant={'method': 'reserve', 'mode': 'fails'}
                    if cell == 'reserve_fails' else None)
    rid = str(uuid.uuid4())
    if cell == 'reserve_fails':
        with pytest.raises(RecordRefused) as exc:
            trip(rec, rid, ledger=ledger)
        assert exc.value.code == 'retry' and rid not in rec.requests and rid not in rec.leases
        got, call = trip(rec, rid, ledger=ledger)                  # the route sends the same trip once more
        assert got['writer'] == 'yours' and got['reserved'] is True and len(ledger.rows) == 1
        return
    if cell == 'busy':
        for _ in range(4):
            trip(rec, str(uuid.uuid4()), ledger=ledger)
        with pytest.raises(RecordRefused) as exc:
            trip(rec, rid, ledger=ledger)
        assert exc.value.code == 'busy' and rid not in rec.requests and len(ledger.rows) == 4
        return
    if cell == 'form_once':
        ask = str(uuid.uuid4())
        rec.begin(ask, 'Stop it')
        not_ask = str(uuid.uuid4())
        rec.begin(not_ask, 'Hello')
        rec.outcome(not_ask, {'outcome': 'answer', 'answer': {'text': 'Hi.'}})
        for ref in (ask, not_ask):                     # no ask answer yet, or an answer that is no ask: no form
            with pytest.raises(RecordRefused) as exc:
                trip(rec, str(uuid.uuid4()), call=False, origin='form', origin_ref=ref, message='Stop Solar')
            assert exc.value.hint == 'not_a_form'
        rec.outcome(ask, {'outcome': 'ask', 'answer': {'text': 'Stop it?', 'form': {'form_id': ask, 'fields': []}}})
        first = str(uuid.uuid4())
        trip(rec, first, call=False, origin='form', origin_ref=ask, message='Stop Solar')
        with pytest.raises(RecordRefused) as exc:
            trip(rec, rid, call=False, origin='form', origin_ref=ask, message='Stop Solar')
        assert exc.value.code == 'one_answer'
        again, _ = trip(rec, first, call=False, origin='form', origin_ref=ask, message='Stop Solar')
        assert again['request_id'] == first and again['replay'] is True
        return
    got, call = trip(rec, rid, ledger=ledger, usd=1000.0 if cell == 'cap' else 0.02)
    lease = got['lease']
    if cell == 'new':
        assert (got['writer'], got['generation'], got['reserved']) == ('yours', 1, True) and lease
        row = ledger.rows[call['call_id']]
        assert row['tag'] == f'turn:{rid}' and row['feature'] == 'conversation' and row['status'] == 'reserved'
        assert (got['unfinished'], got['received']) == (0, 0)
    elif cell == 'same_holder_again':
        again = rec.front_begin(rid, 'Hello', 'person', None, call=call, holder='h1', ledger=ledger, person='p1')
        assert (again['writer'], again['lease'], again['generation']) == ('yours', lease, 1) and len(ledger.rows) == 1
    elif cell == 'other_holder_while_alive':
        other, _ = trip(rec, rid, holder='h2', ledger=ledger)
        assert (other['writer'], other['lease'], other['reserved']) == ('alive', None, None) and len(ledger.rows) == 1
    elif cell == 'after_lapse':
        rec.lapse('request', rid)
        other, _ = trip(rec, rid, holder='h2', ledger=ledger)
        assert (other['writer'], other['generation']) == ('yours', 2) and other['lease'] != lease
        assert len(ledger.rows) == 2
    elif cell == 'released_holder':
        rid2 = str(uuid.uuid4())
        rec.front_release(rid2, 'late-holder')
        late, _ = trip(rec, rid2, holder='late-holder', ledger=ledger)
        assert late['writer'] == 'released' and late['lease'] is None and late['reserved'] is None
    elif cell == 'month_refusal':
        assert (got['writer'], got['reserved'], got['refusal']) == ('yours', False, 'month_budget')
        assert rec.requests[rid]['state'] == 'received' and lease
    elif cell == 'cap':
        # the ceiling, and the trip says what its row holds: the role tops up from that, never from what it asked
        assert ledger.rows[call['call_id']]['reserved'] == 5.0 and got['reserved_usd'] == 5.0
    elif cell == 'stale_with_lease':
        clock.t += 25
        rec.beat(rid, lease)
        clock.t += 25                                            # 50 s silent, but the lease serves (beaten)
        trip(rec, str(uuid.uuid4()), ledger=ledger)
        assert rec.requests[rid]['state'] == 'received'
    elif cell == 'stale_without_lease':
        clock.t += 46                                            # lapsed (30 s) and nothing saved for 46 s
        trip(rec, str(uuid.uuid4()), ledger=ledger)
        assert rec.requests[rid]['state'] == 'failed'
        assert rec.requests[rid]['failure']['code'] == 'writer_gone'


# ------------------------------------------------------------------ table 5: the writer lease

@pytest.mark.parametrize('call', ['live', 'outcome', 'fail'])
@pytest.mark.parametrize('lease_state', ['alive', 'lapsed_free', 'taken_by_other', 'no_row'])
@pytest.mark.parametrize('token', ['current', 'old', 'none'])
def test_p3a_lease_table(call, lease_state, token):
    """Every cell of the lease table (P3A-DESIGN 5, fix round 1): a leased call on a received request with a front
    lease row is allowed with the current token (a lapsed lease nobody took is re-taken), refused 55000 (state, hint
    lease) with an old one and nothing changes; with no front lease row every token is refused. A call with no token is
    B3's old signature: B3's answer, whatever lease exists (K1)."""
    clock = Clock()
    rec = MemoryRecord(conversation_id='c-lease', author_id='p1', clock=clock)
    rid = str(uuid.uuid4())
    if lease_state == 'no_row':
        rec.begin(rid, 'Hello')
        current = old = str(uuid.uuid4())                       # a token that names no lease
    else:
        got, _ = trip(rec, rid, call=False, holder='a')
        current = old = got['lease']
        if lease_state == 'lapsed_free':
            clock.t += 31
        if lease_state == 'taken_by_other':
            rec.lapse('request', rid)
            current = trip(rec, rid, call=False, holder='b')[0]['lease']
    given = {'current': current, 'old': old if lease_state == 'taken_by_other' else str(uuid.uuid4()),
             'none': None}[token]
    allowed = token == 'none' or (lease_state != 'no_row' and token == 'current')
    before = json.dumps(rec.requests[rid], sort_keys=True, default=str)

    def do():
        if call == 'live':
            return rec.live(rid, 'answer', 'Words.', 'conversation', lease=given,
                            attempt=1 if given is not None else None)
        if call == 'outcome':
            return rec.outcome(rid, {'outcome': 'answer', 'answer': {'text': 'Words.'}}, lease=given)
        return rec.fail(rid, {'code': 'front_timeout'}, lease=given)
    if allowed:
        do()
        if lease_state == 'lapsed_free' and token == 'current':
            assert rec.leases[rid]['until'] > clock.t
    else:
        with pytest.raises(RecordRefused) as exc:
            do()
        assert exc.value.code == 'state' and exc.value.hint == 'lease'
        assert json.dumps(rec.requests[rid], sort_keys=True, default=str) == before


def test_p3a_old_signatures_answer_as_b3_beside_the_role():
    """P3A-DESIGN 5 (fix round 1, K1; attack P19 changed): B3's own functions keep B3's answers on a request the role
    holds (they ask no lease, as on core-dev); the role's leased commit then finds the request answered (one answer)
    and stores nothing. Nothing of the role's rules reaches the old calls: no fourth-item refusal there either."""
    rec = MemoryRecord(conversation_id='c-ans', author_id='p1')
    rid = str(uuid.uuid4())
    lease = trip(rec, rid, call=False)[0]['lease']
    rec.answer(rid, {'kind': 'answer', 'text': 'Words.', 'written_by': 'conversation'})
    assert rec.answers[rid]['text'] == 'Words.'
    with pytest.raises(RecordRefused) as exc:
        rec.outcome(rid, {'outcome': 'answer', 'answer': {'text': 'Other words.'}}, lease=lease)
    assert exc.value.code == 'one_answer' and rec.answers[rid]['text'] == 'Words.'
    for i in range(5):                          # the legacy writer's delegates: B3 has no three-item limit
        q = str(uuid.uuid4())
        rec.begin(q, f'Long task {i}')
        assert rec.outcome(q, {'outcome': 'delegate', 'ack': 'On it.', 'work': {
            'kind': 'long', 'executor': 'inline', 'title': f'Long task {i}'}})['state'] == 'working'


def test_p3a_routing_add_only_adds():
    rec = MemoryRecord(conversation_id='c-route', author_id='p1')
    rid = str(uuid.uuid4())
    lease = trip(rec, rid, call=False)[0]['lease']
    rec.outcome(rid, {'outcome': 'answer', 'answer': {'text': 'Hi.'}, 'routing': {'reason': 'conversation_fixed'}},
                lease=lease)
    with pytest.raises(RecordRefused):
        rec.routing_add(rid, {'reason': 'fallback'})
    rec.routing_add(rid, {'measured': True})
    assert rec.request(rid)['routing'] == {'reason': 'conversation_fixed', 'measured': True}


# ------------------------------------------------------------------ table 6: release and hold, through the role

def _say_first(name, say, **fields):
    """An act block with `say` BEFORE its flat fields (the order is a request to the model, not a rule)."""
    args = {'say': say, **fields}
    return tool(name, args, raw=json.dumps(args))


HOLD = {
    'cannot': lambda c: [_say_first('cannot', 'Kalmex cannot make pictures yet.', ability_key='make_picture')],
    'ask': lambda c: [_say_first('ask', 'Who is it for exactly?', title='Who?', fields=[
        {'key': 'recipient', 'label': 'Recipient', 'kind': 'person', 'required': True}])],
    'control': lambda c: [_say_first('control', 'Stopping it now.', action='stop', target=1, text='')],
    'answer': lambda c: [outcome('answer', say=SAY)],
    'delegate': lambda c: [outcome('delegate', basis='knowledge', say='I will look into it now.', delegate={
        'mode': 'think', 'title': 'Look into it', 'brief': 'look', 'acts': []})],
}


# ------------------------------------------------------------------ table 7: forms and taps

STOP0 = lambda c: [outcome('control', basis='board', say='Stopping it now.', control={'action': 'stop', 'target': 1,
                                                                                      'text': ''})]


# ------------------------------------------------------------------ table 9: money, the bound and the top-up


# ------------------------------------------------------------------ table 10: deadlines


# ------------------------------------------------------------------ table 11: routing on every outcome

ROUTES = {
    'one valid call': (lambda c: [outcome('answer', say=SAY)], 'conversation_fixed', None, 0),
    'broken then valid': (lambda c: [text('cut off', cut=4, then='refusal')] if c['n'] == 1 else
                          [outcome('answer', say=SAY)], 'conversation_fixed', None, 1),
    'broken twice': (lambda c: [text('cut off', cut=4, then='refusal')], 'stepped_up_unsure', None, 1),
    # S18 - WORK-HANDOFF-S3: an answer cut by its length bound is too long for the chat: work at once, no retry
    'too long': (lambda c: [text('cut off', cut=4, then='max_tokens')], 'too_long', None, 0),
    # S10 - MODEL-SELECTOR-M5: a pause hands over (no retry used: the request's one retry is for a broken output)
    'fallback': (lambda c: 529 if c['model'] == 'claude-sonnet-5-5' else [outcome('answer', say=SAY)], 'fallback',
                 'claude-sonnet-5-5@low', 0),
    'rule': (lambda c: [outcome('delegate', basis='knowledge', say='I will send it.', delegate={
        'mode': 'quick', 'title': 'Clear the note', 'brief': 'delete', 'acts': ['delete_email']})], 'stepped_up_rule',
             None, 0),
}
