"""One live line (S123 - LIVE-L2, live channel design 2.6 and 2.7): GET /brain/v2/live?after=<cursor>.

The line belongs to one tab of one person in one business (the business from X-Kalmex-Workspace, the person from the
token). It carries only "this changed": a kind (a registry item key), the id of what changed and its chat, never a word,
a title, an amount or a state. Every screen then reads its own figures again through its own read, with the person's
rights (L3). Frames, a closed list:

    ready    {after}                    first: the newest note number this person can read here (0: none)
    note     {seq, kind, ref, chat}     a note above the cursor; notes are folded per (kind, ref) in each flush, the
                                        newest number kept, so a burst gives one frame per thing that changed
    reset    {after}                    the cursor cannot be continued (below the oldest note kept, a note the person can
                                        no longer read, or above the newest): every screen reads everything again once
    again    {seq}                      the window ended (WINDOW seconds without a note): connect again from `seq`
    closed   {code}                     membership removed or role changed (4403), sign-in ended or refused (4401)
    : keepalive                         an SSE comment every KEEPALIVE seconds on a fixed timer from the line's start

`after`: absent means "from now" (the first connect of a tab: its screens load on mount anyway); a number is the
cursor the tab holds (the `after` of ready or reset, the seq of the last note, the seq of again), and the line replays
every note above it, folded, or answers `reset` when it cannot. Negative is refused (422, the route).

Every read is the person's own: the notes' row rule (kalmex_live_notes: own notes, a business of this request, a chat
still readable) decides what exists for the line. Nothing here uses the service key; the watcher (services/live/watch.py)
only wakes the line, and the line never takes a number from it: every number it sends comes from its own reads.
"""
from __future__ import annotations

import asyncio
import time

KEEPALIVE = 15.0          # seconds between two keepalive comments, on a fixed timer from the line's start
WINDOW = 300.0            # keep a healthy idle line open across five minutes
FAILURE_WINDOW = 60.0     # reconnect sooner if the shared watcher cannot wake it
FOLD = 0.3                # seconds: at most one flush of notes per this long, every note of a flush folded per (kind, ref)
PAGE = 100                # notes per read
REPLAY_PAGES = 20         # a replay longer than this many pages is a reset (every screen reads once instead)
COLUMNS = 'seq,kind,ref,chat'
FRAME_FIELDS = {'ready': ('after',), 'note': ('seq', 'kind', 'ref', 'chat'), 'reset': ('after',),
                'again': ('seq',), 'closed': ('code',)}


class SignInRefused(Exception):
    """The database refused the person's token (expired, signed out): the line ends with closed 4401."""


def note_frame(row: dict) -> dict:
    """A note as the line sends it: the four fields of the note and nothing else (G16, frame contract)."""
    return {'type': 'note', 'seq': int(row['seq']), 'kind': str(row['kind']),
            'ref': str(row['ref']) if row.get('ref') else None, 'chat': str(row['chat']) if row.get('chat') else None}


def fold(rows: list[dict]) -> list[dict]:
    """One frame per (kind, ref) of these notes, the newest number of each kept, in number order."""
    newest: dict[tuple, dict] = {}
    for row in rows:
        key = (row['kind'], str(row.get('ref') or ''))
        if key not in newest or int(row['seq']) > int(newest[key]['seq']):
            newest[key] = row
    return [note_frame(r) for r in sorted(newest.values(), key=lambda r: int(r['seq']))]


class Reader:
    """The line's reads of its own notes, with the person's own client (the request's: their token and business)."""

    def __init__(self, client, line):
        self.client, self.line = client, line
        self.ws, self.person = line.key

    def _query(self):
        return self.client.table('kalmex_live_notes').select(COLUMNS).eq('user_id', self.ws).eq('person_id', self.person)

    def _run(self, build) -> list[dict]:
        from services.brain.record import fault_class
        self.line.reads += 1
        try:
            rows = build().execute().data or []
        except Exception as exc:  # noqa: BLE001 - said as the line's end
            if fault_class(exc) == 'auth':
                raise SignInRefused() from exc
            raise
        return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []

    def newest(self) -> int:
        rows = self._run(lambda: self._query().order('seq', desc=True).limit(1))
        return int(rows[0]['seq']) if rows else 0

    def from_(self, seq: int) -> list[dict]:
        """Notes with seq >= `seq` (the cursor's own note first, when it is still readable), one page."""
        return self._run(lambda: self._query().gte('seq', seq).order('seq').limit(PAGE))

    def above(self, seq: int) -> list[dict]:
        return self._run(lambda: self._query().gt('seq', seq).order('seq').limit(PAGE))


def newest_for(client, workspace_id: str, person_id: str) -> int | None:
    """The newest note this person can read here, for the app's first answer (GET /account/me `live_after`): every list the
    app reads comes after it, so its line starts from this number and nothing is read twice or missed. None: not known,
    the line then starts from now and every screen reads once (blocking)."""
    rows = (client.table('kalmex_live_notes').select('seq').eq('user_id', str(workspace_id)).eq('person_id', str(person_id))
            .order('seq', desc=True).limit(1).execute().data or [])
    return int(rows[0]['seq']) if rows else 0


