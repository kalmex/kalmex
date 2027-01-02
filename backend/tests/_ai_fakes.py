"""Test doubles for the AI provider adapters: recorded answers, fake transports and a real local socket server.

Anthropic answers under fixtures/ai/anthropic were recorded live on 2026-10-22 (Claude Haiku 5.5). OpenAI and
Google answers are mocked from their documented response shapes (no keys yet); see fixtures/ai/manifest.json.
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import socket
import ssl
from functools import lru_cache
from pathlib import Path

import httpx

from services import ai
from tests import ai_conformance as conformance

FIXTURES = Path(__file__).with_name('fixtures') / 'ai'
MODELS = {'anthropic': 'claude-haiku-5-5', 'openai': 'gpt-6-luna', 'google': 'gemini-3.8-flash'}
KEY = 'test-key-not-a-real-secret'


def fixture(provider: str, kind: str) -> tuple[bytes, bool]:
    for suffix, streamed in (('.sse', True), ('.json', False)):
        path = FIXTURES / provider / f'{kind}{suffix}'
        if path.exists():
            return path.read_bytes(), streamed
    raise FileNotFoundError(f'{provider}/{kind}')


def answer(provider: str, kind: str) -> httpx.Response:
    raw, streamed = fixture(provider, kind)
    return httpx.Response(200, content=raw, headers={
        'content-type': 'text/event-stream' if streamed else 'application/json',
        'request-id' if provider == 'anthropic' else 'x-request-id': f'req_{kind}'})


class Capture:
    """A fake provider: answers with the given function and keeps every request it saw."""

    def __init__(self, respond):
        self.respond, self.requests = respond, []

    def __call__(self, request: httpx.Request):
        self.requests.append(request)
        return self.respond(request)

    @property
    def bodies(self) -> list:
        return [json.loads(r.content) for r in self.requests]

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self))


def run(coro):
    return asyncio.run(coro)


@lru_cache(maxsize=1)
def _tls() -> ssl.SSLContext:
    return ssl.create_default_context()


def local_client(**kw) -> httpx.AsyncClient:
    """A client for the local test servers. Reuses one TLS context: building it costs about 0.4 s on Windows."""
    return httpx.AsyncClient(verify=_tls(), **kw)


async def call(request: ai.Request, capture: Capture, *, stream: bool = False, **kw):
    """Send through the adapter with the fake provider; returns (response, events)."""
    async with capture.client() as client:
        if not stream:
            return await ai.complete(request, http=client, key=KEY, **kw), []
        events = []
        async for event in ai.stream(request, http=client, key=KEY, **kw):
            events.append(event)
        return events[-1].response, events


def prior_tool_call(provider: str) -> ai.Response:
    """The recorded tool-call answer, parsed, as the history of the tool_result kind."""
    request = conformance.BY_NAME['tool_call'].build(MODELS[provider], None)
    return run(call(request, Capture(lambda r: answer(provider, 'tool_call'))))[0]


def live_check_module():
    """The live check script, for its wire-level usage reader (written independently of the adapters)."""
    path = Path(__file__).resolve().parents[2] / 'tools' / 'measure' / 'ai_provider_check.py'
    spec = importlib.util.spec_from_file_location('ai_provider_check', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# -- long synthetic streams in each provider's documented event format -------------------------------------
def long_stream(provider: str, pieces: list[str]) -> bytes:
    def sse(event, data):
        return (f'event: {event}\n' if event else '') + 'data: ' + json.dumps(data, separators=(',', ':')) + '\n\n'
    out = []
    if provider == 'anthropic':
        out.append(sse('message_start', {'type': 'message_start', 'message': {
            'id': 'msg_test', 'type': 'message', 'role': 'assistant', 'model': MODELS[provider], 'content': [],
            'stop_reason': None, 'usage': {'input_tokens': 20, 'output_tokens': 1}}}))
        out.append(sse('content_block_start', {'type': 'content_block_start', 'index': 0,
                                               'content_block': {'type': 'text', 'text': ''}}))
        out += [sse('content_block_delta', {'type': 'content_block_delta', 'index': 0,
                                            'delta': {'type': 'text_delta', 'text': p}}) for p in pieces]
        out.append(sse('content_block_stop', {'type': 'content_block_stop', 'index': 0}))
        out.append(sse('message_delta', {'type': 'message_delta', 'delta': {'stop_reason': 'end_turn'},
                                         'usage': {'output_tokens': len(pieces)}}))
        out.append(sse('message_stop', {'type': 'message_stop'}))
    elif provider == 'openai':
        text = ''.join(pieces)
        message = {'id': 'msg_test', 'type': 'message', 'status': 'completed', 'role': 'assistant',
                   'content': [{'type': 'output_text', 'text': text, 'annotations': []}]}
        out.append(sse('response.created', {'type': 'response.created', 'response': {'id': 'resp_test', 'status': 'in_progress'}}))
        out.append(sse('response.output_item.added', {'type': 'response.output_item.added', 'output_index': 0,
                                                      'item': {**message, 'status': 'in_progress', 'content': []}}))
        out += [sse('response.output_text.delta', {'type': 'response.output_text.delta', 'item_id': 'msg_test',
                                                   'output_index': 0, 'content_index': 0, 'delta': p}) for p in pieces]
        out.append(sse('response.output_item.done', {'type': 'response.output_item.done', 'output_index': 0, 'item': message}))
        out.append(sse('response.completed', {'type': 'response.completed', 'response': {
            'id': 'resp_test', 'status': 'completed', 'model': MODELS[provider], 'output': [message],
            'usage': {'input_tokens': 20, 'output_tokens': len(pieces), 'input_tokens_details': {'cached_tokens': 0},
                      'output_tokens_details': {'reasoning_tokens': 0}}}}))
    else:
        for i, p in enumerate(pieces):
            last = i == len(pieces) - 1
            out.append(sse('', {'candidates': [{'content': {'role': 'model', 'parts': [{'text': p}]}, 'index': 0,
                                                **({'finishReason': 'STOP'} if last else {})}],
                                'usageMetadata': {'promptTokenCount': 20, 'candidatesTokenCount': i + 1},
                                'modelVersion': MODELS[provider], 'responseId': 'resp_test'}))
    return ''.join(out).encode('utf-8')


class CuttingServer:
    """A real local HTTP server that streams `body`, then drops the connection or goes silent at `cut_at` bytes."""

    def __init__(self, body: bytes):
        self.body, self.cut_at, self.mode, self.server, self.cut_time = body, len(body), 'close', None, None

    async def __aenter__(self):
        self.server = await asyncio.start_server(self.handle, '127.0.0.1', 0)
        return self

    async def __aexit__(self, *exc):
        self.server.close()

    @property
    def url(self) -> str:
        return f'http://127.0.0.1:{self.server.sockets[0].getsockname()[1]}'

    async def handle(self, reader, writer):
        sock = writer.transport.get_extra_info('socket')
        if sock is not None:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)    # no small-packet delays
        try:
            head = await reader.readuntil(b'\r\n\r\n')
            length = next((int(line.split(b':')[1]) for line in head.split(b'\r\n')
                           if line.lower().startswith(b'content-length')), 0)
            await reader.readexactly(length)
            writer.write(b'HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\ntransfer-encoding: chunked\r\n\r\n')
            sent = 0
            for start in range(0, self.cut_at, 128):         # small chunks, like a real stream
                piece = self.body[start:min(start + 128, self.cut_at)]
                writer.write(b'%x\r\n%s\r\n' % (len(piece), piece))
                await writer.drain()
                sent += len(piece)
                await asyncio.sleep(0)
            if self.cut_at >= len(self.body):
                writer.write(b'0\r\n\r\n')
                await writer.drain()
                return
            self.cut_time = asyncio.get_running_loop().time()
            if self.mode == 'close':
                writer.transport.abort()
            else:
                await asyncio.sleep(3600)
        except (ConnectionError, asyncio.IncompleteReadError, asyncio.CancelledError):
            pass
        finally:
            writer.transport.abort()
