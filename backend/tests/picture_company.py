"""A stand-in for the picture APIs of OpenAI and Google on this computer: it answers as their documentation says (read
26 December 2026: images/generations, images/edits and the interactions API with its error page) and keeps what it was asked.
Not a test file.

    with PictureCompany('openai') as company:
        company.next('ok'); company.asked[0]['body']
"""
from __future__ import annotations

import base64
import io
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PIL import Image

SIZES = {'1024x1024': (1024, 1024), '1536x1024': (1536, 1024), '1024x1536': (1024, 1536), '1:1': (1024, 1024), '3:2': (1248, 832),
         '2:3': (832, 1248)}


def drawn(size) -> bytes:
    """A picture no other one is equal to, as a real company's never is."""
    out = io.BytesIO()
    Image.new('RGB', size, tuple(os.urandom(3))).save(out, 'PNG')
    return out.getvalue()


ERRORS = {
    'openai': {
        'refused': (400, {'type': 'image_generation_user_error', 'code': 'moderation_blocked', 'message': 'Your request was rejected by the safety system.',
                          'moderation_details': {'moderation_stage': 'input', 'categories': ['violence']}}),
        'no_credit': (429, {'type': 'insufficient_quota', 'code': 'credit_balance_exhausted', 'message': 'You have no credits left.'}),
        'bad_key': (401, {'type': 'invalid_request_error', 'code': 'invalid_api_key', 'message': 'Incorrect API key provided.'}),
        'unverified': (403, {'type': 'invalid_request_error', 'code': None, 'message': 'Your organization must be verified to use the model '
                             '`gpt-image-2.6-flare`. Please go to: https://platform.openai.com/settings/organization/general'}),
        'busy': (429, {'type': 'requests', 'code': 'rate_limit_exceeded', 'message': 'Rate limit reached.'}),
        'gone': (404, {'type': 'invalid_request_error', 'code': 'model_not_found', 'message': 'The model does not exist.'}),
        'away': (503, {'type': 'server_error', 'code': None, 'message': 'The server is overloaded.'})},
    'google': {
        'refused': (400, {'code': 'image_safety', 'message': 'Safety violations blocked image generation.'}),
        'no_credit': (402, {'code': 'payment_required', 'message': 'Your Prepay credit balance is depleted.'}),
        'bad_key': (401, {'code': 'authentication', 'message': 'API key not valid.'}),
        'unverified': (403, {'code': 'permission_denied', 'message': 'Your project requires verification.'}),
        'busy': (429, {'code': 'too_many_requests', 'message': 'Too many requests.'}),
        'gone': (404, {'code': 'model_not_found', 'message': 'The specified model was not found.'}),
        'away': (503, {'code': 'service_unavailable', 'message': 'The service is overloaded.'})}}


class PictureCompany:
    def __init__(self, name: str):
        self.name, self.asked, self.line, self.made, self.release = name, [], [], [], threading.Event()
        company = self

        class Answer(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['content-length'])))
                company.asked.append({'path': self.path, 'body': body, 'headers': {k.lower(): v for k, v in self.headers.items()}})
                status, data = company.answer(company.line.pop(0) if company.line else 'ok', body)
                raw = json.dumps(data).encode()
                try:
                    self.send_response(status)
                    self.send_header('content-type', 'application/json')
                    self.send_header('content-length', str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                except OSError:                 # whoever asked is gone
                    pass
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Answer)
        self.server.daemon_threads = True
        self.host = f'127.0.0.1:{self.server.server_address[1]}'
        self.url = 'http://' + self.host

    def next(self, *how) -> None:
        self.line.extend(how)

    def answer(self, how: str, body: dict) -> tuple[int, dict]:
        if how in ERRORS[self.name]:
            status, error = ERRORS[self.name][how]
            return status, {'error': error}
        if how == 'slow':
            self.release.wait(20)
        asked = body.get('size') or (body.get('response_format') or {}).get('aspect_ratio')
        data = drawn(SIZES[asked])
        self.made.append(data)
        text = base64.b64encode(data[:len(data) // 2] if how == 'broken' else data).decode()
        given = body.get('images') or [x for x in body.get('input') or [] if x.get('type') == 'image']
        if self.name == 'openai':
            into = {'text_tokens': 70, 'image_tokens': 1500 * len(given)}
            return 200, {'created': int(time.time()), 'model': body['model'], 'output_format': 'png', 'quality': 'medium', 'size': asked,
                         'data': [] if how == 'empty' else [{'b64_json': text}],
                         'usage': {'input_tokens': sum(into.values()), 'input_tokens_details': into, 'output_tokens': 1132,
                                   'output_tokens_details': {'image_tokens': 1132, 'text_tokens': 0}, 'total_tokens': sum(into.values()) + 1132}}
        by_kind = [{'modality': 'text', 'tokens': 70}, *([{'modality': 'image', 'tokens': 1000 * len(given)}] if given else [])]
        return 200, {'object': 'interaction', 'status': 'completed', 'model': body['model'],
                     'usage': {'total_input_tokens': sum(m['tokens'] for m in by_kind), 'input_tokens_by_modality': by_kind, 'total_output_tokens': 1120,
                               'output_tokens_by_modality': [{'modality': 'image', 'tokens': 1120}], 'total_thought_tokens': 300, 'total_cached_tokens': 0},
                     'steps': [{'type': 'thought', 'signature': 'x'},
                               {'type': 'model_output', 'content': [] if how == 'empty' else [{'type': 'image', 'mime_type': 'image/png', 'data': text}]}]}

    def __enter__(self):
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *_):
        self.release.set()
        self.server.shutdown()
        self.server.server_close()


def in_place(monkeypatch, *companies) -> None:
    """The adapters and the meter take these for the real companies."""
    from services.ai import catalog
    for company in companies:
        monkeypatch.setitem(catalog.data()['providers'][company.name], 'base_url', company.url)
    monkeypatch.setenv('KALMEX_USAGE_PROVIDER_HOSTS', json.dumps({c.host: c.name for c in companies}))
