"""Account security: the signed-in person's own two-step sign-in, sessions and devices.

    GET    /account/security                       two-step state: 'ok' | 'confirm' | 'setup', the kinds of
                                                   factors, recovery codes left, and whether this business
                                                   requires two-step sign-in of owners and admins
    POST   /account/two-step/recovery-codes        ten new one-time codes, shown once (needs an aal2 session)
    POST   /account/two-step/recover   {code}      a recovery code instead of a lost second step
    GET    /account/sign-ins                       my live sessions: device, country, last seen, this one
    DELETE /account/sign-ins/{sign_in_id}          sign one of them out (its tokens stop at once)
    POST   /account/devices            {key}       this browser names itself after signing in
    POST   /account/not-me             {code}      the "this was not me" link of an alert e-mail (public): every
                                                   session ends, the address the alert went to comes back,
                                                   factors and codes added since that sign-in go, the password
                                                   is cleared and a reset e-mail is sent
    GET    /account/entry                          is sign-up open, and can a reset link be mailed (public)

No route here waits for a mail: it leaves a row and the job worker sends it (services/account_security.py).

Signing out everywhere is Supabase Auth's own call (POST /auth/v1/logout?scope=global, which the web app
makes): it ends every session at once, the database refuses their tokens from that moment, and every
backend process closes their open sockets within a second (services/auth.py, apply_access).
Every database call here uses the person's own token; each function acts on that person only.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import socket
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from services import account_security as sec
from services.refusals import Refused
from services.registry import reads
from services.auth import (Principal, close_session_sockets, close_sockets, current_principal, two_step_state)
from services.locale_defaults import location_country
from services.geo import client_ip, country_of
from services.supabase_client import get_supabase

logger = logging.getLogger(__name__)
router = APIRouter(tags=['account security'])

_ERRORS = {'42501': 403, 'P0002': 404, '23505': 409, '22023': 422, '54000': 429}


class DeviceBody(BaseModel):
    model_config = ConfigDict(extra='forbid')
    key: str = Field(min_length=32, max_length=128, pattern=r'^[A-Za-z0-9_-]+$')


class CodeBody(BaseModel):
    model_config = ConfigDict(extra='forbid')
    code: str = Field(min_length=8, max_length=64)


class AlertBody(BaseModel):
    model_config = ConfigDict(extra='forbid')
    code: str = Field(min_length=20, max_length=128, pattern=r'^[A-Za-z0-9_-]+$')


async def _rpc(fn: str, params: dict):
    def call():
        return get_supabase().rpc(fn, params).execute().data
    try:
        return await asyncio.to_thread(call)
    except Exception as exc:  # postgrest.APIError carries the database error code
        code = str(getattr(exc, 'code', '') or '')
        status = _ERRORS.get(code)
        if status:
            raise Refused(status, 'security_request_refused', 'The security request was refused') from None
        raise


@router.get('/account/security')
async def security(who: Principal = Depends(current_principal)):
    return reads.settings_security(None, who.workspace_id, 'screen', who=who)


@router.post('/account/two-step/recovery-codes', status_code=201)
async def new_recovery_codes(who: Principal = Depends(current_principal)):
    if who.aal != 'aal2':
        raise Refused(403, 'two_step_needed', 'Confirm your two-step sign-in first')
    codes = sec.new_recovery_codes()
    await _rpc('kalmex_save_recovery_codes', {'p_hashes': [sec.recovery_code_hash(who.person_id, c) for c in codes]})
    return {'codes': codes, 'note': 'Each code works once. They are not shown again.'}


@router.post('/account/two-step/recover')
async def use_recovery_code(body: CodeBody, request: Request, who: Principal = Depends(current_principal)):
    result = await _rpc('kalmex_use_recovery_code_counted', {'p_hash': sec.recovery_code_hash(who.person_id, body.code)}) or {}
    if not result.get('ok'):
        raise Refused(400, 'recovery_code_invalid', 'This recovery code is not valid (or was used already)')
    # every other session of the account has ended: its open sockets on this process close now
    await close_session_sockets(who.person_id, keep_session=who.session_id)
    # the alert and, when two-step methods went, that notice: the worker sends both
    try:
        await _rpc('kalmex_queue_recovery_alert', {
            'p_country': country_of(client_ip(request)), 'p_user_agent': request.headers.get('user-agent'),
            'p_workspace': str(who.workspace_id) if who.workspace_id else None,
            'p_factor_types': result.get('factor_types') if int(result.get('factors_removed') or 0) > 0 else None})
    except Exception as exc:  # noqa: BLE001 - the code worked; a missing e-mail must not undo that
        logger.warning('recovery-code alert not queued: %s', type(exc).__name__)
    return {'ok': True, 'next': 'set up two-step sign-in again'}


def _second_step_first(who: Principal):
    # a person with two-step sign-in sees and ends the other devices only after this session's second step
    if two_step_state(who) == 'confirm':
        raise Refused(403, 'two_step_needed', 'Confirm your two-step sign-in first')


@router.get('/account/sign-ins')
async def sign_ins(limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0, le=10000),
                   who: Principal = Depends(current_principal)):
    _second_step_first(who)
    rows = await _rpc('kalmex_my_sign_ins', {}) or []
    out = []
    for r in rows:      # the database hands the country only, never the network address
        out.append({'id': r['id'], 'created_at': r['created_at'], 'last_seen': r['last_seen'],
                    'device': r.get('device_label') or sec.device_label(r.get('user_agent')),
                    'country': location_country(r.get('country')),
                    'two_step': r.get('aal') == 'aal2', 'current': bool(r.get('current'))})
    page = out[offset:offset + limit]
    return {'sign_ins': page, 'next_offset': offset + limit if offset + limit < len(out) else None}


@router.delete('/account/sign-ins/{sign_in_id}')
async def end_sign_in(sign_in_id: UUID, who: Principal = Depends(current_principal)):
    if str(sign_in_id) != str(who.session_id):
        _second_step_first(who)
    ended = await _rpc('kalmex_end_sign_in', {'p_sign_in': str(sign_in_id)})
    if not ended:
        raise Refused(404, 'sign_in_gone', 'No such sign-in of yours')
    await close_session_sockets(who.person_id, sessions=[sign_in_id])
    return {'ended': str(sign_in_id)}


@router.post('/account/devices')
async def device(body: DeviceBody, request: Request, who: Principal = Depends(current_principal)):
    label = sec.device_label(request.headers.get('user-agent'))
    country = country_of(client_ip(request))
    seen = await _rpc('kalmex_register_device', {'p_key_hash': sec.device_key_hash(who.person_id, body.key),
                                                 'p_label': label, 'p_country': country}) or {}
    # the job worker finds the new device and mails the alert: this request runs as the person, and what a person's own
    # token can write never counts as an alert
    return {'known': bool(seen.get('known')), 'first': bool(seen.get('first')),
            'alerted': bool(seen.get('alert')) and sec._alerts_on(who.workspace_id)}


@router.post('/account/not-me')
async def not_me(body: AlertBody):
    # public: the database is reached with the anonymous key, and the one-time code is the only proof
    done = await _rpc('kalmex_not_me', {'p_code_hash': sec.alert_code_hash(body.code)})
    if not done:
        raise Refused(404, 'security_link_expired', 'This link was used already or has expired')
    await close_sockets(str(done['person_id']), None, 4401, 'Every sign-in of this account was ended')
    # the password was cleared with the sessions: the worker asks for the mail that lets the owner choose a new one,
    # except when another account has the owner's address by now (address 'taken'): then nobody is mailed
    address = done.get('address') or 'unchanged'
    return {'ok': True, 'address': address, 'reset_email': address != 'taken',
            'factors_removed': int(done.get('factors_removed') or 0)}


@router.get('/account/entry')
async def entry():
    """What the sign-up and forgotten-password screens must know before anyone is signed in. A hosted Kalmex is always
    open and always mails; a self-hosted one may be closed after its first account and may have no mail server."""
    if os.getenv('KALMEX_SELF_HOST') != '1':
        return {'sign_up': True, 'reset_mail': True}
    mails = bool((os.getenv('KALMEX_SMTP_HOST') or '').strip())      # the sign-in service mails by SMTP only
    opened = await _rpc('kalmex_sign_up_open', {}) is not False
    return {'sign_up': opened, 'reset_mail': mails, **({'first': True} if opened and _takes_one_account() else {}),
            **({'reset_command': command} if not mails and (command := _reset_command()) else {})}


def _takes_one_account() -> bool:
    """An own installation takes its owner's account alone, unless its operator opened it (deploy/self-host/provision.py, sign_up_rule). So
    while sign-up is open there, nobody has an account yet, and the first page is the one that makes it."""
    return (os.getenv('KALMEX_ALLOW_SIGNUP') or '').strip().lower() not in ('1', 'true')


def _reset_command() -> str:
    """The command that sets a new password on the computer that runs Kalmex. Docker names a container's host after its id, so it
    works in every folder; whoever can use Docker there controls the installation already."""
    host = socket.gethostname()
    return f'docker exec -it {host} kalmex-password' if re.fullmatch(r'[0-9a-f]{12}', host) else ''
