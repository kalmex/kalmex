"""The one auth helper: who is calling, in which workspace, with which role.

Every HTTP request passes the AuthGate (installed in main.py) before any route code or body parsing runs. The
server has no WebSocket route, so the gate refuses every WebSocket handshake. For a request the gate:

  1. rejects every request that carries a token in its URL (a `token`-like query parameter or any
     value shaped like a JWT): tokens in URLs leak into logs, histories and referrers;
  2. looks up the route and its kind in ROUTE_RULES (default: a workspace route);
  3. for workspace and account routes, verifies the caller's Supabase access token from the
     `Authorization: Bearer` header - locally against the project's JWT secret or JWKS, else with Supabase
     Auth - and then asks the database (kalmex_whoami, with the caller's own token) whether the session is still signed in, which
     workspace is active (the X-Kalmex-Workspace header, else the last one used) and the caller's
     role there. Not signed in, expired, tampered or signed out: 401. Not a member of the requested
     workspace, or no workspace yet: 403;
  4. runs the route with the caller's own token as its database credential (services.supabase_client)
     so the database row rules apply. Admin routes (X-Admin-Token) and verified external callbacks run
     as trusted jobs instead; public routes get the anonymous key, which reads nothing.

Routes read the result through the dependencies below:

    from services.auth import current_user, current_principal, require_role

    @router.get('/tasks')
    async def tasks(user_id: str = Depends(current_user)):    # the ACTIVE WORKSPACE id: the key that
        ...                                                     # every business row is scoped by

    @router.put('/business/profile', dependencies=[Depends(require_role('admin'))])

`current_user` returns the active workspace id, the value every business table's user_id column holds. The person is
`current_principal().person_id`.
"""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import re
import time
import threading
from collections import OrderedDict
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Optional

from services import db_retry
from services.refusals import Refused

logger = logging.getLogger(__name__)

ROLES = ('member', 'admin', 'owner')
WORKSPACE_HEADER = 'x-kalmex-workspace'

# Query parameter names that may never carry a credential, on any route.
TOKEN_QUERY_NAMES = {'token', 'access_token', 'refresh_token', 'id_token', 'jwt', 'apikey', 'api_key',
                     'authorization', 'bearer', 'x_admin_token', 'admin_token', 'x-admin-token'}
JWT_SHAPE = re.compile(r'eyJ[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}')
UUID_SHAPE = re.compile(r'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$')


# ------------------------------------------------------------------ route rules

# Every route is a WORKSPACE route (signed in, member of the active workspace) unless listed here.
#   public    no sign-in; the database is reached with the anonymous key only (reads nothing)
#   account   signed in; a workspace is optional (choosing, creating or joining one)
#   admin     X-Admin-Token checked by the gate; runs as a trusted admin job
ROUTE_RULES: dict[str, dict] = {
    # public
    'POST /auth/password': {'kind': 'public', 'why': 'password sign-in before any session: reads the account count, asks the auth service, whose hook counts the try'},
    'GET /health': {'kind': 'public', 'why': 'liveness: status and version only; details only with X-Admin-Token'},
    'GET /app/version-check': {'kind': 'public', 'why': "is this app version still supported; reads only the deploy's version settings, asked before sign-in"},
    'GET /connections/oauth/return': {'kind': 'public', 'why': "where a provider sends the browser back after a "
        "sign-in; reads and writes nothing, only hands the provider's answer on to the web app in the "
        "URL fragment, where the signed-in person's own request completes it"},
    'POST /account/not-me': {'kind': 'public', 'why': '"this was not me" from a sign-in alert e-mail: its one-time code (body) ends every session of that account; anonymous key only'},
    'GET /account/entry': {'kind': 'public', 'why': 'before sign-in: is sign-up open here, and can a reset link be mailed; nothing about any account'},
    # account
    'GET /account/me': {'kind': 'account', 'why': 'who am I and which businesses I belong to'},
    'GET /usage/all': {'kind': 'account', 'why': 'sum usage only for businesses the caller owns or administers'},
    'GET /workspaces': {'kind': 'account', 'why': 'list my businesses'},
    'POST /workspaces': {'kind': 'account', 'why': 'create a business (the first one after sign-up)'},
    'POST /workspaces/switch': {'kind': 'account', 'why': 'switch business; membership checked by the database'},
    'GET /workspaces/deleted': {'kind': 'account', 'why': 'my deleted businesses that an owner can still restore'},
    'POST /workspaces/{workspace_id}/restore': {'kind': 'account', 'why': 'restore a deleted business; the database checks the owner role (a deleted business is no active workspace)'},
    'DELETE /workspaces/{workspace_id}': {'kind': 'account', 'why': 'delete one of my businesses, the open one or another; the database checks that the signed-in person owns it and that the typed name matches'},
    'GET /me/preferences': {'kind': 'account', 'why': "what is kept for the signed-in person, such as the welcome that was seen"},
    'PUT /me/preferences': {'kind': 'account', 'why': 'the signed-in person changes only their own'},
    # account security (routers/account_security.py): the signed-in person's own account; a
    # business is optional, so a person can set up or confirm two-step sign-in before entering one
    'GET /account/security': {'kind': 'account', 'why': 'my two-step sign-in state and recovery codes left'},
    'GET /account/sign-ins': {'kind': 'account', 'why': 'my live sign-in sessions (device, country, last seen)'},
    'DELETE /account/sign-ins/{sign_in_id}': {'kind': 'account', 'why': 'sign out one of my own sessions'},
    'POST /account/devices': {'kind': 'account', 'why': 'this browser names itself after signing in (new-device alert)'},
    'POST /account/two-step/recovery-codes': {'kind': 'account', 'why': 'new one-time recovery codes, right after the second step'},
    'POST /account/two-step/recover': {'kind': 'account', 'why': 'a recovery code stands in for a lost second step'},
    # admin (X-Admin-Token)
    'POST /admin/vault/rotate': {'kind': 'admin'},
    'POST /admin/vault/check': {'kind': 'admin'},
}


