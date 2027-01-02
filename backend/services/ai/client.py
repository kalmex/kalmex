"""Send a shared Request to its provider: one interface for Anthropic, OpenAI and Google.

    from services.ai import Request, Message, complete, stream
    answer = await complete(Request(model='claude-haiku-5-5', messages=[Message.user('Hello')]))
    async for event in stream(request):      # events: text, tool_call, then one done with the Response
        ...

This module owns sending, time limits, retries and logging for all providers. Logs carry only the
provider, model, error kind, HTTP status, attempt number and token counts: never keys, headers,
prompts, answers or provider error text.
"""
from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
from typing import AsyncIterator, Awaitable, Callable

import httpx

from services.ai import catalog
from services.ai.anthropic_adapter import AnthropicAdapter
from services.ai.base import Adapter
from services.ai.errors import (BadRequestError, InvalidResponseError, NetworkError, NotConfiguredError,
                                ProviderError, ProviderTimeoutError, RefusalError, StreamInterruptedError,
                                UnsupportedFeatureError)
from services.ai.google_adapter import GoogleAdapter
from services.ai.local_adapter import LocalAdapter
from services.ai.openai_adapter import OpenAIAdapter
from services.ai.retry import RetryPolicy
from services.ai.types import Image, Request, Response, StreamEvent, TOOL_CHOICES
from services.ai.wire import parse_json

logger = logging.getLogger('kalmex.ai')
# 'local': a model on the owner's own computer; sent only through services/ai/local_models.py, which checks the
# address and writes the usage ledger row first
ADAPTERS = {'anthropic': AnthropicAdapter, 'openai': OpenAIAdapter, 'google': GoogleAdapter, 'local': LocalAdapter}
KEY_OPTIONAL = ('local',)       # a local server may run without a key
DEFAULT_RETRY = RetryPolicy()
CONNECT_SECONDS = 5.0
MAX_ERROR_BODY = 64_000


def adapter_for(provider: str, *, key: str | None = None, base_url: str | None = None) -> Adapter:
    if provider not in ADAPTERS:
        raise NotConfiguredError(f'no adapter for provider {provider!r}', provider=provider)
    key = key if key is not None else catalog.credential(provider)
    if provider in KEY_OPTIONAL:
        return ADAPTERS[provider](key or '', base_url=base_url)
    if not key:
        raise NotConfiguredError('no API key is configured for this provider', provider=provider)
    return ADAPTERS[provider](key, base_url=base_url)


def prepare(request: Request, *, key: str | None = None, base_url: str | None = None):
    """Check the request against the model's catalog entry before anything is sent."""
    info = catalog.model_info(request.model, request.provider)
    adapter = adapter_for(info.provider, key=key, base_url=base_url)

    def unsupported(message):
        return adapter.error(UnsupportedFeatureError, message)
    if not request.messages:
        raise adapter.error(BadRequestError, 'a request needs at least one message')
    if request.messages[0].role != 'user':
        raise adapter.error(BadRequestError, 'the conversation must start with a user message')
    if type(request.max_output_tokens) is not int or request.max_output_tokens < 1:
        raise adapter.error(BadRequestError, 'max_output_tokens must be a positive whole number')
    limit = (info.entry or {}).get('max_output_tokens')
    if limit and request.max_output_tokens > limit:
        raise unsupported(f'this model writes at most {limit} output tokens')
    if request.effort and info.known and request.effort not in info.efforts:
        raise unsupported(f'effort {request.effort!r} is not offered by this model')
    names = {t.name for t in request.tools}
    if request.tool_choice not in TOOL_CHOICES and request.tool_choice not in names:
        raise adapter.error(BadRequestError, f'tool_choice {request.tool_choice!r} is not one of the tools')
    if request.tools and request.tool_choice not in ('auto', 'none') and not info.forced_tool_choice:
        raise unsupported('this model cannot be forced to call a tool; use tool_choice="auto" and say so in the prompt')
    if not info.image_input and any(isinstance(p, Image) for m in request.messages for p in m.parts):
        raise unsupported('this model does not read images')
    if request.json_output is not None and not info.json_output:
        raise unsupported('this model does not offer structured JSON output')
    check_thinking(request, info, unsupported)
    return adapter, info


