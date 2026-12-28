"""The model router: every AI request runs on the model its caller resolved, and is logged.

    from services.ai import catalog, router
    answer = await router.run('pictures', model=catalog.source_transcription_models()['google'], prompt='...', image=...)
    answer.text, answer.route.model, answer.log_id

The router never chooses a model: which model runs a
kind of work is decided by services/ai/selection.py resolve (the chat's pick, the person's default, the business
default, Kalmex's recommendation), where the work starts. `run` takes that model, checks it can run here (a price,
the business's key, images only on a model that reads them) and sends and logs it; a model that cannot run raises
ModelUnavailable, which names the model and says why, and nothing is sent. Never a silent switch, never a default.

Keys: the business's own, from its vault (feature 1.3: ANTHROPIC_API_KEY, OPENAI_API_KEY,
GOOGLE_API_KEY through services/connections.py), never the server's environment.

Which models a provider offers: each business's copy of the provider's model list (table
ai_provider_models, read once a day by services/ai/model_lists.py), read for the picker and by the one reader.
Prices, limits and capabilities: services/ai/models.json (the one price table). A listed model the catalog does not
know yet shows as new and cannot be chosen until it has a price, so no call ever runs without a cost.

The request log: every call (answered or failed) is one row of ai_request_log with the business, the
person, the kind of work, the model that ran, who chose it (request: a person's own pick, job_type: the business
default, default: Kalmex's recommendation), tokens and cost (measured, estimated or not billed), written by the
server-only function kalmex_ai_request_record. Each call runs inside its usage_tag(feature=...,
specialist='model_router:<kind>'), so the usage ledger row carries the same tags.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Mapping, Sequence

from services.ai import catalog
from services.ai.errors import NotConfiguredError, ProviderError, RefusalError, StreamInterruptedError
from services.ai.retry import may_be_billed
from services.ai.sealed import ModelText
from services.ai.types import Image, Message, Request, Response, Text, Usage

logger = logging.getLogger('kalmex.ai.router')

PROVIDER_ORDER = ('anthropic', 'openai', 'google')
PROVIDER_NAMES = {'anthropic': 'Anthropic', 'openai': 'OpenAI', 'google': 'Google'}
# the business's own key of each provider (services/connections.py CATALOG, stored in its vault)
KEY_NAMES = {'anthropic': 'ANTHROPIC_API_KEY', 'openai': 'OPENAI_API_KEY', 'google': 'GOOGLE_API_KEY'}
LISTS_TABLE = 'ai_provider_models'
LOG_TABLE = 'ai_request_log'
RECORD_FUNCTION = 'kalmex_ai_request_record'
CHOSEN_BY = ('request', 'job_type', 'default')
DEFAULT_MAX_OUTPUT = 8000   # a request's output limit when its caller names none
LOCAL_PREFIX = 'local:'     # a model on the owner's own computer (services/ai/local_models.py); never a default


# ------------------------------------------------------------------ errors

class RouterError(Exception):
    """A request the router cannot run. `code` and `to_dict()` are what the API returns."""
    code = 'router_error'
    status = 409

    def __init__(self, message: str, **details):
        super().__init__(message)
        self.message = message
        self.details = details

    def to_dict(self) -> dict:
        return {'code': self.code, 'detail': self.message, **self.details}


class BadEffort(RouterError):
    code = 'bad_effort'
    status = 422


class ModelUnavailable(RouterError):
    """The chosen model cannot run for this business now. Never answered by switching models silently."""
    code = 'model_unavailable'

    def __init__(self, model: str, provider: str, reason: str, offers: Sequence[str] = (), *, job_type: str,
                 chosen_by: str):
        why = REASONS.get(reason, reason)
        offer = f' Choose one of: {", ".join(display_name(m) for m in offers[:4])}.' if offers else \
            ' Add a key for an AI provider in Settings to choose another model.'
        super().__init__(f'{display_name(model)} cannot run: {why}.{offer}', model=model, provider=provider,
                         reason=reason, offers=list(offers), job_type=job_type, chosen_by=chosen_by)
        self.model, self.provider, self.reason, self.offers = model, provider, reason, list(offers)
        self.job_type, self.chosen_by = job_type, chosen_by


class LedgerDown(RouterError):
    """A local call whose usage ledger row could not be written: nothing was sent."""
    code = 'ledger_unavailable'
    status = 503

    def __init__(self, job_type: str, model: str):
        super().__init__('The usage ledger could not be written, so nothing was sent to the model on your computer. '
                         'Try again in a moment.', job_type=job_type, model=model)


class KeysUnread(RouterError):
    """The names of the business's keys could not be read now: which keys it holds is not known."""
    code = 'try_again'
    status = 503

    def __init__(self, why: str):
        super().__init__('The AI keys of this business could not be read just now. Try again in a moment.')
        logger.warning('the vault of one business could not be listed: %s', why)


