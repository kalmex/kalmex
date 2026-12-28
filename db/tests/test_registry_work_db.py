"""A change of the monthly cap writes one costs.cap note per member (business-wide: no chat), and the
             ledger's own "notified this month" mark writes none (the migration 20261125120000_live_cap_note.sql)
"""
from __future__ import annotations

import json
import threading
import uuid
from decimal import Decimal

import psycopg
import pytest

from db.tests.test_b4_fix1_db import starts_on_its_own
from db.tests.test_b4_planner_db import proposed_item
from db.tests.test_registry_costs_rights import client_of, put
from db.tests.test_request_record import (as_person, call, db, delegate, engine, new_chat, team,  # noqa: F401
                                          work_answer)


def quick_item(c, person, ws, cid, title):
    rid = str(uuid.uuid4())
    with as_person(c, person, ws):
        call(c, 'kalmex_request_begin', ws, cid, rid, f'Please do {title}', None, None)
    got = delegate(c, person, ws, rid, title=title, kind='quick', executor='inline')
    with starts_on_its_own(c, ws):
        engine(c, ws, got['work_item_id'], {'state': 'running'})
    return str(got['work_item_id']), rid


def jobs(s, person, ws):
    r = s.call('GET', '/background/jobs', person.token, ws)
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture(scope='module')
def work(team):
    t = team
    s, ws = t['s'], t['ws']
    shared_chat = new_chat(s, t['owner'], ws)
    with db(s) as c:
        mine, mine_rid = quick_item(c, t['owner'], ws, t['owner_chat'], 'Solar tenders')
        theirs, theirs_rid = quick_item(c, t['member'], ws, t['member_chat'], 'Member study')
        shared, _ = quick_item(c, t['owner'], ws, shared_chat, 'Shared report')
        c.execute('update public.kalmex_chat_directory set shared_at = now() where id = %s', (shared_chat,))
        put(c, ws, f'turn:{mine_rid}', '0.00412')                                    # the reply's own part
        put(c, ws, f'turn:{mine_rid}', '0.25', part='work', model='claude-opus-5-5', feature='work.do')
        put(c, ws, f'turn:{mine_rid}', '0.125', part='work', feature='work.do', basis='estimated')
        put(c, ws, f'turn:{mine_rid}', None, part='work', feature='work.do', status='reserved')
        put(c, ws, f'turn:{theirs_rid}', '0.5', part='work', feature='work.do')
        # the engine's own meter says something else (it only grows: the item's rule)
        c.execute('update public.kalmex_work_items set spent_usd = 9.99 where id = any(%s)', ([mine, theirs],))
        numbers = dict(c.execute('select id::text, item_number from public.kalmex_work_items where id = any(%s)',
                                 ([mine, theirs, shared],)).fetchall())
    return {**t, 'mine': mine, 'mine_rid': mine_rid, 'theirs': theirs, 'shared': shared, 'shared_chat': shared_chat,
            'numbers': numbers}


def row_of(got, wid):
    return next((r for r in got['items'] if r.get('work_item_id') == wid), None)


@pytest.mark.parametrize('who', ['owner', 'admin', 'member'])
def test_work_rpc_blind_rows_hold_no_private_fields(work, who):
    t = work
    client = client_of(t, t[who])
    args = {'p_user': t['ws']}
    overview = client.rpc('kalmex_work_registry_v2', {**args, 'p_states': None, 'p_limit': 50}).execute().data
    if who == 'member':
        assert all(row['readable'] for row in overview['items'])
        return
    safe = {'state', 'stopping', 'kind', 'readable', 'created_at', 'started_at', 'finished_at'}
    for rows, allowed in ((overview['items'], safe),):
        blind = [row for row in rows if not row['readable']]
        assert blind and all(set(row) <= allowed for row in blind), blind
        assert all('spent_usd' not in row for row in rows)


@pytest.mark.parametrize(('name', 'params'), [
    ('kalmex_work_registry_v2', {'p_states': None, 'p_limit': 50}),
    ('kalmex_work_registry_for_model_v2', {'p_states': None, 'p_limit': 50}),
    ('kalmex_work_settled_charges', {'p_requests': []}),
])
def test_work_registry_rpc_refuses_another_workspace(work, name, params):
    t = work
    import httpx
    got = httpx.post(f"{t['s'].stack.url}/rest/v1/rpc/{name}",
                     headers={'apikey': t['s'].stack.anon_key, 'Authorization': f"Bearer {t['other'].token}",
                              'X-Kalmex-Workspace': t['other_ws']},
                     json={'p_user': t['ws'], **params}, timeout=10)
    assert got.status_code == 403, got.text


@pytest.mark.parametrize('who', ['owner', 'admin', 'member'])
def test_settled_work_rpc_omits_unreadable_requests(work, who):
    with db(work['s']) as c:
        member_request, = c.execute('select request_id from public.kalmex_work_items where id = %s',
                                     (work['theirs'],)).fetchone()
    ids = [work['mine_rid'], str(member_request)]
    rows = client_of(work, work[who]).rpc('kalmex_work_settled_charges', {
        'p_user': work['ws'], 'p_requests': ids,
    }).execute().data
    expected = {'owner': {ids[0]}, 'admin': set(), 'member': {ids[1]}}
    assert set(rows) == expected[who]


