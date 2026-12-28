"""Using a connection: a valid access token, at most one refresh, and check at use.

    from services.connectors import use
    conn = use.pick(workspace_id, 'google', 'mail')          # the business's connection for that service
    token = use.access_token(workspace_id, conn)             # blocking; run it off the event loop
    use.unauthorized(workspace_id, conn, token)              # the provider answered 401 to this token

Callers get a token, or ConnectionNeedsReconnect / ConnectionUnavailable / NotConnected: never an empty
result in place of an answer, so "no mail" is never said for a mailbox Kalmex could not read.

- A connection that needs reconnecting is answered at once, without calling the provider: the account itself (its
  grant refused), or the one service asked for whose scopes the account has not granted (base.service_state); the
  account's other services keep working.
- Single flight: however many jobs ask at once, one refresh per connection. In one process a lock per
  connection; across processes the refresh lease of the connection row (kalmex_connection_lease): the
  holder refreshes and stores the new access token, the others wait for its version and read it.
- A refresh the provider refuses (invalid_grant) marks the connection needs_reconnect at that moment; one
  that cannot reach the provider, or that it refuses for a reason signing in again does not fix (a rate
  limit, its API switched off, an administrator's policy), counts a failure with that reason (the third in
  a row shows a problem).
- A refreshed token the database could not store is never used (a provider that rotates refresh tokens
  would lose the new one otherwise): the caller gets ConnectionUnavailable at once and the lease is let go,
  so another process does not wait out the 30 s lease.
- Every problem met during a chat turn is collected (`collect()`), so the turn's answer says so; a read
  that got only part of what it asked for is collected too (`partial()`), so the answer says it is not
  complete.
"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from typing import Optional

from services.connectors import registry, store
from services.connectors.base import (ConnectionNeedsReconnect, ConnectionUnavailable, NeedsReconnect, NotConnected,
                                      ProviderUnavailable, account_lost, for_business)

logger = logging.getLogger(__name__)

HOLDER = str(uuid.uuid4())          # this process, for the refresh lease
EARLY = timedelta(seconds=120)      # refresh this long before the access token expires
WAIT_SECONDS = 30.0                 # how long a caller waits for another process's refresh
LEASE_SECONDS = 30

_locks: dict[tuple[str, str], threading.Lock] = {}
_locks_guard = threading.Lock()
_problems: ContextVar[Optional[list]] = ContextVar('kalmex_connection_problems', default=None)
_service: ContextVar[str] = ContextVar('kalmex_connection_service', default='')


def _lock(workspace_id, connection_id) -> threading.Lock:
    key = (str(workspace_id), str(connection_id))
    with _locks_guard:
        return _locks.setdefault(key, threading.Lock())


def _parse(ts) -> Optional[datetime]:
    if not ts:
        return None
    if isinstance(ts, datetime):
        return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
    try:
        return datetime.fromisoformat(str(ts).replace('Z', '+00:00'))
    except ValueError:
        return None


def _fresh(row: dict) -> bool:
    exp = _parse(row.get('access_expires_at'))
    return bool(exp and exp - EARLY > datetime.now(timezone.utc))


# ------------------------------------------------------------------ the problems of one chat turn

@contextmanager
def collect():
    """Collect the connection problems met while this block runs (a chat turn). Nested blocks share one list."""
    if _problems.get() is not None:
        yield _problems.get()
        return
    token = _problems.set([])
    try:
        yield _problems.get()
    finally:
        _problems.reset(token)


def problems() -> list:
    return list(_problems.get() or [])


def record(error) -> None:
    box = _problems.get()
    info = getattr(error, 'info', None)
    if box is None or info is None:
        return
    kind = 'needs_reconnect' if isinstance(error, ConnectionNeedsReconnect) else 'unavailable'
    _add(box, {**info.as_dict(), 'kind': kind, 'service': _service.get()})


def _add(box: list, item: dict) -> None:
    if not any(x['connection_id'] == item['connection_id'] and x['kind'] == item['kind'] for x in box):
        box.append(item)


def partial(row: dict, *, service: str, read: int, asked: int, detail: str) -> None:
    """A read of this connection got `read` of the `asked` items (the others failed at the provider): the
    turn's answer says the result is not complete (kind 'partial'; no Reconnect, the connection is fine)."""
    box = _problems.get()
    if box is None:
        return
    _add(box, {**store.info(row).as_dict(), 'kind': 'partial', 'service': service, 'read': int(read),
               'asked': int(asked), 'detail': detail[:200]})


def _needs(row: dict, reason: str = '', detail: str = '') -> ConnectionNeedsReconnect:
    r = dict(row, status='needs_reconnect', status_reason=reason or row.get('status_reason'),
             status_detail=detail or row.get('status_detail'))
    err = ConnectionNeedsReconnect(store.info(r))
    record(err)
    return err


