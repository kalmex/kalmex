"""Who may see and undo what through the Action log, what a stopped work's list tells, and that a chat deleted for good takes its
mail drafts along: attacks on the real routes and database."""
from __future__ import annotations

import json
import uuid

import pytest

from db.tests.test_actions_registry_db import window
from db.tests.test_registry_costs_rights import client_of
from db.tests.test_request_record import as_person, begin, call, db, new_chat, team  # noqa: F401

pytestmark = pytest.mark.isolation


def fact(c, ws, who, cid, rid, value, *, subject, scope='business', role='owner', replaces=None, status='active'):
    fid = str(uuid.uuid4())
    if replaces:
        c.execute("update public.kalmex_stated_facts set status='replaced', replaced_at=now() where id=%s", (replaces,))
    c.execute("insert into public.kalmex_stated_facts (id, user_id, scope, person_id, subject, label, value, authority, source_kind, "
              "source_quote, stated_at, stated_by, stated_by_role, source_thread_id, source_turn_id, replaces_id, status) values "
              "(%s,%s,%s,%s,%s,'Door code',%s,3,'chat',%s,now(),%s,%s,%s,%s,%s,%s)",
              (fid, ws, scope, who.user_id if scope == 'personal' else None, subject, value, value, who.user_id, role, cid, rid,
               replaces, status))
    if replaces:
        c.execute('update public.kalmex_stated_facts set replaced_by_id=%s where id=%s', (fid, replaces))
    return fid


def key_of(c, fid, kind='kept'):
    return c.execute('select id::text from kalmex_private.action_events where fact_id=%s and kind=%s', (fid, kind)).fetchone()[0]


def value_in_force(c, ws, subject):
    return [r[0] for r in c.execute("select value from public.kalmex_stated_facts where user_id=%s and subject=%s and status='active'",
                                    (ws, subject)).fetchall()]


def ended(c, rid, state='failed'):
    c.execute("update public.kalmex_requests set state=%s, finished_at=now(), failure='{\"code\":\"x\",\"plain_key\":\"x\"}' where id=%s", (state, rid))
    c.execute("update public.kalmex_chat_turns set status='failed' where id=%s", (rid,))


def test_undo_rules_under_change_and_race(team):
    """Four presses at once are one undo, and no press brings back a value that was forgotten since."""
    import threading
    t = team
    s, ws, owner = t['s'], t['ws'], t['owner']
    cid = new_chat(s, owner, ws)
    with db(s) as c:
        r1, _ = begin(c, owner, ws, cid, 'The door code is 1111')
        a = fact(c, ws, owner, cid, r1, '1111', subject='door.code')
        r2, _ = begin(c, owner, ws, cid, 'The door code is 2222')
        b = fact(c, ws, owner, cid, r2, '2222', subject='door.code', replaces=a)
        ka, kb = key_of(c, a), key_of(c, b)
        path = f'/brain/v2/chats/{cid}/requests/{r2}/facts/{b}/undo'
        undo = lambda path: s.call('POST', path, owner.token, ws).json()
        got = []
        presses = [threading.Thread(target=lambda: got.append(undo(path))) for _ in range(4)]
        [x.start() for x in presses]; [x.join() for x in presses]
        assert got + [undo(path)] == [{'state': 'undone', 'undone': True}] * 5
        assert value_in_force(c, ws, 'door.code') == ['1111']
        rows = c.execute("select id::text, status from public.kalmex_stated_facts where user_id=%s and subject='door.code'", (ws,)).fetchall()
        assert len(rows) == 3, 'four presses are one undo'
        now = next(i for i, status in rows if status == 'active')
        assert s.call('POST', f'/facts/{now}/forget', owner.token, ws).status_code == 200
        assert [x['can'] for x in window(s, owner, ws, rows=f'{ka},{kb}')['rows']] == [[], []]
        undo(path)
        assert undo(f'/brain/v2/chats/{cid}/requests/{r1}/facts/{a}/undo')['undone'] is False
        assert value_in_force(c, ws, 'door.code') == [], 'no press brings a forgotten value back'


