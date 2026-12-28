"""Received chat continuation against real begin/commit row guards, without imported test dependencies."""
import uuid

import psycopg

from db.tests.chat_stream_fakes import business_with_a_key


def test_received_chat_replay_and_identity(app_stack):
    from db.tests.test_request_record import begin, call

    s = app_stack
    owner, ws = business_with_a_key(s, 'Chat replay business')
    cid = s.call('POST', '/brain/v2/chats', owner.token, ws).json()['conversation_id']
    tid = str(uuid.uuid4())
    words = 'Tell me a short fact about the sea.'
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        begin(c, owner, ws, cid, words, tid)
        call(c, 'kalmex_request_outcome', ws, tid, {'outcome': 'answer', 'answer': {'text': 'Saved agent reply'}})
    url = f'/brain/v2/chats/{cid}/requests'
    replay = s.call('POST', url, owner.token, ws, json={'id': tid, 'message': words})
    assert replay.status_code == 202
    changed = s.call('POST', url, owner.token, ws, json={'id': tid, 'message': 'Changed request'})
    assert changed.status_code in (404, 409, 422)
    other, other_ws = s.owner_with_workspace('Other chat business')
    assert s.call('POST', url, other.token, other_ws, json={'id': tid, 'message': words}).status_code == 404
    with psycopg.connect(s.stack.dsn()) as c:
        assert c.execute('select text from kalmex_request_answers where request_id=%s', (tid,)).fetchall() == [
            ('Saved agent reply',)]
