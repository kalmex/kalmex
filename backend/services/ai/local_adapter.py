"""A model on the owner's own computer through any OpenAI-compatible server (POST {address}/chat/completions),
streamed or not, with tool calls.

Ollama, llama.cpp server and vLLM all speak this interface (https://docs.ollama.com/api/openai-compatibility).
The adapter only translates, like the others (services/ai/base.py); services/ai/local_models.py checks the
address, refuses cloud models and writes the usage ledger row before services/ai/client.py sends anything.

Model ids carry the prefix 'local:' inside Kalmex (the catalog's id_prefixes for the provider 'local'); the
server is sent the name without it ('local:qwen3:8b' goes out as 'qwen3:8b').
"""
from __future__ import annotations

import json
from contextvars import ContextVar
from typing import Any, Mapping

from services.ai.base import Adapter, StreamState, finish, load_event, ordered_user_parts, system_parts, tool_call
from services.ai.catalog import ModelInfo
from services.ai.errors import (BadRequestError, InputTooLongError, InvalidResponseError, ModelNotFoundError,
                                NotConfiguredError, RefusalError)
from services.ai.retry import retry_after_seconds
from services.ai.sealed import open_text
from services.ai.types import Image, Request, Response, StreamEvent, Text, ToolCall, ToolResult, Usage
from services.ai.wire import LineParser

PREFIX = 'local:'
# provider_options['local'] for a server that is Ollama (set by services/ai/local_models.py, never by a caller): the
# runtime, the context size the call asks for, how long the model stays loaded and the prompt size the caller sent
OLLAMA = 'ollama'
THINK_OPEN, THINK_CLOSE = '<think>', '</think>'
# a server that counts fewer prompt tokens than this share of what was sent cut the prompt: never an answer
CUT_SHARE = 0.6
FINISH = {'stop': 'stop', 'length': 'length', 'tool_calls': 'tool_calls', 'function_call': 'tool_calls'}
# set only by services/ai/local_models.py while it sends one call it checked and wrote in the ledger: any other
# code that asks for a local model (services.ai.complete with a 'local:' model) is refused before anything is sent
GATE: ContextVar[bool] = ContextVar('kalmex_local_gate', default=False)


def wire_name(model: str) -> str:
    """The name the local server knows: the Kalmex id without its prefix."""
    return model[len(PREFIX):] if model.startswith(PREFIX) else model


def kalmex_id(name: str) -> str:
    return name if name.startswith(PREFIX) else PREFIX + name


