"""Private data: the facts a person's chat is given, on a database built with every migration, through the real
backend, PostgREST and the fact functions. Facts are kept through the guarded function the chat uses
(kalmex_fact_remember). Fakes only: no model, no outside service.

    F1  what each person's chat is given (services/mind/facts.py) is exactly what their Facts window shows as in force
        (GET /facts): owner, admin, and two members
    F2  a member's personal fact is theirs: another member, the admin and the owner never get it; shared, it reaches the
        owners and admins only; a second-hand detail reaches its teller and the managers only, as waiting
    F3  another business gets nothing of these facts, with its own person and the header of this business
    F4  naming another person opens nothing: the token decides
"""
from __future__ import annotations

import json

import pytest
from postgrest.exceptions import APIError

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
    return {'s': s, 'a': a, 'wa': wa, 'b': b, 'wb': wb, 'x': x, 'y': y, 'd': d, 'f': f}


def chat(w, who, *, ws=None, person=None, today=None):
    """The facts the chat of the person `who` is given, with their own token, and the text the model reads of them."""
    from datetime import datetime, timezone

    from services.mind import facts
    from services.supabase_client import RequestAccess
    client = RequestAccess(w[who].token, ws or w['wa'], '/test').client()
    person = (person or w[who]).user_id
    rows = facts.read(client, w['wa'], person, today or datetime.now(timezone.utc).date())
    return rows, facts.block(rows, person, 'UTC')


def window(w, who):
    r = w['s'].call('GET', '/facts', w[who].token, w['wa'])
    assert r.status_code == 200, r.text
    return r.json()['facts']


def test_f1_what_each_chat_is_given_is_what_the_facts_window_shows_in_force(world):
    w = world
    for who in ('a', 'd', 'x', 'y'):
        rows, text = chat(w, who)
        shown = [(f['label'], f['value']) for f in window(w, who) if f['in_force'] == 'now']
        assert shown and sorted((r['label'], r['value']) for r in rows) == sorted(shown), who
        assert all(f'{label}: {value}' in text for label, value in shown), who


def test_f2_personal_shared_and_second_hand_facts_reach_only_their_people(world):
    w = world
    seen = {who: {r['label'] for r in chat(w, who)[0]} for who in ('a', 'd', 'x', 'y')}
    shown = {who: {f['label']: f for f in window(w, who)} for who in ('a', 'd', 'x', 'y')}
    for got in (seen, shown):
        assert 'Birthday' in got['y'] and all('Birthday' not in got[o] for o in ('a', 'd', 'x')), got
        assert 'Team lunch' in got['a'] and 'Team lunch' in got['d'] and 'Team lunch' not in got['x'], got
        assert all('Oven service' in v for v in got.values()), got
    for who in ('a', 'd', 'x'):
        assert PRIVATE not in chat(w, who)[1] and PRIVATE not in json.dumps(window(w, who)), who
    # told second-hand it waits for a manager: seen in the window by its teller and the managers, given to no chat
    assert all("Omer's birthday" in shown[who] for who in ('a', 'd', 'x')) and "Omer's birthday" not in shown['y']
    assert shown['x']["Omer's birthday"]['status'] == 'unconfirmed'
    assert not any("Omer's birthday" in v for v in seen.values())
    assert shown['y']['Birthday']['mine'] is True


def test_f3_another_business_is_given_nothing(world):
    w = world
    for ws in (w['wa'], w['wb']):
        try:
            rows, text = chat(w, 'b', ws=ws)
        except APIError as exc:
            assert exc.code == '42501', exc
            continue
        assert rows == [], rows
        for secret in (PRIVATE, 'Oven service', 'Team lunch', "Omer's"):
            assert secret not in text


def test_f4_naming_another_person_opens_nothing(world):
    w = world
    for who in ('a', 'd', 'x'):
        rows, text = chat(w, who, person=w['y'])
        assert PRIVATE not in text and 'Birthday' not in {r['label'] for r in rows}, who


