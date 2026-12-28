"""S123 - LIVE-L1 (S18 - LIVE-CHANNEL-DESIGN, slice L1), cases 5 and 6: who reads and who writes a note, on a database
built with every migration in the real order, through PostgREST with each person's own token.

    case 5   rights: member B, with his own token through the data API, sees only his own notes (none of the owner's,
             even when he names the owner); the marks, the kinds and the sources are not readable at all; anon sees
             nothing; another business's owner sees nothing; the generated negative suite lists the table and the purge
    case 6   one writer: insert, update and delete on notes and marks by `authenticated` and by `service_role` (in SQL
             and through the data API with the server's key) are refused
"""
from __future__ import annotations

import json
import uuid

import httpx
import psycopg
import pytest

from db.tests.test_registry_costs_rights import new_chat
from db.tests.test_request_record import as_person, begin, db, rest, team  # noqa: F401

PRIVATE = ('kalmex_private.live_marks', 'kalmex_private.live_kinds', 'kalmex_private.live_sources')


@pytest.fixture(scope='module')
def world(team):
    t = team
    s = t['s']
    a_chat, b_chat = new_chat(s, t['owner'], t['ws']), new_chat(s, t['member'], t['ws'])
    with db(s) as c:
        begin(c, t['owner'], t['ws'], a_chat, 'The owner asks in private')
        begin(c, t['member'], t['ws'], b_chat, 'The member asks in private')
        begin(c, t['other'], t['other_ws'], new_chat(s, t['other'], t['other_ws']), 'Another business asks')
        counts = dict(c.execute('select person_id::text, count(*) from public.kalmex_live_notes where user_id = %s '
                                'group by 1', (t['ws'],)).fetchall())
    assert counts.get(t['owner'].user_id) and counts.get(t['member'].user_id)
    return {**t, 'a_chat': a_chat, 'b_chat': b_chat, 'counts': counts}


def service(s, method, path, **kw):
    return httpx.request(method, f'{s.stack.url}/rest/v1/{path}', headers={
        'apikey': s.stack.service_key, 'Authorization': f'Bearer {s.stack.service_key}',
        'Content-Type': 'application/json', 'Prefer': 'return=representation'}, timeout=30, **kw)


# ------------------------------------------------------------------ case 5: rights

def test_case5_a_member_reads_only_his_own_notes_and_no_mark(world):
    t = world
    s, ws, a, b = t['s'], t['ws'], t['owner'], t['member']
    got = rest(s, b, ws, 'kalmex_live_notes?select=person_id,seq,kind,ref,chat&limit=10000')
    assert got.status_code == 200, got.text[:300]
    rows = got.json()
    assert rows and {r['person_id'] for r in rows} == {b.user_id}
    assert len(rows) == t['counts'][b.user_id]
    assert all(r['chat'] != t['a_chat'] for r in rows)
    named = rest(s, b, ws, f'kalmex_live_notes?person_id=eq.{a.user_id}&select=seq')
    assert named.status_code == 200 and named.json() == []
    # the owner likewise reads only the owner's
    own = rest(s, a, ws, 'kalmex_live_notes?select=person_id&limit=10000').json()
    assert own and {r['person_id'] for r in own} == {a.user_id}
    # another business's owner, in his own business and naming this one
    other = rest(s, t['other'], t['other_ws'], f'kalmex_live_notes?user_id=eq.{ws}&select=seq')
    assert other.status_code == 200 and other.json() == []
    wrong = rest(s, t['other'], ws, 'kalmex_live_notes?select=seq')
    assert wrong.status_code in (401, 403) or wrong.json() == [], wrong.text[:200]
    # anon: the public key alone
    anon = httpx.get(f'{s.stack.url}/rest/v1/kalmex_live_notes?select=seq', headers={'apikey': s.stack.anon_key},
                     timeout=30)
    assert anon.status_code in (401, 403) or anon.json() == [], anon.text[:200]
    # marks, kinds and sources: not in the data API, and refused to a signed-in person in SQL
    for name in ('live_marks', 'live_kinds', 'live_sources'):
        r = rest(s, b, ws, f'{name}?select=*')
        assert r.status_code in (401, 403, 404), (name, r.status_code, r.text[:200])
    with db(s) as c:
        for table in PRIVATE:
            for who in (a, b):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with as_person(c, who, ws):
                        c.execute(f'select count(*) from {table}').fetchone()
        # the same row rule in SQL: B's own notes only
        with as_person(c, b, ws):
            people = {r[0] for r in c.execute('select distinct person_id::text from public.kalmex_live_notes').fetchall()}
        assert people == {b.user_id}


