"""The item number's backfill (CONTRACT 18.107, design report section 7; check 4's plants K03 and K04).

A database built with every migration before 20261118121000, rows written there as the previous release writes them
(its own functions, triggers on), then 20261118121000 applied alone:

  chats with 0, 1, 3 and 500 items; in the 3-item chat the requests are asked 1, 2, 3 and their items made 3, 1, 2,
  with item ids chosen so that the id order differs from both. Asserted: every item numbered, the 3-item chat by the
  asking order (1, 2, 3; K03), no number twice, the next delegate in each chat takes the highest + 1 (501, 4, 2, 1; K04),
  the file applies in under 5 s at 500 items, and applying it again is refused by the migrator's record (no second
  backfill).
"""
from __future__ import annotations

import time
import uuid

import psycopg
import pytest

from db import migrate

BEFORE = '20261118120900'
NUMBERS = '20261118121000'


def quiet(*_):
    pass


def _person(c):
    pid = str(uuid.uuid4())
    c.execute("insert into auth.users (id, email) values (%s, %s)", (pid, f'{pid[:8]}@example.test'))
    return pid


def _chat(c, ws, author):
    cid = str(uuid.uuid4())
    c.execute('insert into public.kalmex_chat_sessions (id, user_id, author_id) values (%s, %s, %s)', (cid, ws, author))
    return cid


def _begin(c, ws, cid, msg):
    rid = str(uuid.uuid4())
    c.execute('select kalmex_private.kalmex_request_begin(%s, %s, %s, %s, null, null)', (ws, cid, rid, msg))
    return rid


def _delegate(c, ws, rid, wid):
    c.execute("select kalmex_private.kalmex_request_outcome(%s, %s, %s::jsonb)",
              (ws, rid, '{"outcome": "delegate", "ack": "On it.", "work": {"id": "%s", "title": "Work %s", '
                        '"brief": "b", "kind": "quick", "executor": "inline"}}' % (wid, wid[:4])))


def _end(c, rid):
    c.execute("update public.kalmex_work_items set state = 'failed', finished_at = now() where request_id = %s", (rid,))
    c.execute("update public.kalmex_requests set state = 'failed', finished_at = now() where id = %s", (rid,))


@pytest.mark.needs_source('supabase/migrations/20261023000300_workspace_function_guards.sql')
def test_backfill_numbers_by_the_asking_order_and_the_next_number_follows(new_db):
    _, dsn = new_db
    migrate.apply_release(dsn, shim=True, log=quiet, until=BEFORE)
    with psycopg.connect(dsn, autocommit=True) as c:
        ws = c.execute("insert into public.workspaces(name) values ('Backfill') returning id").fetchone()[0]
        author = _person(c)
        c.execute('update kalmex_private.chat_limits set unfinished_work = 1000')
        empty, one, three, big = (_chat(c, ws, author) for _ in range(4))
        # one item
        r = _begin(c, ws, one, 'one')
        _delegate(c, ws, r, str(uuid.uuid4()))
        # three: asked 1, 2, 3; made 3, 1, 2; ids ordered so that the id order is 2, 3, 1 (neither asked nor made)
        asked = [_begin(c, ws, three, f'ask {i}') for i in (1, 2, 3)]
        ids = sorted(str(uuid.uuid4()) for _ in range(3))
        wid = {asked[0]: ids[2], asked[1]: ids[0], asked[2]: ids[1]}
        for rid in (asked[2], asked[0], asked[1]):
            _delegate(c, ws, rid, wid[rid])
        # five hundred
        for i in range(500):
            rid = _begin(c, ws, big, f'big {i}')
            _delegate(c, ws, rid, str(uuid.uuid4()))
            _end(c, rid)
        for rid in asked:
            _end(c, rid)
        assert c.execute('select count(*) from public.kalmex_work_items').fetchone()[0] == 504
    t0 = time.monotonic()
    got = migrate.apply_release(dsn, shim=True, log=quiet, until=NUMBERS)
    took = time.monotonic() - t0
    assert took < 5, f'the file took {took:.2f} s at 500 items'
    with psycopg.connect(dsn, autocommit=True) as c:
        assert c.execute('select count(*) from public.kalmex_work_items where item_number is null').fetchone()[0] == 0
        assert c.execute('select count(*) - count(distinct (conversation_id, item_number)) '
                         'from public.kalmex_work_items').fetchone()[0] == 0
        by_three = dict(c.execute('select id::text, item_number from public.kalmex_work_items where conversation_id = %s',
                                  (three,)).fetchall())
        assert [by_three[wid[r]] for r in asked] == [1, 2, 3], 'the asking order (K03)'
        assert c.execute('select max(item_number) from public.kalmex_work_items where conversation_id = %s',
                         (big,)).fetchone()[0] == 500
        assert c.execute('select count(*) from kalmex_private.work_item_numbers').fetchone()[0] == 504
        # the next delegate of each chat: highest + 1 (K04)
        for cid, want in ((big, 501), (three, 4), (one, 2), (empty, 1)):
            rid = _begin(c, ws, cid, f'next in {want}')
            new = str(uuid.uuid4())
            _delegate(c, ws, rid, new)
            n = c.execute('select item_number from public.kalmex_work_items where id = %s', (new,)).fetchone()[0]
            assert n == want, (cid, n, want)
        applied = c.execute('select count(*) from supabase_migrations.schema_migrations where version = %s', (NUMBERS,)).fetchone()
    assert applied[0] == 1
    again = migrate.apply_release(dsn, shim=True, log=quiet, until=NUMBERS)
    with psycopg.connect(dsn, autocommit=True) as c:
        assert c.execute('select count(*) from kalmex_private.work_item_numbers').fetchone()[0] == 508, \
            'applied once: the migrator does not run the file again'
    assert got is not None and again is not None
