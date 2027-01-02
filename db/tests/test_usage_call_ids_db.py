"""The id of a paid call: made by the caller before anything is written, one ledger row for life. A table (every function of
the ledger that takes a call id, crossed with every owner the id can have) and the races of one id. The real database
functions, called as the server calls them; no provider, no model, no network."""
from __future__ import annotations

import threading
import uuid

import psycopg
import pytest

from db.tests.test_request_record import db, team  # noqa: F401

COLUMNS = ('own', 'another call, same message', 'another message', 'another business', 'closed', 'null',
           'an id of another kind', 'a new id')
TABLE = {
    # an ended call is never opened again and never charged twice; another business's row is never touched
    'settle': ('ok', 'ok', 'ok', '42501', 'already', 'unknown', '42501', '42501'),
    'reserve': ('replay', 'replay', 'replay', '42501', 'replay', '22023', 'ok', 'ok'),
    # the begin trip's own door: a replay only for a row of this business and this message that is still reserved
    'usage_reserve_own': ('replay', 'replay', '55000:closed', '42501', '55000:closed', '22023', 'ok', 'ok'),
}


def settle(c, ws, lid, cost, basis='measured'):
    return c.execute('select public.settle_kalmex_usage(%s::uuid, %s::uuid, %s::numeric, %s, %s::jsonb, %s::jsonb, %s, %s, null::uuid)',
                     (ws, lid, cost, basis, '{}', '{}', '', '')).fetchone()[0]


def reserve(c, ws, lid, tag, amount=0.05):
    """The ledger's reserve as the server's meter asks it (its public guard)."""
    return c.execute(
        'select public.reserve_kalmex_usage(p_user => %s::uuid, p_id => %s::uuid, p_provider => %s::text, '
        'p_model => %s::text, p_feature => %s::text, p_specialist => %s::text, p_build => %s::text, '
        'p_optional => true, p_estimate => %s::numeric, p_input_estimate => 0::numeric, p_default_cap => 150::numeric)',
        (ws, lid, 'anthropic', 'claude-opus-5-5', 'conversation', 'chat', tag, amount)).fetchone()[0]


def reserve_own(c, ws, lid, tag, amount=0.05):
    """`kalmex_private.usage_reserve_own`, as the begin trip asks it."""
    return c.execute(
        'select kalmex_private.usage_reserve_own(%s::uuid, %s::uuid, %s, %s, %s, %s, %s, true, %s::numeric, '
        '%s::numeric, 150::numeric)', (ws, lid, 'anthropic', 'claude-sonnet-5-5', 'conversation', 'conversation', tag,
                                      amount, amount)).fetchone()[0]


def rows(c, ws) -> list:
    return c.execute('select id, user_id, status, cost_usd, basis, build, estimate_usd from public.kalmex_usage_ledger '
                     'where user_id = any(%s::uuid[]) order by id', (ws,)).fetchall()


@pytest.fixture(scope='module')
def world(team):
    """Two messages of one business and one of another, each with a call in flight, and an ended call of the first."""
    w = {'A': team['ws'], 'B': team['other_ws'], 'tag': f'turn:{uuid.uuid4()}', 'job': str(uuid.uuid4())}
    ids = {name: str(uuid.uuid4()) for name in COLUMNS[:5]}
    with db(team['s']) as c:
        for name, ws, tag in ((COLUMNS[0], w['A'], w['tag']), (COLUMNS[1], w['A'], w['tag']),
                              (COLUMNS[2], w['A'], f'turn:{uuid.uuid4()}'), (COLUMNS[3], w['B'], w['tag']),
                              (COLUMNS[4], w['A'], w['tag'])):
            assert reserve(c, ws, ids[name], tag)['outcome'] == 'reserved'
        assert settle(c, w['A'], ids['closed'], 0.02)['outcome'] == 'settled'
        c.execute("insert into public.kalmex_jobs (id, user_id, kind, request, status) values (%s, %s, 'test:sleep', 'x', 'completed')",
                  (w['job'], w['A']))
    return {**w, **ids, 'null': None, 'an id of another kind': w['job']}


