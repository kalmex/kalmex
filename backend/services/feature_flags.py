"""Feature flags: switch a feature on for one workspace, a list, a group, a percentage of
workspaces or everyone, and show "coming soon" where it is not on yet.

    from services.feature_flags import flag_on, flag_state
    if flag_on('new_inbox', workspace_id):        # True or False; never raises, never waits on the network
        ...
    flag_state('new_inbox', workspace_id)          # 'on' | 'off' | 'coming_soon'

In a route, the workspace id is what `current_user` returns (the active workspace). The web app reads the
same answers through GET /flags and the useFlag hook (frontend/src/hooks/useFlag.js).

Where flags live: the tables of migration 20261023120000_feature_flags.sql. Only the service key reads
or writes them; each workspace sees only its own evaluated flags, and only Kalmex service admins change
them (routers/flags.py, X-Admin-Token).

How one flag decides, for one workspace, first match wins:
  1. kill switch (enabled = false)                       off everywhere, the rules stay as they are
  2. the workspace is switched off by name               off (an exception to a rollout)
  3. the workspace is switched on by name                on  (one workspace, or a list)
  4. everyone                                            on
  5. the workspace is in one of the flag's groups        on  ("beta", "staff" ...)
  6. the workspace's place is below the percentage       on  (a staged rollout: 10%, then 100%)
  7. otherwise                                           off
and "off" reads "coming_soon" when the flag says so.

A workspace's place (0 to 99) is the first 32 bits of sha256("<salt>:<workspace id>") modulo 100, with
the flag's salt or, by default, its key. It never changes, so raising 10% to 50% keeps the first 10% in,
and every flag picks its own 10%.

Fast: every read is answered from an in-memory copy of all flags. The copy is refreshed in a background
thread once it is older than KALMEX_FLAGS_REFRESH_SECONDS (default 15), so a read costs microseconds and
a change reaches every backend instance within that time (the instance that made it refreshes at once).

Fail safe: a missing table, a database outage or a broken row never raises. Before the first copy has
been read every flag is off (the very first read in a process waits at most KALMEX_FLAGS_FIRST_WAIT
seconds, default 1.5, for it); after that the last good copy is kept while the database cannot be
reached; a row that cannot be read is off. A feature behind a flag is off, never broken, when the flag
service is.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Callable

logger = logging.getLogger(__name__)

ON, OFF, COMING_SOON = 'on', 'off', 'coming_soon'
STATES = (ON, OFF, COMING_SOON)
KEY_RE = re.compile(r'^[a-z][a-z0-9_]{1,62}$')
UUID_RE = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')


def _env_float(name: str, default: float) -> float:
    try:
        return max(0.0, float(os.getenv(name, '') or default))
    except ValueError:
        return default


def normalize_workspace(workspace_id) -> str:
    return str(workspace_id or '').strip().lower()


def bucket(salt: str, workspace_id) -> int:
    """The workspace's stable place for one flag, 0 to 99."""
    digest = hashlib.sha256(f'{salt}:{normalize_workspace(workspace_id)}'.encode('utf-8')).digest()
    return int.from_bytes(digest[:4], 'big') % 100


@dataclass(frozen=True)
class Flag:
    key: str
    description: str = ''
    enabled: bool = True
    everyone: bool = False
    percent: int = 0
    groups: tuple = ()
    coming_soon: bool = False
    salt: str = ''
    workspaces_on: frozenset = frozenset()
    workspaces_off: frozenset = frozenset()

    @classmethod
    def from_row(cls, row: dict) -> 'Flag':
        """A stored flag. Raises on a row that cannot be read (the caller then leaves the flag off)."""
        key = str(row['key'])
        if not KEY_RE.match(key):
            raise ValueError(f'bad flag key {key!r}')
        percent = int(row.get('percent') or 0)
        if not 0 <= percent <= 100:
            raise ValueError(f'{key}: percent {percent} outside 0-100')

        def flag_bool(name, default):
            value = row.get(name, default)
            if not isinstance(value, bool):
                raise ValueError(f'{key}: {name} is not true or false')
            return value
        def flag_list(name):
            value = row.get(name, [])
            if not isinstance(value, list) or any(not isinstance(v, str) for v in value):
                raise ValueError(f'{key}: {name} is not a list of strings')
            if name == 'groups' and any(not KEY_RE.fullmatch(v) for v in value):
                raise ValueError(f'{key}: invalid group key')
            return value
        return cls(key=key, description=str(row.get('description') or ''), enabled=flag_bool('enabled', True),
                   everyone=flag_bool('everyone', False), percent=percent,
                   groups=tuple(str(g) for g in flag_list('groups')),
                   coming_soon=flag_bool('coming_soon', False), salt=str(row.get('salt') or ''),
                   workspaces_on=frozenset(normalize_workspace(w) for w in flag_list('workspaces_on')),
                   workspaces_off=frozenset(normalize_workspace(w) for w in flag_list('workspaces_off')))


