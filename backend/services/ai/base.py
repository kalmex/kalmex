"""What every provider adapter has in common.

An adapter is pure translation: shared Request -> provider body, provider body -> shared Response,
provider stream events -> shared StreamEvents, provider error -> named error. It never sends anything
itself; services.ai.client does the sending, timing, retrying and logging for all three providers.
"""
from __future__ import annotations

from typing import Any, Mapping

from services.ai import catalog
from services.ai.catalog import ModelInfo
from services.ai.errors import (AuthenticationError, BadRequestError, InputTooLongError, InvalidResponseError,
                                ModelNotFoundError, PermissionDeniedError, ProviderError, ProviderTimeoutError,
                                QuotaExceededError, RateLimitError, ServerError, UnsupportedFeatureError)
from services.ai.sealed import open_tree
from services.ai.types import Message, Native, Request, Response, StreamEvent, Text, ToolCall, ToolResult, Usage
from services.ai.wire import loads_arguments, parse_json, redact


class Adapter:
    provider = ''
    native_scope = 'model'   # 'provider': replay native content to any model of the provider

    def __init__(self, key: str, *, base_url: str | None = None):
        self._key = key
        self.config = catalog.provider_config(self.provider)
        self.base_url = (base_url or self.config['base_url']).rstrip('/')

    def __repr__(self) -> str:
        return f'{type(self).__name__}(base_url={self.base_url!r})'

    # -- to implement -------------------------------------------------------------------------------
    def build(self, request: Request, info: ModelInfo, *, stream: bool) -> tuple[str, dict, dict]:
        raise NotImplementedError

    def parse(self, data: Mapping[str, Any], request: Request, info: ModelInfo) -> Response:
        raise NotImplementedError

    def stream_state(self, request: Request, info: ModelInfo) -> 'StreamState':
        raise NotImplementedError

    def classify(self, status: int, headers: Mapping[str, str], body: Any) -> ProviderError:
        raise NotImplementedError

    def request_id(self, headers: Mapping[str, str]) -> str:
        return ''

    def line_parser(self):
        """The reader of a streamed body: server-sent events, unless the provider streams another way."""
        from services.ai.wire import SSEParser
        return SSEParser()

    # -- shared helpers -----------------------------------------------------------------------------
    def secrets(self) -> tuple:
        return (self._key,)

    def native_for(self, message: Message, request: Request):
        native = message.native
        if native is None or native.provider != self.provider:
            return None
        if self.native_scope == 'model' and native.model != request.model:
            return None
        return open_tree(native.data)

    def wire_arguments(self, call) -> dict:
        """A tool call of the assistant's history, replayed to the provider exactly as the model wrote it."""
        return open_tree(dict(call.arguments))

    def error(self, cls, message: str, *, status: int | None = None, code: str = '', provider_message: str = '',
              retry_after: float | None = None, request_id: str = '', **extra) -> ProviderError:
        return cls(message, provider=self.provider, status=status, code=code, retry_after=retry_after,
                   request_id=request_id, provider_message=redact(provider_message, self.secrets()), **extra)

    def by_status(self, status: int, code: str, message: str, retry_after: float | None) -> ProviderError:
        """The common HTTP status rules; providers handle their special cases before calling this."""
        low = message.lower()
        if status in (400, 403) and any(w in f'{code} {low}'.lower() for w in (
                'usage limit', 'regain access', 'insufficient_quota', 'billing_hard_limit', 'credit balance',
                'resource_exhausted', 'spending limit')):
            # a spending limit by the provider's type or words, not a broken request
            cls, text = QuotaExceededError, 'the account spending limit is reached'
        elif status == 401:
            cls, text = AuthenticationError, 'the provider rejected the key'
        elif status == 403:
            cls, text = PermissionDeniedError, 'the key is not allowed to do this'
        elif status == 404:
            cls, text = ModelNotFoundError, 'the model or endpoint was not found for this key'
        elif status == 402:
            cls, text = QuotaExceededError, 'billing problem or no credits left'
        elif status == 413:
            cls, text = InputTooLongError, 'the request is too large'
        elif status == 408 or status == 504:
            cls, text = ProviderTimeoutError, 'the provider timed out'
        elif status == 429:
            cls, text = RateLimitError, 'too many requests'
        elif status >= 500 or status == 409:
            cls, text = ServerError, 'the provider failed or is overloaded'
        elif any(s in low for s in ('too long', 'context window', 'context length', 'maximum context',
                                    'exceeds the maximum number of tokens', 'input token count')):
            cls, text = InputTooLongError, 'the prompt does not fit the model context window'
        else:
            cls, text = BadRequestError, 'the provider rejected the request'
        return self.error(cls, text, status=status, code=code, provider_message=message, retry_after=retry_after)


