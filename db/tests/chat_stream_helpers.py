from __future__ import annotations

import json
import time
import uuid




def front_answer(call):
    """A plain text response to a loop request."""
    return {'name': None, 'text': ANSWER}


ANSWER = ' '.join(f'The {part} of the answer is here.' for part in (
    'opening', 'background', 'reason', 'example', 'comparison', 'exception', 'advice', 'closing'))


def headers(person, ws):
    return {'Authorization': f'Bearer {person.token}', 'X-Kalmex-Workspace': ws}


def new_chat(w, person=None) -> str:
    person = person or w['owner']
    r = w['api'].post('/brain/v2/chats', headers=headers(person, w['ws']))
    assert r.status_code == 201, r.text
    return r.json()['conversation_id']


def send(w, cid, message, rid=None, person=None):
    rid = rid or str(uuid.uuid4())
    started = time.perf_counter()
    r = w['api'].post(f'/brain/v2/chats/{cid}/requests', headers=headers(person or w['owner'], w['ws']),
                      json={'id': rid, 'message': message})
    return rid, r, time.perf_counter() - started


def read(w, cid, after=0, *, until=None, cut_after_text=None, seconds=60, person=None, opened=None):
    """Frames of the chat's stream from `after` until `until(frames)` holds (or the stream ends); with
    `cut_after_text`, the connection is dropped after that many text frames (a phone loses signal). `opened` (an
    Event) is set once the connection's first frame arrived."""
    frames, buffer, end = [], '', time.time() + seconds
    with w['api'].stream('GET', f'/brain/v2/chats/{cid}/stream', params={'after': after},
                         headers=headers(person or w['owner'], w['ws'])) as r:
        assert r.status_code == 200, r.read()
        for chunk in r.iter_text():
            buffer += chunk
            while '\n\n' in buffer:
                frame, buffer = buffer.split('\n\n', 1)
                data = '\n'.join(line[5:].lstrip() for line in frame.splitlines() if line.startswith('data:'))
                if not data:
                    continue
                frames.append(json.loads(data))
                if opened is not None:
                    opened.set()
                if cut_after_text is not None and sum(f['type'] == 'text' for f in frames) >= cut_after_text:
                    return frames
                if until is not None and until(frames):
                    return frames
            if time.time() > end:
                raise AssertionError(f'the stream did not reach the end in time: {[f.get("type") for f in frames]}')
    return frames


def ended(rid, *states):
    states = states or ('answered', 'done', 'failed', 'stopped')
    return lambda frames: any(f.get('type') == 'request.state' and f.get('request_id') == rid
                              and f['data']['state'] in states for f in frames)