def test_direct_calls_open_nothing_of_others(team):
    t = team
    s, ws, owner, member, admin, other = t['s'], t['ws'], t['owner'], t['member'], t['admin'], t['other']
    cid = new_chat(s, member, ws)
    with db(s) as c:
        r1, _ = begin(c, member, ws, cid, 'My own locker code is 6666')
        a = fact(c, ws, member, cid, r1, '6666', subject='locker.code', scope='personal', role='member')
        b = fact(c, ws, member, cid, r1, '7777', subject='shed.code', role='member')
        ka, kb = key_of(c, a), key_of(c, b)
    for who in (owner, admin, other):
        for p_ws in {ws, t['other_ws']}:
            for model in (False, True):
                r = s.rpc('kalmex_action_facts', who, p_ws, p_user=p_ws, p_events=[ka, kb], p_for_model=model)
                assert '6666' not in r.text and '7777' not in r.text
        r = s.rpc('kalmex_actions_registry_v4', who, ws, p_user=ws, p_from=None, p_to=None, p_limit=50, p_error_codes={},
                  p_for_model=False, p_work_ids=None, p_keys=[ka, kb, r1])
        assert ka not in r.text and kb not in r.text and cid not in r.text, 'at most the time and the end of the action'
        path = f'/brain/v2/chats/{cid}/requests/{r1}/facts/{b}/undo'
        r = s.call('POST', path, who.token, ws)
        assert r.status_code in (403, 404), r.text
    # another own chat with the id of somebody else's fact
    mine = new_chat(s, owner, ws)
    assert s.call('POST', f'/brain/v2/chats/{mine}/requests/{r1}/facts/{b}/undo', owner.token, ws).status_code == 404
    with db(s) as c:
        assert value_in_force(c, ws, 'shed.code') == ['7777']
    anon = s.stack.anon_key
    import httpx
    r = httpx.post(f'{s.stack.url}/rest/v1/rpc/kalmex_action_facts', headers={'apikey': anon, 'Authorization': f'Bearer {anon}'},
                   json={'p_user': ws, 'p_events': [ka], 'p_for_model': False})
    assert r.status_code >= 400


def test_a_deleted_chat_takes_its_mail_drafts_with_it(team):
    t = team
    s, ws, owner = t['s'], t['ws'], t['owner']
    cid, stays = new_chat(s, owner, ws), new_chat(s, owner, ws)
    client = client_of(t, owner)
    for chat in (cid, stays):
        client.table('kalmex_mail_drafts').insert({'user_id': ws, 'conversation_id': chat, 'body': {'text': 'Private mail words'}}).execute()
    left = lambda: {str(r[0]) for r in c.execute('select conversation_id from public.kalmex_mail_drafts where user_id=%s', (ws,)).fetchall()}
    with db(s) as c:
        assert s.call('DELETE', f'/chats/{cid}', owner.token, ws).status_code == 200
        assert [r['conversation_id'] for r in client.table('kalmex_mail_drafts').select('conversation_id').execute().data] == [stays]
        assert cid in left(), 'a chat in the trash can still come back whole'
        r = s.call('DELETE', f'/chats/{cid}/erase', owner.token, ws)
        assert r.status_code == 200, r.text
        assert left() == {stays}


def test_what_a_stopped_work_found_is_told_to_its_readers_only_and_its_mails_to_its_author(team):
    from services.vault import seal_resume

    from db.tests.test_registry_work_db import quick_item
    t = team
    s, ws, owner, member, admin, other = t['s'], t['ws'], t['owner'], t['member'], t['admin'], t['other']
    cid = new_chat(s, member, ws)
    with db(s) as c:
        wid, rid = quick_item(c, member, ws, cid, 'Look for a locksmith')
        cp = {'research': [{'searched': True, 'query': 'locksmith', 'results': [{'url': 'https://example.com/a', 'title': 'Locks'}]}],
              'messages': [{'parts': [{'t': 'result', 'id': 'x', 'name': 'read_email', 'content': json.dumps(
                  {'source_tool': 'read_email', 'available': True, 'data': {'message': {'id': 'box:1', 'subject': 'Secret subject'}}})}]}]}
        c.execute("update public.kalmex_work_items set state='stopped', finished_at=now(), checkpoint=%s where id=%s",
                  (json.dumps(seal_resume(ws, 'work', str(wid), 'checkpoint', cp)), wid))
        ended(c, rid, 'stopped')

        def found(who, workspace=ws, chat=cid):
            r = s.call('GET', f'/brain/v2/chats/{chat}/state?found={rid}', who.token, workspace)
            return r.status_code, r.text
        assert 'locksmith' in found(member)[1]
        for who in (owner, admin):
            assert found(who)[0] == 404
            mine = new_chat(s, who, ws)
            assert 'locksmith' not in found(who, chat=mine)[1]
        assert found(other)[0] in (403, 404) and found(other, t['other_ws'])[0] == 404
        c.execute('update public.kalmex_chat_directory set shared_at=now() where id=%s', (cid,))
        assert 'locksmith' in found(admin)[1] and 'Secret subject' not in found(admin)[1]
