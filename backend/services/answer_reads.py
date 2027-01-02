"""Bounded reads only. The database transport still owns its queue and lost lines."""
import time

import httpx

from services import db_retry


def _transient(exc):
    if getattr(exc, 'code', None) == 'retry' and exc.__cause__ is not None:
        exc = exc.__cause__
    # This keeps a lost read's line occupied after the socket timed out.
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


def needed(fn):
    """Blocking record and settings reads, also used by background workers."""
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
