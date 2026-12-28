"""S123 - LIVE-L2 (live channel design 2.5 to 2.7): the live line and the watcher, without a database.

The cases against a real database, PostgREST and two backend processes are in db/tests/test_live_channel.py and
db/tests/test_live_channel_rights.py (the backend's own test world is offline, tests/offline_world.py). Here:

  - the frames: only ready, note, reset, again, closed and the keepalive comment, each in the contract
    ; a note frame has exactly type, seq, kind, ref and chat (acceptance 2)
  - fold: one frame per (kind, ref), the newest number kept; catch-up: replay above the cursor, reset for a cursor below
    the oldest kept, a note the person can no longer read, or above the newest (acceptance 3)
  - the keepalive runs on a fixed timer that wakes never move; a line that is not woken makes no read (acceptance 4)
  - the watcher: one read a tick whatever the number of lines, a line is woken only by its own person's mark
  - revoke ends the line with closed and nothing after it (acceptance 5); the ninth line of one person is refused (9)
  - the SSE helpers have one home (services/brain/sse.py) and the line never uses the service key (planted mistakes)
"""
import asyncio
import re
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from tests import live_frames  # noqa: E402


@pytest.fixture(autouse=True)
def offline_supabase(monkeypatch):
    monkeypatch.setenv('SUPABASE_URL', 'http://127.0.0.1:9')

WS, ME, OTHER = '11111111-1111-1111-1111-111111111111', '22222222-2222-2222-2222-222222222222', \
    '33333333-3333-3333-3333-333333333333'
REF = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa'
CHAT = 'cccccccc-cccc-cccc-cccc-cccccccccccc'


class FakeNotes:
    """The person's readable notes as the row rule shows them, behind the postgrest-shaped calls the line makes."""

    def __init__(self, rows=None):
        self.rows = list(rows or [])
        self.reads = 0

    def table(self, name):
        assert name == 'kalmex_live_notes'
        return _Query(self)


class _Query:
    def __init__(self, store):
        self.store, self.filters, self.desc, self.n = store, [], False, None

    def select(self, columns):
        assert set(columns.split(',')) == {'seq', 'kind', 'ref', 'chat'}
        return self

    def eq(self, column, value):
        self.filters.append(lambda r: str(r.get(column, {'user_id': WS, 'person_id': ME}.get(column))) == str(value))
        return self

    def gt(self, column, value):
        self.filters.append(lambda r: r[column] > value)
        return self

    def gte(self, column, value):
        self.filters.append(lambda r: r[column] >= value)
        return self

    def order(self, column, desc=False):
        self.desc = desc
        return self

    def limit(self, n):
        self.n = n
        return self

    def execute(self):
        self.store.reads += 1
        rows = sorted([r for r in self.store.rows if all(f(r) for f in self.filters)], key=lambda r: r['seq'],
                      reverse=self.desc)
        return SimpleNamespace(data=[{k: r[k] for k in ('seq', 'kind', 'ref', 'chat')} for r in rows[:self.n]])


def note(seq, kind='work.items', ref=REF, chat=CHAT):
    return {'seq': seq, 'kind': kind, 'ref': ref, 'chat': chat}


@pytest.fixture(autouse=True)
def no_outside_watchers(monkeypatch):
    """The line registers with the access watch and starts the marks watcher; neither may reach a database here."""
    from services import auth
    from services.live import watch
    monkeypatch.setattr(auth, '_ensure_access_watch', lambda: None)
    monkeypatch.setattr(watch, '_ensure', lambda: None)
    yield
    with watch._lock:
        watch._lines.clear()
    auth._OPEN_SOCKETS.clear()


def who(person=ME, ws=WS, session=None):
    return SimpleNamespace(person_id=person, workspace_id=ws, session_id=session, role='member')


