"""S123 - LIVE-L1 (S18 - LIVE-CHANNEL-DESIGN, slice L1), cases 4 and 7: the order of the notes and what their lock
costs, on a database built in the real order: every migration up to the one before the notes, a run, then the notes'
migration, the same run again.

    case 4   order: two chats of one business write 200 events each from two connections at once; for every person
             the numbers are 1..n with no gap, and a reader polling during the run never sees n+1 before n
    case 7   locks: db/tools/lock_order.py passes; every note trigger is deferred; under case 4's load the p95 time of
             kalmex_request_event is within 5 ms of the same run before the migration (both numbers in
             docs/evidence/live/l1-locks.json when KALMEX_WRITE_EVIDENCE=1)

The load: owner A, admin C and member M; chat X is A's private chat, chat Y is A's chat shared with the business. Each
of two connections appends `approval.opened` events to its own chat through public.kalmex_request_event (one call, one
transaction, as the server calls it), timed from the call to its commit. Each event writes actions.waiting and
work.items notes: X's for A (and a blind work.items note for C), Y's for all three.
"""
from __future__ import annotations

import json
import os
import platform
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import psycopg
import pytest

from db import migrate

ROOT = Path(__file__).resolve().parents[2]
BEFORE = '20261124120100'          # the newest migration before the notes (registry slice 1's guards)
AFTER = '20261124130000'           # the notes' own migration (later migrations are not part of this measure)
NOTES = 'supabase/migrations/20261124130000_live_notes.sql'      # not in every copy of the source: then only case 4, finished database
LOAD = 200
WARM = 20
LIMIT_MS = 5.0
EVIDENCE = ROOT / 'docs' / 'evidence' / 'live' / 'l1-locks.json'


def _business(c) -> dict:
    a, adm, m = (str(uuid.uuid4()) for _ in range(3))
    ws, x, y = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    for p in (a, adm, m):
        c.execute('insert into auth.users (id, email) values (%s, %s)', (p, f'live-{p[:8]}@example.com'))
    c.execute("insert into public.workspaces (id, name, created_by) values (%s, 'Live order', %s)", (ws, a))
    for p, role in ((a, 'owner'), (adm, 'admin'), (m, 'member')):
        c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)', (ws, p, role))
    for chat in (x, y):
        c.execute('insert into public.kalmex_chat_sessions (id, user_id, author_id) values (%s, %s, %s)', (chat, ws, a))
    assert c.execute('select count(*) from public.kalmex_chat_directory where id in (%s, %s) and author_id = %s',
                     (x, y, a)).fetchone()[0] == 2
    c.execute('update public.kalmex_chat_directory set shared_at = now(), shared_by = %s where id = %s', (a, y))
    return {'ws': ws, 'owner': a, 'admin': adm, 'member': m, 'x': x, 'y': y}


def _event(c, ws, chat):
    c.execute('select public.kalmex_request_event(%s, %s, null, %s, %s)',
              (ws, chat, 'approval.opened', json.dumps({'approval_id': str(uuid.uuid4()), 'state': 'pending'})))


def _contiguous(c, ws) -> tuple[bool, dict]:
    got = {str(p): list(seqs) for p, seqs in c.execute(
        'select person_id, array_agg(seq order by seq) from public.kalmex_live_notes where user_id = %s group by 1',
        (ws,)).fetchall()}
    return all(s == list(range(1, len(s) + 1)) for s in got.values()), got


