"""A slow database never throws away an answer: the one rule (services/db_retry.py) against a real database.

The real backend client (the person's own, through services/supabase_client.py) talks to a small proxy that drops or
delays answers (db/tests/slow_proxy.py), which talks to the real data API and the real PostgreSQL. Each test names the
plant it must catch. Timing: the client's read limit is shortened to 2 s (`quick`; production: 20 s per ask).
"""
from __future__ import annotations

import uuid
from contextlib import contextmanager

import httpx
import psycopg
import pytest

from db.tests.slow_proxy import SlowProxy, body_has
from db.tests.test_begin_trip_db import _as, as_server, team, trip  # noqa: F401
from db.tests.test_request_record import call, card_event, db, new_chat, waiting_card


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


def a_message(t) -> str:
    with db(t['s']) as c:
        rid = str(uuid.uuid4())
        trip(c, t, new_chat(t['s'], t['owner'], t['ws']), rid, usd=None)
    return rid


# ------------------------------------------------------------------ a write asked again after it landed

def _outcome(fn):
    try:
        return {'ok': fn()}
    except psycopg.Error as exc:
        return {'refused': exc.sqlstate, 'hint': getattr(exc.diag, 'message_hint', None),
                'message': (getattr(exc.diag, 'message_primary', '') or '')[:80]}


def test_asking_every_write_of_a_message_again_after_it_landed_gives_its_first_answer(team):
    """The client asks a write again when its answer was lost, so it may have landed: each write of the chat's record and of
    its money is made, then made again with the same arguments, on the real database. A second ask is answered, never
    refused; above all it never ends in 23514 (a rule of the row), which the program would read as a lost message."""
    t, ws = team, team['ws']
    results = {}
    with db(t['s']) as c:
        cid = new_chat(t['s'], t['owner'], ws)

        def twice(name, go):
            results[name] = (_outcome(go), _outcome(go))

        def person(fn, *args):
            return lambda: _as(c, t, fn, ws, *args)

        def server(fn, *args):
            def go():
                with as_server(c, ws):
                    return call(c, fn, ws, *args)
            return go
        rid, spare, call_id = (str(uuid.uuid4()) for _ in range(3))
        twice('begin', lambda: trip(c, t, cid, rid, call_id=call_id)[0])
        lease = results['begin'][0]['ok']['lease']
        twice('beat', person('kalmex_front_beat', rid, lease, False))
        twice('live', person('kalmex_request_live', rid, 'answer', 'Four', 'conversation', lease, 1))
        opened = card_event(ws, waiting_card(c, ws, cid, t['owner'], rid))
        twice('event', person(opened[0], *opened[2:]))
        twice('note', person('kalmex_request_note_v2', rid, lease, 'request.charged', {'charges': 0}, str(uuid.uuid4())))
        twice('receipt', server('kalmex_request_receipt_record', cid, rid, None, None, f'read-{rid}',
                                {'kind': 'read', 'status': 'done', 'action': 'Read', 'summary': 'One page'}))
        twice('output', person('kalmex_request_output_put', rid, {'id': str(uuid.uuid4()), 'kind': 'document', 'title': 'A list'}))
        twice('document', person('kalmex_mind_document', rid, str(uuid.uuid4()), 'A list', 'One, two.'))
        twice('settle', lambda: c.execute("select public.settle_kalmex_usage(%s, %s, 0.01, 'measured', '{}', '{}', '', '', null)", (ws, call_id)).fetchone()[0])
        twice('outcome', person('kalmex_request_outcome_v4', rid, {'outcome': 'answer', 'answer': {'text': 'Four.'}}, lease))
        twice('older begin', person('kalmex_request_begin', cid, spare, 'And three plus three?', None, None))
        twice('answer', person('kalmex_request_answer', spare, {'kind': 'answer', 'text': 'Six.'}))
        failing = str(uuid.uuid4())
        lost = trip(c, t, cid, failing, usd=None)[0]['lease']
        twice('fail', person('kalmex_request_fail', failing, {'code': 'provider_error', 'plain_key': 'failed'}, lost))
        # words the model wrote anew are another answer: refused by name, never by a rule of the row
        anew = _outcome(person('kalmex_request_outcome_v4', rid, {'outcome': 'answer', 'answer': {'text': 'It is four.'}}, lease))
        assert c.execute('select text from public.kalmex_request_answers where request_id = %s', (rid,)).fetchall() == [('Four.',)]
        assert c.execute('select count(*), sum(cost_usd)::float from public.kalmex_usage_ledger where id = %s', (call_id,)).fetchone() == (1, 0.01)
        assert c.execute('select count(*) from public.kalmex_request_outputs where request_id = %s', (rid,)).fetchone() == (2,)
    assert {name: (first, second) for name, (first, second) in results.items() if 'ok' not in first or 'ok' not in second} == {}
    for name in ('event', 'note', 'output', 'outcome', 'answer'):
        assert results[name][1]['ok'].get('replay') is True, (name, results[name][1])
    assert results['settle'][1]['ok']['outcome'] == 'already'
    assert (anew.get('refused'), anew.get('hint')) == ('23505', 'one answer')


# ------------------------------------------------------------------ a read, through the real client

def test_a_read_is_asked_again_three_times_inside_a_plain_callers_count(team, proxy, quick):
    """Reads: asked again on a lost connection, at most 3 times. Plant: the count removed (a 4th ask again) or 0 asks again."""
    from services.supabase_client import get_supabase
    t = team
    rid = a_message(t)
    proxy.add('drop_before', body_has('kalmex_requests'), times=3)
    with person_client(t, proxy):
        got = get_supabase().table('kalmex_requests').select('id').eq('user_id', t['ws']).eq('id', rid).execute().data
    assert [r['id'] for r in got] == [rid] and len(proxy.asks('kalmex_requests')) == 4
    proxy.reset()
    proxy.add('drop_before', body_has('kalmex_requests'), times=4)
    with person_client(t, proxy):
        with pytest.raises(httpx.TransportError):
            get_supabase().table('kalmex_requests').select('id').eq('user_id', t['ws']).eq('id', rid).execute()
    assert len(proxy.asks('kalmex_requests')) == 4                  # 1 + 3: it gave up after 3 asks again


def test_a_gateway_page_on_a_read_is_asked_again(team, proxy, quick):
    """Reads on 502, 503, 504. Plant: the status list without 503."""
    from services.supabase_client import get_supabase
    t = team
    rid = a_message(t)
    for status in (502, 503, 504):
        proxy.reset()
        proxy.add('status', body_has('kalmex_requests'), times=2, status=status)
        with person_client(t, proxy):
            got = get_supabase().table('kalmex_requests').select('id').eq('id', rid).execute().data
        assert len(got) == 1 and len(proxy.asks('kalmex_requests')) == 3, status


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