@pytest.mark.needs_source('supabase/migrations/20261023000300_workspace_function_guards.sql')
@pytest.mark.parametrize('number', [35, 33, 34])
def test_registry_and_cap_have_generated_workspace_guards(work, number):
    from db.tools import function_guards

    part = function_guards.part_numbered(number)
    assert function_guards.build(work['s'].stack.dsn(), part) == function_guards.without_retired(
        part.out.read_text(encoding='utf-8'))


def test_case7_another_business_sees_none_of_it(work):
    t = work
    assert t['s'].call('GET', '/background/jobs', t['other'].token, t['ws']).status_code in (403, 404)
    got = jobs(t['s'], t['other'], t['other_ws'])
    assert t['mine'] not in json.dumps(got) and t['theirs'] not in json.dumps(got) and not got['items']


# ------------------------------------------------------------------ case 5: the deck

# ------------------------------------------------------------------ the cap's note

def test_the_cap_change_writes_one_business_note_per_member_and_the_notified_mark_none(work):
    t = work
    s, ws = t['s'], t['ws']

    from collections import Counter

    def cap_notes(c):
        return c.execute("select person_id::text, ref::text, chat from public.kalmex_live_notes where user_id = %s and "
                         "kind = 'costs.cap'", (ws,)).fetchall()
    with db(s) as c:
        before = Counter(g[0] for g in cap_notes(c))
    r = s.call('PUT', '/usage/cap', t['owner'].token, ws, json={'monthly_cap_usd': 321})
    assert r.status_code == 200, r.text
    people = {p.user_id for p in (t['owner'], t['admin'], t['member'])}
    with db(s) as c:
        got = cap_notes(c)
        after = Counter(g[0] for g in got)
        assert {p: after[p] - before[p] for p in people} == {p: 1 for p in people} and set(after) == people
        assert all(ref is None and chat is None for _, ref, chat in got)
        saved = c.execute("select updated_at from public.kalmex_spend_caps where user_id = %s", (ws,)).fetchone()
        same = s.call('PUT', '/usage/cap', t['owner'].token, ws, json={'monthly_cap_usd': 321.001})
        assert same.status_code == 200, same.text
        assert c.execute("select updated_at from public.kalmex_spend_caps where user_id = %s", (ws,)).fetchone() == saved
        assert Counter(g[0] for g in cap_notes(c)) == after
        c.execute("update public.kalmex_spend_caps set notified_period = date_trunc('month', now())::date where user_id = %s",
                  (ws,))
        assert Counter(g[0] for g in cap_notes(c)) == after
    # a member's own data API read of their notes sees theirs only
    import httpx
    mine = httpx.get(f"{s.stack.url}/rest/v1/kalmex_live_notes", params={'select': 'person_id,kind', 'kind': 'eq.costs.cap'},
                     headers={'apikey': s.stack.anon_key, 'Authorization': f"Bearer {t['member'].token}",
                              'X-Kalmex-Workspace': ws}, timeout=30)
    assert mine.status_code == 200 and {x['person_id'] for x in mine.json()} == {t['member'].user_id}


def test_a_saved_and_a_removed_key_write_one_note_per_member_and_an_account_token_none(work):
    """Every open window reads its AI again within seconds when a key changes on any device (connections.keys)."""
    t = work
    s, ws = t['s'], t['ws']
    people = sorted(p.user_id for p in (t['owner'], t['admin'], t['member']))

    def new_notes(c, change):
        seen = {str(p): n for p, n in c.execute('select person_id, seq from kalmex_private.live_marks where user_id = %s', (ws,)).fetchall()}
        change()
        rows = c.execute("select person_id::text, seq, ref, chat from public.kalmex_live_notes where user_id = %s and "
                         "kind = 'connections.keys'", (ws,)).fetchall()
        assert all(ref is None and chat is None for _, _, ref, chat in rows)
        return sorted(p for p, n, _, _ in rows if n > seen.get(p, 0))
    with db(s) as c:
        assert new_notes(c, lambda: s.call('PUT', '/workspace/connections', t['owner'].token, ws, json={
            'values': {'OPENAI_API_KEY': 'fake-openai-key-for-tests'}}).raise_for_status()) == people
        assert new_notes(c, lambda: c.execute(
            "insert into public.workspace_secrets (user_id, name, ciphertext, nonce, key_id) values (%s, 'conn:x:access', 'c', 'n', 'k')",
            (ws,))) == []
        assert new_notes(c, lambda: c.execute("delete from public.workspace_secrets where user_id = %s and name like 'conn:%%'", (ws,))) == []
        assert new_notes(c, lambda: s.call('DELETE', '/workspace/connections/OPENAI_API_KEY', t['owner'].token, ws).raise_for_status()) == people
