"""OpenAI Responses API (POST /v1/responses), streamed or not, with store=false.

Docs (read 2026-10-22): developers.openai.com/api/docs - Responses API, streaming events, function calling,
structured outputs, prompt caching for GPT-5.6 and later (prompt_cache_options, prompt_cache_breakpoint,
usage.input_tokens_details.cached_tokens / cache_write_tokens). System instructions travel as a developer
message so they can carry a cache breakpoint (top-level `instructions` cannot). Reasoning items are
requested in encrypted form when tools are present, so a tool loop can replay them without server storage.
"""
from __future__ import annotations

import json
from typing import Any, Mapping

from services.ai.base import (Adapter, StreamState, check_breakpoints, finish, load_event, ordered_user_parts,
                              system_parts, tool_call)
from services.ai.catalog import ModelInfo
from services.ai.errors import (AuthenticationError, BadRequestError, InputTooLongError, InvalidResponseError,
                                ModelNotFoundError, QuotaExceededError, RateLimitError, RefusalError,
                                ServerError)
from services.ai.retry import retry_after_seconds
from services.ai.sealed import open_text
from services.ai.types import Image, Request, Response, StreamEvent, Text, ToolCall, ToolResult, Usage
from services.ai.wire import loads_arguments, user_hash

# no credit or a spending limit: a problem of the key's account, never "try again" (provider page of 15 Dec 2026,
# guides/error-codes: HTTP 429 with credit_balance_exhausted or an organization, project or key spend limit)
QUOTA_CODES = {'insufficient_quota', 'billing_hard_limit_reached', 'billing_not_active', 'credit_balance_exhausted',
               'organization_spend_limit_exceeded', 'project_spend_limit_exceeded', 'api_key_spend_limit_exceeded'}