# Workspace routes that change WORKSPACE SETTINGS, keys or spending allowances need the admin or owner
# role. The gate refuses a member (403 needs_role) before the
# route runs; the database refuses the same change on its own (row rules and guards). Members keep
# every other workspace route: the business's daily work.
ROLE_RULES: dict[str, str] = {
    'POST /self-host/check-key': 'owner',
    'GET /workspace/settings/cities': 'admin',
    # workspace settings and connections
    'PUT /workspace/settings': 'admin',
    'PUT /business/profile': 'admin',
    'POST /customers': 'admin',
    'PUT /customers/{customer_id}': 'admin',
    'DELETE /customers/{customer_id}': 'admin',
    'PUT /workspace/connections': 'admin',
    'DELETE /workspace/connections/{name}': 'admin',
    # connected accounts: connect, reconnect, rename, disconnect
    'POST /connections/start': 'admin',
    'POST /connections/oauth/complete': 'admin',
    'POST /connections/{connection_id}/reconnect': 'admin',
    'PATCH /connections/{connection_id}': 'admin',
    'DELETE /connections/{connection_id}': 'admin',
    # the provider model lists; which model runs each kind of work is the one setting's
    # (routers/models.py)
    'POST /ai/models/refresh': 'admin',
    'POST /ai/keys/{provider}/test': 'admin',
    # a model on a person's own computer: set up, detected, tested and given a key by owners
    # and admins only, and always the person's OWN. Reading and removing one's own (GET and DELETE
    # /ai/local, DELETE /ai/local/key) stay every member's, so a demoted person can still see and remove theirs
    'PUT /ai/local': 'admin',
    'PUT /ai/local/key': 'admin',
    'POST /ai/local/detect': 'admin',
    'POST /ai/local/test': 'admin',
    'POST /ai/local/check': 'admin',
    'DELETE /ai/local/check': 'admin',
    'PUT /ai/local/switch': 'admin',
    # facts: confirming a statement that waits for the owner (pasted text, a member's price)
    'POST /facts/{fact_id}/confirm': 'admin',
    # the business default of a kind of work
    'PUT /models/business/{kind}': 'admin',
    'DELETE /models/business/{kind}': 'admin',
    # the business's monthly spending cap
    'PUT /usage/cap': 'admin',
    # a connected mailbox is its owners' alone (services/private_account_access.py)
    'POST /deck/mails/{mail_id}/draft': 'owner',
    'POST /deck/mails/{mail_id}/later': 'owner',
    'DELETE /deck/mails/{mail_id}/later': 'owner',
    # how much the agent may do on its own, and the one switch that pauses everything
    'PUT /agent/settings/modes/{kind}': 'admin',
    'POST /agent/pause': 'admin',
    'POST /agent/resume': 'admin',
}


def route_rule(method: str, path: str) -> dict:
    rule = ROUTE_RULES.get(f'{method} {path}') or {'kind': 'workspace'}
    role = ROLE_RULES.get(f'{method} {path}')
    return {**rule, 'role': role} if role else rule


# A path parameter that names a row of a business table is checked by the gate before the route
# runs: the row must exist in the ACTIVE workspace (asked with the caller's own token, so the row
# rules answer), else 404. Every route under the prefix that has the parameter is covered, whatever
# the route does with it afterwards. Only parameters verified to be that table's id are listed.
OBJECT_RULES: list[tuple[str, str, str]] = [   # (route template or slash-ended prefix, parameter, table)
    ('/recovery/documents/', 'document_id', 'kalmex_conversation_sources'),
    # a turn followed after a reload, and an approval decided inside the chat
    ('/chats/{cid}', 'cid', 'kalmex_chat_directory'),
    ('/chats/{cid}/title', 'cid', 'kalmex_chat_directory'),
    # Restore and permanent erase check the trash owner in their guarded RPCs.
    # The caller cannot read the directory row while the chat is in Trash.
    # chat history (the row rules answer per person: own threads and shared ones)
    ('/history/threads/', 'cid', 'kalmex_chat_directory'),
    ('/history/results/', 'rid', 'kalmex_chat_results'),
    ('/connections/', 'connection_id', 'kalmex_connections'),
    # the fact store (the row rules answer per person: business facts, one's own personal facts)
    ('/facts/', 'fact_id', 'kalmex_stated_facts'),
    # a task and a customer of this business (the row rules answer)
    ('/tasks/', 'task_id', 'tasks'),
    ('/customers/', 'customer_id', 'kalmex_customers'),
    # a chat the person may read; work of a chat the person may read
    ('/brain/v2/chats/', 'cid', 'kalmex_chat_directory'),
    # the Stop of an answer names a request of a chat the person may read
    ('/brain/v2/chats/', 'rid', 'kalmex_requests'),
    # Undo of a saved line names a fact of this business (a fact already forgotten is not found: the screen reads its state)
    ('/brain/v2/chats/', 'fid', 'kalmex_stated_facts'),
    # an approval decided in a chat the person may read (the row rules answer per person)
    ('/brain/v2/actions/', 'aid', 'kalmex_chat_approvals'),
    ('/brain/v2/chats/', 'did', 'kalmex_mail_drafts'),
    # the price mark of a request of a chat the person may read (the row rules answer)
    ('/brain/v2/requests/', 'rid', 'kalmex_requests'),
    # a chat's quick pick names a chat the person may read (the author check is the route's
    # and the row rules')
    ('/models/chats/', 'cid', 'kalmex_chat_directory'),
    # a notice of the mover names a row of this business (whose it is: the row rules)
    ('/models/moves/', 'mid', 'kalmex_model_moves'),
]


