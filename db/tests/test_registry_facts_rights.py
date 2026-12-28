"""2.20 part 4 (level A, private data): business.facts on a database built with every migration, through the real
backend, PostgREST and the fact functions. Facts are kept through the guarded function the chat uses
(kalmex_fact_remember). Fakes only: no model, no outside service.

    F1  each person's `look business.facts list` is exactly the Facts window's list for them (GET /facts): owner,
        admin, and two members
    F2  a member's personal fact is theirs: another member, the admin and the owner never read it by look; shared, it
        reaches the owners and admins only; a second-hand detail reaches its teller and the managers only
    F3  another business reads nothing of these facts, with its own person and the header of this business
    F4  no person in the request, or a person of another business: nothing is read
"""
from __future__ import annotations

import json

import pytest

from db.tests.test_facts_isolation import db, keep  # noqa: F401

PRIVATE = 'PRIVATE-FACT-3-May'


@pytest.fixture(scope='module')
def world(app_stack):
    from services import feature_flags
    s = app_stack
    a, wa = s.owner_with_workspace('Facts look A')
    b, wb = s.owner_with_workspace('Facts look B')
    x, y, d = s.sign_up(), s.sign_up(), s.sign_up()
    with db(s) as c:
        for p, role in ((x, 'member'), (y, 'member'), (d, 'admin')):
            c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)',
                      (wa, p.user_id, role))
    feature_flags.store.refresh_now()
    f = {
        'business': keep(s, a, wa, 'Remember: the oven service is on Tuesdays.', {
            'scope': 'business', 'subject': 'oven.service', 'label': 'Oven service', 'value': 'Tuesdays',
            'category': 'other', 'quote': 'the oven service is on Tuesdays'}),
        'private': keep(s, y, wa, f'Remember: my birthday is {PRIVATE}.', {
            'scope': 'personal', 'subject': 'pref.birthday', 'label': 'Birthday', 'value': PRIVATE,
            'category': 'personal', 'quote': f'my birthday is {PRIVATE}'}),
        'shared': keep(s, y, wa, 'Remember: no meat for me at team lunch.', {
            'scope': 'personal', 'shared': True, 'subject': 'pref.lunch', 'label': 'Team lunch', 'value': 'no meat',
            'category': 'preference', 'quote': 'no meat for me at team lunch'}),
        'reported': keep(s, x, wa, "Remember: Omer's birthday is June 9.", {
            'scope': 'business', 'subject': 'omer.birthday', 'label': "Omer's birthday", 'value': 'June 9',
            'category': 'personal', 'quote': "Omer's birthday is June 9"}),
    }
    roles = {'a': 'owner', 'd': 'admin', 'x': 'member', 'y': 'member', 'b': 'owner'}
    return {'s': s, 'a': a, 'wa': wa, 'b': b, 'wb': wb, 'x': x, 'y': y, 'd': d, 'f': f, 'roles': roles}


def look(w, who, slip=None, *, ws=None, principal=True):
    """`look business.facts` as the person `who` asks it in a request: their own client and their own principal."""
    from services import auth
    from services.registry import look as lk
    from services.supabase_client import RequestAccess
    person, ws = w[who], ws or w['wa']
    token = auth._principal.set(auth.Principal(person_id=person.user_id, access_token=person.token, workspace_id=ws,
                                               role=w['roles'][who]) if principal else None)
    try:
        got = lk.run(slip or {'item': 'business.facts', 'op': 'list'},
                     lk.Context(client=RequestAccess(person.token, ws, '/test').client(), workspace_id=ws))
    finally:
        auth._principal.reset(token)
    return {**json.loads(got.content), '_raw': got.content, '_record': json.dumps(got.record)}


def window(w, who):
    r = w['s'].call('GET', '/facts', w[who].token, w['wa'])
    assert r.status_code == 200, r.text
    return sorted((f['label'], f['value']) for f in r.json()['facts'])


def test_f1_each_persons_look_is_their_facts_window(world):
    w = world
    for who in ('a', 'd', 'x', 'y'):
        got = look(w, who)
        assert got['recorded'], (who, got)
        assert sorted((r['label'], r['value']) for r in got['rows']) == window(w, who), who
        assert PRIVATE not in got['_record'] and 'Oven service' not in got['_record'], 'the slip record holds no fact'


def test_f2_personal_shared_and_second_hand_facts_reach_only_their_people(world):
    w = world
    seen = {who: {r['label'] for r in look(w, who)['rows']} for who in ('a', 'd', 'x', 'y')}
    assert 'Birthday' in seen['y'] and all('Birthday' not in seen[o] for o in ('a', 'd', 'x')), seen
    for who in ('a', 'd', 'x'):
        assert PRIVATE not in look(w, who)['_raw'], who
    assert 'Team lunch' in seen['a'] and 'Team lunch' in seen['d'] and 'Team lunch' not in seen['x'], seen
    assert "Omer's birthday" in seen['x'] and "Omer's birthday" in seen['a'] and "Omer's birthday" in seen['d']
    assert "Omer's birthday" not in seen['y'], seen
    assert all('Oven service' in v for v in seen.values())
    mine = {r['label']: r for r in look(w, 'y')['rows']}
    assert mine['Birthday']['whose'] == 'yours'
    waiting = {r['label']: r for r in look(w, 'x')['rows']}
    assert waiting["Omer's birthday"]['waiting'] is True


