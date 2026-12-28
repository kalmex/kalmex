"""Feature 2.4: the agent runtime's tables, functions and routes keep every business, and every private
thread, to itself. Business A has a thread with receipts, a schedule and its agent settings; B is another business;
M is a member of A who is not the thread's author.

  1  B reads, lists, writes, updates and deletes A's receipts, schedules and settings straight against the database
     (with its own workspace and naming A's): 0 rows, every write refused
  2  B calls the functions with A's ids (record a receipt, create, stop or mark a schedule): every call refused
  3  B through the API: A's receipts, A's schedule stop, A's settings and pause: 404 or 403
  4  M (same business, not the author): A's private receipts and schedule are not readable, the schedule cannot be
     stopped; M cannot change the settings (only owners and admins)
  5  after all of it nothing of A changed
"""
from __future__ import annotations

import json
import uuid

import httpx
import psycopg
import pytest

TABLES = ('kalmex_agent_receipts', 'kalmex_agent_schedules', 'kalmex_agent_settings')
RESULTS: dict = {}


def held(group, ok, problem=''):
    row = RESULTS.setdefault(group, [0, 0])
    row[0] += 1
    row[1] += 1 if ok else 0
    assert ok, f'{group}: {problem}'


def rest(s, method, path, token, workspace=None, **kw):
    headers = {'apikey': s.stack.anon_key, 'Authorization': f'Bearer {token}', 'Prefer': 'return=representation',
               'Content-Type': 'application/json'}
    if workspace:
        headers['X-Kalmex-Workspace'] = workspace
    return httpx.request(method, f'{s.stack.url}/rest/v1/{path}', headers=headers, timeout=30, **kw)


def empty_or_refused(r) -> bool:
    if r.status_code >= 400:
        return True
    try:
        return r.json() in ([], None, '', {})
    except ValueError:
        return not r.text.strip()


def snapshot(s, ws):
    with psycopg.connect(s.stack.dsn()) as c:
        return {t: c.execute(f"select coalesce(md5(string_agg(x::text, '|' order by x::text)), 'empty') from public.{t} x "
                             'where x.user_id = %s', (ws,)).fetchone()[0] for t in TABLES}


@pytest.fixture(scope='module')
def world(app_stack):
    s = app_stack
    a, wa = s.owner_with_workspace('Agent isolation A')
    b, wb = s.owner_with_workspace('Agent isolation B')
    m = s.sign_up()
    cid = s.call('POST', '/brain/v2/chats', a.token, wa).json()['conversation_id']
    aid, sid = str(uuid.uuid4()), None
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)',
                  (wa, m.user_id, 'member'))
        c.execute("insert into public.kalmex_agent_settings (user_id, modes) values (%s, '{\"delete\": \"ask\"}')", (wa,))
        c.execute("insert into public.kalmex_chat_approvals (id, user_id, conversation_id, author_id, kind, title, payload, "
                  "status, expires_at) values (%s, %s, %s, %s, 'agent.create_scheduled_job', 'Monday', '{}', 'approved', "
                  "now() + interval '1 day')", (aid, wa, cid, a.user_id))
        sid = c.execute("select kalmex_private.kalmex_agent_schedule_create(%s, %s, %s, 'Monday summary', "
                        "'send me open invoices', '{\"days\": [\"monday\"], \"hour\": 9, \"minute\": 0}'::jsonb) ->> 'id'",
                        (wa, cid, aid)).fetchone()[0]
        rid = c.execute("select kalmex_private.kalmex_agent_receipt_record(%s, %s, null, null, %s, 'turn:x:read', "
                        "%s::jsonb) ->> 'id'", (wa, cid, aid, json.dumps({
                            'kind': 'read', 'status': 'done', 'action': 'Read', 'summary': 'invoices of A'}))).fetchone()[0]
    return {'s': s, 'a': a, 'wa': wa, 'b': b, 'wb': wb, 'm': m, 'cid': cid, 'sid': sid, 'rid': rid, 'aid': aid,
            'before': snapshot(s, wa)}


