"""The switches of an installation: a feature is on or off for everybody who uses it.

    from services.feature_flags import flag_on
    if flag_on('soft_delete', workspace_id):        # True or False; never raises, never waits on the network
        ...

A switch is a row of the table kalmex_feature_flags: on when `enabled` and `everyone` are both true. SWITCHES below names
every switch and what it is without a row; docs/self-host/SETTINGS.md shows the list and the line that changes one. Only the
service key reads the table. A switch is asked for a business: where none is known, the answer is off. The web app reads the
same answers through GET /flags and the useFlag hook (frontend/src/hooks/useFlag.js).

Fast: every read is answered from an in-memory copy. The copy is refreshed in a background thread once it is older than
KALMEX_FLAGS_REFRESH_SECONDS (default 15), so a read costs microseconds and a change is noticed within that time.

Fail safe: a missing table, a database outage or a broken row never raises. Before the first copy has been read every switch is
off (the very first read in a process waits at most KALMEX_FLAGS_FIRST_WAIT seconds, default 1.5, for it); after that the last
good copy is kept while the database cannot be reached; a row that cannot be read is off.
"""
from __future__ import annotations

import logging
import os
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

logger = logging.getLogger(__name__)

ON, OFF = 'on', 'off'
KEY_RE = re.compile(r'^[a-z][a-z0-9_]{1,62}$')

# every switch the program asks for, and what it does when it is on
SWITCHES = {
    'agent_web_search': 'Kalmex searches the web.',
    'agent_page_reading': 'Kalmex opens and reads web pages. It needs the web search.',
    'connections': 'Gmail and Google Calendar can be connected and used.',
    'soft_delete': 'A deleted item can be brought back for 30 days.',
    'two_step_required': 'Owners and admins must set up two-step sign-in before they go on.',
    'advanced_settings': 'Settings shows the page Advanced, with the keys of Tavily and Perplexity.',
}
# The chat relies on these two: a stored row can only switch them off, and without a row they are on.
ON_WITHOUT_A_ROW = frozenset({'agent_web_search', 'agent_page_reading'})


def _env_float(name: str, default: float) -> float:
    try:
        return max(0.0, float(os.getenv(name, '') or default))
    except ValueError:
        return default


@dataclass(frozen=True)
class Flag:
    key: str
    enabled: bool = True
    everyone: bool = False

    @classmethod
    def from_row(cls, row: dict) -> 'Flag':
        """A stored switch. Raises on a row that cannot be read (the caller then leaves the switch off)."""
        key = str(row['key'])
        if not KEY_RE.match(key):
            raise ValueError(f'bad key {key!r}')
        values = {name: row.get(name, default) for name, default in (('enabled', True), ('everyone', False))}
        for name, value in values.items():
            if not isinstance(value, bool):
                raise ValueError(f'{key}: {name} is not true or false')
        return cls(key=key, **values)


@dataclass(frozen=True)
class Snapshot:
    flags: dict = field(default_factory=dict)      # key -> Flag
    broken: tuple = ()                             # keys of rows that could not be read (off)
    loaded_at: float = 0.0                         # time.monotonic() of the read; 0 = never read
    listed: bool = False                           # False: the answer had no list of switches (unreadable, not "all off")


EMPTY = Snapshot()


def evaluate(snap: Snapshot, key: str, workspace_id) -> str:
    """ON or OFF, read from one copy of the switches."""
    if not str(workspace_id or '').strip():
        return OFF
    flag = snap.flags.get(key)
    if key not in ON_WITHOUT_A_ROW:
        return ON if flag is not None and flag.enabled and flag.everyone else OFF
    # no row is on only when the list was read and nothing broken may be this row
    if not snap.listed or any(b == '?' or str(b).strip().lower() == key for b in (snap.broken or ())):
        return OFF
    return ON if flag is None or flag.enabled else OFF


def parse_snapshot(data, loaded_at: float | None = None) -> Snapshot:
    """The database's kalmex_flags_snapshot() answer -> Snapshot. A broken row is left out (off) and named in .broken."""
    if not isinstance(data, dict):
        raise ValueError('the answer is not an object')
    flags, broken = {}, []
    for row in data.get('flags') or []:
        try:
            f = Flag.from_row(row)
            flags[f.key] = f
        except Exception as exc:   # one bad row never takes the others down
            key = row.get('key') if isinstance(row, dict) else None
            broken.append(str(key or '?'))
            logger.warning('the switch %r cannot be read and stays off: %s', key, exc)
    return Snapshot(flags=flags, broken=tuple(broken), loaded_at=time.monotonic() if loaded_at is None else loaded_at,
                    listed=isinstance(data.get('flags'), list))