class LocalAdapter(Adapter):
    provider = 'local'

    def __init__(self, key: str, *, base_url: str | None = None):
        if not GATE.get():
            raise NotConfiguredError('a local model is called only through services/ai/local_models.py (the address '
                                     'check and the usage ledger row come first)', provider=self.provider)
        super().__init__(key, base_url=base_url)
        self.ollama: dict | None = None        # the options of an Ollama call, set by build

    def line_parser(self):
        return LineParser() if self.ollama is not None else super().line_parser()

    def _root(self) -> str:
        """The server's own address: the OpenAI-compatible address without its /v1."""
        return self.base_url[:-3] if self.base_url.endswith('/v1') else self.base_url

    def secrets(self) -> tuple:
        return (self._key,) if self._key else ()

    def build(self, request: Request, info: ModelInfo, *, stream: bool):
        options = dict(request.provider_options.get(self.provider, {}))
        if options.get('runtime') == OLLAMA:
            self.ollama = options
            return self._build_ollama(request, stream=stream, options=options)
        for own in ('runtime', 'num_ctx', 'keep_alive', 'expect_tokens', 'think'):
            options.pop(own, None)
        messages: list[dict] = []
        system = ''.join(p.text for p in system_parts(request))
        if system:
            messages.append({'role': 'system', 'content': system})
        for message in request.messages:
            if message.role == 'assistant':
                text = ''.join(open_text(p.text) for p in message.parts if isinstance(p, Text))
                calls = [{'id': p.id, 'type': 'function',
                          'function': {'name': p.name, 'arguments': json.dumps(self.wire_arguments(p), ensure_ascii=False)}}
                         for p in message.parts if isinstance(p, ToolCall)]
                for p in message.parts:
                    if not isinstance(p, (Text, ToolCall)):
                        raise self.error(BadRequestError, f'an assistant message cannot hold {type(p).__name__}')
                item: dict[str, Any] = {'role': 'assistant', 'content': text}
                if calls:
                    item['tool_calls'] = calls
                messages.append(item)
                continue
            content: list[dict] = []
            for part in ordered_user_parts(message):
                if isinstance(part, ToolResult):
                    messages.append({'role': 'tool', 'tool_call_id': part.call_id,
                                     'content': ('Error: ' if part.is_error else '') + part.content})
                elif isinstance(part, Text):
                    if part.text:
                        content.append({'type': 'text', 'text': part.text})
                elif isinstance(part, Image):
                    content.append({'type': 'image_url', 'image_url': {'url': f'data:{part.media_type};base64,{part.data}'}})
                else:
                    raise self.error(BadRequestError, f'a user message cannot hold {type(part).__name__}')
            if content:
                if all(c['type'] == 'text' for c in content):
                    messages.append({'role': 'user', 'content': ''.join(c['text'] for c in content)})
                else:
                    messages.append({'role': 'user', 'content': content})
        body: dict[str, Any] = {'model': wire_name(request.model), 'messages': messages,
                                'max_tokens': int(request.max_output_tokens), 'stream': bool(stream)}
        if stream:
            body['stream_options'] = {'include_usage': True}
        if request.tools:
            body['tools'] = [{'type': 'function', 'function': {'name': t.name, 'description': t.description,
                                                               'parameters': dict(t.parameters)}}
                             for t in request.tools]
            if request.tool_choice in ('none', 'required', 'auto'):
                body['tool_choice'] = request.tool_choice
            else:
                body['tool_choice'] = {'type': 'function', 'function': {'name': request.tool_choice}}
        if request.json_output is not None:
            body['response_format'] = {'type': 'json_object'}
        body.update(options)
        headers = {'content-type': 'application/json', 'accept': 'text/event-stream' if stream else 'application/json'}
        if self._key:
            headers['authorization'] = 'Bearer ' + self._key
        return self.base_url + '/chat/completions', headers, body

    def _build_ollama(self, request: Request, *, stream: bool, options: dict):
        """Ollama's own /api/chat: its /v1 endpoint cannot set the context size, and its default is smaller than the
        chat's prompt, so a prompt would be cut silently (measured 13 Dec 2026: 8,620 tokens). The call names num_ctx,
        switches thinking off and keeps the model loaded."""
        messages: list[dict] = []
        system = ''.join(p.text for p in system_parts(request))
        if system:
            messages.append({'role': 'system', 'content': system})
        for message in request.messages:
            if message.role == 'assistant':
                text = ''.join(open_text(p.text) for p in message.parts if isinstance(p, Text))
                calls = [{'function': {'name': p.name, 'arguments': self.wire_arguments(p)}}
                         for p in message.parts if isinstance(p, ToolCall)]
                item: dict[str, Any] = {'role': 'assistant', 'content': text}
                if calls:
                    item['tool_calls'] = calls
                messages.append(item)
                continue
            texts: list[str] = []
            images: list[str] = []
            for part in ordered_user_parts(message):
                if isinstance(part, ToolResult):
                    messages.append({'role': 'tool', 'tool_name': part.name,
                                     'content': ('Error: ' if part.is_error else '') + part.content})
                elif isinstance(part, Text):
                    if part.text:
                        texts.append(part.text)
                elif isinstance(part, Image):
                    images.append(part.data)
                else:
                    raise self.error(BadRequestError, f'a user message cannot hold {type(part).__name__}')
            if texts or images:
                item = {'role': 'user', 'content': ''.join(texts)}
                if images:
                    item['images'] = images
                messages.append(item)
        body: dict[str, Any] = {
            'model': wire_name(request.model), 'messages': messages, 'stream': bool(stream), 'think': bool(options.get('think')),
            'keep_alive': str(options.get('keep_alive') or '30m'),
            'options': {'num_ctx': int(options['num_ctx']), 'num_predict': int(request.max_output_tokens)}}
        if request.tools:
            body['tools'] = [{'type': 'function', 'function': {'name': t.name, 'description': t.description,
                                                               'parameters': dict(t.parameters)}}
                             for t in request.tools]
        if request.json_output is not None:
            body['format'] = 'json'
        headers = {'content-type': 'application/json', 'accept': 'application/x-ndjson' if stream else 'application/json'}
        if self._key:
            headers['authorization'] = 'Bearer ' + self._key
        return self._root() + '/api/chat', headers, body

    def _prompt_cut(self, prompt_tokens: int) -> bool:
        """The server counted clearly fewer prompt tokens than were sent (or filled the whole context): it cut the
        prompt, so whatever it wrote is not an answer to what was asked."""
        options = self.ollama or {}
        sent, window = int(options.get('expect_tokens') or 0), int(options.get('num_ctx') or 0)
        return bool(prompt_tokens and ((sent and prompt_tokens < CUT_SHARE * sent) or (window and prompt_tokens >= window - 8)))

    def _too_small(self):
        return self.error(InputTooLongError, 'the context of the model on this computer is too small for this request',
                          code='context_too_small')

    @staticmethod
    def usage(raw: Mapping[str, Any] | None) -> Usage:
        raw = dict(raw or {})
        return Usage(input_tokens=int(raw.get('prompt_tokens') or 0), output_tokens=int(raw.get('completion_tokens') or 0),
                     raw=raw)

    def parse(self, data: Mapping[str, Any], request: Request, info: ModelInfo) -> Response:
        if self.ollama is not None:
            return self._parse_ollama(data, request)
        choices = data.get('choices')
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise self.error(InvalidResponseError, 'the answer had no choice')
        choice = choices[0]
        message = choice.get('message') if isinstance(choice.get('message'), dict) else {}
        raw_reason = str(choice.get('finish_reason') or '')
        truncated = raw_reason == 'length'
        if raw_reason == 'content_filter' or message.get('refusal'):
            raise self.error(RefusalError, 'the model declined this request', code=raw_reason or 'refusal',
                             provider_message=str(message.get('refusal') or ''), category='refusal')
        calls = [tool_call(self, str(c.get('id') or f'call_{i}'), str((c.get('function') or {}).get('name') or ''),
                           (c.get('function') or {}).get('arguments'), truncated=truncated)
                 for i, c in enumerate(message.get('tool_calls') or []) if isinstance(c, dict)]
        return finish(self, request, id=str(data.get('id') or ''), model_version=str(data.get('model') or ''),
                      text=(cleaner := _Think()).feed(str(message.get('content') or '')) + cleaner.end(), tool_calls=calls,
                      finish_reason=FINISH.get(raw_reason, 'stop'), raw_finish_reason=raw_reason,
                      usage=self.usage(data.get('usage')), native=None)

    def _parse_ollama(self, data: Mapping[str, Any], request: Request) -> Response:
        message = data.get('message') if isinstance(data.get('message'), dict) else {}
        if isinstance(data.get('error'), str):
            raise self.classify(500, {}, data)
        cleaner = _Think()
        text = cleaner.feed(str(message.get('content') or '')) + cleaner.end()
        calls = [tool_call(self, f'call_{i}', str((c.get('function') or {}).get('name') or ''),
                           (c.get('function') or {}).get('arguments'), truncated=False)
                 for i, c in enumerate(message.get('tool_calls') or []) if isinstance(c, dict)]
        usage = self.ollama_usage(data)
        if self._prompt_cut(usage.input_tokens):
            raise self._too_small()
        reason = str(data.get('done_reason') or 'stop')
        return finish(self, request, id='', model_version=str(data.get('model') or ''), text=text, tool_calls=calls,
                      finish_reason=FINISH.get(reason, 'stop'), raw_finish_reason=reason, usage=usage, native=None)

    @staticmethod
    def ollama_usage(raw: Mapping[str, Any] | None) -> Usage:
        raw = dict(raw or {})
        return Usage(input_tokens=int(raw.get('prompt_eval_count') or 0), output_tokens=int(raw.get('eval_count') or 0),
                     raw={k: raw.get(k) for k in ('prompt_eval_count', 'eval_count', 'done_reason')})

    def stream_state(self, request: Request, info: ModelInfo) -> StreamState:
        if self.ollama is not None:
            return _OllamaStream(self, request, info)
        return _Stream(self, request, info)

    def classify(self, status: int, headers, body: Any):
        err = body.get('error') if isinstance(body, dict) else None
        if isinstance(err, str):
            err = {'message': err}

        err = err if isinstance(err, dict) else {}
        code, message = str(err.get('code') or err.get('type') or ''), str(err.get('message') or '')
        if status == 404 or (status == 400 and 'not found' in message.lower()):
            return self.error(ModelNotFoundError, 'the model is not on this computer', status=status, code=code,
                              provider_message=message)
        return self.by_status(status, code, message, retry_after_seconds(headers))


