"""The person-scoped reminders read and its delivery records."""
from concurrent.futures import ThreadPoolExecutor
from statistics import median
from time import perf_counter
from uuid import uuid4

import psycopg
import pytest

from db.tests.test_chat_lock_order_db import _f1_answer
from db.tests.test_request_record import as_person, begin, call, db, delegate, new_chat, team  # noqa: F401


@pytest.fixture
def scene(app_stack):
    people = team.__wrapped__(app_stack)
    with db(app_stack) as conn:
        yield conn, people


def read(c, t, person=None):
    with as_person(c, person or t['member'], t['ws']):
        return call(c, 'kalmex_open_items', t['ws'])


def chat(t, person=None):
    return new_chat(t['s'], person or t['member'], t['ws'])


def work(c, t, cid, person=None):
    person = person or t['member']
    rid, _ = begin(c, person, t['ws'], cid)
    wid = delegate(c, person, t['ws'], rid, 'Prepare the figures', kind='quick', executor='inline')['work_item_id']
    c.execute("update public.kalmex_work_items set state = 'running' where id = %s", (wid,))
    c.execute("update public.kalmex_work_items set state = 'waiting_info' where id = %s", (wid,))
    return wid


def reply(c, t, cid, message='Hello'):
    return _f1_answer(c, t, t['member'], cid, message, 'A complete reply.')


def delivery(c, t, cid, rid, mode='claim'):
    with as_person(c, t['member'], t['ws']):
        return call(c, 'kalmex_open_item_claim', t['ws'], cid, rid, mode)


def test_answered_elsewhere_leaves_on_refresh_and_link_keeps_its_request(scene):
    c, t = scene
    destination, current = chat(t), chat(t)
    wid = work(c, t, destination)
    rid = reply(c, t, current)
    items = delivery(c, t, current, rid)['items']
    item = next(i for i in items if i['id'] == wid)
    assert item['chat_id'] == destination and item['request_id']
    c.execute("update public.kalmex_work_items set state = 'running' where id = %s", (wid,))
    assert wid not in {i['id'] for i in delivery(c, t, current, rid, 'check')['items']}


def test_current_chat_is_never_in_its_line(scene):
    c, t = scene
    current = chat(t)
    rid = reply(c, t, current)
    wid = work(c, t, current)
    assert wid not in {i['id'] for i in delivery(c, t, current, rid)['items']}


def test_admin_member_and_removed_member(scene):
    c, t = scene
    member_chat, admin_chat = chat(t), chat(t, t['admin'])
    member_work = work(c, t, member_chat)
    admin_work = work(c, t, admin_chat, t['admin'])
    assert member_work in {i['id'] for i in read(c, t)}
    assert admin_work not in {i['id'] for i in read(c, t)}
    assert admin_work in {i['id'] for i in read(c, t, t['admin'])}
    assert member_work not in {i['id'] for i in read(c, t, t['admin'])}
    with as_person(c, t['member'], t['ws']):
        call(c, 'kalmex_chat_share', t['ws'], member_chat, True)
    assert member_work not in {i['id'] for i in read(c, t, t['admin'])}
    with pytest.raises(psycopg.errors.InsufficientPrivilege) as exc:
        read(c, t, t['other'])
    assert getattr(exc.value, 'sqlstate', None) == '42501'
    with c.transaction(force_rollback=True):
        c.execute('delete from public.workspace_members where workspace_id = %s and user_id = %s',
                  (t['ws'], t['member'].user_id))
        with pytest.raises(psycopg.errors.InsufficientPrivilege) as exc:
            read(c, t)
        assert getattr(exc.value, 'sqlstate', None) == '42501'


def test_finished_or_stopping_work_is_not_waiting(scene):
    c, t = scene
    cid = chat(t)
    wid = work(c, t, cid)
    c.execute('update public.kalmex_work_items set stop_requested_at = now() where id = %s', (wid,))
    assert wid not in {i['id'] for i in read(c, t)}


def test_two_replies_and_two_devices_claim_one_line(scene):
    c, t = scene
    other_chat = chat(t)
    for _ in range(3):
        work(c, t, other_chat)
    current = chat(t)
    first, second = reply(c, t, current, 'Stop'), reply(c, t, current, 'Hello')
    def claim(rid):
        with db(t['s']) as other:
            return bool(delivery(other, t, current, rid)['items'])
    with ThreadPoolExecutor(max_workers=3) as pool:
        assert sum(pool.map(claim, (first, first, second))) == 1
    assert not claim(first)


