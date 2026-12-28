"""The Facts window's API (feature 3.2, S15 rebuilt on the agent runtime): the facts a person may see with their
origin, corrections, forgetting and confirming.

    GET    /facts?view=all|business|mine|shared|waiting   the facts, each with its origin (the words, the message, when,
                                              who) and what the person may do with it
    GET    /facts/{fact_id}                   one fact, its origin and its history (earlier values)
    POST   /facts/{fact_id}/correct           {"value", "valid_from"?, "valid_until"?}: a new value replaces it (a
                                              member's correction of the owner's value waits for the owner)
    POST   /facts/{fact_id}/forget            hides the fact until restored
    POST   /facts/{fact_id}/restore           restore, optionally replacing a conflicting active id
    POST   /facts/{fact_id}/erase             removes the fact and its earlier values for good: a business fact by an owner or
                                              admin only, a personal one by its person. The stater's own forget
                                              removes their source message. Records proven exchanges for model hiding.
                                              A failed forget returns 500 forget_failed; an expiry returns 409.
    POST   /facts/{fact_id}/confirm           owners and admins: a statement that waits replaces the value in force

The current chat and the Facts window use the same fact store. The window can list, correct and forget recorded facts.
Every route is scoped to the workspace: the person's token is the
database credential, so the row rules decide what is read and the guarded functions decide what changes.
"""
from __future__ import annotations
from services.refusals import Refused

import asyncio
import logging
from datetime import date

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from services.auth import Principal, current_principal, require_role

logger = logging.getLogger(__name__)
router = APIRouter(prefix='/facts', tags=['facts'])
admin_only = require_role('admin')
VIEWS = ('all', 'business', 'mine', 'shared', 'waiting')


class Correction(BaseModel):
    model_config = ConfigDict(extra='forbid')
    value: str = Field(min_length=1, max_length=2000)
    valid_from: date | None = None
    valid_until: date | None = None


def _db():
    from services.supabase_client import get_supabase
    return get_supabase()


def _viewer(who: Principal):
    from services.stated_facts.store import Viewer
    return Viewer(str(who.workspace_id), str(who.person_id), who.role or 'member',
                  (who.email or '').split('@', 1)[0])


_NOT_FOUND = ('not found in this business', 'workspace access denied', 'sign in first', 'not in this workspace',
              'does not exist', 'fact_not_found')


from services.chat_outcome import unavailable  # noqa: E402 - a fact of a chat is a chat item


def _not_found(exc: Exception) -> bool:
    """A refusal by the guards or the function (another business, no such fact): answered as not found. Any other
    error is a real failure and is not dressed up as one."""
    text = str(getattr(exc, 'message', '') or exc).lower()
    return any(m in text for m in _NOT_FOUND)


def _shape(r: dict, who: Principal, threads_mine: set, today: date, history_ids: dict | None = None) -> dict:
    from services.stated_facts.store import timing
    mine = r.get('scope') == 'personal' and str(r.get('person_id')) == str(who.person_id)
    stated_by_me = str(r.get('stated_by') or '') == str(who.person_id)
    can_change = mine if r.get('scope') == 'personal' else (who.has_role('admin') or stated_by_me)
    prev = (history_ids or {}).get(str(r.get('replaces_id') or ''))
    return {
        'id': r['id'], 'scope': r['scope'], 'shared': bool(r.get('shared')), 'mine': mine,
        'person_name': r.get('stated_by_name') if r.get('scope') == 'personal' else None,
        'subject': r['subject'], 'label': r['label'], 'value': r['value'], 'category': r.get('category'),
        'valid_from': r.get('valid_from'), 'valid_until': r.get('valid_until'),
        'in_force': timing(r, today) if r.get('status') == 'active' else 'no',
        'status': r['status'], 'forgotten_at': r.get('forgotten_at'), 'forgotten_by': r.get('forgotten_by'), 'unconfirmed_reason': r.get('unconfirmed_reason'),
        'forgotten_by_me': str(r.get('forgotten_by')) == str(who.person_id),
        'origin': {
            'kind': r.get('source_kind'), 'quote': r.get('source_quote'), 'said_at': r.get('stated_at'),
            'by': {'id': r.get('stated_by'), 'name': r.get('stated_by_name') or '', 'role': r.get('stated_by_role')},
            'thread_id': r.get('source_thread_id') if str(r.get('source_thread_id')) in threads_mine else None,
            'turn_id': r.get('source_turn_id') if str(r.get('source_thread_id')) in threads_mine else None,
            'in_my_chat': str(r.get('source_thread_id')) in threads_mine,
            'confirmed_at': r.get('confirmed_at'),
        },
        'corrects': ({'said_at': prev.get('stated_at'), 'by_name': prev.get('stated_by_name') or ''} if prev else None),
        'can_change': bool(can_change and r.get('status') in ('active', 'unconfirmed', 'forgotten')),
        # for good: its words leave every chat of the business, so a member's own business fact is not theirs to erase
        'can_erase': bool(can_change and (mine or who.has_role('admin'))
                          and r.get('status') in ('active', 'unconfirmed', 'forgotten')),
        'can_restore': bool(can_change and r.get('status') == 'forgotten'
                            and (not r.get('forgotten_reason') or who.has_role('admin'))),
        'can_confirm': bool(r.get('status') == 'unconfirmed' and who.has_role('admin')),
    }