def run_load(dsn: str, b: dict, n: int, read: bool) -> dict:
    """Two connections, n events each into chats X and Y at once (after WARM untimed ones each); a reader polls the
    notes while they write when `read`."""
    times: list[float] = []
    errors: list[str] = []
    seen_gaps: list[dict] = []
    polls = [0]
    barrier = threading.Barrier(3 if read else 2)
    done = threading.Event()
    lock = threading.Lock()

    def writer(chat):
        try:
            with psycopg.connect(dsn, autocommit=True) as c:
                for _ in range(WARM):
                    _event(c, b['ws'], chat)
                barrier.wait(120)
                mine = []
                for _ in range(n):
                    t0 = time.perf_counter()
                    _event(c, b['ws'], chat)
                    mine.append((time.perf_counter() - t0) * 1000)
                with lock:
                    times.extend(mine)
        except Exception as exc:  # noqa: BLE001 - every failure is a finding of the case
            errors.append(f'{type(exc).__name__}: {exc}'[:300])

    def reader():
        try:
            with psycopg.connect(dsn, autocommit=True) as c:
                barrier.wait(120)
                while not done.is_set():
                    ok, got = _contiguous(c, b['ws'])
                    polls[0] += 1
                    if not ok and len(seen_gaps) < 3:
                        seen_gaps.append({p: s[-5:] for p, s in got.items()})
        except Exception as exc:  # noqa: BLE001
            errors.append(f'reader {type(exc).__name__}: {exc}'[:300])

    threads = [threading.Thread(target=writer, args=(b['x'],)), threading.Thread(target=writer, args=(b['y'],))]
    rt = threading.Thread(target=reader) if read else None
    started = time.perf_counter()
    for t in threads + ([rt] if rt else []):
        t.start()
    for t in threads:
        t.join(900)
    done.set()
    if rt:
        rt.join(60)
    seconds = time.perf_counter() - started
    times.sort()
    return {'calls': len(times), 'errors': errors, 'gaps_seen': seen_gaps, 'polls': polls[0], 'seconds': round(seconds, 2),
            'p50_ms': round(times[len(times) // 2], 3) if times else None,
            'p95_ms': round(times[max(0, int(len(times) * 0.95) - 1)], 3) if times else None,
            'max_ms': round(times[-1], 3) if times else None}


@pytest.fixture(scope='module')
def runs(cluster):
    name = 'kalmex_live_' + uuid.uuid4().hex[:10]
    cluster.create_db(name)
    dsn = cluster.dsn(name)
    try:
        step = (ROOT / NOTES).is_file()
        migrate.apply_release(dsn, shim=True, until=BEFORE if step else None, log=lambda *_: None)
        with psycopg.connect(dsn, autocommit=True) as c:
            assert (c.execute("select to_regclass('public.kalmex_live_notes')").fetchone()[0] is None) is step
            b = _business(c)
        before = run_load(dsn, b, LOAD, read=False) if step else None
        applied = migrate.apply_release(dsn, until=AFTER, log=lambda *_: None).applied if step else None
        after = run_load(dsn, b, LOAD, read=True)
        with psycopg.connect(dsn, autocommit=True) as c:
            ok, final = _contiguous(c, b['ws'])
            deferred = c.execute(
                "select c.relname, t.tgdeferrable, t.tginitdeferred from pg_trigger t join pg_class c on c.oid = t.tgrelid "
                "where t.tgname = 'kalmex_live_note' and not t.tgisinternal order by 1").fetchall()
        yield {'b': b, 'before': before, 'after': after, 'applied': applied, 'contiguous': ok,
               'final': {p: len(s) for p, s in final.items()}, 'deferred': deferred}
    finally:
        cluster.drop_db(name)


def test_case4_every_persons_numbers_are_gapless_and_in_commit_order(runs):
    after, b = runs['after'], runs['b']
    if runs['applied'] is not None:
        assert runs['applied'] and all('live_notes' in f for f in runs['applied']), runs['applied']
    assert after['errors'] == [] and after['calls'] == 2 * LOAD, after['errors'][:3]
    assert after['gaps_seen'] == [] and after['polls'] >= 10, (after['gaps_seen'], after['polls'])
    assert runs['contiguous']
    per_chat = LOAD + WARM               # events of each chat in the run
    if runs['applied'] is None:          # the finished database writes further notes beside them: gapless is what counts
        assert min(runs['final'].values()) >= 2 * per_chat, runs['final']
        return
    assert runs['final'] == {b['owner']: 4 * per_chat, b['admin']: 3 * per_chat, b['member']: 2 * per_chat}


@pytest.mark.needs_source(NOTES)
def test_case7_the_note_lock_is_last_deferred_and_costs_within_5_ms(runs):
    from db.tools import lock_order
    problems, _ = lock_order.check()
    assert problems == [], problems[:5]
    assert [r[0] for r in runs['deferred']] == ['kalmex_agent_settings', 'kalmex_chat_directory',
                                                 'kalmex_request_events', 'workspace_members']
    assert all(r[1] and r[2] for r in runs['deferred']), runs['deferred']
    before, after = runs['before'], runs['after']
    assert before['errors'] == [] and before['calls'] == 2 * LOAD, before['errors'][:3]
    diff = round(after['p95_ms'] - before['p95_ms'], 3)
    if os.getenv('KALMEX_WRITE_EVIDENCE') == '1':
        EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
        EVIDENCE.write_text(json.dumps({
            'what': 'S123 - LIVE-L1 case 7 (rule 11): the p95 time of public.kalmex_request_event, from the call to its '
                    'commit, under case 4\'s load (two connections, 200 approval.opened events each into two chats of one '
                    'business at once, after 20 untimed each), on one database built in the real order: every migration '
                    f'up to {BEFORE} (before), then 20261124130000_live_notes.sql (after)',
            'test': 'db/tests/test_live_notes_order.py::test_case7_the_note_lock_is_last_deferred_and_costs_within_5_ms',
            'before': {k: before[k] for k in ('calls', 'p50_ms', 'p95_ms', 'max_ms', 'seconds')},
            'after': {k: after[k] for k in ('calls', 'p50_ms', 'p95_ms', 'max_ms', 'seconds', 'polls')},
            'p95_difference_ms': diff, 'limit_ms': LIMIT_MS, 'within_limit': diff <= LIMIT_MS,
            'machine': f'{platform.system()} {platform.release()}, {os.cpu_count()} logical CPUs, local PostgreSQL '
                       '16 test cluster (fsync off), other build sessions running',
            'measured_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
        }, indent=1) + '\n', encoding='utf-8', newline='\n')
    assert diff <= LIMIT_MS, (before, after)
