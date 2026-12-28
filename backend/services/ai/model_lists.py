"""The daily model list: each provider's current models, read with each business's own key.

    from services.ai import model_lists
    await model_lists.refresh()                      # the active business, every provider it holds a key for
    await model_lists.daily()                        # every business (the background job, below)
    python scripts/refresh_model_lists.py            # by hand (see that file)

Once a day, for every business that holds a key for an AI provider, the provider's own model list API is
read (Anthropic GET /v1/models, OpenAI GET /v1/models, Google GET /v1beta/models; free calls, never billed)
and stored per business and provider (table ai_provider_models, kalmex_ai_models_store):

  - a model listed now is current (or retiring, with the date, when the provider announced its retirement:
    Anthropic's lifecycle and retires_at, OpenAI's shutdown_date);
  - a model that was listed before and is missing now is retired;
  - a new model appears in the picker by itself; until services/ai/models.json has its price it shows as
    new and cannot be chosen (no call runs without a cost);
  - an empty answer is refused (a provider that lists nothing must not retire every model), and a failed
    read leaves the stored list as it was.

A retired model can no longer run (router.Availability.can_run): the one reader of the model setting
(services/ai/selection.py) skips it at every level, names the skip and goes on to the next. Once the lists are stored,
the mover (S10 - MODEL-SELECTOR-M5, design Part 3.5; kalmex_model_retired_move_v2) moves every level of the one setting
off the models the business's lists mark retired: a chat's quick pick, a person's own default and the business default
on one are cleared (each then falls to the next of the resolve order, ending at Kalmex's recommendation of a model
still offered) and one notice is left for each. Only the server moves a person's own picks (the daily job); an owner's
or admin's request moves the business default; a member's request moves nothing (kalmex_model_moves: the person's own, the managers' for the business
default), shown once in the model screens. Kalmex's own pick moves by the resolve order itself (a retired
recommendation is skipped), and the screens say so while the catalogue still names it. A running work never changes
model: its model is the item's own.

The job: JOB_KIND below. Session S11's job worker (services/background) is not in core-dev yet; when it
merges, add JOB_KIND to its schedules (daily, every business with an AI key, never paused at the spending
cap: the list calls are free). Until then the model picker reads a list older than a day itself when it
opens (GET /ai/models), and an owner or admin can read it again at once (POST /ai/models/refresh).
"""
from __future__ import annotations

import re

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Mapping

from services.ai import catalog
from services.ai.router import KEY_NAMES, PROVIDER_NAMES, PROVIDER_ORDER, Availability, availability_sync, display_name

logger = logging.getLogger('kalmex.ai.model_lists')

JOB_KIND = 'ai_model_lists'          # the background job kind (S11's worker): daily, per business with a key
STORE_FUNCTION = 'kalmex_ai_models_store'
# the mover off retired models, with the reach of its caller:
# the server (the daily job) moves every level; an owner or admin the business default only; anyone else is refused
MOVE_FUNCTION = 'kalmex_model_retired_move_v2'
MAX_AGE = timedelta(hours=24)
PAGE_LIMIT = 30                      # pages of one list; a provider that keeps paging is an error
TIMEOUT = 15.0
# OpenAI lists every model kind on one endpoint; these are not text models the router can run
OPENAI_NOT_TEXT = ('image', 'audio', 'realtime', 'tts', 'transcribe', 'whisper', 'embedding', 'moderation',
                   'dall-e', 'davinci', 'babbage', 'sora', 'computer-use')
GOOGLE_NOT_TEXT = ('embedding', 'image', 'tts', 'aqa', 'imagen', 'veo', 'lyria', 'native-audio')


class ListError(Exception):
    """A provider's list could not be read. `kind` is safe to show; the key never appears."""

    def __init__(self, provider: str, kind: str, status: int | None = None):
        super().__init__(f'{PROVIDER_NAMES.get(provider, provider)} model list: {kind}'
                         + (f' (HTTP {status})' if status else ''))
        self.provider, self.kind, self.status = provider, kind, status


class EmptyModelList(ListError):
    """A successful list response contained no usable text models."""


def _day(value) -> str | None:
    if not value:
        return None
    text = str(value)
    return text[:10] if len(text) >= 10 and text[4] == '-' else None


def _when(value) -> str | None:
    if value in (None, ''):
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value), timezone.utc).isoformat()
    return str(value)


# ------------------------------------------------------------------ reading one provider's list

def short_name(model: str, listed: set) -> str:
    """A model listed only by its dated name ("claude-opus-4-5-20251101") is the model the catalogue knows by the short
    one, which the provider's API takes too (16 Dec: such a model was shown and could not be chosen)."""
    from services.ai import catalog
    short = re.sub(r'-20\d{6}$', '', model)
    return short if short != model and short not in listed and catalog.default().entry(short) else model


