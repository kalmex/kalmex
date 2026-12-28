"""S18.320 - a slow database never throws away an answer: the one rule (services/db_retry.py) against a real database.

The real backend client (the person's own, through services/supabase_client.py) talks to a small proxy that drops or
delays answers (db/tests/slow_proxy.py), which talks to the real data API and the real PostgreSQL. Each test names the
plant it must catch. Timing: the client's read limit is shortened to 2 s for the quick cases (`quick`), and the case that
is away for 2 minutes runs with the production limit (20 s per ask).
"""
from __future__ import annotations

import json
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

import httpx
import psycopg
import pytest

from db.tests.slow_proxy import SlowProxy, body_has
from db.tests.test_b4_fix1_db import CALL, lapse, row
from db.tests.test_b4_fix2_db import running_with
from db.tests.test_b4_planner_db import inputs, take
from db.tests.test_request_record import call, db, team  # noqa: F401

EVIDENCE = Path(__file__).resolve().parents[2] / 'docs' / 'evidence' / 'work-slow-database'
USAGE = {'provider': 'anthropic', 'model': 'claude-opus-5-5', 'feature': 'work.do', 'specialist': 'work'}


@pytest.fixture
def proxy(team):
    p = SlowProxy(team['s'].stack.gateway_port)
    yield p
    p.stop()


@pytest.fixture
def quick(monkeypatch):
    """The client's read limit is 2 s in the quick cases (production: 20 s)."""
    from services import supabase_client
    http = supabase_client._shared_user_http()
    old = http.timeout
    http.timeout = httpx.Timeout(2.0, connect=5.0, pool=5.0)
    yield
    http.timeout = old


@contextmanager
def person_client(t, proxy):
    """The backend as a person's request has it (the person's token and business), pointed at the proxy."""
    import os
    from services.supabase_client import RequestAccess, request_access
    old = os.environ['SUPABASE_URL']
    os.environ['SUPABASE_URL'] = proxy.url
    try:
        with request_access(RequestAccess(t['owner'].token, t['ws'], route='test')):
            yield
    finally:
        os.environ['SUPABASE_URL'] = old


def running(t):
    """A running long item whose lease is good for the whole test: (wid, rid, lease)."""
    with db(t['s']) as c:
        wid, rid, lease = running_with(c, t, inputs())
        c.execute("update kalmex_private.leases set until = now() + interval '2 hours' where subject = 'work' "
                  "and subject_id = %s", (wid,))
    return wid, rid, lease


def pause_asked(t, wid):
    """The person asked to pause: the engine may now move the work to paused."""
    with db(t['s']) as c:
        c.execute('update public.kalmex_work_items set pause_requested_at = now() where id = %s', (wid,))


def usage():
    from services.usage import ledger
    return {**USAGE, 'default_cap': ledger.default_cap()}


def count(t, sql, *args) -> int:
    with db(t['s']) as c:
        return c.execute(sql, args).fetchone()[0]


# ------------------------------------------------------------------ the investigation (S18.320, first 20 minutes)

REPLAYS = {}


def _outcome(fn):
    try:
        return {'ok': fn()}
    except psycopg.Error as exc:
        return {'refused': exc.sqlstate, 'hint': getattr(exc.diag, 'message_hint', None),
                'message': (getattr(exc.diag, 'message_primary', '') or '')[:80]}