def test_forty_waiting_items_and_read_median_with_200_works(scene):
    c, t = scene
    destination = chat(t)
    ids = [work(c, t, destination) for _ in range(200)]
    c.execute("update public.kalmex_work_items set state = 'running' where id = any(%s::uuid[])", (ids[40:],))
    samples = []
    for _ in range(15):
        start = perf_counter()
        items = read(c, t)
        samples.append((perf_counter() - start) * 1000)
    measured = median(samples)
    print(f'open items median with 200 works: {measured:.2f} ms')
    assert set(ids[:40]) <= {i['id'] for i in items}
    assert measured <= 50
    current = chat(t)
    line = delivery(c, t, current, reply(c, t, current))
    assert len(line['items']) == 2 and line['more'] == 38


def approval(c, t, cid, expires='2 days', status='pending', outside=True):
    rid = reply(c, t, cid)
    c.execute('set session_replication_role = replica')
    try:
        c.execute("update public.kalmex_requests set routing = jsonb_build_object('tainted', false, 'outside', %s::boolean) "
                  'where id = %s', (outside, rid))
    finally:
        c.execute('set session_replication_role = origin')
    return str(c.execute(
        "insert into public.kalmex_chat_approvals (user_id, conversation_id, turn_id, author_id, "
        "kind, title, expires_at, status) values (%s, %s, %s, %s, 'email.send', 'Email to Dana', "
        "now() + %s::interval, %s) returning id", (t['ws'], cid, rid, t['member'].user_id, expires, status)
    ).fetchone()[0])


def test_expired_and_refused_approval_are_excluded_and_outside_title_is_hidden(scene):
    c, t = scene
    cid = chat(t)
    outside = approval(c, t, cid)
    clean = approval(c, t, cid, outside=False)
    expired = approval(c, t, cid, expires='-1 minute')
    refused = approval(c, t, cid, status='rejected')
    items = {i['id']: i for i in read(c, t)}
    assert items[outside]['title'] is None and items[outside]['email']
    assert items[clean]['title'] == 'Email to Dana'
    assert expired not in items and refused not in items


def test_an_approval_asked_by_work_goes_by_the_name_of_the_work(scene):
    """Seen on 14 Dec: "What waits for me?" said an approval had no title, because background work had asked for it. The card is
    a historical approval: no turn, the work in its data."""
    c, t = scene
    cid = chat(t)
    named, works = {}, {}
    for outside in (False, True):
        rid, _ = begin(c, t['member'], t['ws'], cid)
        wid = delegate(c, t['member'], t['ws'], rid, 'Renew the van insurance', kind='quick', executor='inline')['work_item_id']
        c.execute('set session_replication_role = replica')
        try:
            c.execute("update public.kalmex_requests set routing = jsonb_build_object('tainted', false, 'outside', %s::boolean) "
                      'where id = %s', (outside, rid))
        finally:
            c.execute('set session_replication_role = origin')
        named[outside] = str(c.execute(
            "insert into public.kalmex_chat_approvals (user_id, conversation_id, author_id, kind, title, payload, "
            "expires_at, status) values (%s, %s, %s, 'task.create', 'Words of a page it read', "
            "jsonb_build_object('work_item_id', %s::text, 'request_id', %s::text), now() + interval '1 day', 'pending') "
            'returning id', (t['ws'], cid, t['member'].user_id, wid, rid)).fetchone()[0])
        works[outside] = wid
    items = {i['id']: i for i in read(c, t)}
    assert items[named[False]]['title'] == 'Renew the van insurance'
    assert items[named[True]]['title'] is None
    # the card of a stopped or forgotten work waits for nobody
    c.execute('update public.kalmex_work_items set stop_requested_at = now() where id = %s', (works[False],))
    c.execute("update public.kalmex_work_items set reason_code = 'forgotten' where id = %s", (works[True],))
    assert not set(named.values()) & {i['id'] for i in read(c, t)}


def test_trash_and_forgotten_work_are_excluded(scene):
    c, t = scene
    trash, forgotten = chat(t), chat(t)
    trashed_item, forgotten_item = work(c, t, trash), work(c, t, forgotten)
    # The trash writer ordinarily blocks a chat with active work. Plant the two recorded states together.
    c.execute('insert into public.kalmex_chat_trash (user_id, chat_id, author_id, trashed_by) values (%s, %s, %s, %s)',
              (t['ws'], trash, t['member'].user_id, t['member'].user_id))
    c.execute("update public.kalmex_work_items set reason_code = 'forgotten' where id = %s", (forgotten_item,))
    assert not {trashed_item, forgotten_item} & {i['id'] for i in read(c, t)}


def age_delivery(c, t):
    c.execute("update kalmex_private.open_item_delivery set shown_at = now() - interval '25 hours', "
              "dismissed_at = case when dismissed_at is not null then now() - interval '25 hours' end "
              'where user_id = %s', (t['ws'],))


