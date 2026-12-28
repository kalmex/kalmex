"""One picture from a company's picture API: OpenAI's Image API and Google's Interactions API.

    got = await pictures.make('openai', key, 'gpt-image-2.6-flare', 'A floor plan ...', 'wide', user=person)
    got.data, got.mime, got.width, got.height, got.model

Docs (read 2026-12-26): developers.openai.com/api/docs/guides/image-generation and the reference of images/generations and
images/edits; aistudio.google.com/docs/image-generation, api-errors and the reference of interactions. Models, sizes and
their order: pictures.json; prices: services/usage/prices.json.

The call is held, measured and booked by the meter (services/usage/meter.py), as every call to a paid company. It is sent
once: a picture that was cut off may still be billed, so nothing here asks twice. What fails is one of the named errors of
errors.py: RefusalError when the company will not draw it (`category`: its own coarse word), InvalidResponseError when what
came is no picture.
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import io
import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import httpx

from services.ai.client import _detached, _transport_error, adapter_for
from services.ai.errors import InvalidResponseError, ProviderError, RefusalError
from services.ai.wire import parse_json, user_hash

PATH = Path(__file__).with_name('pictures.json')
COMPANIES = ('openai', 'google')
SHAPES = ('square', 'wide', 'tall')
SECONDS = 170.0             # OpenAI: up to two minutes for a hard one
FORMATS = {'PNG': 'image/png', 'JPEG': 'image/jpeg', 'WEBP': 'image/webp'}
MOST_PIXELS = 40_000_000
# Google's words for a request it will not draw (api-errors, "Generation blocked codes")
BLOCKED = {'safety', 'recitation', 'language', 'prohibited_content', 'spii', 'blocklist', 'image_safety', 'image_prohibited_content',
           'image_recitation', 'image_other', 'content_blocked'}


@dataclass(frozen=True)
class Picture:
    data: bytes
    mime: str
    width: int
    height: int
    model: str
    provider: str


@dataclass(frozen=True)
class _Asked:
    """What the shared time-limit and connection errors read of a request."""
    timeout: float


@lru_cache(maxsize=1)
def table() -> dict:
    return json.loads(PATH.read_text(encoding='utf-8'))


def models(provider: str, change: bool = False) -> list[str]:
    from services.usage import prices
    return [m for m in table()[provider]['change' if change else 'new'] if prices.picture_rates(m)]


def size(provider: str, shape: str) -> tuple[int, int]:
    _, width, height = table()[provider]['sizes'][shape]
    return width, height


def shape_of(width: int, height: int) -> str:
    """The shape a picture of this size is nearest to."""
    ratio = width / height
    return 'wide' if ratio > 1.22 else 'tall' if ratio < 0.82 else 'square'


def _openai(base: str, key: str, model: str, prompt: str, shape: str, sources, user: str, clear: bool) -> tuple[str, dict, dict]:
    mine = table()['openai']
    body = {'model': model, 'prompt': prompt, 'size': mine['sizes'][shape][0], 'quality': mine['quality'], 'n': 1,
            'background': 'transparent' if clear else 'opaque',       # left to the company, a logo comes without a ground
            **({'safety_identifier': user_hash(user)} if user else {})}
    if sources:                 # `store` false: the company keeps no picture of a person's for a later change
        body.update(store=False, images=[{'image_url': f'data:{mime};base64,{base64.b64encode(data).decode()}'} for data, mime in sources])
    return f"{base}/v1/images/{'edits' if sources else 'generations'}", {'authorization': 'Bearer ' + key}, body


def _google(base: str, key: str, model: str, prompt: str, shape: str, sources, user: str, clear: bool) -> tuple[str, dict, dict]:
    mine = table()['google']
    body = {'model': model, 'store': False,
            'input': [{'type': 'text', 'text': prompt},
                      *({'type': 'image', 'mime_type': mime, 'data': base64.b64encode(data).decode()} for data, mime in sources)],
            'response_format': {'type': 'image', 'mime_type': 'image/png', 'aspect_ratio': mine['sizes'][shape][0],
                                'image_size': mine['quality'], **({'background': 'transparent'} if clear else {})}}
    return f'{base}/v1beta/interactions', {'x-goog-api-key': key, 'api-revision': '2026-05-20'}, body


def _error(adapter, status: int, headers, body) -> ProviderError:
    err = body.get('error') if isinstance(body, dict) and isinstance(body.get('error'), dict) else {}
    code = str(err.get('code') or '')
    if code == 'moderation_blocked' or code in BLOCKED:
        said = (err.get('moderation_details') or {}).get('categories') or []
        return adapter.error(RefusalError, 'the company will not draw this', status=status, code=code,
                             provider_message=str(err.get('message') or ''), category=', '.join(map(str, said)))
    if adapter.provider == 'google' and err:                # this API names its errors in `code`, where the older one has `status`
        body = {'error': {**err, 'status': code.upper()}}
    return adapter.classify(status, headers, body)


def _drawn(adapter, data) -> str:
    """The picture in an answer, still in base64."""
    if not isinstance(data, dict):
        raise adapter.error(InvalidResponseError, 'the answer was not a JSON object')
    if adapter.provider == 'openai':
        found = [str(x['b64_json']) for x in data.get('data') or [] if isinstance(x, dict) and x.get('b64_json')]
    else:
        for err in data.get('errors') or ():
            raise _error(adapter, 500, {}, {'error': err})
        found = [str(part['data']) for step in data.get('steps') or [] if isinstance(step, dict) and step.get('type') == 'model_output'
                 for part in step.get('content') or [] if isinstance(part, dict) and part.get('type') == 'image' and part.get('data')]
    if not found:
        raise adapter.error(InvalidResponseError, 'the answer held no picture', code=str(data.get('status') or 'no_image'))
    return found[-1]


def opened(data: bytes) -> tuple[str, int, int]:
    """(type, width, height) of a whole picture, read from its bytes. Raises ValueError for anything else."""
    from PIL import Image
    try:
        with Image.open(io.BytesIO(data)) as probe:
            kind, (width, height) = probe.format, probe.size
            if kind not in FORMATS or width * height > MOST_PIXELS:
                raise ValueError('type')
            probe.load()                                    # a picture that ends in the middle fails here
    except Exception as exc:  # noqa: BLE001 - whatever is wrong with it, it is no picture to keep
        raise ValueError(type(exc).__name__) from None
    return FORMATS[kind], width, height


def _read(adapter, raw: bytes, model: str) -> Picture:
    text = _drawn(adapter, parse_json(raw))
    try:
        data = base64.b64decode(text, validate=True)
        mime, width, height = opened(data)
    except (binascii.Error, ValueError):
        raise adapter.error(InvalidResponseError, 'what came is no whole picture', code='broken_picture') from None
    return Picture(data, mime, width, height, model, adapter.provider)


async def make(provider: str, key: str, model: str, prompt: str, shape: str, *, sources=(), user: str = '', clear: bool = False,
               http: httpx.AsyncClient | None = None, base_url: str | None = None, seconds: float = SECONDS) -> Picture:
    """`sources`: [(bytes, type)] of the pictures it starts from; `clear`: without a background. The file is the company's own,
    untouched."""
    from services import source_validation
    adapter = adapter_for(provider, key=key, base_url=base_url)
    build = {'openai': _openai, 'google': _google}[provider]
    url, headers, body = build(adapter.base_url, key, model, prompt, shape, tuple(sources), user, clear)
    if http is None:
        from services.provider_http import get
        http = get()
    try:
        try:
            async with asyncio.timeout(seconds):
                response = await http.post(url, headers=headers, json=body, timeout=httpx.Timeout(seconds, connect=5.0))
        except (TimeoutError, httpx.TransportError) as exc:
            raise _transport_error(adapter, exc, _Asked(seconds)) from None
        if response.status_code >= 400:
            raise _error(adapter, response.status_code, response.headers, parse_json(response.content[:64_000]))
        # opened on the threads that open pictures, so a large one holds nobody's answer up
        return await source_validation.in_turn(lambda raw: _read(adapter, raw, model), response.content)
    except ProviderError as caught:
        caught.model = model
        error = caught
    raise _detached(error)
