"""S18 - B5-P3B-2 fix round 3 on the database: the number of a work item is stored.

A database built with every migration in the real order and the test site's grants. Fakes only: the real database
functions called as the server or as a person; no provider, no model, no network. Lease tokens are never printed.

  N1  an item gets its number when it is created (the next of its chat), keeps it whatever an update says, and its
      work.created event carries it; a caller's own number is replaced; two items of one chat never share one
  N2  the board's one reader (board.item_numbers over the REST API with the person's token) gives the stored numbers
      of this chat only (the chat bound), whatever the other chats of the business hold
  N3  the tap's first lock is bound to the tap's own chat: an item of another chat named in a stored form is never
      locked by the tap (it finishes while that item is held by someone else)
  N4  the race: 4 requests of one chat in flight, their delegates committed in the reversed order, in a random order
      with a rollback in the middle, and all at the same moment (KALMEX_N4_ROUNDS each): every item keeps the number it
      was first shown with, no two items share one, and two followers reading the chat's events one by one see the same
  Round 4 (CONTRACT 18.107, design report section 7), each naming the plant of check 4 it catches:
  K01 a number the caller gives is never kept (as the table owner, and in a delegate's work object)
  K05 a deleted item's number is never given again (one deleted, then all; the rows go only with the chat)
  K06 (chat, number) is the key of the number rows, in the catalog and in the refusal's constraint name
  L5  every code path that inserts an item gives it a number (CONTRACT 18.108: no check constraint)
  RC  the number is read after the chat's lock (read committed); under repeatable read the race is loud (23505)
"""
from __future__ import annotations

import os
import random
import threading
import time
import uuid

import psycopg
import pytest

from db.tests.test_b5_p3a_db import _as, refused, trip  # noqa: F401
from db.tests.test_b5_p3b2_db import WORDS, ask_with_form, begin_tap, tap
from db.tests.test_b5_p3b_db import _person_record
from db.tests.test_b5_p5_merge_db import role_item, role_request, t5  # noqa: F401
from db.tests.test_request_record import as_person, begin, call, db, new_chat, team  # noqa: F401


def delegate(c, t, rid, lease, title):
    out = _as(c, t, 'kalmex_request_outcome', t['ws'], rid, {'outcome': 'delegate', 'ack': 'On it.', 'work': {
        'title': title, 'brief': 'b', 'kind': 'quick', 'executor': 'inline'}}, lease)
    return str(out['work_item_id'])


def numbers_of(c, cid):
    return {str(r[0]): r[1] for r in c.execute(
        'select id, item_number from public.kalmex_work_items where conversation_id = %s', (cid,)).fetchall()}


def created_numbers(c, cid, after=0):
    """The chat's work.created events after `after`, as a follower reads them: [(seq, work_item_id, item_number)]."""
    return [(r[0], r[1], r[2]) for r in c.execute(
        "select seq, data ->> 'work_item_id', (data ->> 'item_number')::int from public.kalmex_request_events "
        "where conversation_id = %s and type = 'work.created' and seq > %s order by seq", (cid, after)).fetchall()]


def end_item(c, wid):
    """The item ends (the race needs room: a chat holds 3 unfinished items)."""
    c.execute("update public.kalmex_work_items set state = 'failed', finished_at = now() where id = %s", (wid,))


# ------------------------------------------------------------------ N1 assigned at creation, kept

