"""Bounded writes and ledger settlement for metered calls."""
from __future__ import annotations

import asyncio
import contextlib
import contextvars
import logging
import math
import time

from services import db_retry

logger = logging.getLogger(__name__)

# landed's own limit in seconds, read at every call (P5-DESIGN R4): the database client's own worst case for one write,
# which is the work's patience under the one rule for a slow database (services/db_retry.py) and one ask more. An
# engine whose write hangs this long has lost its lease anyway (it is 30 s): its write then finds the lease taken.
LANDED_SECONDS = db_retry.PATIENCE_SECONDS + db_retry.ASK_SECONDS


class WriteNotLanded(TimeoutError):
    """A paid-call write did not land within landed's own limit; its thread goes on alone."""


def _retrieve(task) -> None:
    if not task.cancelled():
        task.exception()


# the end of the read a paid write runs inside (P5-DESIGN R5, fix round 1 S4): a write inside a read waits at most what
# remains of the read, so the read ends within its own limit even when its paid write hangs
# (end, span): the end on the monotonic clock and the block's own length; `end - now` is a difference of two large
# floats, which can exceed the block's own seconds by a rounding step when the clock has not moved (Windows reads it in
# 15.6 ms ticks: (t + 0.3) - t gave 0.30000000004656613), so the remaining wait is also bounded by the span
_READ_ENDS: contextvars.ContextVar[tuple[float, float] | None] = contextvars.ContextVar('paid_call_read_ends', default=None)


@contextlib.contextmanager
def within(seconds: float):
    """The paid writes made inside this block wait at most until `seconds` from now (a read's limit); a block inside
    another never lengthens it (the smaller of the two ends, N5)."""
    ends = (time.monotonic() + float(seconds), float(seconds))
    outer = _READ_ENDS.get()
    token = _READ_ENDS.set(ends if outer is None or ends[0] < outer[0] else outer)
    try:
        with db_retry.within(seconds):                 # the one rule asks again only inside the read's own end
            yield
    finally:
        _READ_ENDS.reset(token)


def _limit(seconds) -> float:
    """landed's wait: LANDED_SECONDS, or a caller's smaller finite positive limit (anything else: NaN, infinity, zero,
    a negative, not a number, falls back to LANDED_SECONDS; fix round 1 S7); inside a read, never past the read."""
    top = float(LANDED_SECONDS)
    if seconds is not None:
        try:
            asked = float(seconds)
        except (TypeError, ValueError):
            asked = math.nan
        if math.isfinite(asked) and asked > 0:
            top = min(top, asked)
    ends = _READ_ENDS.get()
    if ends is not None:
        end, span = ends
        top = min(top, span, max(0.0, end - time.monotonic()))
    return top


async def landed(aw, *, seconds: float | None = None, end: bool = False):
    """Await a step that writes (a thread): a cancel or a time limit that arrives meanwhile waits until the write has
    landed, and is raised again afterwards. The wait has its own limit (`_limit`: LANDED_SECONDS,
    a smaller limit of the caller, never past the read it runs inside): past it a cancel is raised, else
    WriteNotLanded; an end step (`end=True`, the settle after an answer or the release) logs instead of raising, so an
    answer in hand is kept (P5-DESIGN R4)."""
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