def _unavailable(row: dict, detail: str, reason: str = 'provider_unavailable') -> ConnectionUnavailable:
    err = ConnectionUnavailable(store.info(dict(row, status_reason=reason, status_detail=detail)))
    record(err)
    return err


# ------------------------------------------------------------------ choosing a connection

def state(row: dict, service: str) -> str:
    """The state of one service of a connection (base.ConnectionAdapter.service_state): the one rule every reader uses."""
    return registry.adapter(row['provider']).service_state(row, service)[0]


def pick(workspace_id: str, provider: str, service: str, connection_id: Optional[str] = None) -> dict:
    """The business's connection for this service: the named one, else the first whose service is connected, else
    the first that holds the service at all (so the caller learns it needs reconnecting). NotConnected when the
    business holds none."""
    rows = [r for r in store.rows(workspace_id, provider) if service in (r.get('services') or [])]
    if connection_id:
        rows = [r for r in rows if str(r['id']) == str(connection_id)]
    if not rows:
        raise NotConnected(provider, service)
    for r in rows:
        if state(r, service) == 'connected':
            return r
    return rows[0]


def held_services(workspace_id: Optional[str], provider: str) -> set[str]:
    """Services held in any state, from one read of this provider's connections."""
    if not workspace_id:
        return set()
    try:
        return {s for row in store.rows(workspace_id, provider) for s in row.get('services') or ()}
    except Exception as exc:  # noqa: BLE001 - unreadable: treated as not connected
        logger.debug('connections unavailable: %s', type(exc).__name__)
        return set()


def holds(workspace_id: Optional[str], provider: str, service: str) -> bool:
    return service in held_services(workspace_id, provider)


# ------------------------------------------------------------------ the access token

def access_token(workspace_id: str, row: dict, *, force_refresh: bool = False, service: str = '') -> str:
    """A valid access token of this connection (blocking). `service` names what it is used for ('mail'),
    for the sentence a chat answer says when it cannot be used."""
    token = _service.set(service or _service.get())
    try:
        return _access_token(workspace_id, row, force_refresh=force_refresh)
    finally:
        _service.reset(token)


def _access_token(workspace_id: str, row: dict, *, force_refresh: bool = False) -> str:
    ws, cid = str(workspace_id), str(row['id'])
    current = store.row(ws, cid) or {}
    if not current:
        raise _needs(row, 'gone', 'the connection was removed')
    if account_lost(current):
        raise _needs(current)
    service = _service.get()
    if service and registry.adapter(current['provider']).missing([service], current.get('scopes') or ()):
        # the account has not granted this service's permission: only this service needs reconnecting
        raise _needs(current, 'scope_missing', 'a permission Kalmex needs was not given')
    if not force_refresh and _fresh(current):
        access, _ = store.tokens(ws, cid, int(current.get('token_version') or 0))
        if access:
            return access
    return _refresh(ws, cid, current, seen=int(current.get('token_version') or 0), force=force_refresh)


def _refresh(ws: str, cid: str, row: dict, *, seen: int, force: bool) -> str:
    with _lock(ws, cid):
        current = store.row(ws, cid) or row
        version = int(current.get('token_version') or 0)
        if account_lost(current):
            raise _needs(current)
        if version != seen and _fresh(current):          # another thread of this process refreshed meanwhile
            access, _ = store.tokens(ws, cid, version)
            if access:
                return access
        deadline = time.monotonic() + WAIT_SECONDS
        while True:
            if store.lease(ws, cid, HOLDER, LEASE_SECONDS):
                return _refresh_as_holder(ws, cid, current)
            # another process holds the lease: wait for its new version (or for the lease to run out)
            time.sleep(0.2)
            current = store.row(ws, cid) or current
            if account_lost(current):
                raise _needs(current)
            v = int(current.get('token_version') or 0)
            if v != version and _fresh(current):
                access, _ = store.tokens(ws, cid, v)
                if access:
                    return access
            if time.monotonic() > deadline:
                raise _unavailable(current, 'another refresh of this connection did not finish in time')


STORE_TRIES = 2


def _store(ws: str, cid: str, sealed_access, expires_at, sealed_refresh) -> Optional[int]:
    """Store a refreshed token (twice at most). Raises the database's error after the last try."""
    for attempt in range(STORE_TRIES):
        try:
            return store.store_access(ws, cid, HOLDER, sealed_access, expires_at, sealed_refresh)
        except Exception:  # noqa: BLE001 - the database did not answer: once more, then the caller is told
            if attempt == STORE_TRIES - 1:
                raise
            time.sleep(0.2)
    return None


def _let_go(ws: str, cid: str) -> None:
    """Shorten this process's lease to a second (no state changes), so a waiting process takes over."""
    try:
        store.lease(ws, cid, HOLDER, 1)
    except Exception as exc:  # noqa: BLE001 - the database is down: the lease runs out by itself
        logger.debug('connection %s: the refresh lease could not be let go (%s)', cid, type(exc).__name__)