class StreamState:
    """Collects one streamed answer. feed() returns the events to pass on; result() builds the Response.

    `waiting` is True while silence is normal: before the answer starts and while the model thinks
    (providers send nothing during hidden reasoning; a measured Claude Haiku 5.5 run stayed silent for
    29.6 s). Once the answer is being written, a silence longer than Request.idle_timeout is a dead stream,
    unless `unseen_call` says that a tool call may be under way.
    """

    finished = False
    waiting = True
    billable = None

    def count_piece(self, piece):
        if self.billable is not None and isinstance(piece, str) and piece:
            self.billable.add(piece)

    def feed(self, event: str, data: str) -> list[StreamEvent]:
        raise NotImplementedError

    def result(self) -> Response:
        raise NotImplementedError

    @property
    def partial_text(self) -> str:
        return ''

    @property
    def partial_tool_calls(self) -> tuple:
        return ()

    @property
    def unseen_call(self) -> bool:
        """Whether a tool call may be written at this moment without a sign of it: a company that sends one only when it is whole."""
        return False


def load_event(adapter: Adapter, data: str) -> dict:
    value = parse_json(data)
    if not isinstance(value, dict):
        raise adapter.error(InvalidResponseError, 'a stream event was not valid JSON')
    return value


BROKEN_CALL = 'broken_call'


def tool_call(adapter: Adapter, call_id: str, name: str, raw_arguments, *, truncated: bool) -> ToolCall | None:
    """A ToolCall with parsed arguments. Unparseable arguments are an error (BROKEN_CALL: the same model is asked once more) unless the
    answer was cut by the output limit, in which case the incomplete call is dropped (finish_reason says 'length', cut_call that it was there)."""
    arguments = loads_arguments(raw_arguments)
    if arguments is None:
        if truncated:
            return None
        raise adapter.error(InvalidResponseError, f'tool call {name!r} arguments are not a JSON object', code=BROKEN_CALL)
    return ToolCall(call_id, name, arguments)


def finish(adapter: Adapter, request: Request, *, id: str, model_version: str, text: str, tool_calls,
           finish_reason: str, raw_finish_reason: str, usage: Usage, native, provider_data=None) -> Response:
    """Shared last step: parse JSON output, build the assistant message to append to the conversation."""
    tool_calls = list(tool_calls)
    calls = tuple(c for c in tool_calls if c is not None)
    if calls and finish_reason == 'stop':
        finish_reason = 'tool_calls'
    value = None
    if request.json_output is not None and finish_reason != 'length' and not calls:
        value = parse_json(text)
        if value is None:
            raise adapter.error(InvalidResponseError, 'the answer was not the requested JSON')
    parts = ((Text(text),) if text else ()) + calls
    message = Message('assistant', parts, Native(adapter.provider, request.model, native))
    return Response(provider=adapter.provider, model=request.model, model_version=model_version, id=id,
                    text=text, tool_calls=calls, json=value, finish_reason=finish_reason, usage=usage,
                    message=message, raw_finish_reason=raw_finish_reason, cut_call=len(calls) < len(tool_calls), provider_data=provider_data)


def system_parts(request: Request) -> list[Text]:
    """The system instructions as Text parts; Request.cache marks the last one as the cache point."""
    if isinstance(request.system, str):
        parts = [Text(request.system)] if request.system.strip() else []
    else:
        parts = [p for p in request.system if p.text.strip()]
    if request.cache and parts and not parts[-1].cache:
        parts[-1] = Text(parts[-1].text, cache=True)
    return parts


def ordered_user_parts(message: Message) -> list:
    """Tool results first: Anthropic requires it and the others do not mind."""
    return [p for p in message.parts if isinstance(p, ToolResult)] + \
           [p for p in message.parts if not isinstance(p, ToolResult)]


def cache_marks(request: Request, *, tools_mark: bool = False) -> list[str]:
    """The lifetime ('long' or 'short') of every cache point the request asks for, in the order the provider renders
    them: the tools (`tools_mark`: the Anthropic adapter marks the last tool when Request.cache has no system part to
    mark), the system parts, the conversation, then the automatic mark of Request.cache. The one place the marks are
    counted and ordered."""
    system = system_parts(request)
    stable = request.stable_cache_ttl or request.cache_ttl
    marks = [stable] if tools_mark and request.cache and request.tools and not system else []
    marks += [stable for p in system if p.cache]
    for message in request.messages:
        marks += [request.cache_ttl for p in message.parts if isinstance(p, Text) and p.cache]
    if request.cache:
        marks.append(request.cache_ttl)
    return marks


def check_breakpoints(adapter: Adapter, request: Request, *, limit: int = 4, ordered: bool = False):
    """At most `limit` cache points; with `ordered` (Anthropic) a long lifetime never after a short one (the provider
    answers 400 to both: its reference on prompt caching, "entries with the longer TTL must appear before shorter
    ones")."""
    marks = cache_marks(request, tools_mark=ordered)
    if len(marks) > limit:
        raise adapter.error(UnsupportedFeatureError, f'at most {limit} cache points per request ({len(marks)} asked)')
    if ordered and 'short' in marks and 'long' in marks[marks.index('short'):]:
        raise adapter.error(UnsupportedFeatureError, 'a long-lived cache point cannot come after a short-lived one')
