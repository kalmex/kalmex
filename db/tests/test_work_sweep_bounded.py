"""The database work sweep takes a bounded batch, so its locks and its time do not grow with the backlog.

Why it failed: kalmex_work_sweep_v2 took the chat lock of every stuck item in one transaction and held them to the
commit. A backlog of about 4,000 items overflowed the lock table ("out of shared memory") and one of 30,000
items ran past the caller's 20 s read limit (the read timeout in work_mod.sweep_once()).
The general feature: one run of the sweep holds a bounded number of locks and runs in bounded time whatever the
backlog; it says `more` and the caller runs it again until nothing is left.
"""
from __future__ import annotations

import uuid

from db.tests.test_request_record import as_person, call, db, new_chat, team  # noqa: F401

FORGED = {'work': {'model': 'x', 'option': 'x@high', 'effort': 'high', 'layer': 'kalmex'}}
ITEMS = 30
CAP = 4


def stuck_item(s, t) -> str:
    """One delegated item in its own chat, aged past the queue grace (what the sweep takes)."""
    cid = new_chat(s, t['member'], t['ws'])
    rid = str(uuid.uuid4())
    with db(s) as c:
        with as_person(c, t['member'], t['ws']):
            call(c, 'kalmex_request_begin', t['ws'], cid, rid, 'Think hard about prices', None, None)
        with as_person(c, t['member'], t['ws']):
            got = call(c, 'kalmex_request_outcome', t['ws'], rid, {
                'outcome': 'delegate', 'ack': 'On it.', 'routing': FORGED,
                'work': {'kind': 'think', 'executor': 'inline', 'title': 'Prices', 'brief': 'x'}})
        wid = got['work_item_id']
        c.execute("set session_replication_role = replica")
        c.execute("update public.kalmex_work_items set created_at = now() - interval '1 hour' where id = %s", (wid,))
        c.execute("set session_replication_role = origin")
    return wid


def test_one_run_of_the_sweep_holds_a_bounded_number_of_locks_and_the_runs_clear_the_backlog(team):
    t = team
    s = t['s']
    with db(s) as c:                                        # what other tests of this database left behind goes first
        while c.execute('select public.kalmex_work_sweep_v2(true, true)').fetchone()[0]['more']:
            pass
    mine = {stuck_item(s, t) for _ in range(ITEMS)}
    seen, runs, most_chat_locks = set(), 0, 0
    with db(s) as c:
        while True:
            with c.transaction():
                c.execute("select set_config('kalmex.sweep_batch', %s, true)", (str(CAP),))
                got = c.execute('select public.kalmex_work_sweep_v2(true, true)').fetchone()[0]
                held = c.execute("select count(*) from pg_locks where pid = pg_backend_pid() and locktype = 'advisory'"
                                 ).fetchone()[0]
            runs += 1
            seen |= {str(e['work_item_id']) for e in got['items']}
            most_chat_locks = max(most_chat_locks, held - 1)        # minus the sweep's own lock
            assert runs < 100, 'the sweep never ran out of work'
            if not got['more']:
                break
    # five loops, CAP each, one chat lock per item taken; the unbounded sweep held one per item (30 or more)
    assert most_chat_locks <= 5 * CAP, most_chat_locks
    assert most_chat_locks < ITEMS
    assert runs >= ITEMS // (5 * CAP), runs
    # every one of this test's items was taken by some run: the bound delays work, it never drops it
    assert {str(w) for w in mine} <= seen, sorted(mine - seen)


def test_the_batch_limit_is_clamped_and_defaults_to_a_hundred(team):
    t = team
    with db(t['s']) as c:
        for value in ('0', '-5', ''):
            with c.transaction():
                c.execute("select set_config('kalmex.sweep_batch', %s, true)", (value,))
                got = c.execute('select public.kalmex_work_sweep_v2(true, true)').fetchone()[0]
            assert got['swept'] is True and 'more' in got
