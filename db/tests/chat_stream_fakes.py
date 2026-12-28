"""Test doubles for the chat tests of feature 4.1. Not a test file.

StreamingProvider is a fake AI provider at the HTTP level: it answers Anthropic's Messages API as a real
event stream (message_start, text deltas with a pause between them, message_delta with the usage,
message_stop) and the model list API from the recorded answers (tools/self_host/offline/model_lists). It replaces the shared HTTP client of the
provider adapters (services.provider_http.get), so the real conversation code, the model router
(router.run, the business's key from its vault, the request log) and the Anthropic adapter all run; only
the provider's servers are replaced. Every model request it answers is one AI call: `calls` holds them,
so a test proves "1 AI call per answer" by counting them per message.

    fake = StreamingProvider(pieces=12, delay=0.2)
    with fake.installed():
        ...                             # chat through the real backend
    fake.calls_for('my message')        # the model requests whose last user message was this text

`answer(call)` decides the text: the light conversation path (the router's REPLY/CONTEXT protocol) gets
"REPLY\\n<text>", the full path gets the concise decision transport {"proposal": "{}", "reply": <text>}.
"""
from __future__ import annotations

import asyncio
import json
import re
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

import httpx

# The recorded model list answers of Anthropic, OpenAI and Google. Their one home is inside the shipped offline
# harness, because the offline acceptance backend (tools/self_host/fake_backend.py) answers the model list API
# from them; the private tests read the same files through recorded_list.
LISTS = Path(__file__).resolve().parents[2] / 'tools' / 'self_host' / 'offline' / 'model_lists'

HOSTS = {'api.anthropic.com': 'anthropic', 'api.openai.com': 'openai', 'generativelanguage.googleapis.com': 'google'}
KEYS = {'ANTHROPIC_API_KEY': 'fake-anthropic-key-for-tests'}


def recorded_list(provider: str) -> list[dict]:
    """The recorded answer pages of one provider's model list."""
    data = json.loads((LISTS / f'{provider}.json').read_text(encoding='utf-8'))
    return data['pages'] if 'pages' in data else [data]


def words_for(message: str, n: int = 40, sentence_words: int = 0) -> str:
    """A deterministic answer of n words that names the message it answers (so doubled or lost text shows): one
    sentence, or with `sentence_words` a sentence every so many words. The reply reaches the person sentence by
    sentence (services/agent/release.py), so only an answer of several sentences is shown while it is written."""
    tag = ''.join(ch for ch in message if ch.isalnum())[-12:] or 'x'
    if not sentence_words:
        return ' '.join(f'w{i:02d}-{tag}' for i in range(n)) + '.'
    return ' '.join(f'w{i:02d}-{tag}' + ('.' if i % sentence_words == sentence_words - 1 or i == n - 1 else '')
                    for i in range(n))


class _Events(httpx.AsyncByteStream):
    def __init__(self, frames: list[bytes], delay: float, first_delay: float, owner: 'StreamingProvider'):
        self.frames, self.delay, self.first_delay, self.owner = frames, delay, first_delay, owner

    async def __aiter__(self):
        for i, frame in enumerate(self.frames):
            if i == 1 and self.first_delay:
                await asyncio.sleep(self.first_delay)
            elif i > 1 and self.delay and b'content_block_delta' in frame:
                await asyncio.sleep(self.delay)
            yield frame

    async def aclose(self):
        pass