@dataclass(frozen=True)
class Snapshot:
    flags: dict = field(default_factory=dict)      # key -> Flag
    groups: dict = field(default_factory=dict)     # group key -> frozenset of workspace ids
    broken: tuple = ()                             # keys of rows that could not be read (off)
    loaded_at: float = 0.0                         # time.monotonic() of the read; 0 = never read
    source: str = 'none'                           # 'database' | 'none'
    listed: bool = False                            # False: the answer had no flags list (unreadable, not "all off")

    broken_groups: tuple = ()                      # unreadable group keys; ? means unknown

    def groups_of(self, workspace_id) -> frozenset:
        ws = normalize_workspace(workspace_id)
        return frozenset(k for k, members in self.groups.items() if ws in members)


EMPTY = Snapshot()


def decide(flag: Flag | None, workspace_id, groups_of_workspace=frozenset()) -> tuple[str, str]:
    """-> (state, reason). The rules in order; see the module notes."""
    if flag is None:
        return OFF, 'no such flag'
    ws = normalize_workspace(workspace_id)

    def off(reason):
        return (COMING_SOON if flag.coming_soon else OFF), reason
    if not flag.enabled:
        return off('kill switch: the flag is switched off')
    if not ws:
        return off('no workspace')
    if ws in flag.workspaces_off:
        return off('switched off for this workspace')
    if ws in flag.workspaces_on:
        return ON, 'switched on for this workspace'
    if flag.everyone:
        return ON, 'on for everyone'
    shared = sorted(set(flag.groups) & set(groups_of_workspace))
    if shared:
        return ON, f'in group {shared[0]}'
    if flag.percent > 0:
        place = bucket(flag.salt or flag.key, ws)
        if place < flag.percent:
            return ON, f'in the first {flag.percent}% (place {place})'
        return off(f'not in the first {flag.percent}% (place {place})')
    return off('not switched on for this workspace')


def evaluate(flag: Flag | None, workspace_id, groups_of_workspace=frozenset()) -> str:
    return decide(flag, workspace_id, groups_of_workspace)[0]


# What every business relies on: the chat's brain, its approval cards, its web search and its page reading. These never wait for an
# allow-list row of one business; a stored flag can only switch them off (the operator's off switch, for everyone or
# for one business). No row, no group and no percentage is needed for them to be on.
OPERATOR_SWITCHES = frozenset({'chat_approvals', 'agent_web_search', 'agent_page_reading'})


def operator_state_in(snap: 'Snapshot', key: str, workspace_id) -> str:
    """An operator switch read from one copy of the flags: a missing row is on only when the flags list loaded and
    nothing broken may be this row; unreadable or broken is off."""
    if not snap.listed or any(b == '?' or str(b).strip().lower() == key for b in (snap.broken or ())):
        return OFF
    return operator_state(snap.flags.get(key), workspace_id)


def operator_state(flag: Flag | None, workspace_id) -> str:
    """An operator switch whose row was read: ON unless the row is killed or lists this business as off."""
    if flag is None:
        return ON
    if not flag.enabled or normalize_workspace(workspace_id) in flag.workspaces_off:
        return COMING_SOON if flag.coming_soon else OFF
    return ON


def parse_snapshot(data, loaded_at: float | None = None) -> Snapshot:
    """The database's kalmex_flags_snapshot() answer -> Snapshot. A broken flag row is left out (off)
    and named in .broken; unreadable group keys are recorded in .broken_groups."""
    if not isinstance(data, dict):
        raise ValueError('flag snapshot is not an object')
    flags, broken = {}, []
    for row in data.get('flags') or []:
        try:
            f = Flag.from_row(row)
            flags[f.key] = f
        except Exception as exc:   # one bad row never takes the others down
            key = row.get('key') if isinstance(row, dict) else None
            broken.append(str(key or '?'))
            logger.warning('feature flag %r cannot be read and stays off: %s', key, exc)
    groups, broken_groups = {}, []
    group_rows = data.get('groups')
    if not isinstance(group_rows, list):
        broken_groups.append('?')
        group_rows = []
    for row in group_rows:
        try:
            key = row['key']
            members = row['workspaces']
            if not isinstance(key, str) or not KEY_RE.fullmatch(key):
                raise ValueError('bad group key')
            if not isinstance(members, list) or any(not isinstance(w, str) for w in members):
                raise ValueError('group workspaces is not a list of strings')
            groups[key] = frozenset(normalize_workspace(w) for w in members)
        except Exception as exc:
            key = row.get('key') if isinstance(row, dict) else None
            broken_groups.append(str(key or '?').strip().lower())
            logger.warning('flag group cannot be read: %s', exc)
    return Snapshot(flags=flags, groups=groups, broken=tuple(broken), broken_groups=tuple(broken_groups),
                    loaded_at=time.monotonic() if loaded_at is None else loaded_at, source='database',
                    listed=isinstance(data.get('flags'), list))