class OpenAIAdapter(Adapter):
    provider = 'openai'

    def build(self, request: Request, info: ModelInfo, *, stream: bool):
        check_breakpoints(self, request)
        breakpoint = {'mode': 'explicit', **({'ttl': '12h'} if request.cache_ttl == 'long' else {})}

        def text_block(part: Text, kind: str = 'input_text') -> dict:
            block = {'type': kind, 'text': open_text(part.text)}
            if part.cache and kind == 'input_text':
                block['prompt_cache_breakpoint'] = dict(breakpoint)
            return block

        items: list[dict] = []
        system = system_parts(request)
        if system:
            items.append({'role': 'developer', 'content': [text_block(p) for p in system]})
        for message in request.messages:
            if message.role == 'assistant':
                native = self.native_for(message, request)
                if native is not None:
                    # Reasoning items are only replayable with their encrypted content (store=false).
                    items.extend(i for i in native if i.get('type') != 'reasoning' or i.get('encrypted_content'))
                    continue
                text = [text_block(p, 'output_text') for p in message.parts if isinstance(p, Text) and p.text]
                if text:
                    items.append({'role': 'assistant', 'content': text})
                for part in message.parts:
                    if isinstance(part, ToolCall):
                        items.append({'type': 'function_call', 'call_id': part.id, 'name': part.name,
                                      'arguments': json.dumps(self.wire_arguments(part), ensure_ascii=False)})
                    elif not isinstance(part, Text):
                        raise self.error(BadRequestError, f'an assistant message cannot hold {type(part).__name__}')
                continue
            content = []
            for part in ordered_user_parts(message):
                if isinstance(part, ToolResult):
                    items.append({'type': 'function_call_output', 'call_id': part.call_id,
                                  'output': ('Error: ' if part.is_error else '') + part.content})
                elif isinstance(part, Text):
                    if part.text:
                        content.append(text_block(part))
                elif isinstance(part, Image):
                    content.append({'type': 'input_image', 'image_url': f'data:{part.media_type};base64,{part.data}'})
                else:
                    raise self.error(BadRequestError, f'a user message cannot hold {type(part).__name__}')
            if content:
                items.append({'role': 'user', 'content': content})

        body: dict[str, Any] = {'model': request.model, 'input': items,
                                'max_output_tokens': request.max_output_tokens, 'store': False}
        if request.effort:
            body['reasoning'] = {'effort': request.effort}
        if request.json_output is not None:
            body['text'] = {'format': {'type': 'json_schema', 'name': request.json_output.name,
                                       'schema': dict(request.json_output.schema), 'strict': request.json_output.strict}}
        if request.tools:
            body['tools'] = [{'type': 'function', 'name': t.name, 'description': t.description,
                              'parameters': dict(t.parameters), 'strict': t.strict} for t in request.tools]
            if request.tool_choice in ('none', 'required'):
                body['tool_choice'] = request.tool_choice
            elif request.tool_choice != 'auto':
                body['tool_choice'] = {'type': 'function', 'name': request.tool_choice}
            body['include'] = ['reasoning.encrypted_content']
        if request.cache:
            body['prompt_cache_options'] = {'mode': 'implicit', **({'ttl': '12h'} if request.cache_ttl == 'long' else {})}
        if request.user:
            body['safety_identifier'] = user_hash(request.user)
        if stream:
            body['stream'] = True
        body.update(request.provider_options.get(self.provider, {}))
        headers = {'authorization': 'Bearer ' + self._key, 'content-type': 'application/json',
                   'accept': 'text/event-stream' if stream else 'application/json'}
        return self.base_url + '/v1/responses', headers, body

    # -- responses ----------------------------------------------------------------------------------
    @staticmethod
    def usage(raw: Mapping[str, Any]) -> Usage:
        details = raw.get('input_tokens_details') or {}
        writes = details.get('cache_write_tokens_details') or {}
        return Usage(input_tokens=int(raw.get('input_tokens') or 0), output_tokens=int(raw.get('output_tokens') or 0),
                     cache_read_tokens=int(details.get('cached_tokens') or 0),
                     cache_write_tokens=int(details.get('cache_write_tokens') or 0),
                     cache_write_long_tokens=int(writes.get('ttl_12h_tokens') or 0),
                     reasoning_tokens=int((raw.get('output_tokens_details') or {}).get('reasoning_tokens') or 0),
                     raw=dict(raw))

    def parse(self, data: Mapping[str, Any], request: Request, info: ModelInfo) -> Response:
        status = data.get('status') or ''
        usage = self.usage(data.get('usage') or {})
        if status == 'failed':
            raise self.failure(data.get('error') or {})
        reason = (data.get('incomplete_details') or {}).get('reason') or ''
        output = data.get('output') or []
        text, refusal, raw_calls = [], [], []
        for item in output:
            kind = item.get('type')
            if kind == 'message':
                for part in item.get('content') or []:
                    if part.get('type') == 'output_text':
                        text.append(part.get('text', ''))
                    elif part.get('type') == 'refusal':
                        refusal.append(part.get('refusal', ''))
            elif kind == 'function_call':
                raw_calls.append(item)
        text = ''.join(text)
        # outcome_wire: the caller judges the stop reason and the tool input itself, as with Claude: a refusal or an input
        # it cannot read still gives a Response with the usage
        judged = request.outcome_wire
        refused = bool(refusal) or reason == 'content_filter'
        if refused and not judged:
            raise self.error(RefusalError, 'the model declined this request', code=reason or 'refusal',
                             provider_message=''.join(refusal), partial_text=text,
                             category='content_filter' if reason == 'content_filter' else 'refusal', usage=usage)
        truncated = status == 'incomplete' and reason == 'max_output_tokens'
        if status != 'completed' and not truncated and not (judged and refused):
            raise self.error(InvalidResponseError, f'the response ended as {status or "unknown"}', code=reason)
        calls = [tool_call(self, c.get('call_id', ''), c.get('name', ''), c.get('arguments'), truncated=truncated or judged)
                 for c in raw_calls]
        if not data.get('id'):
            raise self.error(InvalidResponseError, 'the answer had no response id')
        return finish(self, request, id=data['id'], model_version=data.get('model') or '', text=text,
                      tool_calls=calls, finish_reason='length' if truncated else 'stop',
                      raw_finish_reason=status + (':' + reason if reason else ''), usage=usage, native=list(output))

    def failure(self, err: Mapping[str, Any]):
        code, message = str(err.get('code') or err.get('type') or ''), str(err.get('message') or '')
        if code in ('rate_limit_exceeded',):
            cls = RateLimitError
        elif code in QUOTA_CODES:
            cls = QuotaExceededError
        elif code == 'context_length_exceeded':
            cls = InputTooLongError
        elif code == 'invalid_api_key':
            cls = AuthenticationError
        elif code in ('invalid_prompt', 'invalid_request_error'):
            cls = BadRequestError
        else:
            cls = ServerError
        return self.error(cls, 'the provider stopped the response', code=code, provider_message=message)

    def stream_state(self, request: Request, info: ModelInfo) -> StreamState:
        return _Stream(self, request, info)

    def request_id(self, headers) -> str:
        return headers.get('x-request-id', '')

    def classify(self, status: int, headers, body: Any):
        err = body.get('error') if isinstance(body, dict) and isinstance(body.get('error'), dict) else {}
        code, message = str(err.get('code') or err.get('type') or ''), str(err.get('message') or '')
        retry_after = retry_after_seconds(headers)
        if code in QUOTA_CODES:
            error = self.error(QuotaExceededError, 'no credits or quota left on this account', status=status, code=code)
        elif code == 'context_length_exceeded':
            error = self.error(InputTooLongError, 'the prompt does not fit the model context window', status=status,
                               code=code, provider_message=message)
        elif code == 'invalid_api_key':
            error = self.error(AuthenticationError, 'the provider rejected the key', status=status, code=code)
        elif code == 'model_not_found':
            error = self.error(ModelNotFoundError, 'the model was not found for this key', status=status, code=code)
        else:
            error = self.by_status(status, code, message, retry_after)
        error.request_id = headers.get('x-request-id', '')
        return error


