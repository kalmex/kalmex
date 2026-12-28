"""Go/no-go test 5, offline: no added delay and no key leak.

A canary key is used on every path of all three providers (answers, streams, each failure kind) with all
logging at DEBUG; the canary must appear nowhere: not in logs, error texts, tracebacks or reprs. The added
delay is measured against Anthropic's own Python library on the same local server, so only client
overhead is compared. The live comparison over the network is in tools/measure/ai_provider_check.py.
"""
import asyncio
import io
import json
import logging
import secrets
import statistics
import time
import traceback

import httpx
import pytest

from services import ai
from services.ai import conformance
from services.ai.retry import RetryPolicy
from _ai_fakes import MODELS, Capture, CuttingServer, answer, live_check_module, local_client, long_stream, run

CANARY = 'sk-' + 'ant-api03-CANARY-' + secrets.token_hex(24)     # built at run time, so no key-shaped literal
PROVIDERS = tuple(MODELS)


def failing(status, body):
    return lambda r: httpx.Response(status, content=json.dumps(body).encode(), headers={'retry-after': '0'})


def raising(exc):
    def handler(request):
        raise exc('failed', request=request)
    return handler


async def every_path(seen: list):
    async def attempt(request, capture, stream=False):
        try:
            async with capture.client() as client:
                if stream:
                    async for event in ai.stream(request, http=client, key=CANARY, retry=RetryPolicy(max_retries=1, base_delay=0)):
                        seen.append(repr(event))
                else:
                    seen.append(repr(await ai.complete(request, http=client, key=CANARY,
                                                       retry=RetryPolicy(max_retries=1, base_delay=0))))
        except ai.ProviderError as exc:
            seen.extend([str(exc), repr(exc), ''.join(traceback.format_exception(exc)), json.dumps(exc.safe_dict()),
                         repr(vars(exc)), exc.provider_message])
            assert exc.__cause__ is None and exc.__context__ is None and exc.__suppress_context__

    for provider in PROVIDERS:
        plain = conformance.BY_NAME['plain'].build(MODELS[provider], None)
        stream = conformance.BY_NAME['stream'].build(MODELS[provider], None)
        await attempt(plain, Capture(lambda r, p=provider: answer(p, 'plain')))
        await attempt(stream, Capture(lambda r, p=provider: answer(p, 'stream')), stream=True)
        echo = {'error': {'type': 'authentication_error', 'code': 'invalid_api_key', 'status': 'UNAUTHENTICATED',
                          'message': f'Incorrect API key provided: {CANARY}'}}
        for status in (401, 400, 429, 500, 503):
            await attempt(plain, Capture(failing(status, echo)))
            await attempt(stream, Capture(failing(status, echo)), stream=True)
        for exc in (httpx.ConnectError, httpx.ReadTimeout, httpx.RemoteProtocolError):
            await attempt(plain, Capture(raising(exc)))
            await attempt(stream, Capture(raising(exc)), stream=True)
        adapter = ai.adapter_for(provider, key=CANARY)
        seen.extend([repr(adapter), str(adapter), repr(vars(adapter).keys())])
        async with CuttingServer(long_stream(provider, ['word '] * 200)) as server:
            server.cut_at = 3000
            async with local_client() as client:
                try:
                    async for event in ai.stream(stream, http=client, base_url=server.url, key=CANARY):
                        seen.append(repr(event))
                except ai.ProviderError as exc:
                    seen.extend([str(exc), repr(exc), ''.join(traceback.format_exception(exc))])


def test_a_canary_key_appears_nowhere():
    buffer = io.StringIO()
    handler = logging.StreamHandler(buffer)
    root = logging.getLogger()
    old_level = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    for name in ('httpx', 'httpcore', 'kalmex.ai', 'asyncio'):
        logging.getLogger(name).setLevel(logging.DEBUG)
    seen = []
    try:
        run(every_path(seen))
    finally:
        root.removeHandler(handler)
        root.setLevel(old_level)
    text = '\n'.join(seen) + buffer.getvalue()
    assert len(seen) > 100
    logged = buffer.getvalue()
    assert 'HTTP Request' in logged and 'ai google gemini-3.8-flash' in logged   # logging was on; it never carries the key
    assert text.count(CANARY) == 0
    assert text.count(CANARY[12:40]) == 0                # not even a fragment


def test_provider_text_that_echoes_a_key_is_redacted():
    adapter = ai.adapter_for('openai', key=CANARY)
    error = adapter.classify(401, httpx.Headers(), {'error': {'code': 'invalid_api_key', 'message': f'bad key {CANARY}'}})
    assert CANARY not in repr(vars(error)) and isinstance(error, ai.AuthenticationError)
    error = adapter.classify(400, httpx.Headers(), {'error': {'code': 'x', 'message': 'echo ' + 'sk-' + 'proj-' + 'q' * 30}})
    assert 'q' * 30 not in error.provider_message


def test_no_added_delay_against_anthropics_own_library_on_a_local_server():
    anthropic = pytest.importorskip('anthropic')
    script = live_check_module()

    async def scenario(runs=60):
        events = (live_check_module().FIXTURES / 'anthropic' / 'stream.sse').read_bytes()
        server, url = await script.local_sse_server(events)
        sdk = anthropic.AsyncAnthropic(base_url=url, api_key='local-test-key', max_retries=0)
        request = ai.Request(model='claude-haiku-5-5', messages=(ai.Message.user('Say hello.'),), max_output_tokens=256)
        async with local_client() as http:
            async def ours():
                started = time.perf_counter()
                async for event in ai.stream(request, http=http, base_url=url, key='local-test-key'):
                    if event.type == 'text':
                        return time.perf_counter() - started

            async def theirs():
                started = time.perf_counter()
                async with sdk.messages.stream(model='claude-haiku-5-5', max_tokens=256,
                                               messages=[{'role': 'user', 'content': 'Say hello.'}]) as stream:
                    async for _ in stream.text_stream:
                        return time.perf_counter() - started
            try:
                for _ in range(5):
                    await ours()
                    await theirs()
                a, b = [], []
                for i in range(runs):
                    first, second = (ours, theirs) if i % 2 else (theirs, ours)
                    x, y = await first(), await second()
                    (a if first is ours else b).append(x)
                    (b if first is ours else a).append(y)
            finally:
                await sdk.close()
                server.close()
        return statistics.median(a), statistics.median(b)
    ours, theirs = asyncio.run(scenario())
    assert (ours - theirs) * 1000 < 50, (ours, theirs)