def test_asking_every_work_write_again_after_it_landed_never_ends_in_23514(team):
    """Hypothesis to prove or disprove: APIError 23514 came from asking a write that had already succeeded again. Each
    write of the work engine is made, then made again with the same arguments, on the real database; the answer of the
    second ask is recorded in docs/evidence/work-slow-database/replay.json. A second ask that ends 23514 would prove it."""
    t = team
    results = {}
    with db(t['s']) as c:
        def fresh():
            wid, rid, lease = running_with(c, t, inputs())
            return wid, rid, lease

        def twice(name, make):
            args = make()
            first = _outcome(lambda: _json(call_once(c, t, args)))
            second = _outcome(lambda: _json(call_once(c, t, args)))
            results[name] = {'first': first, 'second': second}

        def call_once(c_, t_, args):
            fn, params = args
            with c_.transaction():
                return call(c_, fn, t_['ws'], *params)

        def _json(v):
            return json.loads(json.dumps(v, default=str)) if v is not None else None

        wid, rid, lease = fresh()
        twice('update_state_paused', lambda: ('kalmex_work_update', (wid, lease, {'state': 'paused'})))
        wid, rid, lease = fresh()
        twice('update_state_waiting_info', lambda: ('kalmex_work_update', (wid, lease, {'state': 'waiting_info'})))
        wid, rid, lease = fresh()
        twice('update_info_only', lambda: ('kalmex_work_update', (wid, lease, {'info': {'x': 1}})))
        wid, rid, lease = fresh()
        cid = str(uuid.uuid4())
        twice('reserve_v2', lambda: ('kalmex_work_reserve_v2', (wid, lease, cid, {**CALL, 'usage': usage()})))
        twice('settle_sent', lambda: ('kalmex_work_settle', (wid, lease, cid, True, '')))
        wid, rid, lease = fresh()
        twice('checkpoint_save', lambda: ('kalmex_work_checkpoint_save', (wid, lease, {'resume_version': 1, 'a': 1})))
        wid, rid, lease = fresh()
        twice('step_reads', lambda: ('kalmex_work_step_reads', (wid, lease, 1, ['https://example.com/a'])))
        wid, rid, lease = fresh()
        twice('answer_result', lambda: ('kalmex_work_answer_v2', (wid, lease, {'kind': 'result', 'text': 'Done.'})))
        wid, rid, lease = fresh()
        twice('answer_failed', lambda: ('kalmex_work_answer_v2', (wid, lease, {
            'kind': 'failed', 'text': 'It did not work.', 'reason_code': 'work_error'})))
        wid, rid, lease = fresh()
        twice('hold', lambda: ('kalmex_work_hold', (wid, lease)))
        # the moves the engine may really make, asked again after they landed (a replay finds the state already moved)
        wid, rid, lease = fresh()
        with c.transaction():
            c.execute('update public.kalmex_work_items set stop_requested_at = now() where id = %s', (wid,))
        twice('update_state_stopped', lambda: ('kalmex_work_update', (wid, lease, {'state': 'stopped'})))
        wid, rid, lease = fresh()
        twice('update_state_failed', lambda: ('kalmex_work_update', (wid, lease, {'state': 'failed', 'reason_code': 'work_error'})))
        wid, rid, lease = fresh()
        step = {'n': 1, 'title': 'Search', 'state': 'running'}
        twice('update_step_running', lambda: ('kalmex_work_update', (wid, lease, {'step': step})))
        wid, rid, lease = fresh()
        twice('update_state_failed_then_answer', lambda: ('kalmex_work_update', (wid, lease, {'state': 'failed', 'reason_code': 'work_error'})))
        twice('answer_after_failed_state', lambda: ('kalmex_work_answer_v2', (wid, lease, {
            'kind': 'failed', 'text': 'It did not work.', 'reason_code': 'work_error'})))
        # the record's own writes (the person's request), asked again
        from db.tests.test_request_record import as_person
        rid2 = str(uuid.uuid4())

        def person_twice(name, fn, params):
            def one():
                with as_person(c, t['owner'], t['ws']):
                    return call(c, fn, t['ws'], *params)
            results[name] = {'first': _outcome(lambda: _json(one())), 'second': _outcome(lambda: _json(one()))}
        person_twice('request_begin', 'kalmex_request_begin', (t['owner_chat'], rid2, 'What is two plus two?', None, None))
        person_twice('request_outcome_delegate', 'kalmex_request_outcome', (rid2, {
            'outcome': 'delegate', 'ack': 'I am on it.', 'work': {'title': 'Solar tenders', 'brief': 'Search'}}))
        # the same write asked again with words the model wrote anew (an ack is model text: a retry does not repeat it)
        with as_person(c, t['owner'], t['ws']):
            results['request_outcome_again_with_a_new_ack'] = {'first': {'ok': 'landed above'}, 'second': _outcome(
                lambda: _json(call(c, 'kalmex_request_outcome', t['ws'], rid2, {
                    'outcome': 'delegate', 'ack': 'Working on it now.',
                    'work': {'title': 'Solar tenders', 'brief': 'Search'}})))}
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    (EVIDENCE / 'replay.json').write_text(json.dumps(results, indent=2, sort_keys=True), encoding='utf-8')
    REPLAYS.update(results)
    seconds = {k: v['second'] for k, v in results.items()}
    # the finding is recorded, not assumed: which second asks end in which state refusal
    print('\nREPLAY', json.dumps(seconds, sort_keys=True))
    ended_23514 = [k for k, v in seconds.items() if v.get('refused') == '23514']
    assert ended_23514 == [], f'a second ask ends in 23514: {ended_23514}'


