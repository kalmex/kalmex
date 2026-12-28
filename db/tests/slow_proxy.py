"""A small test proxy in front of the real data API gateway that loses or delays answers.

    backend database client  ->  SlowProxy  ->  gateway  ->  real PostgREST  ->  real PostgreSQL

Each rule names which requests it touches (`match`: a function of method, path and body) and what happens to them:

    drop_before   the connection is closed before the request is passed on: nothing was written
    drop_after    the request is passed on and lands, then the connection is closed without its answer
    hold          the request is held for `seconds` (the client's own read limit usually ends it first); then it is
                  passed on (`then='pass'`), or dropped after landing (`then='drop_after'`), or not passed on at all
                  (`then='drop_before'`)
    status        the proxy answers with this HTTP status itself (502, 503 ...), nothing is passed on
    delay         the answer is slowed by `seconds`

`times` counts how many matching requests the rule touches (None: every one, until `off()`).
Everything the proxy sees is kept in `seen` (method, path, what was done to it), so a test can say exactly how many
asks reached it and which landed.
"""
from __future__ import annotations

import http.client
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_SKIP = {'connection', 'keep-alive', 'transfer-encoding', 'proxy-connection', 'te', 'upgrade', 'trailer'}


class Rule:
    def __init__(self, action: str, match, times: int | None = 1, seconds: float = 0.0, then: str = 'pass',
                 status: int = 503, hook=None):
        self.action, self.match, self.times, self.seconds, self.then, self.status = action, match, times, seconds, then, status
        self.hook = hook                  # run once per touched request, before the action (another writer's move)
        self.used = 0
        self.on = True

    def take(self, method: str, path: str, body: bytes) -> bool:
        if not self.on or (self.times is not None and self.used >= self.times):
            return False
        if not self.match(method, path, body):
            return False
        self.used += 1
        if self.hook is not None:
            self.hook()
        return True

    def off(self):
        self.on = False


class SlowProxy:
    def __init__(self, target_port: int):
        self.target_port = target_port
        self.rules: list[Rule] = []
        self.seen: list[dict] = []
        self.lock = threading.Lock()
        proxy = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def log_message(self, *a):       # quiet
                pass

            def _serve(self):
                length = int(self.headers.get('Content-Length') or 0)
                body = self.rfile.read(length) if length else b''
                proxy._handle(self, body)

            do_GET = do_POST = do_PATCH = do_DELETE = do_PUT = do_HEAD = _serve

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_port
        self.url = f'http://127.0.0.1:{self.port}'
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    # ---- rules
    def add(self, action: str, match=lambda m, p, b: True, **kw) -> Rule:
        rule = Rule(action, match, **kw)
        with self.lock:
            self.rules.append(rule)
        return rule

    def clear(self):
        with self.lock:
            for r in self.rules:
                r.off()
            self.rules = []

    def reset(self):
        self.clear()
        with self.lock:
            self.seen = []

    def asks(self, fragment: str = '', method: str | None = None) -> list[dict]:
        with self.lock:
            return [s for s in self.seen if fragment in s['path'] and (method is None or s['method'] == method)]

    def landed(self, fragment: str = '') -> list[dict]:
        return [s for s in self.asks(fragment) if s['passed']]

    def stop(self):
        self.server.shutdown()
        self.server.server_close()

    # ---- one request
    def _rule_for(self, method, path, body) -> Rule | None:
        with self.lock:
            for r in self.rules:
                if r.take(method, path, body):
                    return r
        return None

    def _forward(self, h, body: bytes):
        conn = http.client.HTTPConnection('127.0.0.1', self.target_port, timeout=180)
        try:
            headers = {k: v for k, v in h.headers.items() if k.lower() not in _SKIP and k.lower() != 'host'}
            conn.request(h.command, h.path, body=body or None, headers=headers)
            r = conn.getresponse()
            return r.status, r.getheaders(), r.read()
        finally:
            conn.close()

    @staticmethod
    def _cut(h):
        h.close_connection = True
        try:
            h.connection.shutdown(2)
        except OSError:
            pass
        h.connection.close()

    def _answer(self, h, status, headers, data):
        h.send_response(status)
        for k, v in headers:
            if k.lower() not in _SKIP and k.lower() != 'content-length':
                h.send_header(k, v)
        h.send_header('Content-Length', str(len(data)))
        h.end_headers()
        if h.command != 'HEAD':
            h.wfile.write(data)

    def _handle(self, h, body: bytes):
        started = time.time()
        rule = self._rule_for(h.command, h.path, body)
        note = {'method': h.command, 'path': h.path, 'rule': rule.action if rule else None, 'passed': False,
                'at': started, 'status': None}
        with self.lock:
            self.seen.append(note)
        try:
            if rule is None or rule.action == 'delay':
                if rule is not None:
                    time.sleep(rule.seconds)
                note['passed'] = True
                status, headers, data = self._forward(h, body)
                note['status'] = status
                return self._answer(h, status, headers, data)
            if rule.action == 'status':
                note['status'] = rule.status
                return self._answer(h, rule.status, [('Content-Type', 'application/json')],
                                    b'{"code":"PGRST002","message":"away"}')
            if rule.action == 'drop_before':
                return self._cut(h)
            if rule.action == 'drop_after':
                note['passed'] = True
                note['status'] = self._forward(h, body)[0]
                return self._cut(h)
            if rule.action == 'hold':
                time.sleep(rule.seconds)
                if rule.then == 'drop_before':
                    return self._cut(h)
                note['passed'] = True
                status, headers, data = self._forward(h, body)
                note['status'] = status
                if rule.then == 'drop_after':
                    return self._cut(h)
                return self._answer(h, status, headers, data)
        except (BrokenPipeError, ConnectionError, OSError):
            return None


def body_has(*needles: str):
    """A match for requests whose path or body holds every needle (a function name, an id)."""
    def match(method, path, body):
        hay = path + ' ' + body.decode('utf-8', 'replace')
        return all(n in hay for n in needles)
    return match
