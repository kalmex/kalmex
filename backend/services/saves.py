"""A save the database refused, handled one way everywhere.

Every other failure of a save can pass (the database was away, a lease moved, the state changed) and has its own rule. A
refused save is final: the same words will be refused again. So:

    refused(exc)              the rule that refused it (a constraint's name or the database's code), or None
    final(exc)                the same, and a database function's own refusal of what it was given
    told(what, exc)           the one log line of a save that did not land: never the database's text, which repeats the
                              row and so the person's words. A refused save is an error an operator sees
    note(what, fn, ...)       a record that is only a note about the person's work: the work goes on. `smaller`: the same
                              note without its details, tried when the whole one is refused

A record the work needs is never swallowed: the caller ends the work with the reason `NOT_KEPT` and the way to ask again
. Only what stands beside an answer is
given up for it, and the answer then says so (brain/record.py `words_only`).
"""
from __future__ import annotations

import asyncio
import logging
import re

logger = logging.getLogger(__name__)
NOT_KEPT = 'not_kept'            # the reason a person is told: work.answer.not_kept, hud.chat2.failure.not_kept
_CONSTRAINT = re.compile(r'check constraint "([A-Za-z0-9_]{1,128})"')
# too long for its column, a character text cannot hold, more than an index or a row takes, a body the way in refuses
_FINAL = frozenset({'22001', '22P05', '22021', '54000', '413'})


def refused(exc: BaseException | None) -> str | None:
    """The rule by which the database refused these words for good, or None. A trigger that raises 23514 speaks of a
    state, not of the words, and names no constraint."""
    for _ in range(5):
        if exc is None:
            return None
        rule = getattr(exc, 'rule', None)
        if rule:
            return str(rule)
        code = str(getattr(exc, 'code', '') or getattr(exc, 'sqlstate', '') or '')
        if code in _FINAL:
            return code
        if code == '23514':
            named = _CONSTRAINT.search(str(getattr(exc, 'message', '') or exc))
            if named:
                return named.group(1)
        exc = exc.__cause__
    return None


def final(exc: BaseException | None) -> bool:
    """Whether the same call would be refused again: the words themselves, or a function's own rule on them (22023)."""
    if refused(exc):
        return True
    code = str(getattr(exc, 'code', '') or getattr(exc, 'sqlstate', '') or '')
    return code in ('22023', 'invalid')


def told(what: str, exc: BaseException) -> None:
    """Say once that a save did not land, in the log only."""
    if final(exc):
        logger.error('%s: the database refused to keep it (%s)', what, refused(exc) or 'not valid')
        return
    code = re.sub(r'[^A-Za-z0-9]', '', str(getattr(exc, 'code', '') or getattr(exc, 'sqlstate', '') or ''))[:16]
    logger.warning('%s: it did not land (%s %s)', what, type(exc).__name__, code or '-')


async def note(what: str, fn, *args, smaller: tuple | None = None, **kw):
    """Write a record that is only a note, off the event loop. Returns what it answered, or None when it did not land."""
    try:
        return await asyncio.to_thread(fn, *args, **kw)
    except Exception as exc:  # noqa: BLE001 - the work the note is about goes on
        told(what, exc)
        if smaller is None or not final(exc):
            return None
    return await note(f'{what}, without its details', fn, *smaller, **kw)
