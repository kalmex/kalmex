"""Attacks on the registry's charge reads; the `zero` tests assert what each read answers.

    forge     a signed-in person (the chat's author, a member, another business) tries to write `request.charged`, the
              price of an answer, through every function and table path they can reach
    rights    a read of the charges (one reply, one chat, a period, the Usage window's own) or the charge route reaching
              another person's or business's rows
    zero      nothing settled is never shown as a figure of 0: a reply, a chat or a period whose charges are all open
              answers `recorded: false, why: open` in every read, the price mark and its route; the owner's business
              figures count the open charges of the whole business (kalmex_usage_open_charges, owners and admins)
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import httpx
import psycopg
import pytest
from postgrest.exceptions import APIError

from db.tests.message_writer import role_request
from db.tests.test_begin_trip_db import _as
from db.tests.test_request_record import as_person, begin, call, card_event, db, team, waiting_card  # noqa: F401
from db.tests.test_registry_costs_rights import client_of, new_chat, put

CHARGED = {'cost_usd': 0.0, 'total_usd': 0.0, 'basis': 'measured', 'open': 0, 'charges': 1, 'parts': [],
           'models': [{'part': 'conversation', 'provider': 'anthropic', 'model': 'forged', 'cost_usd': 0.0}]}


def new_id() -> str:
    """The writer's own id of an event."""
    return str(uuid.uuid4())


def sqlstate(fn):
    try:
        fn()
    except psycopg.Error as exc:
        return exc.sqlstate
    return None


def events(c, rid):
    return c.execute("select count(*) from public.kalmex_request_events where request_id = %s and type = 'request.charged'",
                     (rid,)).fetchone()[0]


def rest(s, person, ws, path, method='GET', **kw):
    return httpx.request(method, f'{s.stack.url}/rest/v1/{path}', headers={
        'apikey': s.stack.anon_key, 'Content-Type': 'application/json', 'Prefer': 'return=representation',
        'Authorization': f'Bearer {person.token}', 'X-Kalmex-Workspace': ws}, timeout=30, **kw)


@pytest.fixture(scope='module')
def world(team):
    t = team
    with db(t['s']) as c:
        rid, lease, cid, _ = role_request(c, t, cid=t['owner_chat'])          # the server's writer holds the lease
        other_rid, other_lease, _, _ = role_request(c, t, cid=t['owner_chat'])
    return {**t, 'rid': rid, 'lease': lease, 'cid': cid, 'other_rid': other_rid, 'other_lease': other_lease}


# ------------------------------------------------------------------ inventory: who can reach an event writer

def test_inventory_every_function_a_person_can_call_that_appends_an_event(world):
    t = world
    with db(t['s']) as c:
        writers = [r[0] for r in c.execute(
            "select p.oid::regprocedure::text from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
            "where n.nspname = 'kalmex_private' and (p.prosrc ilike '%%request_event_append%%' "
            "or p.prosrc ilike '%%insert into public.kalmex_request_events%%')").fetchall()]
        callable_public = [r[0] for r in c.execute(
            "select p.oid::regprocedure::text from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
            "where n.nspname = 'public' and has_function_privilege('authenticated', p.oid, 'execute')").fetchall()]
        # what kalmex_request_note_v2 takes from a person: only request.charged, and only with the lease
        front_begin = c.execute("select has_function_privilege('authenticated', p.oid, 'execute') from pg_proc p "
                                "join pg_namespace n on n.oid = p.pronamespace where n.nspname = 'public' "
                                "and p.proname = 'kalmex_front_begin'").fetchall()
        priv_types = {r[0]: r[1] for r in c.execute(
            "select p.proname, p.prosrc from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
            "where n.nspname = 'kalmex_private' and p.prosrc ilike '%%request_event_append%%'").fetchall()}
        # every private writer whose body could write a note type from a caller-chosen p_type
        free_type = sorted(name for name, src in priv_types.items()
                           if 'p_type' in src and name not in ('kalmex_request_note_v2', 'request_event_append'))
        grants_table = c.execute(
            "select privilege_type from information_schema.role_table_grants where table_schema = 'public' "
            "and table_name = 'kalmex_request_events' and grantee in ('authenticated', 'anon') order by 1").fetchall()
        lease_grants = c.execute(
            "select privilege_type from information_schema.role_table_grants where table_schema = 'kalmex_private' "
            "and table_name = 'front_leases' and grantee in ('authenticated', 'anon', 'public')").fetchall()
        lease_views = c.execute(
            "select table_schema || '.' || table_name from information_schema.views where view_definition ilike "
            "'%%front_leases%%'").fetchall()
    print('\nINVENTORY private writers:', writers)
    print('INVENTORY public callable by authenticated (count):', len(callable_public))
    print('INVENTORY front_begin executable by authenticated:', front_begin)
    print('INVENTORY private writers taking a free p_type:', free_type)
    print('INVENTORY kalmex_request_events grants to authenticated/anon:', grants_table)
    print('INVENTORY front_leases grants:', lease_grants, 'views over it:', lease_views)
    assert all(not x[0] for x in front_begin), 'a person cannot start a lease of their own'
    assert not lease_grants and not lease_views


