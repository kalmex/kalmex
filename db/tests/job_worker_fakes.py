"""Test helpers of the job worker tests: a fake outside provider that counts every call, the real job worker as
a separate process (started, killed, restarted), and a fake Sentry-compatible error collector.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / 'backend'


class FakeProvider:
    """POST /send {key}: one outside action (a provider-side idempotency key: the same key twice is one
    effect, and counted as a duplicate call). GET /lookup/<key>: did that action happen? POST /ran: a
    schedule's job reports a run. `failing = True` answers every send with 503."""

    def __init__(self):
        self.lock = threading.Lock()
        self.calls = 0
        self.effects: dict[str, dict] = {}
        self.duplicates = 0
        self.lookups = 0
        self.runs: list[dict] = []
        self.failing = False
        self.events: list[dict] = []
        self.model_calls: list[dict] = []
        self.answers: list[dict] = []
        self.fail_next: list[int] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _json(self, code, body):
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header('content-type', 'application/json')
                self.send_header('content-length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _messages(self, raw: bytes, body: dict):
                """An answer in the Anthropic Messages shape, with usage numbers a real one could have: the
                prompt counted at four bytes a token, the output at the test's size (at most max_tokens).
                body['kalmex_test']: sleep (seconds before answering), fail (a status), cut (stop the stream
                before its usage), out (output tokens)."""
                test = body.get('kalmex_test') or {}
                with fake.lock:
                    fake.model_calls.append({'model': body.get('model'), 'stream': bool(body.get('stream')), 'tag': test.get('tag')})
                    status = None
                    if fake.fail_next:
                        status = fake.fail_next.pop(0)
                if test.get('sleep'):
                    time.sleep(float(test['sleep']))
                status = status or test.get('fail')
                if status:
                    data = json.dumps({'type': 'error', 'error': {'type': 'overloaded_error', 'message': 'busy'}}).encode()
                    self.send_response(int(status))
                    self.send_header('content-type', 'application/json')
                    self.send_header('content-length', str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    with fake.lock:
                        fake.answers.append({'status': int(status)})
                    return
                usage = {'input_tokens': len(raw) // 4, 'output_tokens': min(int(body.get('max_tokens') or 200),
                                                                            int(test.get('out') or 200)),
                         'cache_read_input_tokens': 0, 'cache_creation_input_tokens': 0}
                mid = f'msg_fake_{len(fake.model_calls)}'
                with fake.lock:
                    fake.answers.append({'status': 200, 'id': mid, 'model': body.get('model'), 'usage': usage,
                                         'cut': bool(test.get('cut'))})
                if not body.get('stream'):
                    return self._json(200, {'id': mid, 'type': 'message', 'role': 'assistant', 'model': body.get('model'),
                                            'content': [{'type': 'text', 'text': 'ok'}], 'stop_reason': 'end_turn',
                                            'usage': usage})
                self.send_response(200)
                self.send_header('content-type', 'text/event-stream')
                self.end_headers()
                start = {'type': 'message_start', 'message': {'id': mid, 'type': 'message', 'role': 'assistant',
                         'model': body.get('model'), 'content': [],
                         'usage': {**usage, 'output_tokens': 1}}}
                events = [('message_start', start),
                          ('content_block_start', {'type': 'content_block_start', 'index': 0,
                                                   'content_block': {'type': 'text', 'text': ''}}),
                          ('content_block_delta', {'type': 'content_block_delta', 'index': 0,
                                                   'delta': {'type': 'text_delta', 'text': 'ok'}})]
                if not test.get('cut'):
                    events += [('content_block_stop', {'type': 'content_block_stop', 'index': 0}),
                               ('message_delta', {'type': 'message_delta', 'delta': {'stop_reason': 'end_turn'},
                                                  'usage': {'output_tokens': usage['output_tokens']}}),
                               ('message_stop', {'type': 'message_stop'})]
                for name, data in events:
                    self.wfile.write(f'event: {name}\ndata: {json.dumps(data)}\n\n'.encode())
                    self.wfile.flush()
                self.close_connection = True

            def do_GET(self):
                if self.path.startswith('/lookup/'):
                    key = self.path[len('/lookup/'):]
                    with fake.lock:
                        fake.lookups += 1
                        found = fake.effects.get(key)
                    return self._json(200, found) if found else self._json(404, {'found': False})
                self._json(404, {})

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get('content-length') or 0))
                body = json.loads(raw or b'{}')
                if self.path == '/v1/messages':
                    return self._messages(raw, body)
                if self.path == '/send':
                    with fake.lock:
                        fake.calls += 1
                        if fake.failing:
                            return self._json(503, {'error': 'unavailable'})
                        key = body['key']
                        if key in fake.effects:
                            fake.duplicates += 1
                        else:
                            # the provider's own word that the effect happened (read by the agent's connectors)
                            fake.effects[key] = {'id': f'fx-{len(fake.effects) + 1}', 'key': key, 'ok': True,
                                                 'sent': True}
                        receipt = fake.effects[key]
                    # the provider has done it, and answers slowly: a kill now lands after the effect
                    time.sleep(float(body.get('delay') or 0))
                    return self._json(200, receipt)
                if self.path == '/ran':
                    with fake.lock:
                        fake.runs.append(body)
                    return self._json(200, {'ok': True})
                if self.path.startswith('/api/') and self.path.endswith('/envelope/'):
                    raw = body if isinstance(body, dict) else {}
                    return self._json(200, {'id': raw.get('event_id', '')})
                self._json(404, {})

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.url = f'http://127.0.0.1:{self.server.server_port}'
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self):
        self.server.shutdown()


