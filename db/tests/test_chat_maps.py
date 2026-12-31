"""A shared chat does not share Maps, including direct database access."""
import uuid
from types import SimpleNamespace

import psycopg
import pytest

from db import migrate
from db.tests.test_item_number_backfill_db import _chat
from db.tests.test_account_security_review import person as signed_in
from db.tests.test_request_record import as_person, begin


def test_maps_only_for_asker_until_expiry(new_db):
    _, dsn = new_db
    migrate.apply_release(dsn, shim=True, log=lambda *_: None)
    with psycopg.connect(dsn, autocommit=True) as c:
        people = [signed_in(dsn, name) for name in ('owner', 'member', 'outsider')]
        owner, member, outsider = [p['id'] for p in people]
        sessions = {p['id']: p['session'] for p in people}

        def identity(pid):
            return SimpleNamespace(claims={'sub': pid, 'role': 'authenticated',
                                           'session_id': sessions[pid], 'aal': 'aal1'})

        ws, other, token = (str(uuid.uuid4()) for _ in range(3))
        for workspace, person, role in [(ws, owner, 'owner'), (ws, member, 'member'), (other, outsider, 'owner')]:
            if role == 'owner':
                c.execute("insert into public.workspaces(id, name, created_by) values (%s, 'Maps', %s)",
                          (workspace, person))
            c.execute('insert into public.workspace_members(workspace_id,user_id,role) values (%s,%s,%s)',
                      (workspace, person, role))
        cid = _chat(c, ws, owner)
        rid, _ = begin(c, identity(owner), ws, cid)
        c.execute('update public.kalmex_chat_directory set shared_at=now() where id=%s', (cid,))
        insert = """insert into public.kalmex_chat_maps(id,user_id,author_id,conversation_id,request_id,card)
                    values (%s,%s,%s,%s,%s,'{}') returning id"""
        read = 'select count(*) from public.kalmex_chat_maps'
        with as_person(c, identity(owner), ws):
            c.execute(insert, (token, ws, owner, cid, rid))
            assert c.execute(read).fetchone()[0] == 1
        for viewer, business in [(member, ws), (outsider, other)]:
            with as_person(c, identity(viewer), business):
                if viewer == member:
                    assert c.execute('select count(*) from public.kalmex_requests where id=%s', (rid,)).fetchone()[0]
                assert not c.execute(read).fetchone()[0]
            with pytest.raises(psycopg.errors.InsufficientPrivilege), as_person(c, identity(viewer), business):
                c.execute(insert, (uuid.uuid4(), ws, viewer, cid, rid))
        c.execute("update public.kalmex_chat_maps set created_at=now()-interval '7 months'")
        with as_person(c, identity(owner), ws):
            assert not c.execute(read).fetchone()[0]
