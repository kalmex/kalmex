"""The signed-in person's businesses.

One workspace per business. A person may belong to several with one login and switch between them
on screen (POST /workspaces/switch, or the X-Kalmex-Workspace header on every call) or by a spoken
or typed command (POST /workspaces/command). Every change goes through a database function that
checks the caller's role with the caller's own token (supabase/migrations/20261023000000_workspaces.sql).

    GET    /account/me                                   who I am, my businesses, the active one
    GET    /workspaces                                   my businesses with my role in each
    POST   /workspaces                {name}             create a business (I become its owner)
    POST   /workspaces/switch         {workspace_id}     make it my active business
    POST   /workspaces/command        {text}             'switch to the padel club'
    GET    /workspaces/{id}                              the active business
    PATCH  /workspaces/{id}           {name}             rename (admin)
    DELETE /workspaces/{id}           {name}             the owner deletes the business, its name typed as confirmation;
                                                        every member loses it at once, restorable for 30 days;
                                                        a person's last business is refused (409, code last_business)
    GET    /workspaces/deleted                           my deleted businesses that can still be restored (owner)
    POST   /workspaces/{id}/restore                      the owner brings one back; if its name is taken it is
                                                        labelled "(restored)", so a name never blocks a restore

The {id} routes act on the ACTIVE workspace only: an id that is not the active one is refused (403),
so a screen can never change a business other than the one it shows.
"""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from services.refusals import Refused
from services.auth import Principal, current_principal
from services.supabase_client import get_supabase
from services import workspace_switch

logger = logging.getLogger(__name__)
router = APIRouter(tags=['workspaces'])

_ERRORS = {'42501': 403, 'P0002': 404, '23505': 409, '23514': 409, '22023': 422, '54000': 429}
_REFUSAL_CODES = json.loads(Path(__file__).with_name('workspace_refusal_codes.json').read_text(encoding='utf-8'))