@pytest.mark.parametrize('fn, column', [(fn, col) for fn in TABLE for col in COLUMNS])
def test_every_owner_of_a_call_id(world, team, fn, column):
    """The answer is the table's; an answer that is no `ok` leaves the ledger byte for byte as it was."""
    w, want = world, TABLE[fn][COLUMNS.index(column)]
    lid = str(uuid.uuid4()) if column == 'a new id' else w[column]
    with db(team['s']) as c, c.transaction(force_rollback=True):
        before = rows(c, [w['A'], w['B']])
        try:
            with c.transaction():
                got = settle(c, w['A'], lid, 0.03) if fn == 'settle' else (
                    reserve if fn == 'reserve' else reserve_own)(c, w['A'], lid, w['tag'])
            code = {'settled': 'ok', 'reserved': 'ok'}.get(got['outcome'], got['outcome'])
        except psycopg.Error as exc:
            hint = getattr(exc.diag, 'message_hint', None)
            code = exc.sqlstate + (':closed' if hint == 'closed' else '')
        after = rows(c, [w['A'], w['B']])
        assert code == want, (fn, column, code, want)
        changed = [r for r in after if r not in before]
        assert (len(changed) == 1 and str(changed[0][0]) == lid and str(changed[0][1]) == w['A']) if want == 'ok' else after == before
        assert len(after) == len(before) + (want == 'ok' and fn != 'settle')


def test_the_trips_own_door_asks_for_a_business(world, team):
    with db(team['s']) as c, c.transaction(force_rollback=True):
        with pytest.raises(psycopg.Error) as err:
            reserve_own(c, None, world['own'], world['tag'])
        assert err.value.sqlstate == '42501'


# ------------------------------------------------------------------ one call, one row

def _at_once(dsn, steps, level='read committed') -> list:
    """Every step in a connection and a transaction of its own, all at one moment: its outcome or its refusal."""
    out, start = [], threading.Barrier(len(steps))

    def one(step):
        try:
            with psycopg.connect(dsn) as c:
                start.wait(30)
                with c.transaction():
                    c.execute(f'set transaction isolation level {level}')
                    got = step(c)
                out.append(got['outcome'])
        except psycopg.Error as exc:
            out.append(exc.sqlstate)
    threads = [threading.Thread(target=one, args=(step,)) for step in steps]
    for th in threads:
        th.start()
    for th in threads:
        th.join(120)
    assert len(out) == len(steps), out
    return out


@pytest.mark.parametrize('level', ['read committed', 'repeatable read', 'serializable'])
def test_20_reserves_of_one_call_id_at_once_make_one_row_at_every_isolation_level(team, level):
    """10 of one message, 5 of another and 5 of another business. Exactly one is granted; the others replay or are refused
    (the key: 23505; 40001 under the stricter levels; another business's row: 42501); never a deadlock."""
    lid, tags = str(uuid.uuid4()), [f'turn:{uuid.uuid4()}' for _ in range(3)]
    plan = [(team['ws'], tags[0])] * 10 + [(team['ws'], tags[1])] * 5 + [(team['other_ws'], tags[2])] * 5
    out = _at_once(team['s'].stack.dsn(), [lambda c, a=a: reserve(c, a[0], lid, a[1]) for a in plan], level)
    assert out.count('reserved') == 1 and set(out) <= {'reserved', 'replay', '23505', '40001', '42501'}, sorted(out)
    with db(team['s']) as c:
        assert c.execute('select count(*), min(status) from public.kalmex_usage_ledger where id = %s', (lid,)).fetchone() == (1, 'reserved')


def test_mixed_writers_of_one_call_end_it_once_without_a_deadlock(team):
    """One call in flight, then 20 writers of it at once (measured and estimated settles, reserves asked again by both
    doors): no deadlock, one row, and the measured cost is the one that stays."""
    ws, lid, tag = team['ws'], str(uuid.uuid4()), f'turn:{uuid.uuid4()}'
    with db(team['s']) as c:
        assert reserve_own(c, ws, lid, tag)['outcome'] == 'reserved'
    out = _at_once(team['s'].stack.dsn(), [lambda c: settle(c, ws, lid, 0.021)] * 5
                   + [lambda c: settle(c, ws, lid, 0.05, 'estimated')] * 5
                   + [lambda c: reserve(c, ws, lid, tag)] * 5 + [lambda c: reserve_own(c, ws, lid, tag)] * 5)
    assert '40P01' not in out and set(out) <= {'settled', 'already', 'replay', '55000'}, sorted(out)
    assert out.count('settled') in (1, 2), sorted(out)            # the measured one, after an estimate or before it
    with db(team['s']) as c:
        status, basis, cost = c.execute('select status, basis, cost_usd from public.kalmex_usage_ledger where id = %s', (lid,)).fetchone()
        assert (status, basis, float(cost)) == ('settled', 'measured', 0.021)