class _Stream(StreamState):
    """Chat completion chunks: text deltas, tool call pieces by index, a finish reason, a last usage chunk."""

    def __init__(self, adapter: LocalAdapter, request: Request, info: ModelInfo):
        self.adapter, self.request, self.info = adapter, request, info
        self.texts: list[str] = []
        self.pieces: dict[int, dict] = {}
        self.calls: list[ToolCall] = []
        self.think = _Think()
        self.reason = ''
        self.raw_usage: dict = {}
        self.id = ''
        self.version = ''

    @property
    def partial_text(self) -> str:
        return ''.join(self.texts)

    @property
    def partial_tool_calls(self) -> tuple:
        return tuple(self.calls)

    def feed(self, event: str, data: str) -> list[StreamEvent]:
        if data.strip() == '[DONE]':
            self.finished = True
            return self._calls_out()
        ev = load_event(self.adapter, data)
        if isinstance(ev.get('error'), (dict, str)):
            raise self.adapter.classify(500, {}, ev)
        self.id = self.id or str(ev.get('id') or '')
        self.version = self.version or str(ev.get('model') or '')
        if isinstance(ev.get('usage'), dict) and ev['usage']:
            self.raw_usage = dict(ev['usage'])
        out: list[StreamEvent] = []
        for choice in ev.get('choices') or []:
            if not isinstance(choice, dict):
                continue
            delta = choice.get('delta') if isinstance(choice.get('delta'), dict) else {}
            piece = delta.get('content')
            if piece:
                self.waiting = False
                said = self.think.feed(str(piece))
                if self.think.forgotten():
                    self.texts.clear()
                if said:
                    self.texts.append(said)
                    out.append(StreamEvent('text', text=said))
            for call in delta.get('tool_calls') or []:
                if not isinstance(call, dict):
                    continue
                self.waiting = False
                index = int(call.get('index') or 0)
                slot = self.pieces.setdefault(index, {'id': '', 'name': '', 'arguments': ''})
                fn = call.get('function') if isinstance(call.get('function'), dict) else {}
                slot['id'] = slot['id'] or str(call.get('id') or '')
                slot['name'] = slot['name'] or str(fn.get('name') or '')
                arguments = fn.get('arguments')
                if isinstance(arguments, dict):
                    slot['arguments'] = json.dumps(arguments)
                elif arguments:
                    slot['arguments'] += str(arguments)
            if choice.get('finish_reason'):
                self.reason = str(choice['finish_reason'])
                self.finished = True
                out += self._calls_out()
        return out

    def _calls_out(self) -> list[StreamEvent]:
        out = []
        truncated = self.reason == 'length'
        for index in sorted(self.pieces):
            slot = self.pieces.pop(index)
            call = tool_call(self.adapter, slot['id'] or f'call_{index}', slot['name'], slot['arguments'],
                             truncated=truncated)
            if call is not None:
                self.calls.append(call)
                out.append(StreamEvent('tool_call', tool_call=call))
        return out

    def result(self) -> Response:
        self._calls_out()
        self.texts.append(self.think.end())
        return finish(self.adapter, self.request, id=self.id, model_version=self.version, text=self.partial_text,
                      tool_calls=self.calls, finish_reason=FINISH.get(self.reason, 'stop'),
                      raw_finish_reason=self.reason, usage=LocalAdapter.usage(self.raw_usage), native=None)