def normalise_anthropic(rows: list[Mapping]) -> list[dict]:
    out, listed = [], {str(r.get('id') or '') for r in rows}
    for r in rows:
        model = short_name(str(r.get('id') or ''), listed)
        if not model.startswith('claude-'):
            continue
        lifecycle = str(r.get('lifecycle') or 'active')
        if lifecycle == 'retired':
            continue
        retires = _day(r.get('retires_at'))
        caps = r.get('capabilities') or {}
        details = {k: r.get(k) for k in ('max_input_tokens', 'max_tokens', 'line') if r.get(k) is not None}
        if isinstance(caps, Mapping):
            details['capabilities'] = {k: bool((v or {}).get('supported')) for k, v in caps.items()
                                       if isinstance(v, Mapping) and 'supported' in v}
        if lifecycle:
            details['lifecycle'] = lifecycle
        out.append({'model': model, 'display_name': r.get('display_name') or display_name(model),
                    'status': 'retiring' if (lifecycle == 'deprecated' or retires) else 'current',
                    'retires_on': retires, 'listed_at': _when(r.get('created_at')), 'details': details})
    return out


def normalise_openai(rows: list[Mapping]) -> list[dict]:
    out = []
    for r in rows:
        model = str(r.get('id') or '')
        if not model.startswith('gpt-') or any(word in model for word in OPENAI_NOT_TEXT):
            continue
        retires = _day(r.get('shutdown_date'))
        out.append({'model': model, 'display_name': display_name(model),
                    'status': 'retiring' if retires else 'current', 'retires_on': retires,
                    'listed_at': _when(r.get('created')), 'details': {'owned_by': r.get('owned_by')} if r.get('owned_by') else {}})
    return out


def normalise_google(rows: list[Mapping]) -> list[dict]:
    out = []
    for r in rows:
        model = str(r.get('name') or '').removeprefix('models/')
        methods = r.get('supportedGenerationMethods') or []
        if (not model.startswith('gemini-') or 'generateContent' not in methods
                or any(word in model for word in GOOGLE_NOT_TEXT)):
            continue
        details = {k: r.get(k) for k in ('inputTokenLimit', 'outputTokenLimit', 'thinking', 'version')
                   if r.get(k) is not None}
        out.append({'model': model, 'display_name': r.get('displayName') or display_name(model),
                    'status': 'current', 'retires_on': None, 'listed_at': None, 'details': details})
    return out


NORMALISE = {'anthropic': normalise_anthropic, 'openai': normalise_openai, 'google': normalise_google}


def _request(provider: str, key: str, cursor: str | None) -> tuple[str, dict, dict]:
    config = catalog.provider_config(provider)
    base = config['base_url'].rstrip('/') + config['models_path']
    if provider == 'anthropic':
        params = {'limit': '1000', **({'after_id': cursor} if cursor else {})}
        return base, {'x-api-key': key, 'anthropic-version': config.get('api_version', '2023-06-01')}, params
    if provider == 'openai':
        return base, {'Authorization': f'Bearer {key}'}, {}
    return base, {'x-goog-api-key': key}, {'pageSize': '1000', **({'pageToken': cursor} if cursor else {})}


async def fetch(provider: str, key: str, *, http=None) -> list[dict]:
    """The provider's current text models, normalised. Raises ListError (never with the key in it)."""
    import httpx
    if provider not in NORMALISE:
        raise ListError(provider, 'unknown provider')
    if not key:
        raise ListError(provider, 'no key')
    if http is None:
        from services.provider_http import get
        http = get()
    rows: list = []
    cursor, seen = None, set()
    for _ in range(PAGE_LIMIT):
        url, headers, params = _request(provider, key, cursor)
        try:
            response = await http.get(url, headers=headers, params=params, timeout=TIMEOUT)
        except (httpx.TransportError, TimeoutError):
            raise ListError(provider, 'the provider could not be reached') from None
        if response.status_code in (401, 403):
            raise ListError(provider, 'the key was refused', response.status_code)
        if response.status_code >= 400:
            raise ListError(provider, 'the provider answered with an error', response.status_code)
        try:
            data = response.json()
        except ValueError:
            raise ListError(provider, 'the answer was not JSON') from None
        if not isinstance(data, dict):
            raise ListError(provider, 'the answer was not a JSON object')
        rows.extend(data.get('models' if provider == 'google' else 'data') or [])
        if provider == 'anthropic':
            cursor = data.get('last_id') if data.get('has_more') else None
        elif provider == 'google':
            cursor = data.get('nextPageToken') or None
        else:
            cursor = None
        if not cursor:
            break
        if cursor in seen:
            raise ListError(provider, 'the provider repeated a page')
        seen.add(cursor)
    else:
        raise ListError(provider, 'the list did not end')
    models = NORMALISE[provider]([r for r in rows if isinstance(r, Mapping)])
    if not models:
        raise EmptyModelList(provider, 'the provider listed no text models')
    return models


