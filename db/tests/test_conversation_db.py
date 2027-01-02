"""Chat and request isolation, with a scripted provider."""
from __future__ import annotations

import json
import time
import uuid

import httpx
import psycopg
import pytest

from db.tests import chat_fakes
from db.tests.chat_stream_fakes import StreamingProvider, business_with_a_key
from db.tests.chat_record_helpers import api, db, new_chat, request_row, wait_for  # noqa: F401


# ------------------------------------------------------------------ the provider: front calls scripted, other calls fake

def outcome_block(name, *, basis=None, say='Hello there.', **obj):
    """A reply in the real model's shape: `answer` is plain text; an act is its flat tool
    block in the flat property order (tests/chat_provider_fakes.outcome lays the earlier nested objects flat; no basis)."""
    from tests.chat_provider_fakes import outcome
    block = outcome(name, say=say, **obj)
    if block['type'] == 'text':
        return {'name': None, 'text': block['text']}
    return {'name': name, 'input': block['args']}


class ConversationModel(StreamingProvider):
    """The provider of the whole stack at the HTTP level. A call that offers the four act tools is the conversation
    role's front call: it is answered by `front(call)` as the real model answers: plain text in text pieces
    with stop end_turn, or a streamed act tool call whose input arrives in small pieces when the tool asks for eager
    streaming, else each value whole. Other calls use the streaming fixture."""

    def __init__(self):
        super().__init__(pieces=3, delay=0.02, first_delay=0.02, words=20)
        self.front = lambda call: outcome_block('answer', say='Hello there. Good to see you.')
        self.front_delay = 0.0
        self.first_token = 0.3                # the provider's first content block after the call is sent
        self.front_calls: list[dict] = []
        self.refused: list[str] = []
        self.piece_seconds = 0.02            # 12 characters of a front call's input every this many seconds

    def client(self, **_):
        return httpx.AsyncClient(transport=httpx.MockTransport(self._answer_async))

    @staticmethod
    def is_front(body: dict) -> bool:
        return 'ask_choices' in {t.get('name') for t in body.get('tools') or []}

    async def _answer_async(self, request: httpx.Request) -> httpx.Response:
        import asyncio
        body = json.loads(request.content or b'{}')
        if not self.is_front(body):
            return self(request)
        call = {'body': body, 'model': body.get('model'), 'effort': (body.get('output_config') or {}).get('effort'),
                'text': (request.content or b'').decode('utf-8', 'replace'), 'at': time.time(),
                'tools': [t.get('name') for t in body.get('tools') or []], 'headers': dict(request.headers)}
        with self.lock:
            self.front_calls.append(call)
        if self.front_delay:
            await asyncio.sleep(self.front_delay)
        from tests.chat_provider_fakes import ADAPTIVE_BY_DEFAULT, _Paced, _value_ends, provider_refusal
        refusal = provider_refusal(body, dict(request.headers))
        if refusal:
            with self.lock:
                self.refused.append(refusal)
            return httpx.Response(400, json={'type': 'error', 'error': {'type': 'invalid_request_error',
                                                                        'message': refusal}})
        block = self.front(call)
        raw = json.dumps(block['input']) if block['name'] else block['text']
        eager = any(t.get('name') == block['name'] and t.get('eager_input_streaming') for t in body.get('tools') or [])
        if eager or not block['name']:
            pieces = [(self.piece_seconds, raw[i:i + 12]) for i in range(0, len(raw), 12)]
        else:                                   # buffered: each top-level value whole, once generated
            pieces, start = [], 0
            for end in _value_ends(raw) + [len(raw)]:
                if end > start:
                    pieces.append((0.02 * -(-(end - start) // 12), raw[start:end]))
                    start = end
        sse = lambda k, d: f'event: {k}\ndata: {json.dumps(d)}\n\n'.encode()
        frames = [(0, sse('message_start', {'type': 'message_start', 'message': {
            'id': 'msg_b5_' + uuid.uuid4().hex[:10], 'type': 'message', 'role': 'assistant', 'model': body.get('model'),
            'content': [], 'stop_reason': None, 'usage': {'input_tokens': 40, 'output_tokens': 1,
                                                          'cache_read_input_tokens': 4000}}}))]
        # an omitted thinking means adaptive on Sonnet, Haiku and Opus 5.5: a thinking
        # block comes first, unless the tool choice is forced; adaptive at effort low writes one on few calls (measured:
        # 10 of 171), so the scripted replies here have none
        th = body.get('thinking') or {}
        forced = (body.get('tool_choice') or {}).get('type') in ('any', 'tool')
        at, delay = 0, self.first_token
        low = (body.get('output_config') or {}).get('effort') == 'low'
        if not forced and ((th.get('type') == 'adaptive' and not low) or ('thinking' not in body and
                                                                          body.get('model') in ADAPTIVE_BY_DEFAULT)):
            frames += [(delay, sse('content_block_start', {'type': 'content_block_start', 'index': 0,
                                                            'content_block': {'type': 'thinking', 'thinking': ''}})),
                       (0.3, sse('content_block_delta', {'type': 'content_block_delta', 'index': 0, 'delta': {
                           'type': 'signature_delta', 'signature': 'sig-test'}})),
                       (0, sse('content_block_stop', {'type': 'content_block_stop', 'index': 0}))]
            at, delay = 1, 0
        if block['name']:
            frames += [(delay, sse('content_block_start', {'type': 'content_block_start', 'index': at,
                                                            'content_block': {'type': 'tool_use', 'id': 'toolu_test',
                                                                              'name': block['name'], 'input': {}}}))]
            frames += [(d, sse('content_block_delta', {'type': 'content_block_delta', 'index': at, 'delta': {
                'type': 'input_json_delta', 'partial_json': part}})) for d, part in pieces]
        else:
            frames += [(delay, sse('content_block_start', {'type': 'content_block_start', 'index': at,
                                                            'content_block': {'type': 'text', 'text': ''}}))]
            frames += [(d, sse('content_block_delta', {'type': 'content_block_delta', 'index': at, 'delta': {
                'type': 'text_delta', 'text': part}})) for d, part in pieces]
        frames += [(0, sse('content_block_stop', {'type': 'content_block_stop', 'index': at})),
                   (0, sse('message_delta', {'type': 'message_delta', 'delta': {
                       'stop_reason': 'tool_use' if block['name'] else 'end_turn'},
                                             'usage': {'output_tokens': 80}})),
                   (0, sse('message_stop', {'type': 'message_stop'}))]
        return httpx.Response(200, headers={'content-type': 'text/event-stream', 'request-id': 'req_test'},
                              stream=_Paced(frames))


# ------------------------------------------------------------------ the world

@pytest.fixture(scope='module')
def world(app_stack, request):
    s = app_stack
    owner, ws = business_with_a_key(s, 'Conversation business')
    admin, member = s.sign_up(), s.sign_up()
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        for p, role in ((admin, 'admin'), (member, 'member')):
            c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)',
                      (ws, p.user_id, role))
    model = ConversationModel()
    ctx = model.installed()
    ctx.__enter__()
    request.addfinalizer(lambda: ctx.__exit__(None, None, None))
    server = chat_fakes.serve(s.main.app)
    request.addfinalizer(server.stop)
    return {'s': s, 'api': httpx.Client(base_url=server.url, timeout=60), 'ws': ws, 'owner': owner, 'admin': admin,
            'member': member, 'model': model}


def plain(w):
    """A connection with tuple rows (the record helpers of test_request_record read row[0])."""
    return psycopg.connect(w['s'].stack.dsn(), autocommit=True)


def post(w, cid, words, rid=None, person=None, **extra):
    rid = rid or str(uuid.uuid4())
    t0 = time.monotonic()
    r = api(w, 'POST', f'/brain/v2/chats/{cid}/requests', person, json={'id': rid, 'message': words, **extra})
    return rid, r, time.monotonic() - t0


def ended(w, rid, seconds=10.0):
    return wait_for(lambda: (request_row(w, rid) or {}).get('state') in ('answered', 'failed'), seconds)


def test_compact_chat_is_personal_and_fresh(world):
    w = world
    cid = new_chat(w)
    path = f'/history/threads/{cid}?compact=true'
    head = api(w, 'GET', path).json()
    assert head['id'] == cid and head['can_write'] and not head['has_messages']
    assert 'results' not in head
    assert api(w, 'GET', path, w['admin']).status_code == 404
    assert api(w, 'GET', path, w['member']).status_code == 404
    assert api(w, 'DELETE', f'/chats/{cid}').is_success
    assert api(w, 'GET', path).status_code == 404
    assert api(w, 'POST', f'/chats/{cid}/restore').is_success
    assert api(w, 'GET', path).status_code == 200


def test_compact_resume_switch_and_access_loss(world):
    w = world
    owner = w['owner']
    other = w['s'].new_workspace(owner, 'Other chat business')
    cid = new_chat(w)
    path = f'/history/threads/{cid}?compact=true'
    resume = '/history/resume?compact=true'
    assert api(w, 'GET', resume).json()['thread']['id'] == cid
    assert api(w, 'GET', resume, ws=other).json() == {'thread': None}
    assert api(w, 'GET', path, ws=other).status_code == 404
    assert api(w, 'POST', f'/history/threads/{cid}/share', json={'shared': True}).is_success
    shared = api(w, 'GET', path, w['member']).json()
    assert shared['id'] == cid and not shared['can_write']
    assert api(w, 'POST', f'/history/threads/{cid}/share', json={'shared': False}).is_success
    assert api(w, 'GET', path, w['member']).status_code == 404
