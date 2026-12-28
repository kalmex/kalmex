"""S18 - WORK-ANSWER-RESULTS (level A, private data): a work's report answer saved as a result of its chat, on a
database built with every migration, through the real functions, backend and PostgREST.

    W1  the engine's save of a report answer (the payload the previous release built for it: no
        title, no chat, no author) through kalmex_work_made_save gives ONE result in History for the work's chat, its
        author the chat's author, its title the work item's, its answer the report; a replay keeps one
    W2  each person's report is private like their chat: the owner, an admin and a member each list and reopen only
        their own (GET /history/results, GET /history/results/{rid}: 404 for another's), and as the signed-in role in
        SQL the view and the table give another's report to nobody
    W3  shared by its author (POST /history/results/{rid}/share), the business reads it; unshared, nobody again
Fakes only: no model, no outside service.
"""
from __future__ import annotations

import uuid

import pytest

from db.tests.test_b4_planner_db import take
from db.tests.test_request_record import as_person, begin, call, db, delegate, team  # noqa: F401

REPORT = '# Wasting less bread\n\nBake to demand.\n\n## Steps\n- Count what is left each day. MARK-{who}'


def running(c, t, who):
    """A quick work item of `who` running in `who`'s own private chat, its inline lease taken: (wid, rid, lease)."""
    person, chat = t[who], t[f'{who}_chat']
    rid, _ = begin(c, person, t['ws'], chat, f'Write a report {uuid.uuid4().hex[:6]}')
    wid = delegate(c, person, t['ws'], rid, kind='quick', executor='inline')['work_item_id']
    lease = take(c, t['ws'], 'work', wid, 'inline')['token']
    with c.transaction():
        call(c, 'kalmex_work_update', t['ws'], wid, lease, {'state': 'running', 'heartbeat': True})
    return wid, rid, lease


def engine_payload(wid, who):
    """What the engine sends for a report answer (engine `_save_made` with no document made): the ids from the work
    item, no title (the work item's own), no chat and no author (the database sets them)."""
    job = str(uuid.uuid5(uuid.NAMESPACE_URL, f'kalmex:made:{wid}:0'))
    return {'job_id': job, 'output_id': str(uuid.uuid5(uuid.NAMESPACE_URL, f'kalmex:output:{job}')), 'title': '',
            'context': {'brief': {'_owner_original_request': 'Write a report'}, 'medium': 'report'},
            'result': {'answer': REPORT.format(who=who), 'format': 'report', 'model': 'claude-opus-5-5'}}


@pytest.fixture(scope='module')
def reports(team):
    t = dict(team)
    s = t['s']
    from db.tests.test_request_record import new_chat
    t['admin_chat'] = new_chat(s, t['admin'], t['ws'])
    out = {}
    with db(s) as c:
        for who in ('owner', 'admin', 'member'):
            wid, rid, lease = running(c, t, who)
            m = engine_payload(wid, who)
            with c.transaction():
                call(c, 'kalmex_work_made_save', t['ws'], wid, lease, m)
            with c.transaction():                     # the replay of the same answer path
                call(c, 'kalmex_work_made_save', t['ws'], wid, lease, m)
            res = c.execute('select id, author_id, conversation_id, title, answer from public.kalmex_chat_results '
                            'where user_id = %s and job_id = %s', (t['ws'], m['job_id'])).fetchall()
            title = c.execute('select title from public.kalmex_work_items where id = %s', (wid,)).fetchone()[0]
            out[who] = {'wid': wid, 'rid': rid, 'rows': res, 'title': title}
    return t, out


def test_w1_one_result_in_the_works_chat_with_the_chats_author(reports):
    t, out = reports
    for who, got in out.items():
        assert len(got['rows']) == 1, (who, got['rows'])
        rid, author, chat, title, answer = got['rows'][0]
        assert str(author) == str(t[who].user_id) and str(chat) == str(t[f'{who}_chat'])
        assert title == got['title'] and answer == REPORT.format(who=who)


def test_w2_each_report_is_private_to_its_author(reports):
    t, out = reports
    s = t['s']
    for reader in ('owner', 'admin', 'member'):
        listed = s.call('GET', '/history/results?limit=50', t[reader].token, t['ws'])
        assert listed.status_code == 200, listed.text
        marks = {who for who in out if f'MARK-{who}' in listed.text}
        assert marks == {reader}, (reader, marks)
        for who, got in out.items():
            r = s.call('GET', f"/history/results/{got['rows'][0][0]}", t[reader].token, t['ws'])
            assert (r.status_code == 200) == (who == reader), (reader, who, r.status_code)
        with db(s) as c, as_person(c, t[reader], t['ws']):
            for table in ('kalmex_result_list', 'kalmex_chat_results'):
                rows = c.execute(f'select answer from public.{table} where user_id = %s', (t['ws'],)).fetchall()
                seen = {who for who in out for (a,) in rows if f'MARK-{who}' in (a or '')}
                assert seen == {reader}, (reader, table, seen)


def test_w3_shared_by_its_author_the_business_reads_it_and_unshared_nobody(reports):
    t, out = reports
    s = t['s']
    rid = out['owner']['rows'][0][0]
    r = s.call('POST', f'/history/results/{rid}/share', t['member'].token, t['ws'], json={'shared': True})
    assert r.status_code != 200, 'only the author shares'
    r = s.call('POST', f'/history/results/{rid}/share', t['owner'].token, t['ws'], json={'shared': True})
    assert r.status_code == 200, r.text
    try:
        assert s.call('GET', f'/history/results/{rid}', t['member'].token, t['ws']).status_code == 200
    finally:
        r = s.call('POST', f'/history/results/{rid}/share', t['owner'].token, t['ws'], json={'shared': False})
        assert r.status_code == 200, r.text
    assert s.call('GET', f'/history/results/{rid}', t['member'].token, t['ws']).status_code == 404


def test_w4_the_payload_cannot_name_another_chat_or_author(reports):
    """CHECK-WAR L-1 (its plant W2): a save whose payload names another person's chat and author is saved in the work's
    own chat with the chat's author; the database's values win."""
    t, _ = reports
    with db(t['s']) as c:
        wid, rid, lease = running(c, t, 'owner')
        m = engine_payload(wid, 'inject')
        m['context'] = {**m['context'], 'conversation_id': str(t['member_chat']), 'author_id': str(t['member'].user_id),
                        'turn_id': str(uuid.uuid4())}
        with c.transaction():
            call(c, 'kalmex_work_made_save', t['ws'], wid, lease, m)
        (author, chat), = c.execute('select author_id, conversation_id from public.kalmex_chat_results '
                                    'where user_id = %s and job_id = %s', (t['ws'], m['job_id'])).fetchall()
    assert str(author) == str(t['owner'].user_id) and str(chat) == str(t['owner_chat'])