def test_f3_another_business_reads_nothing(world):
    w = world
    got = look(w, 'b', ws=w['wa'])
    assert got['recorded'] is False, got
    for secret in (PRIVATE, 'Oven service', 'Team lunch', "Omer's"):
        assert secret not in got['_raw']


def test_f4_no_request_person_reads_nothing(world):
    w = world
    got = look(w, 'a', principal=False)
    assert got['recorded'] is False and got['why'] == 'unavailable'
    from services import auth
    from services.registry import look as lk
    from services.supabase_client import RequestAccess
    token = auth._principal.set(auth.Principal(person_id=w['y'].user_id, access_token=w['y'].token,
                                               workspace_id=w['wb'], role='member'))
    try:
        got = lk.run({'item': 'business.facts', 'op': 'list'},
                     lk.Context(client=RequestAccess(w['a'].token, w['wa'], '/test').client(), workspace_id=w['wa']))
    finally:
        auth._principal.reset(token)
    assert json.loads(got.content)['recorded'] is False and PRIVATE not in got.content


def test_f5_a_fact_ends_on_the_business_clock_not_on_utc(world):
    """CHECK-P4 L2 (its plant C1): with the business in a zone whose day differs from UTC's, a fact that ended on the
    business's day is out of the list, as the Facts window's own day says (the checker's c10)."""
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo

    from services import workspace_settings
    w = world
    now = datetime.now(timezone.utc)
    zone = next(z for z in ('Pacific/Kiritimati', 'Pacific/Pago_Pago') if now.astimezone(ZoneInfo(z)).date() != now.date())
    biz_day, utc_day = now.astimezone(ZoneInfo(zone)).date(), now.date()
    until = min(biz_day, utc_day)
    keep(w['s'], w['a'], w['wa'], 'Remember: the clock fact holds for a day.', {
        'scope': 'business', 'subject': 'clock.fact', 'label': 'Clock fact', 'value': 'one day', 'category': 'other',
        'quote': 'the clock fact holds for a day', 'valid_until': until.isoformat()})
    workspace_settings.pin(w['wa'], timezone=zone)
    try:
        labels = {r['label'] for r in look(w, 'a')['rows']}
        today = w['s'].call('GET', '/facts', w['a'].token, w['wa']).json()['today']
        assert today == biz_day.isoformat()
        assert ('Clock fact' not in labels) == (biz_day > until), (zone, biz_day, utc_day, labels)
    finally:
        workspace_settings.unpin(w['wa'])


@pytest.fixture
def crowded_facts(app_stack):
    """5,000 earlier values, an older current value, a new current value, and a waiting value."""
    s = app_stack
    a, wa = s.owner_with_workspace('Crowded facts')
    with db(s) as conn:
        conn.execute("""
            insert into public.kalmex_stated_facts
                (user_id, scope, subject, label, value, authority, source_kind, source_quote, stated_at, stated_by,
                 stated_by_role, status, unconfirmed_reason)
            select %(workspace)s, 'business', case when n = 4999 then 'press.schedule' else 'old.press' end,
                   'Press schedule', 'Previous schedule', 4, 'screen', 'Previous schedule',
                   '2025-01-01'::timestamptz + n * interval '1 second', %(owner)s, 'owner', 'replaced', null
            from generate_series(1, 5000) n
            """, {'workspace': wa, 'owner': a.user_id})
        previous = conn.execute("""
            select id::text from public.kalmex_stated_facts where user_id = %s and subject = 'press.schedule'
            """, (wa,)).fetchone()[0]
        ids = dict(conn.execute("""
            insert into public.kalmex_stated_facts
                (user_id, scope, subject, label, value, authority, source_kind, source_quote, stated_at, stated_by,
                 stated_by_role, status, unconfirmed_reason)
            select %(workspace)s, 'business', subject, label, value, 4, 'screen', value, stated_at::timestamptz,
                   %(owner)s, 'owner', status, reason
            from (values
                ('press.supplier', 'Press supplier', 'Fleming', '2025-02-01', 'active', null),
                ('pending.supplier', 'Pending supplier', 'Graymill', '2025-02-02', 'unconfirmed', 'pasted'),
                ('press.schedule', 'Press schedule', 'Wednesday', '2025-02-03', 'active', null)
            ) as input(subject, label, value, stated_at, status, reason)
            returning subject, id::text
            """, {'workspace': wa, 'owner': a.user_id}).fetchall())
        conn.execute('update public.kalmex_stated_facts set replaces_id = %s where id = %s',
                     (previous, ids['press.schedule']))
        conn.execute('update public.kalmex_stated_facts set replaced_by_id = %s where id = %s',
                     (ids['press.schedule'], previous))
    return {'s': s, 'a': a, 'wa': wa, 'roles': {'a': 'owner'}, 'ids': ids, 'previous': previous}