def load_from_database() -> Snapshot:
    from services.supabase_client import get_supabase, service_scope
    with service_scope('job:feature_flags'):
        data = get_supabase().rpc('kalmex_flags_snapshot', {}).execute().data
    return parse_snapshot(data)


class FlagStore:
    """The in-memory copy of every switch, refreshed in the background (see the module notes)."""

    def __init__(self, loader: Callable[[], Snapshot] | None = None, ttl: float | None = None,
                 first_wait: float | None = None, retry: float = 2.0, clock=time.monotonic):
        self._loader = loader or load_from_database
        self._ttl = _env_float('KALMEX_FLAGS_REFRESH_SECONDS', 15.0) if ttl is None else ttl
        self._first_wait = _env_float('KALMEX_FLAGS_FIRST_WAIT', 1.5) if first_wait is None else first_wait
        self._retry = retry
        self._clock = clock
        self._snap: Snapshot | None = None
        self._lock = threading.Lock()
        self._refreshing = False
        self._attempted_at: float | None = None
        self._first_done = threading.Event()
        self._first_deadline: float | None = None
        self.last_error = ''

    # ---- reads (never raise)
    def snapshot(self) -> Snapshot:
        snap = self._snap
        if snap is None:
            self._kick()
            # Only the first moments of a process wait for the first copy (every read in that window
            # waits until it ends at the latest); after it, reads answer "off" at once until a copy is there.
            with self._lock:
                if self._first_deadline is None:
                    self._first_deadline = time.monotonic() + self._first_wait
                left = self._first_deadline - time.monotonic()
            if left > 0:
                self._first_done.wait(left)
            return self._snap or EMPTY
        if self._clock() - snap.loaded_at >= self._ttl:
            self._kick()
        return snap

    def state(self, key: str, workspace_id) -> str:
        try:
            return evaluate(self.snapshot(), key, workspace_id)
        except Exception as exc:     # fail safe: a switch that cannot be read is off, never an error
            logger.warning('the switch %r could not be read and counts as off: %s', key, exc)
            return OFF

    def for_workspace(self, workspace_id) -> dict:
        """Every switch that is on: {key: 'on'}. One that is off is left out."""
        try:
            snap = self.snapshot()
            return {key: ON for key in sorted(ON_WITHOUT_A_ROW | set(snap.flags)) if evaluate(snap, key, workspace_id) == ON}
        except Exception as exc:
            logger.warning('the switches could not be read and all count as off: %s', exc)
            return {}

    # ---- refresh
    def _kick(self) -> bool:
        with self._lock:
            if self._refreshing:
                return False
            now = self._clock()
            if self._attempted_at is not None and now - self._attempted_at < self._retry:
                return False
            self._refreshing = True
            self._attempted_at = now
        # A new thread starts with an empty context: never inside a person's request, so the service
        # key scope is allowed there.
        threading.Thread(target=self._refresh, name='kalmex-feature-flags', daemon=True).start()
        return True

    def _refresh(self):
        try:
            snap = self._loader()
            if not isinstance(snap, Snapshot):
                raise TypeError('the loader returned no snapshot')
            self._snap = snap
            self.last_error = ''
        except Exception as exc:
            self.last_error = f'{type(exc).__name__}: {str(exc)[:200]}'
            logger.warning('the switches could not be read (%s); %s', self.last_error,
                           'the last good copy stays' if self._snap else 'every switch is off')
        finally:
            with self._lock:
                self._refreshing = False
            self._first_done.set()

    def refresh_now(self, timeout: float = 5.0) -> bool:
        """Read the switches again now. True when a fresh copy arrived."""
        before = self._snap
        with self._lock:
            self._attempted_at = None
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._kick():
                break
            time.sleep(0.02)
        while time.monotonic() < deadline:
            with self._lock:
                busy = self._refreshing
            if not busy:
                break
            time.sleep(0.02)
        return self._snap is not None and self._snap is not before

    def reset(self, loader: Callable[[], Snapshot] | None = None):
        """Tests: forget the copy (and optionally swap the loader)."""
        with self._lock:
            self._snap = None
            self._attempted_at = None
            self._refreshing = False
            self._first_done = threading.Event()
            self._first_deadline = None
            if loader is not None:
                self._loader = loader
            self.last_error = ''


store = FlagStore()


def flag_on(key: str, workspace_id) -> bool:
    """True only when the switch is on. Never raises; off when in doubt."""
    return store.state(key, workspace_id) == ON
