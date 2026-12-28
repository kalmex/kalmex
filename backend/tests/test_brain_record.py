"""B3, the request record and its stream without a database (backend/tests/memory_record.MemoryRecord, stream.follow).

MemoryRecord keeps the database's rules (db/tests/test_request_record.py proves them on the real database): one answer
per request, the legal states, the title rule, gapless events and at most one streamed answer per request. The stream
is followed here from every seq and cut mid-answer and mid-work: every event arrives once and every character once.
"""
from __future__ import annotations

import asyncio
import threading
import uuid

import pytest

from services.brain import events as ev
from services.brain import stream
from services.brain.record import RecordRefused, title_of, valid_title
from tests.memory_record import MemoryRecord


def _rid() -> str:
    return str(uuid.uuid4())


def answered(record: MemoryRecord, text: str = 'Four.') -> str:
    rid = _rid()
    record.begin(rid, 'What is two plus two?')
    record.outcome(rid, {'outcome': 'answer', 'answer': {'text': text}})
    return rid


def delegated(record: MemoryRecord, title: str = 'Solar tenders in Israel') -> tuple[str, str]:
    rid = _rid()
    record.begin(rid, 'Find the solar tenders and write me a report')
    out = record.outcome(rid, {'outcome': 'delegate', 'ack': 'I am on it.', 'work': {'title': title}})
    return rid, out['work_item_id']


# ------------------------------------------------------------------ the rules

