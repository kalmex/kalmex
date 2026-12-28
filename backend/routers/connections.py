"""Connections of a business: connect, check, reconnect, rename and disconnect outside accounts.

    GET    /connections                          every member: the providers (per service: whom its tools serve and
                                                 which connection Kalmex reads), the business's connections and
                                                 their states (never a token), may I change them, am I an owner
    POST   /connections/start                    owners and admins: {provider, services[, label]} -> {authorize_url}
    POST   /connections/{connection_id}/reconnect   owners and admins: one click -> {authorize_url}
    GET    /connections/oauth/return             public: where the provider sends the browser back; reads and
                                                 writes nothing, hands the answer to the web app in the URL
                                                 fragment (never sent to a server again, never logged)
    POST   /connections/oauth/complete           owners and admins: {state, code} -> the connection
    POST   /connections/{connection_id}/check    every member: check it now
    PATCH  /connections/{connection_id}          owners and admins: {label}
    DELETE /connections/{connection_id}          owners and admins: the provider revokes it, then the vault
                                                 holds nothing for it (?force=true: remove even when the
                                                 provider cannot be reached)

Roles are checked three times: the auth gate (ROLE_RULES), the route (require_role) and the database (each
connection function checks the admin role itself). A connection id in the path must be one of the active
business's connections (OBJECT_RULES), else 404. Starting a new connection needs the feature flag
`connections` for the business; everything else works whatever the flag says.
"""
from __future__ import annotations

import asyncio
import os
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from services import private_account_access
from services.auth import Principal, current_principal, current_user, require_role
from services.connectors import flow, health, registry, store
from services.connectors.base import ConnectFailed, NotConfigured
from services.registry import reads

router = APIRouter(tags=['connections'])
admin_only = require_role('admin')
RETURN_KEYS = ('state', 'code', 'error', 'scope')


class Start(BaseModel):
    provider: str = Field(min_length=1, max_length=32)
    label: str = Field(default='', max_length=80)      # none: named after the account that signs in
    services: list[str] = Field(min_length=1, max_length=12)


class Complete(BaseModel):
    state: str = Field(min_length=1, max_length=200)
    code: str | None = Field(default=None, max_length=2048)
    error: str | None = Field(default=None, max_length=200)


class Rename(BaseModel):
    label: str = Field(min_length=1, max_length=80)


def _refusal(exc: Exception) -> JSONResponse:
    if isinstance(exc, ConnectFailed):
        return JSONResponse({'detail': exc.code, 'code': exc.code}, status_code=exc.status)
    if isinstance(exc, NotConfigured):
        return JSONResponse({'detail': 'not_configured', 'code': 'not_configured'}, status_code=503)
    if isinstance(exc, KeyError):
        return JSONResponse({'detail': 'unknown_provider', 'code': 'unknown_provider'}, status_code=404)
    text = str(getattr(exc, 'message', '') or exc)
    if getattr(exc, 'code', None) == '42501' or 'needs the admin role' in text or 'role in this workspace' in text:
        return JSONResponse({'detail': 'needs_role',
                             'code': 'needs_role'}, status_code=403)
    raise exc


async def _run(fn, *args, **kwargs):
    try:
        return await asyncio.to_thread(fn, *args, **kwargs)
    except (ConnectFailed, NotConfigured, KeyError) as exc:
        return _refusal(exc)
    except Exception as exc:  # noqa: BLE001 - only refusals of the database become answers here
        return _refusal(exc)


@router.get('/connections')
async def list_connections(workspace: str = Depends(current_user), who: Principal = Depends(current_principal)):
    rows = await asyncio.to_thread(reads.connections_accounts, None, workspace, 'screen', who=who)
    modes = await asyncio.to_thread(_modes, workspace)
    providers = await asyncio.to_thread(registry.providers, rows, modes, who.has_role('admin'))
    return {'providers': providers, 'connections': rows,
            'can_change': who.has_role('admin'), 'owner': private_account_access.serves(who.role),
            'reason': private_account_access.hidden_reason(who.role), 'enabled': flow.flag_on(workspace)}


