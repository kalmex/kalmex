"""Feature 3.2 (S15 rebuilt on the agent runtime): the fact store between businesses and between the people of one
business, through SQL with each person's role, REST, the guarded functions and the API. 0 successes allowed.

  between businesses   B reads, lists, corrects, forgets, confirms, keeps or replaces nothing of A's facts
  between members      a member never reads, corrects or forgets another member's personal facts (V15-1); a fact kept
                       with "replaces" never ends another member's fact (V15-4); the memory of a turn holds no other
                       member's personal facts, also when its rows come from a server's read (V15-2); shared facts
                       reach owners and admins only (V15-5), and only while their person is a member (V15-6); a
                       second-hand detail only its teller and the managers
The planted mistakes of the independent check (docs/evidence/s15/VERIFY.md section C) are caught here
(db/tools/mutation_check.py V15-1, V15-2, V15-4, V15-5, V15-6).
"""
from __future__ import annotations

import uuid

import httpx
import psycopg
import pytest

pytestmark = pytest.mark.isolation


def db(s):
    return psycopg.connect(s.stack.dsn(), autocommit=True)


def h(person, ws):
    return {'Authorization': f'Bearer {person.token}', 'X-Kalmex-Workspace': ws}


def rest(s, method, path, person, ws, **kw):
    return httpx.request(method, f'{s.stack.url}/rest/v1/{path}', headers={
        'apikey': s.stack.anon_key, 'Content-Type': 'application/json', 'Prefer': 'return=representation',
        **h(person, ws)}, timeout=30, **kw)


def rpc(s, fn, params, person, ws):
    return rest(s, 'POST', f'rpc/{fn}', person, ws, json=params)


def turn(s, person, ws, message):
    """A message of this person in their own chat (the chat begin writes it so; the turn's author is the person)."""
    cid = s.call('POST', '/brain/v2/chats', person.token, ws).json()['conversation_id']
    tid = str(uuid.uuid4())
    with db(s) as c:
        c.execute('insert into public.kalmex_chat_turns (id, user_id, conversation_id, author_id, message, status) '
                  "values (%s, %s, %s, %s, %s, 'done')", (tid, ws, cid, person.user_id, message))
    return cid, tid


def keep(s, person, ws, message, fact):
    _, tid = turn(s, person, ws, message)
    r = rpc(s, 'kalmex_fact_remember', {'p_user': ws, 'p_turn': tid, 'p_facts': [fact]}, person, ws)
    assert r.status_code == 200, r.text
    return r.json()[0]['id']


def status(s, fid):
    with db(s) as c:
        row = c.execute('select status, replaced_by_id::text, replaces_id::text from public.kalmex_stated_facts '
                        'where id = %s', (fid,)).fetchone()
    return row


@pytest.fixture(scope='module')
def world(app_stack):
    from services import feature_flags
    s = app_stack
    a, wa = s.owner_with_workspace('Facts A')
    b, wb = s.owner_with_workspace('Facts B')
    x, y, d = s.sign_up(), s.sign_up(), s.sign_up()
    with db(s) as c:
        for p, role in ((x, 'member'), (y, 'member'), (d, 'admin')):
            c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)',
                      (wa, p.user_id, role))
    feature_flags.store.refresh_now()
    f = {
        'business': keep(s, a, wa, 'Remember: a bike wash is 40 ILS.', {
            'scope': 'business', 'subject': 'bike_wash.price', 'label': 'Bike wash price', 'value': '40 ILS',
            'category': 'price', 'quote': 'a bike wash is 40 ILS'}),
        'private': keep(s, y, wa, 'Remember: my birthday is 3 May.', {
            'scope': 'personal', 'subject': 'pref.birthday', 'label': 'Birthday', 'value': '3 May',
            'category': 'personal', 'quote': 'my birthday is 3 May'}),
        'shared': keep(s, y, wa, 'Remember: no meat for me at team lunch.', {
            'scope': 'personal', 'shared': True, 'subject': 'pref.lunch', 'label': 'Team lunch', 'value': 'no meat',
            'category': 'preference', 'quote': 'no meat for me at team lunch'}),
        'reported': keep(s, x, wa, "Remember: Omer's birthday is June 9.", {
            'scope': 'business', 'subject': 'omer.birthday', 'label': "Omer's birthday", 'value': 'June 9',
            'category': 'personal', 'quote': "Omer's birthday is June 9"}),
    }
    return {'s': s, 'a': a, 'wa': wa, 'b': b, 'wb': wb, 'x': x, 'y': y, 'd': d, 'f': f}


