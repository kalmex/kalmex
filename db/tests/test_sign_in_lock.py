"""The sign-in lock lasts 15 minutes after the tenth failed try.

A lock counted in windows aligned to :00, :15, :30 and :45 would let ten wrong passwords at
12:14:5x lock the account for a few seconds only, and twenty tries would fit across a quarter hour. So the
failures and the lock keep their own times (kalmex_private.sign_in_attempt, called by the Supabase hook with
now()). These tests call the decision with fixed times, straight in a migration-built database:

  - ten failures just before a quarter hour lock that way in until 15 minutes after the tenth, the right
    password too, and not one second longer
  - the lock is per account and per way in: another person, and another factor of the same person, still pass
  - ten failures spread over more than 15 minutes never lock
  - eleven quick tries across a quarter hour: the eleventh is refused
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from db import migrate

T0 = datetime(2026, 10, 30, 12, 14, 50, tzinfo=timezone.utc)      # ten seconds before a quarter hour


@pytest.fixture(scope='module')
def dsn(cluster):
    name = 'kalmex_lock_' + uuid.uuid4().hex[:8]
    cluster.create_db(name)
    migrate.apply_release(cluster.dsn(name), shim=True, log=lambda *_: None)
    yield cluster.dsn(name)
    cluster.drop_db(name)


def attempt(c, person, valid, at, factor=None):
    event = {'user_id': person, 'valid': valid}
    if factor:
        event['factor_id'] = factor
    out = c.execute('select kalmex_private.sign_in_attempt(%s::jsonb, %s)', (json.dumps(event), at)).fetchone()[0]
    return 'locked' if 'error' in out else 'continue'


def test_the_lock_lasts_fifteen_minutes_after_the_tenth_failure(dsn):
    person, other = str(uuid.uuid4()), str(uuid.uuid4())
    factor = str(uuid.uuid4())
    with psycopg.connect(dsn, autocommit=True) as c:
        tenth = None
        for i in range(10):
            tenth = T0 + timedelta(seconds=i)
            assert attempt(c, person, False, tenth) == 'continue'
        # past the quarter hour the old windows would have opened again: still locked, the right password too
        for later in (timedelta(seconds=2), timedelta(minutes=1), timedelta(minutes=14, seconds=59)):
            assert attempt(c, person, True, tenth + later) == 'locked', later
        # another person and another way in of the same person are not affected
        assert attempt(c, other, True, tenth + timedelta(seconds=2)) == 'continue'
        assert attempt(c, person, True, tenth + timedelta(seconds=2), factor=factor) == 'continue'
        # exactly 15 minutes after the tenth failure it opens, and counting starts anew
        assert attempt(c, person, True, tenth + timedelta(minutes=15)) == 'continue'
        assert attempt(c, person, False, tenth + timedelta(minutes=15, seconds=1)) == 'continue'
        assert attempt(c, person, True, tenth + timedelta(minutes=15, seconds=2)) == 'continue'


def test_failures_spread_over_more_than_fifteen_minutes_never_lock(dsn):
    person = str(uuid.uuid4())
    with psycopg.connect(dsn, autocommit=True) as c:
        for i in range(30):                                   # one wrong try every 100 seconds: at most 9 in 15 minutes
            assert attempt(c, person, False, T0 + timedelta(seconds=100 * i)) == 'continue', i
        assert attempt(c, person, True, T0 + timedelta(seconds=3000)) == 'continue'


def test_tries_across_a_quarter_hour_are_counted_together(dsn):
    person = str(uuid.uuid4())
    with psycopg.connect(dsn, autocommit=True) as c:
        for i in range(10):                                   # five before 12:15:00 and five after it
            assert attempt(c, person, False, T0 + timedelta(seconds=5 + i)) == 'continue', i
        assert attempt(c, person, False, T0 + timedelta(seconds=16)) == 'locked'
        assert attempt(c, person, True, T0 + timedelta(minutes=10)) == 'locked'


def test_the_hook_decides_with_the_clock_and_nobody_else_can_call_it(dsn):
    person = str(uuid.uuid4())
    with psycopg.connect(dsn, autocommit=True) as c:
        out = c.execute('select kalmex_private.sign_in_try_hook(%s::jsonb)',
                        (json.dumps({'user_id': person, 'valid': True}),)).fetchone()[0]
        assert out == {'decision': 'continue'}
        # a two-step code is counted by the decision above, at the clock's time
        event = json.dumps({'user_id': person, 'factor_id': str(uuid.uuid4()), 'valid': False})
        for i in range(11):
            out = c.execute('select kalmex_private.sign_in_try_hook(%s::jsonb)', (event,)).fetchone()[0]
            assert ('error' in out) == (i == 10), (i, out)
        for fn in ('sign_in_attempt(jsonb, timestamptz)', 'sign_in_try_hook(jsonb)'):
            for role in ('anon', 'authenticated'):
                allowed = c.execute('select has_function_privilege(%s, %s, %s)',
                                    (role, f'kalmex_private.{fn}', 'EXECUTE')).fetchone()[0]
                assert not allowed, (role, fn)
        for table in ('sign_in_failures', 'sign_in_locks'):
            for role in ('anon', 'authenticated'):
                assert not c.execute('select has_table_privilege(%s, %s, %s)',
                                     (role, f'kalmex_private.{table}', 'SELECT')).fetchone()[0], (role, table)
