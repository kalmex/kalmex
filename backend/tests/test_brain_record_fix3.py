"""B3 fix round 3 in memory (the independent check of 15 Nov, Y2 and the items beside it).

  lost reply      a begin stored whose reply was lost: the route answers 503, the outbox sends the same id again; the
                  replay takes the request over once no writer saved to it within 3 s and starts the one writer (before
                  that it asks to be sent again); a writer that saves is never doubled
  replay race     two replays at once never start two writers
  waiting         the route's earlier_waiting keeps a second message waiting while the first is written (the check's
                  plant M2 got through every test before)
  retries         a raise without a code (P0001) is a final failure shown to the person; an error nobody listed is an
                  unknown outcome and sent again (fix round 4)
  slow database   the words this process writes reach a connection that has read every event while a read of the
                  database is still on its way (the flow test that failed once under load: no words, only the answer)
"""
from __future__ import annotations

import asyncio
import threading
import time
import uuid
import pytest
from fastapi import HTTPException

from services.brain import stream
from services.brain.record import refusal
from tests.memory_record import MemoryRecord


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


# B5 (P3a) runs the send route on the conversation role: the one begin trip (kalmex_front_begin) takes the
# writer lease and the route sends a trip whose answer was lost once more with the same holder (attack 103); a
# writer is alive while its lease serves (30 s, beaten every 5 s) instead of B3's save windows (P3A-DESIGN 3, 5).
class LostReply(MemoryRecord):
    """The database stores the first trip and the reply to it is lost on the way back (as DbRecord._rpc tells a read
    timeout)."""

    def __init__(self, clock):
        super().__init__(conversation_id='c-lost', clock=clock)
        self.lose_next = True

    def front_begin(self, *a, **k):
        got = super().front_begin(*a, **k)
        if self.lose_next:
            self.lose_next = False
            raise refusal(TimeoutError('read timed out'))
        return got


@pytest.fixture
def route(monkeypatch):
    from routers import brain_v2
    started = []

    def fake_writer(writer):
        started.append(writer.rid)
    monkeypatch.setattr(brain_v2, 'get_supabase', lambda: None)
    monkeypatch.setattr(brain_v2, '_person', lambda: 'person-memory')
    monkeypatch.setattr(brain_v2, '_start', fake_writer)
    from services.mind import talk
    talk._SENT.clear()

    def use(record):
        monkeypatch.setattr(brain_v2, '_record', lambda user, cid: record)
        return brain_v2
    return use, started


async def _send(brain_v2, value):
    try:
        r = await brain_v2.send(uuid.uuid4(), value, user='ws-memory')
        return r.status_code, r.body
    except HTTPException as exc:
        return exc.status_code, exc.detail


def test_a_stored_message_whose_reply_was_lost_gets_its_one_writer_from_the_outboxs_resend(route):
    """The check's route probe (test_vb3_2_route.py), with the outbox's resends after it: before, the resend was a
    replay that started nothing and the request stayed received with nothing shown."""
    use, started = route
    clock = Clock()
    record = LostReply(clock)
    brain_v2 = use(record)
    value = brain_v2.NewRequest(id=uuid.uuid4(), message='Find the solar tenders')
    rid = str(value.id)

    async def run():
        first = await _send(brain_v2, value)                       # stored, reply lost: the route's same trip again
        clock.now += 1.0                                           # the outbox's resend after 1 s
        second = await _send(brain_v2, value)                      # its writer's lease serves: alive
        clock.now += 31.0                                          # the writer died: its lease ran out
        third = await _send(brain_v2, value)                       # taken over: one writer starts
        clock.now += 1.0
        fourth = await _send(brain_v2, value)                      # the new writer's lease serves: alive
        return first, second, third, fourth
    first, second, third, fourth = asyncio.run(run())
    assert first[0] == 202 and b'"writer":"started"' in first[1]
    assert second[0] == 202 and b'"writer":"alive"' in second[1]
    assert third[0] == 202 and b'"replay":true' in third[1] and b'"writer":"started"' in third[1]
    assert fourth[0] == 202 and b'"writer":"alive"' in fourth[1]
    assert started == [rid, rid], started
    assert record.request(rid)['state'] == 'received'


def test_a_writer_that_saves_is_never_doubled_by_a_replay_and_a_dead_one_is_taken_over(route):
    use, started = route
    clock = Clock()
    record = MemoryRecord(conversation_id='c-alive', clock=clock)
    brain_v2 = use(record)
    value = brain_v2.NewRequest(id=uuid.uuid4(), message='What is two plus two?')
    rid = str(value.id)

    async def run():
        out = [await _send(brain_v2, value)]                       # the first send starts the writer
        await asyncio.sleep(0.1)                                   # (as if it ran in another process from here on)
        for _ in range(6):                                         # it beats every 5 s; replays come all the while
            clock.now += 5.0
            record.beat(rid, record.leases[rid]['token'])
            out.append(await _send(brain_v2, value))
        clock.now += 30.5                                          # its beats stopped 30.5 s ago: its lease ran out
        out.append(await _send(brain_v2, value))
        await asyncio.sleep(0.1)
        return out
    out = asyncio.run(run())
    assert [o[0] for o in out] == [202] * 8
    assert started == [rid, rid], 'one writer for the first send and one for the take-over, none for the replays'


