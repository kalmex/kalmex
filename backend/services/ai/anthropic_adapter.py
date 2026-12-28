"""Anthropic Messages API (POST /v1/messages), streamed or not.

Docs: Claude API reference (messages, streaming, errors, prompt caching, structured outputs), API version
2026-10-21 (sampling parameters are gone, so the shared Request has none). Thinking blocks come back in
Response.message.native and are replayed to any Claude model, as the API expects.
"""
from __future__ import annotations

import json
from typing import Any, Mapping

from services.ai.base import (Adapter, StreamState, check_breakpoints, finish, load_event, ordered_user_parts,
                              system_parts, tool_call)
from services.ai.catalog import ModelInfo
from services.ai.errors import (AuthenticationError, BadRequestError, InvalidResponseError, QuotaExceededError,
                                RefusalError, ServerError)
from services.ai.retry import retry_after_seconds
from services.ai.sealed import open_text
from services.ai.types import Image, Request, Response, StreamEvent, Text, ToolCall, ToolResult, Usage
from services.ai.wire import loads_arguments, user_hash

STATUS_FOR_TYPE = {'invalid_request_error': 400, 'authentication_error': 401, 'billing_error': 402,
                   'permission_error': 403, 'not_found_error': 404, 'request_too_large': 413,
                   'rate_limit_error': 429, 'api_error': 500, 'timeout_error': 504, 'overloaded_error': 529}
FINISH = {'end_turn': 'stop', 'stop_sequence': 'stop', 'pause_turn': 'stop', 'tool_use': 'tool_calls',
          'max_tokens': 'length', 'model_context_window_exceeded': 'length'}


