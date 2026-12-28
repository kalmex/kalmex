"""Health checks of connections.

    check(workspace_id, row)          one connection: the provider's probe (one cheap read of each service), then,
                                      when it answered, a refresh at the provider's token endpoint (single
                                      flight); records connected / needs_reconnect / a counted failure with
                                      its reason
    check(workspace_id, row, prove=False)   the same without the refresh (the chat's quick check before a
                                      turn): the token is refreshed only when it is due
    async connection_health(uid)      every connection of one business: the job kind of S11's worker

The job kind (S11, services/background/schedules.py, merge note docs/evidence/s23/MERGE-NOTE-S11.md):

    Schedule('connection_health', connection_health, 'check every connected account of the business',
             every=900, pending=_with_connections, essential=True, replaces=())

Every 15 minutes, only for businesses that hold a connection. It catches a grant taken back at the
provider, a refresh token that ran out (a "Testing" Google project's 7 days), a permission taken away and
a service that changed its rules (the probe reads each service once). Until S11 merges there is no
schedule: every use checks at use (services/connectors/use.py), and Check now in the Connections window
runs this same check.

Why every scheduled check refreshes: Google says a revocation "might take some time" to have full effect, so
an access token issued before it can keep working for a while; only the token endpoint answers for the grant
itself. A check that only probed with the cached access token could show a revoked grant as connected for up
to that token's hour; refreshing in every scheduled check (and Check now) sees it at the next run. One refresh
per connection per period (Google limits refresh tokens per account, not access tokens). The refresh comes
after the probe, so a probe that was refused (a rate limit, the provider down) is counted as it is: a refresh
that works would otherwise reset the count and "Problem" would never show.

What a refusal means (base.LOST_ACCESS and base.PROBLEMS): only lost access (the grant revoked or expired, a
permission gone, a token refused again after a fresh one) needs reconnecting, and a permission gone is its own
service's (its scopes leave the account's grant, use.lost_permission), never the account's; a rate limit, the provider's
API switched off for the platform's app, an administrator's policy or the provider not answering is a
counted problem with its reason, and never shows a Reconnect button.
"""
from __future__ import annotations

import asyncio
import logging

from services.connectors import registry, store, use
from services.connectors.base import (LOST_ACCESS, PROBLEMS, ConnectionNeedsReconnect, ConnectionUnavailable, Probe,
                                      account_lost, account_state, checked_account_status)

logger = logging.getLogger(__name__)
CHECK_REASONS = frozenset((*LOST_ACCESS, *PROBLEMS, 'gone'))


def check(workspace_id: str, row: dict, *, prove: bool = True) -> dict:
    """Blocking. Returns the stored state and this run's independent probe verdict.

    `prove` also checks the grant at the token endpoint.
    """
    ws = str(workspace_id)
    current = store.row(ws, row['id'])
    if current is None:
        return {'id': str(row['id']), 'status': 'disconnected', 'probe_ok': False, 'probe_reason': 'gone'}
    if account_lost(current):
        reason = current.get('status_reason')
        return {'id': str(current['id']), 'status': 'needs_reconnect', 'checked': False,
                'probe_ok': False, 'probe_reason': reason if reason in LOST_ACCESS else ''}
    a = registry.adapter(current['provider'])
    # only the services whose permission the account has granted are read: the others already show needs reconnecting
    # (their own state, base.service_state), and their refusal says nothing about the account or the other services
    held = list(current.get('services') or [])
    services = [s for s in held if s not in a.missing(held, current.get('scopes') or ())]
    probe_ok = False
    reason = ''
    try:
        seen = int(current.get('token_version') or 0)
        token = use.access_token(ws, current)
        probe = a.probe(token, services)
        if probe.outcome == 'unauthorized':
            token = use.unauthorized(ws, current, token)
            probe = a.probe(token, services)
        if probe.outcome == 'forbidden':
            # a permission of some services is gone: those services need reconnecting (their scopes leave the account's
            # grant); the account answered, so it and its other services are connected
            use.lost_permission(ws, current, probe.services or services, token)
            reason = probe.reason or 'scope_missing'
            probe = Probe('ok')
        if probe.outcome == 'ok' and prove:
            # The services answered; now the grant itself, at the token endpoint (a revocation can lag at the APIs).
            # Not when this check refreshed already, and not after a refusal: a counted problem (a rate limit, the
            # provider down) is recorded as it is, and its count is not reset by a refresh that works.
            now = store.row(ws, current['id']) or current
            if int(now.get('token_version') or 0) == seen:
                use.access_token(ws, now, force_refresh=True)
        if probe.outcome == 'ok':
            store.set_status(ws, current['id'], 'connected', '', '', use.HOLDER)
            status = checked_account_status(current['status'], 'lost_scope' if reason else 'ok', 0)
            probe_ok = True
        elif probe.outcome == 'unauthorized':
            reason = 'unauthorized'
            store.set_status(ws, current['id'], 'needs_reconnect', reason, 'Google keeps refusing the access token',
                             use.HOLDER)
            status = checked_account_status(current['status'], 'refused', 0)
        else:
            reason = probe.reason if probe.reason in PROBLEMS else 'provider_unavailable'
            store.set_status(ws, current['id'], 'unavailable', reason, probe.detail, use.HOLDER)
            status = account_state(store.row(ws, current['id']) or {})[0] or 'disconnected'
    except ConnectionNeedsReconnect as exc:
        status = checked_account_status(current['status'], 'refused', 0)
        reason = exc.info.reason
    except ConnectionUnavailable as exc:
        status = account_state(store.row(ws, current['id']) or {})[0] or 'disconnected'
        reason = exc.info.reason
    if status != 'connected':
        store.forget(ws, current['id'])
    return {'id': str(current['id']), 'status': status, 'checked': True, 'probe_ok': probe_ok,
            'probe_reason': reason if reason in CHECK_REASONS else ''}


def check_workspace(workspace_id: str) -> dict:
    out = {'checked': 0, 'connected': 0, 'needs_reconnect': 0, 'error': 0}
    for row in store.rows(workspace_id):
        try:
            result = check(workspace_id, row)
        except Exception as exc:  # noqa: BLE001 - one connection must not stop the others
            logger.warning('connection check failed for one connection: %s', type(exc).__name__)
            continue
        out['checked'] += 1
        out[result['status'] if result['status'] in out else 'error'] += 1
    return out


async def connection_health(uid: str) -> dict:
    """The job kind: every connection of one business, off the event loop."""
    return await asyncio.to_thread(check_workspace, uid)


async def workspaces_with_connections(ids: list[str]) -> set:
    """Which of these businesses hold a connection (one read; the schedule's `pending`)."""
    from services.supabase_client import get_supabase
    rows = await asyncio.to_thread(lambda: get_supabase().table('kalmex_connections').select('user_id')
                                   .in_('user_id', ids).limit(10000).execute().data or [])
    return {str(r['user_id']) for r in rows}