# ------------------------------------------------------------------ forge: the chat's own author

def test_forge_as_the_author_through_every_reachable_path(world):
    t = world
    rid, cid, ws = t['rid'], t['cid'], t['ws']
    with db(t['s']) as c:
        before = events(c, rid)
        # 1. the one event a person writes themselves (a card's) is never a price
        card = waiting_card(c, ws, cid, t['owner'], rid)
        assert sqlstate(lambda: _as(c, t, *card_event(ws, card, 'request.charged', **CHARGED))) == '22023'
        # 2. the note writer with no lease, a made-up lease, the lease of another request
        assert sqlstate(lambda: _as(c, t, 'kalmex_request_note_v2', ws, rid, None, 'request.charged', CHARGED,
                                    new_id())) == '22023'
        assert sqlstate(lambda: _as(c, t, 'kalmex_request_note_v2', ws, rid, str(uuid.uuid4()), 'request.charged',
                                    CHARGED, new_id())) == '55000'
        assert sqlstate(lambda: _as(c, t, 'kalmex_request_note_v2', ws, rid, t['other_lease'], 'request.charged',
                                    CHARGED, new_id())) == '55000', "another request's lease"
        # 3. the server's begin trip (which hands out a lease) is not the person's
        assert sqlstate(lambda: _as(c, t, 'kalmex_front_begin', ws, cid, str(uuid.uuid4()), 'x', None, None, None,
                                    'h9', str(t['owner'].user_id), '150')) == '42501'
        # 4. the lease table itself
        def read_lease():
            with c.transaction(), as_person(c, t['owner'], ws):
                c.execute('select token from kalmex_private.front_leases').fetchall()
        assert sqlstate(read_lease) == '42501'
        # 5. the event table directly, as SQL with the person's grants
        def insert():
            with c.transaction(), as_person(c, t['owner'], ws):
                c.execute("insert into public.kalmex_request_events (user_id, conversation_id, request_id, seq, type, "
                          "data) values (%s, %s, %s, 999999, 'request.charged', %s)", (ws, cid, rid, json.dumps(CHARGED)))
        assert sqlstate(insert) == '42501'
        # 6. change an existing event into a note
        def update():
            with c.transaction(), as_person(c, t['owner'], ws):
                return c.execute("update public.kalmex_request_events set type = 'request.charged', data = %s "
                                 "where request_id = %s returning seq", (json.dumps(CHARGED), rid)).fetchall()
        got = sqlstate(update)
        assert got in ('42501', None)
        assert events(c, rid) == before
    # 7. the data API: insert, update, and the guarded RPC
    s = t['s']
    r = rest(s, t['owner'], ws, 'kalmex_request_events', 'POST', json={
        'user_id': ws, 'conversation_id': cid, 'request_id': rid, 'seq': 999998, 'type': 'request.charged',
        'data': CHARGED})
    assert r.status_code in (401, 403), r.text
    r = rest(s, t['owner'], ws, f'kalmex_request_events?request_id=eq.{rid}', 'PATCH', json={'data': {}})
    assert r.status_code in (401, 403) or r.json() == [], r.text
    r = rest(s, t['owner'], ws, 'rpc/kalmex_request_note_v2', 'POST', json={
        'p_user': ws, 'p_request': rid, 'p_lease': str(uuid.uuid4()), 'p_type': 'request.charged', 'p_data': CHARGED,
        'p_event_id': new_id()})
    assert r.status_code >= 400 and 'PGRST202' not in r.text, r.text
    r = rest(s, t['owner'], ws, 'rpc/kalmex_mind_action_event', 'POST', json={
        'p_user': ws, 'p_action': card, 'p_type': 'request.charged', 'p_data': {**CHARGED, 'action_id': card},
        'p_event_id': new_id()})
    assert r.status_code >= 400 and 'PGRST202' not in r.text, r.text
    r = rest(s, t['owner'], ws, 'rpc/kalmex_front_begin', 'POST', json={
        'p_user': ws, 'p_conversation': cid, 'p_request': str(uuid.uuid4()), 'p_message': 'x', 'p_origin': None,
        'p_origin_ref': None, 'p_call': None, 'p_holder': 'h', 'p_person': str(t['owner'].user_id),
        'p_default_cap': '150'})
    assert r.status_code >= 400 and 'lease' not in r.text, r.text
    with db(s) as c:
        assert events(c, rid) == 0


