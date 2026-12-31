"""A fake OpenAI-compatible model server on 127.0.0.1 for the local model tests.

A real HTTP server in a thread (no model, no download, nothing leaves the machine): it answers the way Ollama's
OpenAI-compatible interface does (https://docs.ollama.com/api/openai-compatibility):

    GET  /v1/models              {"object": "list", "data": [{"id": "qwen3:8b", ...}]}
    GET  /api/version            {"version": "0.0.0-fake"} (only with ollama=True: how Ollama is recognised)
    POST /v1/chat/completions    one answer, or server-sent chunks with stream=true (text pieces, tool call
                                 pieces split across chunks, a finish reason, a last usage chunk, [DONE])

    with LocalModelFake(models=['qwen3:8b', 'llama3.2:3b']) as fake:
        fake.base_url            # http://127.0.0.1:<port>/v1
        fake.chats               # every chat request body it received

A tool call is answered when the request offers tools and the last user message contains the word "weather".
`FakeLedger` stands in for the usage ledger (services/usage/ledger.py reserve and settle) in tests without a
database; `down=True` makes every reservation fail.
"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REPLY = 'Two plus two is four.'


class LocalModelFake:
    def __init__(self, models=('qwen3:8b', 'mistral:latest', 'llama3.2:3b', 'my-own-model:1b', 'gpt-oss:120b-cloud'),
                 *, ollama: bool = True, reply: str = REPLY, delay: float = 0.0, redirect_to: str = '', key: str = '', lists_openly: bool = True):
        self.models = list(models)
        self.ollama = ollama
        self.reply = reply
        self.delay = delay              # seconds before the first chunk (a model reading its prompt)
        self.key, self.lists_openly = key, lists_openly      # started with a key; it may still list its models to everybody
        self.redirect_to = redirect_to  # every request answered with a 302 to this address (a redirect probe)
        self.chats: list[dict] = []
        self.gets: list[str] = []
        self.keys: list[str] = []       # every Authorization it was ever sent, on any path
        self.headers: list[dict] = []
        self._server = None
        self._thread = None

    # ---- life
    def __enter__(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def log_message(self, *args):          # quiet
                pass

            def _json(self, status, value):
                raw = json.dumps(value).encode()
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _redirect(self):
                self.send_response(302)
                self.send_header('Location', fake.redirect_to + self.path.removeprefix('/v1'))
                self.send_header('Content-Length', '0')
                self.end_headers()

            def _locked(self, open_=False):
                if said := self.headers.get('Authorization'):
                    fake.keys.append(said)
                if not fake.key or open_ or said == f'Bearer {fake.key}':
                    return False
                self._json(401, {'error': {'message': 'Invalid API Key', 'type': 'authentication_error'}})
                return True

            def do_GET(self):
                fake.gets.append(self.path)
                if self._locked(fake.lists_openly):
                    return None
                if fake.redirect_to:
                    return self._redirect()
                if self.path == '/v1/models':
                    return self._json(200, {'object': 'list', 'data': [
                        {'id': m, 'object': 'model', 'created': 1790000000, 'owned_by': 'library'} for m in fake.models]})
                if self.path == '/api/version' and fake.ollama:
                    return self._json(200, {'version': '0.0.0-fake'})
                return self._json(404, {'error': 'not found'})

            def do_POST(self):
                length = int(self.headers.get('Content-Length') or 0)
                body = json.loads(self.rfile.read(length) or b'{}')
                fake.headers.append({k.lower(): v for k, v in self.headers.items()})
                if fake.redirect_to:
                    fake.chats.append(body)
                    return self._redirect()
                if self._locked():
                    return None
                if self.path != '/v1/chat/completions':
                    return self._json(404, {'error': 'not found'})
                fake.chats.append(body)
                if body.get('model') not in fake.models:
                    return self._json(404, {'error': {'message': f"model '{body.get('model')}' not found"}})
                if fake.delay:
                    time.sleep(fake.delay)
                last = ''
                for m in body.get('messages') or []:
                    if m.get('role') == 'user':
                        last = m.get('content') if isinstance(m.get('content'), str) else ''
                wants_tool = bool(body.get('tools')) and 'weather' in last.lower()
                usage = {'prompt_tokens': 21, 'completion_tokens': 7, 'total_tokens': 28}
                if not body.get('stream'):
                    message = {'role': 'assistant', 'content': '' if wants_tool else fake.reply}
                    if wants_tool:
                        message['tool_calls'] = [{'id': 'call_1', 'type': 'function', 'function': {
                            'name': 'get_weather', 'arguments': json.dumps({'city': 'Paris'})}}]
                    return self._json(200, {'id': 'chatcmpl-fake', 'object': 'chat.completion', 'model': body['model'],
                                            'choices': [{'index': 0, 'message': message,
                                                         'finish_reason': 'tool_calls' if wants_tool else 'stop'}],
                                            'usage': usage})
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream')
                self.send_header('Connection', 'close')
                self.end_headers()

                def chunk(delta=None, finish=None, use=None):
                    value = {'id': 'chatcmpl-fake', 'object': 'chat.completion.chunk', 'model': body['model'],
                             'choices': [] if use else [{'index': 0, 'delta': delta or {}, 'finish_reason': finish}]}
                    if use:
                        value['usage'] = use
                    self.wfile.write(b'data: ' + json.dumps(value).encode() + b'\n\n')
                    self.wfile.flush()
                if wants_tool:
                    chunk({'role': 'assistant', 'tool_calls': [{'index': 0, 'id': 'call_1', 'type': 'function',
                                                                'function': {'name': 'get_weather', 'arguments': '{"ci'}}]})
                    chunk({'tool_calls': [{'index': 0, 'function': {'arguments': 'ty": "Paris"}'}}]})
                    chunk(finish='tool_calls')
                else:
                    words = fake.reply.split(' ')
                    for i, w in enumerate(words):
                        chunk({'content': w + (' ' if i < len(words) - 1 else '')})
                        time.sleep(0.01)
                    chunk(finish='stop')
                if (body.get('stream_options') or {}).get('include_usage'):
                    chunk(use=usage)
                self.wfile.write(b'data: [DONE]\n\n')
                self.wfile.flush()
                self.close_connection = True

        self._server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._server.shutdown()
        self._server.server_close()

    @property
    def port(self) -> int:
        return self._server.server_address[1]

    @property
    def base_url(self) -> str:
        return f'http://127.0.0.1:{self.port}/v1'


def free_port() -> int:
    """A port with nothing listening on it (bound, then released)."""
    import socket
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    port = s.getsockname()[1]
    s.close()
    return port


class FakeLedger:
    """reserve and settle of services/usage/ledger.py, in memory: the rows a local call wrote."""

    def __init__(self, down: bool = False):
        self.down = down
        self.rows: list[dict] = []

    def install(self, monkeypatch):
        from services.usage import ledger
        monkeypatch.setattr(ledger, 'reserve', self.reserve)
        monkeypatch.setattr(ledger, 'settle', self.settle)
        return self

    def reserve(self, *, provider, model='', estimate, input_estimate=0.0, attempt=1, entry_id=None, tags=None, ttl=600):
        if self.down:
            raise RuntimeError('the ledger is down (fake)')
        from services.tenancy import current_workspace_id
        from services.usage.ledger import Entry
        ws = current_workspace_id() or ''
        row = {'id': f'row-{len(self.rows) + 1}', 'workspace_id': ws, 'provider': provider, 'model': model,
               'estimate': estimate, 'optional': (tags or {}).get('optional'), 'feature': (tags or {}).get('feature'),
               'status': 'reserved', 'cost': None, 'basis': None, 'units': None}
        self.rows.append(row)
        return Entry(row['id'], ws, provider, model, float(estimate), float(input_estimate), dict(tags or {}))

    def settle(self, entry, *, cost, basis, units=None, receipt=None, request_ref='', reason=''):
        row = next(r for r in self.rows if r['id'] == entry.id)
        row.update(status='settled', cost=cost, basis=basis, units=dict(units or {}), reason=reason)
        return {'outcome': 'settled'}
