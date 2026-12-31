"""Attacks on the fact id gate and the list cap, kept as regression tests.

  K1  a person in two businesses, signed in to B, names A's facts (business and their own personal): nothing
      opens, corrects, forgets or confirms; the reader by id and by subject reads nothing
  K2  ids of another chat or turn named as a fact id: 404, never a row
  K3  B's token straight at the reader naming A as p_user: refused, not an empty success
  K4  the reader gives every person exactly the facts the rule gives them, for every status set and every id, under the cap
  K5  an old fact in force survives a cap filled with NEWER replaced values (list, store, the conversation's facts)
  K6  the cap boundary: exactly 5,000 rows is not cut, 5,001 is cut, the count is the number read
  K7  a member's own newest personal fact is in their list while another member holds 5,001 newer personal facts
  K8  the id gate's own answer (not masked by the routes' second checks)
"""
from __future__ import annotations

import uuid

import pytest

from db.tests.test_facts_isolation import db, keep, rpc, turn, world  # noqa: F401

pytestmark = pytest.mark.isolation

STATUS_SETS = (None, ['active'], ['active', 'unconfirmed'], ['replaced'], ['active', 'unconfirmed', 'replaced'])


def _reader_ids(s, person, ws, fn, params):
    r = rpc(s, fn, {'p_user': ws, **params}, person, ws)
    assert r.status_code == 200, (fn, params, r.status_code, r.text)
    return r.json()


def test_k1_a_person_in_two_businesses_reaches_nothing_of_the_other_by_id(world):
    w = world
    s, wa, wb, x, f = w['s'], w['wa'], w['wb'], w['x'], w['f']
    with db(s) as c:
        c.execute("insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, 'admin') "
                  'on conflict do nothing', (wb, x.user_id))
    own = keep(s, x, wa, 'Remember: my locker code is 4411.', {
        'scope': 'personal', 'subject': 'pref.locker', 'label': 'Locker', 'value': '4411',
        'category': 'personal', 'quote': 'my locker code is 4411'})
    targets = {'business': (f['business'], 'bike_wash.price'), 'own personal': (own, 'pref.locker')}
    before = {}
    with db(s) as c:
        for name, (fid, _) in targets.items():
            before[name] = c.execute('select status, value from public.kalmex_stated_facts where id = %s',
                                     (fid,)).fetchone()
    reached = []
    for name, (fid, subject) in targets.items():
        # x is signed in to B (an admin there), naming a fact of A
        for path in ('', '/correct', '/forget', '/erase', '/restore', '/confirm'):
            body = {'value': 'Changed by B'} if path == '/correct' else None
            r = s.call('POST' if path else 'GET', f'/facts/{fid}{path}', x.token, wb, json=body)
            if r.status_code != 404 or r.json() != {'code': 'unavailable', 'detail': 'unavailable'}:
                reached.append((name, path or 'open', r.status_code, r.text[:200]))
        for params in ({'p_ids': [fid]}, {'p_subject': subject}, {}):
            got = [row['id'] for row in _reader_ids(s, x, wb, 'kalmex_fact_read_v3', params)]
            if fid in got:
                reached.append((name, 'reader', params))
        listed = s.call('GET', '/facts', x.token, wb).json()
        if fid in {row['id'] for row in listed.get('facts', [])}:
            reached.append((name, 'list'))
    # the same person signed in to A still opens both: the gate is about the business, not the person
    for name, (fid, _) in targets.items():
        assert s.call('GET', f'/facts/{fid}', x.token, wa).status_code == 200, name
    with db(s) as c:
        after = {name: c.execute('select status, value from public.kalmex_stated_facts where id = %s',
                                 (fid,)).fetchone() for name, (fid, _) in targets.items()}
    assert reached == []
    assert after == before