# ------------------------------------------------------------------ the hard cases, through the real client


def reservation_rows(t, cid) -> int:
    return count(t, 'select count(*) from kalmex_private.work_calls where call_id = %s', cid)


def row_of(t, wid):
    with db(t['s']) as c:
        return row(c, wid)


def test_a_read_is_asked_again_three_times_inside_a_plain_callers_count(team, proxy, quick):
    """Reads: asked again on a lost connection, at most 3 times. Plant: the count removed (a 4th ask again) or 0 asks again."""
    from services.supabase_client import get_supabase
    t = team
    wid, rid, lease = running(t)
    proxy.add('drop_before', body_has('kalmex_work_items'), times=3)
    with person_client(t, proxy):
        got = get_supabase().table('kalmex_work_items').select('id').eq('user_id', t['ws']).eq('id', wid).execute().data
    assert [r['id'] for r in got] == [wid] and len(proxy.asks('kalmex_work_items')) == 4
    proxy.reset()
    proxy.add('drop_before', body_has('kalmex_work_items'), times=4)
    with person_client(t, proxy):
        with pytest.raises(httpx.TransportError):
            get_supabase().table('kalmex_work_items').select('id').eq('user_id', t['ws']).eq('id', wid).execute()
    assert len(proxy.asks('kalmex_work_items')) == 4                  # 1 + 3: it gave up after 3 asks again


def test_a_gateway_page_on_a_read_is_asked_again(team, proxy, quick):
    """Reads on 502, 503, 504. Plant: the status list without 503."""
    from services.supabase_client import get_supabase
    t = team
    wid, rid, lease = running(t)
    for status in (502, 503, 504):
        proxy.reset()
        proxy.add('status', body_has('kalmex_work_items'), times=2, status=status)
        with person_client(t, proxy):
            got = get_supabase().table('kalmex_work_items').select('id').eq('id', wid).execute().data
        assert len(got) == 1 and len(proxy.asks('kalmex_work_items')) == 3, status


def test_the_settings_are_read_again_before_a_sentence_about_a_failed_read(team, proxy, quick):
    """Business context: the settings read has no retry of its own; the first answer is lost and the read under it is
    asked again, so the context is the saved one, not `unavailable` (the "Settings could not be read" line).
    Plant: the rule off: the first lost answer makes the whole context unavailable."""
    from services import business_context
    from services.supabase_client import get_supabase
    t = team
    proxy.add('drop_before', lambda m, p, b: m == 'GET', times=1)
    with person_client(t, proxy):
        got = business_context.read(get_supabase(), t['ws'])
    assert got.unavailable is False
    assert len(proxy.asks()) >= 2 and any(s['rule'] == 'drop_before' for s in proxy.asks())
