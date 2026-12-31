"""The model router's API: the provider model lists, the local model, the request log. The chat's model
and every model setting people choose are routers/models.py.

    GET    /ai/models                         every member: each provider's current models for this business
                                              (read again first when the list is older than a day), may I change
    POST   /ai/models/refresh                 owners and admins: read every provider's model list now
    GET    /ai/requests?limit=&offset=        every member: the request log, newest first, paged

Which model runs each kind of work is the one setting's (routers/models.py writes it,
services/ai/selection.py reads it where the work starts). A model named by the caller is never trusted.

Every route is a workspace route (services/auth.py): the person's token is the database credential, so
the row rules decide what is read and written; the request log and the model lists are written only by
the server functions (LEDGER_FUNCTIONS). A model that cannot run answers 409 with code model_unavailable,
the model, the reason and the models that can run; nothing is sent to a provider then.
"""
from __future__ import annotations

import asyncio
import time
import logging
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from services.ai import model_lists, router as ai_router
from services.ai.errors import AuthenticationError, PermissionDeniedError, ProviderError
from services.refusals import Refused
from services.auth import Principal, current_principal, current_user, require_role
from services.locale_defaults import PROVIDER_CURRENCY      # providers bill in their own currency

logger = logging.getLogger(__name__)
router = APIRouter(prefix='/ai', tags=['ai-models'])
admin_only = require_role('admin')
DB_REFUSED = 'Refused by the database: only an owner or admin of this business can change this'


def _refused(exc: Exception) -> bool:
    return getattr(exc, 'code', None) == '42501' or 'row-level security' in str(exc)


async def _view(workspace: str, who: Principal, *, refreshed: dict | None = None) -> dict:
    avail = await ai_router.availability(workspace)
    view = ai_router.picker(avail)
    view['can_change'] = who.has_role('admin')
    view['cost_currency'] = PROVIDER_CURRENCY
    # the caller's own local model exists (shown to them only; a demoted person sees the block to remove it)
    view['local_saved'] = avail.local is not None
    if refreshed is not None:
        view['refresh'] = {p: {k: v for k, v in r.items() if k in ('ok', 'error', 'models', 'new', 'retired', 'back')}
                           for p, r in (refreshed.get('providers') or {}).items()}
    return view


@router.get('/models')
async def models(refresh: bool = False, workspace: str = Depends(current_user),
                 who: Principal = Depends(current_principal)):
    """The picker. A provider's list older than a day (or never read) is read again first, so the picker
    stays current even before the daily job runs."""
    avail = await ai_router.availability(workspace)
    stale = model_lists.stale_providers(avail)
    refreshed = None
    if stale or (refresh and who.has_role('admin')):
        try:
            refreshed = await asyncio.wait_for(model_lists.refresh(workspace, providers=None if refresh else stale),
                                               timeout=30)
        except asyncio.TimeoutError:
            refreshed = {'providers': {p: {'ok': False, 'error': 'the provider took too long'} for p in stale}}
    return await _view(workspace, who, refreshed=refreshed)


@router.post('/models/refresh', dependencies=[Depends(admin_only)])
async def refresh_models(workspace: str = Depends(current_user), who: Principal = Depends(current_principal)):
    report = await model_lists.refresh(workspace)
    return await _view(workspace, who, refreshed=report)


def _check_line(workspace: str, person: str | None, setup) -> dict | None:
    """The check of this person's model in one small piece for every screen: running (n of total, time left), or how
    the last one ended (done with its verdict, failed with why, stopped), or interrupted by a restart. None when there is
    nothing to say. The run is keyed by its start time: a screen that has shown its notice does not show it again."""
    from services.ai import local_check
    run = local_check.last(workspace, person) if person else None
    if run is None:
        if setup.check_run and setup.check_run.get('model') == setup.model:
            return {'state': 'interrupted', 'model': setup.model, 'id': setup.check_run.get('started')}
        return None
    if run.ready.model != setup.model:
        return None
    out = {'state': run.state, 'n': run.n, 'total': run.total, 'left_seconds': run.left_seconds(), 'model': run.ready.model,
           'id': run.started, 'reason': run.reason}
    if run.summary:
        out['passed'] = bool(run.summary.get('passed'))
        out['labelled'], out['of'] = run.summary.get('labelled'), run.summary.get('total')
    return out


