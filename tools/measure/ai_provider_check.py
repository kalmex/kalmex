"""Live checks for the AI provider adapters. This spends real money: run it on purpose.

    python tools/measure/ai_provider_check.py --env-file PATH [--providers anthropic,openai,google]
                                        [--tests 1,2,3,4,5] [--record-fixtures] [--budget 1.0]

Keys come from the environment, or from --env-file (loaded without printing). A provider without a key is
reported as "pending: needs a key". Results go to one JSON file per provider. Test 5 compares
time to first token with Anthropic's own Python library, so run it where the `anthropic` package (2.x)
is installed. No owner or customer data is sent: the prompts are generic.
"""
from __future__ import annotations

import argparse
import asyncio
import dataclasses
import io
import json
import logging
import os
import secrets
import statistics
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / 'backend'
sys.path.insert(0, str(BACKEND))

import httpx  # noqa: E402

from services import ai  # noqa: E402
from services.ai import catalog  # noqa: E402
from services.ai.retry import RetryPolicy  # noqa: E402
from services.ai.sealed import open_text  # noqa: E402
from tests import ai_conformance as conformance  # noqa: E402

EVIDENCE = ROOT / 'backend' / 'logs' / 'ai-providers'
FIXTURES = BACKEND / 'tests' / 'fixtures' / 'ai'
TEST_MODELS = {'anthropic': 'claude-haiku-5-5', 'openai': 'gpt-6-luna', 'google': 'gemini-3.8-flash'}
LOG = io.StringIO()


class BudgetExceeded(RuntimeError):
    pass


class Budget:
    def __init__(self, limit: float):
        self.limit, self.spent, self.items = limit, 0.0, []

    def add(self, what: str, model: str, usage: ai.Usage | None, cost: float | None = None):
        if cost is None and usage is not None:
            cost = catalog.cost(model, usage) or 0.0
        self.spent += cost or 0.0
        self.items.append({'what': what, 'model': model, 'usd': round(cost or 0.0, 6)})

    def check(self, upcoming: float = 0.0):
        if self.spent + upcoming > self.limit:
            raise BudgetExceeded(f'budget {self.limit} USD would be exceeded (spent {self.spent:.4f})')


# -- wire recording ----------------------------------------------------------------------------------
class _Tee(httpx.AsyncByteStream):
    def __init__(self, inner, sink: list):
        self.inner, self.sink = inner, sink

    async def __aiter__(self):
        async for chunk in self.inner:
            self.sink.append(chunk)
            yield chunk

    async def aclose(self):
        await self.inner.aclose()


class Recorder(httpx.AsyncBaseTransport):
    """Keeps the exact response bytes of every exchange, so usage can be checked against the wire."""

    def __init__(self, **kw):
        self.inner = httpx.AsyncHTTPTransport(**kw)
        self.exchanges: list[dict] = []

    async def handle_async_request(self, request):
        record = {'url': str(request.url).split('?')[0], 'chunks': []}
        response = await self.inner.handle_async_request(request)
        record['status'] = response.status_code
        record['encoding'] = response.headers.get('content-encoding', '')
        self.exchanges.append(record)
        return httpx.Response(response.status_code, headers=response.headers,
                              stream=_Tee(response.stream, record['chunks']), extensions=response.extensions)

    async def aclose(self):
        await self.inner.aclose()


def body_of(exchange: dict) -> bytes:
    """The response body as the provider sent it, after undoing the transfer compression."""
    raw = b''.join(exchange['chunks'])
    headers = {'content-encoding': exchange['encoding']} if exchange.get('encoding') else {}
    return httpx.Response(200, headers=headers, content=raw).content


def wire_usage(provider: str, raw: bytes, streamed: bool) -> dict:
    """The provider's own usage numbers, read straight from the response bytes (not through the adapter)."""
    if not streamed:
        data = json.loads(raw)
        return data['usageMetadata'] if provider == 'google' else data['usage']
    events = []
    for line in raw.decode('utf-8').splitlines():
        if line.startswith('data:') and line[5:].strip() not in ('', '[DONE]'):
            events.append(json.loads(line[5:]))
    usage: dict = {}
    for event in events:
        if provider == 'anthropic':
            if event.get('type') == 'message_start':
                usage.update(event['message'].get('usage') or {})
            elif event.get('type') == 'message_delta':
                usage.update(event.get('usage') or {})
        elif provider == 'openai':
            if event.get('type') in ('response.completed', 'response.incomplete'):
                usage = dict(event['response'].get('usage') or {})
        else:
            usage.update(event.get('usageMetadata') or {})
    return usage