def test_one_answer_per_request_even_under_racing_writers():
    record = MemoryRecord()
    rid, wid = delegated(record)
    record.work_update(wid, {'state': 'running'})
    results, barrier = [], threading.Barrier(8)

    def write(n):
        barrier.wait()
        try:
            results.append(record.work_answer(wid, {'kind': 'result', 'text': f'Answer {n}'}))
        except RecordRefused as exc:
            results.append(exc.code)
    threads = [threading.Thread(target=write, args=(n,)) for n in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sum(isinstance(r, dict) for r in results) == 1
    assert results.count('one_answer') == 7
    assert [e['type'] for e in record.log].count('answer.committed') == 1
    assert record.turns[rid]['reply'].startswith('I am on it.\n\nAnswer ')


def test_the_same_answer_again_is_a_replay_and_another_is_refused():
    record = MemoryRecord()
    rid = answered(record)
    assert record.answer(rid, {'kind': 'answer', 'text': 'Four.'})['replay'] is True
    with pytest.raises(RecordRefused) as exc:
        record.answer(rid, {'kind': 'answer', 'text': 'Five.'})
    assert exc.value.code == 'one_answer'


def test_a_replayed_send_is_the_same_request_and_another_message_under_its_id_is_refused():
    record = MemoryRecord()
    rid = _rid()
    first = record.begin(rid, 'Hello')
    again = record.begin(rid, 'Hello')
    assert again['replay'] and again['seq'] == first['seq']
    with pytest.raises(RecordRefused) as exc:
        record.begin(rid, 'Something else')
    assert exc.value.code == 'conflict'
    assert [e['type'] for e in record.log] == ['request.received']


def test_illegal_states_and_the_done_without_answer_are_refused():
    record = MemoryRecord()
    rid, wid = delegated(record)
    with pytest.raises(RecordRefused):
        record.work_update(wid, {'state': 'done'})                       # done only with the answer
    with pytest.raises(RecordRefused):
        record.answer(rid, {'kind': 'answer', 'text': 'x'})                  # a conversation answer after the ack
    with pytest.raises(RecordRefused):
        record.answer(rid, {'kind': 'result', 'text': 'x', 'written_by': 'work', 'work_item_id': wid})  # queued
    record.work_update(wid, {'state': 'running'})
    with pytest.raises(RecordRefused):
        record.work_update(wid, {'state': 'queued'})
    record.work_update(wid, {'state': 'stopped'})
    assert record.requests[rid]['state'] == 'stopped'
    with pytest.raises(RecordRefused):
        record.work_update(wid, {'state': 'running'})
    rid2 = answered(record)
    with pytest.raises(RecordRefused):
        record.fail(rid2, {'code': 'x'})


def test_a_four_request_chat_is_busy():
    record = MemoryRecord()
    for n in range(4):
        record.begin(_rid(), f'message {n}')
    with pytest.raises(RecordRefused) as exc:
        record.begin(_rid(), 'one more')
    assert exc.value.code == 'busy'


def test_the_title_rule():
    long = 'Please research every solar and storage tender published in Israel during the last quarter of 2026 and more'
    title = title_of(long)
    assert valid_title(title) and len(title) <= 80 and long.startswith(title) and long[len(title)] == ' '
    assert title_of('hi') == 'Background work'
    assert title_of('line one\nline two') == 'line one line two'
    record = MemoryRecord()
    rid = _rid()
    record.begin(rid, 'x')
    for bad in ('ab', 'x' * 81, 'one\ntwo', ' padded '):
        with pytest.raises(RecordRefused):
            record.outcome(rid, {'outcome': 'delegate', 'ack': 'ok', 'work': {'title': bad}})


def test_a_receipt_never_holds_answer_text_and_reads_are_not_streamed():
    record = MemoryRecord()
    rid = answered(record)
    with pytest.raises(RecordRefused):
        record.receipt(rid, 'k1', {'kind': 'background', 'status': 'done', 'detail': {'answer': 'x'}})
    record.receipt(rid, 'k2', {'kind': 'read', 'status': 'done', 'detail': {}})
    record.receipt(rid, 'k3', {'kind': 'draft', 'status': 'done', 'detail': {'outcome': 'done'}})
    assert [e['data']['kind'] for e in record.log if e['type'] == 'receipt.recorded'] == ['draft']


@pytest.mark.parametrize(('kind', 'expected'), [('send', 'unknown'), ('draft', 'done')])
def test_replay_of_old_done_receipts_uses_the_receipt_truth_reader(kind, expected):
    event = ev.envelope(1, 'receipt.recorded', 'q1', {'kind': kind, 'receipt_id': 'r1', 'told': {'state': 'done'}})
    (frame,) = stream._filled(None, [event])
    assert frame['data']['told']['state'] == frame['data']['told']['outcome'] == expected
    assert event['data']['told'] == {'state': 'done'}


def test_the_handle_job_holds_only_the_work_items_id():
    record = MemoryRecord()
    _, wid = delegated(record)
    (job,) = record.jobs.values()
    assert job['context'] == {'work_item_id': wid} and job['request'] == 'work item'


def test_an_output_shows_under_its_answer():
    record = MemoryRecord()
    rid, wid = delegated(record)
    record.work_update(wid, {'state': 'running'})
    record.output_add(rid, {'kind': 'document', 'title': 'Solar tenders, Q4 2026', 'result_id': 'r1', 'work_item_id': wid})
    record.work_answer(wid, {'kind': 'result', 'text': 'The report is ready.'})
    (committed,) = [e for e in record.log if e['type'] == 'answer.committed']
    assert committed['data']['outputs'] == [{'id': committed['data']['outputs'][0]['id'], 'kind': 'document',
                                             'title': 'Solar tenders, Q4 2026', 'result_id': 'r1'}]


def test_events_are_typed_and_nothing_else_builds_one():
    with pytest.raises(ValueError):
        ev.envelope(1, 'answer.shown', None, {})
    with pytest.raises(ValueError):
        ev.text_frame('r', 'thinking', 0, 'x')
    assert ev.inline_text('x' * 20000) is None and ev.inline_text('short') == 'short'
    record = MemoryRecord()
    with pytest.raises(RecordRefused):
        record.event(None, 'answer.committed', {'text': 'forged'})


# ------------------------------------------------------------------ the stream: resume from every seq

def _frames(record, cid, after, window=0.3):
    async def run():
        out = []
        async for f in stream.follow(record, cid, after, window=window, poll_active=0.01, poll_idle=0.01):
            out.append(f)
        return out
    return asyncio.run(run())


def _story(record):
    a = answered(record, 'Four.')
    rid, wid = delegated(record)
    record.work_update(wid, {'state': 'running', 'steps': [{'n': 1, 'title': 'Search the sites'}]})
    record.work_update(wid, {'step': {'n': 1, 'state': 'running'}, 'spent_usd': 0.2})
    record.output_add(rid, {'kind': 'document', 'title': 'Tenders', 'result_id': 'r1', 'work_item_id': wid})
    record.receipt(rid, 'k-draft', {'kind': 'draft', 'status': 'done', 'action': 'Drafted an email',
                                    'detail': {'outcome': 'done'}})
    record.event(rid, 'approval.opened', {'approval_id': 'ap1', 'kind': 'email.send', 'title': 'Send it?'})
    record.event(rid, 'approval.decided', {'approval_id': 'ap1', 'state': 'approved'})
    record.work_steer(wid, 'only Israel')
    record.work_answer(wid, {'kind': 'result', 'text': 'Three tenders found.'})
    ask = _rid()
    record.begin(ask, 'Draft an email to the supplier')
    record.outcome(ask, {'outcome': 'ask', 'answer': {'text': 'To whom?', 'form': {'fields': [{'key': 'recipient'}]}}})
    record.begin(_rid(), 'recipient: the supplier', origin='form', origin_ref=ask)
    return a, rid


def test_a_reconnect_at_every_seq_gets_every_later_event_once_and_the_same_state():
    record = MemoryRecord()
    _story(record)
    full = stream.state_of(record.log)
    newest = len(record.log)
    for after in range(0, newest + 1):
        frames = _frames(record, 'c1', after)
        assert frames[0] == ev.ready(newest)
        durable = [f for f in frames if ev.is_durable(f)]
        assert [f['seq'] for f in durable] == list(range(after + 1, newest + 1))
        state = stream.state_of(record.log[:after])
        for f in durable:
            state = stream.apply(state, f)
        for f in durable:                                   # applied twice: nothing changes
            state = stream.apply(state, f)
        assert state == full
        assert frames[-1]['type'] == 'again'
    kinds = {e['type'] for e in record.log}
    assert kinds >= {'request.received', 'request.outcome', 'ack.committed', 'answer.committed', 'request.state',
                     'work.created', 'work.planned', 'work.step', 'work.state', 'approval.opened', 'approval.decided',
                     'receipt.recorded', 'output.added', 'form.answered', 'notice'}, kinds


def test_text_cut_mid_answer_arrives_once_from_the_saved_text_and_is_replaced_by_the_answer():
    record = MemoryRecord()
    rid = _rid()
    record.begin(rid, 'Tell me a story')
    record.live(rid, 'answer', 'Once upon a time')
    first = _frames(record, 'c1', 0)
    texts = [f for f in first if f['type'] == 'text']
    assert texts == [ev.text_frame(rid, 'answer', 0, 'Once upon a time')]
    # the network drops; more is written; the page comes back with its cursor and its 16 characters
    record.live(rid, 'answer', 'Once upon a time, there was a tender.')
    again = _frames(record, 'c1', record.newest_seq())
    shown = 'Once upon a time'
    for f in again:
        if f['type'] == 'text':
            assert f['at'] == 0                             # a new connection starts at 0: the page keeps only the rest
            shown = shown + f['text'][len(shown) - f['at']:]
    assert shown == 'Once upon a time, there was a tender.'
    record.outcome(rid, {'outcome': 'answer', 'answer': {'text': 'Once upon a time, there was a tender.'}})
    after = _frames(record, 'c1', record.newest_seq() - 3)
    assert [f['type'] for f in after if f['type'] == 'text'] == []
    state = stream.state_of(record.log)
    assert state['requests'][rid]['answer']['text'] == 'Once upon a time, there was a tender.'


def test_text_written_in_this_process_is_sent_from_memory_from_the_offset_the_connection_has():
    record = MemoryRecord(conversation_id='c-mem')
    rid = _rid()
    record.begin(rid, 'Write it')
    live = stream.live_start(rid, 'c-mem')
    try:
        async def run():
            got = []

            async def writer():
                for piece in ('One. ', 'Two. ', 'Three.'):
                    await asyncio.sleep(0.03)
                    live.add(piece)
            task = asyncio.create_task(writer())
            async for f in stream.follow(record, 'c-mem', 0, window=0.3, poll_active=0.01, poll_idle=0.01):
                got.append(f)
            await task
            return got
        frames = asyncio.run(run())
    finally:
        stream.live_end(rid)
    shown = ''
    for f in frames:
        if f['type'] == 'text':
            assert f['at'] == len(shown)                     # no gap, no repeat
            shown += f['text']
    assert shown == 'One. Two. Three.'


def test_a_long_answer_left_to_its_row_is_filled_in_on_the_stream():
    record = MemoryRecord()
    rid = _rid()
    long = 'word ' * 5000
    record.begin(rid, 'long')
    record.outcome(rid, {'outcome': 'answer', 'answer': {'text': long}})
    (stored,) = [e for e in record.log if e['type'] == 'answer.committed']
    assert stored['data']['text'] is None and stored['data']['text_chars'] == len(long)
    (sent,) = [f for f in _frames(record, 'c1', 0) if f.get('type') == 'answer.committed']
    assert sent['data']['text'] == long


# ------------------------------------------------------------------ fix round 2, X1: the ack (or answer) is shown once

ACK = 'I will search the tenders now.'


def _frames_across_a_commit(kind: str):
    """A connection that is open while the conversation writes and commits, and whose writer still holds its words in
    memory for a while after the commit (the runtime's save_stages, a summary start): the probe of the check."""
    async def run():
        record = MemoryRecord(conversation_id='c-x1')
        rid = _rid()
        record.begin(rid, 'Find the solar tenders and write me a report')
        live = stream.live_start(rid, 'c-x1')
        live.add(ACK, 'answer')
        frames = []

        async def reader():
            async for f in stream.follow(record, 'c-x1', 0, window=0.6, poll_active=0.01, poll_idle=0.01):
                frames.append(f)
        task = asyncio.create_task(reader())
        await asyncio.sleep(0.1)
        if kind == 'delegate':
            record.outcome(rid, {'outcome': 'delegate', 'ack': ACK, 'work': {'title': 'Solar tenders in Israel'}})
        else:
            record.outcome(rid, {'outcome': 'answer', 'answer': {'text': ACK}})
        stream.wake('c-x1')
        await asyncio.sleep(0.2)            # the writer's words are still in memory after its commit
        stream.live_end(rid)
        await task
        return rid, frames
    return asyncio.run(run())


@pytest.mark.parametrize('kind,commit', [('delegate', 'ack.committed'), ('answer', 'answer.committed')])
def test_after_the_commit_a_connection_never_sends_the_committed_words_again(kind, commit):
    rid, frames = _frames_across_a_commit(kind)
    at = next(i for i, f in enumerate(frames) if f.get('type') == commit)
    before = [f for f in frames[:at] if f.get('type') == 'text']
    assert before and before[0]['text'] == ACK and before[0]['by'] == 'conversation'      # the words were streamed
    assert [f for f in frames[at:] if f.get('type') == 'text'] == [], 'the committed words were sent again'
    state = stream.state_of([f for f in frames if ev.is_durable(f)])
    shown = (state['requests'][rid].get('ack') or '') + ((state['requests'][rid].get('answer') or {}).get('text') or '')
    assert shown.count(ACK) == 1


def test_a_connection_that_starts_after_the_commit_never_gets_the_words_still_in_memory():
    """A reload (or a second tab) whose cursor is already past the ack, while the writer still holds its words in
    memory: the record says the conversation has committed, so its words are not sent."""
    record = MemoryRecord(conversation_id='c-x1r')
    rid = _rid()
    record.begin(rid, 'Find the solar tenders')
    live = stream.live_start(rid, 'c-x1r')
    try:
        live.add(ACK, 'answer')
        record.outcome(rid, {'outcome': 'delegate', 'ack': ACK, 'work': {'title': 'Solar tenders in Israel'}})
        for after in range(0, record.newest_seq() + 1):
            frames = _frames(record, 'c-x1r', after, window=0.1)
            assert [f for f in frames if f['type'] == 'text'] == [], after
    finally:
        stream.live_end(rid)


def test_the_works_words_after_the_ack_are_streamed_from_their_start_and_the_conversations_never():
    record = MemoryRecord(conversation_id='c-x1w')
    rid = _rid()
    record.begin(rid, 'Find the solar tenders')
    assert record.live(rid, 'answer', ACK)['saved'] is True
    out = record.outcome(rid, {'outcome': 'delegate', 'ack': ACK, 'work': {'title': 'Solar tenders in Israel'}})
    # a late save of the words of the conversation (its last heartbeat) is not kept: the ack is committed
    assert record.live(rid, 'answer', ACK)['saved'] is False and record.request(rid)['live_text'] is None
    assert record.live(rid, 'ack', ACK)['saved'] is False
    # the work writes its own words while it runs: a connection sends them from 0, by the work
    record.work_update(out['work_item_id'], {'state': 'running'})
    assert record.live(rid, 'answer', 'Found 3 tenders', 'work')['saved'] is True
    texts = [f for f in _frames(record, 'c-x1w', 0) if f['type'] == 'text']
    assert texts == [ev.text_frame(rid, 'answer', 0, 'Found 3 tenders', by='work')]
    record.work_answer(out['work_item_id'], {'kind': 'result', 'text': 'Found 3 tenders.'})
    assert record.live(rid, 'answer', 'more', 'work')['saved'] is False


def test_the_saver_saves_nothing_once_closed_even_with_a_save_on_its_way():
    class Slow(MemoryRecord):
        def __init__(self):
            super().__init__(conversation_id='c-slow')
            self.calls, self.entered = [], threading.Event()

        def live(self, *a, **k):
            self.entered.set()
            threading.Event().wait(0.3)          # a slow database
            self.calls.append(a)
            return super().live(*a, **k)
    record = Slow()
    rid = _rid()
    record.begin(rid, 'Write it')
    live = stream.LiveText(rid, 'c-slow')
    live.add('Some words')
    saver = stream.Saver(record, live)

    async def run():
        save = asyncio.create_task(saver.save())
        await asyncio.to_thread(record.entered.wait, 2)
        await asyncio.to_thread(saver.close)        # waits for the save on its way
        done_at_close = len(record.calls)
        await save
        await saver.save(force=True)                # after close: nothing
        return done_at_close
    assert asyncio.run(run()) == 1 and len(record.calls) == 1


def test_a_database_error_that_may_pass_on_a_second_try_is_retry_and_a_wrong_request_is_invalid():
    from services.brain.record import refusal

    class Err(Exception):
        def __init__(self, code, message):
            super().__init__(message)
            self.code, self.message = code, message
    assert refusal(Err('40P01', 'deadlock detected')).code == 'retry'
    assert refusal(Err('40001', 'could not serialize access')).code == 'retry'
    assert refusal(Err('57014', 'canceling statement due to statement timeout')).code == 'retry'
    assert refusal(ConnectionError('the server closed the connection')).code == 'retry'
    assert refusal(Err('22023', 'A request needs its id and its chat')).code == 'invalid'
    # not on the known-final list (fix round 4, DELIVERY-DESIGN.md): its outcome is unknown and it is sent again
    assert refusal(Err('PGRST202', 'Could not find the function')).code == 'retry'
    assert refusal(Err('53400', 'busy')).code == 'busy'
    from routers.brain_v2 import _refused
    assert _refused(refusal(Err('40P01', 'deadlock detected'))).status_code == 503
    assert _refused(refusal(Err('22023', 'bad'))).status_code == 422


def test_closed_card_drops_its_words_across_replay():
    record = MemoryRecord()
    rid = _rid()
    record.begin(rid, 'Send it')
    opened = {'approval_id': 'a1', 'title': 'Private title', 'summary': 'Private words'}
    record.event(rid, 'approval.opened', opened)
    record.event(rid, 'approval.decided', {'approval_id': 'a1', 'state': 'expired', 'closed_reason': 'forgotten'})
    record.event(rid, 'approval.opened', opened)
    closed = stream.state_of(record.log)['approvals']['a1']
    assert closed['state'] == 'expired' and 'Private' not in str(closed)
