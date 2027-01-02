"""The order of the notes on the finished database.

    case 4   order: two chats of one business write 200 events each from two connections at once; for every person
             the numbers are 1..n with no gap, and a reader polling during the run never sees n+1 before n

The load: owner A, admin C and member M; chat X is A's private chat, chat Y is A's chat shared with the business. Each
of two connections appends events of a card to its own chat (one call, one transaction, as the server calls it), timed
from the call to its commit: `action.opened` through public.kalmex_mind_action_event.
"""
from __future__ import annotations

import json
import threading
import time
import uuid

import psycopg
import pytest

from db import migrate

LOAD = 200
WARM = 20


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


def _card(c, ws, chat) -> str:
    return str(c.execute(
        "insert into public.kalmex_chat_approvals (user_id, conversation_id, author_id, kind, title, status, expires_at, payload) "
        "select user_id, id, author_id, 'mind.act', 'Save task', 'pending', now() + interval '1 day', '{}' "
        'from public.kalmex_chat_directory where id = %s and user_id = %s returning id', (chat, ws)).fetchone()[0])


def _event(c, ws, chat, card):
    """One event of this card."""
    c.execute('select public.kalmex_mind_action_event(%s, %s, %s, %s, %s)',
              (ws, card, 'action.opened', json.dumps({'action_id': card}), str(uuid.uuid4())))


def _contiguous(c, ws) -> tuple[bool, dict]:
    got = {str(p): list(seqs) for p, seqs in c.execute(
        'select person_id, array_agg(seq order by seq) from public.kalmex_live_notes where user_id = %s group by 1',
        (ws,)).fetchall()}
    return all(s == list(range(1, len(s) + 1)) for s in got.values()), got


def run_load(dsn: str, b: dict, n: int, read: bool, write=_event) -> dict:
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
                card = _card(c, b['ws'], chat) if write is _event else None
                for _ in range(WARM):
                    write(c, b['ws'], chat, card)
                barrier.wait(120)
                mine = []
                for _ in range(n):
                    t0 = time.perf_counter()
                    write(c, b['ws'], chat, card)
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
def today(cluster):
    name = 'kalmex_live_' + uuid.uuid4().hex[:10]
    cluster.create_db(name)
    dsn = cluster.dsn(name)
    try:
        migrate.apply_release(dsn, shim=True, log=lambda *_: None)
        with psycopg.connect(dsn, autocommit=True) as c:
            b = _business(c)
        after = run_load(dsn, b, LOAD, read=True)
        with psycopg.connect(dsn, autocommit=True) as c:
            ok, final = _contiguous(c, b['ws'])
        yield {'b': b, 'after': after, 'contiguous': ok, 'final': {p: len(s) for p, s in final.items()}}
    finally:
        cluster.drop_db(name)


PER_CHAT = LOAD + WARM                   # events of each chat in a run


def _in_order(got):
    after = got['after']
    assert after['errors'] == [] and after['calls'] == 2 * LOAD, after['errors'][:3]
    assert after['gaps_seen'] == [] and after['polls'] >= 10, (after['gaps_seen'], after['polls'])
    assert got['contiguous']


def test_case4_every_persons_numbers_are_gapless_and_in_commit_order(today):
    _in_order(today)
    # the finished database writes further notes beside them: gapless is what counts
    assert min(today['final'].values()) >= PER_CHAT, today['final']