class NoModelAvailable(RouterError):
    code = 'no_model_available'

    def __init__(self, job_type: str):
        super().__init__('No AI model can run for this business yet: add a key for an AI provider in Settings.',
                         job_type=job_type, offers=[])


REASONS = {
    'no_key': 'this business has no key for its provider',
    'retired': 'its provider retired it',
    'not_listed': "its provider does not list it for this business's key",
    'unpriced': 'it has no price in Kalmex yet, so its cost could not be counted',
    'no_images': 'it cannot read images',
    'unknown': 'Kalmex does not know this model',
    # a model on the owner's own computer (S118 LOCAL-MODEL-BASIC, services/ai/local_models.py)
    'not_for_job': 'a model on your own computer takes replies only',
    'not_self_hosted': 'a model on your own computer works only on a self-hosted Kalmex',
    'cloud': 'it is a cloud model, not a model on your own computer',
}


# ------------------------------------------------------------------ names

def display_name(model: str) -> str:
    """The name people read for a model: its catalog label (services/ai/models.json `label`, the one home of model
    names, S18 - FIGURES-F1); a model the catalog does not list by the web app's rule ('claude-opus-5-5' -> 'Claude
    Opus 5.5', 'gpt-6.1-sol' -> 'GPT 6.1 Sol'). A model on the owner's own computer keeps its own name:
    'local:qwen3:8b' -> 'qwen3:8b'."""
    import re
    if str(model).startswith(LOCAL_PREFIX):
        return str(model)[len(LOCAL_PREFIX):]
    named = catalog.label(model)
    if named:
        return named
    text = re.sub(r'(\d)-(\d)', r'\1.\2', str(model))
    return ' '.join('GPT' if w == 'gpt' else w[:1].upper() + w[1:] for w in text.split('-'))


# ------------------------------------------------------------------ what a business can use now

@dataclass
class Availability:
    """One business's view: its keys and its providers' model lists (the picker's, and the one reader's rule of what
    can run, services/ai/selection.py). It holds no choice: nothing here decides which model runs."""
    workspace_id: str
    keys: dict[str, bool]                              # provider -> the business holds a usable key
    lists: dict[str, dict[str, dict] | None]           # provider -> {model: row} or None (never read)
    local: Any = None       # services.ai.local_models.Setup: the REQUESTING PERSON's own local model, or None

    def listed_status(self, provider: str, model: str) -> str | None:
        """'current', 'retiring', 'retired', None (not listed); 'assumed' while the list was never read."""
        rows = self.lists.get(provider)
        if rows is None:
            return 'assumed'
        row = rows.get(model)
        return row['status'] if row else None

    def can_run(self, model: str, kind: str | None = None) -> tuple[bool, str, str]:
        """(runs, reason, provider). `kind`: the kind of work (catalogue/kinds.json); pictures need a model that reads
        images."""
        if str(model).startswith(LOCAL_PREFIX):
            return self._can_run_local(model, kind)
        try:
            info = catalog.model_info(model)
        except NotConfiguredError:
            return False, 'unknown', ''
        provider = info.provider
        if not self.keys.get(provider):
            return False, 'no_key', provider
        status = self.listed_status(provider, model)
        if status == 'retired':
            return False, 'retired', provider
        if status is None:
            return False, 'not_listed', provider
        if status == 'assumed' and (not info.known or (info.entry or {}).get('status') == 'retired'):
            return False, 'not_listed', provider
        if catalog.prices(model) is None:
            return False, 'unpriced', provider
        if kind == 'pictures' and not info.image_input:
            return False, 'no_images', provider
        return True, '', provider

    def _can_run_local(self, model: str, kind: str | None) -> tuple[bool, str, str]:
        """A model on a person's own computer: replies only, a self-hosted install only, never a model marked cloud,
        and only the one the requesting person set up for themselves (owner rule 4: nobody else's request ever reaches
        it; for them it is a model Kalmex does not know)."""
        from services.ai import local_models
        if kind is not None and kind != 'conversation':
            return False, 'not_for_job', 'local'
        if not local_models.self_hosted():
            return False, 'not_self_hosted', 'local'
        if local_models.is_cloud(model):
            return False, 'cloud', 'local'
        if not local_active(self):
            # no local model of this person, or their role no longer allows one (checked on every request, round 4):
            # a model Kalmex does not know, no hint of anyone else's
            return False, 'unknown', ''
        if self.local.model != model:
            return False, 'not_listed', 'local'
        return True, '', 'local'

    def models_of(self, provider: str) -> list[str]:
        rows = self.lists.get(provider)
        if rows is None:
            return sorted(m for m, e in catalog.data()['models'].items()
                          if e['provider'] == provider and e.get('status') in ('current', 'legacy'))
        return sorted(m for m, r in rows.items() if r['status'] != 'retired')