def _my_threads(who: Principal) -> set:
    rows = (_db().rpc('kalmex_chat_session_list', {'p_user': who.workspace_id}).select('id').eq('user_id', who.workspace_id)
            .eq('author_id', who.person_id).limit(5000).execute().data or [])
    return {str(r['id']) for r in rows}


def _snapshot(who: Principal):
    """The window's one business snapshot for this request, read with the person's own
    client: its today decides which facts are in force or ended, the same day the chat and the work are told."""
    from services import business_context
    return business_context.read(_db(), who.workspace_id)


@router.get('')
async def list_facts(view: str = Query(default='all'), limit: int = Query(default=300, ge=1, le=1000),
                     offset: int = Query(default=0, ge=0, le=100000), who: Principal = Depends(current_principal)):
    if view not in VIEWS:
        raise Refused(422, 'request_invalid', f"view: one of {', '.join(VIEWS)}")
    from services.registry import reads
    from services.stated_facts import mode, store

    def read():
        rows = store.read(_db(), _viewer(who), statuses=store.REVIEW)
        return rows, _my_threads(who)
    rows, threads = await asyncio.to_thread(read)
    cut = rows.cut
    today = (await asyncio.to_thread(_snapshot, who)).today()
    rules = await asyncio.to_thread(reads.settings_answer_rules, _db(), who.workspace_id, 'list',
                                    who=who, rows=rows, today=today)
    by_id = {str(r['id']): r for r in rows}
    rows = [r for r in rows if r['status'] in ('active', 'unconfirmed', 'forgotten')]
    if view == 'business':
        rows = [r for r in rows if r['scope'] == 'business' and r['status'] in ('active', 'forgotten')]
    elif view == 'mine':
        rows = [r for r in rows if r['scope'] == 'personal' and str(r.get('person_id')) == str(who.person_id)]
    elif view == 'shared':
        rows = [r for r in rows if r['scope'] == 'personal' and str(r.get('person_id')) != str(who.person_id)]
    elif view == 'waiting':
        rows = [r for r in rows if r['status'] == 'unconfirmed']
    rows.sort(key=lambda r: (r['scope'], str(r.get('label') or '').lower(), str(r.get('stated_at') or '')))
    page = rows[offset:offset + limit]
    return {'facts': [_shape(r, who, threads, today, by_id) for r in page], 'total': len(rows), 'cut': cut,
            'next_offset': offset + limit if offset + limit < len(rows) else None,
            'mode': mode(who.workspace_id),
            'can_confirm': who.has_role('admin'), 'today': today.isoformat(), 'answer_rules': rules.get('rows', [])}


@router.get('/{fact_id}')
async def one_fact(fact_id: str, who: Principal = Depends(current_principal), copies: bool = False, preview: bool = False):
    from services.stated_facts import store

    if preview:
        from services.stated_facts.forget import preview as erase_preview
        try:
            return await asyncio.to_thread(erase_preview, _db(), who.workspace_id, fact_id)
        except Exception:
            raise unavailable()

    if copies:
        from services.stated_facts import trail
        try:
            return await asyncio.to_thread(trail.copies, _db(), who.workspace_id, [fact_id])
        except Exception as exc:
            if 'fact_forget_role' in str(exc):
                raise Refused(403, 'role_required', 'Unavailable')
            raise unavailable()

    def read():
        client, viewer = _db(), _viewer(who)
        matches = store.by_ids(client, viewer, [fact_id], statuses=store.REVIEW)
        if not matches:
            return None, [], set()
        row = matches[0]
        rows = store.read(client, viewer, subject=row['subject'], statuses=store.REVIEW)
        history = [h for h in rows if h['scope'] == row['scope']
                   and str(h.get('person_id')) == str(row.get('person_id'))][:200]
        return row, history, _my_threads(who)
    row, history, threads = await asyncio.to_thread(read)
    if row is None:
        raise unavailable()
    today = (await asyncio.to_thread(_snapshot, who)).today()
    by_id = {str(h['id']): h for h in history}
    return {**_shape(row, who, threads, today, by_id),
            'history': [_shape(h, who, threads, today) for h in history if h['id'] != row['id']]}


