"""A chat over the backend's own address and its rows in the database, for the tests of the conversation. Not a test file."""
from __future__ import annotations

import time

import psycopg
from psycopg.rows import dict_row


def wait_for(fn, seconds: float, every: float = 0.1):
    """fn() until it gives something truthy, at most `seconds`; the last value otherwise."""
    end = time.time() + seconds
    value = fn()
    while not value and time.time() < end:
        time.sleep(every)
        value = fn()
    return value


def headers(person, ws):
    return {'Authorization': f'Bearer {person.token}', 'X-Kalmex-Workspace': ws}


def api(w, method, path, person=None, ws=None, **kw):
    return w['api'].request(method, path, headers=headers(person or w['owner'], ws or w['ws']), **kw)


def db(w):
    return psycopg.connect(w['s'].stack.dsn(), autocommit=True, row_factory=dict_row)


def new_chat(w, person=None) -> str:
    r = api(w, 'POST', '/brain/v2/chats', person)
    assert r.status_code == 201, r.text
    return r.json()['conversation_id']


def events(w, rid, type_=None) -> list[dict]:
    with db(w) as c:
        rows = c.execute('select seq, type, data, created_at from public.kalmex_request_events '
                         'where request_id = %s order by seq', (rid,)).fetchall()
    return [r for r in rows if type_ is None or r['type'] == type_]


def request_row(w, rid) -> dict:
    with db(w) as c:
        return c.execute('select * from public.kalmex_requests where id = %s', (rid,)).fetchone()


def answers(w, rid) -> list[dict]:
    with db(w) as c:
        return c.execute('select * from public.kalmex_request_answers where request_id = %s', (rid,)).fetchall()
