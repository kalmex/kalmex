"""Feature flags over HTTP.

    GET    /flags                         the signed-in workspace's own flags that are on or coming soon
    GET    /admin/flags                   every flag and group, and the flag service's state     (admin)
    PUT    /admin/flags/{key}             create or replace a flag                                (admin)
    PATCH  /admin/flags/{key}             change some fields of a flag (a rollout step: percent)  (admin)
    DELETE /admin/flags/{key}                                                                     (admin)
    GET    /admin/flags/{key}/check?workspace=<id>   what the flag says for one workspace, and why (admin)
    GET    /admin/flag-groups                                                                     (admin)
    PUT    /admin/flag-groups/{key}       create or change a group; "workspaces" replaces members (admin)
    DELETE /admin/flag-groups/{key}       only when no flag uses it                               (admin)
    GET    /admin/flag-changes            the change log, newest first                            (admin)

Only Kalmex service admins change flags: every /admin route needs the X-Admin-Token header (ADMIN_TOKEN on
the server; with it unset every admin call is refused). A workspace has no route that writes a flag, and
the database refuses the signed-in role on the flag tables and functions as well. X-Kalmex-Admin names
the person making a change for the change log (optional).
"""
from __future__ import annotations
from services.refusals import Refused

import hmac
import logging
import os
import re
from typing import Optional

from fastapi import APIRouter, Depends, Header, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from services.auth import current_user
from services.feature_flags import KEY_RE, UUID_RE, decide, normalize_workspace, store

logger = logging.getLogger(__name__)
router = APIRouter()


# ------------------------------------------------------------------ the workspace's own flags

@router.get('/flags')
def my_flags(workspace_id: str = Depends(current_user)):
    """{"flags": {"<key>": "on" | "coming_soon"}}: only flags that are on or coming soon for the active
    workspace; a flag not listed is off. Read from the in-memory copy (fast, never an error)."""
    return JSONResponse({'flags': store.for_workspace(workspace_id)}, headers={'Cache-Control': 'no-store'})


# ------------------------------------------------------------------ service admins only

def require_service_admin(x_admin_token: Optional[str] = Header(default=None)) -> None:
    expected = os.getenv('ADMIN_TOKEN', '')
    if not expected or not x_admin_token or not hmac.compare_digest(expected.encode(), x_admin_token.encode()):
        raise Refused(401, 'unauthorized', '')


def actor(x_kalmex_admin: Optional[str] = Header(default=None)) -> str:
    name = re.sub(r'[^\w .@-]', '', (x_kalmex_admin or '').strip())[:80]
    return name or 'admin token'


ADMIN = [Depends(require_service_admin)]


def _key(key: str) -> str:
    if not KEY_RE.match(key or ''):
        raise Refused(400, 'request_invalid', 'a flag or group key is 2 to 63 lowercase letters, digits or underscores, starting with a letter')
    return key


def _workspaces(values: list[str] | None) -> list[str] | None:
    if values is None:
        return None
    out = []
    for v in values:
        ws = normalize_workspace(v)
        if not UUID_RE.match(ws):
            raise ValueError(f'not a workspace id: {str(v)[:60]!r}')
        if ws not in out:
            out.append(ws)
    if len(out) > 10000:
        raise ValueError('at most 10,000 workspaces by name; use a percentage or a group')
    return out


class FlagBody(BaseModel):
    model_config = ConfigDict(extra='forbid')
    description: Optional[str] = Field(default=None, max_length=500)
    enabled: Optional[bool] = None
    everyone: Optional[bool] = None
    percent: Optional[int] = Field(default=None, ge=0, le=100)
    groups: Optional[list[str]] = None
    coming_soon: Optional[bool] = None
    salt: Optional[str] = Field(default=None, max_length=64)
    workspaces_on: Optional[list[str]] = None
    workspaces_off: Optional[list[str]] = None

    @field_validator('groups')
    @classmethod
    def _groups(cls, v):
        if v is None:
            return v
        bad = [g for g in v if not KEY_RE.match(g or '')]
        if bad:
            raise ValueError(f'not a group key: {bad[0]!r}')
        return sorted(set(v))

    @field_validator('workspaces_on', 'workspaces_off')
    @classmethod
    def _ws(cls, v):
        return _workspaces(v)


class GroupBody(BaseModel):
    model_config = ConfigDict(extra='forbid')
    description: Optional[str] = Field(default=None, max_length=500)
    workspaces: Optional[list[str]] = None

    @field_validator('workspaces')
    @classmethod
    def _ws(cls, v):
        return _workspaces(v)


def _db():
    from services.supabase_client import get_supabase
    return get_supabase()