class Collector:
    """A Sentry-compatible collector: POST /api/<project>/envelope/ with an envelope (three JSON lines)."""

    def __init__(self):
        self.events: list[dict] = []
        self.received_at: list[float] = []
        self.headers: list[dict] = []
        me = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get('content-length') or 0)).decode('utf-8', 'replace')
                lines = [ln for ln in raw.split('\n') if ln.strip()]
                if len(lines) >= 3:
                    me.events.append(json.loads(lines[2]))
                    me.received_at.append(time.time())
                    me.headers.append({'auth': self.headers.get('x-sentry-auth', ''), 'raw': raw})
                self.send_response(200)
                self.send_header('content-length', '2')
                self.end_headers()
                self.wfile.write(b'{}')

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.dsn = f'http://publickey@127.0.0.1:{self.server.server_port}/7'
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self):
        self.server.shutdown()


def worker_env(**extra) -> dict:
    env = dict(os.environ)
    env.update({'PYTHONPATH': os.pathsep.join([str(ROOT), str(BACKEND)]), 'PYTHONIOENCODING': 'utf-8',
                'KALMEX_LOG_DIR': '-', 'KALMEX_STRICT_SERVICE_SCOPE': '1'})
    env.update({k: str(v) for k, v in extra.items()})
    return env


class WorkerProcess:
    """The real job worker (backend/worker.py) as its own process, with the test kinds loaded."""

    def __init__(self, *args, log: Path | None = None, **env):
        self.args = ['--plugin', 'db.tests.job_worker_kinds', '--only-plugins', '--no-dispatch', '--no-platform', *args]
        self.env = worker_env(**env)
        self.log = log
        self.proc = None
        self.starts = 0
        self.kills = 0

    def start(self):
        out = open(self.log, 'ab') if self.log else subprocess.DEVNULL
        self.proc = subprocess.Popen([sys.executable, 'worker.py', *self.args], cwd=BACKEND, env=self.env,
                                     stdout=out, stderr=subprocess.STDOUT)
        self.starts += 1
        return self

    def kill(self):
        """A hard kill (no chance to give jobs back): the crash case."""
        if self.proc and self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=30)
            self.kills += 1

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                self.proc.kill()

    def alive(self) -> bool:
        return bool(self.proc and self.proc.poll() is None)