class StreamingProvider:
    def __init__(self, *, pieces: int = 10, delay: float = 0.15, first_delay: float = 0.05, words: int = 40):
        self.pieces, self.delay, self.first_delay, self.words = pieces, delay, first_delay, words
        self.billed_input = 120             # the input tokens every answer reports
        self.sentence_words = 0             # the default answer as sentences of this many words (words_for)
        self.calls: list[dict] = []
        self.list_calls: list[str] = []
        self.lock = threading.Lock()
        self.answer = self.default_answer
        # scripted answers, first match wins: [(predicate(call) -> bool, answer(call) -> text)]; and a hook run with
        # each call before it is answered (for example: read the database while the model is being asked)
        self.rules: list = []
        self.on_call = None

    # ---- what it answers
    def default_answer(self, call: dict) -> str:
        return json.dumps({'proposal': '{}', 'reply': words_for(call['message'], self.words)})

    def count(self) -> int:
        with self.lock:
            return len(self.calls)

    def calls_for(self, message: str) -> list[dict]:
        with self.lock:
            return [c for c in self.calls if c['message'] == message]

    # ---- the transport
    def __call__(self, request: httpx.Request) -> httpx.Response:
        provider = HOSTS.get(request.url.host)
        if provider is None:
            return httpx.Response(404, json={'error': 'unknown host'})
        if request.method == 'GET' and request.url.path.rstrip('/').endswith('/models'):
            self.list_calls.append(provider)
            return httpx.Response(200, json=recorded_list(provider)[0])
        if provider != 'anthropic':
            return httpx.Response(400, json={'type': 'error', 'error': {'type': 'invalid_request_error',
                                                                       'message': 'only Anthropic is faked here'}})
        body = json.loads(request.content or b'{}')
        system = body.get('system') or ''
        if isinstance(system, list):
            system = ''.join(part.get('text', '') for part in system if isinstance(part, dict))
        last = (body.get('messages') or [{}])[-1].get('content')
        tool_results = isinstance(last, list) and any(p.get('type') == 'tool_result' for p in last if isinstance(p, dict))
        if isinstance(last, list):
            # the person's words only: the one brain sends its <context> block (state written by Kalmex, not by the
            # person) as a text part of its own beside them in the newest message, and on a chat's first turn the
            # business block (<memory>, feature 3.2) opens that same message
            last = ''.join(p.get('text', '') for p in last if isinstance(p, dict) and p.get('type') == 'text'
                           and not str(p.get('text', '')).lstrip().startswith(('<context>', '<memory>')))
        call = {'tool_results': tool_results, 'model': body.get('model'), 'system': system, 'message': str(last or ''), 'at': time.time(),
                'stream': bool(body.get('stream')), 'effort': (body.get('output_config') or {}).get('effort'),
                'tool_result_text': tool_result_text(body), 'context': context_text(body),
                'request_text': (request.content or b'').decode('utf-8', 'replace')}
        with self.lock:
            self.calls.append(call)
        if self.on_call:
            self.on_call(call)
        rule = next((a for p, a in self.rules if p(call)), None)
        answer = rule(call) if rule else self.answer(call)
        tool = answer.get('tool') if isinstance(answer, dict) else None
        text = answer['text'] if isinstance(answer, dict) else answer
        # several tool calls in one answer ('tools', a list), or one ('tool')
        tools = list(answer.get('tools') or []) if isinstance(answer, dict) and answer.get('tools') else ([tool] if tool else [])
        tool_parts = [{'type': 'tool_use', 'id': 'tool_journey' if i == 0 else f'tool_journey_{i}', **x}
                      for i, x in enumerate(tools)]
        content = [{'type': 'text', 'text': text}] + tool_parts
        stop = 'tool_use' if tools else 'end_turn'
        rid = 'msg_fake_' + uuid.uuid4().hex[:16]
        usage = {'input_tokens': self.billed_input, 'output_tokens': max(1, len(text) // 4), 'cache_creation_input_tokens': 0,
                 'cache_read_input_tokens': 0}
        if not body.get('stream'):
            return httpx.Response(200, json={'id': rid, 'type': 'message', 'role': 'assistant', 'model': body.get('model'),
                                             'content': content, 'stop_reason': stop,
                                             'usage': usage}, headers={'request-id': 'req_' + rid})
        n = max(1, min(self.pieces, len(text)))
        size = -(-len(text) // n)
        parts = [text[i:i + size] for i in range(0, len(text), size)]

        def frame(kind: str, data: dict) -> bytes:
            return f'event: {kind}\ndata: {json.dumps(data)}\n\n'.encode()
        frames = [frame('message_start', {'type': 'message_start', 'message': {
            'id': rid, 'type': 'message', 'role': 'assistant', 'model': body.get('model'), 'content': [],
            'stop_reason': None, 'usage': {**usage, 'output_tokens': 1}}}),
            frame('content_block_start', {'type': 'content_block_start', 'index': 0,
                                          'content_block': {'type': 'text', 'text': ''}})]
        frames += [frame('content_block_delta', {'type': 'content_block_delta', 'index': 0,
                                                 'delta': {'type': 'text_delta', 'text': p}}) for p in parts]
        frames += [frame('content_block_stop', {'type': 'content_block_stop', 'index': 0})]
        for i, part in enumerate(tool_parts, start=1):
            frames += [frame('content_block_start', {'type': 'content_block_start', 'index': i,
                       'content_block': {**part, 'input': {}}}),
                       frame('content_block_delta', {'type': 'content_block_delta', 'index': i,
                       'delta': {'type': 'input_json_delta', 'partial_json': json.dumps(part['input'])}}),
                       frame('content_block_stop', {'type': 'content_block_stop', 'index': i})]
        frames += [
                   frame('message_delta', {'type': 'message_delta', 'delta': {'stop_reason': stop,
                                                                             'stop_sequence': None}, 'usage': usage}),
                   frame('message_stop', {'type': 'message_stop'})]
        return httpx.Response(200, headers={'content-type': 'text/event-stream', 'request-id': 'req_' + rid},
                              stream=_Events(frames, self.delay, self.first_delay, self))

    def client(self, **_):
        return httpx.AsyncClient(transport=httpx.MockTransport(self))

    @contextmanager
    def installed(self):
        from services import provider_http
        real = provider_http.get
        provider_http.get = self.client
        try:
            yield self
        finally:
            provider_http.get = real


def _parts(body: dict) -> list:
    return [p for m in body.get('messages') or [] if isinstance(m.get('content'), list)
            for p in m['content'] if isinstance(p, dict)]


def tool_result_text(body: dict) -> str:
    """What the model was given back by its tools in this request (the newest message's tool results)."""
    last = (body.get('messages') or [{}])[-1].get('content')
    out = []
    for p in last if isinstance(last, list) else []:
        if isinstance(p, dict) and p.get('type') == 'tool_result':
            content = p.get('content')
            out.append(content if isinstance(content, str) else
                       ''.join(x.get('text', '') for x in content or [] if isinstance(x, dict)))
    return '\n'.join(out)


def context_text(body: dict) -> str:
    """The newest <context> block Kalmex wrote for the model in this request (the turn's state, not the person's)."""
    found = [str(p.get('text', '')) for p in _parts(body) if p.get('type') == 'text'
             and str(p.get('text', '')).lstrip().startswith('<context>')]
    return found[-1] if found else ''


# ---- a model that reads the mailbox (feature 5.1 on the one brain)
MAIL_ASK = re.compile(r'\b(e-?mails?|mail|inbox)\b|מייל|דואר', re.I)


def given(call: dict) -> list[str]:
    """The facts the model was given in this request: the reason of a read that could not be done (its tool result)
    and the connected accounts that need attention (the turn's context block)."""
    facts = []
    for line in (call.get('tool_result_text') or '').splitlines():
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict) and data.get('available') is False and data.get('reason'):
            facts.append(str(data['reason']))
    context = call.get('context') or ''
    if '{' in context:
        info = json.loads(context[context.index('{'):context.rindex('}') + 1])
        facts += [a['fact'] for a in (info.get('connections_needing_attention') or {}).get('accounts', [])]
    return list(dict.fromkeys(facts))


def written_from_given(call: dict) -> str:
    """The answer after the mail read, written only from what the model was given."""
    facts = given(call)
    if facts:
        return ' '.join(facts)
    found = re.findall(r'"subject": "([^"]*)"', call.get('tool_result_text') or '')
    return f'Your inbox has {len(found)} messages.' if found else 'Your inbox has no messages I could see.'


def business_with_a_key(s, name: str = 'Chat business'):
    """An owner, a business holding a (fake) Anthropic key in its vault, its model lists read once."""
    owner, ws = s.owner_with_workspace(name)
    give_a_key(s, owner, ws)
    return owner, ws


def give_a_key(s, owner, ws):
    """The business holds a (fake) Anthropic key in its vault and has read its model lists once."""
    r = s.call('PUT', '/workspace/connections', owner.token, ws, json={'values': KEYS})
    assert r.status_code == 200, r.text
    fake = StreamingProvider()
    with fake.installed():
        r = s.call('GET', '/ai/models', owner.token, ws)
        assert r.status_code == 200, r.text


def flag_on(s, key: str, *workspaces):
    """A feature flag on for these businesses only (other tests of the run are not touched)."""
    import psycopg
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute('insert into public.kalmex_feature_flags (key, description) values (%s, %s) on conflict (key) do nothing',
                  (key, f'{key} (tests)'))
        for ws in workspaces:
            c.execute('insert into public.kalmex_flag_workspaces (flag_key, workspace_id, is_on) values (%s, %s, true) '
                      'on conflict (flag_key, workspace_id) do update set is_on = true', (key, ws))
    from services import feature_flags
    feature_flags.store.refresh_now()


def flag_off(s, key: str, *workspaces):
    """A feature flag off for these businesses only: for an operator switch (feature_flags.OPERATOR_SWITCHES, on
    without a row) this is the operator's off switch for one business."""
    import psycopg
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute('insert into public.kalmex_feature_flags (key, description) values (%s, %s) on conflict (key) do nothing',
                  (key, f'{key} (tests)'))
        for ws in workspaces:
            c.execute('insert into public.kalmex_flag_workspaces (flag_key, workspace_id, is_on) values (%s, %s, false) '
                      'on conflict (flag_key, workspace_id) do update set is_on = false', (key, ws))
    from services import feature_flags
    feature_flags.store.refresh_now()


def read_events(response) -> list[dict]:
    """Every event of a server-sent event stream (httpx streaming response), until it ends."""
    events, buffer = [], ''
    for chunk in response.iter_text():
        buffer += chunk
        while '\n\n' in buffer:
            frame, buffer = buffer.split('\n\n', 1)
            data = '\n'.join(line[5:].lstrip() for line in frame.splitlines() if line.startswith('data:'))
            if data:
                events.append(json.loads(data))
    return events


def apply_text(shown: str, event: dict) -> str:
    """What the page does with one text event: add only what lies beyond what it already shows."""
    at, text = int(event.get('at', len(shown))), event.get('text', '')
    if at > len(shown):
        raise AssertionError(f'a gap: the event starts at {at}, the page shows {len(shown)} characters')
    return shown + text[len(shown) - at:]
