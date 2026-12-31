"""A fake Ollama on 127.0.0.1 for the local conversation tests: its own endpoints, as the
documentation states them (https://docs.ollama.com/api/chat, https://docs.ollama.com/api/tags and
https://docs.ollama.com/api/show):

    GET  /api/tags    {"models": [{"name", "digest", "details": {"context_length"}}]}
    POST /api/show    {"capabilities": ["completion", "tools", "thinking"]}
    POST /api/chat    newline-delimited JSON chunks: message.content, message.thinking, message.tool_calls, and a last
                      chunk with done, done_reason, prompt_eval_count and eval_count
    GET  /v1/models   the compatible list (a server that is not Ollama has only this)

`script` is a list of turns, one used for each POST /api/chat (the last repeats):
    {'say': 'words'}                         plain text, then done
    {'tool': ('cannot', {...}), 'say': ''}   one whole tool call (text beside it when 'say' is set)
    {'thinking': 'hm', 'say': 'words'}       thinking in its own field; {'leak': True} writes <think> into the content
    {'raw_args': '{"say": '}                 a tool call whose arguments are not JSON (a broken one)
    {'status': 500}                          an HTTP error before anything
    {'stall': True}                          one chunk, then nothing until the client leaves (fake.left is set)
    {'drop_after': 1}                        the connection closes after that many chunks (a server that died)
    {'prompt_eval_count': 12}                what the server says it read (default: a quarter of the body's characters)
A server that goes silent: `hang_on={1, 5}` the 1st and the 5th real call (one with messages) send nothing at all
until the client leaves; `hang_always=True` every real call; `stuck=True` every real call until an unload. An unload (a request with no messages and keep_alive 0) is
recorded in `unloads`; the next real call is a new call. `real` counts the real calls.
Every body it received is in `chats`; `models` and `capabilities` are the server's own listing.
"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class OllamaFake:
    def __init__(self, script=None, *, models=None, think_models=('qwen3.5:2b',), context_length=262144,
                 digest='sha256:aaaa1111', hang_on=(), hang_always=False, stuck=False):
        self.script = list(script or [{'say': 'Two plus two is four.'}])
        self.digests = dict(models or {'qwen3.5:2b': digest})
        self.think_models = set(think_models)
        self.context_length = context_length
        self.chats: list[dict] = []
        self.hang_on, self.hang_always, self.stuck = set(hang_on), hang_always, stuck
        self.real = 0
        self.unloads: list[dict] = []
        self.paths: list[str] = []
        self.left = threading.Event()
        self.started = threading.Event()
        self.alive = True
        self._server = None

    @property
    def base_url(self) -> str:
        return f'http://127.0.0.1:{self._server.server_address[1]}'

    def __enter__(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.0'          # a body that ends when the connection does

            def log_message(self, *args):
                pass

            def _json(self, status, value):
                raw = json.dumps(value).encode()
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                fake.paths.append(self.path)
                if self.path == '/api/tags':
                    return self._json(200, {'models': [
                        {'name': n, 'model': n, 'digest': d, 'details': {'context_length': fake.context_length}}
                        for n, d in fake.digests.items()]})
                if self.path == '/api/version':
                    return self._json(200, {'version': '0.0.0-fake'})
                if self.path == '/v1/models':
                    return self._json(200, {'object': 'list', 'data': [{'id': n} for n in fake.digests]})
                return self._json(404, {'error': 'not found'})

            def do_POST(self):
                length = int(self.headers.get('Content-Length') or 0)
                body = json.loads(self.rfile.read(length) or b'{}')
                fake.paths.append(self.path)
                if self.path == '/api/show':
                    caps = ['completion', 'tools'] + (['thinking'] if body.get('model') in fake.think_models else [])
                    return self._json(200, {'capabilities': caps})
                if self.path != '/api/chat':
                    return self._json(404, {'error': 'not found'})
                if not body.get('messages') and body.get('keep_alive') in (0, '0', '0s'):      # an unload request
                    fake.unloads.append(body)
                    fake.stuck = False
                    return self._json(200, {'model': body.get('model'), 'done': True, 'done_reason': 'unload'})
                fake.chats.append(body)
                if not body.get('messages'):                       # a load request: no messages
                    return self._json(200, {'model': body.get('model'), 'done': True, 'done_reason': 'load'})
                fake.real += 1
                if fake.hang_always or fake.stuck or fake.real in fake.hang_on:       # silence: not one byte until the client leaves
                    fake.started.set()
                    deadline = time.monotonic() + 20
                    while time.monotonic() < deadline:
                        time.sleep(0.05)
                        if self.connection.fileno() < 0:
                            break
                        try:
                            self.connection.setblocking(False)
                            if self.connection.recv(1, __import__('socket').MSG_PEEK) == b'':
                                break
                        except BlockingIOError:
                            pass
                        except OSError:
                            break
                    fake.left.set()
                    return
                index = min(len(fake.chats) - 1, len(fake.script) - 1)
                turn = fake.script[index]
                if turn.get('status'):
                    return self._json(turn['status'], {'error': 'planted'})
                self.send_response(200)
                self.send_header('Content-Type', 'application/x-ndjson')
                self.end_headers()
                sent = [0]

                def put(message=None, **more):
                    value = {'model': body['model'], 'created_at': '2026-12-13T00:00:00Z',
                             'message': {'role': 'assistant', 'content': '', **(message or {})}, 'done': False, **more}
                    self.wfile.write(json.dumps(value).encode() + b'\n')
                    self.wfile.flush()
                    sent[0] += 1
                    if turn.get('drop_after') and sent[0] >= turn['drop_after']:
                        raise ConnectionAbortedError()
                try:
                    fake.started.set()
                    if turn.get('thinking'):
                        put({'thinking': turn['thinking']})
                    if turn.get('leak'):
                        put({'content': '<think>private reasoning</think>'})
                    if turn.get('stall'):
                        put({'content': 'One. '})
                        deadline = time.monotonic() + 20
                        while time.monotonic() < deadline:
                            try:
                                self.wfile.write(b'\n')
                                self.wfile.flush()
                            except OSError:
                                fake.left.set()
                                return
                            time.sleep(0.05)
                        return
                    for word in [w for w in (turn.get('say') or '').split(' ') if w] if turn.get('say') else []:
                        put({'content': word + ' '})
                    if turn.get('tool'):
                        name, args = turn['tool']
                        put({'tool_calls': [{'function': {'name': name, 'arguments': args}}]})
                    if turn.get('raw_args') is not None:
                        put({'tool_calls': [{'function': {'name': 'cannot', 'arguments': turn['raw_args']}}]})
                    put(done=True, done_reason='stop', prompt_eval_count=turn.get('prompt_eval_count', max(1, len(json.dumps(body)) // 4)),
                        eval_count=12)
                except (OSError, ConnectionAbortedError):
                    fake.left.set()
                self.close_connection = True

        self._server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self._server.daemon_threads = True
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self._server.shutdown()
        self._server.server_close()
