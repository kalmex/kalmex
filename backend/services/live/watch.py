"""The live channel's watcher and wake map (S123 - LIVE-L2, live channel design 2.5).

The access watcher also reads marks while at least one live line is open on this process. Once a
second it makes ONE call, `kalmex_live_marks`, with the (business, person) pairs that have a line on THIS process, in the
service scope `job:live_marks` (services/service_key_allowlist.py). It gets back the newest note number of each pair and
applies the access changes before waking the local lines whose owner's number advanced:

  - what it reads never leaves the process: no number of it is sent to anyone, it only chooses which lines to wake;
  - a woken line reads its own notes with the person's own token (services/live/channel.py), so a wrong wake (a bug, a
    planted mistake) costs one read that finds nothing; rights never depend on the watcher;
  - its cost does not grow with lines or businesses: one read a second per process, whatever is connected.

A line is woken by its own (business, person) key only: a mark of another person, even in the same business, wakes
nothing of it, so a line's rhythm says nothing about anyone else's work (design Part 3, attacks 1, 2 and 11).

The lines are registered with the access watch of services/auth.py as well (auth.watch_line): removing a member, a role
change and a sign-in that ended close them like a WebSocket, on every process.
"""
from __future__ import annotations

import asyncio
import logging
import threading
import time

from services import db_retry
from services.background.backoff import Backoff

logger = logging.getLogger(__name__)
_retry = Backoff()

PERIOD = 1.0              # seconds between two reads of the marks (one read each)
MAX_LINES = 8             # live lines of one person on one process; the next one is refused (429)
SCOPE = 'job:live_marks'

_lock = threading.Lock()
_lines: dict[int, 'Line'] = {}
_state: dict = {'reads': 0, 'failures': 0, 'last_ok': None, 'failing_since': None, 'error': ''}


class TooManyLines(Exception):
    """The person already holds MAX_LINES live lines on this process."""


class Line:
    """One open live line (one tab): who it is for, its own event loop, and its wake. The access watch of
    services/auth.py closes it like a socket (it has the same `who`, `opened`, `loop`, `revoked` and `revoke`)."""

    def __init__(self, who):
        self.who = who
        self.key = (str(who.workspace_id), str(who.person_id))
        self.loop = asyncio.get_running_loop()
        self.opened = time.time()
        self.revoked = asyncio.Event()
        self.code: int | None = None
        self.woken = asyncio.Event()
        self.cursor = 0            # the newest note number this line has read with the person's token
        self.woken_for = 0         # the newest mark this line was woken for (internal: never sent, never a cursor)
        self.wakes = 0
        self.reads = 0             # note reads this line made with the person's token (tests count them)

    # ---- the watcher's side (any thread): only ever through the line's own loop
    def tell(self, mark: int) -> None:
        try:
            self.loop.call_soon_threadsafe(self._told, int(mark))
        except RuntimeError:       # that loop is closed: its line went with it
            pass

    def _told(self, mark: int) -> None:
        # woken when the person's mark is above what the line has read and above what it was last woken for (a note
        # the person can no longer read stays above the cursor: one read finds nothing, then no wake until it moves)
        if mark > max(self.cursor, self.woken_for):
            self.woken_for = mark
            self.wakes += 1
            self.woken.set()

    # ---- the access watch's side (services/auth.py revoke_all, close_sockets, close_session_sockets)
    async def revoke(self, code: int, reason: str = '') -> None:
        if self.revoked.is_set():
            return
        self.code = int(code)
        self.revoked.set()
        self.woken.set()


def open_line(who) -> Line:
    """Register a new line of `who` on this process (inside the request's event loop); TooManyLines past MAX_LINES."""
    line = Line(who)
    with _lock:
        mine = sum(1 for x in _lines.values() if x.key[1] == line.key[1])
        if mine >= MAX_LINES:
            raise TooManyLines(line.key[1])
        _lines[id(line)] = line
    from services import auth
    auth.watch_line(line)
    _ensure()
    return line


def close_line(line: Line) -> None:
    with _lock:
        _lines.pop(id(line), None)
    from services import auth
    auth.unwatch_line(line)


def lines() -> list[Line]:
    with _lock:
        return list(_lines.values())


def _ensure() -> None:
    from services import auth
    auth._ensure_access_watch()


def _read(keys: list[tuple[str, str]]):
    from services import auth
    from services.supabase_client import get_supabase, service_scope
    watched, params = auth.access_params()
    with service_scope('job:live_marks'), db_retry.within(0):
        data = get_supabase().rpc('kalmex_live_marks', {'p_keys': [list(k) for k in keys], **params}).execute().data
        return watched, data


def failure_delay():
    return _retry.failed(PERIOD)


async def tick() -> bool:
    """One read of the marks of every key with a line here, and the wake of the lines whose mark moved. False when
    there is no line (nothing is read)."""
    with _lock:
        keys = sorted({x.key for x in _lines.values()})
    if not keys:
        return False
    _state['reads'] += 1
    try:
        from services import auth
        watched, snapshot = await asyncio.to_thread(_read, keys)
        await auth.apply_access(watched, snapshot)
        rows = snapshot['marks']
        _retry.reset()
    except Exception as exc:  # noqa: BLE001 - the lines still end at their window and read on reconnect
        _state['failures'] += 1
        _state['error'] = type(exc).__name__
        if _state['failing_since'] is None:
            _state['failing_since'] = time.time()
            logger.warning('live: the watcher cannot read the marks (%s); lines catch up at their window end',
                           type(exc).__name__)
        if db_retry.is_away(exc):
            raise  # back off the combined read without probing an unavailable service again
        return True
    _state['last_ok'], _state['failing_since'], _state['error'] = time.time(), None, ''
    marks = {}
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, dict) and row.get('seq') is not None:
            marks[(str(row.get('user_id')), str(row.get('person_id')))] = int(row['seq'])
    for line in lines():
        mark = marks.get(line.key)
        if mark is not None:
            line.tell(mark)
    return True


def failing() -> bool:
    return _state['failing_since'] is not None


def status() -> dict:
    """The watcher as /health names it (admin details): idle, ok or failing, and its counts."""
    running = bool(lines())
    state = 'failing' if failing() else ('ok' if running else 'idle')
    return {'state': state, 'lines': len(lines()), 'reads': _state['reads'], 'failures': _state['failures'],
            'error': _state['error'],
            'failing_for_s': round(time.time() - _state['failing_since'], 1) if _state['failing_since'] else 0}