def test_k2_ids_of_a_chat_or_turn_are_not_facts(world):
    w = world
    s, a, wa, b, wb = w['s'], w['a'], w['wa'], w['b'], w['wb']
    cid, tid = turn(s, a, wa, 'A plain message')
    for person, ws in ((a, wa), (b, wb)):
        for other in (cid, tid, wa, a.user_id):
            for path in ('', '/correct', '/forget', '/erase', '/restore'):
                body = {'value': 'x'} if path == '/correct' else None
                r = s.call('POST' if path else 'GET', f'/facts/{other}{path}', person.token, ws, json=body)
                assert r.status_code == 404, (other, path, r.status_code, r.text)
                assert r.json() == {'code': 'unavailable', 'detail': 'unavailable'}
            assert _reader_ids(s, person, ws, 'kalmex_fact_read_v3', {'p_ids': [other]}) == []


def test_k3_the_reader_refuses_another_business_named_as_the_user(world):
    w = world
    s, b, wa, wb, f = w['s'], w['b'], w['wa'], w['wb'], w['f']
    for headers_ws in (wa, wb):
        for params in ({}, {'p_ids': [f['business']]}, {'p_subject': 'bike_wash.price'}):
            r = rpc(s, 'kalmex_fact_read_v3', {'p_user': wa, **params}, b, headers_ws)
            assert r.status_code != 200 or r.json() == [], (headers_ws, params, r.status_code, r.text)
            assert r.status_code in (401, 403, 400), (headers_ws, params, r.status_code, r.text)
            assert f['business'] not in r.text


def _seen(row, person, role) -> bool:
    """Who reads a fact: a business fact every member; a personal one its person, and the managers when it is shared; a
    detail told of another person its teller and the managers."""
    if row['reported']:
        return row['stated_by'] == person or role != 'member'
    return row['scope'] == 'business' or row['person_id'] == person or (row['shared'] and role != 'member')


def test_k4_the_reader_gives_every_person_what_the_rule_gives_for_every_status_and_id(world):
    from services.stated_facts import store
    from services.supabase_client import RequestAccess

    w = world
    s, wa, wb, f = w['s'], w['wa'], w['wb'], w['f']
    # a corrected fact, so a replaced value is among the rows compared
    first = keep(s, w['a'], wa, 'Remember: we open at 9.', {
        'scope': 'business', 'subject': 'hours.open', 'label': 'Opening time', 'value': '9',
        'category': 'hours', 'quote': 'we open at 9'})
    assert s.call('POST', f'/facts/{first}/correct', w['a'].token, wa, json={'value': '10'}).status_code == 200
    with db(s) as c:
        cur = c.execute("select id::text, user_id::text as ws, status, value, scope, person_id::text, stated_by::text, shared, "
                        "coalesce(unconfirmed_reason, forgotten_reason) is not distinct from 'reported' as reported "
                        'from public.kalmex_stated_facts where user_id in (%s, %s)', (wa, wb))
        rows = [dict(zip([d.name for d in cur.description], x)) for x in cur.fetchall()]
        roles = dict(c.execute('select user_id::text, role from public.workspace_members where workspace_id = %s',
                               (wa,)).fetchall())
    assert {r['id']: r['status'] for r in rows}[first] == 'replaced' and len(rows) >= 4
    named = {'a': {'business', 'shared', 'reported'}, 'd': {'business', 'shared', 'reported'}, 'x': {'business', 'reported'},
             'y': {'business', 'private', 'shared'}, 'b': set()}
    mismatches = []
    for who in ('a', 'd', 'x', 'y', 'b'):
        person = w[who]
        ws = wb if who == 'b' else wa
        role = roles.get(person.user_id, 'owner' if who in ('a', 'b') else 'member')
        mine = [r for r in rows if r['ws'] == ws and _seen(r, person.user_id, role)]
        for statuses in STATUS_SETS:
            params = {} if statuses is None else {'p_statuses': statuses}
            want = sorted((r['id'], r['status'], r['value']) for r in mine if statuses is None or r['status'] in statuses)
            got = sorted((r['id'], r['status'], r['value']) for r in _reader_ids(s, person, ws, 'kalmex_fact_read_v3', params))
            if got != want:
                mismatches.append((who, statuses, 'list', want, got))
        seen = {r['id'] for r in mine}
        if {name for name, fid in f.items() if fid in seen} != named[who]:
            mismatches.append((who, 'the four named facts', seen))
        # the store's answer for one id, and its list: the same facts, without the forgotten ones
        viewer = store.Viewer(ws, person.user_id, role)
        client = RequestAccess(person.token, ws, '/test').client()
        listed_ids = {r['id'] for r in mine if r['status'] in store.STATUSES}
        for fid in (r['id'] for r in rows):
            by_id = [r['id'] for r in _reader_ids(s, person, ws, 'kalmex_fact_read_v3', {'p_ids': [fid]})]
            if by_id != ([fid] if fid in seen else []):
                mismatches.append((who, fid, 'by id', fid in seen, by_id))
            got = store.by_ids(client, viewer, [fid])
            if (fid in listed_ids) != bool(got):
                mismatches.append((who, fid, 'store', fid in listed_ids, [g['id'] for g in got]))
        listed = store.read(client, viewer)
        if sorted(str(r['id']) for r in listed) != sorted(listed_ids) or listed.cut:
            mismatches.append((who, 'store list'))
    assert mismatches == []