async def run_line(store, after, actions=(), *, window=1.5, keepalive=0.4, fold_every=0.05, person=ME):
    """Run one line against `store`; `actions` are (seconds, callable(line)) done while it runs. Returns (frames with
    their time since the start, the line)."""
    from services.live import channel, watch
    line = watch.open_line(who(person))
    out, t0 = [], time.monotonic()

    async def drive():
        for at, act in actions:
            await asyncio.sleep(max(0.0, at - (time.monotonic() - t0)))
            res = act(line)
            if asyncio.iscoroutine(res):
                await res
    task = asyncio.create_task(drive())
    async for frame in channel.follow(store, line, after, window=window, keepalive=keepalive, fold_every=fold_every):
        out.append((round(time.monotonic() - t0, 3), frame))
    task.cancel()
    return out, line


def frames_of(out):
    return [f for _, f in out if f['type'] != 'keepalive']


# ------------------------------------------------------------------ acceptance 2: the frames

def test_every_frame_is_in_the_contract_and_a_note_has_exactly_five_fields():
    store = FakeNotes([note(1), note(2, 'chats.chats', CHAT), note(3)])

    def add(line):
        store.rows.append(note(4, 'actions.waiting', REF))
        line._told(4)
    out, _ = asyncio.run(run_line(store, 1, [(0.2, add), (0.5, lambda line: line.revoke(4403, 'removed'))]))
    frames = frames_of(out)
    assert [f['type'] for f in frames][0] == 'ready'
    assert {f['type'] for f in frames} <= set(live_frames.FRAMES)
    for f in frames:
        assert live_frames.problems(f) == [], (f, live_frames.problems(f))
    notes = [f for f in frames if f['type'] == 'note']
    assert notes and all(tuple(f) == ('type', 'seq', 'kind', 'ref', 'chat') for f in notes)
    assert frames[-1] == {'type': 'closed', 'code': 4403}
    # the contract refuses any other field (a planted `title`) and any other frame type
    assert live_frames.problems({**notes[0], 'title': 'Quarterly report'})
    assert live_frames.problems({'type': 'event', 'seq': 1})
    from services.live import channel
    assert tuple(channel.note_frame({**note(9), 'title': 'x', 'cost_usd': 3})) == ('type', 'seq', 'kind', 'ref', 'chat')


def test_the_registry_guard_holds_the_note_frame_to_its_contract():
    from services.registry import guard
    assert guard.g16_frames() == []


# ------------------------------------------------------------------ acceptance 3: fold and catch-up

def test_fold_keeps_one_frame_per_kind_and_ref_with_the_newest_number():
    from services.live import channel
    rows = [note(5), note(6, 'chats.chats', CHAT), note(7), note(8, 'work.items', None, None), note(9, 'work.items', None, None)]
    assert channel.fold(rows) == [
        {'type': 'note', 'seq': 6, 'kind': 'chats.chats', 'ref': CHAT, 'chat': CHAT},
        {'type': 'note', 'seq': 7, 'kind': 'work.items', 'ref': REF, 'chat': CHAT},
        {'type': 'note', 'seq': 9, 'kind': 'work.items', 'ref': None, 'chat': None}]


@pytest.mark.parametrize('after, kept, want', [
    (3, range(1, 11), 'replay'),            # the cursor's own note is kept: notes 4 to 10, folded
    (10, range(1, 11), 'nothing'),          # at the newest: nothing to send
    (2, range(5, 11), 'reset'),             # below the oldest kept (3 and 4 purged)
    (4, [1, 2, 3, 5, 6], 'reset'),          # the cursor's own note is no longer readable
    (50, range(1, 11), 'reset'),            # above the newest (another person's cursor, a stale one)
    (0, range(1, 6), 'replay'),             # a cursor of 0 with every number from 1 kept
    (0, range(3, 6), 'reset'),              # a cursor of 0 after a purge
    (None, range(1, 11), 'from now'),       # no cursor: from now
])
def test_catch_up(after, kept, want):
    store = FakeNotes([note(i, 'work.items', f'aaaaaaaa-aaaa-aaaa-aaaa-{i:012d}') for i in kept])
    out, _ = asyncio.run(run_line(store, after, window=0.3, keepalive=5))
    frames = frames_of(out)
    newest = max(kept)
    assert frames[0] == {'type': 'ready', 'after': newest}
    body = frames[1:-1]
    assert frames[-1]['type'] == 'again'
    if want == 'replay':
        assert [f['seq'] for f in body] == [i for i in kept if i > after] and all(f['type'] == 'note' for f in body)
    elif want == 'reset':
        assert body == [{'type': 'reset', 'after': newest}], body          # before any note, and nothing else
    else:
        assert body == []
    assert frames[-1] == {'type': 'again', 'seq': newest}


