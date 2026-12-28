"""The meter: every HTTP call to a paid provider is reserved, measured and settled in the
usage ledger, whichever code makes it.

`install()` (called once by main.py and worker.py) wraps httpx's own transports, so every client of every
module is covered without changing a call site: the shared adapters (services/ai), the older conversation
and tool paths, embeddings, speech, images, research, video. For each POST to a priced endpoint of a known
provider host:

  1. the request body gives the model and its output limit; the reservation is an upper bound (the prompt
     at token_bound: one token per two plain characters, one per other character, at the cache-write rate
     when the request asks for caching, plus the whole output limit, plus the tools it may call), so
     optional work does not pass its cap; the input-size estimate (about four bytes a token) is kept too;
  2. at the cap, optional work is refused before anything is sent (SpendingCapReached; the running job is
     marked so the worker pauses it even when the calling code swallows the error);
  3. the answer's own usage numbers settle the row as MEASURED, read from the JSON answer or from the event
     stream as it passes through to the caller (nothing is buffered or changed);
  4. no usage numbers (a timeout, a cut stream, a lost connection after the request went out) settles it as
     ESTIMATED from the input size, because the provider may still bill it; a connection that never opened
     costs nothing; a provider error answer (4xx, 5xx) costs nothing.

Every attempt is its own row: a retried call is two rows, a timed-out attempt is a row too.
KALMEX_USAGE_PROVIDER_HOSTS (JSON {"host:port": "provider"}) adds hosts; tests point a fake provider here.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from contextlib import contextmanager
from contextvars import ContextVar
from urllib.parse import parse_qs

import httpx

from services.usage import ledger, prices

logger = logging.getLogger(__name__)

PROVIDER_HOSTS = {
    'api.anthropic.com': 'anthropic', 'api.openai.com': 'openai', 'generativelanguage.googleapis.com': 'google',
    'api.deepgram.com': 'deepgram', 'api.eu.deepgram.com': 'deepgram', 'api.elevenlabs.io': 'elevenlabs', 'api.perplexity.ai': 'perplexity',
    'queue.fal.run': 'fal',
    'api.tavily.com': 'tavily',
}
PRICED = {
    'anthropic': ('/v1/messages',),
    'openai': ('/v1/responses', '/v1/chat/completions', '/v1/embeddings', '/v1/images', '/v1/audio'),
    'google': ('/interactions', ':generateContent', ':streamGenerateContent', ':embedContent', ':batchEmbedContents'),
    'deepgram': ('/v1/listen', '/v1/speak'),
    'elevenlabs': ('/v1/text-to-speech', '/v1/speech-to-text', '/v1/sound-generation'),
    'perplexity': ('/chat/completions', '/search'),
    'tavily': ('/search',),
    'fal': ('/fal-ai/',),
}
NOT_PRICED = ('/count_tokens', '/v1/models')
_installed = {'done': False}


def _extra_hosts() -> dict:
    try:
        return json.loads(os.getenv('KALMEX_USAGE_PROVIDER_HOSTS') or '{}')
    except ValueError:
        return {}


def provider_of(request: httpx.Request) -> str | None:
    if request.method != 'POST':
        return None
    host = request.url.host or ''
    netloc = f'{host}:{request.url.port}' if request.url.port else host
    provider = _extra_hosts().get(netloc) or PROVIDER_HOSTS.get(host)
    if not provider:
        return None
    path = request.url.path
    if any(p in path for p in NOT_PRICED):
        return None
    return provider if any(p in path for p in PRICED.get(provider, ())) else None


_ESCAPE = re.compile(rb'\\u[0-9a-fA-F]{4}')


def token_bound(raw: bytes) -> int:
    """The most tokens a request body can hold as a prompt: a plain character (Latin text, code, JSON) at
    most one token per two, any other character (Hebrew, Arabic, Chinese, emoji, a JSON escape of one) one
    token each. Real text is well under it (English about four characters a token)."""
    escapes = len(_ESCAPE.findall(raw))
    text = raw.decode('utf-8', 'replace')
    wide = sum(1 for ch in text if ord(ch) > 127)
    plain = len(text) - wide - escapes * 6
    return max(0, plain) // 2 + wide + escapes + 16


def token_guess(raw: bytes) -> int:
    """A realistic token count of a request body (for charging an attempt that returned no numbers):
    plain text at four characters a token, other characters at about one and a half."""
    escapes = len(_ESCAPE.findall(raw))
    text = raw.decode('utf-8', 'replace')
    wide = sum(1 for ch in text if ord(ch) > 127)
    plain = max(0, len(text) - wide - escapes * 6)
    return int(plain / 4 + (wide + escapes) / 1.5)


def wire_output_limit(body: dict) -> int | None:
    value = (body.get('max_tokens') or body.get('max_output_tokens') or body.get('max_completion_tokens')
             or (body.get('generation_config') or {}).get('max_output_tokens')
             or (body.get('generationConfig') or {}).get('maxOutputTokens'))
    return int(value) if value else None


class Call:
    """One metered attempt: what was asked, what it may cost, what it did cost."""

    def __init__(self, provider: str, request: httpx.Request):
        self.provider = provider
        self.path = request.url.path
        self.query = parse_qs(request.url.query.decode() if isinstance(request.url.query, bytes) else str(request.url.query))
        try:
            self.raw = bytes(request.content or b'')
        except httpx.RequestNotRead:
            self.raw = b''
        self.body = {}
        if self.raw[:1] in (b'{', b'['):
            try:
                self.body = json.loads(self.raw)
            except ValueError:
                self.body = {}
        self.model = self._model()
        self.stream = bool(self.body.get('stream')) or 'streamGenerateContent' in self.path
        self.usage: dict = {}
        from services.usage.ended import Output
        self.billable = Output()
        self.text_chars = 0
        self.finished = False
        self.request_ref = ''
        self.entry = None
        self.settled = False
        self.estimated = False
        self._buffer = ''
        self._decoder = None
        self.started = time.monotonic()

    # ---------------------------------------------------------------- what was asked
    def _model(self) -> str:
        if self.provider == 'google':
            if self.path.endswith('/interactions'):
                return str(self.body.get('model') or '')
            seg = self.path.split('/models/')[-1]
            return seg.split(':')[0]
        if self.provider == 'deepgram':
            model = (self.query.get('model') or ['nova-3' if '/v1/listen' in self.path else 'aura-2'])[0]
            if '/v1/speak' in self.path:       # aura-2-thalia-en: the voice of the aura-2 model
                return 'aura-2' if model.startswith('aura-2') else 'aura-1' if model.startswith('aura') else model
            return model.replace('-general', '')
        if self.provider == 'elevenlabs':
            return str(self.body.get('model_id') or ('scribe_v2' if 'speech-to-text' in self.path else 'eleven_multilingual_v2'))
        if self.provider == 'fal':
            return self.path.strip('/').rsplit('/', 1)[0] if self.path.count('/') > 2 else self.path.strip('/')
        return str(self.body.get('model') or '')

    def output_limit(self) -> int:
        limit = wire_output_limit(self.body)
        if limit:
            return limit
        try:
            from services.ai import catalog
            entry = catalog.data()['models'].get(self.model) or {}
            if entry.get('max_output_tokens'):
                return int(entry['max_output_tokens'])
        except Exception:
            pass
        given = prices.defaults()['output_tokens']
        return int(given.get(self.provider, given['other']))

    def tool_allowance(self) -> float:
        calls = 0
        for tool in self.body.get('tools') or []:
            if not isinstance(tool, dict):        # not a tool the provider runs (spend.server_tools reads it so too)
                continue
            kind = str(tool.get('type') or tool.get('name') or '')
            if kind == 'google_maps' and self.provider == 'google':
                return prices.tool_cost('google:search_grounding', prices.defaults()['searches_per_tool'])
            if 'web_search' in kind or 'google_search' in kind:
                calls += int(tool.get('max_uses') or self.body.get('max_tool_calls')
                             or prices.defaults()['searches_per_tool'])
            elif 'google_search' in tool:         # Google's tool has no type: its key is the tool (S10.33, switched off)
                calls += int(prices.defaults()['searches_per_tool'])
        rate = {'anthropic': 'anthropic:web_search', 'openai': 'openai:web_search',
                'google': 'google:search_grounding'}.get(self.provider)
        return prices.tool_cost(rate, calls) if rate and calls else 0.0

    def picture_expected(self) -> tuple[float, float] | None:
        """(the most to hold, what it most likely costs) of a call that makes a picture; None for any other call, and for a
        model without a picture price. Its size says nothing of its price: a picture it starts from is megabytes of base64, and
        the picture it makes is billed by its shape and quality (services/ai/pictures.json)."""
        if prices.picture_rates(self.model) is None:
            return None
        from services.ai import pictures
        mine, body = pictures.table()[self.provider], self.body
        parts = body.get('input') if self.provider == 'google' else body.get('images')
        given = [x for x in parts if isinstance(x, dict) and (self.provider == 'openai' or x.get('type') == 'image')] if isinstance(parts, list) else []
        said = body.get('prompt') or ' '.join(str(x.get('text') or '') for x in parts or [] if isinstance(x, dict))
        words = str(said).encode()
        asked = body.get('size') or (body.get('response_format') or {}).get('aspect_ratio')
        shape = next((s for s, row in mine['sizes'].items() if row[0] == asked), None)
        out = mine['output_tokens'][shape] if shape else max(mine['output_tokens'].values())
        image_in = len(given) * int(prices.defaults()['picture_input_tokens'])
        likely = prices.picture_cost(self.model, text_in=token_guess(words), image_in=image_in, image_out=out, text_out=mine['text_output_tokens'] // 2)
        most = prices.picture_cost(self.model, text_in=token_bound(words), image_in=2 * image_in, image_out=2 * out, text_out=2 * mine['text_output_tokens'])
        n = int(body.get('n') or 1)
        return most * n, likely * n

    def estimates(self) -> tuple[float, float]:
        """(upper bound, input-size estimate) in dollars."""
        size = len(self.raw)
        if expected := self.picture_expected():
            return expected
        if self.path == '/search' and self.provider in ('perplexity', 'tavily'):
            # Published per-request PAYG ceilings, checked 2026-10-29 (docs/WEB-SEARCH.md): prices.json meter_defaults.
            _credits, cost = prices.search_request(self.provider, self.body.get('search_depth'))
            return cost, cost
        if self.provider in ('anthropic', 'openai', 'google', 'perplexity'):
            from services.brain.spend import cache_lifetime
            cache = cache_lifetime(self.body)       # the one reading of a cache mark, the work gate's too
            bound = token_bound(self.raw)
            upper_in, upper_out = prices.upper_rates(self.provider, self.model, bound, cache)
            guess = token_guess(self.raw)
            rates = prices.model_rates(self.model, guess) or prices.unpriced_rates()
            upper = bound * upper_in + self.output_limit() * upper_out + self.tool_allowance()
            if '/v1/images' in self.path:           # a picture model nobody priced
                upper += float(prices.provider('openai')['image_estimate_usd']) * int(self.body.get('n') or 1)
            return upper, guess * rates['input'] / 1e6
        audio = prices.defaults()['audio']          # 32 kbit/s as the slowest audio
        if self.provider == 'deepgram':
            if '/v1/speak' in self.path:
                cost, _ = prices.characters_cost('deepgram', self.model, len(str(self.body.get('text') or '')))
                return cost, cost
            seconds = (max(audio['least_seconds'], size / audio['bytes_per_second']) if size
                       else audio['unknown_seconds'])
            cost, _ = prices.audio_cost('deepgram', self.model, seconds=seconds)
            return cost, cost
        if self.provider == 'elevenlabs':
            if 'text-to-speech' in self.path:
                cost, _ = prices.characters_cost('elevenlabs', self.model, len(str(self.body.get('text') or '')))
                return cost, cost
            seconds = max(audio['least_seconds'], size / audio['bytes_per_second'])
            cost, _ = prices.audio_cost('elevenlabs', self.model, seconds=seconds)
            return cost, cost
        if self.provider == 'fal':
            seconds = float(self.body.get('duration') or prices.defaults()['video']['seconds'])
            cost, _ = prices.video_cost(self.model, seconds, bool(self.body.get('generate_audio')))
            return cost, cost
        return float(prices.defaults()['other_call_usd']), 0.0

    # ---------------------------------------------------------------- what came back
    def take(self, obj):
        """Usage numbers from one answer object or stream event, in one vocabulary."""
        if not isinstance(obj, dict):
            return
        p, u = self.provider, None
        if self.path == '/search' and p in ('perplexity', 'tavily'):
            self.finished = True
            self.usage = {'searches': 1}
            self.request_ref = str(obj.get('request_id') or obj.get('id') or '')
            return
        if p == 'anthropic':
            kind = obj.get('type')
            if kind == 'message_start':
                u = (obj.get('message') or {}).get('usage')
                self.request_ref = (obj.get('message') or {}).get('id') or self.request_ref
            elif kind == 'message_delta':
                u = obj.get('usage')
                self.billed = 'output_tokens' in (u or {})
            elif kind == 'message_stop':
                self.finished = True
            elif kind == 'content_block_delta':
                delta = obj.get('delta') or {}
                piece = delta.get('text') or delta.get('thinking') or delta.get('partial_json') or ''
                self.billable.add(piece)
                self.text_chars += len(piece)
            elif 'usage' in obj:
                u, self.finished = obj.get('usage'), True
                self.request_ref = obj.get('id') or self.request_ref
            if u:
                for k, v in u.items():
                    if isinstance(v, (int, float)) and v is not None:
                        self.usage[k] = v
                    elif isinstance(v, dict):
                        self.usage.setdefault(k, {}).update(v)
        elif p in ('openai', 'perplexity'):
            if obj.get('type') in ('response.completed', 'response.incomplete'):
                obj, self.finished = obj.get('response') or {}, True
            if obj.get('type', '').endswith('.delta'):
                self.text_chars += len(str(obj.get('delta') or ''))
                self.billable.add(obj.get('delta'))
            if isinstance(obj.get('usage'), dict) and obj['usage']:
                self.usage = dict(obj['usage'])
                self.finished = True
                self.request_ref = obj.get('id') or self.request_ref
                self.web_calls = sum(1 for item in obj.get('output') or [] if (item or {}).get('type') == 'web_search_call')
        elif p == 'google':
            if self.path.endswith('/interactions') and isinstance(obj.get('usage'), dict):
                usage = obj['usage']
                self.usage = {'promptTokenCount': usage.get('total_input_tokens'),
                              'candidatesTokenCount': usage.get('total_output_tokens'),
                              'thoughtsTokenCount': usage.get('total_thought_tokens', 0),
                              'cachedContentTokenCount': usage.get('total_cached_tokens', 0)}
                if prices.picture_rates(self.model):
                    self.usage['by_kind'] = {side: {str(m.get('modality')): int(m.get('tokens') or 0) for m in usage.get(f'{side}_tokens_by_modality') or []
                                                    if isinstance(m, dict)} for side in ('input', 'output')}
                self.maps_queries = sum(int(row['count']) for row in usage.get('grounding_tool_count') or []
                                        if row.get('type') == 'google_maps')
                self.finished = True
                self.request_ref = obj.get('id') or ''
            if isinstance(obj.get('usageMetadata'), dict):
                self.usage.update(obj['usageMetadata'])
                self.request_ref = obj.get('responseId') or self.request_ref
            cands = obj.get('candidates') or []
            for part in ((cands[0].get('content') or {}).get('parts') or []) if cands else []:
                if not (part.get('thought') and self.usage.get('thoughtsTokenCount')):
                    self.billable.add(part.get('text'))
                if part.get('functionCall'):
                    self.billable.add(json.dumps(part['functionCall'], ensure_ascii=False))
            if cands and cands[0].get('finishReason'):
                self.finished = True
        elif p == 'deepgram':
            meta = obj.get('metadata') or {}
            if meta.get('duration') is not None:
                self.usage = {'seconds': float(meta['duration'])}
                self.request_ref = meta.get('request_id') or ''
                self.finished = True
        elif p == 'elevenlabs':
            self.finished = True
        elif p == 'fal':
            self.request_ref = obj.get('request_id') or ''
            self.finished = True

    def feed(self, chunk: bytes):
        """Bytes of a streamed answer as they pass to the caller (decoded copy, server-sent events)."""
        try:
            data = self._decoder.decode(chunk) if self._decoder is not None else chunk
            self._buffer += data.decode('utf-8', 'replace')
            while '\n' in self._buffer:
                line, self._buffer = self._buffer.split('\n', 1)
                line = line.strip()
                if line.startswith('data:'):
                    line = line[5:].strip()
                if line.startswith(('{', '[')):
                    try:
                        obj = json.loads(line.rstrip(','))
                    except ValueError:
                        continue
                    for item in (obj if isinstance(obj, list) else [obj]):
                        self.take(item)
        except Exception:
            pass

    def cost(self) -> tuple[float, str, dict, str]:
        """(dollars, basis, units, reason) from what came back."""
        p, u = self.provider, self.usage
        if prices.picture_rates(self.model):
            return self.picture_cost() if u else self.fallback('no usage numbers in the answer')
        if self.model_call():
            return self.model_cost()
        if self.path == '/search' and p in ('perplexity', 'tavily'):
            cost, _ = self.estimates()
            return cost, 'estimated', {'searches': 1}, 'published PAYG ceiling; plan discounts not known'
        if p == 'anthropic' and u:
            cache_read = int(u.get('cache_read_input_tokens') or 0)
            cache_write = int(u.get('cache_creation_input_tokens') or 0)
            long_writes = int((u.get('cache_creation') or {}).get('ephemeral_1h_input_tokens') or 0)
            total_in = int(u.get('input_tokens') or 0) + cache_read + cache_write
            out = int(u.get('output_tokens') or 0)
            searches = int((u.get('server_tool_use') or {}).get('web_search_requests') or 0)
            units = {'input_tokens': total_in, 'output_tokens': out, 'cache_read_tokens': cache_read,
                     'cache_write_tokens': cache_write, 'web_searches': searches}
            if 'input_tokens' not in u:
                return self.fallback('no input numbers in the answer')
            return self._tokens(total_in, out, cache_read, cache_write, long_writes, units,
                                prices.tool_cost('anthropic:web_search', searches))
        if p in ('openai', 'perplexity') and u:
            total_in = int(u.get('input_tokens') or u.get('prompt_tokens') or 0)
            out = int(u.get('output_tokens') or u.get('completion_tokens') or 0)
            cached = int((u.get('input_tokens_details') or u.get('prompt_tokens_details') or {}).get('cached_tokens') or 0)
            units = {'input_tokens': total_in, 'output_tokens': out, 'cache_read_tokens': cached}
            if p == 'perplexity':
                reported = (u.get('cost') or {}).get('total_cost') if isinstance(u.get('cost'), dict) else None
                if reported is not None:
                    return float(reported), 'measured', units, 'the cost the answer reported'
                return prices.fallback_token_cost(total_in, out), 'estimated', units, 'no cost in the answer; fallback rate'
            searches = int(getattr(self, 'web_calls', 0) or 0)
            units['web_searches'] = searches
            if '/v1/embeddings' in self.path:
                rate = (prices.provider('openai').get('embeddings_per_million') or {}).get(self.model)
                if rate is not None:
                    return total_in * rate / 1e6, 'measured', units, ''
            return self._tokens(total_in, out, cached, 0, 0, units, prices.tool_cost('openai:web_search', searches))
        if p == 'google' and u:
            total_in = int(u.get('promptTokenCount') or 0)
            out = int(u.get('candidatesTokenCount') or 0) + int(u.get('thoughtsTokenCount') or 0)
            cached = int(u.get('cachedContentTokenCount') or 0)
            units = {'input_tokens': total_in, 'output_tokens': out, 'cache_read_tokens': cached}
            if 'embed' in self.path.lower():
                rate = (prices.provider('google').get('embeddings_per_million') or {}).get(self.model, 0.2)
                return total_in * rate / 1e6, 'measured', units, ''
            return self._tokens(total_in, out, cached, 0, 0, units, 0.0, finished=self.finished)
        if p == 'deepgram':
            if '/v1/speak' in self.path:
                chars = len(str(self.body.get('text') or ''))
                cost, exact = prices.characters_cost('deepgram', self.model, chars)
                return cost, 'measured' if exact else 'estimated', {'characters': chars}, ''
            if u.get('seconds') is not None:
                cost, exact = prices.audio_cost('deepgram', self.model, seconds=u['seconds'])
                return cost, 'measured' if exact else 'estimated', {'seconds': u['seconds']}, \
                    '' if exact else 'the page lists this model only per hour'
            return self.fallback('no duration in the answer')
        if p == 'elevenlabs' and 'text-to-speech' in self.path:
            chars = len(str(self.body.get('text') or ''))
            cost, exact = prices.characters_cost('elevenlabs', self.model, chars)
            return cost, 'measured' if exact else 'estimated', {'characters': chars}, ''
        if p == 'fal':
            seconds = float(self.body.get('duration') or 10)
            cost, exact = prices.video_cost(self.model, seconds, bool(self.body.get('generate_audio')))
            return cost, 'estimated', {'video_seconds': seconds}, 'video is billed when it is made; charged as requested'
        return self.fallback('no usage numbers in the answer')

    def _tokens(self, total_in, out, cache_read, cache_write, long_writes, units, tools, finished=True):
        cost = prices.token_cost(self.model, input_tokens=total_in, output_tokens=out, cache_read=cache_read,
                                 cache_write=cache_write, cache_write_long=long_writes)
        if cost is None:
            return prices.fallback_token_cost(total_in, out) + tools, 'estimated', units, 'model not in the price table'
        complete = finished and (self.finished or not self.stream)
        return cost + tools, 'measured' if complete else 'estimated', units, '' if complete else 'stream ended early'

    def picture_cost(self) -> tuple[float, str, dict, str]:
        """A made picture at the numbers the company reported."""
        u = self.usage
        if self.provider == 'google':
            image_in, image_out = (u['by_kind'][side].get('image', 0) for side in ('input', 'output'))
            total_in = int(u.get('promptTokenCount') or 0)
            text_out = int(u.get('candidatesTokenCount') or 0) - image_out + int(u.get('thoughtsTokenCount') or 0)
        else:
            into, out = (u.get(f'{side}_tokens_details') or {} for side in ('input', 'output'))
            total_in, image_in = int(u.get('input_tokens') or 0), int(into.get('image_tokens') or 0)
            text_out = int(out.get('text_tokens') or 0)
            image_out = int(u.get('output_tokens') or 0) - text_out
        cost = prices.picture_cost(self.model, text_in=total_in - image_in, image_in=image_in, text_out=text_out, image_out=image_out)
        return cost, 'measured', {'input_tokens': total_in, 'output_tokens': text_out + image_out, 'picture_tokens': image_out, 'pictures': 1}, ''

    def model_call(self):
        return (self.provider in ('anthropic', 'openai', 'google') and 'embed' not in self.path.lower()
                and '/v1/images' not in self.path and prices.model_rates(self.model) is not None)

    def model_cost(self):
        from services.usage.ended import Progress, ended_cost
        progress = Progress(self.model, sent=True, body=self.body, billable=self.billable)
        progress.observe(self)
        cost, basis, units = ended_cost(self.model, self.estimates()[0] if not self.body else 0, progress=progress,
                                        output_limit=self.output_limit())
        if self.provider in ('anthropic', 'openai'):
            searches = (self.usage.get('server_tool_use') or {}).get('web_search_requests')
            units['web_searches'] = int(searches or getattr(self, 'web_calls', 0))
            cost += prices.tool_cost(self.provider + ':web_search', units['web_searches'])
        if hasattr(self, 'maps_queries'):
            units['maps_searches'] = self.maps_queries
            cost += prices.tool_cost('google:search_grounding', self.maps_queries)
        return cost, basis, units, '' if basis == 'measured' else 'incomplete usage'

    def fallback(self, reason: str) -> tuple[float, str, dict, str]:
        """No usage numbers: charged from the input size (and any text seen), because it may be billed. A picture that was
        stopped or never came is charged as if it had: the company had begun to make it."""
        _, input_estimate = self.estimates()
        out_cost = 0.0
        if self.text_chars and self.provider in ('anthropic', 'openai', 'google'):
            _, out_rate = prices.upper_rates(self.provider, self.model)
            out_cost = (self.text_chars / 4) * out_rate
        return input_estimate + out_cost, 'estimated', {'input_bytes': len(self.raw), 'text_chars': self.text_chars}, reason


# ------------------------------------------------------------------ reserve and settle

def _mark_job_paused(summary: dict):
    try:
        from services.background.context import current_job
        job = current_job()
        if job is not None:
            job['_spending_cap'] = summary
    except Exception:
        pass


def _reserve(call: Call):
    upper, input_estimate = call.estimates()
    try:
        # no row, no call; an unreachable ledger refuses the call, nothing is sent
        call.entry = ledger.reserve(provider=call.provider, model=call.model, estimate=upper,
                                    input_estimate=min(upper, input_estimate), entry_id=None, tags=None)
        if call.entry is None:
            from services.security_errors import UsageUnavailable
            raise UsageUnavailable()
    except ledger.SpendingCapReached as exc:
        _mark_job_paused(exc.summary)
        raise
    except Exception:
        from services.security_errors import UsageUnavailable
        raise UsageUnavailable() from None


def _settle(call: Call, *, cost: float, basis: str, units: dict, reason: str):
    correction = call.settled and call.estimated and basis == 'measured'
    if call.settled and not correction:
        return
    call.settled = True
    call.estimated = basis == 'estimated'
    if (spent := _counted.get()) is not None:
        spent[id(call)] = float(cost)
    if call.entry is None:
        return
    kw = dict(cost=cost, basis=basis, units={**units, 'seconds_open': round(time.monotonic() - call.started, 2)},
              receipt={'usage': call.usage} if call.usage else {}, request_ref=call.request_ref, reason=reason)
    try:
        ledger.settle(call.entry, **kw)
    except Exception as exc:  # noqa: BLE001 - the reservation expires and is settled as estimated
        logger.warning('usage settlement failed (%s); the reservation will expire as estimated', type(exc).__name__)


def _settle_answer(call: Call, status: int):
    if status >= 400:
        return _settle(call, cost=0.0, basis='measured', units={'status': status}, reason=f'provider answered {status}')
    cost, basis, units, reason = call.cost()
    _settle(call, cost=cost, basis=basis, units=units, reason=reason)


def _settle_failure(call: Call, exc: BaseException):
    if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout)) and not isinstance(exc, httpx.RemoteProtocolError):
        return _settle(call, cost=0.0, basis='measured', units={}, reason=f'never reached the provider ({type(exc).__name__})')
    if call.model_call():
        cost, basis, units, reason = call.model_cost()
        return _settle(call, cost=cost, basis=basis, units=units, reason=f'{type(exc).__name__} {reason}'.strip())
    cost, _, units, _ = call.fallback('')
    _settle(call, cost=cost, basis='estimated', units=units,
            reason=f'no answer ({type(exc).__name__}); charged from the input size, it may still be billed')


def _end_unsent(call: Call):
    """The call was never sent (its reserve failed, was refused or a cancel came first): a row already written is settled
    at nothing."""
    if call.settled:
        return
    call.settled = True
    if call.entry is not None:
        try:
            ledger.settle(call.entry, cost=0.0, basis='measured', units={}, reason='never sent')
        except Exception as exc:  # noqa: BLE001 - the reservation expires
            logger.warning('usage release failed (%s)', type(exc).__name__)


def _decoder_for(response: httpx.Response):
    try:
        return response._get_content_decoder()
    except Exception:
        return None


# ------------------------------------------------------------------ the streams that pass through

class _AsyncMeteredStream(httpx.AsyncByteStream):
    def __init__(self, inner, call: Call, status: int):
        self.inner, self.call, self.status = inner, call, status

    async def __aiter__(self):
        async for chunk in self.inner:
            self.call.feed(chunk)
            yield chunk

    async def aclose(self):
        from services.brain.paid_call import landed
        try:
            await self.inner.aclose()
        finally:
            if not self.call.settled or (self.call.estimated and self.call.finished):
                if self.status >= 400:
                    await landed(asyncio.to_thread(_settle_answer, self.call, self.status), end=True)
                elif not self.call.usage:
                    # Preserve any usage already seen, even when the caller closed early.
                    await landed(asyncio.to_thread(_settle_failure, self.call, TimeoutError('stream closed early')),
                                 end=True)
                else:
                    await landed(asyncio.to_thread(_settle_answer, self.call, self.status), end=True)


class _SyncMeteredStream(httpx.SyncByteStream):
    def __init__(self, inner, call: Call, status: int):
        self.inner, self.call, self.status = inner, call, status

    def __iter__(self):
        for chunk in self.inner:
            self.call.feed(chunk)
            yield chunk

    def close(self):
        try:
            self.inner.close()
        finally:
            if not self.call.settled or (self.call.estimated and self.call.finished):
                if self.status >= 400 or self.call.usage:
                    _settle_answer(self.call, self.status)
                else:
                    _settle_failure(self.call, TimeoutError('stream closed without usage'))


def _parse_whole(call: Call, response: httpx.Response, raw: bytes):
    try:
        decoded = httpx.Response(response.status_code, headers=response.headers, content=raw).content
        text = decoded.decode('utf-8', 'replace').strip()
        if text.startswith(('{', '[')):
            obj = json.loads(text)
            for item in (obj if isinstance(obj, list) else [obj]):
                call.take(item)
        elif 'data:' in text:
            call.feed(decoded + b'\n')
        else:
            call.finished = True           # audio and other binary answers
    except Exception:
        pass


def _is_stream(call: Call, response: httpx.Response) -> bool:
    return call.stream or 'text/event-stream' in response.headers.get('content-type', '')


_original_async = httpx.AsyncHTTPTransport.handle_async_request
_original_sync = httpx.HTTPTransport.handle_request
_caller_meters: ContextVar[bool] = ContextVar('kalmex_caller_meters', default=False)
_counted: ContextVar[dict | None] = ContextVar('kalmex_counted', default=None)


@contextmanager
def counted():
    """{call: what it cost} of the paid calls settled inside, for a screen that shows what one step cost."""
    token = _counted.set(spent := {})
    try:
        yield spent
    finally:
        _counted.reset(token)


def counted_so_far() -> float:
    """What the paid calls settled inside the `counted` that runs now have cost until this moment."""
    return sum((_counted.get() or {}).values())


@contextmanager
def caller_meters():
    """The calls made inside are metered by their caller (one ledger row each, reserved before the call)."""
    token = _caller_meters.set(True)
    try:
        yield
    finally:
        _caller_meters.reset(token)


async def _metered_async(self, request: httpx.Request) -> httpx.Response:
    provider = provider_of(request)
    if provider is None or _caller_meters.get():
        return await _original_async(self, request)
    from services.brain.paid_call import landed
    call = Call(provider, request)
    # a cancel or a time limit waits for a write in flight (to landed's own limit), then the call is ended (CONTRACT
    # 18.13 item 2); an end step past its limit is logged, never raised over an answer in hand
    try:
        await landed(asyncio.to_thread(_reserve, call))
    except BaseException:
        await landed(asyncio.to_thread(_end_unsent, call), end=True)
        raise
    try:
        response = await _original_async(self, request)
    except BaseException as exc:
        await landed(asyncio.to_thread(_settle_failure, call, exc), end=True)
        raise
    call._decoder = _decoder_for(response)
    if _is_stream(call, response) and response.status_code < 400:
        return httpx.Response(response.status_code, headers=response.headers, request=request,
                              extensions=response.extensions,
                              stream=_AsyncMeteredStream(response.stream, call, response.status_code))
    try:
        raw = b''.join([chunk async for chunk in response.stream])
    except BaseException as exc:
        try:
            await response.aclose()
        finally:
            await landed(asyncio.to_thread(_settle_failure, call, exc), end=True)
        raise
    if response.status_code < 400:
        _parse_whole(call, response, raw)
    try:
        await response.aclose()
    finally:
        # the answer is in hand: settled from it, also when a cancel arrives now
        await landed(asyncio.to_thread(_settle_answer, call, response.status_code), end=True)
    return httpx.Response(response.status_code, headers=response.headers, request=request,
                          extensions=response.extensions, stream=httpx.ByteStream(raw))


def _metered_sync(self, request: httpx.Request) -> httpx.Response:
    provider = provider_of(request)
    if provider is None:
        return _original_sync(self, request)
    call = Call(provider, request)
    try:
        _reserve(call)
    except BaseException:
        _end_unsent(call)
        raise
    try:
        response = _original_sync(self, request)
    except BaseException as exc:
        _settle_failure(call, exc)
        raise
    call._decoder = _decoder_for(response)
    if _is_stream(call, response) and response.status_code < 400:
        return httpx.Response(response.status_code, headers=response.headers, request=request,
                              extensions=response.extensions,
                              stream=_SyncMeteredStream(response.stream, call, response.status_code))
    try:
        raw = b''.join(response.stream)
    except BaseException as exc:
        response.close()
        _settle_failure(call, exc)
        raise
    response.close()
    if response.status_code < 400:
        _parse_whole(call, response, raw)
    _settle_answer(call, response.status_code)
    return httpx.Response(response.status_code, headers=response.headers, request=request,
                          extensions=response.extensions, stream=httpx.ByteStream(raw))


def install():
    """Meter every paid provider call of this process (idempotent). KALMEX_USAGE_METER=0 turns it off."""
    if _installed['done'] or os.getenv('KALMEX_USAGE_METER', '1') == '0':
        return
    httpx.AsyncHTTPTransport.handle_async_request = _metered_async
    httpx.HTTPTransport.handle_request = _metered_sync
    _installed['done'] = True


def installed() -> bool:
    return _installed['done']
