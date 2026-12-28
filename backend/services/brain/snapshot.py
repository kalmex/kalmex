"""The conversation role's snapshot store: what the front call reads of a chat,
kept per process so a warm chat starts its call sooner. Correctness never depends on it:

    get(record, person)   ALWAYS reads the person's access to the chat fresh and the chat's newest event seq, both
                          beside the begin trip (inside the role's prompt build); refused access drops the entry and
                          raises RecordRefused('not_found'); a newer seq reads the chat rows again; a
                          missing or old entry is built (cold)
    warm(record, person)  the warm route: the same as get, nothing returned (no model call, nothing saved)
    has / drop / drop_person / drop_business

Keys are (business, chat, person): an entry never serves another person or another business. At most 256 entries
(the least recently used goes first) and 10 minutes of age.
"""
from __future__ import annotations

import asyncio
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field

from services.brain.record import RecordRefused

MAX_ENTRIES = 256
MAX_AGE_SECONDS = 600.0


@dataclass
class Snap:
    access: object
    rows: list
    as_of_seq: int
    built_at: float
    cold: bool = False
    age_ms: int = 0
    extra: dict = field(default_factory=dict)


class Snapshots:
    def __init__(self, *, max_entries: int = MAX_ENTRIES, max_age: float = MAX_AGE_SECONDS, clock=time.monotonic):
        self.max_entries, self.max_age, self.clock = max_entries, max_age, clock
        self.entries: OrderedDict[tuple, Snap] = OrderedDict()
        self.lock = threading.RLock()

    @staticmethod
    def key(record, person) -> tuple:
        return (str(getattr(record, 'workspace_id', '')), str(getattr(record, 'cid', '')), str(person))

    def has(self, record, person) -> bool:
        with self.lock:
            return self.key(record, person) in self.entries

    def drop(self, record, person) -> None:
        with self.lock:
            self.entries.pop(self.key(record, person), None)

    def drop_person(self, workspace_id, person) -> None:
        """A person's entries in one business (None: in every business)."""
        with self.lock:
            for k in [k for k in self.entries
                      if (workspace_id is None or k[0] == str(workspace_id)) and k[2] == str(person)]:
                del self.entries[k]

    def drop_business(self, workspace_id) -> None:
        with self.lock:
            for k in [k for k in self.entries if k[0] == str(workspace_id)]:
                del self.entries[k]

    def _read(self, record, context) -> list:
        start = int(context.get('summarized_upto_seq') or 0)
        rows = record.chat_rows(after_seq=start) if start else record.chat_rows()
        return rows

    def get(self, record, person) -> Snap:
        """The fresh access check and the seq read, every time (M4: no skip), then the entry as it stands."""
        key = self.key(record, person)
        access = record.access(person)
        if access is None or not access.readable:
            self.drop(record, person)
            raise RecordRefused('not_found', 'not found in this business')
        seq = int(record.newest_seq())
        reader = getattr(record, 'chat_context', None)
        context = reader() if reader else {}
        now = self.clock()
        with self.lock:
            entry = self.entries.get(key)
            if entry is not None and now - entry.built_at > self.max_age:
                del self.entries[key]
                entry = None
        if (entry is not None and entry.as_of_seq == seq
                and entry.extra.get('summarized_at') == context.get('summarized_at')):
            snap = Snap(access, list(entry.rows), seq, entry.built_at, cold=False,
                        age_ms=int((now - entry.built_at) * 1000))
        else:
            rows = self._read(record, context)
            snap = Snap(access, rows, seq, now, cold=entry is None,
                        age_ms=0 if entry is None else int((now - entry.built_at) * 1000))
        snap.extra = context
        with self.lock:
            self.entries[key] = Snap(access, list(snap.rows), snap.as_of_seq, snap.built_at,
                                     extra={'summarized_at': context.get('summarized_at')})
            self.entries.move_to_end(key)
            while len(self.entries) > self.max_entries:
                self.entries.popitem(last=False)
        return snap

    def warm(self, record, person) -> None:
        self.get(record, person)


STORE = Snapshots()          # the process's store (the routes); a role in a test may hold its own


def membership_changed(workspace_id, person) -> None:
    """A person's membership changed or ended (a role change, a removal, leaving; None: every business, e.g. every
    sign-in ended): their entries go now. The fresh access check of every request stays the guard."""
    STORE.drop_person(workspace_id, person)


def business_ended(workspace_id) -> None:
    """A business was deleted: every entry of it goes."""
    STORE.drop_business(workspace_id)


async def warm_route(record, person) -> None:
    """The warm route's snapshot (DESIGN 3.11): built with the person's own token, no model call, nothing saved."""
    await asyncio.to_thread(STORE.warm, record, person)