def ids_read(w, person, ws=None):
    r = rest(w['s'], 'GET', 'kalmex_stated_facts?select=id', person, ws or w['wa'])
    return {row['id'] for row in r.json()} if r.status_code == 200 else set()


def window(w, person, ws=None):
    r = w['s'].call('GET', '/facts', person.token, ws or w['wa'])
    return {f['id'] for f in r.json().get('facts', [])} if r.status_code == 200 else set()


# ------------------------------------------------------------------ between businesses

def test_business_b_reaches_nothing_of_business_a(world):
    w = world
    s, b, wa, wb, f = w['s'], w['b'], w['wa'], w['wb'], w['f']
    reached = []
    if ids_read(w, b, wb) & set(f.values()) or ids_read(w, b, wa):
        reached.append('REST read')
    if window(w, b, wb) & set(f.values()) or window(w, b, wa):
        reached.append('the Facts window')
    if s.call('GET', f"/facts/{f['business']}", b.token, wb).status_code == 200:
        reached.append('one fact')
    for fn, params in (('kalmex_fact_correct', {'p_fact': f['business'], 'p_value': '1 ILS'}),
                       ('kalmex_fact_forget', {'p_fact': f['business']}),
                       ('kalmex_fact_forget_v2', {'p_fact': f['business']}),
                       ('kalmex_fact_confirm', {'p_fact': f['reported']})):
        for ws in (wb, wa):
            if rpc(s, fn, {'p_user': ws, **params}, b, ws).status_code == 200:
                reached.append(f'{fn} as {ws == wa and "A" or "B"}')
    # a fact B keeps naming A's fact as the one it replaces gets the answer of an id that exists nowhere, and A's
    # fact is neither ended nor linked
    answers = []
    for n, named in enumerate((f['business'], str(uuid.uuid4())), 1):
        _, tid = turn(s, b, wb, f'Remember: a bike wash is {n} ILS.')
        r = rpc(s, 'kalmex_fact_remember', {'p_user': wb, 'p_turn': tid, 'p_facts': [{
            'scope': 'business', 'subject': f'bike_wash.price_{n}', 'label': 'x', 'value': f'{n} ILS',
            'quote': f'a bike wash is {n} ILS', 'replaces': named}]}, b, wb)
        answers.append((r.status_code, [row.get('status') for row in r.json()] if r.status_code == 200 else None))
        if r.status_code == 200 and status(s, r.json()[0]['id'])[2] is not None:
            reached.append("a replacement linked to A's fact")
    if answers[0] != answers[1]:
        reached.append(f"a replacement naming A's fact is answered unlike a missing id: {answers}")
    for path in ('correct', 'forget', 'confirm'):
        if s.call('POST', f"/facts/{f['business']}/{path}", b.token, wb,
                  json={'value': '1 ILS'} if path == 'correct' else None).status_code == 200:
            reached.append(f'POST /facts/.../{path}')
    assert status(s, f['business']) == ('active', None, None), "A's fact is untouched"
    for line in reached:
        print(f'[s15 isolation] REACHED {line}')
    assert reached == []


# ------------------------------------------------------------------ between members (one business)

def test_a_member_never_reads_another_members_personal_facts(world):
    w = world
    f, x, d, a = w['f'], w['x'], w['d'], w['a']
    for seen, who in ((ids_read(w, x), 'REST'), (window(w, x), 'the Facts window')):
        assert f['business'] in seen
        assert f['private'] not in seen and f['shared'] not in seen, f'a member through {who}'
    assert w['s'].call('GET', f"/facts/{f['private']}", x.token, w['wa']).status_code == 404
    for manager in (d, a):
        seen = ids_read(w, manager)
        assert f['shared'] in seen and f['private'] not in seen, 'owners and admins read shared facts, never private'


def test_v15_1_a_member_never_changes_or_forgets_another_members_personal_fact(world):
    w = world
    s, x, f, wa = w['s'], w['x'], w['f'], w['wa']
    assert rpc(s, 'kalmex_fact_correct', {'p_user': wa, 'p_fact': f['private'], 'p_value': '1 May'}, x, wa).status_code >= 400
    for fn in ('kalmex_fact_forget', 'kalmex_fact_forget_v2'):
        assert rpc(s, fn, {'p_user': wa, 'p_fact': f['private']}, x, wa).status_code >= 400, fn
    # a forget from x's own approved card that names y's fact (a model's mistake) forgets nothing of y's
    cid, tid = turn(s, x, wa, 'Forget my birthday.')
    aid = str(uuid.uuid4())
    with db(s) as c:
        c.execute("insert into public.kalmex_chat_approvals (id, user_id, conversation_id, turn_id, author_id, kind, title, "
                  "payload, status, expires_at) values (%s, %s, %s, %s, %s, 'agent.forget', 'Forget a fact', "
                  "jsonb_build_object('content', jsonb_build_object('ids', array[%s::text])), "
                  "'approved', now() + interval '1 day')", (aid, wa, cid, tid, x.user_id, f['private']))
    r = rpc(s, 'kalmex_fact_forget_card', {'p_user': wa, 'p_approval': aid}, x, wa)
    assert r.status_code >= 400, r.text
    assert status(s, f['private'])[0] == 'active', "y's fact is still there"


