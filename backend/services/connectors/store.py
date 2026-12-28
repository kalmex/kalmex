"""Connection rows and their tokens.

The rows are in public.kalmex_connections (members read them with their own token); the tokens only in
S08's vault (public.workspace_secrets), one pair per connection, encrypted by services/vault.py:

    conn:<connection id>:refresh      the lasting grant
    conn:<connection id>:access       the short-lived access token (its expiry is the row's access_expires_at)

Every write goes through a database function of migration 20261026180000 (guarded by the next one), so a
connection and its tokens are always written, and removed, in one transaction. The owner-and-admin
functions run with the person's own token; the three server functions (lease, refreshed token, state)
run with the service role bound to the request's or the job's own workspace
(services/supabase_client.ServerFunctionRequest, scope 'connections:<function>').
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime
from typing import Optional

from services.connectors.base import ConnectionInfo

logger = logging.getLogger(__name__)

TABLE = 'kalmex_connections'
COLUMNS = ('id,provider,label,services,account_id,account_name,scopes,status,status_reason,status_detail,failures,'
           'access_expires_at,token_version,checked_at,check_ok_at,created_at,created_by,updated_at')


def secret_name(connection_id: str, kind: str) -> str:
    if kind not in ('refresh', 'access'):
        raise ValueError(kind)
    return f'conn:{connection_id}:{kind}'


def _db():
    from services.supabase_client import get_supabase
    return get_supabase()


def called(row: dict) -> str:
    """What an account is called for a person and the model, everywhere: its address, or its saved name without one."""
    return str(row.get('account_name') or row.get('label') or '').strip()


def info(row: dict) -> ConnectionInfo:
    return ConnectionInfo(id=str(row['id']), provider=str(row.get('provider') or ''), label=str(row.get('label') or ''),
                          account_name=str(row.get('account_name') or ''), status=str(row.get('status') or ''),
                          reason=str(row.get('status_reason') or ''), detail=str(row.get('status_detail') or ''))


# ------------------------------------------------------------------ reading rows (the caller's own rights)

def rows(workspace_id: str, provider: Optional[str] = None, *, client=None) -> list[dict]:
    q = (client if client is not None else _db()).table(TABLE).select(COLUMNS).eq('user_id', str(workspace_id))
    if provider:
        q = q.eq('provider', provider)
    return q.order('created_at').order('id').execute().data or []


def row(workspace_id: str, connection_id: str) -> Optional[dict]:
    got = (_db().table(TABLE).select(COLUMNS).eq('user_id', str(workspace_id)).eq('id', str(connection_id))
           .limit(1).execute().data or [])
    return got[0] if got else None


def visible(row: dict, role: str | None, person_id: str | None = None) -> bool:
    """Whether this person sees this account: an owner sees every one; an admin sees the accounts they connected
    themselves (the row records who: `created_by`); everyone else sees none (private_account_access.hidden_reason)."""
    from services.private_account_access import serves, sees_own

    if serves(role):
        return True
    return bool(sees_own(role) and person_id and str(row.get('created_by') or '') == str(person_id))


def public(r: dict) -> dict:
    """What screens and responses show of a connection: never a token, never the lease. `service_states`: each
    service's own state from the record (base.ConnectionAdapter.service_state), the state a service row shows."""
    keep = ('id', 'provider', 'label', 'services', 'account_name', 'scopes', 'status', 'status_reason',
            'status_detail', 'failures', 'access_expires_at', 'checked_at', 'check_ok_at', 'created_at', 'updated_at')
    out = {k: r.get(k) for k in keep}
    out['service_states'] = service_states(r)
    return out


def service_states(r: dict) -> dict:
    from services.connectors import registry
    try:
        return registry.adapter(r.get('provider')).service_states(r)
    except KeyError:
        return {}


# ------------------------------------------------------------------ owners and admins (their own token)

def rpc(name: str, params: dict):
    return _db().rpc(name, params).execute().data


def begin(workspace_id, provider, label, services, scopes, state_hash, connection_id=None, login_hint=None) -> str:
    return str(rpc('kalmex_connection_begin', {
        'p_user': str(workspace_id), 'p_provider': provider, 'p_label': label, 'p_services': list(services),
        'p_scopes': list(scopes), 'p_state_hash': state_hash, 'p_connection': connection_id,
        'p_login_hint': login_hint}))


def claim(workspace_id, state_hash) -> dict:
    got = rpc('kalmex_connection_claim', {'p_user': str(workspace_id), 'p_state_hash': state_hash}) or []
    return got[0] if isinstance(got, list) and got else (got or {})


def complete(workspace_id, attempt_id, connection_id, grant, status, reason, sealed_refresh, sealed_access,
             refresh_hint) -> str:
    return str(rpc('kalmex_connection_complete', {
        'p_user': str(workspace_id), 'p_attempt': str(attempt_id), 'p_connection': str(connection_id),
        'p_account': grant.account_id, 'p_account_name': grant.account_name, 'p_scopes': list(grant.scopes),
        'p_status': status, 'p_reason': reason, 'p_access_expires': grant.expires_at.isoformat(),
        'p_master': sealed_access['key_id'],
        'p_refresh_cipher': sealed_refresh['ciphertext'] if sealed_refresh else None,
        'p_refresh_nonce': sealed_refresh['nonce'] if sealed_refresh else None, 'p_refresh_hint': refresh_hint,
        'p_access_cipher': sealed_access['ciphertext'], 'p_access_nonce': sealed_access['nonce']}))


