"""Housekeeping of the job worker (a platform service, not per business), every few minutes:

  - finished scheduled jobs leave the queue after KEEP_DONE_DAYS (failed ones after KEEP_FAILED_DAYS,
    so a failure stays visible on the jobs screen for two weeks); requested work is never removed here;
  - TASKS registered by other features run on the same beat (feature 2.3 adds the expiry of usage
    reservations, 12.1 the clean-up of old rate-limit counts, S123 - LIVE-L1 the purge of old live notes).
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable

from services import db_retry
from services.background.backoff import Backoff

logger = logging.getLogger(__name__)

KEEP_DONE_DAYS = 2
KEEP_FAILED_DAYS = 14
EVERY_SECONDS = 120
TASKS: dict[str, Callable[[], Awaitable]] = {}


def task(name: str):
    def register(fn):
        TASKS[name] = fn
        return fn
    return register


@task('scheduled_jobs')
async def drop_old_scheduled_jobs():
    from services.supabase_client import get_supabase
    now = datetime.now(timezone.utc)

    def drop(statuses, days):
        return (get_supabase().table('kalmex_jobs').delete().not_.is_('schedule_key', 'null')
                .in_('status', statuses).lt('updated_at', (now - timedelta(days=days)).isoformat())
                .execute().data or [])
    gone = await asyncio.to_thread(drop, ['completed', 'cancelled'], KEEP_DONE_DAYS)
    gone += await asyncio.to_thread(drop, ['failed'], KEEP_FAILED_DAYS)
    return len(gone)


@task('usage_reservations')
async def expire_usage_reservations():
    """Feature 2.3: a reservation past its expiry (10 minutes) is settled as estimated, so none stays open
    longer than its expiry plus one housekeeping beat."""
    from services.supabase_client import get_supabase
    return await asyncio.to_thread(lambda: get_supabase().rpc('expire_kalmex_usage', {'p_limit': 2000}).execute().data or 0)


@task('rate_counts')
async def prune_rate_counts():
    """Feature 12.1: rate-limit windows older than an hour are dropped. An hour is the longest window of any
    counter in the table (feature 1.11's invites and new-device alerts count per hour; a shorter keep would
    drop the current hour's count and reset those limits; the request counts of 12.1 are per minute)."""
    from services.supabase_client import get_supabase
    return await asyncio.to_thread(lambda: get_supabase().rpc('prune_kalmex_rate_counts', {'p_keep_seconds': 3600}).execute().data or 0)


LIVE_NOTES_KEEP_SECONDS = 3600     # the live notes of the last hour
LIVE_NOTES_EVERY_SECONDS = 300
_live_notes_last: list[float] = []


@task('live_notes')
async def purge_live_notes():
    """S123 - LIVE-L1: live notes older than an hour are dropped, every 5 minutes (on the first beat after 5 minutes);
    every mark stays, so a person's note numbers never repeat. A reader whose cursor is older than the oldest kept
    note gets `reset` and reads everything again (L2)."""
    now = time.monotonic()
    if _live_notes_last and now - _live_notes_last[-1] < LIVE_NOTES_EVERY_SECONDS:
        return 'not due'
    from services.supabase_client import get_supabase
    count = await asyncio.to_thread(lambda: get_supabase().rpc(
        'kalmex_live_notes_purge', {'p_keep_seconds': LIVE_NOTES_KEEP_SECONDS}).execute().data or 0)
    _live_notes_last[:] = [now]
    return count


DECK_READS_EVERY_SECONDS = 86400
_deck_last: list[float] = []


@task('deck_reads')
async def purge_deck_reads():
    """Once a day: words of mails older than the 14 days the Command deck looks at, also when nobody opens it."""
    now = time.monotonic()
    if _deck_last and now - _deck_last[-1] < DECK_READS_EVERY_SECONDS:
        return 'not due'
    from services.supabase_client import get_supabase
    count = await asyncio.to_thread(lambda: get_supabase().rpc('kalmex_deck_reads_purge', {}).execute().data or 0)
    _deck_last[:] = [now]
    return count


@task('chat_maps')
async def prune_chat_maps():
    from services.agent.maps import KEEP, TABLE
    from services.supabase_client import get_supabase
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=KEEP)
    gone = await asyncio.to_thread(lambda: get_supabase().table(TABLE).delete().lt(
        'created_at', cutoff.isoformat()).execute().data)
    return len(gone or [])


@task('password_attempts')
async def prune_password_attempts():
    from services.security_login import prune_attempts
    return await prune_attempts()


# Day- and hour-scale retention need not scan on every reservation beat.
PRUNE_SECONDS = 1800


async def run_once(*, last_prune=None) -> dict:
    out = {}
    for name, fn in TASKS.items():
        prune = last_prune is not None and name in {'scheduled_jobs', 'rate_counts', 'password_attempts'}
        if prune and name in last_prune and time.monotonic() - last_prune[name] < PRUNE_SECONDS:
            continue
        try:
            out[name] = await fn()
            if prune:
                last_prune[name] = time.monotonic()
        except Exception as exc:  # noqa: BLE001 - one task must not stop the others
            logger.warning('housekeeping %s failed: %s', name, type(exc).__name__)
            if last_prune is not None and db_retry.is_away(exc):
                raise
            out[name] = f'error: {type(exc).__name__}'
    return out


async def run():
    retry = Backoff()
    last_prune = {}
    while True:
        try:
            await run_once(last_prune=last_prune)
        except Exception:
            await asyncio.sleep(retry.failed(10))
        else:
            retry.reset()
            await asyncio.sleep(EVERY_SECONDS)