async def compute_state(workspace: str, person_id: str | None, admin: bool) -> dict:
    """The one state of a business's AI: works, no_key, key_rejected, no_credit or not_tried, worked out from the
    key names held, the last bad word of each provider (services/ai/health.py) and the person's own local model. Never a paid
    call, never a key value. `can_add_key`: this person may add one (owners and admins)."""
    from services.ai import health, state as ai_state_mod, local_models
    try:
        held = await asyncio.to_thread(ai_router._held_keys, workspace)
    except ai_router.KeysUnread as exc:         # the screen keeps the last state it was told
        raise Refused(exc.status, exc.code, '') from None
    names = {ai_router.KEY_NAMES[p] for p, on in held.items() if on}
    rows = await asyncio.to_thread(health.read_rows, workspace)
    failures = {p: r['state'] for p, r in rows.items()}
    local_mode, local_model, check = None, None, None
    if local_models.self_hosted():
        setup = await asyncio.to_thread(local_models.setup_of, workspace, person_id)
        if setup is not None and setup.model and setup.allowed:          # a person who is no admin any more has none that answers
            check = _check_line(workspace, person_id, setup)
            # No lock. Whether it answers is the person's own switch
            local_mode = 'full' if setup.chat_on else 'talk_only'
            local_model = setup.model
    out = ai_state_mod.business_state(names, failures, local_passed=local_mode == 'full')
    out['can_add_key'] = admin
    out['local_only'] = local_mode == 'full' and not names
    out['local'] = {'mode': local_mode, 'model': local_model} if local_mode else None
    # What a real call said of each key held (never a value): ok with its time, a bad word, or untested
    out['keys'] = {p: ({'state': rows[p]['state'], 'checked_at': rows[p].get('at')} if p in rows else {'state': 'untested', 'checked_at': None})
                   for p, name in ai_router.KEY_NAMES.items() if name in names}
    out['check'] = check              # the check of the person's model as every screen shows it (the activity row, the notice)
    return out


@router.post('/keys/{provider}/test', dependencies=[Depends(admin_only)])
async def test_key(provider: Literal['anthropic', 'openai', 'google'], workspace: str = Depends(current_user)):
    """One real, smallest call with the provider's cheapest ready model (services/ai/key_trial.py); the word is stored and
    returned. Owner and admin only, as the keys are."""
    from services.ai import key_trial
    return await key_trial.run(workspace, provider)


@router.get('/state')
async def ai_state(workspace: str = Depends(current_user), who: Principal = Depends(current_principal)):
    return await compute_state(workspace, who.person_id, who.has_role('admin'))


# ------------------------------------------------------------------ a model on the owner's own computer

KEY_WANTED = 'key_wanted'         # the server answers, and not without its key


class LocalAddressIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    address: str = Field(min_length=1, max_length=300)
    key: Any = None               # of the server at this very address; untyped for the reason of LocalKeyIn


class LocalIn(LocalAddressIn):
    model: str | None = Field(default=None, max_length=120)       # local_models.MODEL_ID_MAX


class LocalTestIn(BaseModel):
    """Test runs only on the caller's own saved model: no address or model in the body."""
    model_config = ConfigDict(extra='forbid')


class LocalSwitchIn(BaseModel):
    """The two switches of the Local model block (either or both); the person's own, never anyone else's."""
    model_config = ConfigDict(extra='forbid')
    chat_on: bool | None = None
    cloud_fallback: bool | None = None


def _check_view(workspace: str, setup) -> dict:
    """The check as the Local model block shows it: the run in progress (n of 30), the stored result of this exact model
    and Kalmex's minimum as data (the 30 cases are advice, never a lock). Plain data; the screen words it."""
    from services.ai import local_check, local_models
    person = local_models.requesting_person()
    out = {'total': len(local_check.data()['cases']), 'version': local_check.cases_version(), 'state': 'idle', 'n': 0,
           'reason': None, 'left_seconds': None, 'result': None, 'tested': local_models.tested_view(setup.model if setup else '')}
    if setup is None or not setup.model or not person:
        return out
    run = local_check.last(workspace, person)
    if run is not None and run.ready.model == setup.model and run.state in ('running', 'failed', 'stopped'):
        out.update(state=run.state, n=run.n, reason=run.reason, left_seconds=run.left_seconds(),
                   id=run.started, elapsed=round((run.ended or time.time()) - run.started))
    elif run is None and setup.check_run and setup.check_run.get('model') == setup.model:
        out.update(state='interrupted', id=setup.check_run.get('started'))          # Kalmex was restarted while the check ran: nothing of it is left
    got = setup.passed
    if got and got.get('model') == setup.model:
        out['result'] = {'date': got.get('date'), 'version': got.get('version'), 'passed': bool(got.get('passed')),
                         'summary': got.get('summary'),
                         'cases': [{k: c.get(k) for k in ('id', 'group', 'expected', 'got', 'valid', 'labelled', 'why')}
                                   for c in got.get('cases') or ()]}
    return out


