"""B3 fix round 4 on the database: the third check's plant M3 (it got through every test).

  stop by id      a reader of a shared chat may read its work but not stop it: `kalmex_work_stop` requires write
                  access to the chat (its author), so the reader is refused as no id and the work is unchanged; the
                  author stops it
"""
from __future__ import annotations

import psycopg
import pytest

from db.tests.test_request_record import (REFUSED, as_person, begin, call, db, delegate, engine,  # noqa: F401
                                          new_chat, team)


def test_a_reader_of_a_shared_chat_cannot_stop_its_work_by_id(team):
    s, ws, owner, member, admin = team['s'], team['ws'], team['owner'], team['member'], team['admin']
    cid = new_chat(s, owner, ws)
    r = s.call('POST', f'/history/threads/{cid}/share', owner.token, ws, json={'shared': True})
    assert r.status_code == 200 and r.json()['shared'] is True, r.text
    with db(s) as c:
        rid, _ = begin(c, owner, ws, cid, 'Find the solar tenders')
        wid = delegate(c, owner, ws, rid, 'Solar tenders', kind='quick', executor='inline')['work_item_id']
        engine(c, ws, wid, {'state': 'running'})            # B4: the engine's write, with its lease
        for reader in (member, admin):
            with as_person(c, reader, ws):        # the reader reads the shared work (so the id is known to them)
                assert c.execute('select count(*) from public.kalmex_work_items where id = %s', (wid,)).fetchone()[0] == 1
            with pytest.raises(psycopg.errors.InsufficientPrivilege, match=REFUSED):
                with as_person(c, reader, ws):
                    call(c, 'kalmex_work_stop', ws, wid)
        row = c.execute('select state, stop_requested_at from public.kalmex_work_items where id = %s', (wid,)).fetchone()
        assert row == ('running', None), row
        with as_person(c, owner, ws):              # the author may
            assert call(c, 'kalmex_work_stop', ws, wid)['stopping'] is True