def test_dismissed_item_returns_only_when_urgent_and_after_daily_limit(scene):
    c, t = scene
    aid = approval(c, t, chat(t))
    now_chat = chat(t)
    rid = reply(c, t, now_chat)
    assert delivery(c, t, now_chat, rid)['items'][0]['id'] == aid
    delivery(c, t, now_chat, rid, 'dismiss')
    assert not delivery(c, t, now_chat, rid, 'check')['items']
    age_delivery(c, t)
    current = chat(t)
    assert not delivery(c, t, current, reply(c, t, current))['items']
    c.execute("update public.kalmex_chat_approvals set expires_at = now() + interval '23 hours' where id = %s", (aid,))
    current = chat(t)
    assert delivery(c, t, current, reply(c, t, current))['items'][0]['id'] == aid
    current = chat(t)
    assert not delivery(c, t, current, reply(c, t, current))['items']


def test_idle_reply_is_eligible_and_delivery_route_uses_the_same_read(scene):
    c, t = scene
    aid = approval(c, t, chat(t))
    current = chat(t)
    prior = reply(c, t, current)
    second = reply(c, t, current)
    assert not delivery(c, t, current, second)['items']
    c.execute('set session_replication_role = replica')
    try:
        c.execute("update public.kalmex_requests set created_at = now() - interval '4 hours 1 minute' where id = %s",
                  (prior,))
    finally:
        c.execute('set session_replication_role = origin')
    token = t['member'].token
    s = t['s']
    result = s.call('GET', '/background/open-items', token, t['ws'])
    assert result.status_code == 200 and result.json()['rows'][0]['id'] == aid
    result = s.call('POST', f'/brain/v2/chats/{current}/requests/{second}/open-items?mode=claim', token, t['ws'])
    assert result.status_code == 200 and result.json()['items'][0]['id'] == aid


def test_expiry_outranks_unconfirmed_and_cost_limit_even_while_paused(scene):
    c, t = scene
    cid = chat(t)
    wid = work(c, t, cid)
    c.execute("update public.kalmex_work_items set state = 'running' where id = %s", (wid,))
    c.execute("update public.kalmex_work_items set state = 'failed', reason_code = 'month_budget', finished_at = now() "
              "where id = %s", (wid,))
    rid = reply(c, t, cid)
    receipt = str(c.execute(
        "insert into public.kalmex_agent_receipts (user_id, conversation_id, turn_id, author_id, outcome_key, "
        "action, kind, status, detail) values (%s, %s, %s, %s, 'reply-check', 'Send an email', 'send', 'failed', "
        "'{\"outcome\":\"unknown\"}') returning id", (t['ws'], cid, rid, t['member'].user_id)
    ).fetchone()[0])
    aid = approval(c, t, cid)
    c.execute("insert into public.kalmex_agent_settings (user_id, paused) values (%s, true) "
              "on conflict (user_id) do update set paused = true", (t['ws'],))
    assert [(i['id'], i['kind']) for i in read(c, t)] == [
        (aid, 'approval'), (receipt, 'not_confirmed'), (wid, 'cost_limit'),
    ]
    current = chat(t)
    display = reply(c, t, current)
    line = delivery(c, t, current, display)
    assert [i['id'] for i in line['items']] == [aid, receipt]
    assert line['more'] == 1
    saved = records(c, t, current)[display]
    assert saved['more'] == 1 and saved['items'][1]['request_id'] == rid
    assert saved['items'][1]['status'] == 'waiting'
    c.execute("update public.kalmex_agent_receipts set detail='{}', status='done' where id=%s", (receipt,))
    assert records(c, t, current)[display]['items'][1]['status'] == 'done'
    c.execute("update kalmex_private.open_item_delivery set shown_at=now()-interval '1 hour' where user_id=%s",
              (t['ws'],))
    other = chat(t)
    display = reply(c, t, other)
    delivery(c, t, other, display)
    cost = records(c, t, other)[display]['items'][0]
    assert (cost['id'], cost['kind'], cost['status']) == (wid, 'cost_limit', 'waiting')


def records(c, t, cid, person=None):
    with as_person(c, person or t['member'], t['ws']):
        return call(c, 'kalmex_open_item_rows', t['ws'], cid)


