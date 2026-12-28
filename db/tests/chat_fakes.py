"""Test doubles for the chat history tests. Not a test file.

- CountingProvider counts every model call of the one brain (services.ai: complete, stream, stream_events, and
  services.ai.compat.complete for a local endpoint), with the prompt it was given, and refuses it: the
  tests that use it prove "0 AI calls" with its counter. Its own `complete` answers the report specialist below
  with a scripted text. (Scripted answers to the one brain are chat_stream_fakes.StreamingProvider's.)
- NetworkCounter closes the outbound network for the test process and counts every attempt to
  reach a host that is not this machine: a real model call would be one, so "0 attempts" proves
  nothing slipped past the fake.
- serve(app) runs the real backend app under uvicorn on a local port in this process, so timings
  are real HTTP and an answer keeps running after its client disconnects (closing the tab).
"""
from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
import uuid
from types import SimpleNamespace

LOCAL_HOSTS = ('127.0.0.1', 'localhost', '::1')


class CountingProvider:
    def __init__(self):
        self.calls: list[dict] = []
        self.lock = threading.Lock()
        self.rules: list = []          # [(predicate(call) -> bool, answer(call) -> str | awaitable)]
        self.on_call = None            # hook(call) run before answering (for example: read the database)
        self.chunk_delay = 0.0

    def count(self) -> int:
        with self.lock:
            return len(self.calls)

    async def complete(self, prompt, *, system, choice=None, user_id='', history=None, on_chunk=None,
                       response_schema=None, **_):
        call = {'prompt': prompt if isinstance(prompt, str) else json.dumps(prompt, default=str),
                'system': system or '', 'light': False, 'user_id': user_id,
                'schema': bool(response_schema), 'at': time.time()}
        try:
            call['context'] = json.loads(call['prompt'])
        except ValueError:
            call['context'] = None
        call['message'] = (call['context'] or {}).get('user_message') if isinstance(call['context'], dict) else None
        with self.lock:
            self.calls.append(call)
        if self.on_call:
            hook = self.on_call(call)
            if asyncio.iscoroutine(hook):
                await hook
        text = None
        for predicate, answer in self.rules:
            if predicate(call):
                text = answer(call)
                if asyncio.iscoroutine(text):
                    text = await text
                break
        if text is None:
            text = 'REPLY\nNoted.' if call['light'] else {'reply': 'Noted.'}
        if isinstance(text, dict):
            text = decision_json(text, response_schema)
        if isinstance(text, BaseException):
            raise text
        if on_chunk:
            half = max(1, len(text) // 2)
            for piece in (text[:half], text[half:]):
                await on_chunk(piece)
                if self.chunk_delay:
                    await asyncio.sleep(self.chunk_delay)
        return SimpleNamespace(text=text, input_tokens=120, output_tokens=40, estimated_cost_usd=0.0021,
                               cached_input_tokens=0, reasoning_tokens=0, cost_recorded=True,
                               model=getattr(choice, 'model', None) or 'counting-fake',
                               response_id='fake-' + uuid.uuid4().hex)

    def refused(self, request=None, *a, **kw):
        """A model call of the one brain: counted (with what was asked), then refused."""
        messages = getattr(request, 'messages', None) or []
        last = messages[-1] if messages else None
        with self.lock:
            self.calls.append({'prompt': str(getattr(last, 'content', last) or '')[:2000],
                               'system': str(getattr(request, 'system', '') or ''), 'light': False, 'user_id': '',
                               'schema': False, 'at': time.time(), 'context': None, 'message': None})
        raise AssertionError('a model of the one brain was called; this test scripts no answer for it')

    def entry_points(self):
        from services import ai
        from services.ai import compat

        async def counted(*a, **kw):
            self.refused(*a, **kw)

        def counted_stream(*a, **kw):
            self.refused(*a, **kw)
        return [(ai, 'complete', counted), (ai, 'stream', counted_stream), (ai, 'stream_events', counted_stream),
                (compat, 'complete', counted)]

    def install(self, monkeypatch):
        for module, name, fn in self.entry_points():
            monkeypatch.setattr(module, name, fn)
        return self

    def install_for_module(self):
        """For a module-scoped fixture: installs, and returns the undo."""
        saved = [(module, name, getattr(module, name)) for module, name, _ in self.entry_points()]
        for module, name, fn in self.entry_points():
            setattr(module, name, fn)
        return lambda: [setattr(module, name, fn) for module, name, fn in saved]


def decision_json(values: dict, schema: dict | None) -> str:
    """A structured answer as the model writes it: every field of the schema in its order, the reply and the
    continuity note last (so the reply streams as it is written)."""
    props = list((schema or {}).get('properties') or values)
    out = {}
    for key in [k for k in props if k not in ('reply', 'continuity_note')] + ['reply', 'continuity_note']:
        if key in values:
            out[key] = values[key]
        elif key == 'changes':
            out[key] = []
        elif key == 'reply':
            out[key] = ''
        else:
            out[key] = None
    return json.dumps(out)


class NetworkCounter:
    """Outbound network closed for this process; every attempt to a non-local host is counted."""

    def __init__(self):
        self.attempts: list[str] = []
        self.real = socket.socket.connect

    def install(self):
        counter = self

        def connect(sock, address):
            host = address[0] if isinstance(address, tuple) else address
            if host not in LOCAL_HOSTS:
                counter.attempts.append(str(host))
                raise ConnectionRefusedError(f'outbound network closed in the chat history tests ({host})')
            return counter.real(sock, address)
        socket.socket.connect = connect
        return self

    def remove(self):
        socket.socket.connect = self.real


class Server:
    def __init__(self, app):
        import uvicorn
        with socket.socket() as s:
            s.bind(('127.0.0.1', 0))
            self.port = s.getsockname()[1]
        self.url = f'http://127.0.0.1:{self.port}'
        config = uvicorn.Config(app, host='127.0.0.1', port=self.port, lifespan='off', log_level='warning',
                                timeout_keep_alive=30)
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def start(self):
        from services.feature_flags import store
        store.refresh_now(30.0)          # as main.py's start does; this server runs without its lifespan
        self.thread.start()
        for _ in range(200):
            if self.server.started:
                return self
            time.sleep(0.05)
        raise RuntimeError('the backend did not start')

    def stop(self):
        self.server.should_exit = True
        self.thread.join(10)


def serve(app) -> Server:
    return Server(app).start()