def object_checks(template: str, path_params: dict) -> list[tuple[str, str]]:
    """[(table, id)] the gate must find in the active workspace for this route."""
    out = []
    for prefix, param, table in OBJECT_RULES:
        if (template == prefix or (prefix.endswith('/') and template.startswith(prefix))) and param in path_params:
            out.append((table, str(path_params[param])))
    return out


def object_exists(raw: str, workspace: str, table: str, value: str) -> bool:
    """Blocking: is this row in the caller's active workspace (row rules decide)?"""
    if not UUID_SHAPE.match(value or ''):
        return False
    from services.supabase_client import _anon_key, _shared_user_http
    http = _shared_user_http()
    base = f'{_supabase_url()}/rest/v1'
    params = {'select': 'id', 'id': f'eq.{value}', 'limit': '1'}
    headers = {'apikey': _anon_key(), 'Authorization': f'Bearer {raw}', 'X-Kalmex-Workspace': workspace}
    if table == 'kalmex_stated_facts':
        from httpx import RequestError
        from services.stated_facts.store import READER_RPC
        try:
            r = http.post(f'{base}/rpc/{READER_RPC}', params={'select': 'id'}, headers=headers,
                          json={'p_user': workspace, 'p_ids': [value]})
            rows = r.json() if r.status_code == 200 else []
            return isinstance(rows, list) and bool(rows)
        except (RequestError, ValueError):
            return False
    r = http.get(f'{base}/{table}', params=params, headers=headers)
    if table == 'kalmex_conversation_sources' and r.status_code == 200 and not r.json():
        # a deleted file of a colleague's shared chat: an owner or admin may restore it, and never reads the row itself
        r = http.post(f'{base}/rpc/kalmex_deleted_documents', params=params, headers=headers, json={'p_user': workspace})
    return r.status_code == 200 and bool(r.json())


# ------------------------------------------------------------------ the principal

@dataclass(frozen=True)
class Principal:
    person_id: str
    access_token: str = field(repr=False)
    workspace_id: Optional[str] = None
    role: Optional[str] = None
    session_id: Optional[str] = None
    email: Optional[str] = None
    workspace_name: Optional[str] = None
    # the session's assurance level (aal2 once the second step was done in this session),
    # the kinds of the person's verified two-step factors and their unused recovery codes
    aal: str = 'aal1'
    factors: tuple = ()
    recovery_codes_left: int = 0
    two_step_required: bool = False      # the business requires two-step sign-in of owners and admins

    signup_name: str = field(default='', repr=False)

    def has_role(self, minimum: str) -> bool:
        return self.role in ROLES and ROLES.index(self.role) >= ROLES.index(minimum)


_principal: ContextVar[Optional[Principal]] = ContextVar('kalmex_principal', default=None)


def principal() -> Optional[Principal]:
    """The caller of the current request (None outside requests and on public routes)."""
    return _principal.get()


class AuthError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


# ------------------------------------------------------------------ token verification

_jwks_clients: dict = {}


def _supabase_url() -> str:
    url = (os.getenv('SUPABASE_URL') or '').rstrip('/')
    if not url:
        raise AuthError(503, 'auth_unconfigured', 'Sign-in is not configured on this server')
    return url


def _jwks_client():
    import jwt
    url = f'{_supabase_url()}/auth/v1/.well-known/jwks.json'
    client = _jwks_clients.get(url)
    if client is None:
        client = _jwks_clients[url] = jwt.PyJWKClient(url, cache_keys=True, lifespan=600, timeout=5)
    return client


def _check_claims(claims: dict) -> dict:
    aud = claims.get('aud')
    auds = aud if isinstance(aud, list) else [aud]
    if claims.get('role') != 'authenticated' or 'authenticated' not in auds:
        raise AuthError(401, 'invalid_token', 'This is not a signed-in user token')
    if not claims.get('sub') or not UUID_SHAPE.match(str(claims['sub'])):
        raise AuthError(401, 'invalid_token', 'Invalid token')
    return claims


def _remote_claims(raw: str) -> dict:
    """No local key to check the signature: ask Supabase Auth (it also checks the session)."""
    import jwt
    from services.supabase_client import _anon_key, _shared_user_http
    r = _shared_user_http().get(f'{_supabase_url()}/auth/v1/user',
                                headers={'apikey': _anon_key(), 'Authorization': f'Bearer {raw}'})
    if r.status_code in (401, 403, 404):
        raise AuthError(401, 'invalid_token', 'Invalid or expired token')
    if r.status_code != 200:                 # no answer about this token: never told as a refusal
        raise AuthError(503, 'auth_unavailable', 'Sign-in could not be checked; try again')
    claims = jwt.decode(raw, options={'verify_signature': False, 'verify_aud': False})
    if int(claims.get('exp', 0)) < time.time() - 30:
        raise AuthError(401, 'token_expired', 'The sign-in has expired')
    return claims