def test_case5_the_generated_negative_suite_lists_the_table_and_the_purge(world):
    from db.tests.seed import Plan
    from db.tools.function_guards import server_only_functions
    with db(world['s']) as c:
        assert 'kalmex_live_notes' in Plan.read(c).tables
        assert c.execute("select has_function_privilege('authenticated', 'public.kalmex_live_notes_purge(integer)', "
                         "'execute')").fetchone()[0] is False
    assert 'kalmex_live_notes_purge' in server_only_functions()


# ------------------------------------------------------------------ case 6: one writer

WRITES = (
    ("insert into public.kalmex_live_notes (user_id, person_id, seq, kind) values (%s, %s, 999999, 'work.items')", 2),
    ('update public.kalmex_live_notes set seq = seq + 1000000 where user_id = %s and person_id = %s', 2),
    ('delete from public.kalmex_live_notes where user_id = %s and person_id = %s', 2),
    ('insert into kalmex_private.live_marks (user_id, person_id, seq) values (%s, %s, 999999)', 2),
    ('update kalmex_private.live_marks set seq = 1 where user_id = %s and person_id = %s', 2),
    ('delete from kalmex_private.live_marks where user_id = %s and person_id = %s', 2),
)


def test_case6_no_role_writes_a_note_or_a_mark(world):
    t = world
    s, ws, a, b = t['s'], t['ws'], t['owner'], t['member']
    with db(s) as c:
        before = c.execute('select count(*), coalesce(sum(seq), 0) from public.kalmex_live_notes where user_id = %s',
                           (ws,)).fetchone()
        marks = c.execute('select count(*), coalesce(sum(seq), 0) from kalmex_private.live_marks where user_id = %s',
                          (ws,)).fetchone()
        refused = 0
        for sql, _ in WRITES:
            for who in (a, b):                       # the signed-in role, as the owner and as a member
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with as_person(c, who, ws):
                        c.execute(sql, (ws, who.user_id))
                refused += 1
            with pytest.raises(psycopg.errors.InsufficientPrivilege):     # the server's role
                with c.transaction():
                    c.execute('set local role service_role')
                    c.execute(sql, (ws, a.user_id))
            refused += 1
        assert refused == len(WRITES) * 3
    # through the data API: each person's token and the server's key
    row = {'user_id': ws, 'person_id': b.user_id, 'seq': 999999, 'kind': 'actions.waiting', 'ref': str(uuid.uuid4()),
           'chat': t['b_chat']}
    for who in (a, b):
        r = rest(s, who, ws, 'kalmex_live_notes', method='POST', content=json.dumps(row))
        assert r.status_code in (401, 403), r.text[:200]
        r = rest(s, who, ws, f'kalmex_live_notes?person_id=eq.{who.user_id}', method='PATCH',
                 content=json.dumps({'kind': 'actions.waiting'}))
        assert r.status_code in (401, 403) or r.json() == [], r.text[:200]
        r = rest(s, who, ws, f'kalmex_live_notes?person_id=eq.{who.user_id}', method='DELETE')
        assert r.status_code in (401, 403) or r.json() == [], r.text[:200]
    for method, path, body in (('POST', 'kalmex_live_notes', row),
                               ('PATCH', f'kalmex_live_notes?user_id=eq.{ws}', {'kind': 'actions.waiting'}),
                               ('DELETE', f'kalmex_live_notes?user_id=eq.{ws}', None)):
        r = service(s, method, path, **({'content': json.dumps(body)} if body else {}))
        assert r.status_code in (401, 403), (method, r.status_code, r.text[:200])
    with db(s) as c:
        assert c.execute('select count(*), coalesce(sum(seq), 0) from public.kalmex_live_notes where user_id = %s',
                         (ws,)).fetchone() == before
        assert c.execute('select count(*), coalesce(sum(seq), 0) from kalmex_private.live_marks where user_id = %s',
                         (ws,)).fetchone() == marks