EFFORTS_UP_TO_HIGH = (None, 'low', 'medium', 'high')     # None: the provider's default, at most high


def check_thinking(request: Request, info, unsupported):
    """The thinking setting a request asks for, against what the model accepts
    (the provider's reference for Sonnet 5.5): a type the catalog entry does not list is refused before
    sending; `between_tools` takes no other field and an effort of high or below; `disabled` an effort of high or
    below; a thinking setting for another provider's model is refused (it would be dropped silently)."""
    thinking = request.thinking
    if not thinking:
        return
    kind = thinking.get('type')
    if info.provider != 'anthropic':
        raise unsupported('a thinking setting is an Anthropic field; this model is not Anthropic')
    if info.thinking_types is not None and kind not in info.thinking_types:
        raise unsupported(f'thinking {kind!r} is not accepted by this model')
    if kind == 'between_tools' and set(thinking) != {'type'}:
        raise unsupported('thinking between_tools takes no other field')
    if kind in ('between_tools', 'disabled') and request.effort not in EFFORTS_UP_TO_HIGH:
        raise unsupported(f'thinking {kind!r} needs an effort of high or below')


def with_time_limit(request: Request) -> Request:
    """The request with its attempt time limit filled in when it set none (catalog.attempt_seconds)."""
    if request.timeout is not None:
        return request
    return dataclasses.replace(request, timeout=catalog.attempt_seconds(
        request.model, request.max_output_tokens, request.thinking_timeout))


# The longest silence of a company that may be writing a call unseen: 9,000 tokens at the planned speed. Longer, a person only waits for a
# connection that is dead. Not measured with a real Gemini yet.
UNSEEN_CALL_SECONDS = 180.0


def _silence(request: Request, state) -> float | None:
    """Seconds without a sign of life that are still work: before the answer and while it is written, and as long as writing a tool call
    takes where one may be under way unseen (StreamState.unseen_call), within UNSEEN_CALL_SECONDS."""
    limit = request.thinking_timeout if state.waiting else request.idle_timeout
    if limit is None or not (request.tools and request.tool_choice != 'none' and state.unseen_call):
        return limit
    return max(limit, min(UNSEEN_CALL_SECONDS, catalog.writing_seconds(request.model, request.max_output_tokens)))


def _encode(body: dict) -> bytes:
    return json.dumps(body, ensure_ascii=False, separators=(',', ':')).encode('utf-8')


def _client(http: httpx.AsyncClient | None) -> httpx.AsyncClient:
    if http is not None:
        return http
    from services.provider_http import get
    return get()


def background_http() -> httpx.AsyncClient:
    """The connections of background work, apart from those the conversation answers on."""
    from services.provider_http import get
    return get(background=True)


def _transport_error(adapter: Adapter, exc: BaseException, request: Request, *, silence: float | None = None) -> ProviderError:
    """Turn an httpx or asyncio failure into a named error. The original exception is dropped on purpose:
    httpx keeps the request (with its key header) on it, so it must not travel up with the error."""
    if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
        what = (f'no data for {silence:g} s inside the stream' if silence is not None
                else f'no complete answer within {request.timeout:g} s')
        error = adapter.error(ProviderTimeoutError, what, code=type(exc).__name__)
        if type(exc).__name__ not in ('ConnectTimeout', 'PoolTimeout'):
            error.retryable = False      # the request went out: the attempt may be billed (services/ai/retry.py)
        return error
    return adapter.error(NetworkError, 'the connection failed', code=type(exc).__name__)


def _detached(error: ProviderError) -> ProviderError:
    """Cut every link to the exception that caused this one: an httpx exception keeps the request, and the
    request keeps the key header."""
    error.__cause__ = error.__context__ = None
    error.__suppress_context__ = True
    return error


def _log_failure(error: ProviderError, attempt: int, wait: float | None):
    if wait is None:
        logger.warning('ai %s %s failed: %s status=%s code=%s attempts=%d', error.provider, error.model,
                       error.kind, error.status, error.code, attempt)
    else:
        logger.warning('ai %s %s attempt %d failed: %s status=%s; retrying in %.2fs', error.provider, error.model,
                       attempt, error.kind, error.status, wait)