def test_two_replays_at_once_start_one_writer(route):
    """The one-answer rule is the record's; the writer rule keeps it to one model call too: two replays that come
    together (two tabs, two outboxes) take the request in turn under the record's lock, and only the first starts."""
    use, started = route
    clock = Clock()
    record = MemoryRecord(conversation_id='c-race', clock=clock)
    brain_v2 = use(record)
    value = brain_v2.NewRequest(id=uuid.uuid4(), message='Find the solar tenders')
    record.begin(str(value.id), value.message)                    # stored; its reply was lost, no writer
    clock.now += 4.0
    gate = threading.Barrier(2)
    real = record.front_begin

    def together(*a, **k):
        gate.wait(5)
        return real(*a, **k)
    record.front_begin = together

    async def run():
        got = await asyncio.gather(_send(brain_v2, value), _send(brain_v2, value))
        await asyncio.sleep(0.1)
        return got
    got = asyncio.run(run())
    # the second is asked to come again (503), or told 202 when it sees the first one's writer running in this process
    assert 202 in [g[0] for g in got] and all(g[0] in (202, 503) for g in got), got
    assert started == [str(value.id)]
    assert record.requests[str(value.id)]['writer_t'] == clock.now      # taken once, by the first


def test_two_replays_in_two_processes_one_takes_the_request_the_other_is_asked_again():
    """The same race without a shared process: the record alone decides (the database does it under the chat's lock)."""
    clock = Clock()
    record = MemoryRecord(conversation_id='c-race2', clock=clock)
    rid = str(uuid.uuid4())
    record.begin(rid, 'Find the solar tenders')
    clock.now += 4.0
    gate, got = threading.Barrier(2), []

    def replay():
        gate.wait(5)
        got.append(record.begin(rid, 'Find the solar tenders')['writer'])
    threads = [threading.Thread(target=replay) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert sorted(got) == ['pending', 'yours'], got


def test_only_a_known_final_refusal_is_final():
    """Fix round 4 turned the rule of round 3 round (DELIVERY-DESIGN.md): final only by an explicit list, anything
    else is an unknown outcome and sent again. Every row is walked in test_brain_record_fix4.py."""
    import httpx

    class Err(Exception):
        def __init__(self, code, message):
            super().__init__(message)
            self.code, self.message = code, message
    for code in ('40P01', '40001', '55P03', '57014', '57P01', '08006', '53300', 'PGRST000', 'PGRST003'):
        assert refusal(Err(code, 'passing')).code == 'retry', code
    assert refusal(ConnectionError('the server closed the connection')).code == 'retry'
    assert refusal(TimeoutError('read timed out')).code == 'retry'
    assert refusal(httpx.ReadTimeout('read timed out')).code == 'retry'
    assert refusal(httpx.ConnectError('refused')).code == 'retry'
    # a raise without a code: the function refused, nothing was stored; final, shown to the person
    assert refusal(Err('P0001', 'unknown chat access kind write2')).code == 'invalid'
    # an error nothing knows: its outcome is unknown, sent again (bounded by the outbox, then shown failed)
    assert refusal(Err('XX000', 'internal error')).code == 'retry'
    assert refusal(Err('', 'unknown id column')).code == 'retry'
    assert refusal(ValueError('a bug')).code == 'retry'
    from routers.brain_v2 import _refused
    assert _refused(refusal(Err('P0001', 'x'))).status_code == 422
    assert _refused(refusal(Err('40P01', 'deadlock detected'))).status_code == 503


def test_this_processs_words_reach_a_caught_up_connection_while_a_database_read_is_on_its_way():
    """The flow test that failed once under full load (a connection got the answer but no word): each poll reads the
    database before it sends words, so a read slower than the rest of the answer let the commit land first and the
    words were never sent. Here a read is held (a slow database) while the writer streams and commits: the words go
    out at once, before the read returns, and never after the commit."""
    class Slow(MemoryRecord):
        def __init__(self):
            super().__init__(conversation_id='c-slow-read')
            self.hold, self.held = threading.Event(), threading.Event()
            self.hold.set()

        def live_parts(self, every_open=False):
            if not self.hold.is_set():
                self.held.set()
                self.hold.wait(5)
            return super().live_parts(every_open)
    record = Slow()
    rid = str(uuid.uuid4())
    record.begin(rid, 'Describe the harbour at night')
    live = stream.live_start(rid, 'c-slow-read')
    words = 'The harbour is quiet. '
    try:
        async def run():
            frames, got_text = [], asyncio.Event()

            async def reader():
                async for f in stream.follow(record, 'c-slow-read', 0, window=2.0, poll_active=0.5, poll_idle=0.5):
                    frames.append((time.monotonic(), f))
                    if f.get('type') == 'text':
                        got_text.set()
            task = asyncio.create_task(reader())
            while not any(f.get('type') == 'request.received' for _, f in frames):
                await asyncio.sleep(0.01)
            await asyncio.sleep(0.05)                   # caught up and waiting
            record.hold.clear()                         # the next read of the database is slow
            live.add(words)                             # the writer's words: they wake the connection
            await asyncio.wait_for(got_text.wait(), 1.0)
            sent_at = time.monotonic()
            await asyncio.to_thread(record.held.wait, 2)
            live.commit_begins()                        # the writer commits while the read is still held
            record.outcome(rid, {'outcome': 'answer', 'answer': {'text': words.strip()}})
            live.add('late words')
            record.hold.set()
            stream.live_end(rid)
            await task
            return frames, sent_at
        frames, sent_at = asyncio.run(run())
    finally:
        stream.live_end(rid)
    texts = [f for _, f in frames if f.get('type') == 'text']
    assert [t['text'] for t in texts] == [words]
    at = next(i for i, (_, f) in enumerate(frames) if f.get('type') == 'answer.committed')
    assert [f for _, f in frames[at:] if f.get('type') == 'text'] == []