def test_a_long_replay_is_a_reset_not_a_partial_replay(monkeypatch):
    from services.live import channel
    monkeypatch.setattr(channel, 'REPLAY_PAGES', 2)
    store = FakeNotes([note(i, 'work.items', f'aaaaaaaa-aaaa-aaaa-aaaa-{i:012d}') for i in range(1, 400)])
    out, _ = asyncio.run(run_line(store, 1, window=0.3, keepalive=5))
    frames = frames_of(out)
    assert [f['type'] for f in frames] == ['ready', 'reset', 'again'] and frames[1]['after'] == 399


def test_a_flood_while_live_is_one_reset_to_the_newest(monkeypatch):
    from services.live import channel
    monkeypatch.setattr(channel, 'REPLAY_PAGES', 2)
    store = FakeNotes([note(1)])

    def flood(line):
        store.rows.extend(note(i, 'work.items', f'aaaaaaaa-aaaa-aaaa-aaaa-{i:012d}') for i in range(2, 500))
        line._told(499)
    out, line = asyncio.run(run_line(store, None, [(0.1, flood)], window=0.6, keepalive=5))
    frames = frames_of(out)
    assert [f['type'] for f in frames] == ['ready', 'reset', 'again'] and frames[1]['after'] == 499, frames
    assert line.cursor == 499 and frames[2]['seq'] == 499


# ------------------------------------------------------------------ acceptance 4: silence and the fixed keepalive

def test_keepalives_keep_their_fixed_times_while_the_line_is_woken():
    store = FakeNotes([note(1)])
    seq = {'n': 1}

    def busy(line):
        seq['n'] += 1
        store.rows.append(note(seq['n']))
        line._told(seq['n'])
    actions = [(0.05 + 0.11 * i, busy) for i in range(20)]
    out, _ = asyncio.run(run_line(store, None, actions, window=3.0, keepalive=0.5, fold_every=0.05))
    beats = [t for t, f in out if f['type'] == 'keepalive']
    assert len(beats) >= 4, out
    for i, t in enumerate(beats[:4], start=1):
        assert abs(t - 0.5 * i) < 0.12, (i, t, beats)                  # 0.5, 1.0, 1.5, 2.0: never moved by a wake
    assert sum(1 for _, f in out if f['type'] == 'note') >= 5


def test_a_line_that_is_not_woken_reads_nothing_and_sends_only_keepalives():
    store = FakeNotes([note(1)])
    out, line = asyncio.run(run_line(store, None, window=1.3, keepalive=0.4))
    assert [f['type'] for _, f in out] == ['ready', 'keepalive', 'keepalive', 'keepalive', 'again']
    assert line.reads == 1                                              # the ready read only
    assert [round(t, 1) for t, f in out if f['type'] == 'keepalive'] == [0.4, 0.8, 1.2]


def test_a_mark_at_the_cursor_or_already_told_wakes_nothing():
    from services.live import watch
    line = SimpleNamespace(cursor=5, woken_for=0, wakes=0, woken=SimpleNamespace(set=lambda: None))
    watch.Line._told(line, 5)
    assert line.wakes == 0
    watch.Line._told(line, 7)
    watch.Line._told(line, 7)
    assert line.wakes == 1 and line.woken_for == 7


# ------------------------------------------------------------------ the watcher

def test_one_read_a_tick_whatever_the_lines_and_only_the_persons_own_lines_wake(monkeypatch):
    from services.live import watch
    calls = []

    def read(keys):
        calls.append(list(keys))
        marks = [{'user_id': WS, 'person_id': ME, 'seq': 9}, {'user_id': WS, 'person_id': OTHER, 'seq': 0}]
        return [], {'events': [], 'cursor': None, 'alive': [], 'marks': marks}
    monkeypatch.setattr(watch, '_read', read)

    async def main():
        mine = [watch.open_line(who(ME)) for _ in range(5)]
        others = [watch.open_line(who(OTHER)) for _ in range(5)]
        strangers = [watch.open_line(who(f'4444444{i}-4444-4444-4444-444444444444', ws=OTHER)) for i in range(5)]
        await watch.tick()
        await asyncio.sleep(0.05)
        return mine, others, strangers
    mine, others, strangers = asyncio.run(main())
    assert len(calls) == 1 and len(calls[0]) == 7                     # 15 lines, 7 people, one read
    assert all(x.woken.is_set() for x in mine)
    assert not any(x.woken.is_set() for x in others + strangers)       # the same business, another person: nothing