async def _read(fn, *args):
    return await asyncio.to_thread(fn, *args)


async def _all_above(reader: Reader, cursor: int, pages: int) -> tuple[list[dict], bool]:
    """Every note above `cursor`, page by page; (notes, complete). Incomplete: more than `pages` pages."""
    out: list[dict] = []
    for _ in range(pages):
        rows = await _read(reader.above, cursor)
        out += rows
        if len(rows) < PAGE:
            return out, True
        cursor = int(rows[-1]['seq'])
    return out, False


async def follow(client, line, after: int | None, *, window: float | None = None, keepalive: float | None = None,
                 fold_every: float | None = None):
    """The frames of one line (see the module's text). `client` reads with the person's own token; `line` is the
    watcher's registration (services/live/watch.py open_line), closed here when the line ends."""
    from services.live import watch
    window = WINDOW if window is None else window
    keepalive = KEEPALIVE if keepalive is None else keepalive
    fold_every = FOLD if fold_every is None else fold_every
    reader = Reader(client, line)
    started = time.monotonic()
    beats = 1                                   # the next keepalive is at started + beats * keepalive (fixed)
    try:
        try:
            newest = await _read(reader.newest)
            yield {'type': 'ready', 'after': newest}
            cursor = line.cursor = newest
            if after is not None:
                cursor, frames = await _catch_up(reader, int(after), newest)
                line.cursor = cursor
                for frame in frames:
                    yield frame
        except SignInRefused:
            yield {'type': 'closed', 'code': 4401}
            return
        quiet_since = time.monotonic()
        flushed = 0.0
        while True:
            if line.revoked.is_set():
                yield {'type': 'closed', 'code': line.code or 4401}
                return
            now = time.monotonic()
            limit = min(window, FAILURE_WINDOW) if watch.failing() else window
            if now - quiet_since >= limit:
                yield {'type': 'again', 'seq': cursor}
                return
            beat_at = started + beats * keepalive
            if now >= beat_at:
                yield {'type': 'keepalive'}
                beats = int((now - started) // keepalive) + 1     # a missed beat is not sent twice
                continue
            if line.woken.is_set():
                wait = flushed + fold_every - now               # at most one flush per FOLD seconds
                if wait > 0:
                    await asyncio.sleep(min(wait, beat_at - now))
                    continue
                line.woken.clear()
                flushed = time.monotonic()
                try:
                    rows, complete = await _all_above(reader, cursor, REPLAY_PAGES)
                except SignInRefused:
                    yield {'type': 'closed', 'code': 4401}
                    return
                except Exception:  # noqa: BLE001 - the tab connects again from its cursor
                    yield {'type': 'again', 'seq': cursor}
                    return
                if line.revoked.is_set():
                    continue                                    # closed first: nothing is sent after the end
                if not complete:                                # a flood: every screen reads once instead
                    try:
                        cursor = line.cursor = max(int(rows[-1]['seq']), await _read(reader.newest))
                    except SignInRefused:
                        yield {'type': 'closed', 'code': 4401}
                        return
                    yield {'type': 'reset', 'after': cursor}
                    quiet_since = time.monotonic()
                elif rows:
                    cursor = line.cursor = int(rows[-1]['seq'])
                    for frame in fold(rows):
                        yield frame
                    quiet_since = time.monotonic()
                continue
            until = min(beat_at, quiet_since + limit) - now
            try:
                await asyncio.wait_for(line.woken.wait(), timeout=max(0.0, until))
            except asyncio.TimeoutError:
                pass
    finally:
        watch.close_line(line)


async def _catch_up(reader: Reader, after: int, newest: int) -> tuple[int, list[dict]]:
    """(cursor, frames) for a tab that holds cursor `after`: the notes above it folded, or one reset when the line
    cannot show that nothing was missed. A cursor the line can continue is one whose own note is still readable (every
    later note is newer, so none of them was purged before it), or 0 with every number from 1 still readable."""
    if after > newest:
        return newest, [{'type': 'reset', 'after': newest}]          # above the newest: another person's, a stale one
    if after == newest:
        return newest, []
    first = await _read(reader.from_, max(after, 1))
    start = after if after > 0 else 1
    if not first or int(first[0]['seq']) != start:
        return newest, [{'type': 'reset', 'after': newest}]          # below the oldest kept, or no longer readable
    rows = [r for r in first if int(r['seq']) > after]
    complete = len(first) < PAGE
    if not complete:
        more, complete = await _all_above(reader, int(first[-1]['seq']), REPLAY_PAGES - 1)
        rows += more
    if not complete:
        return newest, [{'type': 'reset', 'after': newest}]
    cursor = max([after] + [int(r['seq']) for r in rows])
    return max(cursor, newest), fold(rows)