# ------------------------------------------------------------------ storing it

def _store_sync(ws: str, provider: str, models: list[dict]) -> dict:
    from services.supabase_client import get_supabase
    result = get_supabase().rpc(STORE_FUNCTION, {'p_user': ws, 'p_provider': provider, 'p_models': models}).execute()
    data = getattr(result, 'data', None) or {}
    return {k: list(data.get(k) or []) for k in ('new', 'retired', 'back')}


def move_retired_sync(ws: str) -> int:
    """The mover (design 3.5): every level of the business's model setting off the models its stored lists mark
    retired, one notice each; the client of the scope (the person's own token in a request, the job's in the worker).
    -> how many settings moved."""
    from services.supabase_client import get_supabase
    try:
        got = get_supabase().rpc(MOVE_FUNCTION, {'p_user': ws}).execute()
    except Exception as exc:  # noqa: BLE001 - a member's request that stored the lists moves nothing (refused 42501)
        if '42501' in str(exc):
            return 0
        raise
    return int((getattr(got, 'data', None) or {}).get('moved') or 0)


async def refresh(workspace_id: str | None = None, *, providers=None, http=None,
                  fetcher: Callable[[str, str], Awaitable[list[dict]]] | None = None,
                  notify: bool | None = None) -> dict:
    """Read and store the model list of every provider the business holds a key for, then move every level of the
    model setting off what they mark retired. -> {providers: {p: {ok, models, new, retired, back, error}}, moved}."""
    from services.connections import connection
    avail = await asyncio.to_thread(availability_sync, workspace_id)
    ws = avail.workspace_id
    report: dict[str, Any] = {'workspace_id': ws, 'providers': {}}
    for provider in (providers or PROVIDER_ORDER):
        if not avail.keys.get(provider):
            continue
        key = await asyncio.to_thread(connection, KEY_NAMES[provider], None, ws)
        try:
            models = await (fetcher(provider, key) if fetcher else fetch(provider, key or '', http=http))
            stored = await asyncio.to_thread(_store_sync, ws, provider, models)
            report['providers'][provider] = {'ok': True, 'models': len(models), **stored}
            if stored['new'] or stored['retired']:
                logger.info('model list %s: %d models, new %s, retired %s', provider, len(models), stored['new'],
                            stored['retired'])
        except ListError as exc:
            report['providers'][provider] = {'ok': False, 'error': exc.kind, 'status': exc.status}
            logger.warning('%s', exc)
        except Exception as exc:  # noqa: BLE001 - one provider must not stop the others
            report['providers'][provider] = {'ok': False, 'error': 'the list could not be stored'}
            logger.error('model list %s not stored for one business: %s', provider, type(exc).__name__)
    report['moved'] = 0
    if any(p.get('ok') for p in report['providers'].values()):
        try:
            report['moved'] = await asyncio.to_thread(move_retired_sync, ws)
        except Exception as exc:  # noqa: BLE001 - the lists stand; the next store moves them (each request skips them)
            logger.warning('model settings not moved off retired models for one business: %s', type(exc).__name__)
    return report


def stale_providers(avail: Availability, *, now: datetime | None = None) -> list[str]:
    """Providers the business holds a key for whose list was never read or is older than a day."""
    now = now or datetime.now(timezone.utc)
    out = []
    for provider in PROVIDER_ORDER:
        if not avail.keys.get(provider):
            continue
        rows = avail.lists.get(provider)
        if not rows:
            out.append(provider)
            continue
        last = max((str(r.get('last_seen') or '') for r in rows.values()), default='')
        try:
            when = datetime.fromisoformat(last.replace('Z', '+00:00'))
        except ValueError:
            out.append(provider)
            continue
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        if now - when > MAX_AGE:
            out.append(provider)
    return out


async def daily(*, http=None, fetcher=None) -> dict:
    """The background job: every business that holds a key for an AI provider, in its own context."""
    from services.supabase_client import service_scope
    from services.tenancy import for_each_workspace

    async def one(ws: str):
        avail = await asyncio.to_thread(availability_sync, ws)
        if not any(avail.keys.values()):
            return {'skipped': 'no AI key'}
        return await refresh(ws, http=http, fetcher=fetcher, notify=True)

    with service_scope(f'job:{JOB_KIND}'):
        return await for_each_workspace(JOB_KIND, one)