def expected_numbers(provider: str, u: dict) -> dict:
    """The shared Usage fields computed from the provider's numbers by each provider's documented rules."""
    if provider == 'anthropic':
        return {'input_tokens': u.get('input_tokens', 0) + u.get('cache_creation_input_tokens', 0)
                + u.get('cache_read_input_tokens', 0), 'output_tokens': u.get('output_tokens', 0),
                'cache_read_tokens': u.get('cache_read_input_tokens', 0),
                'cache_write_tokens': u.get('cache_creation_input_tokens', 0),
                'cache_write_long_tokens': (u.get('cache_creation') or {}).get('ephemeral_1h_input_tokens', 0),
                'reasoning_tokens': (u.get('output_tokens_details') or {}).get('thinking_tokens', 0)}
    if provider == 'openai':
        d = u.get('input_tokens_details') or {}
        return {'input_tokens': u.get('input_tokens', 0), 'output_tokens': u.get('output_tokens', 0),
                'cache_read_tokens': d.get('cached_tokens', 0), 'cache_write_tokens': d.get('cache_write_tokens', 0),
                'cache_write_long_tokens': (d.get('cache_write_tokens_details') or {}).get('ttl_12h_tokens', 0),
                'reasoning_tokens': (u.get('output_tokens_details') or {}).get('reasoning_tokens', 0)}
    thoughts = u.get('thoughtsTokenCount', 0)
    return {'input_tokens': u.get('promptTokenCount', 0) + u.get('toolUsePromptTokenCount', 0),
            'output_tokens': u.get('candidatesTokenCount', 0) + thoughts,
            'cache_read_tokens': u.get('cachedContentTokenCount', 0), 'cache_write_tokens': 0,
            'cache_write_long_tokens': 0, 'reasoning_tokens': thoughts}


def usage_match(provider: str, resp: ai.Response, exchange: dict, streamed: bool) -> dict:
    wire = wire_usage(provider, body_of(exchange), streamed)
    expected = expected_numbers(provider, wire)
    got = {k: getattr(resp.usage, k) for k in expected}
    return {'raw_equal': dict(resp.usage.raw) == wire, 'fields_equal': got == expected, 'adapter': got,
            'provider': expected}


# -- test 1 and 4: ten request kinds, usage against the wire ---------------------------------------------
async def run_kind(kind, request, client):
    events = []
    if kind.stream:
        async for event in ai.stream(request, http=client):
            events.append(event)
        return events[-1].response, events
    return await ai.complete(request, http=client), events


