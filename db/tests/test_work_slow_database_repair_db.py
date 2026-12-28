"""S18.320 repair after the independent check (blocks 1 to 5 and the follow-ups): the checker's tests, turned into tests of
the branch. Each one fails on 18fa16b1 (the head that was checked) and passes on the repaired branch.

The cause behind blocks 1 and 2: how long one may wait was decided by a context that leaked to whoever called. The repair is
one rule: the caller's kind is named at the one entry (services/db_retry.py `caller`): a web request has one end for all its
database calls together, a page read a shorter one, only the worker's own engine loop is patient, and the event loop is
never held by a database call. Real PostgreSQL and real PostgREST behind the slow proxy (db/tests/slow_proxy.py), the real
backend, a faked model. The checker's timings are kept; only the length of the outage is shorter where it does not change
what is shown.
"""
from __future__ import annotations

import concurrent.futures as cf
import json
import threading
import time
import uuid
from contextlib import contextmanager
from decimal import Decimal

import httpx
import pytest

from db.tests.planner_fakes import wait_for
from db.tests.slow_proxy import SlowProxy
from db.tests.chat_record_helpers import answers, api, db, events, headers, new_chat, request_row
from db.tests.test_b5_conversation_acceptance import (db_quick_item, outcome_block, plain, post,  # noqa: F401
                                                      world)


# ------------------------------------------------------------------ helpers

def reset_clients():
    from services import supabase_client as sc
    sc._client = None


@contextmanager
def through(w, read=None):
    """The backend's database clients pointed at the slow proxy for a block."""
    from services import supabase_client as sc
    p = SlowProxy(w['s'].stack.gateway_port)
    old = __import__('os').environ['SUPABASE_URL']
    __import__('os').environ['SUPABASE_URL'] = p.url
    reset_clients()
    h = sc._shared_user_http()
    t = h.timeout
    if read:
        h.timeout = httpx.Timeout(read, connect=5.0, pool=5.0)
    try:
        yield p
    finally:
        __import__('os').environ['SUPABASE_URL'] = old
        reset_clients()
        h.timeout = t
        p.clear()
        p.stop()


def rpc_only(name):
    return lambda m, path, b: path.split('?')[0].endswith('/rpc/' + name)


def asks(p, name):
    return [s for s in p.asks() if s['path'].split('?')[0].endswith('/rpc/' + name)]


def item(w, wid):
    with db(w) as c:
        return c.execute('select * from public.kalmex_work_items where id = %s', (wid,)).fetchone()


def ledger_rows(w, rid):
    with plain(w) as c:
        return c.execute("select status, basis, round(cost_usd, 6) from public.kalmex_usage_ledger where build = %s order by reserved_at",
                         (f'turn:{rid}',)).fetchall()


@contextmanager
def pinging(w):
    base = str(w['api'].base_url)
    gaps, stop = [], threading.Event()

    def ping():
        with httpx.Client(base_url=base, timeout=400) as h:
            while not stop.is_set():
                t = time.monotonic()
                h.get('/health')
                gaps.append(round(time.monotonic() - t, 2))
                time.sleep(0.25)
    th = threading.Thread(target=ping)
    th.start()
    try:
        yield gaps
    finally:
        stop.set()
        th.join(400)


# ------------------------------------------------------------------ block 1: the event loop


# ------------------------------------------------------------------ block 2: a click and a page have their own end

def test_one_lost_answer_of_a_read_function_gives_a_page_not_an_error(world):
    """The first ask of a function the database marks stable (the sign-in check, the chat list, the business list) loses its
    answer: the page still answers 200 and the function was asked twice. Before: 500 or 503 for each. Plant: read
    functions asked once (the generated list ignored)."""
    w = world
    new_chat(w)
    cases = [('/workspaces', 'kalmex_list_workspaces'), ('/workspaces', 'kalmex_sign_in_state'),
             ('/history/threads', 'kalmex_chat_page'), ('/history/threads', 'kalmex_sign_in_state')]
    with through(w) as p:
        for path, fn in cases:
            time.sleep(0.1)
            p.reset()
            p.add('drop_before', rpc_only(fn), times=1)
            got = api(w, 'GET', path)
            assert got.status_code == 200, (path, fn, got.status_code, got.text[:120])
            assert len(asks(p, fn)) == 2, (path, fn, len(asks(p, fn)))