def _local_state(workspace: str) -> dict:
    """The caller's OWN local model in this business: never anyone else's."""
    from services.ai import local_models
    from services.ai import local_guide
    from routers.models import others_kept
    setup = local_models.setup_of(workspace)
    return {'capabilities': local_guide.window(setup, workspace, local_models.requesting_person()), 'self_hosted': local_models.self_hosted(), 'default_address': local_models.DEFAULT_ADDRESS,
            'address': setup.address if setup else '', 'model': (setup.model if setup else '') or '',
            'name': ai_router.display_name(setup.model) if setup and setup.model else '',
            'saved': setup is not None,
            'chat_on': bool(setup and setup.chat_on),
            # earlier chats keep the model that answered them: "Everything" says so while there are any
            'others': bool(setup and setup.chat_on) and others_kept(workspace, local_models.requesting_person()), 'cloud_fallback': bool(setup and setup.cloud_fallback),
            'check': _check_view(workspace, setup),
            # The role is checked on every request; a demoted person keeps the row but it serves nothing
            'allowed': local_models.may_set_up(),
            'key_set': bool(setup) and local_models.key_set(workspace)}       # never the key itself


@router.get('/local')
async def local_state(workspace: str = Depends(current_user)):
    """The Local model block: the caller's own address (the default when none is saved), the chosen model,
    self-hosted or not, whether their role still allows it, whether their key is set. Every member reads their own;
setting one up stays with owners and admins."""
    return await asyncio.to_thread(_local_state, workspace)


@router.delete('/local')
async def local_remove(workspace: str = Depends(current_user)):
    """Remove the caller's own local model and its key. Every role may: it is theirs (a demoted person too)."""
    from services.ai import local_models
    await asyncio.to_thread(local_models.remove, workspace)
    return await asyncio.to_thread(_local_state, workspace)


class LocalKeyIn(BaseModel):
    """The key arrives untyped on purpose: a validation error must never echo it back (FastAPI's 422 carries the
    input), so the handler checks it and answers with a code only."""
    model_config = ConfigDict(extra='forbid')
    key: Any = None


@router.put('/local/key', dependencies=[Depends(admin_only)])
async def local_key_save(body: LocalKeyIn, workspace: str = Depends(current_user)):
    """Store the caller's own key of their local server, write-only: the answer says only that it is set."""
    await _store_key(workspace, body.key)
    return await asyncio.to_thread(_local_state, workspace)


async def _store_key(workspace: str, key: Any) -> None:
    from services.ai import local_models
    try:
        await asyncio.to_thread(local_models.set_key, workspace, key)
    except local_models.KeyRefused as exc:
        raise Refused(422 if exc.code != 'not_set_up' else 409, f'key_{exc.code}', 'The key was not stored.')
    except Exception as exc:  # noqa: BLE001
        if _refused(exc):
            raise Refused(403, 'business_admin_required', DB_REFUSED) from None
        logger.warning('a local model key was not stored (%s)', type(exc).__name__)
        raise Refused(503, 'key_not_stored', 'The key was not stored.')


@router.delete('/local/key')
async def local_key_remove(workspace: str = Depends(current_user)):
    """Remove the caller's own key. Every role may: it is theirs."""
    from services.ai import local_models
    await asyncio.to_thread(local_models.remove_key, workspace)
    return await asyncio.to_thread(_local_state, workspace)


@router.post('/local/detect', dependencies=[Depends(admin_only)])
async def local_detect(body: LocalAddressIn, workspace: str = Depends(current_user)):
    """Detect: the server at the address and its models (offered by default, other models, cloud ones left out);
    at the default address with nothing there, Docker's address for the host is tried second. A server that wants a key
    says so (state `key`)."""
    from services.ai import local_models
    address = body.address.strip()
    return await local_models.detect_defaults(address, key=await _key_for(workspace, address, body.key))