async def test_kinds(provider: str, model: str, budget: Budget, record: bool) -> dict:
    recorder = Recorder()
    results, usage_checks, prior, cache = [], [], None, {}
    async with httpx.AsyncClient(transport=recorder, timeout=180) as client:
        for kind in conformance.KINDS:
            budget.check(0.05)
            request = kind.build(model, prior if kind.name == 'tool_result' else None)
            started = len(recorder.exchanges)
            try:
                resp, events = await run_kind(kind, request, client)
                problems = conformance.check(kind, resp, request, events)
                budget.add(f'test 1 {kind.name}', model, resp.usage)
            except ai.ProviderError as exc:
                resp, problems = None, [f'error: {exc}']
            if kind.name == 'tool_call':
                prior = resp
            if kind.name == 'cached_prefix' and resp is not None:
                cache['first'] = {'read': resp.usage.cache_read_tokens, 'write': resp.usage.cache_write_tokens}
                again = await ai.complete(request, http=client)     # the same stable prefix once more
                budget.add('test 1 cached_prefix repeat', model, again.usage)
                cache['second'] = {'read': again.usage.cache_read_tokens, 'write': again.usage.cache_write_tokens,
                                   'input': again.usage.input_tokens, 'cost_usd': again.cost_usd,
                                   'uncached_cost_usd': round(catalog.cost(model, ai.Usage(
                                       input_tokens=again.usage.input_tokens, output_tokens=again.usage.output_tokens)), 8)}
                usage_checks.append({'kind': 'cached_prefix (repeat)', **usage_match(provider, again, recorder.exchanges[-1], False)})
                if record:
                    save_fixture(provider, kind.name, kind.stream, recorder.exchanges[-1])
            elif resp is not None and record:
                save_fixture(provider, kind.name, kind.stream, recorder.exchanges[-1])
            if resp is not None:
                usage_checks.append({'kind': kind.name, **usage_match(provider, resp, recorder.exchanges[started], kind.stream)})
            calls = [{'name': c.name, 'arguments_parsed': isinstance(c.arguments, dict)} for c in (resp.tool_calls if resp else ())]
            results.append({'kind': kind.name, 'ok': not problems, 'problems': problems,
                            'finish_reason': resp.finish_reason if resp else None, 'tool_calls': calls,
                            'usage': None if resp is None else {k: v for k, v in vars(resp.usage).items() if k != 'raw'},
                            'cost_usd': resp.cost_usd if resp else None})
        # Extra: a tool loop whose tool call came from another provider (no native thinking or signatures),
        # as when the router moves a conversation between providers.
        kind = conformance.BY_NAME['tool_result']
        request = kind.build(model, None)
        try:
            resp, events = await run_kind(kind, request, client)
            budget.add('test 1 tool_result from another provider', model, resp.usage)
            foreign = {'ok': not conformance.check(kind, resp, request, events), 'problems': conformance.check(kind, resp, request, events)}
        except ai.ProviderError as exc:
            foreign = {'ok': False, 'problems': [f'error: {exc}']}
    calls = [c for r in results for c in r['tool_calls']]
    return {'model': model, 'passed': sum(r['ok'] for r in results), 'of': len(results),
            'tool_call_arguments_parsed': f"{sum(c['arguments_parsed'] for c in calls)}/{len(calls)}",
            'kinds': results, 'tool_result_from_another_provider': foreign, 'cache': cache,
            'usage_checks': usage_checks, 'usage_exact': all(c['raw_equal'] and c['fields_equal'] for c in usage_checks)}


def save_fixture(provider: str, kind: str, streamed: bool, exchange: dict):
    folder = FIXTURES / provider
    folder.mkdir(parents=True, exist_ok=True)
    raw = body_of(exchange)
    if streamed:
        (folder / f'{kind}.sse').write_bytes(raw)
    else:
        (folder / f'{kind}.json').write_text(json.dumps(json.loads(raw), indent=1, ensure_ascii=False) + '\n', encoding='utf-8')


async def sdk_input_numbers(model: str, budget: Budget) -> dict:
    """Same requests through Anthropic's own library: its input numbers must equal the adapter's."""
    import anthropic
    from services.ai.client import prepare
    sdk = anthropic.AsyncAnthropic(max_retries=0)
    out = []
    try:
        for kind in conformance.KINDS:
            if kind.stream or kind.name in ('tool_result', 'output_limit'):
                continue
            request = kind.build(model, None)
            adapter, info = prepare(request)
            _, _, body = adapter.build(request, info, stream=False)
            ours = await ai.complete(request)
            budget.add(f'test 4 adapter {kind.name}', model, ours.usage)
            extra = {k: v for k, v in body.items() if k not in ('model', 'max_tokens', 'messages')}
            theirs = await sdk.messages.create(model=body['model'], max_tokens=body['max_tokens'],
                                               messages=body['messages'], extra_body=extra)
            u = theirs.usage
            budget.add(f'test 4 library {kind.name}', model, None,
                       catalog.cost(model, ai.Usage(input_tokens=u.input_tokens + (u.cache_read_input_tokens or 0)
                                                    + (u.cache_creation_input_tokens or 0), output_tokens=u.output_tokens)))
            library_input = u.input_tokens + (u.cache_read_input_tokens or 0) + (u.cache_creation_input_tokens or 0)
            out.append({'kind': kind.name, 'adapter_input_tokens': ours.usage.input_tokens,
                        'library_input_tokens': library_input, 'equal': ours.usage.input_tokens == library_input})
    finally:
        await sdk.close()
    return {'requests': out, 'all_equal': all(r['equal'] for r in out)}


