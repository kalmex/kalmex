"""One ended model call. Keep the upper bound for admission, use observed usage for spending."""
from __future__ import annotations

import dataclasses
import json
import math
import re

import httpx

from services.ai import catalog
from services.ai.types import Usage


def input_tokens(provider, body):
    """Estimate the entire prompt, including native history, tool results and schemas.

    Transport controls do not become prompt tokens. Keep unfamiliar fields in the estimate.
    Framing includes the role and the assistant prefix (recorded conformance streams).
    """
    from services.usage.meter import token_guess

    def count(value):
        return max(1, token_guess(json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode()))

    rest = dict(body)
    for key in ('model', 'stream', 'store', 'max_tokens', 'max_output_tokens', 'thinking', 'reasoning'):
        rest.pop(key, None)
    for key in ('generationConfig', 'output_config'):
        config = rest.get(key)
        if isinstance(config, dict):
            rest[key] = {k: v for k, v in config.items() if k not in ('thinkingConfig', 'maxOutputTokens', 'effort')}
            if not rest[key]:
                del rest[key]
    total = 0
    for key in ('messages', 'input', 'contents', 'system', 'systemInstruction'):
        items = rest.pop(key, [])
        for msg in items if isinstance(items, list) else [items]:
            total += {'anthropic': 11, 'openai': 9, 'google': 1}.get(provider, 5)
            if not isinstance(msg, dict):
                total += count(msg)
                continue
            extra = {k: v for k, v in msg.items() if k not in ('role', 'content', 'parts')}
            if extra:
                total += count(extra)
            for field in ('content', 'parts'):
                parts = msg.get(field, [])
                for part in parts if isinstance(parts, list) else [parts]:
                    if isinstance(part, dict) and set(part) <= {'type', 'text', 'cache_control'} and 'text' in part:
                        part = part['text']
                    total += count(part)
    return max(1, total + (count(rest) if rest else 0))


@dataclasses.dataclass
class Output:
    """Chunk-independent size counters. No second copy of text or thinking."""
    plain: int = 0
    wide: int = 0
    pieces: int = 0
    inside_word: bool = False

    def add(self, text):
        if not isinstance(text, str) or not text:
            return
        wide = sum(ord(ch) > 127 for ch in text)
        self.wide += wide
        self.plain += len(text) - wide
        self.pieces += len(re.findall(r'\w+|[^\w\s]', text))
        if self.inside_word and re.match(r'\w', text):
            self.pieces -= 1
        self.inside_word = bool(re.match(r'\w', text[-1]))

    def tokens(self):
        return max(self.pieces, math.ceil(self.plain / 4 + self.wide / 1.5))


@dataclasses.dataclass
class Progress:
    model: str
    sent: bool = False
    body: dict | None = dataclasses.field(default=None, repr=False)
    usage: dict = dataclasses.field(default_factory=dict, repr=False)
    billable: Output = dataclasses.field(default_factory=Output)
    finished: bool = False
    request_ref: str = ''
    answered: bool = False          # the provider's server began to answer; until then it gave no sign of life
    silent: float = 0.0             # seconds it then sent nothing before this call was given up: it may have written all that time

    def observe(self, state):
        # Keep only counts, never the adapter, its key, or the answer.
        self.usage = getattr(state, 'usage', {}) or {}
        self.finished = state.finished or getattr(state, 'billed', False)

    def watch(self, request):
        """The request as built, its bytes still readable (the meter and the price read them); it counts as sent once
        the connection takes the body, so a cancelled wait for a connection costs nothing."""
        content = request.content

        async def whole():          # a connection that takes the body in one piece
            self.sent = True
            return content
        request.stream, request.aread = _Taken(content, self), whole
        return request


class _Taken(httpx.ByteStream):
    def __init__(self, content, progress):
        super().__init__(content)
        self.progress = progress

    async def __aiter__(self):
        self.progress.sent = True
        async for chunk in super().__aiter__():
            yield chunk