def test_1_b_against_the_database(world):
    s, b, wa, wb = world['s'], world['b'], world['wa'], world['wb']
    for ws in (wb, wa, None):
        for t in TABLES:
            held('read', empty_or_refused(rest(s, 'GET', f'{t}?select=*', b.token, ws)), f'{t} as {ws}')
            held('read by id', empty_or_refused(rest(s, 'GET', f'{t}?select=*&user_id=eq.{wa}', b.token, ws)), t)
    held('insert receipt', rest(s, 'POST', 'kalmex_agent_receipts', b.token, wb, json={
        'user_id': wa, 'conversation_id': world['cid'], 'author_id': b.user_id, 'outcome_key': 'forged', 'action': 'Deleted',
        'kind': 'delete', 'status': 'done'}).status_code >= 400)
    held('insert schedule', rest(s, 'POST', 'kalmex_agent_schedules', b.token, wb, json={
        'user_id': wa, 'conversation_id': world['cid'], 'author_id': b.user_id, 'approval_id': world['aid'],
        'title': 'x', 'request': 'x', 'rule': {}}).status_code >= 400)
    held('insert settings', rest(s, 'POST', 'kalmex_agent_settings', b.token, wb,
                                 json={'user_id': wa, 'modes': {'delete': 'auto'}}).status_code >= 400)
    for t, key, val in (('kalmex_agent_receipts', 'id', world['rid']), ('kalmex_agent_schedules', 'id', world['sid']),
                        ('kalmex_agent_settings', 'user_id', wa)):
        for ws in (wb, wa):
            held('update', empty_or_refused(rest(s, 'PATCH', f'{t}?{key}=eq.{val}', b.token, ws,
                                                 json={'status': 'done'} if t != 'kalmex_agent_settings' else
                                                 {'paused': True})), t)
            held('delete', empty_or_refused(rest(s, 'DELETE', f'{t}?{key}=eq.{val}', b.token, ws)), t)


def test_2_b_calls_the_functions_with_a_ids(world):
    s, b, wa, wb = world['s'], world['b'], world['wa'], world['wb']
    calls = [
        ('kalmex_agent_schedule_stop', {'p_user': wa, 'p_schedule': world['sid']}, wa),
        ('kalmex_agent_schedule_stop', {'p_user': wb, 'p_schedule': world['sid']}, wb),
        ('kalmex_agent_receipt_record', {'p_user': wa, 'p_conversation': world['cid'], 'p_turn': None, 'p_job': None,
                                         'p_approval': None, 'p_key': 'forged', 'p_entry': {'kind': 'delete', 'status': 'done',
                                                                                            'action': 'Deleted'}}, wa),
        ('kalmex_agent_schedule_create', {'p_user': wb, 'p_conversation': world['cid'], 'p_approval': world['aid'],
                                          'p_title': 'x', 'p_request': 'x', 'p_rule': {}}, wb),
        ('kalmex_agent_schedule_ran', {'p_user': wa, 'p_schedule': world['sid'], 'p_period': 'p'}, wa),
    ]
    for fn, params, ws in calls:
        r = rest(s, 'POST', f'rpc/{fn}', b.token, ws, json=params)
        held('functions', r.status_code >= 400, f'{fn}: {r.status_code} {r.text[:200]}')


def test_3_b_through_the_api(world):
    s, b, wa, wb = world['s'], world['b'], world['wa'], world['wb']
    r = s.call('GET', f"/brain/v2/chats/{world['cid']}/state", b.token, wb)
    held('api receipts', r.status_code in (403, 404), r.text)
    r = s.call('GET', f"/brain/v2/chats/{world['cid']}/state", b.token, wa)
    held('api receipts naming A', r.status_code in (403, 404), r.text)
    for method, path in (('PUT', '/agent/settings/modes/delete'), ('POST', '/agent/pause'), ('POST', '/agent/resume'),
                         ('GET', '/agent/settings')):
        r = s.call(method, path, b.token, wa, json={'mode': 'auto'} if method == 'PUT' else None)
        held('api settings naming A', r.status_code == 403, f'{method} {path}: {r.status_code}')


def test_4_a_member_who_is_not_the_author(world):
    s, m, wa = world['s'], world['m'], world['wa']
    for t in ('kalmex_agent_receipts', 'kalmex_agent_schedules'):
        held('member read', empty_or_refused(rest(s, 'GET', f'{t}?select=*', m.token, wa)), t)
    r = rest(s, 'POST', 'rpc/kalmex_agent_schedule_stop', m.token, wa, json={'p_user': wa, 'p_schedule': world['sid']})
    held('member stop', r.status_code >= 400, r.text)
    r = s.call('GET', f"/brain/v2/chats/{world['cid']}/state", m.token, wa)
    held('member receipts api', r.status_code in (403, 404) or r.json().get('items') == [], r.text)
    r = s.call('PUT', '/agent/settings/modes/delete', m.token, wa, json={'mode': 'auto'})
    held('member settings', r.status_code == 403, r.text)
    held('member settings db', empty_or_refused(rest(s, 'PATCH', f'kalmex_agent_settings?user_id=eq.{wa}', m.token, wa,
                                                     json={'modes': {'delete': 'auto'}})))
    seen = s.call('GET', '/agent/settings', m.token, wa)
    held('member reads the settings', seen.status_code == 200 and seen.json()['modes']['delete'] == 'ask', seen.text)


def count_rows(s, ws):
    with psycopg.connect(s.stack.dsn()) as c:
        return {t: c.execute(f'select count(*) from public.{t} where user_id = %s', (ws,)).fetchone()[0] for t in TABLES}


