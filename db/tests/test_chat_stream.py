"""Independent readers of the current chat stream share one durable answer and its cost."""
from concurrent.futures import ThreadPoolExecutor
import threading

import pytest

import psycopg

from db.tests.chat_stream_helpers import ANSWER, ended, new_chat, read, send
from db.tests.test_mind_db import world as world


def durable(frames):
    return [f for f in frames if isinstance(f.get('seq'), int)]


def committed(frames, rid):
    return [event['data']['text'] for event in durable(frames)
            if event['type'] == 'answer.committed' and event.get('request_id') == rid]


@pytest.mark.parametrize('number', range(1, 11))
def test_a_reader_reloads_and_the_saved_answer_is_the_same(number, world):
    cid = new_chat(world)
    message = f'Describe the sea at sunset, number {number}.'
    before = len(world['ai'].asked)
    world['ai'].lines.append(ANSWER)
    rid, sent, _ = send(world, cid, message)
    assert sent.status_code == 202, sent.text
    ready = read(world, cid, until=lambda frames: bool(frames))
    assert ready[0]['type'] == 'ready'
    frames = read(world, cid, until=ended(rid))
    shown = committed(frames, rid)
    expected, = shown
    assert expected == ANSWER, 'the whole answer, nothing held back'
    with psycopg.connect(world['s'].stack.dsn()) as connection:
        stored = connection.execute('select text from public.kalmex_request_answers where request_id = %s', (rid,))
        assert stored.fetchall() == [(expected,)]
        charges = connection.execute('select count(*) from public.kalmex_usage_ledger where user_id=%s and build=%s',
                                     (world['ws'], f'turn:{rid}')).fetchone()[0]
        assert charges == 1
    assert len(world['ai'].asked) == before + 1


def test_two_tabs_follow_one_answer_and_duplicate_send_bills_once(world):
    import uuid

    cid, rid = new_chat(world), str(uuid.uuid4())
    before = len(world['ai'].asked)
    world['ai'].lines.append(ANSWER)
    opened = [threading.Event(), threading.Event()]
    with ThreadPoolExecutor(max_workers=2) as readers:
        followers = [readers.submit(read, world, cid, until=ended(rid), opened=event) for event in opened]
        assert all(event.wait(15) for event in opened)
        for _ in range(2):
            _, response, _ = send(world, cid, 'Describe a mountain lake.', rid)
            assert response.status_code == 202, response.text
        first, second = [committed(future.result(timeout=45), rid) for future in followers]
    assert first == second and len(first) == 1 and first[0]
    assert len(world['ai'].asked) == before + 1