def verify_access_token(raw: str) -> dict:
    """Signature, expiry, audience and role of a Supabase access token. Blocking (may fetch JWKS)."""
    import jwt
    try:
        header = jwt.get_unverified_header(raw)
    except jwt.PyJWTError:
        raise AuthError(401, 'invalid_token', 'Invalid token') from None
    alg = header.get('alg')
    opts = {'require': ['exp', 'sub', 'iat']}
    try:
        if alg == 'HS256':
            secret = os.getenv('SUPABASE_JWT_SECRET', '')
            if not secret:
                return _check_claims(_remote_claims(raw))
            claims = jwt.decode(raw, secret, algorithms=['HS256'], audience='authenticated', leeway=30, options=opts)
        elif alg in ('ES256', 'RS256', 'EdDSA'):
            key = _jwks_client().get_signing_key_from_jwt(raw)
            claims = jwt.decode(raw, key.key, algorithms=[alg], audience='authenticated', leeway=30, options=opts)
        else:
            raise AuthError(401, 'invalid_token', 'Unsupported token')
    except jwt.ExpiredSignatureError:
        raise AuthError(401, 'token_expired', 'The sign-in has expired') from None
    except jwt.PyJWKClientConnectionError:   # the signing keys could not be fetched: nothing is known about the token
        raise AuthError(503, 'auth_unavailable', 'Sign-in could not be checked; try again') from None
    except jwt.PyJWKClientError:
        raise AuthError(401, 'invalid_token', 'Invalid token') from None
    except jwt.PyJWTError:
        raise AuthError(401, 'invalid_token', 'Invalid token') from None
    return _check_claims(claims)


_SIGN_IN_STATE = {'missing': False}
# An authenticated request is the session's activity (kalmex_session_touch); the socket's own
# rechecks are not (authenticate_passive). Only the database's own "this session is not active" (false) ends the
# session; a missing answer leaves the decision to the mandatory live sign-in check. A database
# without the function yet (the backend deployed before the migration) is asked again after a pause that grows
# from TOUCH_RETRY_FIRST to TOUCH_RETRY_MOST seconds, so activity starts being recorded without a restart.
_touch_session = ContextVar('kalmex_touch_session', default=True)
TOUCH_RETRY_FIRST, TOUCH_RETRY_MOST = 30.0, 600.0
_TOUCH = {'retry_at': 0.0, 'wait': 0.0}
_clock = time.monotonic


def _touch(headers: dict) -> None:
    from services.supabase_client import _shared_user_http
    if _clock() < _TOUCH['retry_at']:
        return
    # Repeating this timestamp upsert checks the same live session again. A missing
    # answer never grants access: whoami still has to read the current rights.
    for attempt in range(2):
        try:
            # Leave time for the mandatory read even if the first answer never arrives.
            with db_retry.within(db_retry.PAGE_SECONDS / 3):
                touched = _shared_user_http().post(f'{_supabase_url()}/rest/v1/rpc/kalmex_session_touch',
                                                   headers=headers, content='{}')
            if touched.status_code in (401, 403):
                raise AuthError(401, 'invalid_token', 'Invalid or expired token')
            if touched.status_code == 200:
                active = touched.json()
                if active is False:
                    raise AuthError(401, 'session_ended', 'The sign-in has ended; sign in again')
                if active is True:
                    _TOUCH['wait'] = 0.0
                    return
            elif touched.status_code == 404:
                _TOUCH['wait'] = min(TOUCH_RETRY_MOST, max(TOUCH_RETRY_FIRST, _TOUCH['wait'] * 2))
                _TOUCH['retry_at'] = _clock() + _TOUCH['wait']
                return
            elif touched.status_code < 500:
                return
        except AuthError:
            raise
        except Exception as exc:  # bookkeeping cannot replace the sign-in check
            if not (db_retry.is_away(exc) or isinstance(exc, ValueError)):
                break
        if not attempt and (db_retry.remaining() or 0) < 0:
            break
    logger.warning('auth: session activity was not confirmed')


def whoami(raw: str, workspace: Optional[str]) -> dict:
    """Asks the database, with the caller's own token, who they are and what they may do. Blocking.

    kalmex_sign_in_state answers what kalmex_whoami answers plus the two-step facts; a
    database without it yet (the backend deployed before its migration ran) is asked kalmex_whoami."""
    from services.supabase_client import _anon_key, _shared_user_http
    headers = {'apikey': _anon_key(), 'Authorization': f'Bearer {raw}', 'Content-Type': 'application/json'}
    if workspace:
        headers['X-Kalmex-Workspace'] = workspace
    if _touch_session.get():
        _touch(headers)
    body = json.dumps({'p_workspace': workspace})
    r = None
    if not _SIGN_IN_STATE['missing']:
        r = _shared_user_http().post(f'{_supabase_url()}/rest/v1/rpc/kalmex_sign_in_state', headers=headers,
                                     content=body)
        if r.status_code == 404:
            _SIGN_IN_STATE['missing'] = True
            r = None
    if r is None:
        r = _shared_user_http().post(f'{_supabase_url()}/rest/v1/rpc/kalmex_whoami', headers=headers, content=body)
    if r.status_code in (401, 403):
        raise AuthError(401, 'invalid_token', 'Invalid or expired token')
    if r.status_code != 200:
        logger.error('auth: whoami failed with %s', r.status_code)
        raise AuthError(503, 'auth_unavailable', 'Sign-in could not be checked; try again')
    return r.json() or {}


