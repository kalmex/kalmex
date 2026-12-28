"""Quiet hours for outbound messages.

A background job that sends a message (to the owner's phone, an e-mail ...) calls `deliver`. Inside the
business's quiet hours (services/background/clock.py, default 21:00 to 08:00 of its own clock) the
message is held in public.kalmex_outbox instead, and the dispatcher releases it when the quiet hours
end (the `outbox_release` schedule, every minute). Outside a background job (a person's own request)
nothing is held: the person asked for it now.

    from services.background.outbox import deliver
    sent = await deliver('owner_telegram', {'text': text}, lambda: send_now(text))

A held message goes out at most once: the release marks it `sending` before the send, and one left in
`sending` by a stopped worker is reported as unconfirmed, never sent again (a duplicate message is
worse than a late one). Channels the release can send are registered in CHANNELS.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Awaitable, Callable

from services.background import clock
from services.background.context import current_job

logger = logging.getLogger(__name__)

CHANNELS: dict[str, Callable[[dict], Awaitable[bool]]] = {}
DELIVERY_DEADLINE = 30
SENDING_STALE = timedelta(minutes=10)


def channel(name: str):
    def register(fn):
        CHANNELS[name] = fn
        return fn
    return register


def _db():
    from services.supabase_client import get_supabase
    return get_supabase()


async def deliver(channel_name: str, payload: dict, send: Callable[[], Awaitable], *,
                  dedupe_key: str | None = None, at: datetime | None = None, exempt: bool = False):
    """Send now, or hold the message while the business's quiet hours last. Returns what `send` returned,
    or True when the message was held (it is accepted and will go out)."""
    job = current_job()
    from services.tenancy import current_workspace_id
    ws = current_workspace_id()
    exempt = exempt or bool(((job or {}).get('context') or {}).get('quiet_exempt'))
    if job is None or exempt or not ws or not clock.in_quiet_hours(ws, at):
        return await send()
    release = clock.quiet_hours_end(ws, at)
    row = {'user_id': ws, 'channel': channel_name, 'payload': payload, 'status': 'held',
           'reason': 'quiet hours ' + clock.quiet_hours(ws).label(), 'release_at': release.isoformat(),
           'job_id': job.get('id'),
           'dedupe_key': dedupe_key}
    try:
        await asyncio.to_thread(lambda: _db().table('kalmex_outbox').insert(row).execute())
    except Exception as exc:
        if dedupe_key and ('duplicate' in str(exc).lower() or '23505' in str(exc)):
            return True          # the same message is already held
        raise
    logger.info('message held for quiet hours until %s (%s)', release.isoformat()[:16], channel_name)
    return True


async def release_due(workspace_id: str, now: datetime | None = None) -> dict:
    """Send this business's held messages whose quiet hours are over (the outbox_release schedule)."""
    now = now or clock.utcnow()
    db = _db()
    await asyncio.to_thread(lambda: db.rpc('kalmex_outbox_repair', {
        'p_user': workspace_id, 'p_stale_seconds': int(SENDING_STALE.total_seconds()),
    }).execute())
    if clock.in_quiet_hours(workspace_id, now):
        return {'sent': 0, 'held': 'quiet hours'}
    rows = await asyncio.to_thread(lambda: db.rpc('kalmex_outbox_due', {
        'p_user': workspace_id, 'p_at': now.isoformat(),
    }).execute().data or [])
    rows = await _drop_retired(db, rows, now)
    sent = failed = 0
    for row in rows:
        started = asyncio.get_running_loop().time()
        claim = await asyncio.to_thread(lambda r=row: db.rpc('kalmex_outbox_claim', {
            'p_user': workspace_id, 'p_outbox': r['id'], 'p_at': now.isoformat(),
        }).execute().data)
        if not claim:
            continue
        ok, error = await _send_claimed(CHANNELS.get(claim['channel']), claim['payload'], started)
        changed = await asyncio.to_thread(lambda r=row, c=claim: db.table('kalmex_outbox').update({
            'status': 'sent' if ok else 'failed', 'claim_token': None, 'error': error,
            'sent_at': now.isoformat() if ok else None, 'updated_at': now.isoformat(),
        }).eq('id', r['id']).eq('user_id', workspace_id).eq('status', 'sending')
            .eq('claim_token', c['token']).execute().data)
        if not changed:
            logger.warning('Outbox completion ignored because the claim is no longer current')
            continue
        sent += int(ok)
        failed += int(not ok)
    return {'sent': sent, 'failed': failed, 'checked': len(rows)}


async def _send_claimed(handler, payload: dict, started: float) -> tuple[bool, str]:
    if handler is None:
        return False, 'no sender for channel'
    end = started + DELIVERY_DEADLINE
    try:
        async with asyncio.timeout_at(end):
            if asyncio.get_running_loop().time() >= end:
                return False, 'delivery deadline exceeded'
            ok = bool(await handler(payload or {}))
            return ok, '' if ok else 'the provider did not accept the message'
    except TimeoutError:
        return False, 'delivery deadline exceeded'
    except Exception as exc:
        return False, type(exc).__name__


async def _drop_retired(db, rows: list[dict], now: datetime) -> list[dict]:
    """Messages held by a job of a retired routine are cancelled, never sent; the others are returned."""
    from services.background.retired import job_retired
    ids = sorted({str(r['job_id']) for r in rows if r.get('job_id')})
    if not ids:
        return rows
    jobs = await asyncio.to_thread(lambda: db.table('kalmex_jobs').select('id,kind,schedule_key').in_('id', ids)
                                   .execute().data or [])
    retired = {str(j['id']) for j in jobs if job_retired(j)}
    keep = []
    for row in rows:
        if str(row.get('job_id') or '') in retired:
            await asyncio.to_thread(lambda r=row: db.table('kalmex_outbox').update({
                'status': 'cancelled', 'error': 'held by a retired routine (S111): not sent',
                'updated_at': now.isoformat()}).eq('id', r['id']).eq('status', 'held').execute())
        else:
            keep.append(row)
    return keep


async def workspaces_with_due(now: datetime | None = None) -> set[str]:
    """Businesses with due messages or interrupted claims that still need repair."""
    now = now or clock.utcnow()
    from services.supabase_client import get_supabase
    rows = await asyncio.to_thread(lambda: get_supabase().table('kalmex_outbox').select('user_id')
                                   .in_('status', ['held', 'sending']).lte('release_at', now.isoformat()).limit(2000)
                                   .execute().data or [])
    return {str(r['user_id']) for r in rows}
