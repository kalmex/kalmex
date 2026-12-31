"""The request record on the database: a reader of a shared chat may read its work and changes nothing of it, by no
door: not the row, not the engine's update, not the stop.
"""
from __future__ import annotations

import psycopg
import pytest

from db.tests import earlier_work
from db.tests.test_request_record import as_person, begin, call, db, delegate, engine, new_chat, team  # noqa: F401


def test_a_reader_of_a_shared_chat_reads_its_work_and_changes_nothing_of_it(team):
    s, ws, owner, member, admin = team['s'], team['ws'], team['owner'], team['member'], team['admin']
    cid = new_chat(s, owner, ws)
    r = s.call('POST', f'/history/threads/{cid}/share', owner.token, ws, json={'shared': True})
    assert r.status_code == 200 and r.json()['shared'] is True, r.text
    with db(s) as c:
        rid, _ = begin(c, owner, ws, cid, 'Find the solar tenders')
        wid = delegate(c, owner, ws, rid, 'Solar tenders', kind='quick', executor='inline')['work_item_id']
        engine(c, ws, wid, {'state': 'running'})            # the engine's write, with its lease
        lease = c.execute("select token from kalmex_private.leases where subject = 'work' and subject_id = %s", (wid,)).fetchone()[0]
        for reader in (member, admin):
            with as_person(c, reader, ws):        # the reader reads the shared work (so the id is known to them)
                assert c.execute('select count(*) from public.kalmex_work_items where id = %s', (wid,)).fetchone()[0] == 1
            for change in (lambda: c.execute('update public.kalmex_work_items set stop_requested_at = now() where id = %s', (wid,)),
                           lambda: call(c, 'kalmex_work_update', ws, wid, lease, {'state': 'failed', 'reason_code': 'x'}),
                           lambda: earlier_work.stop(c, ws, wid)):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with as_person(c, reader, ws):
                        change()
        row = c.execute('select state, stop_requested_at from public.kalmex_work_items where id = %s', (wid,)).fetchone()
        assert row == ('running', None), row
        assert earlier_work.stop(c, ws, wid)['stopping'] is True