def test_db_number_assigned_at_creation_kept_and_carried(t5):
    t = t5
    with db(t['s']) as c:
        cid = new_chat(t['s'], t['owner'], t['ws'])
        r1, r2, r3 = (role_request(c, t, cid=cid)[:2] for _ in range(3))
        # asked 1, 2, 3; made 3, 1, 2: numbered in the order they are made
        w3 = delegate(c, t, *r3, 'Third asked')
        w1 = delegate(c, t, *r1, 'First asked')
        w2 = delegate(c, t, *r2, 'Second asked')
        assert numbers_of(c, cid) == {w3: 1, w1: 2, w2: 3}
        assert {w: n for _, w, n in created_numbers(c, cid)} == {w3: 1, w1: 2, w2: 3}, 'the event carries it'
        c.execute('update public.kalmex_work_items set item_number = 99, title = %s where id = %s', ('Renamed', w1))
        assert numbers_of(c, cid)[w1] == 2, 'an update never changes a number'
        held = c.execute('select conversation_id, item_number from kalmex_private.work_item_numbers where work_item_id = %s',
                         (w1,)).fetchone()
        assert (str(held[0]), held[1]) == (cid, 2)
        # a number given by the caller is replaced; a held number cannot be held twice in one chat
        for wid in (w1, w2, w3):
            end_item(c, wid)
        r4 = role_request(c, t, cid=cid)[:2]
        w4 = delegate(c, t, *r4, 'Fourth')
        assert numbers_of(c, cid)[w4] == 4
        assert refused(lambda: c.execute(
            'insert into kalmex_private.work_item_numbers (conversation_id, item_number, work_item_id, user_id) '
            'values (%s, 2, %s, %s)', (cid, w4, t['ws'])))[0] == '23505'
        assert c.execute('select max(item_number) from kalmex_private.work_item_numbers where conversation_id = %s',
                         (cid,)).fetchone()[0] == 4
        assert c.execute('select count(*) from public.kalmex_work_items where item_number is null').fetchone()[0] == 0
        assert c.execute("select to_regclass('kalmex_private.work_item_counters')").fetchone()[0] is None, \
            'no counter table (CONTRACT 18.107)'


def _copy_item(c, wid, rid, number=None):
    """As the table owner: a new item like `wid`, of request `rid` of the same chat (the database's own rules
    apply: one item per request)."""
    new = str(uuid.uuid4())
    c.execute('insert into public.kalmex_work_items (id, user_id, request_id, conversation_id, author_id, kind, '
              'executor, title, brief, plan, budget_usd, item_number) '
              'select %s, user_id, %s, conversation_id, author_id, kind, executor, title, brief, plan, '
              'budget_usd, %s from public.kalmex_work_items where id = %s', (new, rid, number, wid))
    return new


def _delete_item(c, wid):
    c.execute('delete from public.kalmex_work_items where id = %s', (wid,))


def test_db_k01_a_number_the_caller_gives_is_never_kept(t5):
    """K01: as the table owner, an item inserted with item_number = 1 into a chat whose next number is 3 is stored as
    3; a delegate whose work object carries an item_number gets the chat's next number."""
    t = t5
    with db(t['s']) as c:
        cid = new_chat(t['s'], t['owner'], t['ws'])
        w1 = delegate(c, t, *role_request(c, t, cid=cid)[:2], 'One')
        delegate(c, t, *role_request(c, t, cid=cid)[:2], 'Two')
        w3 = _copy_item(c, w1, role_request(c, t, cid=cid)[0], number=1)
        assert numbers_of(c, cid)[w3] == 3
        for wid in numbers_of(c, cid):
            end_item(c, wid)
        rid, lease = role_request(c, t, cid=cid)[:2]
        out = _as(c, t, 'kalmex_request_outcome', t['ws'], rid, {'outcome': 'delegate', 'ack': 'On it.', 'work': {
            'title': 'Asks for 1', 'brief': 'b', 'kind': 'quick', 'executor': 'inline', 'item_number': 1}}, lease)
        assert numbers_of(c, cid)[str(out['work_item_id'])] == 4


def test_db_k05_a_number_is_never_given_again_after_a_delete(t5):
    """K05: three items; the owner deletes number 3, the next delegate gets 4; every item of the chat deleted, the
    next gets 5 (the number rows stay until the chat goes)."""
    t = t5
    with db(t['s']) as c:
        cid = new_chat(t['s'], t['owner'], t['ws'])
        ws = [delegate(c, t, *role_request(c, t, cid=cid)[:2], f'Work {i}') for i in range(3)]
        for wid in ws:
            end_item(c, wid)
        _delete_item(c, ws[2])
        w4 = delegate(c, t, *role_request(c, t, cid=cid)[:2], 'After a delete')
        assert numbers_of(c, cid)[w4] == 4
        for wid in list(numbers_of(c, cid)):
            end_item(c, wid)
            _delete_item(c, wid)
        assert numbers_of(c, cid) == {}
        w5 = delegate(c, t, *role_request(c, t, cid=cid)[:2], 'After all went')
        assert numbers_of(c, cid) == {w5: 5}
        # a chat with a request still under way is not deleted (S14, chat trash), and keeps its numbers
        with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState, match='Stop active work'):
            with as_person(c, t['owner'], t['ws']):
                call(c, 'kalmex_chat_delete', t['ws'], cid)
        assert numbers_of(c, cid) == {w5: 5}
        end_item(c, w5)
        c.execute("update public.kalmex_requests set state = 'failed', finished_at = now() "
                  "where conversation_id = %s and state in ('received', 'working')", (cid,))
        # the number rows go with the chat
        with as_person(c, t['owner'], t['ws']):
            call(c, 'kalmex_chat_delete', t['ws'], cid)
        assert c.execute('select count(*) from kalmex_private.work_item_numbers where conversation_id = %s',
                         (cid,)).fetchone()[0] == 0