def claude_schema(schema):
    """Transport subset only. Full validation of the returned value stays with the caller.

    Claude rejects numeric and length bounds in structured-output schemas although Kalmex must enforce
    them. Keep those constraints in the description and validate returned values locally.
    See https://platform.claude.com/docs/en/build-with-claude/structured-outputs
    """
    if isinstance(schema, list):
        return [claude_schema(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    unsupported = {'minimum', 'maximum', 'exclusiveMinimum', 'exclusiveMaximum',
                   'multipleOf', 'minLength', 'maxLength', 'maxItems', 'uniqueItems'}
    result = {}; constraints = {}
    for key, value in schema.items():
        if key in unsupported or (key == 'minItems' and value not in (0, 1)):
            constraints[key] = value
        elif key in ('properties', '$defs', 'definitions'):
            result[key] = {name: claude_schema(child) for name, child in value.items()}
        else:
            result[key] = claude_schema(value)
    if constraints:
        result['description'] = (result.get('description', '') +
            ' Required validation constraints: ' + json.dumps(constraints)).strip()
    return result


class AnthropicAdapter(Adapter):
    provider = 'anthropic'
    native_scope = 'provider'

    def build(self, request: Request, info: ModelInfo, *, stream: bool):
        check_breakpoints(self, request, ordered=True)
        marker = {'type': 'ephemeral', **({'ttl': '1h'} if request.cache_ttl == 'long' else {})}
        stable_ttl = request.stable_cache_ttl or request.cache_ttl
        stable = {'type': 'ephemeral', **({'ttl': '1h'} if stable_ttl == 'long' else {})}

        def text_block(part: Text, mark: dict = marker) -> dict:
            block = {'type': 'text', 'text': open_text(part.text)}
            if part.cache:
                block['cache_control'] = dict(mark)
            return block

        messages = []
        for message in request.messages:
            if message.role == 'assistant':
                native = self.native_for(message, request)
                if native is not None:
                    messages.append({'role': 'assistant', 'content': native})
                    continue
                content = []
                for part in message.parts:
                    if isinstance(part, Text) and part.text:
                        content.append(text_block(part))
                    elif isinstance(part, ToolCall):
                        content.append({'type': 'tool_use', 'id': part.id, 'name': part.name, 'input': self.wire_arguments(part)})
                    elif not isinstance(part, Text):
                        raise self.error(BadRequestError, f'an assistant message cannot hold {type(part).__name__}')
            else:
                content = []
                for part in ordered_user_parts(message):
                    if isinstance(part, ToolResult):
                        content.append({'type': 'tool_result', 'tool_use_id': part.call_id, 'content': part.content,
                                        **({'is_error': True} if part.is_error else {})})
                    elif isinstance(part, Text):
                        if part.text:
                            content.append(text_block(part))
                    elif isinstance(part, Image):
                        content.append({'type': 'image', 'source': {'type': 'base64', 'media_type': part.media_type,
                                                                    'data': part.data}})
                    else:
                        raise self.error(BadRequestError, f'a user message cannot hold {type(part).__name__}')
            messages.append({'role': message.role, 'content': content})

        body: dict[str, Any] = {'model': request.model, 'max_tokens': request.max_output_tokens, 'messages': messages}
        system = system_parts(request)
        if system:
            body['system'] = [text_block(p, stable) for p in system]
        if request.thinking is not None:               # the caller's own setting, exactly (empty: no field)
            if request.thinking:
                body['thinking'] = dict(request.thinking)
        elif info.thinking == 'adaptive':
            body['thinking'] = {'type': 'adaptive'}
        output: dict[str, Any] = {}
        if request.effort:
            output['effort'] = request.effort
        if request.json_output is not None:
            output['format'] = {'type': 'json_schema', 'schema': claude_schema(dict(request.json_output.schema))}
        if output:
            body['output_config'] = output
        if request.tools:
            tools = [{'name': t.name, 'description': t.description,
                      'input_schema': claude_schema(dict(t.parameters)) if t.strict else dict(t.parameters),
                      **({'strict': True} if t.strict else {}),
                      **({'eager_input_streaming': True} if t.eager else {})} for t in request.tools]
            if request.cache and not system:
                tools[-1]['cache_control'] = dict(stable)
            body['tools'] = tools
            if request.tool_choice == 'none':
                body['tool_choice'] = {'type': 'none'}
            elif request.tool_choice == 'required':
                body['tool_choice'] = {'type': 'any'}
            elif request.tool_choice != 'auto':
                body['tool_choice'] = {'type': 'tool', 'name': request.tool_choice}
        if request.cache:
            body['cache_control'] = dict(marker)   # automatic caching of the growing conversation
        if request.user:
            body['metadata'] = {'user_id': user_hash(request.user)}
        if stream:
            body['stream'] = True
        body.update(request.provider_options.get(self.provider, {}))
        headers = {'x-api-key': self._key, 'anthropic-version': self.config['api_version'],
                   'content-type': 'application/json',
                   'accept': 'text/event-stream' if stream else 'application/json'}
        return self.base_url + '/v1/messages', headers, body

    # -- responses ----------------------------------------------------------------------------------
    @staticmethod
    def usage(raw: Mapping[str, Any]) -> Usage:
        uncached = int(raw.get('input_tokens') or 0)
        writes = int(raw.get('cache_creation_input_tokens') or 0)
        reads = int(raw.get('cache_read_input_tokens') or 0)
        long_writes = int((raw.get('cache_creation') or {}).get('ephemeral_1h_input_tokens') or 0)
        thinking = int((raw.get('output_tokens_details') or {}).get('thinking_tokens') or 0)
        return Usage(input_tokens=uncached + writes + reads, output_tokens=int(raw.get('output_tokens') or 0),
                     cache_read_tokens=reads, cache_write_tokens=writes, cache_write_long_tokens=long_writes,
                     reasoning_tokens=thinking, raw=dict(raw))

    def parse(self, data: Mapping[str, Any], request: Request, info: ModelInfo) -> Response:
        content = data.get('content') or []
        stop = data.get('stop_reason') or ''
        usage = self.usage(data.get('usage') or {})
        text = ''.join(b.get('text', '') for b in content if b.get('type') == 'text')
        # outcome_wire: the caller judges the stop reason and the tool input itself (its parser read every block as it
        # streamed), so a refusal or an unparseable input still gives a Response with the usage, never an error
        judged = request.outcome_wire
        if stop == 'refusal' and not judged:
            details = data.get('stop_details') or {}
            raise self.error(RefusalError, 'the model declined this request', code='refusal',
                             provider_message=details.get('explanation') or '', partial_text=text,
                             category=str(details.get('category') or ''), usage=usage)
        finish_reason = FINISH.get(stop, 'stop')
        truncated = finish_reason == 'length'
        calls = [tool_call(self, b.get('id', ''), b.get('name', ''), b.get('input'), truncated=truncated or judged)
                 for b in content if b.get('type') == 'tool_use']
        if not data.get('id'):
            raise self.error(InvalidResponseError, 'the answer had no message id')
        return finish(self, request, id=data['id'], model_version=data.get('model') or '', text=text,
                      tool_calls=calls, finish_reason=finish_reason, raw_finish_reason=stop, usage=usage,
                      native=list(content))

    def stream_state(self, request: Request, info: ModelInfo) -> StreamState:
        return _Stream(self, request, info)

    def request_id(self, headers) -> str:
        return headers.get('request-id', '')

    def classify(self, status: int, headers, body: Any):
        err = body.get('error') if isinstance(body, dict) and isinstance(body.get('error'), dict) else {}
        kind, message = str(err.get('type') or ''), str(err.get('message') or '')
        if status == 400 and 'credit balance' in message.lower():
            error = self.error(QuotaExceededError, 'no credits left on this account', status=status, code=kind,
                               provider_message=message)
        elif status in (400, 403) and any(w in message.lower() for w in ('usage limit', 'regain access')):
            # "You have reached your specified API usage limits. You will regain access on <date> at 00:00 UTC."
            from datetime import datetime, timezone
            from services.conversation_errors import resume_at_of
            at = resume_at_of(message)
            error = self.error(QuotaExceededError, 'the account spending limit is reached', status=status, code=kind,
                               provider_message=message,
                               retry_after=max(0.0, (at - datetime.now(timezone.utc)).total_seconds()) if at else None)
        elif kind == 'authentication_error':
            error = self.error(AuthenticationError, 'the provider rejected the key', status=status, code=kind)
        elif kind == 'overloaded_error':
            error = self.error(ServerError, 'the provider is overloaded', status=status, code=kind,
                               retry_after=retry_after_seconds(headers))
        else:
            error = self.by_status(status, kind, message, retry_after_seconds(headers))
        error.request_id = headers.get('request-id', '') or (body.get('request_id', '') if isinstance(body, dict) else '')
        return error

    def stream_error(self, err: Mapping[str, Any]):
        kind, message = str(err.get('type') or ''), str(err.get('message') or '')
        error = self.by_status(STATUS_FOR_TYPE.get(kind, 500), kind, message, None)
        error.status = None
        return error


class _Stream(StreamState):
    def __init__(self, adapter: AnthropicAdapter, request: Request, info: ModelInfo):
        self.adapter, self.request, self.info = adapter, request, info
        self.message: dict[str, Any] = {}
        self.blocks: dict[int, dict] = {}
        self.arguments: dict[int, str] = {}
        self.usage: dict[str, Any] = {}
        self.delta: dict[str, Any] = {}
        self.texts: list[str] = []
        self.calls: list[ToolCall] = []
        self.streamed = 0                # bytes of every streamed piece: text, tool input, thinking

    @property
    def partial_text(self) -> str:
        return ''.join(self.texts)

    @property
    def partial_tool_calls(self) -> tuple:
        return tuple(self.calls)

    def feed(self, event: str, data: str) -> list[StreamEvent]:
        ev = load_event(self.adapter, data)
        kind = ev.get('type') or event
        if kind == 'error':
            raise self.adapter.stream_error(ev.get('error') or {})
        if kind == 'message_start':
            self.message = dict(ev.get('message') or {})
            self.usage.update(self.message.get('usage') or {})
            if self.request.outcome_wire:
                return [self._counts()]
        elif kind == 'content_block_start':
            block = dict(ev.get('content_block') or {})
            if block.get('type') in ('tool_use', 'server_tool_use'):
                self.arguments[ev['index']] = ''
            self.blocks[ev['index']] = block
            self.waiting = block.get('type') in ('thinking', 'redacted_thinking')
            if self.request.outcome_wire:
                kind_of = str(block.get('type') or '')
                name = block.get('name', '') if kind_of in ('tool_use', 'server_tool_use') else kind_of
                return [StreamEvent('block_start', block=str(name or ''), kind=kind_of)]
        elif kind == 'content_block_delta':
            index, delta = ev.get('index'), ev.get('delta') or {}
            self.count_piece(delta.get('text') or delta.get('partial_json') or delta.get('thinking'))
            if self.request.outcome_wire:
                return self._piece(index, delta)
            block = self.blocks.setdefault(index, {'type': 'text', 'text': ''})
            dtype = delta.get('type')
            if dtype == 'text_delta':
                piece = delta.get('text', '')
                block['text'] = block.get('text', '') + piece
                if piece:
                    self.texts.append(piece)
                    return [StreamEvent('text', text=piece)]
            elif dtype == 'input_json_delta':
                piece = delta.get('partial_json', '')
                self.arguments[index] = self.arguments.get(index, '') + piece
                if self.request.outcome_wire and piece:
                    return [StreamEvent('tool_input', text=piece)]
            elif dtype == 'thinking_delta':
                block['thinking'] = block.get('thinking', '') + delta.get('thinking', '')
            elif dtype == 'signature_delta':
                block['signature'] = block.get('signature', '') + delta.get('signature', '')
            elif dtype == 'citations_delta':
                block.setdefault('citations', []).append(delta.get('citation'))
        elif kind == 'content_block_stop':
            index = ev.get('index')
            block = self.blocks.get(index) or {}
            self.waiting = False
            ended = [StreamEvent('block_end')] if self.request.outcome_wire else []
            if index in self.arguments:
                raw = self.arguments.pop(index)
                parsed = loads_arguments(raw) if raw else block.get('input') or {}
                block['input'] = parsed if parsed is not None else raw
                if block.get('type') == 'tool_use' and parsed is not None:
                    call = ToolCall(block.get('id', ''), block.get('name', ''), parsed)
                    self.calls.append(call)
                    return ended + [StreamEvent('tool_call', tool_call=call)]
                if block.get('type') == 'server_tool_use' and isinstance(parsed, dict):
                    return ended + [StreamEvent('search', text=str(parsed.get('query') or parsed.get('url') or ''))]
            return ended
        elif kind == 'message_delta':
            self.usage.update(ev.get('usage') or {})
            self.billed = 'output_tokens' in (ev.get('usage') or {})
            self.delta.update({k: v for k, v in (ev.get('delta') or {}).items() if v is not None})
            stop = (ev.get('delta') or {}).get('stop_reason')
            if self.request.outcome_wire:
                # the provider's final counts: output_tokens here is the whole output, thinking billed
                # but streamed only as a summary included; a Stop after this charges by them, not by the bytes seen
                final = StreamEvent('usage', usage={**self.usage, 'streamed_bytes': self.streamed, 'final': True})
                return [final, *([StreamEvent('stop', text=str(stop))] if stop else [])]
        elif kind == 'message_stop':
            self.finished = True
        return []

    def _counts(self) -> StreamEvent:
        return StreamEvent('usage', usage={**self.usage, 'streamed_bytes': self.streamed})

    def _piece(self, index, delta) -> list[StreamEvent]:
        """One delta on the outcome wire: its own events, then the counts with the bytes streamed so far (a token is at
        least one byte, so these bytes bound what a cancelled call was billed for its output)."""
        piece = delta.get('text') or delta.get('partial_json') or delta.get('thinking') or ''
        self.streamed += len(str(piece).encode('utf-8'))
        events = self._delta(index, delta)
        return events + [self._counts()]

    def _delta(self, index, delta) -> list[StreamEvent]:
        block = self.blocks.setdefault(index, {'type': 'text', 'text': ''})
        dtype = delta.get('type')
        if dtype == 'text_delta':
            piece = delta.get('text', '')
            block['text'] = block.get('text', '') + piece
            if piece:
                self.texts.append(piece)
                return [StreamEvent('text', text=piece)]
        elif dtype == 'input_json_delta':
            piece = delta.get('partial_json', '')
            self.arguments[index] = self.arguments.get(index, '') + piece
            if piece:
                return [StreamEvent('tool_input', text=piece)]
        elif dtype == 'thinking_delta':
            block['thinking'] = block.get('thinking', '') + delta.get('thinking', '')
        elif dtype == 'signature_delta':
            block['signature'] = block.get('signature', '') + delta.get('signature', '')
        elif dtype == 'citations_delta':
            block.setdefault('citations', []).append(delta.get('citation'))
        return []

    def result(self) -> Response:
        data = {**self.message, 'content': [self.blocks[i] for i in sorted(self.blocks)],
                'stop_reason': self.delta.get('stop_reason'), 'stop_details': self.delta.get('stop_details'),
                'usage': self.usage}
        return self.adapter.parse(data, self.request, self.info)