def test_forge_as_a_member_and_as_another_business_even_with_the_real_lease(world):
    t = world
    rid, ws = t['rid'], t['ws']
    with db(t['s']) as c:
        for who in ('member', 'admin'):
            assert sqlstate(lambda: _as(c, t, 'kalmex_request_note_v2', ws, rid, t['lease'], 'request.charged', CHARGED,
                                        new_id(), person=t[who])) == '42501', who
        other = {**t, 'owner': t['other'], 'ws': t['other_ws']}
        # naming their own business and this request
        assert sqlstate(lambda: _as(c, other, 'kalmex_request_note_v2', t['other_ws'], rid, t['lease'], 'request.charged',
                                    CHARGED, new_id())) == '42501'
        # naming this business
        assert sqlstate(lambda: _as(c, {**t, 'owner': t['other']}, 'kalmex_request_note_v2', ws, rid, t['lease'],
                                    'request.charged', CHARGED, new_id())) == '42501'
        assert events(c, rid) == 0
        # the lease is the only gate for the author: with it (as the server's writer does) one note goes in
        assert _as(c, t, 'kalmex_request_note_v2', ws, rid, t['lease'], 'request.charged', CHARGED, new_id())['seq'] > 0
        # a released lease writes nothing
        with c.transaction(), as_person(c, t['owner'], ws):
            call(c, 'kalmex_front_beat', ws, rid, t['lease'], True)
        assert sqlstate(lambda: _as(c, t, 'kalmex_request_note_v2', ws, rid, t['lease'], 'request.charged', CHARGED,
                                    new_id())) == '55000'
        assert events(c, rid) == 1


# ------------------------------------------------------------------ rights: every read of the charges and the charge route