class _Think:
    """Takes the model's thinking out of its text: a <think> block that a model writes into the answer is never part
    of it (a piece may end inside a tag, so a partial tag waits for the next piece). A model whose template opened the block
    itself writes only the end of it: all that came before was thinking too, also what was given on already. `gone` says so,
    and whoever kept those pieces throws them away (qwen3.5:9b, owner's test of 27 Dec 2026)."""

    def __init__(self):
        self.inside, self.held, self.gone = False, '', False

    @staticmethod
    def _partial(text: str, *tags: str) -> int:
        for size in range(min(max(map(len, tags)) - 1, len(text)), 0, -1):
            if any(tag.startswith(text[-size:]) for tag in tags if size < len(tag)):
                return size
        return 0

    def feed(self, piece: str) -> str:
        buf, out = self.held + piece, []
        self.held = ''
        while buf:
            tags = (THINK_CLOSE,) if self.inside else (THINK_OPEN, THINK_CLOSE)
            at, tag = min(((buf.find(t), t) for t in tags if t in buf), default=(-1, ''))
            if at < 0:
                keep = self._partial(buf, *tags)
                if not self.inside:
                    out.append(buf[:len(buf) - keep])
                self.held = buf[len(buf) - keep:] if keep else ''
                break
            if tag == THINK_CLOSE and not self.inside:
                out.clear()
                self.gone = True
            elif not self.inside:
                out.append(buf[:at])
            buf, self.inside = buf[at + len(tag):], tag == THINK_OPEN
        return ''.join(out)

    def forgotten(self) -> bool:
        gone, self.gone = self.gone, False
        return gone

    def end(self) -> str:
        left, self.held = ('' if self.inside else self.held), ''
        return left


