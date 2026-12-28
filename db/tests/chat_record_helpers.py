from __future__ import annotations


import psycopg
from psycopg.rows import dict_row

from db.tests.planner_fakes import EVENT_WHOLE, wait_for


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
        rows = c.execute(f'select seq, type, {EVENT_WHOLE} as data, created_at from public.kalmex_request_events e '
                         'where request_id = %s order by seq', (rid,)).fetchall()
    return [r for r in rows if type_ is None or r['type'] == type_]


def first(w, rid, type_, pred=None, seconds=10.0):
    return wait_for(lambda: next((e for e in events(w, rid, type_) if pred is None or pred(e['data'])), None), seconds)


def item(w, rid) -> dict | None:
    with db(w) as c:
        return c.execute('select * from public.kalmex_work_items where request_id = %s', (rid,)).fetchone()


def request_row(w, rid) -> dict:
    with db(w) as c:
        return c.execute('select * from public.kalmex_requests where id = %s', (rid,)).fetchone()


def answers(w, rid) -> list[dict]:
    with db(w) as c:
        return c.execute('select * from public.kalmex_request_answers where request_id = %s', (rid,)).fetchall()