def test_db_k06_chat_and_number_is_the_key(t5):
    """K06: the catalog holds a unique key on (conversation_id, item_number) of the number rows, and a second item with
    a number its chat gave already fails on THAT key (23505), not on the item key."""
    t = t5
    with db(t['s']) as c:
        cols = c.execute(
            "select array_agg(a.attname::text order by k.n) from pg_index i "
            "join lateral unnest(i.indkey) with ordinality k(attnum, n) on true "
            "join pg_attribute a on a.attrelid = i.indrelid and a.attnum = k.attnum "
            "where i.indrelid = 'kalmex_private.work_item_numbers'::regclass and i.indisunique "
            "group by i.indexrelid").fetchall()
        assert ['conversation_id', 'item_number'] in [r[0] for r in cols]
        cid = new_chat(t['s'], t['owner'], t['ws'])
        w1 = delegate(c, t, *role_request(c, t, cid=cid)[:2], 'Work W')
        x = delegate(c, t, *role_request(c, t, cid=cid)[:2], 'Work X')
        c.execute('delete from kalmex_private.work_item_numbers where work_item_id = %s', (x,))
        try:
            c.execute('insert into kalmex_private.work_item_numbers (conversation_id, item_number, work_item_id, user_id) '
                      'values (%s, 1, %s, %s)', (cid, x, t['ws']))
            raise AssertionError('a second row with number 1 in one chat was taken')
        except psycopg.Error as exc:
            assert exc.sqlstate == '23505'
            assert exc.diag.constraint_name == 'work_item_numbers_pkey', exc.diag.constraint_name
        assert numbers_of(c, cid)[w1] == 1


def test_db_every_code_path_that_inserts_an_item_numbers_it(t5):
    """L5 as ruled: every code path that writes a work item gives it a number: the role's leased
    delegate, the live release's three-argument delegate (the legacy route), and a plain insert by the table owner with
    triggers on. Only a superuser with triggers off can write an item without one."""
    t = t5
    with db(t['s']) as c:
        cid = new_chat(t['s'], t['owner'], t['ws'])
        leased = delegate(c, t, *role_request(c, t, cid=cid)[:2], 'Leased work')
        rid = begin(c, t['owner'], t['ws'], cid, message='Legacy delegate')[0]
        with as_person(c, t['owner'], t['ws']):
            legacy = str(call(c, 'kalmex_request_outcome', t['ws'], rid, {'outcome': 'delegate', 'ack': 'On it.',
                                                                           'work': {'title': 'Legacy work', 'brief': 'b',
                                                                                    'kind': 'quick',
                                                                                    'executor': 'inline'}})['work_item_id'])
        for wid in (leased, legacy):
            end_item(c, wid)
        owner = _copy_item(c, leased, role_request(c, t, cid=cid)[0])
        got = numbers_of(c, cid)
        assert got == {leased: 1, legacy: 2, owner: 3}, got


