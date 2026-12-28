"""Google Gemini API: models.generateContent and models.streamGenerateContent (alt=sse), v1beta.

Docs (read 2026-10-22): ai.google.dev/api/generate-content (FinishReason, BlockReason, UsageMetadata),
models and pricing pages. The key travels in the x-goog-api-key header, never in the URL. Gemini 3 and
later return thought signatures on model parts; they are kept in Response.message.native and replayed
verbatim to the same model. A function call written by another provider carries Google's documented
placeholder signature instead. Prompt caching on Gemini is implicit (automatic for a repeated prefix);
cached tokens are reported in usage. Explicit context caches (cachedContents) are not used yet.
"""
from __future__ import annotations

import json

from typing import Any, Mapping
from urllib.parse import quote

from services.ai.base import (Adapter, StreamState, check_breakpoints, finish, load_event, ordered_user_parts,
                              system_parts, tool_call)
from services.ai.catalog import ModelInfo
from services.ai.errors import (AuthenticationError, BadRequestError, InvalidResponseError, ProviderTimeoutError,
                                QuotaExceededError, RefusalError)
from services.ai.retry import duration_seconds
from services.ai.sealed import open_text
from services.ai.types import Image, Request, Response, StreamEvent, Text, ToolCall, ToolResult, Usage
from services.ai.wire import loads_arguments, parse_json

PLACEHOLDER_SIGNATURE = 'skip_thought_signature_validator'
SYNTHETIC_ID = 'gemini-call-'
REFUSED = {'SAFETY', 'RECITATION', 'LANGUAGE', 'BLOCKLIST', 'PROHIBITED_CONTENT', 'SPII', 'IMAGE_SAFETY',
           'IMAGE_PROHIBITED_CONTENT', 'IMAGE_RECITATION', 'IMAGE_OTHER', 'ESCALATION', 'PUP_LIMITED_DISABLED'}
UNUSABLE = {'MALFORMED_FUNCTION_CALL', 'MALFORMED_RESPONSE', 'UNEXPECTED_TOOL_CALL', 'TOO_MANY_TOOL_CALLS',
            'OTHER', 'NO_IMAGE'}
TRUNCATED = {'MAX_TOKENS', 'CONTINUATION'}