def _seed(conn, ws, owner, rows_sql, params):
    conn.execute(f"""
        insert into public.kalmex_stated_facts
            (user_id, scope, person_id, subject, label, value, authority, source_kind, source_quote, stated_at,
             stated_by, stated_by_role, status, unconfirmed_reason)
        {rows_sql}""", {'ws': ws, 'owner': owner, **params})


def test_k5_an_old_fact_in_force_survives_a_cap_of_newer_replaced_values(app_stack, monkeypatch):
    from services.stated_facts import provider, store
    from services.supabase_client import RequestAccess

    s = app_stack
    a, wa = s.owner_with_workspace('Old fact, many newer corrections')
    with db(s) as conn:
        # one fact said long ago and never changed
        _seed(conn, wa, a.user_id, """
            select %(ws)s, 'business', null, 'shop.founded', 'Founded', 'In 1987', 4, 'screen', 'In 1987',
                   '2020-01-01'::timestamptz, %(owner)s, 'owner', 'active', null""", {})
        # 5,001 corrections of another thing, all NEWER than it (each correction leaves a replaced row)
        _seed(conn, wa, a.user_id, """
            select %(ws)s, 'business', null, 'daily.special', 'Daily special', 'Dish ' || n, 4, 'screen',
                   'Dish ' || n, '2025-01-01'::timestamptz + n * interval '1 minute', %(owner)s, 'owner',
                   'replaced', null
            from generate_series(1, 5001) n""", {})
        _seed(conn, wa, a.user_id, """
            select %(ws)s, 'business', null, 'daily.special', 'Daily special', 'Soup', 4, 'screen', 'Soup',
                   '2026-01-01'::timestamptz, %(owner)s, 'owner', 'active', null""", {})
        founded = conn.execute("select id::text from public.kalmex_stated_facts where user_id = %s "
                               "and subject = 'shop.founded'", (wa,)).fetchone()[0]
    monkeypatch.setattr(provider, 'mode', lambda ws: 'automatic')
    listed = s.call('GET', '/facts', a.token, wa).json()
    assert {f['value'] for f in listed['facts']} == {'In 1987', 'Soup'}
    assert listed['total'] == 2 and listed['cut'] is True
    assert s.call('GET', f'/facts/{founded}', a.token, wa).status_code == 200
    client = RequestAccess(a.token, wa, '/test').client()
    viewer = store.Viewer(wa, a.user_id, 'owner')
    rows = store.read(client, viewer)
    assert rows.cut is True and len(rows) == 5000
    assert {'In 1987', 'Soup'} <= {r['value'] for r in rows if r['status'] == 'active'}
    from db.tests.facts_read import facts_of
    assert any(r['value'] == 'In 1987' for r in facts_of(client, wa, a.user_id))