@router.post('/{fact_id}/correct')
async def correct(fact_id: str, body: Correction, who: Principal = Depends(current_principal)):
    params = {'p_user': who.workspace_id, 'p_fact': fact_id, 'p_value': body.value.strip(),
              'p_valid_from': body.valid_from.isoformat() if body.valid_from else None,
              'p_valid_until': body.valid_until.isoformat() if body.valid_until else None}
    try:
        new_id = await asyncio.to_thread(lambda: _db().rpc('kalmex_fact_correct', params).execute().data)
    except Exception as exc:  # noqa: BLE001
        if 'fact_not_in_force' in str(exc):
            raise Refused(409, 'request_conflict', 'Only a fact in force can be corrected')
        if _not_found(exc):
            raise unavailable()
        raise Refused(422, 'request_invalid', str(getattr(exc, 'message', '') or 'The correction was refused')[:200])
    return await one_fact(str(new_id), who)


class Restore(BaseModel):
    model_config = ConfigDict(extra='forbid')
    replace: str | None = None


def _change_error(exc):
    if 'fact_forget_role' in str(exc):
        raise Refused(403, 'role_required', 'Unavailable')
    if _not_found(exc):
        raise unavailable()
    raise Refused(409, 'request_conflict', 'Fact change unavailable')


@router.post('/{fact_id}/restore')
async def restore(fact_id: str, body: Restore | None = None, who: Principal = Depends(current_principal)):
    params = {'p_user': who.workspace_id, 'p_person': who.person_id, 'p_fact': fact_id,
              'p_replace': body.replace if body else None}
    try:
        from services.stated_facts.forget import change
        return await change(_db(), 'kalmex_fact_restore', params)
    except Exception as exc:
        if 'fact_restore_conflict' in str(exc) and getattr(exc, 'details', None):
            return {'conflict': exc.details}
        _change_error(exc)


@router.post('/{fact_id}/forget')
async def forget(fact_id: str, who: Principal = Depends(current_principal)):
    from services.stated_facts.forget import forget_soft
    try:
        return await forget_soft(_db(), who.workspace_id, who.person_id, [fact_id])
    except Exception as exc:
        _change_error(exc)


class Erase(BaseModel):
    mark: str = Field(pattern='^[a-f0-9]{64}$')


@router.post('/{fact_id}/erase')
async def erase(fact_id: str, body: Erase | None = None, who: Principal = Depends(current_principal)):
    from services.stated_facts import forget as one_forget
    try:
        out = await one_forget.forget_fact(_db(), str(who.workspace_id), str(who.person_id), fact_id,
                                           body.mark if body else None)
    except one_forget.ForgetLimited:
        raise Refused(429, 'rate_limited', 'Too many forgets in an hour. Try again later.', headers={'Retry-After': '600'})
    except Exception as exc:  # noqa: BLE001
        if 'fact_forget_role' in str(exc):
            raise Refused(403, 'role_required', 'Only an owner or admin can delete a business fact for good')
        if _not_found(exc):
            raise unavailable()
        # anything else rolled the whole forget back: say so plainly (never "not found", never "removed")
        logger.error('a forget from the Facts window failed: %s', type(exc).__name__)
        raise Refused(500, 'forget_failed', {'code': 'forget_failed', 'detail': 'The forget could not be completed, so nothing was removed. Try again.'})
    if (out or {}).get('code') == 'forget_expired':
        raise Refused(409, out['code'], {'code': out['code'], 'detail': out['detail']})
    return out


@router.post('/{fact_id}/confirm', dependencies=[Depends(admin_only)])
async def confirm(fact_id: str, who: Principal = Depends(current_principal)):
    try:
        new_id = await asyncio.to_thread(lambda: _db().rpc('kalmex_fact_confirm', {'p_user': who.workspace_id,
                                                                                   'p_fact': fact_id}).execute().data)
    except Exception as exc:  # noqa: BLE001
        if 'fact_not_waiting' in str(exc):
            raise Refused(409, 'request_conflict', 'This fact does not wait for a confirmation')
        if _not_found(exc):
            raise unavailable()
        raise
    return await one_fact(str(new_id), who)