class GoogleAdapter(Adapter):
    provider = 'google'

    def build(self, request: Request, info: ModelInfo, *, stream: bool):
        check_breakpoints(self, request, limit=99)   # implicit caching: markers are accepted and ignored
        native_ids = set()
        contents = []
        for message in request.messages:
            if message.role == 'assistant':
                native = self.native_for(message, request)
                if native is not None:
                    native_ids.update(p['functionCall']['id'] for p in native
                                      if isinstance(p.get('functionCall'), dict) and p['functionCall'].get('id'))
                    contents.append({'role': 'model', 'parts': native})
                    continue
                parts = []
                for part in message.parts:
                    if isinstance(part, Text) and part.text:
                        parts.append({'text': open_text(part.text)})
                    elif isinstance(part, ToolCall):
                        # a call written by another provider's model: the placeholder, on the first call of a turn only
                        # (parallel calls carry the signature on the first one; provider page of 15 Dec 2026)
                        first = not any('functionCall' in p for p in parts)
                        parts.append({'functionCall': {'name': part.name, 'args': self.wire_arguments(part)},
                                      **({'thoughtSignature': PLACEHOLDER_SIGNATURE}
                                         if info.thought_signatures and first else {})})
                    elif not isinstance(part, Text):
                        raise self.error(BadRequestError, f'an assistant message cannot hold {type(part).__name__}')
                contents.append({'role': 'model', 'parts': parts})
                continue
            parts = []
            for part in ordered_user_parts(message):
                if isinstance(part, ToolResult):
                    value = parse_json(part.content)
                    response = {'error' if part.is_error else 'result': part.content if value is None else value}
                    parts.append({'functionResponse': {'name': part.name, 'response': response,
                                                       **({'id': part.call_id} if part.call_id in native_ids else {})}})
                elif isinstance(part, Text):
                    if part.text:
                        parts.append({'text': part.text})
                elif isinstance(part, Image):
                    parts.append({'inlineData': {'mimeType': part.media_type, 'data': part.data}})
                else:
                    raise self.error(BadRequestError, f'a user message cannot hold {type(part).__name__}')
            contents.append({'role': 'user', 'parts': parts})

        config: dict[str, Any] = {'maxOutputTokens': request.max_output_tokens}
        if request.effort:
            config['thinkingConfig'] = {'thinkingLevel': request.effort.upper()}
        if request.json_output is not None:
            config['responseMimeType'] = 'application/json'
            config['responseJsonSchema'] = dict(request.json_output.schema)
        body: dict[str, Any] = {'contents': contents, 'generationConfig': config}
        system = system_parts(request)
        if system:
            body['systemInstruction'] = {'parts': [{'text': p.text} for p in system]}
        if request.tools:
            body['tools'] = [{'functionDeclarations': [{'name': t.name, 'description': t.description,
                                                        'parametersJsonSchema': dict(t.parameters)}
                                                       for t in request.tools]}]
            if request.tool_choice == 'none':
                body['toolConfig'] = {'functionCallingConfig': {'mode': 'NONE'}}
            elif request.tool_choice == 'required':
                body['toolConfig'] = {'functionCallingConfig': {'mode': 'ANY'}}
            elif request.tool_choice != 'auto':
                body['toolConfig'] = {'functionCallingConfig': {'mode': 'ANY',
                                                                'allowedFunctionNames': [request.tool_choice]}}
        body.update(request.provider_options.get(self.provider, {}))
        path = f"/{self.config['api_version']}/models/{quote(request.model, safe='')}"
        url = self.base_url + path + (':streamGenerateContent?alt=sse' if stream else ':generateContent')
        headers = {'x-goog-api-key': self._key, 'content-type': 'application/json',
                   'accept': 'text/event-stream' if stream else 'application/json'}
        return url, headers, body

    # -- responses ----------------------------------------------------------------------------------
    @staticmethod
    def usage(raw: Mapping[str, Any]) -> Usage:
        thoughts = int(raw.get('thoughtsTokenCount') or 0)
        return Usage(input_tokens=int(raw.get('promptTokenCount') or 0) + int(raw.get('toolUsePromptTokenCount') or 0),
                     output_tokens=int(raw.get('candidatesTokenCount') or 0) + thoughts,
                     cache_read_tokens=int(raw.get('cachedContentTokenCount') or 0),
                     reasoning_tokens=thoughts, raw=dict(raw))

    def parse(self, data: Mapping[str, Any], request: Request, info: ModelInfo) -> Response:
        usage = self.usage(data.get('usageMetadata') or {})
        blocked = (data.get('promptFeedback') or {}).get('blockReason')
        # outcome_wire: the caller judges the stop reason and the tool input itself, as with Claude: a refusal or an input
        # it cannot read still gives a Response with the usage
        judged = request.outcome_wire
        if blocked and judged:
            return finish(self, request, id=data.get('responseId') or '', model_version=data.get('modelVersion') or '',
                          text='', tool_calls=[], finish_reason='stop', raw_finish_reason=str(blocked), usage=usage, native=[])
        if blocked:
            raise self.error(RefusalError, 'the provider blocked this request', code=str(blocked),
                             category=str(blocked).lower(), usage=usage)
        candidates = data.get('candidates') or []
        if not candidates:
            raise self.error(InvalidResponseError, 'the answer had no candidate')
        candidate = candidates[0]
        parts = (candidate.get('content') or {}).get('parts') or []
        text = ''.join(p.get('text', '') for p in parts if 'text' in p and not p.get('thought'))
        reason = str(candidate.get('finishReason') or '')
        if reason in REFUSED and not judged:
            raise self.error(RefusalError, 'the model declined this request', code=reason, category=reason.lower(),
                             provider_message=candidate.get('finishMessage') or '', partial_text=text, usage=usage)
        if reason == 'MISSING_THOUGHT_SIGNATURE':
            raise self.error(BadRequestError, 'a thought signature was missing from the conversation', code=reason)
        if reason in UNUSABLE:
            raise self.error(InvalidResponseError, 'the model did not produce a usable answer', code=reason,
                             provider_message=candidate.get('finishMessage') or '')
        truncated = reason in TRUNCATED
        calls, n = [], 0
        for part in parts:
            call = part.get('functionCall')
            if isinstance(call, dict):
                calls.append(tool_call(self, call.get('id') or f'{SYNTHETIC_ID}{n}', call.get('name', ''),
                                       call.get('args'), truncated=truncated or judged))
                n += 1
        return finish(self, request, id=data.get('responseId') or '', model_version=data.get('modelVersion') or '',
                      text=text, tool_calls=calls, finish_reason='length' if truncated else 'stop',
                      raw_finish_reason=reason, usage=usage, native=list(parts),
                      provider_data=candidate.get('groundingMetadata') or None)

    def stream_state(self, request: Request, info: ModelInfo) -> StreamState:
        return _Stream(self, request, info)

    def request_id(self, headers) -> str:
        return headers.get('x-request-id', '')

    def classify(self, status: int, headers, body: Any):
        if isinstance(body, list) and body and isinstance(body[0], dict):
            body = body[0]
        err = body.get('error') if isinstance(body, dict) and isinstance(body.get('error'), dict) else {}
        return self._error(status, err)

    def _error(self, status: int, err: Mapping[str, Any]):
        code, message = str(err.get('status') or ''), str(err.get('message') or '')
        details = [d for d in err.get('details') or [] if isinstance(d, dict)]
        reasons = {str(d.get('reason') or '') for d in details}
        retry_after = next((duration_seconds(d.get('retryDelay')) for d in details
                            if str(d.get('@type', '')).endswith('RetryInfo')), None)
        daily = any('perday' in str(v.get('quotaId', '')).lower() for d in details
                    for v in d.get('violations') or [] if isinstance(v, dict))
        if 'API_KEY_INVALID' in reasons or code == 'UNAUTHENTICATED' or 'api key not valid' in message.lower():
            return self.error(AuthenticationError, 'the provider rejected the key', status=status, code=code or 'API_KEY_INVALID')
        # no credit: HTTP 402, or 400 failed_precondition (billing not enabled for the key's project): the key's account,
        # never "try again" (provider page of 15 Dec 2026)
        if status == 402 or code == 'FAILED_PRECONDITION' or 'failed_precondition' in message.lower():
            return self.error(QuotaExceededError, 'no credit on this account', status=status, code=code or 'failed_precondition',
                              provider_message=message)
        if status == 429 and (daily or code == 'QUOTA_EXCEEDED' or 'quota_exceeded' in reasons):
            return self.error(QuotaExceededError, 'the daily quota is used up', status=status, code=code,
                              provider_message=message)
        if code == 'DEADLINE_EXCEEDED':
            return self.error(ProviderTimeoutError, 'the provider timed out', status=status, code=code)
        return self.by_status(status or 500, code, message, retry_after)