async def _key_for(workspace: str, address: str, given: Any) -> str:
    """The key to ask the server at this address with: the one given with the address, else the stored one when it was given
    for this address, else none."""
    from services.ai import local_models
    if given is not None:
        try:
            return local_models.readable_key(given)
        except local_models.KeyRefused as exc:
            raise Refused(422, f'key_{exc.code}', 'The key was not used.') from None

    def stored():
        setup = local_models.setup_of(workspace)
        return local_models._key(workspace) if setup and setup.address == address.rstrip('/') else ''
    return await asyncio.to_thread(stored)


@router.post('/local/test', dependencies=[Depends(admin_only)])
async def local_test(body: LocalTestIn | None = None, workspace: str = Depends(current_user)):
    """Test: one short fixed request to the caller's own saved model, streamed; its reply, the time to the first
    word, the speed. One usage ledger row at 0 USD, written before anything is sent."""
    from services.ai import local_models
    setup = await asyncio.to_thread(local_models.setup_of, workspace)
    if setup is None or not setup.model:
        raise Refused(409, 'not_set_up', 'Choose a model on your computer first.')
    try:
        from services.ai import local_guide
        person = local_models.requesting_person()
        if not person or not setup.allowed or not local_models.self_hosted():
            raise Refused(409, 'not_set_up', 'Choose a model on your computer first.')
        seen = await asyncio.to_thread(local_models.facts_of, setup, workspace, person, refresh=True)
        if seen.locked:
            raise Refused(409, KEY_WANTED, 'The server at this address wants its key.')
        if not seen.reachable or not seen.lists(setup.model):
            raise Refused(409, 'local_failed', 'The model on this computer did not answer.')
        ready = local_models.Ready(setup, seen, str(workspace), str(person))
        # A model that thinks sometimes thinks until its limit and brings no word (1 of 6, qwen3.5:9b, 26 Dec 2026; the other five were
        # right). That says nothing about what it can do, so it is asked once more
        for _ in range(2):
            result = await local_models.test(setup.address, setup.model, workspace_id=workspace, probe=local_guide.probe_text())
            if result['reply'].strip():
                break
        measurement = local_guide.measured(ready, result['reply'], result['seconds'])
        await asyncio.to_thread(local_guide.save_measurement, ready, measurement)
        return result
    except local_models.Refused as exc:
        raise Refused(409, exc.code, 'The local model request was refused')
    except local_models.LedgerUnavailable:
        raise Refused(503, 'ledger_unavailable', 'The usage ledger could not be written, so nothing was sent.')
    except (AuthenticationError, PermissionDeniedError):         # it lists its models to everybody and answers nobody without its key
        raise Refused(409, KEY_WANTED, 'The server at this address wants its key.') from None
    except ProviderError as exc:
        raise Refused(502, 'local_failed', f'The model on this computer did not answer ({exc.kind}).')


@router.post('/local/check', dependencies=[Depends(admin_only)])
async def local_check_start(workspace: str = Depends(current_user)):
    """Start the check of the caller's own model (30 cases, in the background, one at a time per person: a second
    start returns the one running). Nothing is written to any chat or work."""
    from services.ai import local_check, local_models
    person = local_models.requesting_person()
    setup = await asyncio.to_thread(local_models.setup_of, workspace)
    if not person or setup is None or not setup.model or not setup.allowed or not local_models.self_hosted():
        raise Refused(409, 'not_set_up', 'Set up a model on your computer first')
    seen = await asyncio.to_thread(local_models.facts_of, setup, workspace, person, refresh=True)
    if not seen.reachable or not seen.lists(setup.model):
        raise Refused(409, 'local_unreachable', 'The model on this computer did not answer')
    local_check.start(workspace, person, local_models.Ready(setup, seen, str(workspace), person))
    return await asyncio.to_thread(_local_state, workspace)


@router.delete('/local/check', dependencies=[Depends(admin_only)])
async def local_check_stop(workspace: str = Depends(current_user)):
    from services.ai import local_check, local_models
    person = local_models.requesting_person()
    if person:
        local_check.stop(workspace, person)
        await asyncio.sleep(0)
    return await asyncio.to_thread(_local_state, workspace)