def test_the_watcher_failing_is_named_and_wakes_nothing(monkeypatch):
    from services.live import watch

    def broken(keys):
        raise ConnectionError('planted read error')
    monkeypatch.setattr(watch, '_read', broken)

    async def main():
        line = watch.open_line(who(ME))
        await watch.tick()
        return line
    line = asyncio.run(main())
    assert not line.woken.is_set()
    assert watch._state['failing_since'] is not None
    watch._state['failing_since'] = None


# ------------------------------------------------------------------ acceptance 5 and 9

def test_a_revoked_line_ends_with_closed_and_sends_nothing_after_it():
    store = FakeNotes([note(1)])

    def add_then_revoke(line):
        store.rows.append(note(2))
        line._told(2)
        return line.revoke(4401, 'signed out')
    out, line = asyncio.run(run_line(store, None, [(0.2, add_then_revoke)], window=5, keepalive=5, fold_every=0.5))
    frames = frames_of(out)
    assert frames[-1] == {'type': 'closed', 'code': 4401}
    assert [f['type'] for f in frames] in (['ready', 'closed'], ['ready', 'note', 'closed'])
    from services.live import watch
    assert line not in watch.lines()                                    # closed lines leave the wake map


def test_the_ninth_line_of_one_person_on_one_process_is_refused():
    from services import auth
    from services.live import watch

    async def main():
        got = [watch.open_line(who(ME, ws=WS if i % 2 else OTHER)) for i in range(8)]
        with pytest.raises(watch.TooManyLines):
            watch.open_line(who(ME))
        watch.open_line(who(OTHER))                                     # another person still may
        assert all(id(x) in auth._OPEN_SOCKETS for x in got)            # every line is held by the access watch
        watch.close_line(got[0])
        watch.open_line(who(ME))                                        # a closed line frees its place
    asyncio.run(main())


def test_the_access_watch_closes_a_line_like_a_socket():
    from services import auth
    from services.live import watch

    async def main():
        line = watch.open_line(who(ME, session='s-1'))
        other = watch.open_line(who(OTHER, session='s-2'))
        assert await auth.close_sockets(ME, WS, 4403, 'removed') == 1
        assert line.revoked.is_set() and line.code == 4403 and not other.revoked.is_set()
        assert await auth.close_session_sockets(OTHER, sessions=['s-2']) == 1
        assert other.code == 4401
    asyncio.run(main())


# ------------------------------------------------------------------ one path and the person's own client

def test_the_sse_helpers_have_one_home():
    from services.brain import sse
    assert not (BACKEND / 'services' / 'chat_stream.py').exists()
    assert callable(sse.sse) and callable(sse.response)
    users = []
    for p in sorted(BACKEND.rglob('*.py')):
        rel = p.relative_to(BACKEND).as_posix()
        if rel.startswith('tests/'):
            continue
        text = p.read_text(encoding='utf-8')
        if re.search(r'chat_stream\.(sse|response|PADDING)\b|from services\.chat_stream import[^\n]*\b(sse|response)\b', text):
            users.append(rel)
        if re.search(r'\bsse\.response\(', text):
            assert 'from services.brain import sse' in text, rel
    assert users == [], users


def test_the_line_never_uses_the_service_key():
    text = (BACKEND / 'services' / 'live' / 'channel.py').read_text(encoding='utf-8')
    code = re.sub(r'"""[\s\S]*?"""', '', text)
    assert not re.search(r'\b(service_client|service_scope|bound_job|lookup_client|SUPABASE_SERVICE_ROLE_KEY)\b', code)
    assert 'get_supabase' not in code                                   # the route hands it the request's own client