def test_the_list_of_read_functions_is_what_the_database_marks(world):
    """The list the backend asks again by is generated from the migrated database (db/tools/read_functions.py), never
    written by hand: it is the file's content to the letter. Plant: a hand-edited name, or a function added without
    regenerating."""
    import psycopg
    from db.tools import read_functions
    from services import db_retry
    with psycopg.connect(world['s'].stack.dsn(), autocommit=True) as c:
        text = read_functions.document(read_functions.read_functions(c))
    assert read_functions.OUT.read_text(encoding='utf-8') == text
    assert set(json.loads(text)['functions']) == set(db_retry.read_functions())


# ------------------------------------------------------------------ block 5: the chat's money

def test_the_chat_database_away_at_the_answer_gives_the_answer_and_charges_what_the_call_cost(world):
    """The database is away 8 s when the answer is written: the person gets the answer, 0.0013 USD is charged, nothing stays
    reserved. Before: the answer was lost ('failed'), 0.336 USD stayed reserved for a 0.0013 call. Plant: the chat writer
    asked as short as a click, or its settle left to the answer path."""
    w = world
    w['model'].front = lambda call: outcome_block('answer', say='Four. Two plus two is four.')
    cid = new_chat(w)
    with through(w) as p:
        away = {'until': 0}

        def match(m, pa, b):
            if not away['until'] and '/rpc/kalmex_request_outcome' in pa:
                away['until'] = time.time() + 8
            return time.time() < away['until']
        p.add('status', match, times=None)
        calls = len(w['model'].front_calls)
        rid, r, _ = post(w, cid, 'What is two plus two?')
        wait_for(lambda: (request_row(w, rid) or {}).get('state') in ('answered', 'failed'), 40)
        row = request_row(w, rid)
        assert row['state'] == 'answered', row.get('failure')
        assert [x['text'] for x in answers(w, rid)] == ['Four. Two plus two is four.']
        assert len(w['model'].front_calls) - calls == 1
        assert wait_for(lambda: all(r[0] == 'settled' for r in ledger_rows(w, rid)) and ledger_rows(w, rid), 40)
    rows = ledger_rows(w, rid)
    assert rows == [('settled', 'measured', Decimal('0.001280'))], rows
    with plain(w) as c:
        reserved = c.execute("select count(*) from public.kalmex_usage_ledger where build = %s and status = 'reserved'",
                             (f'turn:{rid}',)).fetchone()[0]
    assert reserved == 0


def test_the_settle_follows_the_answer_in_the_background_when_the_database_is_away(world):
    """The answer is written; then the database is away 10 s at the settle. The person has the answer at once (not after
    the settle), and the settle lands by itself, asked again with its own id: charged once, nothing reserved. Plant: the
    settle on the answer's path (the answer waits), or not asked again."""
    w = world
    w['model'].front = lambda call: outcome_block('answer', say='Four. Two plus two is four.')
    cid = new_chat(w)
    with through(w) as p:
        away = {'until': 0}

        def match(m, pa, b):
            if not away['until'] and pa.endswith('/rpc/settle_kalmex_usage'):
                away['until'] = time.time() + 10
            return time.time() < away['until'] and pa.endswith('/rpc/settle_kalmex_usage')
        p.add('status', match, times=None)
        began = time.time()
        rid, r, _ = post(w, cid, 'What is two plus two?')
        streamed_after = time.time() - began                   # the person's stream has ended
        wait_for(lambda: (request_row(w, rid) or {}).get('state') in ('answered', 'failed'), 20)
        answered_after = time.time() - began
        assert (request_row(w, rid) or {}).get('state') == 'answered'
        assert wait_for(lambda: ledger_rows(w, rid) and all(r[0] == 'settled' for r in ledger_rows(w, rid)), 45)
        settled_after = time.time() - began
        n = len(asks(p, 'settle_kalmex_usage'))
    assert answered_after < 8, f'the answer waited {answered_after:.1f} s for the settle'
    assert streamed_after < 8, f'the stream stayed open {streamed_after:.1f} s for the settle'
    assert settled_after > 9 and n >= 3, 'the settle was not away or not asked again'
    assert ledger_rows(w, rid) == [('settled', 'measured', Decimal('0.001280'))]