@contextmanager
def _job_scope():
    """The reviewed service-key scope of feature 1.2 (workspaces, session S06) for the background read:
    a 'job' scope, named literally so S06's audit of every scope can read it. Before S06 is merged the
    client module has no scopes and every server-side read already uses the service key."""
    from services import supabase_client
    service_scope = getattr(supabase_client, 'service_scope', None)
    if service_scope is None:
        yield
        return
    with service_scope('job:feature_flags'):
        yield


def load_from_database() -> Snapshot:
    from services.supabase_client import get_supabase
    with _job_scope():
        data = get_supabase().rpc('kalmex_flags_snapshot', {}).execute().data
    return parse_snapshot(data)


class FlagStore:
    """The in-memory copy of every flag, refreshed in the background (see the module notes)."""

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
        self.loads = 0
        self.failures = 0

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
            snap = self.snapshot()
            if key in OPERATOR_SWITCHES:
                return operator_state_in(snap, key, workspace_id)
            return evaluate(snap.flags.get(key), workspace_id, snap.groups_of(workspace_id))
        except Exception as exc:     # fail safe: a broken flag service is "off", never an error
            logger.warning('feature flag %r read failed, treated as off: %s', key, exc)
            return OFF

    def for_workspace(self, workspace_id) -> dict:
        """Every flag that is on or coming soon for this workspace: {key: state}. Off flags are left
        out, so a workspace never learns the names of features it cannot see."""
        try:
            snap = self.snapshot()
            groups = snap.groups_of(workspace_id)
            out = {}
            for key, flag in snap.flags.items():
                state = (operator_state_in(snap, key, workspace_id) if key in OPERATOR_SWITCHES
                         else evaluate(flag, workspace_id, groups))
                if state != OFF:
                    out[key] = state
            for key in OPERATOR_SWITCHES - set(snap.flags):         # no row: on (the screens ask by name)
                if operator_state_in(snap, key, workspace_id) == ON:
                    out[key] = ON
            return out
        except Exception as exc:
            logger.warning('feature flags read failed, all treated as off: %s', exc)
            return {}

    def status(self) -> dict:
        snap = self._snap
        return {'loaded': snap is not None, 'flags': len(snap.flags) if snap else 0,
                'age_seconds': round(self._clock() - snap.loaded_at, 1) if snap else None,
                'refresh_seconds': self._ttl, 'broken': list(snap.broken) if snap else [],
                'last_error': self.last_error, 'loads': self.loads, 'failures': self.failures}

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
        # key scope of feature 1.2 is allowed there.
        threading.Thread(target=self._refresh, name='kalmex-feature-flags', daemon=True).start()
        return True

    def _refresh(self):
        try:
            snap = self._loader()
            if not isinstance(snap, Snapshot):
                raise TypeError('flag loader returned no snapshot')
            self._snap = snap
            self.last_error = ''
            self.loads += 1
        except Exception as exc:
            self.failures += 1
            self.last_error = f'{type(exc).__name__}: {str(exc)[:200]}'
            logger.warning('feature flags could not be read (%s); %s', self.last_error,
                           'keeping the last good copy' if self._snap else 'every flag is off')
        finally:
            with self._lock:
                self._refreshing = False
            self._first_done.set()

    def refresh_now(self, timeout: float = 5.0) -> bool:
        """Read the flags again now (after an admin change). True when a fresh copy arrived."""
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


def flag_state(key: str, workspace_id) -> str:
    """'on' | 'off' | 'coming_soon' for this workspace. Never raises."""
    return store.state(key, workspace_id)


def known() -> bool:
    """Whether the switches were read at all. False: an "off" is only "not known yet", so nothing may say a feature
    is switched off; the caller asks the person to try again."""
    return store.snapshot().listed


def flag_on(key: str, workspace_id) -> bool:
    """True only when the flag is on for this workspace. Never raises; off when in doubt."""
    return store.state(key, workspace_id) == ON


def flags_for(workspace_id) -> dict:
    return store.for_workspace(workspace_id)
