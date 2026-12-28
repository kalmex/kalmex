"""Connect, reconnect and disconnect.

    start(workspace, 'google', '', ['mail'])                   -> {'authorize_url': ...}   owners and admins; with no
                                                                  name the connection is named after the account
    start(workspace, 'google', 'Sales mailbox', ['mail'])      -> the same, with a name the person gave
    start(workspace, 'google', reconnect=<connection id>)      -> the same, renewing one connection: it asks for what
                                                                  needs reconnecting (every service when the account
                                                                  itself was refused, else only the services whose
                                                                  permission is missing; the provider includes the
                                                                  earlier grants)
    complete(workspace, state, code)                           -> the connection, connected
    disconnect(workspace, <connection id>)                     -> the provider revoked it, the vault holds nothing

The sign-in:
  1. start: a state of 256 random bits (prefixed with the workspace id, which is not secret), stored only as
     a keyed hash in kalmex_connection_attempts (single use, 10 minutes); the PKCE verifier is derived from
     the state with a server key, so it is never stored anywhere; the person's browser goes to the provider.
  2. the provider sends the browser to the backend's return address (GET /connections/oauth/return), which
     reads nothing and writes nothing: it hands the answer on to the web app in the URL fragment (never sent
     to a server again, never in a log).
  3. complete: the web app posts the state and the code with the person's own token. The attempt must be
     this person's, in this business, unused and fresh; then the code is exchanged (the verifier and the
     platform app's secret prove it is ours), and the connection and its tokens are stored in ONE database
     transaction. A crash anywhere before that transaction leaves no connection; the next Connect starts
     afresh and succeeds. Someone else's link cannot connect their mailbox into another business: the
     attempt is looked up with the signed-in person's own token in the business it was started in.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import re
import secrets
import uuid
from typing import Optional

from services.connectors import registry, store
from services.connectors.base import ConnectFailed, NotConfigured, for_business, redirect_uri

logger = logging.getLogger(__name__)

FLAG = 'connections'
UUID = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')
STATE = re.compile(r'^[0-9a-f-]{36}\.[A-Za-z0-9_-]{40,64}$')
LABEL_MAX = 80


def _key() -> bytes:
    from services.supabase_client import derived_secret
    k = derived_secret(b'kalmex-connections-state-v1')
    if not k:
        raise NotConfigured('this server has no secret to protect sign-ins (its database service key is not set)')
    return k


def state_hash(state: str) -> str:
    return hmac.new(_key(), b'hash\0' + state.encode(), hashlib.sha256).hexdigest()


def code_verifier(state: str) -> str:
    """43 characters of the unreserved set (base64url of 32 bytes), derived, never stored."""
    return base64.urlsafe_b64encode(hmac.new(_key(), b'pkce\0' + state.encode(), hashlib.sha256).digest()).decode().rstrip('=')


def code_challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode('ascii')).digest()).decode().rstrip('=')


def new_state(workspace_id: str) -> str:
    return f'{workspace_id}.{secrets.token_urlsafe(32)}'


def workspace_of(state: str) -> Optional[str]:
    if not isinstance(state, str) or not STATE.match(state):
        return None
    ws = state.split('.', 1)[0]
    return ws if UUID.match(ws) else None


TAKEN = 'This account is already connected by someone else in the business.'


def flag_on(workspace_id: str) -> bool:
    from services.feature_flags import flag_on as on
    return on(FLAG, workspace_id)


# ------------------------------------------------------------------ connect

def start(workspace_id: str, provider: str, label: str = '', services=(), *, reconnect: Optional[str] = None) -> dict:
    with for_business(workspace_id), _app_of(workspace_id, registry.adapter(provider), reconnect):
        return _start(workspace_id, provider, label, services, reconnect)


def _app_of(workspace_id: str, a, connection_id: Optional[str]):
    """Signing in again to a connected account uses the app it was connected with (google.py: an own server can hold several)."""
    current = store.row(workspace_id, connection_id) if connection_id else None
    kept = store.tokens(workspace_id, connection_id, int(current.get('token_version') or 0))[1] if current else ''
    return a.app_of(kept or '')


def _start(workspace_id: str, provider: str, label: str, services, reconnect: Optional[str]) -> dict:
    a = registry.adapter(provider)
    ok, why = a.configured()
    if not ok:
        raise NotConfigured(why)
    login_hint = None
    if reconnect:
        current = store.row(workspace_id, reconnect)
        if current is None:
            raise ConnectFailed('gone', 'This connection was removed', 404)
        if current['provider'] != provider:
            raise ConnectFailed('provider', 'This connection belongs to another service', 409)
        services = a.to_reconnect(current) or list(a.services)[:1]
        label, login_hint = current['label'], current.get('account_name') or None
    else:
        label = ' '.join(str(label or '').split())[:LABEL_MAX]
        services = [s for s in dict.fromkeys(services or ()) if s in a.services]
        if not services:
            raise ConnectFailed('services', f'Choose what Kalmex may use: {", ".join(a.services)}', 422)
    state = new_state(workspace_id)
    if not reconnect and not label:
        label = unnamed(provider, state)     # named after the account that signs in, at complete
    scopes = a.scopes_for(services)
    try:
        store.begin(workspace_id, provider, label, services, scopes, state_hash(state), reconnect, login_hint)
    except Exception as exc:  # noqa: BLE001 - the database's refusals become plain answers
        problem, _ = _db_problem(exc)
        if problem == 'label_taken':
            raise ConnectFailed('label', 'Another connection of this business has that name', 409) from None
        if problem == 'gone':
            raise ConnectFailed('gone', 'This connection was removed', 404) from None
        raise
    url =a.authorize_url(state=state, code_challenge=code_challenge(code_verifier(state)), scopes=scopes,
                          redirect_uri=redirect_uri(), login_hint=login_hint or '')
    return {'authorize_url': url, 'provider': provider, 'label': label, 'services': services,
            'reconnect': reconnect}


def unnamed(provider: str, state: str) -> str:
    """The stand-in name of a connection started without one (the Connections window never asks for a name, S23 -
    CONNECTIONS-LIST): derived from its sign-in's state, so only that sign-in's complete recognises it and renames the
    new connection after the account's own address. It is never typed by a person and never shown by the window."""
    return f'{provider}:{state_hash(state)[:16]}'