def complete_order(name: str, arguments):
    """The form of a work order (`delegate`) a small model left incomplete, completed the careful way (measured 13 Dec
    2026 on a 9B model: 9 of 32 right decisions to start work were lost because `acts` was missing or named a read).
    `acts` is the closed list of what may go outside, so a missing one is empty (the work may do nothing outside), and a
    name that only reads is dropped. Any other unknown name may be an act the person asked for: it is dropped too and the
    work becomes planned work, whose plan the person sees first. Mode, title and brief are never filled in: a reply
    without them stays broken. Any other call and any other value is returned as it came."""
    if name != 'delegate':
        return arguments
    try:
        args = json.loads(arguments) if isinstance(arguments, str) else arguments
    except ValueError:
        return arguments
    if not isinstance(args, dict):
        return arguments
    from services.brain.work_tools import OUTWARD_ABILITIES, READ_ABILITIES
    from services.agent.tools import BY_NAME
    args = dict(args)
    acts = args.get('acts')
    if isinstance(acts, str):
        acts = [w.strip(' "\'') for w in acts.strip('[] ').split(',')]
    acts = [a for a in (acts if isinstance(acts, list) else []) if a not in (None, '')]
    known = [a for a in acts if isinstance(a, str) and a in OUTWARD_ABILITIES]
    reads = [a for a in acts if isinstance(a, str) and a not in known
             and (a in READ_ABILITIES or (a in BY_NAME and not BY_NAME[a].outward))]
    if len(known) + len(reads) < len(acts) and args.get('mode') == 'quick':
        args['mode'] = 'think'
    args['acts'] = list(dict.fromkeys(known))
    for key, kind in (('say', str), ('needs', dict)):
        if key in args and not isinstance(args[key], kind):
            args.pop(key)
    return args