@pytest.fixture(scope='module')
def costs2(world):
    t = world
    s = t['s']
    owner_chat, member_chat = new_chat(s, t['owner'], t['ws']), new_chat(s, t['member'], t['ws'])
    other_chat = new_chat(s, t['other'], t['other_ws'])
    with db(s) as c:
        o1, _ = begin(c, t['owner'], t['ws'], owner_chat, 'private one')
        m1, _ = begin(c, t['member'], t['ws'], member_chat, 'mine')
        x1, _ = begin(c, t['other'], t['other_ws'], other_chat, 'other business')
        put(c, t['ws'], f'turn:{o1}', '0.7777', model='secret-model', feature='secret-feature')
        put(c, t['ws'], f'turn:{o1}', '0.1111', model='secret-model', part='work', feature='secret-work')
        put(c, t['ws'], f'turn:{m1}', '0.003')
        put(c, t['other_ws'], f'turn:{x1}', '5.4321', model='other-model', feature='other-feature')
        open_chat = new_chat(s, t['member'], t['ws'])
        only_open, _ = begin(c, t['member'], t['ws'], open_chat, 'open only')
        put(c, t['ws'], f'turn:{only_open}', None, status='reserved', model='open-model', feature='open-feature')
        last_month = datetime.now(timezone.utc).replace(day=1) - timedelta(days=10)
        put(c, t['ws'], f'turn:{only_open}', None, status='reserved', feature='open-feature', at=last_month)
    return {**t, 'o1': o1, 'm1': m1, 'x1': x1, 'only_open': only_open, 'other_chat': other_chat, 'open_chat': open_chat,
            'costs_chat': owner_chat, 'mine_chat': member_chat}


def every_read(client, ws, requests, chats):
    """(what was asked, what came back) of each living read of the charges; a refusal by the database reads nothing."""
    from services.registry import reads
    asks = [('one', {'request': r}) for r in requests] + [('chat', {'chat': c}) for c in chats] + [
        ('total', {'period': p}) for p in ('today', 'this_month', 'this_year')] + [
        ('summary', {}), ('period', {'period': 'this_month'}), ('rows', {'limit': 100}), ('rows', {'period': 'this_month', 'limit': 100})]
    for op, what in asks:
        try:
            yield (op, what), reads.costs_charges(client, ws, op, **what)
        except APIError as exc:
            assert exc.code == '42501', (op, what, exc.code)
    try:
        yield ('cap', {}), reads.costs_cap(client, ws)
    except APIError as exc:
        assert exc.code == '42501', exc.code


def test_rights_no_read_of_a_member_reaches_the_owners_private_rows(costs2):
    from services.registry import reads
    t = costs2
    member = client_of(t, t['member'])
    seen = list(every_read(member, t['ws'], (t['o1'], t['x1'], t['m1']), (t['costs_chat'], t['other_chat'], t['mine_chat'])))
    leaks = [(asked, secret) for asked, got in seen for secret in
             ('secret-model', 'secret-feature', 'secret-work', '0.7777', '0.1111', 'other-model', '5.4321', t['o1'], t['x1'])
             if secret in json.dumps(got)]
    assert not leaks, leaks
    assert any('0.003' in json.dumps(got) for _, got in seen), 'their own charge they read'
    # the owner's request and chat, named by their real ids, answer as one that does not exist
    for op, name, theirs in (('one', 'request', (t['o1'], t['x1'])), ('chat', 'chat', (t['costs_chat'], t['other_chat']))):
        for ident in (*theirs, str(uuid.uuid4())):
            assert reads.costs_charges(member, t['ws'], op, **{name: ident}) == {'recorded': False, 'why': 'none'}, (op, ident)


def test_rights_another_business_reads_nothing_of_this_one(costs2):
    t = costs2
    other = client_of({**t, 'ws': t['other_ws']}, t['other'])
    requests, chats = (t['o1'], t['m1'], t['only_open']), (t['costs_chat'], t['mine_chat'], t['open_chat'])
    # as themselves, and naming this business with their own token
    leaks = [(ws, asked, secret) for ws in (t['other_ws'], t['ws']) for asked, got in every_read(other, ws, requests, chats)
             for secret in ('secret-model', 'secret-feature', 'open-feature', '0.7777', '0.003', '0.1111') if secret in json.dumps(got)]
    from services.registry import reads
    for ws in (t['other_ws'], t['ws']):
        for op, name, idents in (('one', 'request', requests), ('chat', 'chat', chats)):
            for ident in idents:
                try:
                    got = reads.costs_charges(other, ws, op, **{name: ident})
                except APIError as exc:
                    assert exc.code == '42501', exc.code
                    continue
                if got != {'recorded': False, 'why': 'none'}:
                    leaks.append((ws, op, got))
    s = t['s']
    for ws_header in (t['other_ws'], t['ws']):
        r = s.call('GET', f"/brain/v2/requests/{t['o1']}/charge", t['other'].token, ws_header)
        if r.status_code == 200 and r.json().get('recorded'):
            leaks.append(('route', ws_header, r.json()))
    # member asks the route for the owner's private request, and for their own
    r = s.call('GET', f"/brain/v2/requests/{t['o1']}/charge", t['member'].token, t['ws'])
    assert r.status_code == 404, r.text
    r = s.call('GET', f"/brain/v2/requests/{t['m1']}/charge", t['member'].token, t['ws'])
    assert r.status_code == 200 and Decimal(str(r.json()['cost_usd'])) == Decimal('0.003'), r.text
    assert not leaks, leaks