class _Stream(StreamState):
    def __init__(self, adapter: OpenAIAdapter, request: Request, info: ModelInfo):
        self.adapter, self.request, self.info = adapter, request, info
        self.texts: list[str] = []
        self.calls: list[ToolCall] = []
        self.final: dict | None = None
        self.usage: dict[str, Any] = {}
        self.streamed = 0                # bytes of every streamed piece (the outcome wire's counts)
        self.told: set = set()           # the tool blocks whose input came in pieces
        self.refused = False

    @property
    def partial_text(self) -> str:
        return ''.join(self.texts)

    @property
    def partial_tool_calls(self) -> tuple:
        return tuple(self.calls)

    def feed(self, event: str, data: str) -> list[StreamEvent]:
        if data.strip() == '[DONE]':
            return []
        events = self._read(event, data)
        return self._wire(events, load_event(self.adapter, data), event) if self.request.outcome_wire else events

    def _wire(self, events: list[StreamEvent], ev: dict, event: str) -> list[StreamEvent]:
        """The stream format: each output item is a block with its start, its pieces
        and its end, then the final counts and the stop, in the words every provider uses (types.py STOP_CODES)."""
        kind, item = ev.get('type') or event, ev.get('item') or {}
        if kind == 'response.output_item.added':
            block = {'message': 'text', 'reasoning': 'thinking', 'function_call': 'tool_use'}.get(item.get('type'))
            if block:
                name = str(item.get('name') or '') if block == 'tool_use' else block
                return [StreamEvent('block_start', block=name, kind=block)]
        elif kind.endswith('.delta'):
            piece = str(ev.get('delta') or '')
            self.streamed += len(piece.encode('utf-8'))
            if kind == 'response.function_call_arguments.delta' and piece:
                self.told.add(ev.get('output_index'))
                events = [StreamEvent('tool_input', text=piece)]
            elif kind == 'response.refusal.delta':
                self.refused = True
            return events + [StreamEvent('usage', usage={**self.usage, 'streamed_bytes': self.streamed})]
        elif kind == 'response.output_item.done':
            whole = []
            if item.get('type') == 'function_call' and ev.get('output_index') not in self.told:
                whole = [StreamEvent('tool_input', text=str(item.get('arguments') or ''))]
            return whole + [StreamEvent('block_end')] + events
        elif kind in ('response.completed', 'response.incomplete'):
            reason = ((self.final or {}).get('incomplete_details') or {}).get('reason')
            stop = ('refusal' if self.refused or reason == 'content_filter' else 'max_tokens' if reason else
                    'tool_use' if self.calls else 'end_turn')
            return [StreamEvent('usage', usage={**self.usage, 'streamed_bytes': self.streamed, 'final': True}),
                    StreamEvent('stop', text=stop)]
        return events

    def _read(self, event: str, data: str) -> list[StreamEvent]:
        ev = load_event(self.adapter, data)
        kind = ev.get('type') or event
        if kind.endswith('.delta'):
            self.count_piece(ev.get('delta'))
        if (ev.get('response') or {}).get('usage'):
            self.usage = ev['response']['usage']
        if kind == 'response.output_text.delta':
            piece = str(ev.get('delta') or '')
            if piece:
                self.texts.append(piece)
                return [StreamEvent('text', text=piece)]
        elif kind == 'response.output_item.added':
            self.waiting = (ev.get('item') or {}).get('type') == 'reasoning'
        elif kind == 'response.output_item.done':
            self.waiting = False
            item = ev.get('item') or {}
            if item.get('type') == 'function_call':
                arguments = loads_arguments(item.get('arguments'))
                if arguments is not None:
                    call = ToolCall(item.get('call_id', ''), item.get('name', ''), arguments)
                    self.calls.append(call)
                    return [StreamEvent('tool_call', tool_call=call)]
            elif item.get('type') == 'web_search_call':
                action = item.get('action') or {}
                return [StreamEvent('search', text=str(action.get('query') or action.get('url') or ''))]
        elif kind in ('response.completed', 'response.incomplete', 'response.failed'):
            self.final = dict(ev.get('response') or {})
            self.finished = True
        elif kind == 'error':
            raise self.adapter.failure(ev.get('error') if isinstance(ev.get('error'), dict) else ev)
        return []

    def result(self) -> Response:
        return self.adapter.parse(self.final or {}, self.request, self.info)
