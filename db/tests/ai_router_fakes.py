"""A fake AI provider for the model router's database tests.

It answers each provider's own API in that provider's own shape (the answers of backend/tests/fixtures/ai,
with the requested model written in) and its model list API from tools/self_host/offline/model_lists, and it
keeps every request it saw. Installed in place of the shared HTTP client (services.provider_http.get), so
the real backend code runs unchanged and nothing leaves the machine.

    fake = FakeProviders()
    with fake.installed():
        r = s.call('POST', '/ai/run', ...)
    fake.messages        # [(provider, model), ...] of every answered model request
"""
from __future__ import annotations

import copy
import json
from contextlib import contextmanager
from pathlib import Path

import httpx

from db.tests.chat_stream_fakes import recorded_list

ROOT = Path(__file__).resolve().parents[2]
AI = ROOT / 'backend' / 'tests' / 'fixtures' / 'ai'
HOSTS = {'api.anthropic.com': 'anthropic', 'api.openai.com': 'openai', 'generativelanguage.googleapis.com': 'google'}


class FakeProviders:
    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.messages: list[tuple[str, str]] = []
        self.list_calls: list[str] = []
        self.lists = {p: recorded_list(p) for p in ('anthropic', 'openai', 'google')}
        self.fail: dict[str, int] = {}          # provider -> HTTP status for its model requests
        self.count = 0
        # S10b: an Anthropic answer that reports the tokens of the prompt it was sent and half its output limit
        # (a realistic bill, for the spending-cap test); default: S10's fixed 120 and 40
        self.real_usage = False

    # ---- changing the recorded lists (test 6: one new and one retired model)
    def add_model(self, provider: str, model: str):
        page = self.lists[provider][-1]
        if provider == 'anthropic':
            page['data'].append({'type': 'model', 'id': model, 'display_name': model, 'created_at': '2026-10-26T00:00:00Z',
                                 'lifecycle': 'active', 'max_input_tokens': 1000000, 'max_tokens': 128000})
        elif provider == 'openai':
            page['data'].append({'id': model, 'object': 'model', 'created': 1793000000, 'owned_by': 'system',
                                 'shutdown_date': None})
        else:
            page['models'].append({'name': f'models/{model}', 'displayName': model,
                                   'supportedGenerationMethods': ['generateContent']})

    def drop_model(self, provider: str, model: str):
        for page in self.lists[provider]:
            key = 'models' if provider == 'google' else 'data'
            page[key] = [m for m in page[key] if (m.get('id') or str(m.get('name', '')).removeprefix('models/')) != model]

    # ---- the transport
    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        provider = HOSTS.get(request.url.host)
        if provider is None:
            return httpx.Response(404, json={'error': 'unknown host'})
        path = request.url.path
        if request.method == 'GET' and path.rstrip('/').endswith('/models'):
            self.list_calls.append(provider)
            return self._list(provider, request)
        body = json.loads(request.content or b'{}')
        model = body.get('model') or path.split('/models/')[-1].split(':')[0]
        if provider in self.fail:
            status = self.fail[provider]
            kind = 'overloaded_error' if status >= 500 else 'invalid_request_error'
            return httpx.Response(status, json={'type': 'error', 'error': {'type': kind, 'message': 'refused by the fake'}})
        self.count += 1
        self.messages.append((provider, model))
        text = f'[{model}] draft {self.count}'
        if body.get('stream') or ':streamGenerateContent' in path:
            return self._stream(provider, model, text)
        if provider == 'anthropic':
            data = json.loads((AI / 'anthropic' / 'plain.json').read_text(encoding='utf-8'))
            data.update(model=model, id=f'msg_fake_{self.count}')
            data['content'] = [{'type': 'text', 'text': text}]
            if self.real_usage:
                data['usage'].update(input_tokens=max(1, len(request.content) // 4),
                                     output_tokens=max(1, int(body.get('max_tokens') or 80) // 2))
            else:
                data['usage'].update(input_tokens=120, output_tokens=40)
            return httpx.Response(200, json=data, headers={'request-id': f'req_fake_{self.count}'})
        if provider == 'openai':
            data = json.loads((AI / 'openai' / 'plain.json').read_text(encoding='utf-8'))
            data.update(model=model, id=f'resp_fake_{self.count}')
            data['output'][1]['content'][0]['text'] = text
            return httpx.Response(200, json=data, headers={'x-request-id': f'req_fake_{self.count}'})
        data = json.loads((AI / 'google' / 'plain.json').read_text(encoding='utf-8'))
        data['modelVersion'] = model
        data['candidates'][0]['content']['parts'][0]['text'] = text
        return httpx.Response(200, json=data, headers={'x-request-id': f'req_fake_{self.count}'})

    def _stream(self, provider: str, model: str, text: str) -> httpx.Response:
        """A streamed answer: the recorded stream of that provider (backend/tests/fixtures/ai/<provider>/
        stream.sse) with the requested model written in; Anthropic's text is this fake's own line."""
        raw = (AI / provider / 'stream.sse').read_text(encoding='utf-8')
        recorded = {'anthropic': '"model":"claude-haiku-5-5"', 'openai': '"model":"gpt-6-luna"',
                    'google': '"modelVersion":"gemini-3.8-flash"'}[provider]
        raw = raw.replace(recorded, recorded.split(':')[0] + ':' + json.dumps(model))
        if provider == 'anthropic':
            raw = raw.replace('"text":"One, two, three, four,"', '"text":' + json.dumps(text)).replace('"text":" five"', '"text":""')
        header = 'request-id' if provider == 'anthropic' else 'x-request-id'
        return httpx.Response(200, content=raw.encode('utf-8'),
                              headers={'content-type': 'text/event-stream', header: f'req_fake_{self.count}'})

    def _list(self, provider: str, request: httpx.Request) -> httpx.Response:
        pages = self.lists[provider]
        cursor = request.url.params.get('pageToken') or request.url.params.get('after_id')
        index = 0
        if cursor:
            index = int(cursor.split('-')[-1]) - 1 if cursor.startswith('page-') else len(pages) - 1
        page = copy.deepcopy(pages[min(index, len(pages) - 1)])
        return httpx.Response(200, json=page)

    def client(self, **_):
        return httpx.AsyncClient(transport=httpx.MockTransport(self))

    @contextmanager
    def installed(self):
        """Every provider call of the backend (adapters and model lists) goes to this fake."""
        from services import provider_http
        real = provider_http.get
        provider_http.get = self.client
        try:
            yield self
        finally:
            provider_http.get = real