class _Stream(StreamState):
    def __init__(self, adapter: GoogleAdapter, request: Request, info: ModelInfo):
        self.adapter, self.request, self.info = adapter, request, info
        self.parts: list[dict] = []
        self.texts: list[str] = []
        self.calls: list[ToolCall] = []
        self.usage: dict[str, Any] = {}
        self.meta: dict[str, Any] = {}
        self.reason = ''
        self.feedback: dict[str, Any] = {}
        self.streamed = 0                # bytes of every streamed piece (the outcome wire's counts)
        self.parts_seen: list = []       # each streamed part with the call made of it
        self.open = ''                   # the open block of the outcome wire: text or thinking

    @property
    def partial_text(self) -> str:
        return ''.join(self.texts)

    @property
    def partial_tool_calls(self) -> tuple:
        return tuple(self.calls)

    def feed(self, event: str, data: str) -> list[StreamEvent]:
        before = len(self.parts_seen)
        events = self._read(event, data)
        return self._wire(self.parts_seen[before:]) if self.request.outcome_wire else events

    def _block(self, kind: str) -> list[StreamEvent]:
        """Open a block of this kind when another (or none) is open; '' closes the open one."""
        if self.open == kind:
            return []
        out = [StreamEvent('block_end')] if self.open else []
        self.open = kind
        return out + ([StreamEvent('block_start', block=kind, kind=kind)] if kind else [])

    def _wire(self, parts: list) -> list[StreamEvent]:
        """The stream format of the new parts: Gemini names no block start or end, so
        a change of the part's kind is one; a call comes whole. Then the final counts and the stop, in the words every
        provider uses (types.py STOP_CODES). A finish that is no answer gets no stop: result() raises it."""
        out: list[StreamEvent] = []
        for part, call in parts:
            self.streamed += len(str(part.get('text') or '').encode('utf-8'))
            if part.get('text') and part.get('thought'):
                out += self._block('thinking')
            elif part.get('text'):
                out += self._block('text') + [StreamEvent('text', text=part['text'])]
            raw = part.get('functionCall')
            if isinstance(raw, dict):
                args = raw.get('args')
                text = args if isinstance(args, str) else json.dumps(args or {}, ensure_ascii=False)
                self.streamed += len(text.encode('utf-8'))
                out += self._block('') + [StreamEvent('block_start', block=str(raw.get('name') or ''), kind='tool_use'),
                                          StreamEvent('tool_input', text=text), StreamEvent('block_end')]
                if call is not None:
                    out.append(StreamEvent('tool_call', tool_call=call))
        if not self.finished:
            return out + ([StreamEvent('usage', usage={**self.usage, 'streamed_bytes': self.streamed})] if parts else [])
        out += self._block('') + [StreamEvent('usage', usage={**self.usage, 'streamed_bytes': self.streamed, 'final': True})]
        if self.feedback or self.reason in REFUSED:
            return out + [StreamEvent('stop', text='refusal')]
        if self.reason in UNUSABLE or self.reason == 'MISSING_THOUGHT_SIGNATURE':
            return out
        return out + [StreamEvent('stop', text='max_tokens' if self.reason in TRUNCATED else
                                  'tool_use' if self.calls else 'end_turn')]

    def _read(self, event: str, data: str) -> list[StreamEvent]:
        value = parse_json(data)
        if isinstance(value, list) and value and isinstance(value[0], dict):
            value = value[0]
        ev = value if isinstance(value, dict) else load_event(self.adapter, data)
        if isinstance(ev.get('error'), dict):
            error = self.adapter._error(int(ev['error'].get('code') or 500), ev['error'])
            error.status = None
            raise error
        for key in ('responseId', 'modelVersion'):
            if ev.get(key):
                self.meta[key] = ev[key]
        self.usage.update(ev.get('usageMetadata') or {})
        if (ev.get('promptFeedback') or {}).get('blockReason'):
            self.feedback = ev['promptFeedback']
            self.finished = True
            return []
        events = []
        candidates = ev.get('candidates') or []
        if candidates:
            self.waiting = False   # Gemini sends nothing while it thinks; the first chunk starts the answer
            candidate = candidates[0]
            for part in (candidate.get('content') or {}).get('parts') or []:
                self._keep(part)
                made = None
                if not (part.get('thought') and self.usage.get('thoughtsTokenCount')):
                    self.count_piece(part.get('text'))
                if part.get('functionCall'):
                    self.count_piece(json.dumps(part['functionCall'], ensure_ascii=False))
                if 'text' in part and not part.get('thought') and part['text']:
                    self.texts.append(part['text'])
                    events.append(StreamEvent('text', text=part['text']))
                call = part.get('functionCall')
                if isinstance(call, dict):
                    arguments = loads_arguments(call.get('args'))
                    if arguments is not None:
                        tc = ToolCall(call.get('id') or f'{SYNTHETIC_ID}{len(self.calls)}', call.get('name', ''), arguments)
                        self.calls.append(tc)
                        made = tc
                        events.append(StreamEvent('tool_call', tool_call=tc))
                self.parts_seen.append((part, made))
            if candidate.get('finishReason'):
                self.reason = candidate['finishReason']
                self.meta['finishMessage'] = candidate.get('finishMessage')
                self.finished = True
        return events

    def _keep(self, part: dict):
        """Merge consecutive plain text pieces; keep every other part (signatures, calls) exactly."""
        if set(part) == {'text'} and self.parts and set(self.parts[-1]) == {'text'}:
            self.parts[-1] = {'text': self.parts[-1]['text'] + part['text']}
        else:
            self.parts.append(dict(part))

    def result(self) -> Response:
        candidate = {'content': {'role': 'model', 'parts': self.parts}, 'finishReason': self.reason,
                     'finishMessage': self.meta.get('finishMessage')}
        data = {'responseId': self.meta.get('responseId', ''), 'modelVersion': self.meta.get('modelVersion', ''),
                'usageMetadata': self.usage, 'candidates': [candidate] if not self.feedback else [],
                'promptFeedback': self.feedback}
        return self.adapter.parse(data, self.request, self.info)