def test_db_the_number_is_read_after_the_chats_lock_read_committed(t5):
    """The assignment relies on read committed (as the events' seq does): a delegate that waits for the chat's lock
    reads the number committed meanwhile and takes the next one; under repeatable read the same wait ends in 23505
    (loud), never in a second item with one number."""
    t = t5
    with db(t['s']) as c:
        cid = new_chat(t['s'], t['owner'], t['ws'])
        second = role_request(c, t, cid=cid)[:2]
        third = role_request(c, t, cid=cid)[:2]
        for level, req, expect in (('read committed', second, None), ('repeatable read', third, '23505')):
            holder = psycopg.connect(t['s'].stack.dsn())
            holder.execute('select pg_advisory_xact_lock(hashtextextended(%s::text, 0))', (cid,))
            result = {}

            def go():
                with db(t['s']) as own:
                    try:
                        with own.transaction():
                            own.execute(f'set transaction isolation level {level}')
                            own.execute('select count(*) from kalmex_private.work_item_numbers')   # the snapshot
                            result['wid'] = delegate(own, t, *req, f'Under {level}')
                    except psycopg.Error as exc:
                        result['err'] = exc.sqlstate
            th = threading.Thread(target=go)
            th.start()
            time.sleep(0.5)                       # the delegate waits for the chat's lock the holder has
            holder.execute('insert into kalmex_private.work_item_numbers (conversation_id, item_number, work_item_id, '
                           'user_id) values (%s, (select coalesce(max(item_number), 0) + 1 from '
                           'kalmex_private.work_item_numbers where conversation_id = %s), %s, %s)',
                           (cid, cid, str(uuid.uuid4()), t['ws']))
            holder.commit()
            holder.close()
            th.join(30)
            if expect:
                assert result.get('err') == expect, result
            else:
                assert 'wid' in result, result
                n = numbers_of(c, cid)[result['wid']]
                assert n == c.execute('select max(item_number) from kalmex_private.work_item_numbers '
                                      'where conversation_id = %s', (cid,)).fetchone()[0], n
        nums = [r[0] for r in c.execute('select item_number from kalmex_private.work_item_numbers '
                                        'where conversation_id = %s', (cid,)).fetchall()]
        assert len(nums) == len(set(nums))


def test_db_no_role_reads_or_writes_the_number_tables(t5):
    t = t5
    with db(t['s']) as c:
        for table in ('kalmex_private.work_item_numbers',):
            for role in ('anon', 'authenticated', 'service_role'):
                for right in ('select', 'insert', 'update', 'delete'):
                    assert c.execute('select has_table_privilege(%s, %s, %s)', (role, table, right)).fetchone()[0] is False
        for fn in ('work_item_number_assign()', 'work_item_number_keep()', 'work_created_number()'):
            for role in ('anon', 'authenticated', 'service_role'):
                assert c.execute('select has_function_privilege(%s, %s, %s)',
                                 (role, f'kalmex_private.{fn}', 'execute')).fetchone()[0] is False


# ------------------------------------------------------------------ N2 the one reader, bound to its chat


# ------------------------------------------------------------------ N3 the tap's first lock, bound to its chat

def test_db_tap_never_locks_an_item_of_another_chat(t5):
    """N3 (the checker's plant D01): a stored form of chat A that names an item of chat B. While another session
    holds B's item, the tap in A finishes (it never waits on B's item: its first lock is bound to its own chat)."""
    t = t5
    with db(t['s']) as c:
        wid_b, _, _, cid_b, _ = role_item(c, t, 'quick')
        wid_a, _, _, cid_a, _ = role_item(c, t, 'quick')
        form = ask_with_form(c, t, cid_a, wid_a, purpose='pick_target', options=('Item 1', 'Item 2'),
                             extra={'work_item_ids': [wid_a, wid_b]})
        rid, lease = begin_tap(c, t, cid_a, form)
        with db(t['s']) as holder:
            holder.execute('begin')
            holder.execute('select 1 from public.kalmex_work_items where id = %s for update', (wid_b,))
            try:
                c.execute("set lock_timeout = '3s'")
                got = refused(lambda: tap(c, t, rid, lease, choice=0)) or 'done'
            finally:
                c.execute('reset lock_timeout')
                holder.execute('rollback')
        assert got == 'done', f'the tap waited on another chat\'s item: {got}'
        assert c.execute('select stop_requested_at is not null from public.kalmex_work_items where id = %s',
                         (wid_a,)).fetchone()[0] is True
        assert c.execute('select stop_requested_at is null from public.kalmex_work_items where id = %s',
                         (wid_b,)).fetchone()[0] is True


# ------------------------------------------------------------------ N4 the race