def _rpc(fn: str, params: dict):
    """Call one flag function. Database refusals of bad input become 400 / 404, the rest 503."""
    try:
        return _db().rpc(fn, params).execute().data
    except Refused:
        raise
    except Exception as exc:
        text = str(getattr(exc, 'message', None) or exc)
        code = str(getattr(exc, 'code', '') or '')
        if code == 'P0002' or 'no flag named' in text:
            raise Refused(404, 'not_found', 'no such flag') from None
        if code in ('22023', '23503', '23502', '23514', '22P02') or 'unknown group' in text or 'used by flag' in text:
            raise Refused(400, 'request_invalid', text[:300]) from None
        logger.warning('flag admin call %s failed: %s', fn, text[:300])
        raise Refused(503, 'service_unavailable', 'the flag store cannot be reached') from None


def _changed() -> dict:
    fresh = store.refresh_now()
    return {'refreshed_here': fresh,
            'other_instances_within_seconds': store.status()['refresh_seconds']}


@router.get('/admin/flags', dependencies=ADMIN)
def list_flags():
    data = _rpc('kalmex_flags_snapshot', {}) or {}
    return {'flags': data.get('flags') or [], 'groups': data.get('groups') or [], 'service': store.status()}


@router.put('/admin/flags/{key}', dependencies=ADMIN)
def put_flag(key: str, body: FlagBody, who: str = Depends(actor)):
    flag = _rpc('kalmex_flag_save', {'p_key': _key(key), 'p_flag': body.model_dump(exclude_none=True),
                                     'p_actor': who, 'p_replace': True})
    logger.info('flag %s replaced by %s', key, who)
    return {'flag': flag, **_changed()}


@router.patch('/admin/flags/{key}', dependencies=ADMIN)
def patch_flag(key: str, body: FlagBody, who: str = Depends(actor)):
    change = body.model_dump(exclude_unset=True)
    if not change:
        raise Refused(400, 'request_invalid', 'nothing to change')
    if any(v is None for v in change.values()):
        raise Refused(400, 'request_invalid', 'a field cannot be set to null')
    flag = _rpc('kalmex_flag_save', {'p_key': _key(key), 'p_flag': change, 'p_actor': who, 'p_replace': False})
    logger.info('flag %s changed by %s: %s', key, who, sorted(change))
    return {'flag': flag, **_changed()}


@router.delete('/admin/flags/{key}', dependencies=ADMIN)
def delete_flag(key: str, who: str = Depends(actor)):
    if not _rpc('kalmex_flag_delete', {'p_key': _key(key), 'p_actor': who}):
        raise Refused(404, 'not_found', 'no such flag')
    return {'deleted': key, **_changed()}


@router.get('/admin/flags/{key}/check', dependencies=ADMIN)
def check_flag(key: str, workspace: str = Query(...)):
    ws = normalize_workspace(workspace)
    if not UUID_RE.match(ws):
        raise Refused(400, 'request_invalid', 'workspace must be a workspace id')
    snap = store.snapshot()
    state, reason = decide(snap.flags.get(_key(key)), ws, snap.groups_of(ws))
    return {'flag': key, 'workspace': ws, 'state': state, 'reason': reason}


@router.get('/admin/flag-groups', dependencies=ADMIN)
def list_groups():
    data = _rpc('kalmex_flags_snapshot', {}) or {}
    return {'groups': data.get('groups') or []}


@router.put('/admin/flag-groups/{key}', dependencies=ADMIN)
def put_group(key: str, body: GroupBody, who: str = Depends(actor)):
    group = _rpc('kalmex_flag_group_save', {'p_key': _key(key), 'p_group': body.model_dump(exclude_none=True),
                                            'p_actor': who})
    return {'group': group, **_changed()}


@router.delete('/admin/flag-groups/{key}', dependencies=ADMIN)
def delete_group(key: str, who: str = Depends(actor)):
    if not _rpc('kalmex_flag_group_delete', {'p_key': _key(key), 'p_actor': who}):
        raise Refused(404, 'not_found', 'no such group')
    return {'deleted': key, **_changed()}


@router.get('/admin/flag-changes', dependencies=ADMIN)
def list_changes(limit: int = Query(default=50, ge=1, le=500), subject: Optional[str] = None):
    try:
        q = _db().table('kalmex_flag_changes').select('*').order('id', desc=True).limit(limit)
        if subject:
            q = q.eq('subject', _key(subject))
        return {'changes': q.execute().data or []}
    except Refused:
        raise
    except Exception as exc:
        logger.warning('flag change log read failed: %s', exc)
        raise Refused(503, 'service_unavailable', 'the flag store cannot be reached') from None