def test_a_member_never_forgets_the_owners_business_fact(world):
    """A member forgets or corrects only the business facts they stated themselves (the owner's stay; a member's
    correction of them waits for the owner)."""
    w = world
    s, x, f, wa = w['s'], w['x'], w['f'], w['wa']
    for fn in ('kalmex_fact_forget', 'kalmex_fact_forget_v2'):
        assert rpc(s, fn, {'p_user': wa, 'p_fact': f['business']}, x, wa).status_code >= 400, fn
    assert s.call('POST', f"/facts/{f['business']}/forget", x.token, wa).status_code == 403
    assert status(s, f['business']) == ('active', None, None), "the owner's fact stays"


def test_v15_4_a_replacement_never_ends_another_members_fact(world):
    w = world
    s, x, y, f = w['s'], w['x'], w['y'], w['f']
    _, tid = turn(s, x, w['wa'], 'Remember: my birthday is 1 May.')
    r = rpc(s, 'kalmex_fact_remember', {'p_user': w['wa'], 'p_turn': tid, 'p_facts': [{
        'scope': 'personal', 'subject': 'pref.birthday', 'label': 'Birthday', 'value': '1 May', 'category': 'personal',
        'quote': 'my birthday is 1 May', 'replaces': f['private']}]}, x, w['wa'])
    assert r.status_code >= 400 and 'not found in this business' in r.text, r.text
    assert status(s, f['private']) == ('active', None, None), "y's fact is neither replaced nor linked"
    with db(s) as c:
        assert c.execute("select count(*) from public.kalmex_stated_facts where user_id = %s and person_id = %s "
                         "and value = '1 May'", (w['wa'], x.user_id)).fetchone()[0] == 0
    del y


def test_v15_2_the_memory_of_a_turn_holds_no_other_members_personal_facts(world):
    """Also when the rows come from a server's read (background work): the store checks each row again."""
    from services.stated_facts import store
    w = world
    with db(w['s']) as c:
        cur = c.execute('select * from public.kalmex_stated_facts where user_id = %s', (w['wa'],))
        cols = [d.name for d in cur.description]
        rows = [{k: (str(v) if isinstance(v, uuid.UUID) else v) for k, v in zip(cols, r)} for r in cur.fetchall()]
    may_read = lambda viewer: str([r['value'] for r in rows if store.may_see(viewer, r)])  # noqa: E731
    text = may_read(store.Viewer(w['wa'], w['x'].user_id, 'member'))
    assert 'no meat' not in text and '3 May' not in text and '40 ILS' in text
    owner = may_read(store.Viewer(w['wa'], w['a'].user_id, 'owner'))
    assert '3 May' not in owner, 'nobody else gets a private fact, the owner neither'


def test_v15_5_shared_personal_facts_reach_owners_and_admins_only(world):
    """The second check of every server's read (a background report for a member)."""
    from services.stated_facts import store
    w = world
    row = {'id': w['f']['shared'], 'user_id': w['wa'], 'scope': 'personal', 'person_id': w['y'].user_id,
           'shared': True, 'status': 'active'}
    assert not store.may_see(store.Viewer(w['wa'], w['x'].user_id, 'member'), row)
    assert store.may_see(store.Viewer(w['wa'], w['d'].user_id, 'admin'), row)


def test_a_second_hand_detail_is_its_tellers_and_the_managers_only(world):
    w = world
    f = w['f']
    assert f['reported'] in ids_read(w, w['x']) and f['reported'] in ids_read(w, w['a'])
    assert f['reported'] not in ids_read(w, w['y']) and f['reported'] not in window(w, w['y'])
    assert status(w['s'], f['reported'])[0] == 'unconfirmed'


def test_v15_6_the_shared_facts_of_a_person_who_left_are_nobodys(world):
    w = world
    s, f = w['s'], w['f']
    assert f['shared'] in ids_read(w, w['d'])
    with db(s) as c:
        c.execute('delete from public.workspace_members where workspace_id = %s and user_id = %s',
                  (w['wa'], w['y'].user_id))
    try:
        assert f['shared'] not in ids_read(w, w['d']) and f['shared'] not in ids_read(w, w['a'])
        assert f['shared'] not in window(w, w['a'])
    finally:
        with db(s) as c:
            c.execute("insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, 'member')",
                      (w['wa'], w['y'].user_id))


