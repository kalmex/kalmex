"""A mailbox or a calendar that refuses or is away for a moment: what is tried all the same, what is renewed, and what the card and the chat say. Real routes, real
database, a Google stand-in."""
from __future__ import annotations

import httpx
import pytest

from db.tests.test_connections import closed_network, google  # noqa: F401
from db.tests.test_mail_send_db import fault
from db.tests.test_mind_db import chat, decide, say, sql
from db.tests.test_mind_doors_db import a_new_minute as a_new_minute  # noqa: PLC0414 - every test starts a new minute
from db.tests.test_mind_doors_db import cards, gone, mine, put, tool
from db.tests.test_mind_doors_db import w as w  # noqa: PLC0414 - module-scoped fixture

MAIL = {'to': ['zed@example.com'], 'text': 'We open at 9'}


@pytest.fixture
def well_again(w):
    yield
    sql(w, "update public.kalmex_connections set status = 'connected', failures = 0, status_reason = null, status_detail = null where user_id = %s", w['ws'])


def connection(w):
    return dict(sql(w, 'select account_name, status from public.kalmex_connections where user_id = %s', w['ws']))


def test_one_moment_without_an_answer_is_one_failure_however_many_calls_it_met(w, monkeypatch, well_again):
    real = httpx.AsyncClient.request

    async def away(client, method, url, **kw):
        return httpx.Response(503, json={}) if '/gmail/v1/' in str(url) else await real(client, method, url, **kw)
    cid = chat(w)
    rid = say(w, cid, 'Hello')
    with mine(w, cid, rid) as ctx, monkeypatch.context() as m:
        m.setattr(httpx.AsyncClient, 'request', away)
        got = tool(ctx, 'search_mail', query='order')
    assert 'could not reach Google' in got['error'] and 'not known why' not in got['error'], got
    assert sql(w, 'select distinct failures from public.kalmex_connections where user_id = %s', w['ws']) == [(1,)]


def test_a_mailbox_that_was_away_is_tried_and_one_that_is_lost_says_so(w, well_again):
    cid, before = chat(w), gone(w)
    rid = say(w, cid, 'Hello')
    aid = put(w, cid, rid)
    sql(w, "update public.kalmex_connections set status = 'error', failures = 3, status_reason = 'provider_unavailable' where user_id = %s", w['ws'])
    assert decide(w, aid, 'approve').json()['state'] == 'done' and gone(w) == before + 1
    aid = put(w, cid, rid)                                  # and a new one is asked for while the account still shows its problem
    sql(w, "update public.kalmex_connections set status = 'needs_reconnect', status_reason = 'unauthorized' where user_id = %s", w['ws'])
    got = decide(w, aid, 'approve').json()
    assert got['state'] == 'failed' and gone(w) == before + 1
    assert got['result']['text'].startswith('Your Google connection "') and got['result']['text'].endswith(', so nothing was sent. Reconnect it in Connections.'), got['result']
    with mine(w, cid, rid, 'write to zed@example.com') as ctx:
        said = tool(ctx, 'send_draft', **MAIL, subject='No way out')['not_sent']
        assert 'needs reconnecting' in said and 'nothing was sent' in said


@pytest.mark.parametrize('times', [1, 2])
def test_a_key_refused_at_the_sending_is_renewed_once_and_then_the_account_is_lost(w, well_again, times):
    cid, before = chat(w), gone(w)
    aid = put(w, cid, say(w, cid, 'Hello'))
    box = next(f['value'] for f in cards(w, cid)[aid]['fields'] if f['key'] == 'from')
    fault(w['g'], box, 'refuse', status=401, count=times)
    try:
        got = decide(w, aid, 'approve').json()
    finally:
        w['g'].admin('POST', 'send-fault', json={'email': box, 'clear': True})
    if times == 1:
        assert got['state'] == 'done' and gone(w) == before + 1 and connection(w)[box] == 'connected'
    else:
        assert got['state'] == 'failed' and gone(w) == before and connection(w)[box] == 'needs_reconnect'
        assert 'needs reconnecting' in got['result']['text'] and 'did not answer' not in got['result']['text']


def test_a_calendar_entry_that_was_refused_is_not_called_a_calendar_that_was_not_read(w, monkeypatch, well_again):
    real = httpx.AsyncClient.request

    async def refuses(client, method, url, **kw):
        return httpx.Response(403, json={}) if method == 'POST' and str(url).endswith('/events') else await real(client, method, url, **kw)
    cid = chat(w)
    aid = put(w, cid, say(w, cid, 'Hello'), 'add_calendar_block', 'block it', title='No', start='2027-04-06 10:00', end='2027-04-06 11:00', to=None, subject=None, text=None)
    with monkeypatch.context() as m:
        m.setattr(httpx.AsyncClient, 'request', refuses)
        got = decide(w, aid, 'approve').json()
    assert got['state'] == 'failed' and ', so nothing was added. ' in got['result']['text']
    assert not any(word in got['result']['text'] for word in ('read your calendar', 'empty')), got['result']