def _named_after_account(workspace_id: str, connection_id: str, provisional: str, account: str) -> None:
    """A new connection started without a name takes the address of the account that signed in (the label stays
    unique in the business: a second connection with the same address gets ' (2)' and so on). Only a connection
    still holding its sign-in's stand-in name is renamed; a renewed connection keeps the name it has."""
    row = store.row(workspace_id, connection_id)
    name = ' '.join(str(account or '').split())
    if not row or row.get('label') != provisional or not name:
        return
    for n in range(1, 10):
        suffix = '' if n == 1 else f' ({n})'
        try:
            store.rename(workspace_id, connection_id, name[:LABEL_MAX - len(suffix)] + suffix)
            return
        except Exception as exc:  # noqa: BLE001 - a taken name tries the next; anything else leaves the stand-in
            if _db_problem(exc)[0] != 'label_taken':
                logger.warning('connection %s kept its stand-in name (%s)', connection_id, type(exc).__name__)
                return


def _db_problem(exc: Exception) -> tuple[str, str]:
    """(code, text) of a refusal raised by the connection functions ('connection_<code>: <text>')."""
    text = str(getattr(exc, 'message', '') or exc)
    m = re.search(r'connection_([a-z_]+)(?::([0-9a-f-]{36}))?:?\s*(.*)', text)
    return (m.group(1), m.group(2) or m.group(3)) if m else ('', text)


def _claim(workspace_id: str, state: str) -> dict:
    try:
        attempt = store.claim(workspace_id, state_hash(state))
    except Exception as exc:  # noqa: BLE001 - the database's refusal becomes a plain answer
        code, _ = _db_problem(exc)
        if code == 'attempt_unknown':
            raise ConnectFailed('expired', 'This sign-in expired or was already used. Start again from Connections.',
                                410) from None
        raise
    if not attempt or not attempt.get('attempt_id'):
        raise ConnectFailed('expired', 'This sign-in expired or was already used. Start again from Connections.', 410)
    return attempt