def test_f5_a_fact_ends_on_the_business_clock_not_on_utc(world):
    """With the business in a zone whose day differs from UTC's, a fact that ended on the business's day is out of what the
    chat is given, as the Facts window's own day says."""
    from datetime import date, datetime, timezone
    from zoneinfo import ZoneInfo

    w = world

    def clock(zone):
        r = w['s'].call('PUT', '/workspace/settings', w['a'].token, w['wa'], json={'timezone': zone})
        assert r.status_code == 200, r.text
    now = datetime.now(timezone.utc)
    zone = next(z for z in ('Pacific/Kiritimati', 'Pacific/Pago_Pago') if now.astimezone(ZoneInfo(z)).date() != now.date())
    biz_day, utc_day = now.astimezone(ZoneInfo(zone)).date(), now.date()
    until = min(biz_day, utc_day)
    keep(w['s'], w['a'], w['wa'], 'Remember: the clock fact holds for a day.', {
        'scope': 'business', 'subject': 'clock.fact', 'label': 'Clock fact', 'value': 'one day', 'category': 'other',
        'quote': 'the clock fact holds for a day', 'valid_until': until.isoformat()})
    clock(zone)
    try:
        page = w['s'].call('GET', '/facts', w['a'].token, w['wa']).json()
        assert page['today'] == biz_day.isoformat()
        shown = next(f for f in page['facts'] if f['label'] == 'Clock fact')
        assert (shown['in_force'] == 'ended') == (biz_day > until), (zone, biz_day, utc_day, shown)
        labels = {r['label'] for r in chat(w, 'a', today=date.fromisoformat(page['today']))[0]}
        assert ('Clock fact' not in labels) == (biz_day > until), (zone, biz_day, utc_day, labels)
    finally:
        clock('UTC')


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
    return {'s': s, 'a': a, 'wa': wa, 'ids': ids, 'previous': previous}


def test_facts_beyond_the_cap_open_and_reach_the_conversation(crowded_facts, monkeypatch):
    import httpx
    from services.stated_facts.store import READER_RPC
    w = crowded_facts
    newest, pending = w['ids']['press.schedule'], w['ids']['pending.supplier']

    def request(method, path, **kw):
        return w['s'].call(method, path, w['a'].token, w['wa'], **kw)

    selected_ids = []
    send = httpx.Client.send

    def watch(client, request, *args, **kwargs):
        if request.url.path.endswith(f'/rpc/{READER_RPC}') and request.url.params.get('select') == 'id':
            selected_ids.append((dict(request.url.params), json.loads(request.content).get('p_ids')))
        return send(client, request, *args, **kwargs)

    monkeypatch.setattr(httpx.Client, 'send', watch)
    detail, listed = request('GET', f'/facts/{newest}'), request('GET', '/facts').json()
    assert selected_ids[0] == ({'select': 'id'}, [newest])
    assert detail.status_code == 200 and [h['id'] for h in detail.json()['history']] == [w['previous']]
    assert listed['total'] == 3 and listed['cut'] is True
    rows, text = chat(w, 'a')
    assert {r['value'] for r in rows} == {'Fleming', 'Wednesday'} and 'Press schedule: Wednesday' in text
    corrected = request('POST', f'/facts/{newest}/correct', json={'value': 'Thursday'})
    assert corrected.status_code == 200 and corrected.json()['value'] == 'Thursday'
    forgotten = request('POST', f"/facts/{corrected.json()['id']}/erase")
    assert forgotten.status_code == 200 and forgotten.json()['forgotten'] == 3
    confirmed = request('POST', f'/facts/{pending}/confirm')
    assert confirmed.status_code == 200 and confirmed.json()['status'] == 'active'


def test_current_facts_over_the_cap_report_the_number_read(app_stack):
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
    assert len(chat({'wa': wa, 'a': a}, 'a')[0]) == 5000
    assert s.call('GET', f'/facts/{oldest}', a.token, wa).status_code == 200