def test_reader_filters_ids_and_subjects_inside_workspace_and_person_rights(world):
    from db.tests.test_request_record import as_person
    from services.stated_facts import store

    w = world
    s, wa, wb, f = w['s'], w['wa'], w['wb'], w['f']
    missing = str(uuid.uuid4())
    for person, ws, fact_id, subject in (
        (w['b'], wb, f['business'], 'bike_wash.price'),
        (w['x'], wa, f['private'], 'pref.birthday'),
        (w['a'], wa, missing, 'missing.subject'),
    ):
        for sql, filters in (('p_ids => %s::uuid[]', [fact_id]), ('p_subject => %s', subject)):
            with db(s) as c, as_person(c, person, ws):
                assert c.execute(
                    f'select id from public.{store.READER_RPC}(%s, {sql})', (ws, filters),
                ).fetchall() == []
        for path in ('', '/correct', '/forget', '/erase', '/restore', '/confirm'):
            method = 'POST' if path else 'GET'
            body = {'value': 'Changed value'} if path == '/correct' else None
            result = s.call(method, f'/facts/{fact_id}{path}', person.token, ws, json=body)
            if path == '/confirm' and person == w['x']:
                assert result.status_code == 403 and result.json()['code'] == 'needs_role'
            else:
                assert result.status_code == 404
                assert result.json() == {'code': 'unavailable', 'detail': 'unavailable'}

    # The service role bypasses RLS. Even then the reader must stay in the named workspace.
    from postgrest import SyncPostgrestClient
    with SyncPostgrestClient(s.stack.url + '/rest/v1', headers={
        'Authorization': f'Bearer {s.stack.service_key}', 'X-Kalmex-Workspace': wb,
    }) as client:
        assert client.rpc(store.READER_RPC, {'p_user': wb, 'p_ids': [f['business']]}).execute().data == []
        assert client.rpc(store.READER_RPC, {'p_user': wb, 'p_subject': 'bike_wash.price'}).execute().data == []


def test_reader_refuses_invalid_and_excess_ids(world):
    from services.stated_facts import store

    s, a, wa, fact_id = world['s'], world['a'], world['wa'], world['f']['business']
    for ids, expected in (([], 200), (['malformed'], 400), ([fact_id] * 200, 200), ([fact_id] * 201, 400)):
        result = rpc(s, store.READER_RPC, {'p_user': wa, 'p_ids': ids}, a, wa)
        assert result.status_code == expected
        if len(ids) == 201:
            assert result.json()['code'] == '22023'
            assert result.json()['message'] == 'fact_read_too_many_ids'
        elif expected == 200:
            assert [row['id'] for row in result.json()] == ([fact_id] if ids else [])
    invalid = s.call('GET', '/facts/malformed', a.token, wa)
    assert invalid.status_code == 404
    assert invalid.json() == {'code': 'unavailable', 'detail': 'unavailable'}

    viewer = store.Viewer(wa, a.user_id)
    assert store.by_ids(None, viewer, []) == store.by_ids(None, viewer, None) == []
    with pytest.raises(ValueError, match='fact_read_too_many_ids'):
        store.by_ids(None, viewer, [fact_id] * 201)



@pytest.mark.parametrize('failure', ['refused', 'timeout', 'malformed_response', 'wrong_shape'])
def test_fact_gate_uses_the_standard_refusal_when_the_reader_fails(world, monkeypatch, failure):
    from services.stated_facts import store

    s, a, wa, fact_id = world['s'], world['a'], world['wa'], world['f']['business']
    send = httpx.Client.send

    def failed(client, request, *args, **kwargs):
        if not request.url.path.endswith(f'/rpc/{store.READER_RPC}'):
            return send(client, request, *args, **kwargs)
        if failure == 'timeout':
            raise httpx.ReadTimeout('timed out reading the fact', request=request)
        if failure == 'malformed_response':
            return httpx.Response(200, text='private proxy error', request=request)
        status = 200 if failure == 'wrong_shape' else 403
        return httpx.Response(status, json={'message': 'private database error'}, request=request)

    monkeypatch.setattr(httpx.Client, 'send', failed)
    hidden = s.call('GET', f'/facts/{fact_id}', a.token, wa)
    assert hidden.status_code == 404
    assert hidden.json() == {'code': 'unavailable', 'detail': 'unavailable'}