def authenticate_sync(raw: Optional[str], workspace: Optional[str]) -> Principal:
    if not raw:
        raise AuthError(401, 'missing_token', 'Sign in first (Authorization: Bearer <token>)')
    claims = verify_access_token(raw)
    if workspace is not None and not UUID_SHAPE.match(workspace):
        raise AuthError(403, 'not_a_member', 'You are not a member of this business')
    me = whoami(raw, workspace)
    if not me.get('ok'):
        raise AuthError(401, me.get('reason') or 'invalid_token', 'The sign-in has ended; sign in again')
    if str(me.get('person_id')) != str(claims['sub']):
        raise AuthError(401, 'invalid_token', 'Invalid token')
    if workspace and not me.get('workspace_id'):
        raise AuthError(403, 'not_a_member', 'You are not a member of this business')
    factors = me.get('factors') or {}
    metadata = claims.get('user_metadata')
    signup_name = metadata.get('full_name') if isinstance(metadata, dict) else None
    return Principal(signup_name=signup_name if isinstance(signup_name, str) else '',
                     person_id=str(claims['sub']), access_token=raw, workspace_id=me.get('workspace_id'),
                     role=me.get('role'), session_id=claims.get('session_id'), email=claims.get('email'),
                     workspace_name=me.get('workspace_name'),
                     aal=str(me.get('aal') or claims.get('aal') or 'aal1'),
                     factors=tuple(sorted(k for k, n in factors.items() if n)) if isinstance(factors, dict) else (),
                     recovery_codes_left=int(me.get('recovery_codes_left') or 0),
                     two_step_required=bool(me.get('two_step_required')))


# ------------------------------------------------------------------ two-step sign-in

TWO_STEP_ROLES = ('owner', 'admin')


def two_step_required_for(who: Principal) -> bool:
    """Do owners and admins need two-step sign-in? The switch two_step_required of the installation (off; how to switch it on
    stands in docs/self-host/SETTINGS.md). The database decides it in the gate's own call (kalmex_sign_in_state), so the
    backend and the database (kalmex_private.second_step_ok) always give the same answer."""
    return bool(who.workspace_id) and who.two_step_required


def two_step_state(who: Principal) -> str:
    """'ok'; 'confirm': the person has two-step sign-in and this session has not done its second step;
    'setup': an owner or admin of a business that requires two-step sign-in has none yet."""
    if who.aal == 'aal2':
        return 'ok'
    if who.factors:
        return 'confirm'
    if who.role in TWO_STEP_ROLES and two_step_required_for(who):
        return 'setup'
    return 'ok'


def two_step_problem(who: Principal) -> Optional[AuthError]:
    state = two_step_state(who)
    if state == 'confirm':
        return AuthError(403, 'two_step_needed', 'Confirm your two-step sign-in to continue')
    if state == 'setup':
        return AuthError(403, 'two_step_setup_needed',
                         'Owners and admins of this business need two-step sign-in: set it up to continue')
    return None


async def authenticate(raw: Optional[str], workspace: Optional[str]) -> Principal:
    return await asyncio.to_thread(authenticate_sync, raw, workspace)


async def authenticate_passive(raw: Optional[str], workspace: Optional[str]) -> Principal:
    """The same check without counting as the session's activity (a job that works with the person's sign-in)."""
    token = _touch_session.set(False)
    try:
        return await authenticate(raw, workspace)
    finally:
        _touch_session.reset(token)


# ------------------------------------------------------------------ reading credentials from a request

def _headers(scope) -> dict:
    out: dict = {}
    for k, v in scope.get('headers') or []:
        out.setdefault(k.decode('latin-1').lower(), v.decode('latin-1'))
    return out