# -- test 2: provider failures --------------------------------------------------------------------------
def describe(exc: BaseException | None, started: float) -> dict:
    if exc is None:
        return {'error': None}
    return {'error': type(exc).__name__, 'kind': getattr(exc, 'kind', ''), 'status': getattr(exc, 'status', None),
            'attempts': getattr(exc, 'attempts', None), 'seconds': round(time.perf_counter() - started, 2)}


async def expect_error(coro) -> tuple[BaseException | None, float]:
    started = time.perf_counter()
    try:
        await coro
    except Exception as exc:   # noqa: BLE001 - recorded, not swallowed
        return exc, started
    return None, started


async def test_outages_live(provider: str, model: str, budget: Budget, canary: str) -> dict:
    plain = conformance.BY_NAME['plain'].build(model, None)
    out = {}
    exc, t = await expect_error(ai.complete(plain, key=canary))
    out['wrong_key'] = {**describe(exc, t), 'pass': isinstance(exc, ai.AuthenticationError) and exc.attempts == 1}
    words = ' '.join(f'w{n % 997}' for n in range(1_100_000))   # well over the 1M-token context window
    too_long = ai.Request(model=model, messages=(ai.Message.user(words + '\nSummarise.'),), max_output_tokens=64,
                          timeout=300.0)
    exc, t = await expect_error(ai.complete(too_long))
    out['too_long_input'] = {**describe(exc, t), 'pass': isinstance(exc, ai.InputTooLongError) and exc.attempts == 1}
    budget.check(0.01)
    exc, t = await expect_error(ai.complete(dataclasses.replace(plain, timeout=0.05)))
    out['timeout'] = {**describe(exc, t), 'pass': isinstance(exc, ai.ProviderTimeoutError) and exc.attempts == 3}
    budget.add('test 2 timeout (3 attempts cut at 50 ms, upper bound)', model, ai.Usage(input_tokens=60, output_tokens=60))
    exc, t = await expect_error(ai.complete(plain, base_url='https://127.0.0.1:9'))
    out['network_failure'] = {**describe(exc, t), 'pass': isinstance(exc, ai.NetworkError) and exc.attempts == 1}
    for name in ('server_error', 'rate_limit', 'refusal'):
        out[name] = {'live': 'not triggerable on purpose; covered by the simulated test (tests/test_ai_outages.py)'}
    return out


# -- test 3: stream cut through a local tunnel ------------------------------------------------------------
class CutProxy:
    """An HTTP CONNECT tunnel that forwards the real TLS stream and cuts it after a number of bytes."""

    def __init__(self):
        self.mode, self.cut_after, self.last_bytes, self.server, self.cut_at = 'pass', 0, 0, None, None

    async def start(self):
        self.server = await asyncio.start_server(self.handle, '127.0.0.1', 0)
        return f'http://127.0.0.1:{self.server.sockets[0].getsockname()[1]}'

    async def handle(self, reader, writer):
        head = await reader.readuntil(b'\r\n\r\n')
        host, port = head.split(b' ')[1].decode().split(':')
        up_reader, up_writer = await asyncio.open_connection(host, int(port))
        writer.write(b'HTTP/1.1 200 Connection established\r\n\r\n')
        await writer.drain()
        mode, cut_after, sent = self.mode, self.cut_after, 0

        async def upstream():
            try:
                while data := await reader.read(65536):
                    up_writer.write(data)
                    await up_writer.drain()
            except (ConnectionError, OSError):
                pass

        async def downstream():
            nonlocal sent
            try:
                while data := await up_reader.read(4096):
                    if mode != 'pass' and sent + len(data) >= cut_after:
                        writer.write(data[:max(0, cut_after - sent)])
                        await writer.drain()
                        self.cut_at = time.perf_counter()
                        if mode == 'close':
                            writer.transport.abort()
                            up_writer.transport.abort()
                        else:
                            await asyncio.sleep(3600)   # stall: keep the connection open, send nothing
                        return
                    writer.write(data)
                    await writer.drain()
                    sent += len(data)
                    self.last_bytes = sent
            except (ConnectionError, OSError, asyncio.CancelledError):
                pass

        tasks = [asyncio.create_task(upstream()), asyncio.create_task(downstream())]
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in tasks:
            task.cancel()
        for w in (writer, up_writer):
            w.transport.abort()


