"""The request record on the database: a reader of a shared chat may read its messages and changes nothing of them, by no
door: not the row, not the words, not the answer, not the end.
"""
from __future__ import annotations

import psycopg
import pytest

from db.tests.test_request_record import as_person, call, card_event, commit, db, hold, new_chat, team, waiting_card  # noqa: F401


def test_a_reader_of_a_shared_chat_reads_its_messages_and_changes_nothing_of_them(team):
    s, ws, owner, member, admin = team['s'], team['ws'], team['owner'], team['member'], team['admin']
    cid = new_chat(s, owner, ws)
    r = s.call('POST', f'/history/threads/{cid}/share', owner.token, ws, json={'shared': True})
    assert r.status_code == 200 and r.json()['shared'] is True, r.text
    with db(s) as c:
        rid, lease = hold(c, owner, ws, cid, 'Find the solar tenders')
        card = waiting_card(c, ws, cid, owner, rid)
        for reader in (member, admin):
            with as_person(c, reader, ws):        # the reader reads the shared message (so the id is known to them)
                assert c.execute('select count(*) from public.kalmex_requests where id = %s', (rid,)).fetchone()[0] == 1
            for change in (lambda: c.execute("update public.kalmex_requests set state = 'failed' where id = %s", (rid,)),
                           lambda: call(c, 'kalmex_request_live', ws, rid, 'answer', 'Forged words', 'conversation', lease, 1),
                           lambda: call(c, 'kalmex_request_outcome_v4', ws, rid, {'outcome': 'answer', 'answer': {'text': 'x'}}, lease),
                           lambda: call(c, 'kalmex_request_answer', ws, rid, {'kind': 'answer', 'text': 'x'}),
                           lambda: call(c, 'kalmex_request_fail', ws, rid, {'code': 'x'}, lease),
                           lambda: call(c, 'kalmex_request_fail', ws, rid, {'code': 'x'}),
                           lambda: call(c, 'kalmex_front_beat', ws, rid, lease, True),
                           lambda: call(c, *card_event(ws, card))):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with as_person(c, reader, ws):
                        change()
        row = c.execute('select state, live_text, outcome from public.kalmex_requests where id = %s', (rid,)).fetchone()
        assert row == ('received', None, None), row
        assert commit(c, owner, ws, rid, lease, 'Three are open.')['state'] == 'answered'
