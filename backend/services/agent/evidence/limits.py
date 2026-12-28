"""The limits of the truth check (B2 part A fix round 4): what it reads, how deep, how long.

The check runs on text a person, a page or a tool wrote, so its input has no shape or size it can trust. Every input
is read inside these limits; what lies outside them is no value (it is skipped, never an error), and the check knows
what it skipped: a figure whose only possible source was not read is not called missing; it is shown, and the answer's
notes keep the code (ladder.py).

    with limits.budget(seconds):     # a deadline for this thread; limits.tick() raises OverBudget past it
        ...

| Limit | Value | What happens past it |
| SOURCE_CHARS | 50,000 characters of one source text | the rest is not read; the source is marked cut |
| TOTAL_CHARS | 250,000 characters of all sources of a request | later sources are not read; marked cut |
| CHUNK_CHARS | 3,000 | a longer source text is read in pieces cut at a line or sentence end (each piece read once and kept) |
| JSON_DEPTH | 32 levels of brackets | the JSON part is not read as data (marked cut); its text around it is read |
| JSON_STARTS | 8 | at most this many brackets are tried as the start of a JSON part |
| JSON_FIELDS | 20,000 values of one JSON part | the rest is not read; marked cut |
| NUMBER_DIGITS | 24 digits, finite | a longer or infinite number is no value |
| UNIT_CHARS | 4,000 characters of one unit of a reply | its figures are not checked (the safety class still is) |
| UNIT_MS | 250 ms for one unit, the first unit's reading of the sources included | its figures are not checked |
| REPLY_MS | 1,500 ms for the whole reply | the figures of the units after it are not checked |
| HARD_S | 5 s, the release's own limit for one unit in its worker thread | the unit gets the safety screen only |

Deterministic apart from the clock; no model call.
"""
from __future__ import annotations

import threading
import time
from contextlib import contextmanager

SOURCE_CHARS = 50_000
TOTAL_CHARS = 250_000
CHUNK_CHARS = 3_000
JSON_DEPTH = 32
JSON_STARTS = 8
JSON_FIELDS = 20_000
NUMBER_DIGITS = 24
UNIT_CHARS = 4_000
UNIT_MS = 250
REPLY_MS = 1_500
HARD_S = 5.0


class OverBudget(Exception):
    """The time of the check ran out (raised only by tick, caught at the ladder's boundary)."""


_local = threading.local()


@contextmanager
def budget(seconds: float | None):
    """A deadline for the check in this thread, `seconds` from now (None: no deadline). Nested budgets keep the
    earlier deadline."""
    before = getattr(_local, 'deadline', None)
    if seconds is not None:
        mine = time.perf_counter() + max(0.0, seconds)
        _local.deadline = mine if before is None else min(before, mine)
    try:
        yield
    finally:
        _local.deadline = before


def tick() -> None:
    """Raise OverBudget when this thread's deadline has passed."""
    d = getattr(_local, 'deadline', None)
    if d is not None and time.perf_counter() > d:
        raise OverBudget()


def json_depth(text: str, start: int = 0, limit: int = JSON_DEPTH) -> int:
    """The deepest nesting of brackets from `start` (strings skipped), counted without recursion; stops counting at
    limit + 1."""
    depth = deepest = 0
    in_str = esc = False
    for ch in text[start:]:
        if in_str:
            if esc:
                esc = False
            elif ch == '\\':
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in '[{':
            depth += 1
            if depth > deepest:
                deepest = depth
                if deepest > limit:
                    return deepest
        elif ch in ']}':
            depth -= 1
            if depth <= 0:
                return deepest
    return deepest


def cut(text: str, size: int) -> tuple[str, bool]:
    """The text up to `size` characters, cut at the last white space before it; and whether anything was cut."""
    if len(text) <= size:
        return text, False
    at = max(text.rfind(' ', 0, size), text.rfind('\n', 0, size))
    return text[:at if at > size // 2 else size], True


def pieces(text: str, size: int = CHUNK_CHARS) -> list[str]:
    """A long text in pieces of at most `size`, each cut at a line end, else a sentence end, else white space."""
    out = []
    start = 0
    n = len(text)
    while n - start > size:
        hi = start + size
        at = text.rfind('\n', start + size // 3, hi)
        if at < 0:
            at = max(text.rfind('. ', start + size // 3, hi), text.rfind('? ', start + size // 3, hi),
                     text.rfind('! ', start + size // 3, hi))
            at = at + 1 if at >= 0 else -1
        if at < 0:
            at = text.rfind(' ', start + size // 3, hi)
        if at <= start:
            at = hi
        out.append(text[start:at])
        start = at
    out.append(text[start:])
    return out


__all__ = ['OverBudget', 'budget', 'tick', 'json_depth', 'cut', 'pieces', 'SOURCE_CHARS', 'TOTAL_CHARS',
           'CHUNK_CHARS', 'JSON_DEPTH', 'JSON_STARTS', 'JSON_FIELDS', 'NUMBER_DIGITS', 'UNIT_CHARS', 'UNIT_MS',
           'REPLY_MS', 'HARD_S']
