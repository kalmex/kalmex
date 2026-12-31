"""What the worker closes by itself every half minute, for every business at once: a message whose server stopped while it
was written is told as not finished, instead of working for ever.

The database decides what is due (kalmex_work_sweep_v2); this only calls it.
"""
from __future__ import annotations

import asyncio
import logging

logger = logging.getLogger(__name__)

KEY = 'chat_upkeep'
EVERY = 30.0
ROUNDS = 50             # the database takes a bounded batch each time; what is left waits for the next half minute


def _round() -> bool:
    """One batch; whether more is due."""
    from services.supabase_client import get_supabase
    got = get_supabase().rpc('kalmex_work_sweep_v2', {'p_repairs': True, 'p_by_holder': True}).execute().data or {}
    return bool(got.get('more'))


async def tick() -> None:
    for _ in range(ROUNDS):
        if not await asyncio.to_thread(_round):
            break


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
