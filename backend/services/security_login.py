"""Password sign-in through the auth service, with one wrong-password count and no reservation.

The count has one writer function (kalmex_private.password_try). In mode "hook" the auth service's password hook
counts every password it checks and refuses every password while the account is paused; in mode "route" this route
counts the wrong passwords it sees and the auth service's token hook refuses a password token while paused
(password_count_mode). Either way the route reads the count first and refuses at once while it says paused, and
answers with tries left and the countdown. An address without an account is counted the same way, so a made-up
address gets the same numbers. The limit per network address is security B's (services/security_rates.SIGN_IN).
"""
import asyncio
import hashlib
import ipaddress
import logging
import os
from typing import Literal

import anyio
import httpx
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from services.supabase_client import SignInStateRequest, _anon_key
from services.provider_http import tls

logger = logging.getLogger(__name__)

UNAVAILABLE = {'error': 'auth_unavailable'}
AUTH_TIMEOUT = 15


class LoginAddress(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    email: str = Field(min_length=3, max_length=320)


class LoginRequest(LoginAddress):
    password: str = Field(min_length=1, max_length=1024)


class LoginStatusRequest(LoginAddress):
    status_only: Literal[True]


def account_email(raw: str) -> str:
    """The one form of an address for the count and the auth service (the database hashes it the same way)."""
    return raw.strip().lower()


def account_key(email: str) -> str:
    return hashlib.sha256(account_email(email).encode()).hexdigest()


def _paused(seconds: int | None = None, error='sign_in_paused'):
    body = {'error': error}
    headers = {'Cache-Control': 'no-store'}
    if seconds is not None:
        body['retry_after_seconds'] = seconds
        headers['Retry-After'] = str(seconds)
    return JSONResponse(body, status_code=429, headers=headers)


def _feedback(state):
    return {key: state[key] for key in ('tries_left', 'retry_after_seconds')}


def _unavailable(error=UNAVAILABLE):
    return JSONResponse(error, status_code=503, headers={'Cache-Control': 'no-store'})


def _auth_url() -> str:
    return (os.environ.get('SUPABASE_URL') or '').rstrip('/')


async def _sign_out(access_token: str) -> None:
    """End a session whose tokens could not be handed to the caller."""
    try:
        async with httpx.AsyncClient(verify=tls(), timeout=AUTH_TIMEOUT) as client:
            response = await client.post(_auth_url() + '/auth/v1/logout?scope=local',
                                         headers={'apikey': _anon_key(), 'Authorization': f'Bearer {access_token}'})
            response.raise_for_status()
    except Exception:  # noqa: BLE001 - provider failure is recorded without logging session tokens
        logger.warning('sign-in: a session could not be signed out')


async def prune_attempts() -> int:
    removed = 0
    for _ in range(100):
        batch = await asyncio.to_thread(SignInStateRequest.prune)
        removed += batch
        if batch < 100:
            break
    return removed


class PasswordSessionResponse(JSONResponse):
    """Revoke the new session if the ASGI server reports a failed delivery."""

    def __init__(self, tokens, access_token):
        super().__init__(tokens, headers={'Cache-Control': 'no-store'})
        self.access_token = access_token

    async def __call__(self, scope, receive, send):
        delivered = False
        try:
            async with anyio.create_task_group() as tasks:
                disconnected = False

                async def watch_disconnect(*, task_status):
                    nonlocal disconnected
                    task_status.started()
                    while (await receive())['type'] != 'http.disconnect':
                        pass
                    disconnected = True
                    tasks.cancel_scope.cancel()

                await tasks.start(watch_disconnect)
                if not disconnected:
                    try:
                        await super().__call__(scope, receive, send)
                        delivered = True
                    except OSError:
                        logger.info('sign-in: the session response connection closed')
                    finally:
                        tasks.cancel_scope.cancel()
        finally:
            if not delivered:
                with anyio.CancelScope(shield=True):
                    await _sign_out(self.access_token)


def _address(scope):
    """The caller's address as security B's one reader gives it (socket peer, or the single public X-Real-IP of a
    trusted proxy), passed on to the auth service only when it is an IP address."""
    from services.geo import client_ip
    try:
        address = ipaddress.ip_address(client_ip(scope or {}) or '')
    except ValueError:
        return None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return str(address)


def password_count_mode() -> str:
    """Which door counts wrong passwords in this deployment (DECISIONS.md, the table per plan): "hook" when the auth
    service runs Kalmex's password verification hook, "route" when it has none and runs Kalmex's custom access token
    hook instead. The release preflight checks this setting against the auth service (tools/release/auth_settings.py).
    """
    mode = (os.getenv('KALMEX_PASSWORD_COUNT') or 'hook').strip()
    if mode not in ('hook', 'route'):
        raise RuntimeError('KALMEX_PASSWORD_COUNT must be hook or route')
    return mode


async def password_login(body: LoginRequest | LoginStatusRequest, scope=None):
    from services.security_rates import sign_in_wait
    address = _address(scope)
    status_only = isinstance(body, LoginStatusRequest)
    retry = sign_in_wait(scope, 'status' if status_only else 'password')
    if retry:
        return _paused(retry, 'rate_limited')
    email = account_email(body.email)
    count = SignInStateRequest(account_key(email))
    try:
        state = await asyncio.to_thread(lambda: count.status().data)
    except Exception:  # noqa: BLE001 - the count could not be read: no password is sent
        logger.error('sign-in: the attempt count could not be reached', exc_info=True)
        return _unavailable()
    if status_only:
        return JSONResponse(_feedback(state), headers={'Cache-Control': 'no-store'})
    if state['retry_after_seconds']:
        return _paused(state['retry_after_seconds'])
    access_token = None
    try:
        tokens, access_token = await _provider_result(body, scope, address, email, count)
        if isinstance(tokens, JSONResponse):
            return tokens
        return PasswordSessionResponse(tokens, access_token)
    except asyncio.CancelledError:
        with anyio.CancelScope(shield=True):
            if access_token:
                await _sign_out(access_token)
        raise
    except Exception:  # noqa: BLE001 - one plain answer, never the provider's words
        if access_token:
            await _sign_out(access_token)
        logger.error('sign-in: unexpected error during sign-in')
        return _unavailable()


async def _provider_result(body, scope, address, email, count):
    raw_headers = dict((scope or {}).get('headers') or [])
    agent = raw_headers.get(b'user-agent', b'')[:512]
    cleaned = ''.join(chr(x) for x in agent if x == 9 or 32 <= x <= 126)
    agent_value = ' '.join(cleaned.split())
    headers = {'apikey': _anon_key()}
    if agent_value:
        headers['User-Agent'] = agent_value
    if address:
        headers['X-Forwarded-For'] = address
    try:
        async with httpx.AsyncClient(verify=tls(), timeout=AUTH_TIMEOUT) as client:
            client.headers.pop('User-Agent', None)
            response = await client.post(_auth_url() + '/auth/v1/token?grant_type=password',
                                         headers=headers, json={'email': email, 'password': body.password})
    except httpx.HTTPError:
        return _unavailable(), None
    if response.status_code == 429:
        retry = response.headers.get('Retry-After', '').strip()
        if retry.isascii() and retry.isdecimal():
            return _paused(int(retry) if len(retry) <= 9 else None, 'rate_limited'), None
        try:            # the hook's pause: the count knows the time left
            seconds = (await asyncio.to_thread(lambda: count.status().data))['retry_after_seconds']
        except Exception:  # noqa: BLE001 - the auth service told us to pause; show it without a countdown
            seconds = 0
        return _paused(seconds or None), None
    if response.status_code >= 500 or response.status_code == 404:
        logger.error('sign-in: the auth service answered %s', response.status_code)
        return _unavailable(), None
    if response.status_code != 200:
        try:
            reason = response.json().get('error_code')
        except (ValueError, AttributeError):
            reason = None
        if reason == 'email_not_confirmed':          # the password was right
            return JSONResponse({'error': 'email_not_confirmed'}, status_code=401), None
        try:
            state = await asyncio.to_thread(lambda: count.after_wrong_password(password_count_mode()).data)
        except Exception:  # noqa: BLE001 - the password was checked; the numbers cannot be shown
            logger.warning('sign-in: the current attempt count could not be read')
            return _unavailable(), None
        return JSONResponse({'error': 'invalid_credentials', **_feedback(state)}, status_code=401,
                            headers={'Cache-Control': 'no-store'}), None
    try:
        tokens = response.json()
        access_token = tokens['access_token']
    except (ValueError, KeyError, TypeError):
        return _unavailable(), None
    return tokens, access_token