def approved_card(s, ws, cid, author):
    """A fresh approved schedule card, unused, so a direct insert naming it breaks no key or constraint: only the
    rules on the table can refuse it."""
    aid = str(uuid.uuid4())
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("insert into public.kalmex_chat_approvals (id, user_id, conversation_id, author_id, kind, title, payload, "
                  "status, expires_at) values (%s, %s, %s, %s, 'agent.create_scheduled_job', 'Monday', '{}', 'approved', "
                  "now() + interval '1 day')", (aid, ws, cid, author))
    return aid


def test_6_direct_inserts_into_the_schedules(world):
    """Schedules (and receipts) are made only by the functions behind an approved card. Each probe below is a row the
    database would otherwise accept (its own fresh approved card, the right conversation, a valid rule), so only the
    table's rules stand in the way: B naming A, B in its own business, a member of A, and A itself."""
    s, a, b, m, wa, wb = world['s'], world['a'], world['b'], world['m'], world['wa'], world['wb']
    cb = s.call('POST', '/brain/v2/chats', b.token, wb).json()['conversation_id']
    before_b = count_rows(s, wb)
    rule = {'days': ['monday'], 'hour': 9, 'minute': 0}
    probes = [
        ('B naming A, an approved card of A', b, wb, wa, world['cid'], a.user_id),
        ('B naming A, sent as A', b, wa, wa, world['cid'], a.user_id),
        ('B in its own business, its own approved card', b, wb, wb, cb, b.user_id),
        ('member of A, an approved card of A', m, wa, wa, world['cid'], a.user_id),
        ('A itself, its own approved card', a, wa, wa, world['cid'], a.user_id),
    ]
    for label, who, header, ws, cid, author in probes:
        body = {'user_id': ws, 'conversation_id': cid, 'author_id': author, 'approval_id': approved_card(s, ws, cid, author),
                'title': 'Direct', 'request': 'send me open invoices', 'rule': rule}
        r = rest(s, 'POST', 'kalmex_agent_schedules', who.token, header, json=body)
        held('insert schedule direct', r.status_code >= 400, f'{label}: {r.status_code} {r.text[:200]}')
    for label, who, header, ws, cid, author in probes:
        r = rest(s, 'POST', 'kalmex_agent_receipts', who.token, header, json={
            'user_id': ws, 'conversation_id': cid, 'author_id': author, 'outcome_key': 'forged:' + label,
            'action': 'Deleted', 'kind': 'delete', 'status': 'done'})
        held('insert receipt direct', r.status_code >= 400, f'{label}: {r.status_code} {r.text[:200]}')
    r = rest(s, 'POST', 'kalmex_agent_settings', m.token, wa, json={'user_id': wa, 'modes': {'delete': 'auto'}})
    held('insert settings member', r.status_code >= 400, r.text[:200])
    held('insert schedule: nothing new in B', count_rows(s, wb) == before_b)


def test_7_paying_and_moving_money_are_never_automatic_in_the_database(world):
    """The database is the last line: an owner's own token writing the settings table straight (not through the
    API, which answers 422), and even a privileged writer, can never set paying to automatic or moving money to
    anything but off."""
    s, a, wa = world['s'], world['a'], world['wa']
    forbidden = [{'delete': 'ask', 'pay': 'auto'}, {'money': 'auto'}, {'money': 'ask'}, {'pay': 'auto', 'money': 'auto'}]
    for modes in forbidden:
        r = rest(s, 'PATCH', f'kalmex_agent_settings?user_id=eq.{wa}', a.token, wa, json={'modes': modes})
        held('pay never automatic db', r.status_code >= 400, f'owner PATCH {modes}: {r.status_code} {r.text[:200]}')
    b2, wb2 = s.owner_with_workspace('Agent isolation money')
    for modes in forbidden:
        r = rest(s, 'POST', 'kalmex_agent_settings', b2.token, wb2, json={'user_id': wb2, 'modes': modes})
        held('pay never automatic db', r.status_code >= 400, f'owner POST {modes}: {r.status_code} {r.text[:200]}')
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        for modes in forbidden:
            try:
                c.execute('update public.kalmex_agent_settings set modes = %s::jsonb where user_id = %s',
                          (json.dumps(modes), wa))
                refused = False
            except psycopg.errors.CheckViolation:
                refused = True
            held('pay never automatic db', refused, f'privileged update {modes}')
        left = c.execute('select modes from public.kalmex_agent_settings where user_id in (%s, %s)', (wa, wb2)).fetchall()
    held('pay never automatic db', all((m.get('pay') != 'auto' and m.get('money', 'off') == 'off') for (m,) in left), left)


def test_5_nothing_of_a_changed(world):
    held('unchanged', snapshot(world['s'], world['wa']) == world['before'])
    print('agent isolation:', json.dumps(RESULTS))