def remove(workspace_id, connection_id) -> int:
    n = rpc('kalmex_connection_remove', {'p_user': str(workspace_id), 'p_connection': str(connection_id)})
    forget(workspace_id, connection_id)
    return int(n or 0)


def may_change(workspace_id, connection_id) -> bool:
    """The database's answer, with the person's own token, before anything is sent to the provider: may this
    person change (disconnect) this connection? Owners and admins of the business (raises otherwise); False when
    the business holds no such connection (migration 20261026210000)."""
    return bool(rpc('kalmex_connection_may_change', {'p_user': str(workspace_id), 'p_connection': str(connection_id)}))


def rename(workspace_id, connection_id, label):
    rpc('kalmex_connection_rename', {'p_user': str(workspace_id), 'p_connection': str(connection_id), 'p_label': label})


# ------------------------------------------------------------------ the server's own functions

def lease(workspace_id, connection_id, holder, seconds=30) -> bool:
    return bool(rpc('kalmex_connection_lease', {'p_user': str(workspace_id), 'p_connection': str(connection_id),
                                                'p_holder': holder, 'p_seconds': int(seconds)}))


def store_access(workspace_id, connection_id, holder, sealed_access, expires_at: datetime, sealed_refresh=None,
                 refresh_hint=None) -> Optional[int]:
    v = rpc('kalmex_connection_store_access', {
        'p_user': str(workspace_id), 'p_connection': str(connection_id), 'p_holder': holder,
        'p_master': sealed_access['key_id'], 'p_access_cipher': sealed_access['ciphertext'],
        'p_access_nonce': sealed_access['nonce'], 'p_access_expires': expires_at.isoformat(),
        'p_refresh_cipher': sealed_refresh['ciphertext'] if sealed_refresh else None,
        'p_refresh_nonce': sealed_refresh['nonce'] if sealed_refresh else None, 'p_refresh_hint': refresh_hint})
    return int(v) if v is not None else None


def set_status(workspace_id, connection_id, status, reason='', detail='', holder=None) -> str:
    return str(rpc('kalmex_connection_set_status', {
        'p_user': str(workspace_id), 'p_connection': str(connection_id), 'p_holder': holder, 'p_status': status,
        'p_reason': (reason or '')[:60] or None, 'p_detail': (detail or '')[:300] or None}) or '')


def scope_lost(workspace_id, connection_id, version: int, scopes) -> bool:
    """The provider refused these scopes for the token of `version`: they leave what the account has granted, so only
    their service needs reconnecting (migration 20261207120000). False when a newer token was stored meanwhile."""
    return bool(rpc('kalmex_connection_scope_lost', {'p_user': str(workspace_id), 'p_connection': str(connection_id),
                                                     'p_version': int(version), 'p_scopes': list(scopes)}))


def version_of(workspace_id, connection_id, access: str) -> Optional[int]:
    """Return the database version only when its vault access token is the refused token."""
    from services import vault

    current = row(workspace_id, connection_id)
    if not current or not access:
        return None
    # Read the version first. A refresh during or after the vault read advances the
    # version, so scope_lost's conditional write cannot affect that newer token.
    name = secret_name(connection_id, 'access')
    entries = vault._rows(workspace_id, [name])
    if entries and vault.decrypt(str(workspace_id), name, entries[0]) == access:
        return int(current['token_version'])
    return None


def owner_look(workspace_id) -> bool:
    """One yes or no for the system check of a person who may not see every account: does any account of the business
    stand in a state other than connected (server only; no id, label, address or reason, S18.323)."""
    return bool(rpc('kalmex_connections_owner_look', {'p_user': str(workspace_id)}))


def shared(workspace_id, connection_id) -> bool:
    """Does another connection (in any business) hold the same provider account? Then revoking at the
    provider would also end that one's grant (one platform app per provider, one grant per account)."""
    return bool(rpc('kalmex_connection_shared', {'p_user': str(workspace_id), 'p_connection': str(connection_id)}))


# ------------------------------------------------------------------ tokens (the vault)

def seal(workspace_id, connection_id, kind, value: str) -> dict:
    from services import vault
    sealed = vault.encrypt(str(workspace_id), secret_name(connection_id, kind), value)
    vault._remember(workspace_id, value, secret_name(connection_id, kind))   # masked in logs and responses (bounded, vault.RECENT_TOKENS)
    return sealed


_cache: dict[tuple[str, str], tuple[int, Optional[str], Optional[str]]] = {}
_cache_lock = threading.Lock()


def tokens(workspace_id, connection_id, version: int) -> tuple[Optional[str], Optional[str]]:
    """(access, refresh) of one connection at this token version, from the vault (decrypted on the server
    only). A version this process has not read yet is read from the vault itself, never from a copy."""
    from services import vault
    key = (str(workspace_id), str(connection_id))
    with _cache_lock:
        hit = _cache.get(key)
    if hit and hit[0] == version:
        return hit[1], hit[2]
    values = vault.load(str(workspace_id), force=True)
    access = values.get(secret_name(connection_id, 'access'))
    refresh = values.get(secret_name(connection_id, 'refresh'))
    with _cache_lock:
        _cache[key] = (version, access, refresh)
    return access, refresh


def forget(workspace_id=None, connection_id=None):
    from services import vault
    with _cache_lock:
        if workspace_id is None:
            _cache.clear()
        else:
            for k in [k for k in _cache if k[0] == str(workspace_id) and (connection_id is None or k[1] == str(connection_id))]:
                _cache.pop(k, None)
    vault.forget(str(workspace_id) if workspace_id else None)
