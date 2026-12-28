"""Owner-scoped model choice. Discovery never runs on the conversation path."""
import asyncio
import os
import time
from copy import deepcopy

from services.ai import catalog as ai_catalog

DEFAULT = {'model': 'claude-opus-5-5', 'effort': 'auto'}
LEVELS = ('low', 'medium', 'high', 'xhigh', 'max')
# S18.367: the contracts and prices are services/ai/models.json (read through services/ai/catalog), never typed here. A
# model of the file keeps its contract even when it is legacy, so a choice saved earlier still validates; a discovered
# model that is not in the file is shown as "not yet verified" and cannot be chosen.
MODELS = {m: (e['provider'], tuple(e.get('efforts') or ()), e['prices']['input'], e['prices']['output'])
          for m, e in ai_catalog.data()['models'].items() if not ai_catalog.free(m) and e.get('prices')}
KEYS = {'anthropic': ('ANTHROPIC_API_KEY',), 'openai': ('OPENAI_API_KEY',),
        'google': ('GEMINI_API_KEY', 'GOOGLE_API_KEY', 'GOOGLE_AI_API_KEY')}
# Owner's current menu: the models that can answer a chat (services/ai/catalog.chat_models), for Anthropic. Older
# contracts stay in MODELS for already-saved choices and receipts.
MENU_MODELS = {'anthropic': frozenset(m for m in ai_catalog.chat_models() if MODELS[m][0] == 'anthropic')}
_cache = {}
_locks = {}


def _lock(user):
    """One lock per business and event loop: an asyncio lock belongs to the loop it first waits in, so a lock
    shared by two loops (test clients, worker threads) could leave a waiter in the other loop asleep for ever."""
    return _locks.setdefault((user, id(asyncio.get_running_loop())), asyncio.Lock())
_catalog = {}


def credential(provider):
    return next((os.getenv(k) for k in KEYS[provider] if os.getenv(k)), '')


def validate(value):
    if not isinstance(value, dict) or set(value) != {'model', 'effort'}:
        raise ValueError('Choose a model and thinking level')
    model, effort = value['model'], value['effort']
    if model not in MODELS:
        raise ValueError('This model is not yet verified for Kalmex conversation')
    if effort not in ('auto', *MODELS[model][1]):
        raise ValueError('This model does not support that thinking level')
    return dict(value)


async def get(user, client=None):
    from services.supabase_client import get_supabase
    from services.work_context import identity
    user = identity(user)
    now = time.monotonic()
    hit = _cache.get(user)
    if hit and hit[0] > now:
        return dict(hit[1])
    lock = _lock(user)
    async with lock:
        hit = _cache.get(user)
        if hit and hit[0] > time.monotonic():
            return dict(hit[1])
        sb = client or get_supabase()
        def read():
            rows = sb.table('user_settings').select('autonomy_levels').eq('user_id', user).limit(1).execute().data
            saved = (rows[0].get('autonomy_levels') or {}) if rows else {}
            return validate(saved.get('main_brain', DEFAULT))
        value = await asyncio.to_thread(read)
        _cache[user] = (time.monotonic() + 30, value)
        return dict(value)


async def save(user, value, client=None):
    value = validate(value)
    provider = MODELS[value['model']][0]
    if not credential(provider):
        raise ValueError('Connect this provider before selecting its models')
    available = await discover(provider, refresh=True)
    if available['error'] or value['model'] not in available['ids']:
        raise ValueError('This account could not confirm access to the selected model')
    from services.owner_settings import mutate
    # Serialize this process's reads with saves so a stale in-flight read cannot
    # replace the just-saved choice. Database compare/save protects other fields.
    async with _lock(user):
        def change(settings):
            settings['main_brain'] = dict(value)
            return value
        result = await asyncio.to_thread(mutate, user, change, client=client)
        _cache[user] = (time.monotonic() + 30, dict(result))
    return dict(result)


async def discover(provider, refresh=False, client=None):
    from services.provider_http import get as http_client
    key = credential(provider)
    if not key:
        return {'ids': [], 'error': 'Provider is not connected'}
    import hashlib
    cache_key = (provider, hashlib.sha256(key.encode()).hexdigest())
    hit = _catalog.get(cache_key)
    if hit and not refresh and hit[0] > time.monotonic():
        return deepcopy(hit[1])
    urls = {'openai': 'https://api.openai.com/v1/models',
            'anthropic': 'https://api.anthropic.com/v1/models',
            'google': 'https://generativelanguage.googleapis.com/v1beta/models'}
    headers = {'openai': {'Authorization': 'Bearer ' + key},
        'anthropic': {'x-api-key': key, 'anthropic-version': '2023-06-01'},
        'google': {'x-goog-api-key': key}}[provider]
    ids, params, seen = set(), {}, set()
    try:
        for _ in range(20):
            response = await (client or http_client()).get(urls[provider], headers=headers, params=params, timeout=15)
            response.raise_for_status()
            data = response.json()
            rows = data.get('models', []) if provider == 'google' else data.get('data', [])
            for row in rows:
                name = str(row.get('id') or row.get('name') or '').removeprefix('models/')
                if name.startswith(('gpt-', 'claude-', 'gemini-')):
                    ids.add(name)
            cursor = data.get('nextPageToken') if provider == 'google' else data.get('last_id') if data.get('has_more') else None
            if not cursor:
                break
            if cursor in seen:
                raise ValueError('Repeated model page')
            seen.add(cursor)
            params = {'pageToken' if provider == 'google' else 'after_id': cursor}
        else:
            raise ValueError('Model list exceeded its page limit')
        result = {'ids': sorted(ids), 'error': ''}
    except Exception:
        result = {'ids': [], 'error': 'Model access could not be checked'}
    _catalog[cache_key] = (time.monotonic() + (300 if not result['error'] else 15), result)
    return deepcopy(result)


async def catalog(refresh=False):
    providers = list(KEYS)
    found = dict(zip(providers, await asyncio.gather(*(discover(p, refresh) for p in providers))))
    items = []
    all_ids = set(MODELS).union(*(set(v['ids']) for v in found.values()))
    for model in sorted(all_ids):
        contract = MODELS.get(model)
        provider = contract[0] if contract else ('anthropic' if model.startswith('claude-') else 'google' if model.startswith('gemini-') else 'openai')
        if provider in MENU_MODELS and model not in MENU_MODELS[provider]:
            continue
        access = found[provider]
        reason = access['error'] or ('Unavailable to this account' if model not in access['ids'] else '')
        if not contract:
            reason = reason or 'Not yet verified for main conversation and spending limits'
        items.append({'id': model, 'provider': provider,
            'efforts': ['auto', *contract[1]] if contract else [],
            'available': not bool(reason), 'reason': reason})
    return {'models': items, 'providers': {p: {'connected': bool(credential(p)), 'error': v['error']} for p, v in found.items()}}