def test_every_lost_answer_of_the_chats_money_calls_charges_once(world):
    """One lost answer, before or after the write, of each money call of a chat: one answer, one settled row, one charge
    mark. Plant: a ledger call not marked as asked again with its id (a reservation or a settle twice)."""
    w = world
    w['model'].front = lambda call: outcome_block('answer', say='Four. Two plus two is four.')
    for fn in ('kalmex_front_begin', 'kalmex_request_outcome_v4', 'settle_kalmex_usage', 'reserve_kalmex_usage'):
        for action in ('drop_after', 'drop_before'):
            cid = new_chat(w)
            with through(w) as p:
                p.add(action, rpc_only(fn), times=1)
                rid, r, _ = post(w, cid, 'What is two plus two?')
                wait_for(lambda: (request_row(w, rid) or {}).get('state') in ('answered', 'failed'), 30)
                wait_for(lambda: ledger_rows(w, rid) and all(r[0] == 'settled' for r in ledger_rows(w, rid)), 30)
            assert (request_row(w, rid) or {}).get('state') == 'answered', (fn, action)
            assert len(answers(w, rid)) == 1, (fn, action)
            assert ledger_rows(w, rid) == [('settled', 'measured', Decimal('0.001280'))], (fn, action, ledger_rows(w, rid))


# ------------------------------------------------------------------ the follow-ups

def test_an_event_that_names_its_id_is_written_once_and_answers_the_first_seq(world):
    """The same id twice (a lost answer asked again) writes one event and answers its seq; another id is another event.
    Plant: the id ignored (two events), or kept without the chat (one id used in two chats)."""
    from db.tests.test_request_record import as_person, call
    w = world
    cid, other = new_chat(w), new_chat(w)
    eid = str(uuid.uuid4())
    with plain(w) as c:
        with as_person(c, w['owner'], w['ws']):
            first = call(c, 'kalmex_request_event_v2', w['ws'], cid, None, 'notice', {'code': 'once'}, eid)
            again = call(c, 'kalmex_request_event_v2', w['ws'], cid, None, 'notice', {'code': 'once'}, eid)
            second = call(c, 'kalmex_request_event_v2', w['ws'], cid, None, 'notice', {'code': 'once'}, str(uuid.uuid4()))
            elsewhere = call(c, 'kalmex_request_event_v2', w['ws'], other, None, 'notice', {'code': 'once'}, eid)
        n = c.execute("select count(*) from public.kalmex_request_events where conversation_id = %s and data ->> 'code' = 'once'",
                      (cid,)).fetchone()[0]
        m = c.execute("select count(*) from public.kalmex_request_events where conversation_id = %s and data ->> 'code' = 'once'",
                      (other,)).fetchone()[0]
    assert again['seq'] == first['seq'] and again.get('replay') is True
    assert second['seq'] > first['seq'] and n == 2
    assert elsewhere['seq'] and m == 1


def test_lost_session_touch(world):
    with through(world) as p:
        lost = p.add('drop_after', rpc_only('kalmex_session_touch'))
        r = api(world, 'GET', '/history/threads')
        assert lost.used == 1 and r.status_code == 200
        assert len(asks(p, 'kalmex_session_touch')) == 2


@pytest.mark.parametrize('path', ['/background/jobs', '/history/threads'])
def test_revoked_during_lost_touch(world, path):
    owner, ws = world['s'].owner_with_workspace()
    w = {**world, 'owner': owner, 'ws': ws}
    with through(w) as p:
        def revoke():
            with plain(w) as c:
                c.execute('delete from auth.sessions where user_id=%s', (w['owner'].user_id,))
        p.add('drop_after', rpc_only('kalmex_session_touch'))
        p.add('drop_before', rpc_only('kalmex_session_touch'), hook=revoke)
        assert api(w, 'GET', path).status_code == 401
        assert len(asks(p, 'kalmex_sign_in_state')) == 1