def complete(workspace_id: str, state: str, code: str = '', error: str = '') -> dict:
    if workspace_of(state) is None:
        raise ConnectFailed('state', 'This sign-in link is not one Kalmex made', 400)
    if workspace_of(state) != str(workspace_id):
        raise ConnectFailed('other_business', 'This sign-in was started in another business. Open that business '
                            'and connect again.', 409)
    attempt = _claim(workspace_id, state)
    if error or not code:
        # the person said no at the provider (or the provider refused): the attempt is used up, nothing stored
        return {'outcome': 'cancelled', 'reason': str(error or 'no_code')[:60], 'connection': None}
    a = registry.adapter(attempt['provider'])
    with for_business(workspace_id), _app_of(workspace_id, a, attempt.get('connection_id')):
        grant = a.exchange(code=code, code_verifier=code_verifier(state), redirect_uri=redirect_uri())
    # The account works (the provider exchanged the code): its own state is connected. What it granted is what the
    # provider's token response confirms (grant.scopes: with the earlier grants included, the whole grant), stored
    # whole; a service whose scopes are not among them shows needs reconnecting on its own (base.service_state).
    status, reason = 'connected', None
    target = attempt.get('connection_id')
    if not target:
        same = [r for r in store.rows(workspace_id, a.provider) if r.get('account_id') == grant.account_id]
        target = str(same[0]['id']) if same else str(uuid.uuid4())
    connection_id = str(target)
    for _ in range(2):
        sealed_refresh = store.seal(workspace_id, connection_id, 'refresh', grant.refresh_token) if grant.refresh_token else None
        sealed_access = store.seal(workspace_id, connection_id, 'access', grant.access_token)
        try:
            store.complete(workspace_id, attempt['attempt_id'], connection_id, grant, status, reason, sealed_refresh,
                           sealed_access, None)
            break
        except Exception as exc:  # noqa: BLE001 - the database's refusals become plain answers
            problem, detail = _db_problem(exc)
            if problem == 'same_account' and UUID.match(detail or '') and detail != connection_id:
                # the account is connected here already. Renew that one only when this person may see it (an owner any,
                # an admin their own: the database's row rule answers); an account somebody else connected stays as it
                # is, the sign-in is refused and nothing of that row changes
                if store.row(workspace_id, detail) is None:
                    raise ConnectFailed('account_taken', TAKEN, 409) from None
                connection_id = detail
                continue
            if problem == 'account_taken':
                # the database refused: this account is somebody else's in the business (S18.323 repair)
                raise ConnectFailed('account_taken', TAKEN, 409) from None
            if problem == 'other_account':
                raise ConnectFailed('other_account', f'You signed in at {a.label} as {grant.account_name or "another account"}, '
                                    'but this connection is for another account. Nothing changed; reconnect with '
                                    'the same account.', 409) from None
            if problem == 'attempt_unknown':
                raise ConnectFailed('expired', 'This sign-in expired or was already used. Start again from '
                                    'Connections.', 410) from None
            if problem == 'label_taken':
                raise ConnectFailed('label', 'Another connection of this business has that name', 409) from None
            raise
    store.forget(workspace_id, connection_id)
    if not attempt.get('connection_id'):
        _named_after_account(workspace_id, connection_id, unnamed(a.provider, state), grant.account_name)
    row = store.row(workspace_id, connection_id)
    # every service the connection holds now (this sign-in's and the earlier ones'), each judged by the granted scopes
    held = list((row or {}).get('services') or attempt.get('services') or [])
    missing = a.missing(held, (row or {}).get('scopes') or grant.scopes)
    outcome = 'needs_reconnect' if missing else 'connected'
    logger.info('connection %s connected for one workspace (%s)', connection_id, outcome)
    return {'outcome': outcome, 'missing': missing, 'connection': store.public(row) if row else None}


# ------------------------------------------------------------------ disconnect

def disconnect(workspace_id: str, connection_id: str, *, force: bool = False) -> dict:
    """The provider's revoke endpoint first (when it has one), then the tokens and the row in one
    transaction. When the provider cannot be reached nothing is removed (so the grant is never left
    behind unseen), unless the person chose to remove it anyway (force).

    Before anything is sent to the provider, the database checks that this person may change this connection
    (store.may_change, owners and admins, with the person's own token): a member's refused disconnect never
    ends the business's grant, even if a route lost its own role checks (VERIFY.md W6)."""
    row = store.row(workspace_id, connection_id)
    if row is None:
        raise ConnectFailed('gone', 'This connection was removed', 404)
    if not store.may_change(workspace_id, connection_id):
        raise ConnectFailed('gone', 'This connection was removed', 404)
    a = registry.adapter(row['provider'])
    outcome = 'unsupported'
    if a.revocable:
        access, refresh = store.tokens(workspace_id, connection_id, int(row.get('token_version') or 0))
        token = refresh or access
        if not a.alone(token) and store.shared(workspace_id, connection_id):
            outcome = 'kept_in_use_elsewhere'
        else:
            if token:
                result = a.revoke(token)
                outcome = result.outcome
                if outcome == 'unreachable' and not force:
                    raise ConnectFailed('revoke_unreachable', f'{a.label} could not be reached, so its access was not '
                                        'revoked and nothing was removed. Try again, or remove it without revoking.', 502)
            else:
                outcome = 'no_token'
    removed = store.remove(workspace_id, connection_id)
    logger.info('connection %s disconnected for one workspace (provider: %s, %s values removed)',
                connection_id, outcome, removed)
    return {'removed': True, 'tokens_removed': removed, 'provider_revoke': outcome}
