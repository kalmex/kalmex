"""Test doubles for the chat history tests. Not a test file.

- CountingProvider counts every model call of the one brain (services.ai: complete, stream, stream_events, and
  services.ai.local_models: complete, stream for a model on the business's own machine), with the prompt it was given, and
  refuses it: the tests that use it prove "0 AI calls" with its counter. (Scripted answers to the one brain are
  chat_stream_fakes.StreamingProvider's.)
- NetworkCounter closes the outbound network for the test process and counts every attempt to
  reach a host that is not this machine: a real model call would be one, so "0 attempts" proves
  nothing slipped past the fake.
- serve(app) runs the real backend app under uvicorn on a local port in this process, so timings
  are real HTTP and an answer keeps running after its client disconnects (closing the tab).
"""
from __future__ import annotations

import socket
import threading
import time

LOCAL_HOSTS = ('127.0.0.1', 'localhost', '::1')


class CountingProvider:
    def __init__(self):
        self.calls: list[dict] = []
        self.lock = threading.Lock()

    def count(self) -> int:
        with self.lock:
            return len(self.calls)

    def refused(self, request=None, *a, **kw):
        """A model call of the one brain: counted (with what was asked), then refused."""
        messages = getattr(request, 'messages', None) or []
        last = messages[-1] if messages else None
        with self.lock:
            self.calls.append({'prompt': str(getattr(last, 'content', last) or '')[:2000],
                               'system': str(getattr(request, 'system', '') or ''), 'at': time.time()})
        raise AssertionError('a model of the one brain was called; this test scripts no answer for it')

    def entry_points(self):
        from services import ai
        from services.ai import local_models

        async def counted(*a, **kw):
            self.refused(*a, **kw)

        def counted_stream(*a, **kw):
            self.refused(*a, **kw)
        return [(ai, 'complete', counted), (ai, 'stream', counted_stream), (ai, 'stream_events', counted_stream),
                (local_models, 'complete', counted), (local_models, 'stream', counted_stream)]

    def install(self, monkeypatch):
        for module, name, fn in self.entry_points():
            monkeypatch.setattr(module, name, fn)
        return self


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
