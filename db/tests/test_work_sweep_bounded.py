"""The database's round over messages whose server stopped (kalmex_work_sweep_v2) takes a bounded batch, so its locks and its
time do not grow with the backlog.

The round takes the chat lock of every message it closes and holds it to the commit. Without a bound a backlog of about 4,000
overflowed the lock table ("out of shared memory") and one of 30,000 ran past the caller's 20 s read limit. So one run holds
a bounded number of locks whatever the backlog; it says `more` and the caller runs it again until nothing is left.
"""
from __future__ import annotations

from db.tests.message_writer import age, req, role_request
from db.tests.test_begin_trip_db import team  # noqa: F401
from db.tests.test_request_record import db

MESSAGES = 30
CAP = 4


def test_one_run_holds_a_bounded_number_of_locks_and_the_runs_clear_the_backlog(team):
    t = team
    with db(t['s']) as c:
        while c.execute('select public.kalmex_work_sweep_v2(true, true)').fetchone()[0]['more']:
            pass                                            # what other tests of this database left behind goes first
        mine = [role_request(c, t)[0] for _ in range(MESSAGES)]         # each in a chat of its own
        for rid in mine:
            age(c, rid)
        runs, most_chat_locks = 0, 0
        while True:
            open_before = sum(req(c, rid)[0] == 'received' for rid in mine)
            with c.transaction():
                c.execute("select set_config('kalmex.sweep_batch', %s, true)", (str(CAP),))
                got = c.execute('select public.kalmex_work_sweep_v2(true, true)').fetchone()[0]
                held = c.execute("select count(*) from pg_locks where pid = pg_backend_pid() and locktype = 'advisory'"
                                 ).fetchone()[0]
            runs += 1
            most_chat_locks = max(most_chat_locks, held - 1)        # minus the round's own lock
            assert open_before - sum(req(c, rid)[0] == 'received' for rid in mine) <= CAP
            assert runs < 100, 'the round never ran out of messages'
            if not got['more']:
                break
        # one chat lock per message taken; without the bound the round held one per message (30 or more)
        assert 0 < most_chat_locks <= CAP, most_chat_locks
        assert runs >= MESSAGES // CAP, runs
        # every message was closed by some run: the bound delays the round, it never drops one
        assert {req(c, rid)[0] for rid in mine} == {'failed'}


def test_the_batch_limit_is_clamped_and_defaults_to_a_hundred(team):
    t = team
    with db(t['s']) as c:
        for value, closed in (('0', 1), ('-5', 1), ('', 2)):
            rids = [role_request(c, t)[0] for _ in range(2)]
            with c.transaction():
                c.execute('select public.kalmex_work_sweep_v2(true, true)')        # what another test left
            for rid in rids:
                age(c, rid)
            with c.transaction():
                c.execute("select set_config('kalmex.sweep_batch', %s, true)", (value,))
                got = c.execute('select public.kalmex_work_sweep_v2(true, true)').fetchone()[0]
            assert got['swept'] is True and got['more'] is (closed < 2), value
            assert sum(req(c, rid)[0] == 'failed' for rid in rids) == closed, value
            with c.transaction():
                c.execute('select public.kalmex_work_sweep_v2(true, true)')
