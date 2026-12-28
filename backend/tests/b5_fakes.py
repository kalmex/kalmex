"""Fakes for B5 (docs/evidence/b5/DESIGN.md revision 1, ACCEPTANCE.md): the conversation model's provider at the HTTP
level, enforcing the provider rules of CONTRACT 18.15 item 1 so that a wrong wire fails here as it would in production.

`FrontFake` answers the Anthropic Messages API the way the provider streams a turn:
`message_start`, then per block `content_block_start` (a tool block names its tool first), the block's deltas,
`content_block_stop`, then `message_delta` with the stop reason and the usage, and `message_stop`.

The provider rules it enforces (REVIEW.md section 1; CONTRACT 18.15 item 1; the local Claude API reference
`shared/tool-use-concepts.md` "Eager input streaming", `shared/model-migration.md` "Migrating to Claude Sonnet 5.5"):
- tool input is BUFFERED per top-level parameter: each value arrives whole, once it is complete, unless the tool
  definition carries `"eager_input_streaming": true` (then it arrives in small pieces as it is generated);
- `thinking: {"type": "disabled"}` is a 400 on `claude-sonnet-5-5`;
- `tool_choice` `any` or `tool` is a 400 on `claude-sonnet-5-5` (Haiku 5.5 accepts it, then starts with the tool
  call and no thinking block);
- `thinking: {"type": "between_tools"}` is a 400 on any model but `claude-sonnet-5-5`, with any other field beside
  `type`, or with an effort above `high`;
- a missing `output_config.effort` means `high` (the default); adaptive thinking above effort `low` puts a thinking
  block first; at effort `low` the recorded real shapes decide (X5: a thinking block on 10 of 171 calls), so a block
  comes only from the script or the shapes mode;
- an omitted `thinking` field means adaptive thinking on Sonnet 5.5, Haiku 5.5 and Opus 5.5 (thinking is on by
  default there: the reference, "Migrating to Claude Haiku 5.5" and Sonnet 5.5 breaking change 1), so a body that
  forgets `thinking` gets a thinking block first (review 2, section 4 item 1); a forced tool choice skips it;
- with `between_tools`, the model writes a progress note (a `thinking` block) before a lookup tool call, and the
  history-editing check holds (Sonnet 5.5 breaking change 3, Haiku 5.5 breaking change 5): a request that sends
  back an assistant turn holding a thinking block this fake produced must send that turn unchanged (the thinking
  block with its text and signature, the tool calls) after the system, the tools and the earlier messages exactly
  as they were when the block was produced, else 400 (review 2, section 4 item 2);
- cache marks (the reference, prompt-caching.md): at most 4 breakpoints (the top-level automatic mark takes one),
  and a 1 h mark after a 5 min mark in render order (tools, system, messages) is a 400 (review 2, section 4 item 3);
- a beta header is recorded (the old fine-grained streaming header must not be sent).

Every answer is scripted by a function of the call (whether tool results came back, the tools offered, the call's
number), so a test says what the model does as behaviour, never as text matched on the person's words. The replies
are the real model's shapes: the default reply is plain text with stop `end_turn`; an act
is one flat tool block whose `say` holds the words; `shaped(script)` lays a script's replies into the recorded shapes
of tests/data/front_shapes.json (notes before an act, thinking blocks, an act ending `end_turn`) at their recorded
rates; a meta-test (tests/test_b5_front_real.py) fails a fake that always returns a tool or never writes notes.

Nothing here reaches a network: the transport is httpx.MockTransport, handed to the code under test as its HTTP client
(`FrontFake.client()`). No key is real.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import threading
import time
import uuid
from pathlib import Path

import httpx

TEST_KEY = 'sk-ant-test-b5-not-a-key'
SONNET = 'claude-sonnet-5-5'
EFFORT_ORDER = ('low', 'medium', 'high', 'xhigh', 'max')
ADAPTIVE_BY_DEFAULT = ('claude-sonnet-5-5', 'claude-haiku-5-5', 'claude-opus-5-5')   # an omitted thinking = adaptive
INSTANT_NAMES = ('lookup_ability', 'calculate', 'look', 'recall')
MAX_MARKS = 4


def frame(kind: str, data: dict) -> bytes:
    return f'event: {kind}\ndata: {json.dumps(data)}\n\n'.encode()


class _Paced(httpx.AsyncByteStream):
    def __init__(self, frames: list[tuple[float, bytes]], sent: list | None = None):
        self.frames, self.sent = frames, sent

    async def __aiter__(self):
        for delay, f in self.frames:
            if delay:
                await asyncio.sleep(delay)
            if self.sent is not None:
                self.sent.append((time.monotonic(), f))     # when each frame left the fake (timing tests)
            yield f

    async def aclose(self):
        pass


# ------------------------------------------------------------------ blocks a script returns

def tool(name: str, args: dict, *, raw: str | None = None, cut: int | None = None, then: str | None = None) -> dict:
    """One tool block. `raw`: the exact JSON text streamed (a broken or reordered input); default `args` in order.
    `cut`: stream only the first `cut` characters, then `then`: 'error' (an SSE error event, overloaded),
    'max_tokens', 'refusal' or 'end_turn' (the message ends with that stop reason). `then` alone: the whole input,
    then that stop (an act ending with end_turn)."""
    if name == 'draft' and raw is None:
        args = {'commitments': [], **args}
    raw = raw if raw is not None else json.dumps(args)
    return {'type': 'tool_use', 'name': name, 'args': args, 'raw': raw,
            'cut': len(raw) if cut is None and then else cut, 'then': then}


def text(words: str, *, cut: int | None = None, then: str | None = None) -> dict:
    """A text block. `cut`: stream only the first `cut` characters, then `then` as for a tool block (`then` alone:
    the whole text, then that stop)."""
    return {'type': 'text', 'text': words, 'cut': len(words) if cut is None and then else cut, 'then': then}


def thinking(seconds: float, words: str = 'Considering the request.') -> dict:
    """A thinking block the model spends `seconds` on (its text is never shown)."""
    return {'type': 'thinking', 'seconds': seconds, 'text': words}


ORDER = {  # the flat property order of Design 2 (8.5 item 4, M2): delegate says first, the other acts say last
    'ask': ('title', 'fields', 'say'), 'cannot': ('ability_key', 'say'), 'control': ('action', 'target', 'text', 'say'),
    'delegate': ('say', 'mode', 'title', 'brief', 'acts', 'needs'), 'draft': ('reads', 'for', 'text', 'say')}
DEFAULT_ANSWER = 'Hello there. This is a plain answer.'


def act(name: str, *, say: str = 'Hello there.', cut=None, then=None, **fields) -> dict:
    """An act tool block (ask, cannot, control, delegate) with its flat input in ORDER."""
    values = {'say': say, **fields}
    args = {k: values[k] for k in ORDER.get(name, ()) if k in values}
    args.update({k: v for k, v in values.items() if k not in args})
    return tool(name, args, cut=cut, then=then)


def outcome(name: str, *, basis: str | None = None, say: str = 'Hello there.', cut=None, then=None, **obj) -> dict:
    """A reply of the outcome `name` in the real model's shape: `answer` is plain text (the reply itself, stop
    end_turn); an act is its flat tool block (the earlier nested objects form, cannot, control, delegate are laid
    flat; reason_code and basis are not the model's any more and are dropped)."""
    del basis
    if name == 'answer':
        return text(say, cut=cut, then=then)
    flat = {}
    for key, value in obj.items():
        if key in ('form', 'cannot', 'control', 'delegate') and isinstance(value, dict):
            flat.update({k: v for k, v in value.items() if k not in ('reason_code', 'for_tool')})
        else:
            flat[key] = value
    return act(name, say=say, cut=cut, then=then, **flat)


# ------------------------------------------------------------------ reading a request body

def newest_words(body: dict) -> str:
    last = (body.get('messages') or [{}])[-1].get('content')
    if isinstance(last, str):
        return last
    for part in last or []:
        if isinstance(part, dict) and part.get('type') == 'text' and not str(part.get('text', '')).lstrip().startswith(
                ('<context>', '<memory>', '<outside_content')):
            return part.get('text', '')
    return ''


def has_tool_results(body: dict) -> bool:
    last = (body.get('messages') or [{}])[-1].get('content')
    return isinstance(last, list) and any(isinstance(p, dict) and p.get('type') == 'tool_result' for p in last)


def provider_refusal(body: dict, headers: dict) -> str | None:
    """The 400 the provider gives this body, or None."""
    model = body.get('model')
    th = body.get('thinking')
    effort = (body.get('output_config') or {}).get('effort') or 'high'
    choice = (body.get('tool_choice') or {}).get('type', 'auto')
    if isinstance(th, dict) and th.get('type') == 'disabled' and model == SONNET:
        return 'thinking.disabled is not supported on claude-sonnet-5-5; use between_tools'
    if isinstance(th, dict) and th.get('type') == 'between_tools':
        if model != SONNET:
            return f'thinking.between_tools is not supported on {model}'
        if set(th) != {'type'}:
            return 'thinking.between_tools takes no other field'
        if effort not in EFFORT_ORDER[:3]:
            return 'thinking.between_tools needs effort high or below'
    if choice in ('any', 'tool') and model == SONNET:
        return 'tool_choice any/tool is not supported on claude-sonnet-5-5'
    if any(t.get('eager_input_streaming') not in (None, True) for t in body.get('tools') or []):
        return 'eager_input_streaming must be true when present'
    ttls = cache_marks(body)
    if len(ttls) > MAX_MARKS:
        return f'A maximum of {MAX_MARKS} blocks with cache_control may be provided. Found {len(ttls)}.'
    if '5m' in ttls and '1h' in ttls[ttls.index('5m'):]:
        return 'a ttl="1h" cache_control block must not come after a ttl="5m" cache_control block'
    return None


def cache_marks(body: dict) -> list[str]:
    """The TTL of every cache breakpoint in render order (tools, system, messages, then the top-level automatic mark,
    which lands on the last block)."""
    ttls = []
    for t in body.get('tools') or []:
        if isinstance(t, dict) and t.get('cache_control'):
            ttls.append(t['cache_control'].get('ttl', '5m'))
    system = body.get('system')
    for b in system if isinstance(system, list) else []:
        if isinstance(b, dict) and b.get('cache_control'):
            ttls.append(b['cache_control'].get('ttl', '5m'))
    for m in body.get('messages') or []:
        for p in m.get('content') if isinstance(m.get('content'), list) else []:
            if isinstance(p, dict) and p.get('cache_control'):
                ttls.append(p['cache_control'].get('ttl', '5m'))
    if isinstance(body.get('cache_control'), dict):
        ttls.append(body['cache_control'].get('ttl', '5m'))
    return ttls


def _canon(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False)


def _prefix_hash(body: dict, upto: int) -> str:
    """What the history-editing check compares: the system, the tools and every message before position `upto`."""
    return hashlib.sha256(_canon({'system': body.get('system'), 'tools': body.get('tools'),
                                  'messages': (body.get('messages') or [])[:upto]}).encode()).hexdigest()


def _turn_view(content: list) -> list:
    """An assistant turn as the history check reads it: thinking blocks whole (text and signature), tool calls by
    id, name and input, text by its words."""
    out = []
    for b in content or []:
        if not isinstance(b, dict):
            continue
        if b.get('type') in ('thinking', 'redacted_thinking'):
            out.append({k: b.get(k) for k in ('type', 'thinking', 'signature', 'data') if k in b})
        elif b.get('type') == 'tool_use':
            out.append({'type': 'tool_use', 'id': b.get('id'), 'name': b.get('name'), 'input': b.get('input')})
        elif b.get('type') == 'text':
            out.append({'type': 'text', 'text': b.get('text')})
    return out


def _value_ends(raw: str) -> list[int]:
    """Indexes just after each complete top-level value of a JSON object text, with its comma (where a buffered
    parameter is sent whole)."""
    ends, depth, in_str, esc = [], 0, False, False
    for i, ch in enumerate(raw):
        if in_str:
            if esc:
                esc = False
            elif ch == '\\':
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch in '{[':
            depth += 1
        elif ch in '}]':
            depth -= 1
            if depth == 0:
                ends.append(i + 1)
        elif ch == ',' and depth == 1:
            ends.append(i + 1)
    return ends


def keyed(block: dict, body: dict) -> dict:
    """A scripted block as the model writes it: a test's ordinal placeholders inside
    references ("{{c1}}") become the ids of the request it was sent, in order of first appearance (tests/figure_ids)."""
    from tests import figure_ids
    sent = json.dumps(body, ensure_ascii=False)
    if block.get('type') == 'text':
        new = figure_ids.refs(block['text'], sent)
        if block.get('cut') == len(block['text']):
            block['cut'] = len(new)
        block['text'] = new
    elif block.get('type') == 'tool_use':
        full = block.get('cut') == len(block['raw'])
        block['raw'] = figure_ids.refs(block['raw'], sent)
        block['args'] = json.loads(figure_ids.refs(json.dumps(block['args']), sent))
        if full:
            block['cut'] = len(block['raw'])
    return block


class FrontFake:
    """The conversation model's provider. `script(call) -> list of blocks` (tool(), text(), thinking(), outcome());
    or an int HTTP status for an error answer; or 'hang' (never answers). `first_token`: seconds before the first
    block (a number or a function of the call); `piece` characters per delta and `pace` seconds between pieces
    (generation speed: a buffered parameter is sent once all its pieces were generated); `adaptive_think` seconds of
    the thinking block adaptive thinking adds at effort low (doubled above low)."""

    def __init__(self, script=None, *, first_token: float = 0.05, piece: int = 8, pace: float = 0.005,
                 usage: dict | None = None, adaptive_think: float = 0.3, keep_bodies: bool = True):
        self.script = script or (lambda call: [text(DEFAULT_ANSWER)])
        self.keep_bodies = keep_bodies          # False: a call's body is dropped once answered (long probe runs)
        self.first_token, self.piece, self.pace = first_token, piece, pace
        self.adaptive_think = adaptive_think
        self.usage = usage or {'input_tokens': 40, 'output_tokens': 60, 'cache_read_input_tokens': 5000,
                               'cache_creation_input_tokens': 0}
        self.calls: list[dict] = []
        self.refused: list[dict] = []
        self.produced: dict[str, dict] = {}     # tool_use id -> the turn it came in and the prefix it was made after
        self.lock = threading.Lock()
        self.sent: list = []                    # (monotonic time, SSE frame) as each frame left the fake

    def _history_refusal(self, body: dict) -> str | None:
        """The history-editing check (the reference, Sonnet 5.5 breaking change 3): an assistant turn holding a
        thinking block this fake produced must come back unchanged, after an unchanged system, tools and earlier
        messages."""
        for k, m in enumerate(body.get('messages') or []):
            if m.get('role') != 'assistant' or not isinstance(m.get('content'), list):
                continue
            ids = [p.get('id') for p in m['content'] if isinstance(p, dict) and p.get('type') == 'tool_use']
            with self.lock:
                rec = next((self.produced[i] for i in ids if i in self.produced), None)
            if rec is None:
                continue
            if _turn_view(m['content']) != rec['turn']:
                return f'messages.{k}: thinking blocks must be passed back unchanged with the rest of the turn'
            if _prefix_hash(body, k) != rec['prefix']:
                return (f'messages.{k}: the system prompt, the tools or an earlier message changed since this '
                        'thinking block was produced (history-editing check)')
        return None

    def _call(self, request: httpx.Request) -> dict:
        body = json.loads(request.content or b'{}')
        with self.lock:
            n = len(self.calls) + 1
        return {'n': n, 'body': body, 'model': body.get('model'), 'words': newest_words(body),
                'tool_results': has_tool_results(body), 'tools': [t.get('name') for t in body.get('tools') or []],
                'eager': {t.get('name'): bool(t.get('eager_input_streaming')) for t in body.get('tools') or []},
                'thinking': body.get('thinking'), 'effort': (body.get('output_config') or {}).get('effort'),
                'tool_choice': (body.get('tool_choice') or {}).get('type', 'auto'),
                'stream': bool(body.get('stream')), 'at': time.time(), 'mono': time.monotonic(),
                'bytes': request.content or b'', 'headers': dict(request.headers)}

    async def handle(self, request: httpx.Request) -> httpx.Response:
        call = self._call(request)
        refusal = provider_refusal(call['body'], call['headers']) or self._history_refusal(call['body'])
        with self.lock:
            self.calls.append(call)
            if refusal:
                self.refused.append({'n': call['n'], 'why': refusal})
        if refusal:
            return httpx.Response(400, json={'type': 'error', 'error': {'type': 'invalid_request_error',
                                                                        'message': refusal}})
        answer = self.script(call)
        if answer == 'hang':
            await asyncio.sleep(3600)
        if isinstance(answer, int):
            kind = {429: 'rate_limit_error', 529: 'overloaded_error', 500: 'api_error'}.get(answer, 'api_error')
            return httpx.Response(answer, json={'type': 'error', 'error': {'type': kind, 'message': 'fake'}},
                                  headers={'request-id': 'req_fake'})
        answer = [keyed(dict(b), call['body']) for b in answer]
        th = call['thinking'] or {}
        forced = call['tool_choice'] in ('any', 'tool')
        omitted = 'thinking' not in call['body'] and call['model'] in ADAPTIVE_BY_DEFAULT
        above_low = th.get('type') == 'adaptive' and (call['effort'] or 'high') != 'low'
        if (omitted or above_low) and not forced and not any(b['type'] == 'thinking' for b in answer):
            answer.insert(0, thinking(self.adaptive_think * (1 if (call['effort'] or 'high') == 'low' else 2)))
        if th.get('type') == 'between_tools':          # a progress note before a lookup call, passed back later
            at = next((i for i, b in enumerate(answer) if b['type'] == 'tool_use' and b['name'] in INSTANT_NAMES),
                      None)
            if at is not None and (at == 0 or answer[at - 1]['type'] != 'thinking'):
                answer.insert(at, thinking(0.0, 'Checking that first.'))
        tag = uuid.uuid4().hex[:8]
        for i, b in enumerate(answer):
            if b['type'] == 'tool_use':
                b['id'] = f'toolu_{i}_{tag}'
            elif b['type'] == 'thinking':
                b['signature'] = f'sig-{tag}-{i}'
        if any(b['type'] == 'thinking' for b in answer):
            turn = _turn_view([{'type': 'thinking', 'thinking': b['text'], 'signature': b['signature']}
                               if b['type'] == 'thinking' else {'type': 'text', 'text': b['text']}
                               if b['type'] == 'text' else {'type': 'tool_use', 'id': b['id'], 'name': b['name'],
                                                            'input': b['args']} for b in answer])
            prefix = _prefix_hash(call['body'], len(call['body'].get('messages') or []))
            with self.lock:
                for b in answer:
                    if b['type'] == 'tool_use':
                        self.produced[b['id']] = {'turn': turn, 'prefix': prefix}
        frames = self._frames(call, answer)
        if not self.keep_bodies:
            call['body'], call['bytes'] = None, b''
        if not call['stream']:
            content = [{'type': 'text', 'text': b['text']} if b['type'] == 'text' else
                       {'type': 'tool_use', 'id': b['id'], 'name': b['name'], 'input': b['args']}
                       for b in answer if b['type'] in ('text', 'tool_use')]
            stop = next((b['then'] for b in answer if b.get('cut') is not None and b.get('then')), None) or (
                'tool_use' if any(b['type'] == 'tool_use' for b in answer) else 'end_turn')
            return httpx.Response(200, json={'id': 'msg_fake', 'type': 'message', 'role': 'assistant',
                                             'model': call['model'], 'content': content, 'stop_reason': stop,
                                             'usage': self.usage})
        return httpx.Response(200, headers={'content-type': 'text/event-stream', 'request-id': 'req_fake'},
                              stream=_Paced(frames, self.sent))

    def _frames(self, call: dict, answer: list) -> list[tuple[float, bytes]]:
        rid = 'msg_fake_' + uuid.uuid4().hex[:12]
        frames: list[tuple[float, bytes]] = [(0, frame('message_start', {'type': 'message_start', 'message': {
            'id': rid, 'type': 'message', 'role': 'assistant', 'model': call['model'], 'content': [],
            'stop_reason': None, 'usage': {**self.usage, 'output_tokens': 1}}}))]
        ft = self.first_token(call) if callable(self.first_token) else self.first_token
        delay = ft
        stop, end_stop = 'end_turn', None
        for i, block in enumerate(answer):
            if block['type'] == 'thinking':
                frames.append((delay, frame('content_block_start', {'type': 'content_block_start', 'index': i,
                                                                    'content_block': {'type': 'thinking',
                                                                                      'thinking': ''}})))
                frames.append((block['seconds'], frame('content_block_delta', {
                    'type': 'content_block_delta', 'index': i, 'delta': {'type': 'thinking_delta',
                                                                         'thinking': block['text']}})))
                frames.append((0, frame('content_block_delta', {'type': 'content_block_delta', 'index': i, 'delta': {
                    'type': 'signature_delta', 'signature': block.get('signature') or 'sig-' + uuid.uuid4().hex[:8]}})))
            elif block['type'] == 'text':
                frames.append((delay, frame('content_block_start', {'type': 'content_block_start', 'index': i,
                                                                    'content_block': {'type': 'text', 'text': ''}})))
                words = block['text'] if block.get('cut') is None else block['text'][:block['cut']]
                for j in range(0, len(words), self.piece):
                    frames.append((self.pace, frame('content_block_delta', {'type': 'content_block_delta', 'index': i,
                                  'delta': {'type': 'text_delta', 'text': words[j:j + self.piece]}})))
                if block.get('cut') is not None:
                    if block.get('then') == 'error':
                        frames.append((0, frame('error', {'type': 'error', 'error': {'type': 'overloaded_error',
                                                                                    'message': 'fake'}})))
                        return frames
                    end_stop = block.get('then') or 'max_tokens'
            else:
                stop = 'tool_use'
                frames.append((delay, frame('content_block_start', {'type': 'content_block_start', 'index': i,
                               'content_block': {'type': 'tool_use', 'id': block.get('id') or f'toolu_{i}_{rid[-6:]}',
                                                 'name': block['name'], 'input': {}}})))
                raw = block['raw'] if block.get('cut') is None else block['raw'][:block['cut']]
                eager = call['eager'].get(block['name'], False)
                for piece_delay, part in self._pieces(raw, eager):
                    frames.append((piece_delay, frame('content_block_delta', {
                        'type': 'content_block_delta', 'index': i,
                        'delta': {'type': 'input_json_delta', 'partial_json': part}})))
                if block.get('cut') is not None:
                    if block.get('then') == 'error':
                        frames.append((0, frame('error', {'type': 'error', 'error': {'type': 'overloaded_error',
                                                                                    'message': 'fake'}})))
                        return frames
                    end_stop = block.get('then') or 'max_tokens'
            delay = 0
            frames.append((0, frame('content_block_stop', {'type': 'content_block_stop', 'index': i})))
        stop = end_stop or stop         # a cut block's stop (end_turn on a whole act, max_tokens, refusal) holds
        frames += [(0, frame('message_delta', {'type': 'message_delta', 'delta': {'stop_reason': stop,
                                                                               'stop_sequence': None},
                                               'usage': self.usage})),
                   (0, frame('message_stop', {'type': 'message_stop'}))]
        return frames

    def _pieces(self, raw: str, eager: bool) -> list[tuple[float, str]]:
        steps = [raw[j:j + self.piece] for j in range(0, len(raw), self.piece)]
        if eager:
            return [(self.pace, s) for s in steps]
        out, start = [], 0
        for end in _value_ends(raw) + [len(raw)]:      # buffered: each top-level value whole, once generated
            if end <= start:
                continue
            out.append((self.pace * -(-(end - start) // self.piece), raw[start:end]))
            start = end
        return out

    def client(self, **_):
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handle), timeout=60)


# ------------------------------------------------------------------ the recorded shapes (Design 2, X5)

SHAPES_FILE = Path(__file__).resolve().with_name('data') / 'front_shapes.json'
NOTE_SENTENCE = 'Checking the list first.'


def shapes(setting: str = 'adaptive') -> dict:
    """The recorded shapes of one thinking setting of the fixed model (tests/data/front_shapes.json)."""
    return json.loads(SHAPES_FILE.read_text(encoding='utf-8'))['settings'][setting]


def _category(row: dict) -> str:
    """A recorded call's category: `answer` (text, no tool) or the name of its first tool."""
    return row['tools'][0] if row['tools'] else 'answer'


class _Rotation:
    """The recorded rows of one category, handed out in a fixed smooth rotation so that every run of n calls follows
    the recorded counts as closely as n allows (no randomness: a test reads the same shapes every time)."""

    def __init__(self, rows: list[dict]):
        self.rows, self.weight = rows, [r['count'] for r in rows]
        self.current = [0] * len(rows)
        self.total = sum(self.weight)

    def next(self) -> dict:
        for i, w in enumerate(self.weight):
            self.current[i] += w
        best = max(range(len(self.rows)), key=lambda i: self.current[i])
        self.current[best] -= self.total
        return self.rows[best]


def note(sentences: int) -> str:
    """A note of the model's (words beside a tool) of `sentences` sentences."""
    return ' '.join([NOTE_SENTENCE] * max(1, int(sentences)))


def shaped(script, setting: str = 'adaptive'):
    """`script` with each one-block reply laid into a recorded shape of `setting` (tests/data/front_shapes.json): the
    thinking block and the notes before an act (with their recorded sentence counts), an act ending with stop
    `end_turn`, a thinking block before a text answer, at their recorded rates per category (answer, each act, each
    lookup; first calls apart from calls after a lookup round). A reply of more than one block, an error status or
    'hang' is passed as it is."""
    data = shapes(setting)
    rotations: dict = {}
    for phase in ('first_calls', 'later_calls'):
        groups: dict = {}
        for row in data[phase]:
            groups.setdefault(_category(row), []).append(row)
        for cat, rows in groups.items():
            rotations[(phase, cat)] = _Rotation(rows)
    lock = threading.Lock()

    def wrapped(call):
        got = script(call)
        if not isinstance(got, list) or len(got) != 1 or got[0]['type'] not in ('text', 'tool_use'):
            return got
        main = dict(got[0])
        cat = main['name'] if main['type'] == 'tool_use' else 'answer'
        rotation = rotations.get(('later_calls' if call['tool_results'] else 'first_calls', cat))
        if rotation is None:
            return got
        with lock:
            row = rotation.next()
        out = []
        for b in row['blocks'][:-1]:
            if b[0] == 'thinking':
                out.append(thinking(0.0, 'Weighing the reply.'))
            elif b[0] == 'text':
                out.append(text(note(b[1] if len(b) > 1 else 1)))
        if main['type'] == 'tool_use' and row['stop'] == 'end_turn' and main.get('cut') is None:
            main.update(cut=len(main['raw']), then='end_turn')
        return out + [main]
    wrapped.setting = setting
    return wrapped


# ------------------------------------------------------------------ a model for the probe's own run against this fake

PROBE_LOOKUPS = {'calculate': ('calculate', {'expression': '17 * 2340 / 100'}),
                 'look': ('look', {'item': 'work.items', 'op': 'one', 'of': '1'})}
PROBE_ACTS = {'ask': {'title': 'Who is it for?', 'fields': [{'key': 'recipient', 'label': 'Recipient', 'kind': 'person',
                                                             'required': True}], 'say': 'Who should it go to?'},
              'cannot': {'ability_key': 'make_picture', 'say': 'Kalmex cannot make pictures yet. It is planned.'},
              'control': {'action': 'stop', 'target': 1, 'say': 'Stopped item 1.'},
              'delegate': {'say': 'Kalmex will look into it in the background.', 'mode': 'think', 'title': 'Prices',
                           'brief': 'Think about prices', 'acts': []}}
PROBE_ANSWER = 'Here it is. ' + 'More words follow here. ' * 6


def _asked(body: dict) -> str:
    """The person's newest words in a request: the last user text that is not a context or outside block (a lookup
    round's second call ends with tool results, so the words sit one user turn earlier)."""
    for m in reversed(body.get('messages') or []):
        if m.get('role') != 'user':
            continue
        words = newest_words({'messages': [m]})
        if words:
            return words
    return ''


def probe_model(rows: list[dict]):
    """A well-behaved model for the speed probe's scripted requests (`speed_probe.scripted()`), in the real model's
    shapes: the row's expected outcome (plain text for an answer, the act's flat tool otherwise), a lookup first where
    the row names one, then plain text. Behaviour chosen by the request's row, never by matching the person's words."""
    by_words = {r['words']: r for r in rows}

    def script(call):
        case = by_words.get(_asked(call['body']))
        expect = case['expect'] if case else 'answer'
        if case and case.get('lookup') and not call['tool_results']:
            name, args = PROBE_LOOKUPS[case['lookup'] if isinstance(case['lookup'], str) else 'calculate']
            return [tool(name, args)]
        if expect == 'answer' or call['tool_results']:
            return [text(PROBE_ANSWER.strip())]
        return [act(expect, **PROBE_ACTS[expect])]
    return script