def _workspace(workspace_id: str | None) -> str:
    from services.tenancy import current_workspace_id
    ws = workspace_id or current_workspace_id()
    if not ws:
        raise RouterError('the model router works for one business: no business is active')
    return str(ws)


def _held_keys(ws: str) -> dict[str, bool]:
    """Which providers the business holds a usable key for, from the vault's names and status only (no
    value is read or decrypted to answer this)."""
    from services.tenancy import current_workspace
    ctx = current_workspace()
    if ctx is not None and ctx.environment_connections and ctx.workspace_id == ws:
        import os
        return {p: bool(os.getenv(n)) for p, n in KEY_NAMES.items()}     # tests and offline scripts only
    from services import vault
    try:
        rows = vault.listing(ws)
    except Exception as exc:  # noqa: BLE001 - not known is not "no key": nobody is told to add one
        raise KeysUnread(type(exc).__name__) from None
    held = {r['name'] for r in rows if r.get('status') == 'ok'}
    return {p: n in held for p, n in KEY_NAMES.items()}


def _read_lists(ws: str) -> dict[str, dict[str, dict] | None]:
    from services.supabase_client import get_supabase
    rows = (get_supabase().table(LISTS_TABLE)
            .select('provider,model,display_name,status,retires_on,listed_at,last_seen,retired_at,details')
            .eq('user_id', ws).limit(5000).execute().data or [])
    out: dict[str, dict[str, dict] | None] = {p: None for p in PROVIDER_ORDER}
    for r in rows:
        out.setdefault(r['provider'], None)
        if out[r['provider']] is None:
            out[r['provider']] = {}
        out[r['provider']][r['model']] = r
    return out


def _read_local(ws: str):
    """The requesting person's own local model (owner rule 4), never anyone else's."""
    from services.ai import local_models
    try:
        return local_models.setup_of(ws)
    except Exception as exc:  # noqa: BLE001 - an unreadable setting is no local model
        logger.warning('the local model setting of one person could not be read: %s', type(exc).__name__)
        return None


def availability_sync(workspace_id: str | None = None) -> Availability:
    ws = _workspace(workspace_id)
    return Availability(ws, _held_keys(ws), _read_lists(ws), local=_read_local(ws))


def local_active(avail: Availability) -> bool:
    """The requesting person has a local model and still holds a role that may set one up (owner rule 4, round 4:
    the role is checked here, on every request, not only when the model was set up)."""
    local = avail.local
    return bool(local is not None and local.model and getattr(local, 'allowed', False))


async def availability(workspace_id: str | None = None) -> Availability:
    return await asyncio.to_thread(availability_sync, workspace_id)


# ------------------------------------------------------------------ the route of one request

@dataclass(frozen=True)
class Route:
    job_type: str           # the kind of work (catalogue/kinds.json), logged as ai_request_log.job_type
    provider: str
    model: str
    effort: str | None
    chosen_by: str          # request (a person's pick) | job_type (the business default) | default (Kalmex's)

    def to_dict(self) -> dict:
        return {'job_type': self.job_type, 'provider': self.provider, 'model': self.model,
                'name': display_name(self.model), 'effort': self.effort, 'chosen_by': self.chosen_by}


