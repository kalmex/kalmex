"""Whether a run has read text written outside the business.

Why it failed: the mark was decided per call site by hand and kept by hand. A background or scheduled job that was
saved and resumed lost it (the jobs' checkpoint did not keep it), reads that return text other people wrote (task
notes, customer rows) were declared the business's own, and a read nobody declared counted as own.

The general rule, one home each:

    is_outside(name)                the origin of a read, from the one list in data (read_origins.json). A read the
                                    list does not name as own is outside (fail closed)
    kept(read, seen)                the mark as every checkpoint keeps it: the work engine's
                                    and the jobs' (services/agent/background.py checkpoint_of, the fast lane's hand-off)
    restored(saved, messages)       the one resume of it: the kept mark, or an answered result of an outside read that
                                    the saved messages hold (a checkpoint written before the mark was kept)
    restore(ctx, saved, messages)   the same, onto a tool context

What an action does with the mark is decided where actions are decided (engine._act, gate._outward): after an outside
read nothing outward goes by itself; it is asked on its card.

Fix round 2 (check 2 H1): "outside text has entered" is a fact of the conversation, not of one turn or one job. It is
set where outside text enters the conversation's state, on the row that keeps it, and never cleared: the older
runtime's turn row (`kalmex_chat_turns.metrics.outside`, written with the turn by `entered`), brain v2's request row
(`kalmex_requests.routing.outside`, written by the conversation since 18.49 O1). Every way work starts from a
conversation reads it through one function:

    of_conversation(store)          the conversation's mark: the marked rows its store reads (`outside_rows`, both
                                    runtimes' rows), or brain v2's request rows already in hand. A read that fails is
                                    marked (fail closed)
    start(ctx, store)               the same, joined onto a run's tool context before it can act

The start paths are a list in data (outside_starts.json); tests/test_outside_starts.py walks every one in both
runtimes.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

ORIGINS = json.loads(Path(__file__).with_name('read_origins.json').read_text(encoding='utf-8'))
OWN = frozenset(ORIGINS['own'])
KEPT = 12          # the outside reads a card names at most (the first ones of the run)
# every way work starts from a conversation, each reading the conversation's mark through `of_conversation`
STARTS = json.loads(Path(__file__).with_name('outside_starts.json').read_text(encoding='utf-8'))['starts']


def is_outside(name: str) -> bool:
    """A read whose result can carry text written outside the business: every read the list does not name as own."""
    return str(name or '') not in OWN


def kept(read: bool, seen) -> dict:
    """The mark as a checkpoint keeps it (the keys of the work engine's checkpoint since REGISTRY-SLICE-3)."""
    return {'outside_read': bool(read),
            'outside_seen': [dict(x) for x in seen or () if isinstance(x, dict)][:KEPT]}


def restored(saved, messages=()) -> tuple[bool, list]:
    """(outside_read, outside_seen) of a run that goes on from `saved`. Fail closed: a checkpoint that does not say
    so but whose messages hold the result of an outside read is a run that read outside text."""
    saved = saved if isinstance(saved, dict) else {}
    seen = [dict(x) for x in saved.get('outside_seen') or () if isinstance(x, dict)][:KEPT]
    return bool(saved.get('outside_read')) or bool(seen) or _holds_outside_result(messages), seen


def restore(ctx, saved, messages=()) -> None:
    ctx.outside_read, ctx.outside_seen = restored(saved, messages)


def _holds_outside_result(messages) -> bool:
    """Does any message hold the result of an outside read (a result part names the tool that answered; the model
    writes calls and text, never a result part)? A failed one counts: the read was attempted (fix round 3)."""
    from services.agent.tools import BY_NAME
    for m in messages or ():
        for p in getattr(m, 'parts', ()) or ():
            name = getattr(p, 'name', None)
            if hasattr(p, 'call_id') and name in BY_NAME and BY_NAME[name].kind == 'read' and is_outside(name):
                return True
    return False


# ------------------------------------------------------------------ the conversation's mark

def row_mark(row) -> tuple[bool, list]:
    """The mark one row of a conversation keeps: an older runtime turn's (`outside`, its metrics' kept mark) or a
    brain v2 request's (`routing`: outside, or tainted, as the conversation wrote it)."""
    row = row if isinstance(row, dict) else {}
    routing = row.get('routing') if isinstance(row.get('routing'), dict) else {}
    if routing.get('outside') is True or routing.get('tainted') is True:
        # the pictures the person attached are named on the card that follows: the line says what it was prepared from
        label = 'pdf_label' if routing.get('pdf_input') is True else 'picture_label'
        if routing.get('file_input') is True:
            label = 'file_label'
        return True, ([{'source': ORIGINS[label], 'from': ''}] if routing.get('picture_input') is True else [])
    return restored(row['outside']) if isinstance(row.get('outside'), dict) else (False, [])


def of_conversation(store=None, rows=None) -> tuple[bool, list]:
    """THE one read of whether outside text has entered a conversation, and what it was: (read, seen). `store` is the
    conversation's store (services/agent/store.py ChatRecords, or tests/memory_store.py MemoryStore in the tests): `outside_rows()` gives its marked rows of
    both runtimes. `rows`: brain v2's request rows of the conversation already read (their routing). A store that
    cannot be read counts as marked (fail closed: nothing outward then goes by itself)."""
    found = list(rows or ())
    if store is not None:
        try:
            found += list(store.outside_rows() or ())
        except Exception as exc:  # noqa: BLE001 - not known: marked
            logger.warning('the outside mark of a conversation could not be read (%s): marked', type(exc).__name__)
            return True, []
    read, seen = False, []
    for row in found:
        r, s = row_mark(row)
        read = read or r
        seen += [x for x in s if x not in seen]
    return read, seen[:KEPT]


def join(ctx, read: bool, seen) -> None:
    """Add a mark to a run's tool context (never clears one it already holds)."""
    ctx.outside_read = bool(getattr(ctx, 'outside_read', False)) or bool(read)
    kept = getattr(ctx, 'outside_seen', None)
    if not isinstance(kept, list):
        kept = []
    for x in seen or ():
        if x not in kept and len(kept) < KEPT:
            kept.append(dict(x))
    ctx.outside_seen = kept


def start(ctx, store=None, rows=None) -> None:
    """A run that starts from a conversation (every path of STARTS) begins with the conversation's mark."""
    join(ctx, *of_conversation(store, rows))


def entered(ctx) -> dict:
    """The outside-content mark that a stored run contributes to the conversation. Written on every row of a marked run, so the mark stays with the conversation however long."""
    return kept(ctx.outside_read, ctx.outside_seen) if getattr(ctx, 'outside_read', False) else {}