async def test_stream_cut(provider: str, model: str, budget: Budget, runs: int = 10, stalls: int = 3) -> dict:
    proxy = CutProxy()
    url = await proxy.start()
    request = ai.Request(model=model, messages=(ai.Message.user(
        'Write about 300 words on how bread is made, in plain prose without headings.'),), max_output_tokens=1500,
        effort='low' if 'low' in (catalog.model_info(model).efforts or ()) else None)
    async with httpx.AsyncClient(proxy=url, timeout=180, limits=httpx.Limits(max_keepalive_connections=0)) as client:
        full = await ai.complete(request, http=client, stream=True)
        budget.add('test 3 full answer', model, full.usage)
    await asyncio.sleep(1)          # let the tunnel finish counting
    total = proxy.last_bytes
    if total < 2000:
        raise RuntimeError(f'the tunnel saw only {total} bytes of a full answer')
    results = []
    for i in range(runs + stalls):
        budget.check(0.01)
        proxy.mode, proxy.cut_after, proxy.cut_at, proxy.last_bytes = ('close' if i < runs else 'stall'), total // 2, None, 0
        texts, error = [], None
        async with httpx.AsyncClient(proxy=url, timeout=180, limits=httpx.Limits(max_keepalive_connections=0)) as client:
            started = time.perf_counter()
            try:
                async for event in ai.stream(request, http=client):
                    if event.type == 'text':
                        texts.append(event.text)
            except ai.ProviderError as exc:
                error = exc
            ended = time.perf_counter()
        budget.add(f'test 3 cut run {i + 1} (upper bound: full answer)', model, full.usage)
        after_cut = None if proxy.cut_at is None else round(ended - proxy.cut_at, 2)
        ok = (isinstance(error, ai.StreamInterruptedError) and open_text(error.partial_text) == ''.join(texts)
              and len(error.partial_text) > 0 and (after_cut or 0) < 30)
        results.append({'run': i + 1, 'mode': proxy.mode, 'error': type(error).__name__ if error else None,
                        'cause': getattr(error, 'cause', None), 'partial_chars': len(''.join(texts)),
                        'full_chars': len(full.text), 'seconds_after_cut': after_cut,
                        'seconds_total': round(ended - started, 2), 'pass': ok})
    proxy.server.close()
    drops = [r for r in results if r['mode'] == 'close']
    return {'model': model, 'cut_after_bytes': total // 2, 'of_bytes': total, 'runs': results,
            'drops_passed': f"{sum(r['pass'] for r in drops)}/{len(drops)}",
            'stalls_passed': f"{sum(r['pass'] for r in results if r['mode'] == 'stall')}/{stalls}",
            'longest_seconds_after_cut': max((r['seconds_after_cut'] or 0) for r in results)}


# -- test 5: added delay against Anthropic's own library, and a canary key ---------------------------------
async def test_first_token(model: str, budget: Budget, runs: int = 20) -> dict:
    import anthropic
    request = ai.Request(model=model, messages=(ai.Message.user('Say hello in five words.'),), max_output_tokens=256,
                         effort='low')
    sdk = anthropic.AsyncAnthropic(max_retries=0)

    async def ours():
        started, first = time.perf_counter(), None
        async for event in ai.stream(request):
            if event.type == 'text' and first is None:
                first = time.perf_counter() - started
            if event.type == 'done':
                budget.add('test 5 adapter run', model, event.response.usage)
        return first

    async def theirs():
        started, first = time.perf_counter(), None
        async with sdk.messages.stream(model=model, max_tokens=256, messages=[{'role': 'user', 'content': 'Say hello in five words.'}],
                                       thinking={'type': 'adaptive'}, output_config={'effort': 'low'}) as stream:
            async for _ in stream.text_stream:
                if first is None:
                    first = time.perf_counter() - started
            final = await stream.get_final_message()
        u = final.usage
        budget.add('test 5 library run', model, None, catalog.cost(model, ai.Usage(input_tokens=u.input_tokens, output_tokens=u.output_tokens)))
        return first

    try:
        for _ in range(2):    # warm both connection pools
            await ours()
            await theirs()
        adapter_times, library_times = [], []
        for i in range(runs):
            budget.check(0.01)
            if i % 2 == 0:
                adapter_times.append(await ours())
                library_times.append(await theirs())
            else:
                library_times.append(await theirs())
                adapter_times.append(await ours())
    finally:
        await sdk.close()
    added = statistics.median(adapter_times) - statistics.median(library_times)
    return {'model': model, 'runs': runs, 'library': f'anthropic {anthropic.__version__}',
            'adapter_median_s': round(statistics.median(adapter_times), 4),
            'library_median_s': round(statistics.median(library_times), 4),
            'median_added_ms': round(added * 1000, 1), 'pass': added * 1000 < 50,
            'adapter_s': [round(x, 4) for x in adapter_times], 'library_s': [round(x, 4) for x in library_times]}