class _OllamaStream(StreamState):
    """Ollama's /api/chat, one JSON object a line: text pieces, whole tool calls, then a last object with the counts.
    On the outcome wire (the conversation) a tool call is a block of its own: its start, its input, its end; then the
    provider's counts and the stop."""

    def __init__(self, adapter: LocalAdapter, request: Request, info: ModelInfo):
        self.adapter, self.request, self.info = adapter, request, info
        self.texts: list[str] = []
        self.calls: list[ToolCall] = []
        self.think = _Think()
        self.streamed = 0
        self.model = ''
        self.reason = ''
        self.usage = Usage()

    @property
    def partial_text(self) -> str:
        return ''.join(self.texts)

    @property
    def partial_tool_calls(self) -> tuple:
        return tuple(self.calls)

    def _text(self, piece: str) -> list[StreamEvent]:
        if not piece:
            return []
        self.waiting = False
        self.texts.append(piece)
        return [StreamEvent('text', text=piece)]

    def feed(self, event: str, data: str) -> list[StreamEvent]:
        ev = load_event(self.adapter, data)
        if isinstance(ev.get('error'), (dict, str)):
            raise self.adapter.classify(500, {}, ev)
        self.model = self.model or str(ev.get('model') or '')
        message = ev.get('message') if isinstance(ev.get('message'), dict) else {}
        out: list[StreamEvent] = []
        content = str(message.get('content') or '')
        self.streamed += len(content.encode('utf-8'))
        said = self.think.feed(content)
        if self.think.forgotten():
            self.texts.clear()
        out += self._text(said)
        wire = self.request.outcome_wire
        for i, raw in enumerate(message.get('tool_calls') or []):
            if not isinstance(raw, dict):
                continue
            fn = raw.get('function') if isinstance(raw.get('function'), dict) else {}
            if wire:
                fn = {**fn, 'arguments': complete_order(str(fn.get('name') or ''), fn.get('arguments'))}
            call = tool_call(self.adapter, f'call_{len(self.calls)}', str(fn.get('name') or ''), fn.get('arguments'),
                             truncated=False)
            if call is None:
                continue
            self.waiting = False
            self.calls.append(call)
            if wire:
                out.append(StreamEvent('block_start', block=call.name, kind='tool_use'))
                text = fn['arguments'] if isinstance(fn.get('arguments'), str) else json.dumps(fn.get('arguments') or {}, ensure_ascii=False)
                self.streamed += len(text.encode('utf-8'))
                out.append(StreamEvent('tool_input', text=text))
                out.append(StreamEvent('block_end'))
            out.append(StreamEvent('tool_call', tool_call=call))
        if ev.get('done'):
            out += self._text(self.think.end())
            self.reason = str(ev.get('done_reason') or 'stop')
            self.usage = LocalAdapter.ollama_usage(ev)
            if self.adapter._prompt_cut(self.usage.input_tokens):
                raise self.adapter._too_small()
            self.finished = True
            if wire:
                out.append(StreamEvent('usage', usage={'input_tokens': self.usage.input_tokens,
                                                       'output_tokens': self.usage.output_tokens,
                                                       'streamed_bytes': self.streamed, 'final': True}))
                stop = 'tool_use' if self.calls else 'max_tokens' if self.reason == 'length' else 'end_turn'
                out.append(StreamEvent('stop', text=stop))
        elif wire and (content or message.get('tool_calls')):
            out.append(StreamEvent('usage', usage={'streamed_bytes': self.streamed}))
        return out

    def result(self) -> Response:
        return finish(self.adapter, self.request, id='', model_version=self.model, text=self.partial_text,
                      tool_calls=self.calls, finish_reason=FINISH.get(self.reason, 'stop'),
                      raw_finish_reason=self.reason, usage=self.usage, native=None)