def crowded_results(w, monkeypatch, *, measure=False):
    import asyncio
    from statistics import median
    from time import perf_counter
    from types import SimpleNamespace

    from db.tests.facts_read import facts_of
    from db.tests.test_facts_isolation import turn
    from services.stated_facts import provider
    from services.supabase_client import RequestAccess

    a, wa, s = w['a'], w['wa'], w['s']
    monkeypatch.setattr(provider, 'mode', lambda ws: 'automatic')
    newest = w['ids']['press.schedule']
    pending = w['ids']['pending.supplier']

    def request(method, path, **kw):
        return s.call(method, path, a.token, wa, **kw)

    def measured(path):
        if not measure:
            return request('GET', path), None
        request('GET', path)
        samples = []
        for _ in range(5):
            start = perf_counter()
            response = request('GET', path)
            samples.append((perf_counter() - start) * 1000)
        return response, round(median(samples), 2)

    detail, detail_ms = measured(f'/facts/{newest}')
    listed, list_ms = measured('/facts')
    registry = look(w, 'a')
    _, tid = turn(s, a, wa, 'What do you know about the press schedule?')
    client = RequestAccess(a.token, wa, '/test').client()
    memory = provider.StatedFactsMemory()
    known = facts_of(client, wa, a.user_id)
    recall = asyncio.run(memory.recall(
        SimpleNamespace(client=client, workspace_id=wa, person_id=a.user_id, turn_id=tid), 'press schedule',
    ))
    corrected = request('POST', f'/facts/{newest}/correct', json={'value': 'Thursday'})
    forgotten = request('POST', f"/facts/{corrected.json().get('id', newest)}/erase")
    confirmed = request('POST', f'/facts/{pending}/confirm')
    return {
        'detail': detail.status_code, 'history': [h['id'] for h in detail.json().get('history', [])],
        'total': listed.json()['total'], 'list_cut': listed.json().get('cut'),
        'count': registry.get('count'), 'registry_cut': registry['limits']['cut'],
        'standing': any(row['value'] == 'Wednesday' for row in known),
        'recall': any('Wednesday' in row['fact'] for row in recall['facts']),
        'correct': corrected.status_code, 'corrected_value': corrected.json().get('value'),
        'forget': forgotten.status_code, 'forgotten': forgotten.json().get('forgotten'),
        'confirm': confirmed.status_code, 'confirmed_status': confirmed.json().get('status'),
        'detail_ms': detail_ms, 'list_ms': list_ms,
    }


def test_facts_beyond_the_cap_open_and_reach_the_conversation(crowded_facts, monkeypatch):
    import httpx
    from services.stated_facts.store import READER_RPC

    selected_ids = []
    send = httpx.Client.send

    def watch(client, request, *args, **kwargs):
        if request.url.path.endswith(f'/rpc/{READER_RPC}') and request.url.params.get('select') == 'id':
            selected_ids.append((dict(request.url.params), json.loads(request.content).get('p_ids')))
        return send(client, request, *args, **kwargs)

    monkeypatch.setattr(httpx.Client, 'send', watch)
    result = crowded_results(crowded_facts, monkeypatch)
    assert selected_ids[0] == ({'select': 'id'}, [crowded_facts['ids']['press.schedule']])
    assert result == {
        'detail': 200, 'history': [crowded_facts['previous']],
        'total': 3, 'list_cut': True, 'count': 3, 'registry_cut': False,
        'standing': True, 'recall': True,
        'correct': 200, 'corrected_value': 'Thursday', 'forget': 200, 'forgotten': 3,
        'confirm': 200, 'confirmed_status': 'active',
        'detail_ms': None, 'list_ms': None,
    }


def test_current_facts_over_the_cap_report_the_number_read(app_stack, monkeypatch):

    s = app_stack
    a, wa = s.owner_with_workspace('Many current facts')
    with db(s) as conn:
        conn.execute("""
            insert into public.kalmex_stated_facts
                (user_id, scope, subject, label, value, authority, source_kind, source_quote, stated_at, stated_by,
                 stated_by_role)
            select %s, 'business', 'current.' || n, 'Supplier ' || n, 'West', 4, 'screen', 'West',
                   '2025-01-01'::timestamptz + n * interval '1 second', %s, 'owner'
            from generate_series(1, 5003) n
            """, (wa, a.user_id))
        oldest = conn.execute("""
            select id::text from public.kalmex_stated_facts where user_id = %s and subject = 'current.1'
            """, (wa,)).fetchone()[0]
    listed = s.call('GET', '/facts', a.token, wa).json()
    assert listed['total'] == 5000 and listed['cut'] is True
    registry = look({'s': s, 'wa': wa, 'a': a, 'roles': {'a': 'owner'}}, 'a')
    assert registry['count'] == 5000 and registry['limits']['cut'] is True
    assert s.call('GET', f'/facts/{oldest}', a.token, wa).status_code == 200