class NameBody(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str = Field(min_length=1, max_length=80)


class CreateBody(NameBody):
    # the business named at sign-up: made once, however many tabs or retries ask (feedback item 21)
    first: bool = False
    """A new business, with the starting settings the web app suggests (the browser's time zone and
    language; feature 1.3). Anything left out, or a value the backend does not know, is the neutral default
    (named in the answer's `skipped`); the owner changes it later. A malformed body (a value that is not text,
    or too long) is refused with 422."""
    timezone: str | None = Field(default=None, max_length=64)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    language: str | None = Field(default=None, max_length=5)
    country: str | None = Field(default=None, min_length=2, max_length=2)
    week_start: str | None = Field(default=None, max_length=16)


class SwitchBody(BaseModel):
    model_config = ConfigDict(extra='forbid')
    workspace_id: UUID


class CommandBody(BaseModel):
    model_config = ConfigDict(extra='forbid')
    text: str = Field(min_length=1, max_length=200)


async def _rpc(fn: str, params: dict):
    try:
        return await asyncio.to_thread(lambda: get_supabase().rpc(fn, params).execute().data)
    except Exception as exc:  # postgrest.APIError carries the database error code
        code = getattr(exc, 'code', None) or ''
        status = _ERRORS.get(str(code))
        if not status:
            raise Refused(503, 'business_request_refused', 'The business request could not be completed') from None
        mapped = _REFUSAL_CODES.get(fn, {}).get(str(code))
        if isinstance(mapped, dict):
            mapped = mapped.get(getattr(exc, 'details', None))
        raise Refused(status, mapped or 'business_request_refused', 'The business request was refused') from None


def _active(workspace_id: UUID, who: Principal) -> str:
    if str(workspace_id) != who.workspace_id:
        raise Refused(403, 'business_switch_first', 'Switch to this business first')
    return who.workspace_id


async def _my_workspaces() -> list[dict]:
    return await _rpc('kalmex_list_workspaces', {}) or []


async def _live_after(who: Principal) -> int | None:
    from services.live import channel
    try:
        return await asyncio.to_thread(channel.newest_for, get_supabase(), who.workspace_id, who.person_id) if who.workspace_id else None
    except Exception as exc:  # noqa: BLE001 - the live line then starts from now
        logger.warning('live start not read (%s)', type(exc).__name__)
        return None


@router.get('/account/me')
async def me(who: Principal = Depends(current_principal)):
    from services.registry import reads
    live_after = await _live_after(who)           # first the number, then what it stands before: a change in between has a note above it
    mine = await _my_workspaces()
    return {'person_id': who.person_id, 'email': who.email,
            'active': ({'id': who.workspace_id, 'name': who.workspace_name, 'role': who.role}
                       if who.workspace_id else None),
            'live_after': live_after,             # every list the app reads comes after this: what changes from here on has a note
            'workspaces': mine, 'two_step': reads.settings_security(None, who.workspace_id, 'screen', who=who)}


@router.get('/workspaces')
async def list_workspaces(who: Principal = Depends(current_principal)):
    return {'workspaces': await _my_workspaces(), 'active': who.workspace_id}


@router.post('/workspaces', status_code=201)
async def create_workspace(body: CreateBody, who: Principal = Depends(current_principal)):
    # The business and its starting settings are made in one database call: both or neither. A suggestion never
    # blocks it: each is judged on its own, and one the backend does not know keeps its default and is named in
    # `skipped`. A write the database refuses rolls the business back and the caller gets the error
    # (supabase/migrations/20261118115800_*.sql).
    from services import workspace_settings
    columns, skipped = workspace_settings.starting_settings(
        body.model_dump(include=set(workspace_settings.STARTING)))
    made = await _rpc('kalmex_create_workspace_with_settings',
                      {'p_name': body.name, 'p_first': body.first, 'p_settings': columns})
    ws = str(made['id'])
    if not made.get('created'):
        # the person already had a business: that one, unchanged
        mine = {str(w['id']): w for w in await _my_workspaces()}
        found = mine.get(ws) or {}
        return {'id': ws, 'name': found.get('name') or body.name.strip(), 'role': found.get('role') or 'owner',
                'skipped': [], 'created': False}
    workspace_settings.forget(ws)
    return {'id': ws, 'name': body.name.strip(), 'role': 'owner', 'skipped': skipped, 'created': True}


async def _switch(workspace_id: str) -> dict:
    role = await _rpc('kalmex_use_workspace', {'p_workspace': workspace_id})
    mine = {str(w['id']): w for w in await _my_workspaces()}
    ws = mine.get(str(workspace_id)) or {}
    return {'id': str(workspace_id), 'name': ws.get('name'), 'role': role}


@router.get('/workspaces/deleted')
async def deleted_workspaces(who: Principal = Depends(current_principal)):
    return {'workspaces': await _rpc('kalmex_deleted_workspaces', {}) or []}


@router.delete('/workspaces/{workspace_id}')
async def delete_workspace(workspace_id: UUID, body: NameBody, who: Principal = Depends(current_principal)):
    """The owner deletes a business of theirs, the open one or another (the name typed as confirmation;
    feedback item 44: deleting lives in the business switcher's list). The database checks that the
    signed-in person owns THAT business and that the name matches; every member loses the business at
    once (their sockets close on the next check)."""
    if str(workspace_id) == who.workspace_id and not who.has_role('owner'):
        raise Refused(403, 'business_owner_required', 'Only an owner can delete a business')
    got = await _rpc('kalmex_delete_workspace', {'p_workspace': str(workspace_id), 'p_name': body.name})
    from services.brain import snapshot          # every member loses the business: its snapshots go too
    snapshot.business_ended(str(workspace_id))
    return got


@router.post('/workspaces/{workspace_id}/restore')
async def restore_workspace(workspace_id: UUID, who: Principal = Depends(current_principal)):
    """The owner brings a deleted business back (within 30 days); it opens next."""
    result = await _rpc('kalmex_restore_workspace', {'p_workspace': str(workspace_id)})
    return {**(result or {}), 'active': await _switch(str(workspace_id))}


@router.post('/workspaces/switch')
async def switch(body: SwitchBody, who: Principal = Depends(current_principal)):
    return {'active': await _switch(str(body.workspace_id))}


@router.post('/workspaces/command')
async def command(body: CommandBody, who: Principal = Depends(current_principal)):
    name = workspace_switch.parse(body.text)
    if not name:
        return {'handled': False}
    found = workspace_switch.pick(name, await _my_workspaces())
    if 'match' in found:
        active = await _switch(str(found['match']['id']))
        return {'handled': True, 'active': active, 'reply': f"Switched to {active['name']}."}
    if 'ambiguous' in found:
        options = [{'id': str(w['id']), 'name': w['name']} for w in found['ambiguous']]
        return {'handled': True, 'choices': options,
                'reply': 'Which one: ' + ' or '.join(o['name'] for o in options) + '?'}
    return {'handled': True, 'reply': f'You do not belong to a business called "{name}".'}


@router.get('/workspaces/{workspace_id}')
async def get_workspace(workspace_id: UUID, who: Principal = Depends(current_principal)):
    _active(workspace_id, who)
    return {'id': who.workspace_id, 'name': who.workspace_name, 'role': who.role}


@router.patch('/workspaces/{workspace_id}')
async def rename(workspace_id: UUID, body: NameBody, who: Principal = Depends(current_principal)):
    ws = _active(workspace_id, who)
    await _rpc('kalmex_rename_workspace', {'p_workspace': ws, 'p_name': body.name})
    return {'id': ws, 'name': body.name.strip()}