async def local_sse_server(events: bytes):
    """A local HTTP/1.1 server that answers every POST with the same server-sent events at once."""
    async def handle(reader, writer):
        try:
            while True:
                head = await reader.readuntil(b'\r\n\r\n')
                length = next((int(line.split(b':')[1]) for line in head.split(b'\r\n')
                               if line.lower().startswith(b'content-length')), 0)
                await reader.readexactly(length)
                writer.write(b'HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\ncontent-length: '
                             + str(len(events)).encode() + b'\r\nrequest-id: req_local\r\n\r\n' + events)
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            writer.close()
    server = await asyncio.start_server(handle, '127.0.0.1', 0)
    return server, f'http://127.0.0.1:{server.sockets[0].getsockname()[1]}'


async def test_local_overhead(runs: int = 300) -> dict:
    """Client overhead alone: adapter and library against the same local server, no network noise."""
    import anthropic
    events = (FIXTURES / 'anthropic' / 'stream.sse').read_bytes()
    server, url = await local_sse_server(events)
    request = ai.Request(model='claude-haiku-5-5', messages=(ai.Message.user('Say hello.'),), max_output_tokens=256)
    sdk = anthropic.AsyncAnthropic(base_url=url, api_key='local-test-key', max_retries=0)
    http = httpx.AsyncClient(timeout=30)

    async def ours():
        started = time.perf_counter()
        async for event in ai.stream(request, http=http, base_url=url, key='local-test-key'):
            if event.type == 'text':
                first = time.perf_counter() - started
                break
        return first

    async def theirs():
        started = time.perf_counter()
        async with sdk.messages.stream(model='claude-haiku-5-5', max_tokens=256,
                                       messages=[{'role': 'user', 'content': 'Say hello.'}]) as stream:
            async for _ in stream.text_stream:
                return time.perf_counter() - started

    try:
        for _ in range(20):
            await ours()
            await theirs()
        a, b = [], []
        for i in range(runs):
            if i % 2:
                a.append(await ours()); b.append(await theirs())
            else:
                b.append(await theirs()); a.append(await ours())
    finally:
        await sdk.close()
        await http.aclose()
        server.close()
    return {'runs': runs, 'adapter_median_ms': round(statistics.median(a) * 1000, 3),
            'library_median_ms': round(statistics.median(b) * 1000, 3),
            'median_added_ms': round((statistics.median(a) - statistics.median(b)) * 1000, 3)}


async def test_canary(model: str, canary: str) -> dict:
    """Use a fake key on every path (live rejection, local success, local failures) and look for it anywhere."""
    seen: list[str] = []
    plain = conformance.BY_NAME['plain'].build(model, None)
    exc, _ = await expect_error(ai.complete(plain, key=canary))           # live 401 from the provider
    seen += [str(exc), repr(exc), ''.join(traceback.format_exception(exc)), json.dumps(exc.safe_dict())]
    events = (FIXTURES / 'anthropic' / 'stream.sse').read_bytes()
    server, url = await local_sse_server(events)
    try:
        answer = await ai.complete(plain, base_url=url, key=canary, stream=True)
        seen += [repr(answer), str(answer)]
        for status, body in ((500, b'{"type":"error","error":{"type":"api_error","message":"boom"}}'),
                             (429, b'{"type":"error","error":{"type":"rate_limit_error","message":"slow down"}}')):
            transport = httpx.MockTransport(lambda r, s=status, b=body: httpx.Response(s, content=b, headers={'retry-after': '0'}))
            async with httpx.AsyncClient(transport=transport) as client:
                exc, _ = await expect_error(ai.complete(plain, http=client, key=canary, retry=RetryPolicy(max_retries=1)))
                seen += [str(exc), repr(exc), ''.join(traceback.format_exception(exc))]
    finally:
        server.close()
    for provider, model_id in (('openai', 'gpt-6-luna'), ('google', 'gemini-3.8-flash')):
        transport = httpx.MockTransport(lambda r: httpx.Response(401, json={'error': {'code': 'invalid_api_key', 'message': 'bad key'}}))
        async with httpx.AsyncClient(transport=transport) as client:
            exc, _ = await expect_error(ai.complete(conformance.BY_NAME['plain'].build(model_id, None), http=client, key=canary))
            seen += [str(exc), repr(exc), ''.join(traceback.format_exception(exc))]
    text = '\n'.join(seen) + LOG.getvalue()
    return {'canary_found': text.count(canary), 'scanned_chars': len(text), 'pass': canary not in text}


