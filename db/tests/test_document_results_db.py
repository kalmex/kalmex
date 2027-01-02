"""Private data: a document an answer made, saved as a result of its chat, on a database built with every migration, through
the real functions, backend and PostgREST.

    1  a document gives ONE result in History for its message's chat, saved again or not, its author the chat's author, its
        title and its text the document's
    2  each person's document is private like their chat: the owner, an admin and a member each list and reopen only
        their own (GET /history/results, GET /history/results/{rid}: 404 for another's), and as the signed-in role in
        SQL the view and the table give another's document to nobody
    3  shared by its author (POST /history/results/{rid}/share), the business reads it; unshared, nobody again
Fakes only: no model, no outside service.
"""
from __future__ import annotations

import uuid

import pytest

from db.tests.test_request_record import as_person, begin, call, db, new_chat, team  # noqa: F401

REPORT = '# Wasting less bread\n\nBake to demand.\n\n## Steps\n- Count what is left each day. MARK-{who}'


def save_document(c, person, ws, chat, title, text, times=1) -> tuple[str, str]:
    """A document made by an answer in `chat`, saved as the chat saves every document: (its result, its message)."""
    rid, _ = begin(c, person, ws, chat, f'Write a report {uuid.uuid4().hex[:6]}')
    job = str(uuid.uuid4())
    for _ in range(times):
        with as_person(c, person, ws):
            result = call(c, 'kalmex_mind_document', ws, rid, job, title, text)['result_id']
    return result, rid


@pytest.fixture(scope='module')
def reports(team):
    t = dict(team)
    s = t['s']
    t['admin_chat'] = new_chat(s, t['admin'], t['ws'])
    out = {}
    with db(s) as c:
        for who in ('owner', 'admin', 'member'):
            title = f'Report of the {who}'
            _, rid = save_document(c, t[who], t['ws'], t[f'{who}_chat'], title, REPORT.format(who=who), times=2)
            res = c.execute("select id, author_id, conversation_id, title, answer from public.kalmex_chat_results "
                            "where user_id = %s and details ->> 'request_id' = %s", (t['ws'], rid)).fetchall()
            out[who] = {'rid': rid, 'rows': res, 'title': title}
    return t, out


def test_w1_one_result_in_the_messages_chat_with_the_chats_author(reports):
    t, out = reports
    for who, got in out.items():
        assert len(got['rows']) == 1, (who, got['rows'])
        rid, author, chat, title, answer = got['rows'][0]
        assert str(author) == str(t[who].user_id) and str(chat) == str(t[f'{who}_chat'])
        assert title == got['title'] and answer == REPORT.format(who=who)


def test_w2_each_document_is_private_to_its_author(reports):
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