def _refresh_as_holder(ws: str, cid: str, row: dict) -> str:
    a = registry.adapter(row['provider'])
    _, refresh = store.tokens(ws, cid, int(row.get('token_version') or 0))
    if not refresh:
        store.set_status(ws, cid, 'needs_reconnect', 'no_token', 'Kalmex holds no lasting token for it', HOLDER)
        raise _needs(row, 'no_token', 'Kalmex holds no lasting token for it')
    try:
        with for_business(ws):
            grant = a.refresh(refresh)
    except NeedsReconnect as exc:
        store.set_status(ws, cid, 'needs_reconnect', exc.reason, exc.detail, HOLDER)
        logger.info('connection %s needs reconnecting (%s)', cid, exc.reason)
        raise _needs(row, exc.reason, exc.detail) from None
    except ProviderUnavailable as exc:
        store.set_status(ws, cid, 'unavailable', exc.reason, exc.detail, HOLDER)
        raise _unavailable(row, exc.detail, exc.reason) from None
    sealed_access = store.seal(ws, cid, 'access', grant.access_token)
    sealed_refresh = store.seal(ws, cid, 'refresh', grant.refresh_token) if grant.refresh_token else None
    try:
        version = _store(ws, cid, sealed_access, grant.expires_at, sealed_refresh)
    except Exception as exc:  # noqa: BLE001 - Kalmex's own database: never use a token that was not stored
        logger.warning('connection %s: the refreshed token could not be stored (%s)', cid, type(exc).__name__)
        _let_go(ws, cid)
        raise _unavailable(row, 'Kalmex could not store the new access just now', 'storage_unavailable') from None
    if version is None:          # the lease ran out meanwhile: another process may have refreshed too
        logger.warning('connection %s: the refresh lease ran out before the new token was stored', cid)
        current = store.row(ws, cid) or row
        access, _ = store.tokens(ws, cid, int(current.get('token_version') or 0))
        return access or grant.access_token
    with store._cache_lock:
        store._cache[(ws, cid)] = (version, grant.access_token, grant.refresh_token or refresh)
    return grant.access_token


def unauthorized(workspace_id: str, row: dict, token: str, service: str = '') -> str:
    """The provider answered 401 to this access token: a fresh one once; a second 401 is the caller's to
    report with `refused` (the grant is gone)."""
    return access_token(workspace_id, row, force_refresh=True, service=service)


def refused(workspace_id: str, row: dict, reason: str, detail: str, service: str = ''):
    """The provider kept refusing a fresh token (401) or a permission is missing (403): needs reconnecting."""
    store.set_status(workspace_id, row['id'], 'needs_reconnect', reason, detail, HOLDER)
    token = _service.set(service)
    try:
        raise _needs(row, reason, detail)
    finally:
        _service.reset(token)


def lost_permission(workspace_id: str, row: dict, services, token: str) -> None:
    """The provider answered that the token lacks the permission of these services: their scopes leave what the account
    has granted (store.scope_lost), so they show needs reconnecting and their reconnect asks only for them; the account
    and its other services are not touched. Only for the token that was refused (its version), so a newer sign-in is
    never undone. A failed write is logged; the use that met it is still told."""
    a = registry.adapter(row['provider'])
    scopes = sorted({sc for key in services if key in a.services for sc in a.services[key].scopes})
    if not scopes:
        return
    ws, cid = str(workspace_id), str(row['id'])
    try:
        version = store.version_of(ws, cid, token)
        if version is not None:
            store.scope_lost(ws, cid, version, scopes)
    except Exception as exc:  # noqa: BLE001 - the record waits for the next check; this use is still refused
        logger.warning('connection %s: a lost permission could not be recorded (%s)', cid, type(exc).__name__)


def service_refused(workspace_id: str, row: dict, reason: str, detail: str, service: str, token: str):
    """A permission of one service is missing (a 403 for that service only): only that service needs reconnecting.
    Its scopes leave what the account has granted (lost_permission); the account's state and its other services are
    left as they are, whatever number of services the connection holds."""
    lost_permission(workspace_id, row, [service], token)
    token = _service.set(service)
    try:
        raise _needs(row, reason, detail)
    finally:
        _service.reset(token)


def worked(workspace_id: str, row: dict):
    """A use worked: a connection that showed a problem shows connected again."""
    if row.get('status') != 'connected' or int(row.get('failures') or 0):
        store.set_status(workspace_id, row['id'], 'connected', '', '', HOLDER)


def unreachable(workspace_id: str, row: dict, detail: str, service: str = '', reason: str = 'provider_unavailable'):
    """The provider did not answer, or refused for a reason signing in again does not fix (`reason`, one of
    base.PROBLEMS): a counted failure, and the caller gets ConnectionUnavailable."""
    store.set_status(workspace_id, row['id'], 'unavailable', reason, detail, HOLDER)
    token = _service.set(service)
    try:
        raise _unavailable(row, detail, reason)
    finally:
        _service.reset(token)
