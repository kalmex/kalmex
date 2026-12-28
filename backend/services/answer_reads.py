"""Bounded reads only. The database transport still owns its queue and lost lines."""
import asyncio
import contextvars
import inspect
import time
from enum import Enum

import httpx

from services import db_retry


class Kind(Enum):
    NEEDED = 'needed'
    EXTRA = 'extra'


# A snapshot, for example, calls several record readers. Only the outer reader
# should replay it, including its access check. to_thread copies this context.
_active = contextvars.ContextVar('answer_read', default=False)


def _transient(exc):
    if getattr(exc, 'code', None) == 'retry' and exc.__cause__ is not None:
        exc = exc.__cause__
    # S18.351 keeps a lost read's line occupied after the socket timed out.
    # Never issue a fresh logical read on a different line in that interval.
    if isinstance(exc, httpx.ReadTimeout):
        return False
    status = (getattr(exc, 'status_code', None) or getattr(getattr(exc, 'response', None), 'status_code', None)
              or getattr(exc, 'code', None))
    if status is not None:
        return str(status) == '408' or (str(status).isdigit() and 500 <= int(status) < 600)
    return isinstance(exc, (TimeoutError, ConnectionError)) or db_retry.is_away(exc)


def _again(exc, deadline):
    left = db_retry.remaining()
    return _transient(exc) and time.monotonic() < deadline and (left is None or left > 0)


def needed(fn, *, leaf=False):
    """Blocking record and settings reads, also used by background workers."""
    if _active.get() and not leaf:
        return fn()
    left = db_retry.remaining()
    end = time.monotonic() + (db_retry.SECONDS[db_retry.kind()] if left is None else left)
    if left is not None and left <= 0:
        raise TimeoutError
    try:
        return fn()
    except Exception as exc:
        if not _again(exc, end):
            raise
    return fn()


async def read(fn, kind, seconds, timing, name):
    """One deadline for both attempts. Only a completed failure can start
    another. In particular cancelling the wait for a thread never replays it.
    Extra reads return None on failure. Needed reads let the caller decide
    whether the answer can proceed with an explicit unavailable marker.
    """
    left = db_retry.remaining()
    limit = seconds if left is None else min(seconds, left)
    deadline = time.monotonic() + limit

    async def run():
        token = _active.set(True)
        try:
            with db_retry.within(limit):
                for attempt in range(2):
                    try:
                        value = fn()
                        return await value if inspect.isawaitable(value) else value
                    except Exception as exc:
                        if kind is Kind.EXTRA or attempt or not _again(exc, deadline):
                            raise
                        await asyncio.sleep(0)  # let Stop cancel before re-entering the reader
        finally:
            _active.reset(token)

    try:
        if limit <= 0:
            raise TimeoutError
        return await asyncio.wait_for(run(), limit)
    except Exception:
        timing[name + '_skipped'] = True
        if kind is Kind.NEEDED:
            raise
        return None