# -- main ------------------------------------------------------------------------------------------------
def load_env(path: str):
    for line in Path(path).read_text(encoding='utf-8').splitlines():
        if '=' in line and not line.strip().startswith('#'):
            name, value = line.split('=', 1)
            if name.strip() in ('ANTHROPIC_API_KEY', 'OPENAI_API_KEY', 'GEMINI_API_KEY', 'GOOGLE_API_KEY'):
                os.environ.setdefault(name.strip(), value.strip().strip('"').strip("'"))


async def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--env-file')
    ap.add_argument('--providers', default='anthropic,openai,google')
    ap.add_argument('--tests', default='1,2,3,4,5')
    ap.add_argument('--record-fixtures', action='store_true')
    ap.add_argument('--budget', type=float, default=1.0)
    a = ap.parse_args(argv)
    if a.env_file:
        load_env(a.env_file)
    handler = logging.StreamHandler(LOG)
    handler.setFormatter(logging.Formatter('%(asctime)s %(name)s %(levelname)s %(message)s'))
    logging.basicConfig(level=logging.DEBUG, handlers=[handler])
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    tests = set(a.tests.split(','))
    budget = Budget(a.budget)
    canary = 'sk-' + 'ant-api03-CANARY' + secrets.token_hex(24)   # built at run time, never stored
    status = 0
    for provider in a.providers.split(','):
        model = TEST_MODELS[provider]
        report: dict = {'provider': provider, 'model': model, 'date': time.strftime('%Y-%m-%d')}
        if not catalog.credential(provider):
            report['status'] = 'pending: needs a key (owner)'
            print(json.dumps({'provider': provider, 'status': report['status']}))
            (EVIDENCE / f'live-{provider}.json').write_text(json.dumps(report, indent=1) + '\n', encoding='utf-8')
            continue
        try:
            if '1' in tests or '4' in tests:
                report['test1_kinds'] = await test_kinds(provider, model, budget, a.record_fixtures)
                if provider == 'anthropic':
                    top = catalog.recommended('jobs', 'anthropic')[0]
                    report['test1_kinds_top_model'] = await test_kinds(provider, top, budget, False)
            if '4' in tests and provider == 'anthropic':
                report['test4_library_input_numbers'] = await sdk_input_numbers(model, budget)
            if '2' in tests:
                report['test2_outages_live'] = await test_outages_live(provider, model, budget, canary)
            if '3' in tests:
                report['test3_stream_cut'] = await test_stream_cut(provider, model, budget)
            if '5' in tests and provider == 'anthropic':
                report['test5_first_token'] = await test_first_token(model, budget)
                report['test5_local_overhead'] = await test_local_overhead()
                report['test5_canary'] = await test_canary(model, canary)
        except BudgetExceeded as exc:
            report['stopped'] = str(exc)
            status = 1
        report['spend'] = {'usd': round(budget.spent, 4), 'items': budget.items}
        log = LOG.getvalue()
        key = catalog.credential(provider)
        report['log_scan'] = {'log_chars': len(log), 'real_key_found': log.count(key) if key else 0,
                              'canary_found': log.count(canary)}
        (EVIDENCE / f'live-{provider}.json').write_text(json.dumps(report, indent=1, default=str) + '\n', encoding='utf-8')
        print(json.dumps({'provider': provider, 'spent_usd': round(budget.spent, 4),
                          'evidence': str(EVIDENCE / f'live-{provider}.json')}))
    return status


if __name__ == '__main__':
    sys.exit(asyncio.run(main()))