def _modes(workspace: str) -> dict | None:
    """The business's settings of how each kind of act runs (ask, auto, off), as the Settings window reads them
    (agent/autonomy.settings); not readable: None, the defaults."""
    from services.agent import autonomy
    from services.supabase_client import get_supabase
    try:
        return autonomy.settings(get_supabase(), workspace)['modes']
    except Exception:  # noqa: BLE001 - the defaults (an acting tool asks first)
        return None


@router.post('/connections/start', dependencies=[Depends(admin_only)])
async def start(value: Start, workspace: str = Depends(current_user)):
    if not flow.flag_on(workspace):
        return JSONResponse({'detail': 'coming_soon', 'code': 'coming_soon'},
                            status_code=404)
    return await _run(flow.start, workspace, value.provider, value.label, value.services)


def _not_found() -> JSONResponse:
    """The answer for an account that is not there or that this person may not see: the body the request gate gives for
    an id that does not exist (services/auth.py), so the two cannot be told apart."""
    return JSONResponse({'detail': 'not_found', 'code': 'not_found'}, status_code=404)


async def _mine(workspace: str, connection_id: str, who: Principal) -> dict | None:
    """The connection when this person sees it (store.visible), else None: an account a person may not see answers
    exactly as one that does not exist."""
    row = await asyncio.to_thread(store.row, workspace, connection_id)
    return row if row is not None and store.visible(row, who.role, who.person_id) else None


@router.post('/connections/{connection_id}/reconnect', dependencies=[Depends(admin_only)])
async def reconnect(connection_id: str, workspace: str = Depends(current_user), who: Principal = Depends(current_principal)):
    row = await _mine(workspace, connection_id, who)
    if row is None:
        return _not_found()
    return await _run(flow.start, workspace, row['provider'], reconnect=connection_id)


@router.get('/connections/oauth/return')
async def oauth_return(request: Request):
    """The provider's redirect. No database, no token exchange: the answer goes on to the web app in the
    URL fragment, where the signed-in person's own request completes it."""
    app = (os.getenv('KALMEX_APP_URL') or 'http://localhost:5173').rstrip('/')
    params = {k: request.query_params.get(k) for k in RETURN_KEYS if request.query_params.get(k)}
    return RedirectResponse(f'{app}/connections/return#{urlencode(params)}', status_code=303,
                            headers={'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'})


@router.post('/connections/oauth/complete', dependencies=[Depends(admin_only)])
async def complete(value: Complete, workspace: str = Depends(current_user)):
    return await _run(flow.complete, workspace, value.state, value.code or '', value.error or '')


@router.post('/connections/{connection_id}/check')
async def check(connection_id: str, workspace: str = Depends(current_user),
                who: Principal = Depends(current_principal)):
    row = await _mine(workspace, connection_id, who)
    if row is None:
        return _not_found()
    result = await _run(health.check, workspace, row)
    if isinstance(result, JSONResponse):
        return result
    fresh = await asyncio.to_thread(store.row, workspace, connection_id)
    public_result = {key: result[key] for key in ('id', 'status', 'checked') if key in result}
    return {'result': public_result, 'connection': store.public(fresh) if fresh and store.visible(fresh, who.role, who.person_id) else None}


@router.patch('/connections/{connection_id}', dependencies=[Depends(admin_only)])
async def rename(connection_id: str, value: Rename, workspace: str = Depends(current_user),
                 who: Principal = Depends(current_principal)):
    if await _mine(workspace, connection_id, who) is None:
        return _not_found()

    def run():
        try:
            store.rename(workspace, connection_id, ' '.join(value.label.split()))
        except Exception as exc:  # noqa: BLE001
            if 'label_taken' in str(getattr(exc, 'message', '') or exc):
                raise ConnectFailed('label', 'Another connection of this business has that name', 409) from None
            raise
        fresh = store.row(workspace, connection_id)
        return {'connection': store.public(fresh) if fresh and store.visible(fresh, who.role, who.person_id) else None}
    return await _run(run)


@router.delete('/connections/{connection_id}', dependencies=[Depends(admin_only)])
async def disconnect(connection_id: str, force: bool = Query(default=False), workspace: str = Depends(current_user),
                     who: Principal = Depends(current_principal)):
    if await _mine(workspace, connection_id, who) is None:
        return _not_found()
    return await _run(flow.disconnect, workspace, connection_id, force=force)
