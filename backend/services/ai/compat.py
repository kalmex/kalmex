"""Any OpenAI-compatible endpoint: open models hosted in the EU (Mistral, Scaleway, OVHcloud,
Nebius) and models on the business's own machine (Ollama, vLLM). POST {base_url}/chat/completions, not
streamed, text and structured output; tools are not sent (the cards of this type do not offer them until
the test set shows they work). The answer is a services.ai Response, so the router treats it like any
hosted answer. Logs carry the card, the HTTP status and token counts only.
"""
from __future__ import annotations

import json
import logging
import time
import weakref

import httpx

from services.ai.errors import (AuthenticationError, BadRequestError, InvalidResponseError, NetworkError,
                                ProviderTimeoutError, RateLimitError, ServerError)
from services.ai.sealed import open_text
from services.ai.types import Image, Message, Request, Response, Text, Usage
from services.provider_http import tls

logger = logging.getLogger('kalmex.ai.compat')
DEFAULT_TIMEOUT = 120.0


_clients = weakref.WeakKeyDictionary()


def _client() -> httpx.AsyncClient:
    """One client per event loop for every compatible endpoint: no redirects, no proxy from the environment."""
    import asyncio
    loop = asyncio.get_running_loop()
    client = _clients.get(loop)
    if client is None or client.is_closed:
        client = _clients[loop] = httpx.AsyncClient(verify=tls(), follow_redirects=False, trust_env=False, timeout=DEFAULT_TIMEOUT)
    return client


def body(card, request: Request) -> dict:
    messages = []
    system = request.system if isinstance(request.system, str) else ''.join(t.text for t in request.system)
    if system:
        messages.append({'role': 'system', 'content': system})
    for m in request.messages:
        parts = []
        for p in m.parts:
            if isinstance(p, Text):
                parts.append({'type': 'text', 'text': open_text(p.text)})
            elif isinstance(p, Image):
                parts.append({'type': 'image_url', 'image_url': {'url': f'data:{p.media_type};base64,{p.data}'}})
        if all(x['type'] == 'text' for x in parts):
            messages.append({'role': m.role, 'content': ''.join(x['text'] for x in parts)})
        else:
            messages.append({'role': m.role, 'content': parts})
    out = {'model': card.model, 'messages': messages, 'max_tokens': int(request.max_output_tokens), 'stream': False}
    if request.json_output is not None:
        out['response_format'] = {'type': 'json_object'}
    return out


def cost(card, usage: Usage) -> float:
    p = card.prices
    return (usage.input_tokens * p.get('input', 0) + usage.output_tokens * p.get('output', 0)) / 1e6


async def complete(card, request: Request, key: str = '', *, http: httpx.AsyncClient | None = None,
                   resolver=None) -> Response:
    """One call. The card's address is checked again first (services/urlguard.py) and the call goes
    to the address that was checked, never resolved again; redirects are refused. A model on the business's own
    machine (region local) is one usage ledger row too, provider 'local' at 0 USD, written before the call: when
    it cannot be written nothing is sent (S118 LOCAL-MODEL-BASIC, services/ai/local_models.py); a model its
    runtime marks as cloud is refused."""
    if card.region != 'local':
        return await _complete(card, request, key, http=http, resolver=resolver)
    from services.ai import local_models
    from services.tenancy import current_workspace_id
    where = {'provider': card.provider, 'model': card.model}
    if local_models.is_cloud(card.model):
        raise BadRequestError('a cloud model is not a model on your own machine', code='cloud', **where)
    started = time.monotonic()
    async with local_models.ledger_row(card.model, workspace_id=current_workspace_id() or '') as row:
        response = await _complete(card, request, key, http=http, resolver=resolver)
        row.measured(response.usage, started)
    return response


async def _complete(card, request: Request, key: str = '', *, http: httpx.AsyncClient | None = None,
                    resolver=None) -> Response:
    from services import urlguard
    where = {'provider': card.provider, 'model': card.model}
    try:
        import asyncio                    # the name is resolved off the event loop
        target = await asyncio.to_thread(urlguard.resolve, card.base_url, local_card=card.region == 'local',
                                         resolver=resolver)
    except urlguard.UnsafeUrl as exc:
        raise BadRequestError(f'the endpoint address is refused ({exc.code})', code=exc.code, **where) from None
    url = target.connect_url() + '/chat/completions'
    headers = {'Content-Type': 'application/json', 'Host': target.host if target.port in (80, 443)
               else f'{target.host}:{target.port}'}
    if key:
        headers['Authorization'] = f'Bearer {key}'
    extensions = {'sni_hostname': target.host} if target.scheme == 'https' else {}
    started = time.monotonic()
    client = http or _client()
    try:
        r = await client.post(url, headers=headers, content=json.dumps(body(card, request)),
                              timeout=request.timeout or DEFAULT_TIMEOUT, extensions=extensions)
    except httpx.TimeoutException:
        raise ProviderTimeoutError('the endpoint did not answer in time', **where) from None
    except httpx.HTTPError:
        raise NetworkError('the endpoint could not be reached', **where) from None
    if 300 <= r.status_code < 400:
        raise BadRequestError('the endpoint answered with a redirect, which is never followed',
                              status=r.status_code, code='redirect', **where)
    if r.status_code in (401, 403):
        raise AuthenticationError('the endpoint refused the key', status=r.status_code, **where)
    if r.status_code == 429:
        raise RateLimitError('the endpoint is rate limited', status=429, **where)
    if r.status_code >= 500:
        raise ServerError('the endpoint failed', status=r.status_code, **where)
    if r.status_code >= 400:
        raise BadRequestError('the endpoint refused the request', status=r.status_code, **where)
    try:
        data = r.json()
        choice = data['choices'][0]
        text = choice['message'].get('content') or ''
    except (ValueError, KeyError, IndexError, TypeError):
        raise InvalidResponseError('the endpoint answered in an unknown shape', **where) from None
    u = data.get('usage') or {}
    usage = Usage(input_tokens=int(u.get('prompt_tokens') or 0), output_tokens=int(u.get('completion_tokens') or 0),
                  raw=u)
    parsed = None
    if request.json_output is not None:
        try:
            parsed = json.loads(text)
        except ValueError:
            parsed = None
    total = time.monotonic() - started
    logger.info('compatible endpoint answered: card=%s status=%s in=%d out=%d', card.id, r.status_code,
                usage.input_tokens, usage.output_tokens)
    finish = {'stop': 'stop', 'length': 'length'}.get(choice.get('finish_reason') or 'stop', 'stop')
    return Response(provider=card.provider, model=card.model, model_version=str(data.get('model') or card.model),
                    id=str(data.get('id') or ''), text=text, tool_calls=(), json=parsed, finish_reason=finish,
                    usage=usage, message=Message('assistant', (Text(text),)), raw_finish_reason=str(choice.get('finish_reason') or ''),
                    cost_usd=cost(card, usage), first_token_seconds=total, total_seconds=total)