@pytest.mark.parametrize('n,cut', [(5000, False), (5001, True)])
def test_k6_the_cap_boundary(app_stack, monkeypatch, n, cut):

    s = app_stack
    a, wa = s.owner_with_workspace(f'Boundary {n}')
    with db(s) as conn:
        _seed(conn, wa, a.user_id, """
            select %(ws)s, 'business', null, 'item.' || g, 'Item ' || g, 'V', 4, 'screen', 'V',
                   '2025-01-01'::timestamptz + g * interval '1 second', %(owner)s, 'owner', 'active', null
            from generate_series(1, %(n)s) g""", {'n': n})
    listed = s.call('GET', '/facts', a.token, wa).json()
    assert (listed['total'], listed['cut']) == (5000, cut)
    labels = {f['label'] for f in s.call('GET', '/facts?limit=1000&offset=4000', a.token, wa).json()['facts']}
    # the newest is always kept; when cut, the oldest is the one dropped
    with db(s) as conn:
        newest = conn.execute("select id::text from public.kalmex_stated_facts where user_id = %s "
                              "order by stated_at desc limit 1", (wa,)).fetchone()[0]
    assert s.call('GET', f'/facts/{newest}', a.token, wa).status_code == 200
    all_labels = set()
    for off in range(0, 5000, 1000):
        all_labels |= {f['label'] for f in s.call('GET', f'/facts?limit=1000&offset={off}', a.token, wa)
                       .json()['facts']}
    assert f'Item {n}' in all_labels
    assert ('Item 1' in all_labels) == (not cut)
    assert labels


def test_k7_a_members_own_newest_fact_is_kept_when_another_member_fills_the_cap(app_stack, monkeypatch):

    s = app_stack
    a, wa = s.owner_with_workspace('Two members')
    x, y = s.sign_up(), s.sign_up()
    with db(s) as conn:
        for p in (x, y):
            conn.execute("insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, "
                         "'member')", (wa, p.user_id))
        # y: 5,001 personal facts in force, all newer than x's
        _seed(conn, wa, a.user_id, """
            select %(ws)s, 'personal', %(y)s, 'y.thing.' || g, 'Y thing ' || g, 'Y', 2, 'screen', 'Y',
                   '2026-01-01'::timestamptz + g * interval '1 second', %(y)s, 'member', 'active', null
            from generate_series(1, 5001) g""", {'y': y.user_id})
        _seed(conn, wa, a.user_id, """
            select %(ws)s, 'personal', %(x)s, 'x.locker', 'X locker', '12', 2, 'screen', '12',
                   '2025-06-01'::timestamptz, %(x)s, 'member', 'active', null""", {'x': x.user_id})
        mine = conn.execute("select id::text from public.kalmex_stated_facts where user_id = %s "
                            "and subject = 'x.locker'", (wa,)).fetchone()[0]
    listed = s.call('GET', '/facts', x.token, wa).json()
    assert [f['id'] for f in listed['facts']] == [mine] and listed['cut'] is False
    assert s.call('GET', f'/facts/{mine}', x.token, wa).status_code == 200
    # y's own list is cut (5,001 of theirs) and says so
    ylisted = s.call('GET', '/facts', y.token, wa).json()
    assert ylisted['cut'] is True and ylisted['total'] == 5000
    assert mine not in {f['id'] for f in ylisted['facts']}


def test_k8_the_id_gate_itself_answers_by_the_business_named(world):
    """The gate's own answer, not masked by the routes' second checks: B (and a member naming another member's
    private fact) is told 'no'; the owner of the fact is told 'yes'."""
    from services.auth import object_exists

    w = world
    s, a, b, x, wa, wb, f = w['s'], w['a'], w['b'], w['x'], w['wa'], w['wb'], w['f']
    assert object_exists(a.token, wa, 'kalmex_stated_facts', f['business']) is True
    assert object_exists(b.token, wb, 'kalmex_stated_facts', f['business']) is False
    assert object_exists(x.token, wa, 'kalmex_stated_facts', f['private']) is False
    assert object_exists(a.token, wa, 'kalmex_stated_facts', str(uuid.uuid4())) is False