def _finalise(result: Response, request: Request, *, attempts: int, request_id: str, started: float,
              first_token: float | None) -> Response:
    loop = asyncio.get_running_loop()
    result = dataclasses.replace(result, attempts=attempts, request_id=request_id or result.request_id,
                                 cost_usd=catalog.cost(request.model, result.usage),
                                 first_token_seconds=None if first_token is None else first_token - started,
                                 total_seconds=loop.time() - started)
    logger.info('ai %s %s ok: finish=%s in=%d out=%d reasoning=%d cache_read=%d cache_write=%d attempts=%d seconds=%.2f',
                result.provider, result.model, result.finish_reason, result.usage.input_tokens,
                result.usage.output_tokens, result.usage.reasoning_tokens, result.usage.cache_read_tokens, result.usage.cache_write_tokens,
                attempts, result.total_seconds)
    return result


async def complete(request: Request, *, http: httpx.AsyncClient | None = None, retry: RetryPolicy | None = None,
                   key: str | None = None, base_url: str | None = None, stream: bool = False,
                   progress=None, on_text: Callable[[str], Awaitable[None]] | None = None,
                   sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> Response:
    """One finished answer. With stream=True (or on_text) the answer is streamed and on_text gets each piece."""
    if stream or on_text is not None:
        final = None
        async for event in stream_events(request, http=http, retry=retry, key=key, base_url=base_url,
                                         sleep=sleep, progress=progress):
            if event.type == 'text' and on_text is not None:
                await on_text(event.text)
            elif event.type == 'done':
                final = event.response
        return final
    retry = retry or DEFAULT_RETRY
    adapter, info = prepare(request, key=key, base_url=base_url)
    request = with_time_limit(request)
    url, headers, body = adapter.build(request, info, stream=False)
    content = _encode(body)
    if progress is not None:
        progress.body = body
    client = _client(http)
    loop = asyncio.get_running_loop()
    started = loop.time()
    attempt = 0
    while True:
        attempt += 1
        try:
            try:
                async with asyncio.timeout(request.timeout):
                    built = client.build_request('POST', url, headers=headers, content=content, timeout=httpx.Timeout(
                        request.timeout, connect=min(CONNECT_SECONDS, request.timeout)))
                    response = await client.send(progress.watch(built) if progress is not None else built)
            except (TimeoutError, httpx.TransportError) as exc:
                raise _transport_error(adapter, exc, request) from None
            request_id = adapter.request_id(response.headers)
            if progress is not None:
                progress.request_ref = request_id
            if response.status_code >= 400:
                raise adapter.classify(response.status_code, response.headers, parse_json(response.content[:MAX_ERROR_BODY]))
            data = parse_json(response.content)
            if not isinstance(data, dict):
                raise adapter.error(InvalidResponseError, 'the answer was not a JSON object', status=response.status_code)
            result = adapter.parse(data, request, info)
            return _finalise(result, request, attempts=attempt, request_id=request_id, started=started, first_token=None)
        except ProviderError as caught:
            error = caught
        error.model, error.attempts = request.model, attempt
        wait = retry.delay(error, attempt - 1)
        _log_failure(error, attempt, wait)
        if wait is None:
            raise _detached(error)      # raised outside the handler, so nothing is chained to it
        await sleep(wait)


async def stream_events(request: Request, *, http: httpx.AsyncClient | None = None, retry: RetryPolicy | None = None,
                        key: str | None = None, base_url: str | None = None,
                        progress=None, sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> AsyncIterator[StreamEvent]:
    """Stream one answer: text and tool_call events as they arrive, then a single done event.

    A failure before the first event is retried like complete(). After the first event a failure raises
    StreamInterruptedError carrying the partial text, so the caller never sees a piece twice. A silent
    connection is given up after request.idle_timeout seconds while the answer is written and after
    request.thinking_timeout before it starts or while the model thinks (the first byte included; `_silence`), the
    whole attempt after request.timeout (default: catalog.attempt_seconds).
    """
    retry = retry or DEFAULT_RETRY
    adapter, info = prepare(request, key=key, base_url=base_url)
    request = with_time_limit(request)
    url, headers, body = adapter.build(request, info, stream=True)
    content = _encode(body)
    if progress is not None:
        progress.body = body
    client = _client(http)
    loop = asyncio.get_running_loop()
    started = loop.time()
    attempt = 0
    while True:
        attempt += 1
        state = adapter.stream_state(request, info)
        if progress is not None:
            state.billable = progress.billable
        delivered, first_token, request_id, response = False, None, '', None
        deadline = loop.time() + request.timeout
        # the answer's first byte counts as silence before the answer: a provider that says
        # nothing at all is given up after thinking_timeout, not only after the whole attempt
        silence = _silence(request, state)
        first_byte = deadline if silence is None else min(deadline, loop.time() + silence)
        try:
            try:
                built = client.build_request('POST', url, headers=headers, content=content, timeout=httpx.Timeout(
                    request.timeout, connect=min(CONNECT_SECONDS, request.timeout), read=request.timeout))
                if progress is not None:
                    progress.watch(built)
                async with asyncio.timeout_at(first_byte):
                    response = await client.send(built, stream=True)
            except (TimeoutError, httpx.TransportError) as exc:
                silent = silence if first_byte < deadline and not isinstance(exc, httpx.TransportError) else None
                raise _transport_error(adapter, exc, request, silence=silent) from None
            request_id = adapter.request_id(response.headers)
            if progress is not None:
                progress.request_ref, progress.answered = request_id, True
            if response.status_code >= 400:
                try:
                    async with asyncio.timeout_at(deadline):
                        raw = await response.aread()
                except (TimeoutError, httpx.TransportError):
                    raw = b''
                raise adapter.classify(response.status_code, response.headers, parse_json(raw[:MAX_ERROR_BODY]))
            parser = adapter.line_parser()
            lines = response.aiter_lines().__aiter__()
            while True:
                remaining = deadline - loop.time()
                silence = _silence(request, state)
                wait, since = remaining if silence is None else min(silence, remaining), loop.time()
                try:
                    if wait <= 0:
                        raise TimeoutError
                    async with asyncio.timeout(wait):
                        line = await lines.__anext__()
                except StopAsyncIteration:
                    line = None
                except (TimeoutError, httpx.TimeoutException) as exc:
                    if state.finished:
                        break   # everything arrived; the connection just stayed open
                    if progress is not None:
                        progress.silent = loop.time() - since
                    raise _transport_error(adapter, exc, request,
                                           silence=wait if wait < remaining else None) from None
                except httpx.TransportError as exc:
                    if state.finished:
                        break
                    raise _transport_error(adapter, exc, request) from None
                for name, data in (parser.flush() if line is None else parser.feed(line)):
                    events = state.feed(name, data)
                    if progress is not None:
                        progress.observe(state)
                    for event in events:
                        if not delivered and event.type != 'usage':     # counts, not the answer's first token
                            delivered, first_token = True, loop.time()
                        yield event
                if line is None:
                    break
            if not state.finished:
                raise adapter.error(StreamInterruptedError, 'the stream ended before the provider finished it',
                                    cause='network', partial_text=state.partial_text,
                                    partial_tool_calls=state.partial_tool_calls)
            result = state.result()
            result = _finalise(result, request, attempts=attempt, request_id=request_id, started=started,
                               first_token=first_token)
            yield StreamEvent('done', response=result)
            return
        except ProviderError as caught:
            error = caught
        finally:
            if response is not None:
                await response.aclose()
        error.model, error.attempts = request.model, attempt
        error.request_id = error.request_id or request_id
        if not error.partial_text and not isinstance(error, StreamInterruptedError):
            error.partial_text = state.partial_text
        if delivered and not state.finished and not isinstance(error, (RefusalError, StreamInterruptedError)):
            error = adapter.error(StreamInterruptedError, 'the stream stopped before the provider finished it',
                                  cause=error.kind, status=error.status, code=error.code,
                                  request_id=error.request_id, partial_text=state.partial_text,
                                  partial_tool_calls=state.partial_tool_calls)
            error.model, error.attempts = request.model, attempt
        wait = None if delivered else retry.delay(error, attempt - 1)
        _log_failure(error, attempt, wait)
        if wait is None:
            raise _detached(error)      # raised outside the handler, so nothing is chained to it
        await sleep(wait)


async def stream(request: Request, **kw) -> AsyncIterator[StreamEvent]:
    """Alias of stream_events, for `async for event in ai.stream(request)`."""
    async for event in stream_events(request, **kw):
        yield event
