"""What the worker closes by itself every half minute, for every business at once:

  - a message whose server stopped while it was written: it is told as not finished, instead of working for ever
  - a number that an earlier version kept for its Show button: thrown away when its five minutes are over
  - work that an earlier version of Kalmex left open: nothing runs it any more, so it ends with one plain line; also what was
    paused or waited for a yes to one action, or its chat could never be deleted

The database decides what is due (kalmex_work_sweep_v2, kalmex_old_work_end); this only calls it.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

KEY = 'chat_upkeep'
EVERY = 30.0
ROUNDS = 50             # the database takes a bounded batch each time; what is left waits for the next half minute
OLD_WORK = 'work_item'  # the queue entry the database makes for older work it hands on: nobody takes it


def _round() -> bool:
    """One batch; whether more is due."""
    from services.supabase_client import get_supabase
    client = get_supabase()
    forgotten = client.rpc('kalmex_work_forget_sweep', {}).execute().data          # first: older work that read what is forgotten now
    got = client.rpc('kalmex_work_sweep_v2', {'p_repairs': True, 'p_by_holder': True}).execute().data or {}
    ended = client.rpc('kalmex_old_work_end', {}).execute().data
    client.table('kalmex_jobs').update({'status': 'cancelled', 'failure_reason': 'made by an earlier version: not run',
                                        'updated_at': datetime.now(timezone.utc).isoformat()}) \
        .eq('kind', OLD_WORK).in_('status', ['waiting', 'working']).execute()
    return bool(forgotten or got.get('more') or ended)


def _shown_numbers() -> None:
    """Nothing makes one any more; what an update found in the table still ends."""
    from services.supabase_client import get_supabase
    get_supabase().rpc('kalmex_chat_reveal_take', {'p_user': None, 'p_person': None, 'p_chat': None, 'p_request': None, 'p_ref': None}).execute()


async def tick() -> None:
    try:
        for _ in range(ROUNDS):
            if not await asyncio.to_thread(_round):
                break
    finally:
        await asyncio.to_thread(_shown_numbers)


async def run() -> None:
    """The worker's platform service."""
    from services.background.backoff import Backoff
    retry = Backoff()
    while True:
        try:
            await tick()
        except Exception as exc:  # noqa: BLE001 - the next round tries again
            logger.warning('the clean-up of chats failed: %s', type(exc).__name__)
            await asyncio.sleep(retry.failed(EVERY))
        else:
            retry.reset()
            await asyncio.sleep(EVERY)