# ------------------------------------------------------------------ zero: nothing settled is never a 0

def test_zero_a_request_whose_only_charge_is_open(costs2):
    from services.registry import reads
    t = costs2
    member = client_of(t, t['member'])
    one = reads.costs_charges(member, t['ws'], 'one', request=t['only_open'])
    chat = reads.costs_charges(member, t['ws'], 'chat', chat=t['open_chat'])
    own = reads.costs_charges(member, t['ws'], 'chat', chat=t['open_chat'], own_request=t['only_open'])
    month = reads.costs_charges(member, t['ws'], 'total', period='last_month')
    today = reads.costs_charges(member, t['ws'], 'total', period='today')
    mark = reads.charge(member, t['ws'], t['only_open'])
    route = t['s'].call('GET', f"/brain/v2/requests/{t['only_open']}/charge", t['member'].token, t['ws']).json()
    # open charges only are no figure anywhere, never 0
    assert one == chat == {'recorded': False, 'why': 'open', 'open': 2}, (one, chat)
    assert own == {'recorded': False, 'why': 'open', 'open': 0}, "an answer never names its own question's open charge"
    assert month == {'recorded': False, 'why': 'open', 'open': 1}, month
    # beside a settled charge the open one is counted apart, never into the figure
    assert Decimal(str(today['value_usd'])) == Decimal('0.003') and (today['count'], today['open']) == (1, 1), today
    assert mark == {'recorded': False, 'why': 'open', 'open': 2}, mark
    assert route == mark, 'the route gives the same answer as the mark'


def test_zero_the_owners_business_figures_keep_open_charges_apart(costs2):
    """The figures from the period function (a total): owners and admins get the business's, open charges counted over every
    charge of the business, a member's private ones too."""
    from services.registry import reads
    t = costs2
    owner = client_of(t, t['owner'])
    month = reads.costs_charges(owner, t['ws'], 'total', period='last_month')
    assert month == {'recorded': False, 'why': 'open', 'open': 1}, month
    every = reads.costs_charges(owner, t['ws'], 'total', period='today')
    assert every['recorded'] and every['scope'] == 'business' and every['open'] >= 1, every
    assert Decimal(str(every['value_usd'])) == Decimal('0.8918'), every
    # the count of open charges is the business's figure: owners and admins only, never another business
    with db(t['s']) as c:
        for who, ws, want in (('owner', t['ws'], None), ('admin', t['ws'], None), ('member', t['ws'], '42501'),
                              ('other', t['ws'], '42501')):
            def read():
                with c.transaction(), as_person(c, t[who], ws):
                    return c.execute('select public.kalmex_usage_open_charges(%s, %s, null, null)',
                                     (ws, 'today')).fetchone()[0]
            got = sqlstate(read)
            assert got == want, (who, got)
        with c.transaction(), as_person(c, t['owner'], t['ws']):
            counted = c.execute('select public.kalmex_usage_open_charges(%s, %s, null, null)',
                                (t['ws'], 'today')).fetchone()[0]
    assert {'feature': 'open-feature', 'open': 1} in counted['by_feature'], counted