@router.put('/local/switch', dependencies=[Depends(admin_only)])
async def local_switch(body: LocalSwitchIn, workspace: str = Depends(current_user)):
    """Use the model for my chats (only while the check of this exact model stands) and the cloud fallback box."""
    from services.ai import local_models
    try:
        await asyncio.to_thread(local_models.set_switch, workspace, chat_on=body.chat_on,
                                cloud_fallback=body.cloud_fallback)
        if body.chat_on is not None:
            from routers.models import picks_follow_the_switch
            await asyncio.to_thread(picks_follow_the_switch, workspace, local_models.requesting_person(), body.chat_on)
    except local_models.Refused as exc:
        raise Refused(409, exc.code, 'The local model request was refused')
    return await asyncio.to_thread(_local_state, workspace)


@router.put('/local', dependencies=[Depends(admin_only)])
async def local_save(body: LocalIn, workspace: str = Depends(current_user), who: Principal = Depends(current_principal)):
    """Save the address and the model chosen from the server's own list (a model it does not list, or one marked
    cloud, is refused), with the key given for this address, if any. Another address ends the key of the old one."""
    from services.ai import local_models
    address = body.address.strip()
    try:
        await asyncio.to_thread(local_models.check_address, address)
    except local_models.Refused as exc:
        raise Refused(409, exc.code, 'The local model request was refused')
    model = (body.model or '').strip()
    key = await _key_for(workspace, address, body.key)
    if model:
        if local_models.is_cloud(model):
            raise Refused(409, 'cloud', 'A cloud model is not a model on your own computer.')
        found = await local_models.detect(address, key=key)
        names = {m['id'] for m in found.get('models', []) + found.get('other', [])}
        if found.get('state') == 'key':
            raise Refused(409, KEY_WANTED, 'The server at this address wants its key, so the model was not saved.')
        if found.get('state') != 'found':
            raise Refused(409, 'nothing_found', 'Nothing answered at this address, so the model was not saved.')
        if local_models.model_view(model)['id'] not in names:
            raise Refused(409, 'not_on_this_computer', 'This model is not on the server at this address.')
    try:
        await asyncio.to_thread(local_models.save, workspace, address, model, getattr(who, 'person_id', None))
    except Exception as exc:  # noqa: BLE001
        if _refused(exc):
            raise Refused(403, 'business_admin_required', DB_REFUSED) from None
        raise
    if body.key is not None:
        await _store_key(workspace, key)
    if model:
        await asyncio.to_thread(_on_when_alone, workspace, getattr(who, 'person_id', None))
    return await asyncio.to_thread(_local_state, workspace)


def _on_when_alone(workspace: str, person: str | None) -> None:
    """An own model picked where no company's key is held answers at once: nothing else could. It stayed off, so whoever chose it in the first
    setup was told at their first message that Kalmex has no AI key (a stranger's walk through a fresh installation, 27 Dec 2026)."""
    from routers.models import picks_follow_the_switch
    from services.ai import local_models
    try:
        if any(ai_router._held_keys(workspace).values()):
            return                                                  # with a key the person says which one answers
        local_models.set_switch(workspace, chat_on=True, person_id=person)
        picks_follow_the_switch(workspace, person or local_models.requesting_person(), True)
    except (ai_router.KeysUnread, local_models.Refused):
        logger.info('an own model was saved and not switched on')


@router.get('/requests')
async def requests(limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0, le=100_000),
                   workspace: str = Depends(current_user)):
    """Existing clients get the same caller-filtered charges as Usage, never a second log."""
    from services.registry.reads import costs_charges
    from services.supabase_client import get_supabase
    from services.usage.ledger import caller_sees_figures

    rows, more = await asyncio.to_thread(costs_charges, get_supabase(), workspace, 'rows',
                                         offset=offset, limit=limit)
    columns = ('id', 'feature', 'model', 'status', 'cost_usd', 'basis', 'estimate_usd')
    items = [{**{k: row.get(k) for k in columns}, 'created_at': row['reserved_at']} for row in rows]
    return {'items': items, 'next_offset': offset + limit if more else None,
            'cost_currency': PROVIDER_CURRENCY, 'scope': 'business' if caller_sees_figures() else 'member'}