def _valid(n):
    return isinstance(n, int) and not isinstance(n, bool) and 0 <= n <= 10_000_000


def _counts(provider, raw):
    from services.ai.client import ADAPTERS
    key = 'promptTokenCount' if provider == 'google' else 'input_tokens'
    output = 'candidatesTokenCount' if provider == 'google' else 'output_tokens'
    if not hasattr(raw, 'get'):
        return None, False
    if provider == 'openai' and 'input_tokens' not in raw and 'prompt_tokens' in raw:
        # Chat Completions reports the same counts under different field names.
        raw = {'input_tokens': raw.get('prompt_tokens'), 'output_tokens': raw.get('completion_tokens'),
               'input_tokens_details': {'cached_tokens': (raw.get('prompt_tokens_details') or {}).get('cached_tokens')},
               'output_tokens_details': raw.get('completion_tokens_details')}
    if not _valid(raw.get(key)):
        return None, False
    try:
        if output in raw and not _valid(raw[output]):
            raw = {**raw, output: None}
        usage = ADAPTERS[provider].usage(raw)
        if not all(_valid(getattr(usage, f.name)) for f in dataclasses.fields(Usage) if f.name != 'raw'):
            return None, False
        if usage.uncached_input_tokens < 0 or usage.cache_write_long_tokens > usage.cache_write_tokens:
            return None, False
        return usage, _valid(raw.get(output))
    except (ValueError, TypeError, AttributeError, OverflowError, KeyError):
        return None, False


def ended_cost(model, hold, *, progress=None, response=None, failure=None, output_limit=None):
    """Return dollars, basis and ledger units. Provider totals include reasoning already."""
    from services.ai.errors import ProviderError

    if model.startswith('local:') or (progress is not None and not progress.sent and response is None):
        return 0.0, 'measured', {}
    body = getattr(progress, 'body', None)
    final = getattr(progress, 'finished', False)
    raw = getattr(progress, 'usage', None) or {}
    reported = getattr(response, 'usage', None) or getattr(failure, 'usage', None)
    price = getattr(response, 'cost_usd', None)
    if not raw and not reported and isinstance(failure, ProviderError) and (
            (failure.status or 0) >= 400 or failure.code in ('ConnectError', 'ConnectTimeout', 'PoolTimeout')):
        return 0.0, 'measured', {}
    if not model:
        return hold, 'estimated', {}
    provider = catalog.model_info(model).provider
    if reported is not None:
        raw = getattr(reported, 'raw', None) or raw
    usage, complete = _counts(provider, raw)
    if reported is not None and not getattr(reported, 'raw', None) and reported.input_tokens:
        usage, complete = reported, True
    measured = complete and (final or reported is not None)
    if not measured:
        if usage is None:
            if not body:
                return hold, 'estimated', {}
            usage = Usage(input_tokens=input_tokens(provider, body))
        # Count received pieces together, independent of chunk boundaries. A small allowance
        # covers an in-flight fragment. Never add reasoning twice to a cumulative report.
        counter = getattr(progress, 'billable', None)
        seen = counter.tokens() if counter else 0
        if not seen and response is not None:
            seen = math.ceil(len(getattr(response, 'text', '') or '') / 4)
        # Allow for token boundaries and one fragment still on its way.
        if seen:
            seen += 1 + seen // 8
        if getattr(progress, 'answered', False):            # what it wrote unseen is charged too: as much as it writes in that time
            seen += int(progress.silent * catalog.tokens_per_second(model))
        if provider == 'google':
            seen += usage.reasoning_tokens
        out = max(usage.output_tokens, usage.reasoning_tokens, min(seen, output_limit or seen))
        usage = dataclasses.replace(usage, output_tokens=out)
    cost = price if measured and price is not None else catalog.cost(model, usage)
    if cost is None:
        return hold, 'estimated', {}
    units = {k: getattr(usage, k) for k in ('input_tokens', 'output_tokens', 'cache_read_tokens', 'cache_write_tokens')}
    return float(cost), 'measured' if measured else 'estimated', units
