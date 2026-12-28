"""Google Maps is a private display source. Only the outcome enters a tool envelope."""
from __future__ import annotations

import asyncio
import json
import re
import time
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

from services import vault
from services.ai import catalog
from services.provider_http import tls

WORDS = json.loads(Path(__file__).with_name('maps_en.json').read_text(encoding='utf-8'))
TABLE = 'kalmex_chat_maps'
KEEP = 180 * 86400  # shorter than any six calendar months, including a housekeeping interval


def available(workspace):
    from services.ai.router import KEY_NAMES
    try:
        return KEY_NAMES['google'] in vault.held_names(workspace)
    except Exception:
        return False


def endpoint():
    config = catalog.provider_config('google')
    return f"{config['base_url']}/{config['api_version']}/interactions"


def request(need, place):
    model = catalog.provider_config('google')['maps_model']
    return {'model': model, 'store': False, 'tools': [{'type': 'google_maps'}],
            'generation_config': {'thinking_level': 'low', 'max_output_tokens': 4096},
            'input': WORDS['prompt'] + '\n' + json.dumps({'need': need, 'place': place}, ensure_ascii=False)}


def _link(url):
    if not isinstance(url, str) or '\\' in url or any(c.isspace() for c in url):
        return False
    target = urlsplit(url)
    return target.scheme == 'https' and (target.netloc in ('maps.google.com', 'maps.app.goo.gl') or
                                         target.netloc == 'www.google.com' and target.path.startswith('/maps'))


def card(data, place):
    blocks = [block for step in data.get('steps', []) if step.get('type') == 'model_output'
              for block in step.get('content', []) if block.get('type') == 'text']
    links = [{'name': a.get('name') or a.get('url'), 'url': a.get('url')}
             for block in blocks for a in block.get('annotations', []) if a.get('type') == 'place_citation']
    links = list({link['url']: link for link in reversed(links)}.values())[::-1]   # one link a place
    # the links stand under the card: their bare addresses are no line of it
    text = re.sub(r'(?m)^[^\n]*https://\S+[^\n]*(?:\n|$)', '', ''.join(block['text'] for block in blocks)).strip()
    if not text or not links or not all(_link(link['url']) for link in links):
        return None
    town = place.split(',')[0].strip()
    # Google itself says for each place if it lies in the town it understood: a spelling or a script decides nothing
    outside = any(word.lower() == 'outside' for word in re.findall(WORDS['area'], text))
    text = re.sub(WORDS['area'] + r'\n?', '', text).strip()
    return {'text': text, 'links': links, 'outside': town if outside else None}


def _save(ctx, row):
    ctx.require_client().table(TABLE).insert(row).execute()


def _identity(ctx):
    return {'user_id': str(ctx.workspace_id), 'author_id': str(ctx.person_id),
            'conversation_id': str(ctx.conversation_id), 'request_id': str(ctx.turn_id)}


def _seal(ctx, token, data):
    return vault.seal_resume(ctx.workspace_id, 'request', str(ctx.turn_id), token, data)


def _open(ctx, token, data):
    return vault.open_resume(ctx.workspace_id, 'request', str(ctx.turn_id), token, data)


async def keep(ctx, content):
    identity = _identity(ctx)
    token = str(uuid4())
    marker = {**identity, 'id': token, 'expires': int(time.time()) + KEEP}
    row = {**identity, 'id': token, 'card': _seal(ctx, token, content)}
    await asyncio.to_thread(_save, ctx, row)
    ctx.map_proof = {'maps': _seal(ctx, 'maps', marker)}


def replay(ctx, proof):
    marker = _open(ctx, 'maps', proof['maps'])
    if not all(marker.get(k) == v for k, v in _identity(ctx).items()):
        return []
    remaining = marker['expires'] - time.time()
    if remaining <= 0:
        return [{'maps': {'expired': True}}]
    query = ctx.require_client().table(TABLE).select('card').eq('id', marker['id'])
    for key, value in _identity(ctx).items():
        query = query.eq(key, value)
    rows = query.execute().data
    if not rows:
        return []
    content = _open(ctx, marker['id'], rows[0]['card'])
    return [{'maps': {**content, 'seconds': int(remaining)}}]


def _given(value, words, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        return False
    return any(value.casefold() in msg.casefold() for msg in words if msg)


async def lookup(ctx, args):
    need, place = args.get('need'), args.get('place')
    words = ctx.map_words

    def outcome(status):
        return {'status': status, 'message': WORDS[status].format(place=place)}

    if args.get('location') != 'known':
        return outcome('clarify')
    if not (ctx.person_id and ctx.turn_id and ctx.conversation_id and ctx.private_search.request_is_person
            and not ctx.job_id and not ctx.background and _given(need, words, 180)
            and _given(place, words, 120)):
        return outcome('clarify')
    from services.ai.router import KEY_NAMES
    key = await asyncio.to_thread(vault.read, KEY_NAMES['google'], ctx.workspace_id)
    if not key:
        return outcome('key')
    async with httpx.AsyncClient(verify=tls(), timeout=25) as client:
        response = await client.post(endpoint(), json=request(need, place),
                                     headers={'x-goog-api-key': key, 'Api-Revision': '2026-05-20'})
    if response.status_code in (401, 403):
        return outcome('key')
    if response.status_code in (402, 429):
        return outcome('quota')
    if not response.is_success:
        return outcome('failed')
    data = response.json()
    if data.get('status', 'completed') != 'completed':
        return outcome('failed')
    content = card(data, place)
    if not content:
        return outcome('none')
    await keep(ctx, content)
    return outcome('shown')