def bearer_from_header(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    parts = value.split(None, 1)
    if len(parts) == 2 and parts[0].lower() == 'bearer' and parts[1].strip():
        return parts[1].strip()
    return None


def url_credential(scope) -> Optional[str]:
    """The reason to refuse a request whose URL carries a credential, or None."""
    from urllib.parse import parse_qsl, unquote
    qs = scope.get('query_string') or b''
    pairs = parse_qsl(qs.decode('latin-1'), keep_blank_values=True)
    for k, v in pairs:
        name = k.lower()
        if name in TOKEN_QUERY_NAMES:
            return f'credentials are not accepted in the URL (query parameter "{k}")'
        if JWT_SHAPE.search(v):
            return 'credentials are not accepted in the URL'
    if JWT_SHAPE.search(unquote(scope.get('path') or '')):
        return 'credentials are not accepted in the URL'
    return None


def admin_token_ok(headers: dict) -> bool:
    expected = os.getenv('ADMIN_TOKEN', '')
    given = headers.get('x-admin-token', '')
    return bool(expected) and hmac.compare_digest(expected.encode(), given.encode())


# ------------------------------------------------------------------ the gate

class AuthGate:
    """Pure ASGI middleware: one decision per request, before routing, body parsing or route code."""

    def __init__(self, app):
        self.app = app
        self._matched_routes = OrderedDict()
        self._route_generation = None
        self._match_lock = threading.Lock()

    def _match(self, scope):
        """Reuse routing work, never authorization decisions or object checks.

        The ordered route objects form the generation: adding, replacing,
        removing or reordering routes invalidates every match. Only standard
        path/method routes are cached; custom matchers keep their live behavior.
        """
        from fastapi.routing import APIRoute
        from starlette.routing import Route
        router = getattr(scope.get('app'), 'router', None)
        if router is None:
            return None, None, {}
        routes = tuple(router.routes)
        key = (scope['type'], scope.get('method'), scope.get('path'), scope.get('root_path', ''))
        with self._match_lock:
            if (self._route_generation is None or len(self._route_generation) != len(routes)
                    or any(old is not new for old, new in zip(self._route_generation, routes))):
                self._route_generation = routes
                self._matched_routes.clear()
                self._cache_routes = all(type(r) in (Route, APIRoute) for r in routes)
            if not self._cache_routes:
                return self._scan_match(scope)
            hit = self._matched_routes.get(key)
            if hit is None:
                hit = self._scan_match(scope)
                if hit[0] is not None:
                    self._matched_routes[key] = hit
                    if len(self._matched_routes) > 1024:
                        self._matched_routes.popitem(last=False)
            else:
                self._matched_routes.move_to_end(key)
            return hit[0], hit[1], dict(hit[2])

    @staticmethod
    def _scan_match(scope):
        from starlette.routing import Match
        app = scope.get('app')
        router = getattr(app, 'router', None)
        if router is None:
            return None, None, {}
        for route in router.routes:
            try:
                match, child = route.matches(scope)
            except Exception:
                continue
            if match == Match.FULL:
                return route, getattr(route, 'path_format', None) or getattr(route, 'path', None), (child or {}).get('path_params') or {}
        return None, None, {}

    async def __call__(self, scope, receive, send):
        if scope['type'] == 'websocket':          # refused here, so a socket route somebody adds is never open to everyone
            await receive()
            return await send({'type': 'websocket.close'})
        if scope['type'] != 'http':               # the server's own start and end
            return await self.app(scope, receive, send)
        # How long this request may wait for the database is named here, once, for every call it makes together
        # (services/db_retry.py): a page read gets the shorter end, any other request the request's.
        answered = False

        async def watch(message):
            nonlocal answered
            answered = answered or message.get('type') == 'http.response.start'
            await send(message)
        with db_retry.caller('page' if scope.get('method', 'GET') in ('GET', 'HEAD') else 'request'):
            try:
                return await self._gate(scope, receive, watch)
            except Exception as exc:
                # the database gave no answer while the gate read who is asking: nothing was decided, so the screen
                # gets a refusal it can read and ask again (it got no answer at all and the home stood empty)
                if answered or not db_retry.is_away(exc):
                    raise
                logger.warning('the database did not answer the sign-in check (%s)', type(exc).__name__)
                # Only the gate can certify that a chat writer has not even been entered.
                preflight = (scope.get('method') == 'POST' and scope.get('path', '').endswith('/requests')
                             and scope.get('path', '').startswith('/brain/v2/chats/')
                             and not scope.get('state', {}).get('principal'))
                code = 'auth_unavailable' if preflight else 'service_unavailable'
                return await self._deny(scope, receive, send, 503, code,
                                        'the database did not answer the sign-in check', retry_after=2)

    async def _gate(self, scope, receive, send):
        method = scope.get('method', 'GET')
        if method == 'OPTIONS':
            return await self.app(scope, receive, send)
        route, template, path_params = self._match(scope)
        if route is None:
            return await self.app(scope, receive, send)       # 404 / 405 from the router
        rule = route_rule(method, template)
        kind = rule['kind']
        headers = _headers(scope)
        problem = url_credential(scope)
        if problem:
            return await self._deny(scope, receive, send, 401, 'token_in_url', problem)
        from services import supabase_client as db

        from services.security_rates import COUNTED_BY_ROUTE, edge_identity, edge_limited
        if kind in ('public', 'admin') and f'{method} {template}' not in COUNTED_BY_ROUTE:
            if await edge_limited(kind, edge_identity(scope)):
                return await self._deny(scope, receive, send, 429, 'rate_limited',
                                        'Too many requests; try again later', retry_after=60)
        if kind == 'public':
            with db.request_access(db.RequestAccess(route=template)):
                return await self.app(scope, receive, send)
        if kind == 'admin':
            if not admin_token_ok(headers):
                return await self._deny(scope, receive, send, 401, 'admin_only', 'unauthorized')
            with db.service_scope(f'admin:{method} {template}'):
                from services.operator_audit import record
                await asyncio.to_thread(record, method, template)
                return await self.app(scope, receive, send)

        # account and workspace routes: a signed-in person
        raw = bearer_from_header(headers.get('authorization'))
        requested = (headers.get(WORKSPACE_HEADER) or '').strip() or None
        # A proven refusal grants no access. Repeating it for the exact token
        # and business avoids spending shared database capacity on a flood.
        from services import rate_limits
        from services.rate_denials import denials
        if kind == 'workspace' and rate_limits.enabled():
            cached = denials.get(raw, requested)
            if cached:
                limit_scope, retry = cached
                return await self._deny(scope, receive, send, 429, 'rate_limited',
                                        f'Too many requests for this {limit_scope}; try again in {retry} s',
                                        retry_after=retry)
        try:
            who = await authenticate(raw, requested)
        except AuthError as e:
            # Naming a business the person does not belong to is refused on every route, account
            # routes included; the web app then forgets that business and asks again without it.
            return await self._deny(scope, receive, send, e.status, e.code, e.message)
        if kind == 'account' and await edge_limited(kind, who.person_id, who.access_token):
            return await self._deny(scope, receive, send, 429, 'rate_limited',
                                    'Too many requests; try again later', retry_after=60)
        if kind == 'workspace' and not who.workspace_id:
            return await self._deny(scope, receive, send, 403, 'no_workspace', 'Create or join a business first')
        if kind == 'workspace':
            # per business and per person, counted in the database (services/rate_limits.py),
            # before the role and object checks, so a business over its limit costs no lookup of a path id
            from services import rate_limits
            count_started = time.monotonic()
            verdict = await rate_limits.check(who)
            if verdict.limited:
                if requested == who.workspace_id:
                    denials.remember(raw, requested, verdict, count_started)
                scope.setdefault('state', {})['principal'] = who
                return await self._deny(scope, receive, send, 429, 'rate_limited',
                                        f'Too many requests for this {verdict.scope}; try again in {verdict.retry_after} s',
                                        retry_after=verdict.retry_after)
        if kind == 'workspace' and rule.get('role') and not who.has_role(rule['role']):
            return await self._deny(scope, receive, send, 403, 'needs_role',
                                    'Only an owner or admin of this business can change this')
        problem = two_step_problem(who) if kind == 'workspace' else None
        if problem is not None:
            return await self._deny(scope, receive, send, problem.status, problem.code, problem.message)
        for table, value in (object_checks(template, path_params) if kind == 'workspace' else []):
            if not await asyncio.to_thread(object_exists, who.access_token, who.workspace_id, table, value):
                # a chat item (a row that belongs to a chat) gets the one outcome every screen draws the same way
                # (services/chat_outcome.py): nothing is said about whose it is or whether its chat is in the trash
                from services.chat_outcome import UNAVAILABLE, is_chat_item
                if is_chat_item(table):
                    return await self._deny(scope, receive, send, 404, UNAVAILABLE, UNAVAILABLE)
                return await self._deny(scope, receive, send, 404, 'not_found', 'Not found in this business')
        scope.setdefault('state', {})['principal'] = who
        token = _principal.set(who)
        try:
            with db.request_access(db.RequestAccess(who.access_token, who.workspace_id, template)):
                from services.tenancy import workspace_context
                country = None
                if method == 'POST' and template == '/brain/v2/chats/{cid}/requests':
                    from services.geo import client_ip, country_of
                    country = await asyncio.to_thread(country_of, client_ip(scope))
                with workspace_context(who.workspace_id, who.role, who.person_id, country=country):
                    if who.workspace_id:
                        # the workspace's settings and keys, loaded off the event loop
                        from services.connections import warm
                        try:
                            await warm(who.workspace_id)
                        except Exception as e:  # noqa: BLE001 - routes then read defaults, never fail
                            logger.warning('auth: workspace settings not loaded: %s', type(e).__name__)
                    return await self.app(scope, receive, send)
        finally:
            _principal.reset(token)

    @staticmethod
    async def _deny(scope, receive, send, status: int, code: str, message: str, retry_after: int | None = None):
        # the code only: the words are a note for the log (services/refusals.py)
        logger.info('denied %s: %s', code, message)
        body = json.dumps({'detail': code, 'code': code}).encode()
        headers = [(b'content-type', b'application/json'), (b'content-length', str(len(body)).encode())]
        if status == 401:
            headers.append((b'www-authenticate', b'Bearer'))
        if retry_after:
            headers.append((b'retry-after', str(int(retry_after)).encode()))
        await send({'type': 'http.response.start', 'status': status, 'headers': headers})
        await send({'type': 'http.response.body', 'body': body})


# The open live lines of this process (services/live/watch.py, watch_line): removing a member, a role change and a
# sign-in that ended close that person's lines at once, on every process.
_OPEN_LINES: dict = {}
_ACCESS_WATCH: dict = {'task': None, 'last': None}


def access_events_seconds() -> float:
    try:
        return max(0.1, float(os.getenv('KALMEX_WS_ACCESS_EVENTS_SECONDS', '1')))
    except ValueError:
        return 1.0


def access_params():
    """Capture only sessions we will actually check. New lines wait for the next snapshot."""
    watched = [(w, str(w.who.session_id)) for w in list(_OPEN_LINES.values())
               if w.who.session_id and not w.revoked.is_set()]
    ids = sorted({sid for _, sid in watched if UUID_SHAPE.match(sid)})
    return watched, {'p_sessions': ids, 'p_after': _ACCESS_WATCH['last']}


async def apply_access(watched, snapshot):
    """Process revocations before publishing any live wake. Never cache a session decision."""
    from datetime import datetime
    for row in snapshot['events']:
        when = datetime.fromisoformat(str(row['created_at']).replace('Z', '+00:00')).timestamp()
        reason = ('You are no longer a member of this business' if row['kind'] == 'removed'
                  else 'Your role in this business changed')
        await close_lines(str(row['person_id']), str(row['workspace_id']), 4403, reason,
                          opened_before=when + 2)
    _ACCESS_WATCH['last'] = snapshot['cursor']
    alive = set(snapshot['alive'])
    ended = [w for w, sid in watched if sid not in alive and str(w.who.session_id) == sid]
    await revoke_all(ended, 4401, 'This sign-in ended (signed out on another device)')


async def _watch_access_events():
    """One snapshot for sessions, access events and any due live marks, on the faster clock."""
    from services.background.backoff import Backoff
    from services.live import watch
    from services.supabase_client import get_supabase, service_scope

    def access_only(params):
        with service_scope('job:access_events'), db_retry.within(0):
            return get_supabase().rpc('kalmex_live_marks', {'p_keys': [], **params}).execute().data

    retry = Backoff()
    next_marks = 0.0
    try:
        while _OPEN_LINES:
            now = time.monotonic()
            period = access_events_seconds()
            try:
                combined = now >= next_marks and await watch.tick()
                if combined:
                    next_marks = now + watch.PERIOD
                    if watch.status()['state'] == 'failing':
                        # A failed marks read must not disable the access check.
                        next_marks = now + watch.failure_delay()
                        combined = False
                if not combined:
                    watched, params = access_params()
                    await apply_access(watched, await asyncio.to_thread(access_only, params))
            except Exception as exc:  # noqa: BLE001 - asked again after a pause; a line ends at its window anyway
                logger.debug('access announcements unavailable: %s', type(exc).__name__)
                await asyncio.sleep(retry.failed(period))
                continue
            retry.reset()
            deadline = now + period
            if watch.lines():
                deadline = min(deadline, next_marks)
            await asyncio.sleep(max(0.0, deadline - time.monotonic()))
    finally:
        try:
            mine = _ACCESS_WATCH['task'] is asyncio.current_task()
        except RuntimeError:             # closed with its loop: a newer watcher may already run
            mine = False
        if mine:
            _ACCESS_WATCH['task'] = None


def watch_line(line) -> None:
    """A live line (services/live/watch.Line: who, opened, loop, revoked, revoke) is closed by close_lines,
    close_session_lines and the access announcements and ended sign-ins that _watch_access_events reads on every process."""
    _OPEN_LINES[id(line)] = line


def unwatch_line(line) -> None:
    _OPEN_LINES.pop(id(line), None)


def _ensure_access_watch():
    task = _ACCESS_WATCH['task']
    # a watcher whose event loop has closed (a test client's loop that served an earlier line) never runs again:
    # it is replaced in this loop (in a deployed process one loop serves every connection)
    if task is not None and not task.done() and not task.get_loop().is_closed():
        return
    import contextvars
    # a clean context: the watcher works for the whole process, never inside one person's request
    _ACCESS_WATCH['task'] = asyncio.get_running_loop().create_task(_watch_access_events(),
                                                                   context=contextvars.Context())


async def close_lines(person_id: str, workspace_id: str | None = None, code: int = 4403,
                      reason: str = 'Your membership in this business changed',
                      opened_before: float | None = None) -> int:
    """Close this process's live lines of one person (in one business, or in all); with opened_before, only
    lines opened before that time (a line opened after a role change already carries the new role)."""
    hits = [w for w in list(_OPEN_LINES.values()) if w.who.person_id == str(person_id)
            and (workspace_id is None or w.who.workspace_id == str(workspace_id))
            and (opened_before is None or w.opened <= opened_before)]
    await revoke_all(hits, code, reason)
    return len(hits)


async def revoke_all(watches: list, code: int, reason: str) -> None:
    """Close these lines. Lines served by another event loop of this process go first (closing one of
    this loop's may end the loop's last connection, and the caller with it), each given a few seconds:
    a loop that has stopped never runs the close, and must not hold the caller forever."""
    here = asyncio.get_running_loop()
    for w in [w for w in watches if w.loop is not here]:
        try:
            await asyncio.wait_for(asyncio.wrap_future(asyncio.run_coroutine_threadsafe(w.revoke(code, reason), w.loop)), 5)
        except (RuntimeError, asyncio.TimeoutError):       # that loop is gone: its line went with it
            _OPEN_LINES.pop(id(w), None)
    for w in [w for w in watches if w.loop is here]:
        await w.revoke(code, reason)


async def close_session_lines(person_id: str, *, sessions=None, keep_session=None, code: int = 4401,
                              reason: str = 'This sign-in ended') -> int:
    """Close this process's live lines of one person's sign-in sessions (`sessions`), or of
    every session but `keep_session`."""
    wanted = {str(x) for x in sessions} if sessions is not None else None
    hits = [w for w in list(_OPEN_LINES.values())
            if str(w.who.person_id) == str(person_id)
            and (wanted is None or str(w.who.session_id) in wanted)
            and (keep_session is None or str(w.who.session_id) != str(keep_session))]
    await revoke_all(hits, code, reason)
    return len(hits)


# ------------------------------------------------------------------ dependencies for routes

def _require_principal() -> Principal:
    who = _principal.get()
    if who is None:
        # Only reachable if a route outside the gate (a test app) forgot to override the dependency.
        raise Refused(401, 'missing_token', 'Sign in first')
    return who


async def current_principal() -> Principal:
    """The signed-in caller (person, active workspace, role)."""
    return _require_principal()


async def current_user() -> str:
    """The ACTIVE WORKSPACE id: the tenant key every business row's user_id column holds."""
    who = _require_principal()
    if not who.workspace_id:
        raise Refused(403, 'no_workspace', 'Create or join a business first')
    return who.workspace_id


def require_role(minimum: str):
    """Dependency factory: the caller needs at least this role in the active workspace."""
    if minimum not in ROLES:
        raise ValueError(minimum)

    async def check() -> Principal:
        who = _require_principal()
        if not who.workspace_id or not who.has_role(minimum):
            raise Refused(403, 'needs_role', f'This needs the {minimum} role in this business')
        return who
    check.__name__ = f'require_{minimum}'
    return check