def check_effort(model: str, effort: str | None) -> str | None:
    """None or 'auto': the model's own default. Otherwise a level the model offers."""
    if effort in (None, '', 'auto'):
        return None
    info = catalog.model_info(model)
    if not info.efforts or effort not in info.efforts:
        raise BadEffort(f'{display_name(model)} has no thinking level {effort!r}', model=model, effort=effort)
    return effort


# ------------------------------------------------------------------ running one request

@dataclass(frozen=True)
class Answer:
    text: str
    route: Route
    response: Response
    log_id: str | None
    cost_usd: float
    cost_basis: str


def _usage_scope(job: str, feature: str):
    """The usage ledger's tags when that module is present; nothing otherwise."""
    try:
        from services.usage.tags import usage_tag       # noqa: PLC0415 - present once S11 is merged
    except ImportError:
        return contextlib.nullcontext()
    return usage_tag(feature=feature or None, specialist=f'model_router:{job}')


def _person() -> str | None:
    try:
        from services.auth import principal
        who = principal()
        return who.person_id if who else None
    except Exception:  # noqa: BLE001
        return None


def _estimate_tokens(request: Request, partial: str | ModelText = '') -> tuple[int, int]:
    """About four characters a token: the prompt of a request that may be billed without numbers."""
    chars = len(request.system if isinstance(request.system, str) else ''.join(t.text for t in request.system))
    for m in request.messages:
        for p in m.parts:
            chars += len(getattr(p, 'text', '') or getattr(p, 'content', '') or '')
            if isinstance(p, Image):
                chars += 6000            # an image is about 1,500 tokens on every provider
    return max(1, chars // 4), len(partial or '') // 4


def failure_cost(error: ProviderError, request: Request) -> tuple[float, str, Usage]:
    """What a failed request may cost: measured when the provider sent numbers (a refusal), estimated when
    the attempt may be billed without numbers (a timeout after it went out, a cut stream), else nothing."""
    usage = getattr(error, 'usage', None)
    if isinstance(error, RefusalError) and isinstance(usage, Usage):
        return float(catalog.cost(request.model, usage) or 0.0), 'measured', usage
    if isinstance(error, StreamInterruptedError) or may_be_billed(error):
        tokens_in, tokens_out = _estimate_tokens(request, getattr(error, 'partial_text', '') or '')
        usage = Usage(input_tokens=tokens_in, output_tokens=tokens_out)
        return float(catalog.cost(request.model, usage) or 0.0), 'estimated', usage
    return 0.0, 'not_billed', Usage()


def _entry(route: Route, *, feature: str, status: str, usage: Usage, cost: float, basis: str, attempts: int,
           error_kind: str = '', model_version: str = '', request_id: str = '', first_token: float | None = None,
           total: float | None = None) -> dict:
    return {
        'person_id': _person(), 'job_type': route.job_type, 'feature': (feature or '')[:120],
        'provider': route.provider, 'model': route.model, 'model_version': (model_version or '')[:120],
        'chosen_by': route.chosen_by, 'status': status, 'error_kind': error_kind or None,
        'input_tokens': int(usage.input_tokens), 'output_tokens': int(usage.output_tokens),
        'cache_read_tokens': int(usage.cache_read_tokens), 'cache_write_tokens': int(usage.cache_write_tokens),
        'cost_usd': round(float(cost or 0.0), 8), 'cost_basis': basis, 'attempts': max(1, min(4, int(attempts or 1))),
        'provider_request_id': (request_id or '')[:200] or None,
        'first_token_ms': None if first_token is None else int(first_token * 1000),
        'total_ms': None if total is None else int(total * 1000),
    }


def record_sync(workspace_id: str, entry: Mapping[str, Any]) -> str | None:
    """One row of the request log (server only: the person's request reaches the function through the
    reviewed ledger client, a job with its job scope). Never raises: a log that cannot be written is said
    in the server log with every tag, and the answer still goes back."""
    from services.supabase_client import get_supabase
    try:
        result = get_supabase().rpc(RECORD_FUNCTION, {'p_user': workspace_id, 'p_entry': dict(entry)}).execute()
        data = getattr(result, 'data', None)
        return str(data) if data else None
    except Exception as exc:  # noqa: BLE001
        logger.error('ai request log not written (%s): job=%s model=%s chosen_by=%s status=%s cost=%s',
                     type(exc).__name__, entry.get('job_type'), entry.get('model'), entry.get('chosen_by'),
                     entry.get('status'), entry.get('cost_usd'))
        return None


def build_messages(prompt: str = '', image: Image | None = None,
                   messages: Sequence[Message] | None = None) -> tuple[Message, ...]:
    if messages:
        return tuple(messages)
    parts: list = [Text(prompt or '')]
    if image is not None:
        parts.insert(0, image)
    return (Message('user', tuple(parts)),)


async def run(kind: str, *, model: str, effort: str | None = None, chosen_by: str = 'default', prompt: str = '',
              messages: Sequence[Message] | None = None, system: str = '', image: Image | None = None,
              feature: str = '', max_output_tokens: int | None = None, workspace_id: str | None = None,
              on_text: Callable[[str], Awaitable[None]] | None = None, http=None, retry=None, handover: bool = False,
              **request_options) -> Answer:
    """Send one request of a kind of work on the model its caller resolved (services/ai/selection.py), and log it.
    Never chooses: no model raises ModelUnavailable (reason unknown) before anything is sent. Raises RouterError when
    the model cannot run here (nothing was sent), the adapters' ProviderError when the provider failed (logged too)."""
    from services import ai
    from services.connections import connection
    ws = _workspace(workspace_id)
    try:
        catalog.kind(kind)                 # a kind of work of the catalogue (catalogue/kinds.json), never a job type
    except NotConfiguredError:
        raise RouterError(f'unknown kind of work {kind!r}', job_type=kind) from None
    if chosen_by not in CHOSEN_BY:
        chosen_by = 'default'
    if not model:
        raise ModelUnavailable('', '', 'unknown', job_type=kind, chosen_by=chosen_by)
    msgs = build_messages(prompt, image, messages)
    if str(model).startswith(LOCAL_PREFIX):
        # the conversation on a person's own model is the writer's own call (services/ai/local_models.stream); no kind
        # of work runs here on one (S118 LOCAL-MODEL-CHECK removed the chat and writing jobs of a local setup)
        raise ModelUnavailable(model, 'local', 'not_for_job', job_type=kind, chosen_by=chosen_by)
    try:
        info = catalog.model_info(model)
    except NotConfiguredError:
        raise ModelUnavailable(model, '', 'unknown', job_type=kind, chosen_by=chosen_by) from None
    if catalog.prices(model) is None:
        raise ModelUnavailable(model, info.provider, 'unpriced', job_type=kind, chosen_by=chosen_by)
    if any(isinstance(p, Image) for m in msgs for p in m.parts) and not info.image_input:
        raise ModelUnavailable(model, info.provider, 'no_images', job_type=kind, chosen_by=chosen_by)
    route = Route(kind, info.provider, model, check_effort(model, effort), 'handover' if handover else chosen_by)
    key = await asyncio.to_thread(connection, KEY_NAMES.get(route.provider, ''), None, ws)
    if not key:
        raise ModelUnavailable(route.model, route.provider, 'no_key', job_type=kind, chosen_by=route.chosen_by)
    request = Request(model=route.model, messages=msgs, system=system, effort=route.effort,
                      max_output_tokens=max_output_tokens or DEFAULT_MAX_OUTPUT, user=ws, **request_options)
    started = time.monotonic()
    received: list[str] = []

    async def collect(piece: str):
        received.append(piece)
        if on_text is not None:
            await on_text(piece)
    job = kind
    try:
        with _usage_scope(job, feature):
            # always streamed, also when the caller wants one finished answer: the silence
            # limits then hold for every request (thinking_timeout before the answer starts, idle_timeout
            # while it is written), not only the whole attempt limit
            response = await ai.complete(request, key=key, http=http, stream=True, on_text=collect,
                                         **({'retry': retry} if retry else {}))
    except asyncio.CancelledError:
        # the caller went away: the request went out and may be billed, so it is logged as cancelled with
        # its estimated cost (the prompt, and the answer as far as it arrived), then the cancel goes on
        tokens_in, tokens_out = _estimate_tokens(request, ModelText.join(received))
        usage = Usage(input_tokens=tokens_in, output_tokens=tokens_out)
        cost = float(catalog.cost(request.model, usage) or 0.0)
        entry = _entry(route, feature=feature, status='failed', usage=usage, cost=cost, basis='estimated',
                       attempts=1, error_kind='cancelled', total=time.monotonic() - started)
        log_id = record_sync(ws, entry)      # not awaited: the task is being cancelled
        logger.warning('ai request cancelled: job=%s provider=%s model=%s chosen_by=%s cost=%.6f (estimated) log=%s',
                       job, route.provider, route.model, route.chosen_by, cost, log_id)
        raise
    except ProviderError as error:
        cost, basis, usage = failure_cost(error, request)
        entry = _entry(route, feature=feature, status='failed', usage=usage, cost=cost, basis=basis,
                       attempts=error.attempts or 1, error_kind=error.kind, request_id=error.request_id or '',
                       total=time.monotonic() - started)
        log_id = await asyncio.to_thread(record_sync, ws, entry)
        logger.warning('ai request failed: job=%s provider=%s model=%s chosen_by=%s kind=%s cost=%.6f (%s) log=%s',
                       job, route.provider, route.model, route.chosen_by, error.kind, cost, basis, log_id)
        error.log_id = log_id
        error.route = route
        raise
    cost = float(response.cost_usd or 0.0)
    entry = _entry(route, feature=feature, status='ok', usage=response.usage, cost=cost, basis='measured',
                   attempts=response.attempts, model_version=response.model_version, request_id=response.request_id,
                   first_token=response.first_token_seconds, total=response.total_seconds)
    log_id = await asyncio.to_thread(record_sync, ws, entry)
    logger.info('ai request: job=%s provider=%s model=%s chosen_by=%s in=%d out=%d cost=%.6f log=%s', job,
                route.provider, route.model, route.chosen_by, response.usage.input_tokens,
                response.usage.output_tokens, cost, log_id)
    return Answer(response.text, route, response, log_id, cost, 'measured')


# ------------------------------------------------------------------ the picker's view

def model_view(model: str, avail: Availability, *, status: str | None = None, row: Mapping | None = None) -> dict:
    """One model as the picker shows it: name, provider, state and why it cannot be chosen."""
    try:
        info = catalog.model_info(model)
        provider = info.provider
    except NotConfiguredError:
        info, provider = None, ''
    entry = (info.entry if info else None) or {}
    price = catalog.prices(model)
    ok, reason, _ = avail.can_run(model)
    listed = status or avail.listed_status(provider, model)
    state = ('retired' if listed == 'retired' else 'new' if (info is None or not info.known or price is None)
             else 'retiring' if listed == 'retiring' else 'older' if entry.get('status') == 'legacy' else 'current')
    return {
        'id': model, 'provider': provider, 'name': (row or {}).get('display_name') or display_name(model),
        'state': state, 'selectable': ok, 'reason': '' if ok else reason,
        'released': (row or {}).get('listed_at'),        # the provider's own date of the model (Google gives none)
        'retires_on': (row or {}).get('retires_on'), 'retired_at': (row or {}).get('retired_at'),
        'efforts': list(info.efforts or ()) if info else [], 'image_input': bool(info.image_input) if info else False,
        'prices': ({'input': price['input'], 'output': price['output']} if price else None),
    }


def local_view(avail: Availability) -> list[dict]:
    """The person's own local model as the Local model block shows it. Kept apart from the providers' models, so the
    chat composer's lists never hold it."""
    setup = avail.local
    if not local_active(avail):
        return []
    ok, reason, _ = avail.can_run(setup.model)
    return [{'id': setup.model, 'provider': 'local', 'name': display_name(setup.model), 'state': 'current',
             'selectable': ok, 'reason': '' if ok else reason, 'efforts': [],
             'image_input': False, 'prices': {'input': 0, 'output': 0}, 'retires_on': None, 'retired_at': None}]


def picker(avail: Availability) -> dict:
    """Every provider's current models and the person's own local model, as the picker lists them. No choice: which
    model runs each kind of work is the one setting's (services/ai/selection.py, GET /models)."""
    providers, models = {}, []
    for provider in PROVIDER_ORDER:
        rows = avail.lists.get(provider)
        last = max((r.get('last_seen') or '' for r in (rows or {}).values()), default='') or None
        providers[provider] = {'name': PROVIDER_NAMES[provider], 'connected': bool(avail.keys.get(provider)),
                               'list_read_at': last, 'listed': rows is not None}
        if rows is None:
            for model in avail.models_of(provider):
                models.append(model_view(model, avail))
            continue
        for model, row in sorted(rows.items()):
            models.append(model_view(model, avail, status=row['status'], row=row))
    return {'providers': providers, 'models': models, 'local_models': local_view(avail)}