def test_answer_record_isolation_and_restore(scene):
    c, t = scene
    source, current = chat(t), chat(t)
    aid = approval(c, t, source)
    rid = reply(c, t, current)
    delivery(c, t, current, rid)
    with as_person(c, t['member'], t['ws']):
        for cid in (source, current):
            call(c, 'kalmex_chat_share', t['ws'], cid, True)
    line = records(c, t, current)[rid]
    item = line['items'][0]
    assert item['id'] == aid and item['status'] == 'waiting' and item['title'] is None
    assert item['chat_id'] == source and item['shown_at']
    assert records(c, t, current, t['admin']) == {}
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        records(c, t, current, t['other'])
    for path, method in [(f'/history/threads/{current}', 'GET'),
                         (f'/brain/v2/chats/{current}/requests/{rid}/open-items?mode=dismiss', 'POST')]:
        assert t['s'].call(method, path, t['other'].token, t['other_ws']).status_code == 404
    with pytest.raises(psycopg.errors.InsufficientPrivilege), as_person(c, t['other'], t['other_ws']):
        call(c, 'kalmex_open_item_rows', t['other_ws'], current)
    for person, expected in [(t['member'], {rid: line}), (t['admin'], {})]:
        result = t['s'].call('GET', f'/history/threads/{current}?compact=true', person.token, t['ws'])
        assert result.status_code == 200 and result.json()['open_items'] == expected
    for cid in (current, source):
        c.execute('insert into public.kalmex_chat_trash (user_id, chat_id, author_id, trashed_by) values (%s,%s,%s,%s)',
                  (t['ws'], cid, t['member'].user_id, t['member'].user_id))
        if cid == current:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                records(c, t, current)
        else:
            assert not records(c, t, current)
        c.execute('delete from public.kalmex_chat_trash where chat_id = %s', (cid,))
        assert records(c, t, current)[rid] == line


def test_daily_redelivery_preserves_both_answers_and_live_decisions(scene):
    c, t = scene
    source, current = chat(t), chat(t)
    ids = [approval(c, t, source, outside=False) for _ in range(3)]
    rid = reply(c, t, current)
    delivery(c, t, current, rid)
    age_delivery(c, t)
    again = chat(t)
    second = reply(c, t, again)
    delivery(c, t, again, second)
    for value, expected in [('approved', 'approved'), ('rejected', 'refused')]:
        c.execute('update public.kalmex_chat_approvals set status=%s where id=%s', (value, ids[0]))
        for cid, request in [(current, rid), (again, second)]:
            line = records(c, t, cid)[request]
            assert line['more'] == 1
            assert [x['id'] for x in line['items']] == ids[:2]
            assert line['items'][0]['status'] == expected and line['items'][0]['title'] == 'Email to Dana'
    c.execute("update public.kalmex_chat_approvals set expires_at=now() - interval '1 minute' where id=%s", (ids[1],))
    assert records(c, t, current)[rid]['items'][1]['status'] == 'expired'


def test_dismissal_keeps_time_and_work_completion(scene):
    c, t = scene
    wid = work(c, t, chat(t))
    current = chat(t)
    rid = reply(c, t, current)
    delivery(c, t, current, rid)
    delivery(c, t, current, rid, 'dismiss')
    item = records(c, t, current)[rid]['items'][0]
    assert item['dismissed_at'] and item['status'] == 'waiting'
    age_delivery(c, t)
    again = chat(t)
    assert not delivery(c, t, again, reply(c, t, again))['items']
    c.execute("update public.kalmex_work_items set state='running' where id=%s", (wid,))
    assert records(c, t, current)[rid]['items'][0]['status'] == 'done'


def test_lookup_links_are_the_read_even_when_decided_before_answer(scene):
    from db.tests.test_two_releases_together_db import role_request

    c, t = scene
    first, second, current = chat(t), chat(t), chat(t)
    ids = [approval(c, t, cid) for cid in (first, second)]
    rid, lease, _, _ = role_request(c, {**t, 'owner': t['member']}, cid=current, message='What waits for me?')
    with as_person(c, t['admin'], t['ws']):
        assert not call(c, 'kalmex_open_item_lookup', t['ws'], rid)
    with as_person(c, t['member'], t['ws']):
        rows = call(c, 'kalmex_open_item_lookup', t['ws'], rid)
        assert [i['id'] for i in rows] == ids
        call(c, 'kalmex_request_note_v2', t['ws'], rid, lease, 'lookup.done',
             {'item': 'work.open_items', 'op': 'list', 'recorded': True}, str(uuid4()))
    assert records(c, t, current) == {}
    c.execute("update public.kalmex_chat_approvals set status='approved' where id=%s", (ids[0],))
    with as_person(c, t['member'], t['ws']):
        call(c, 'kalmex_request_outcome', t['ws'], rid, {'outcome': 'answer', 'answer': {'text': 'The list.'}}, lease)
    assert not delivery(c, t, current, rid)['items']
    line = records(c, t, current)[rid]
    assert line['listed'] and [i['chat_id'] for i in line['items']] == [first, second]
    assert [i['status'] for i in line['items']] == ['approved', 'waiting']
    assert not any(i['title'] for i in line['items'])
