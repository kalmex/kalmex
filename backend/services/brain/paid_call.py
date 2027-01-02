"""Bounded writes and ledger settlement for metered calls."""
from __future__ import annotations

import asyncio
import logging
import math

from services import db_retry

logger = logging.getLogger(__name__)

# landed's own limit in seconds, read at every call: the database client's own worst case for one write,
# which is the longest patience of the one rule for a slow database (services/db_retry.py) and one ask more. A writer
# whose write hangs this long has lost its lease anyway (30 s): its write then finds the lease taken.
LANDED_SECONDS = db_retry.PATIENCE_SECONDS + db_retry.ASK_SECONDS


class WriteNotLanded(TimeoutError):
    """A paid-call write did not land within landed's own limit; its thread goes on alone."""


def _retrieve(task) -> None:
    if not task.cancelled():
        task.exception()


def _limit(seconds) -> float:
    """landed's wait: LANDED_SECONDS, or a caller's smaller finite positive limit (anything else: NaN, infinity, zero,
    a negative, not a number, falls back to LANDED_SECONDS)."""
    top = float(LANDED_SECONDS)
    if seconds is not None:
        try:
            asked = float(seconds)
        except (TypeError, ValueError):
            asked = math.nan
        if math.isfinite(asked) and asked > 0:
            top = min(top, asked)
    return top


async def landed(aw, *, seconds: float | None = None, end: bool = False):
    """Await a step that writes (a thread): a cancel or a time limit that arrives meanwhile waits until the write has
    landed, and is raised again afterwards. The wait has its own limit (`_limit`: LANDED_SECONDS,
    a smaller limit of the caller): past it a cancel is raised, else
    WriteNotLanded; an end step (`end=True`, the settle after an answer or the release) logs instead of raising, so an
    answer in hand is kept."""
    limit = _limit(seconds)
    loop = asyncio.get_running_loop()
    task = asyncio.ensure_future(aw)
    deadline = loop.time() + limit
    cancelled = False
    while not task.done():
        remaining = deadline - loop.time()
        if remaining <= 0:
            break
        try:
            await asyncio.wait({task}, timeout=remaining)   # never cancels the write itself
        except asyncio.CancelledError:
            cancelled = True
    if not task.done():
        task.add_done_callback(_retrieve)
        if cancelled:
            raise asyncio.CancelledError()
        if end:
            logger.warning('a paid-call end step did not land within %s s; it goes on alone', limit)
            return None
        raise WriteNotLanded(f'a paid-call write did not land within {limit:g} s')
    if cancelled:
        _retrieve(task)
        raise asyncio.CancelledError()
    return task.result()