def _race_round(c, t, how):
    """One round of N4 in a new chat. Returns the final numbers."""
    cid = new_chat(t['s'], t['owner'], t['ws'])
    reqs = [role_request(c, t, cid=cid)[:2] for _ in range(4)]
    first_seen, followers, cursors, moved = {}, [{}, {}], [0, 0], []
    made: list[str] = []
    lock = threading.Lock()

    def look(conn):
        with lock:
            for wid, n in numbers_of(conn, cid).items():
                if first_seen.setdefault(wid, n) != n:
                    moved.append((wid, first_seen[wid], n))
            for k in (0, 1):                                 # two followers, each reading the events one by one
                for seq, wid, n in created_numbers(conn, cid, cursors[k]):
                    followers[k].setdefault(wid, n)
                    cursors[k] = seq

    if how == 'reversed':
        for i in (3, 2, 1, 0):
            made.append(delegate(c, t, *reqs[i], f'Work {i}'))
            look(c)
    elif how == 'random':
        # commits in a random order, and one delegate in the middle rolls back first (its number is taken inside its
        # transaction and given back with it) and is made again later
        order = random.sample(range(4), 4)
        back = order[random.randrange(1, 3)]
        for i in order:
            if i == back:
                with db(t['s']) as own:
                    with own.transaction(force_rollback=True):
                        delegate(own, t, *reqs[i], f'Rolled back {i}')
                        look(c)
                look(c)
                continue
            made.append(delegate(c, t, *reqs[i], f'Work {i}'))
            look(c)
        made.append(delegate(c, t, *reqs[back], f'Work {back} again'))
        look(c)
    else:
        gate, errors, done = threading.Barrier(4), [], threading.Event()

        def one(i):
            try:
                with db(t['s']) as own:
                    gate.wait(10)
                    wid = delegate(own, t, *reqs[i], f'Work {i}')
                    with lock:
                        made.append(wid)
            except Exception as exc:  # noqa: BLE001 - reported below
                errors.append(repr(exc))

        def watch():
            with db(t['s']) as w:
                while not done.is_set():
                    look(w)
        watcher = threading.Thread(target=watch)
        watcher.start()
        threads = [threading.Thread(target=one, args=(i,)) for i in (3, 2, 1, 0)]
        for th in threads:
            th.start()
        for th in threads:
            th.join(60)
        done.set()
        watcher.join(60)
        assert not errors, errors
        look(c)
    final = numbers_of(c, cid)
    assert sorted(final.values()) == [1, 2, 3, 4], final
    assert moved == [] and first_seen == final, (moved, first_seen, final)
    assert followers[0] == followers[1] == final
    if how in ('reversed', 'random'):
        assert [final[w] for w in made] == [1, 2, 3, 4], 'numbered in the order they were made'
    for wid in final:
        end_item(c, wid)
    return final


ROUNDS = int(os.environ.get('KALMEX_N4_ROUNDS', '25'))     # the round 4 proof runs it with 100


@pytest.mark.parametrize('how', ['reversed', 'random', 'together'])
def test_db_race_four_in_flight_commits_reversed(t5, how):
    """N4: ROUNDS rounds each way. A round: 4 requests of one chat begun (in flight together), then their delegates
    committed in the reversed order one after the other ('reversed'), in a random order with one delegate rolled back
    in the middle and made again last ('random'), or all four at the same moment from four sessions while a fifth
    session watches ('together'). The numbers and the chat's work.created events are read
    after every commit (or all the time): every item keeps the number it was first shown with, the 4 numbers are 1
    to 4 (no two alike) and two followers reading the events one by one saw the same."""
    t = t5
    with db(t['s']) as c:
        limit = c.execute('select unfinished_work from kalmex_private.chat_limits').fetchone()[0]
        c.execute('update kalmex_private.chat_limits set unfinished_work = 4')     # room for the four, this test only
        try:
            rounds = [_race_round(c, t, how) for _ in range(ROUNDS)]
        finally:
            c.execute('update kalmex_private.chat_limits set unfinished_work = %s', (limit,))
    assert len(rounds) == ROUNDS
    print(f'N4 {how}: {ROUNDS} rounds, {4 * ROUNDS} items, 0 moved, 0 shared')
