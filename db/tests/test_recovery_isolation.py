"""The recovery of a deleted document and of a deleted business, and the cross-business negative checks."""
import json
import uuid

import psycopg
import pytest

from db.tests.seed import Plan
from db.tests.test_recovery_restore import evidence
from db.tests.test_workspace_row_rules import rest

pytestmark = pytest.mark.isolation


@pytest.fixture()
def world(app_stack, monkeypatch):
    from routers import recovery
    from services import feature_flags
    monkeypatch.setattr(recovery, 'flag_on', lambda *_: True)
    monkeypatch.setattr(feature_flags, 'flag_on', lambda *_: True)
    s = app_stack
    a, wa = s.owner_with_workspace('Analytics A')
    other, wb = s.owner_with_workspace('Analytics B')
    return s, a, wa, other, wb


def call(world, method, path, body=None):
    s, a, wa, _, _ = world
    return s.call(method, path, a.token, wa, **({'json': body} if body is not None else {}))


def test_other_business_cannot_read_write_call_or_restore(world):
    s, a, wa, other, wb = world
    with psycopg.connect(s.stack.dsn()) as c:
        rows = Plan.read(c).seed(c, wa, 'private-a')
    doc = rows['kalmex_conversation_sources'][0]['id']
    denied = 0
    assert s.call('GET', '/recovery/items', other.token, wa).status_code == 403
    denied += 1
    r = s.call('POST',f'/recovery/documents/{doc}/restore',other.token,wb)
    assert r.status_code == 404, r.text
    denied += 1
    for header, target in ((wb,wb), (wb,wa), (wa,wa)):
        r = rest(s,'POST','rpc/kalmex_recover_document',other.token,header,json={'p_user':target,'p_document':doc})
        assert r.status_code in (400,403), r.text
        denied += 1
    r = rest(s,'GET','kalmex_conversation_sources',other.token,wb,params={'user_id':'eq.'+wa})
    assert r.status_code == 200 and r.json() == []
    denied += 1
    evidence('authorization', {'attempts':denied,'successes':0,'passed':True})


def test_soft_delete_recover_and_expire_documents(world):
    s, a, wa, _, _ = world
    import hashlib
    from services.supabase_client import service_scope, get_supabase
    data = b'%PDF-1.7 recovery fixture'
    digest = hashlib.sha256(data).hexdigest()
    path = f'sources/{wa}/{digest}'
    with psycopg.connect(s.stack.dsn()) as c:
        rows = Plan.read(c).seed(c,wa,'restore-content')
        c.execute("insert into public.kalmex_chat_directory(id,user_id,author_id,kind) values(%s,%s,%s,'main') "
                  'on conflict(id) do nothing', (rows['kalmex_conversation_sources'][0]['conversation_id'],wa,a.user_id))
        c.execute('update public.kalmex_conversation_sources set sha256=%s where user_id=%s',(digest,wa))
    # The local Storage stand-in accepts the raw object API (the SDK sends multipart).
    from db.tests.test_workspace_row_rules import HTTP
    uploaded = HTTP.post(s.stack.url+'/storage/v1/object/kalmex-work-private/'+path,content=data,
                         headers={'Authorization':'Bearer '+s.stack.service_key,'apikey':s.stack.service_key,
                                  'Content-Type':'application/pdf'})
    assert uploaded.status_code in (200,201), uploaded.text
    doc = rows['kalmex_conversation_sources'][0]['id']
    r = rest(s,'POST','rpc/kalmex_recover_document',a.token,wa,json={'p_user':wa,'p_document':doc,'p_restore':False})
    assert r.status_code == 204, r.text
    r = call(world,'GET','/recovery/items')
    assert r.status_code == 200 and r.json()['documents'], r.text
    with psycopg.connect(s.stack.dsn()) as c:
        c.execute("update public.kalmex_conversation_sources set deleted_at=now()-interval '29 days' where user_id=%s",(wa,))
    # Direct writes cannot turn a deleted row active again.
    r = rest(s,'PATCH','kalmex_conversation_sources',a.token,wa,params={'user_id':'eq.'+wa},json={'deleted_at':None})
    assert r.status_code == 403, r.text
    r = call(world,'POST',f'/recovery/documents/{doc}/restore')
    assert r.status_code == 200, r.text
    with service_scope('job:chat_memory'):
        assert get_supabase().storage.from_('kalmex-work-private').download(f'sources/{wa}/{digest}') == data
    with psycopg.connect(s.stack.dsn()) as c:
        assert c.execute('select deleted_at from public.kalmex_conversation_sources where user_id=%s',(wa,)).fetchone()[0] is None
        c.execute("update public.kalmex_conversation_sources set deleted_at=now()-interval '30 days' where user_id=%s",(wa,))
    assert call(world,'POST',f'/recovery/documents/{doc}/restore').status_code == 422
    with psycopg.connect(s.stack.dsn()) as c:
        assert c.execute('select public.kalmex_recovery_expire(%s)',(wa,)).fetchone()[0] == 1
        assert c.execute('select count(*) from public.kalmex_conversation_sources where user_id=%s',(wa,)).fetchone()[0] == 0
        # the expired document's file is queued for the file cleanup job (the 30-day window has passed)
        assert c.execute('select count(*) from public.kalmex_chat_blob_cleanup where path=%s',(f'sources/{wa}/{digest}',)).fetchone()[0] == 1
    evidence('soft-delete', {'recovered_on_day':29,'recovered':1,'expired':1,'after_deadline_restores_denied':1,
                            'direct_timestamp_changes_denied':1,'file_bytes_recovered':True,'expired_bytes_queued':True})


def test_recoverable_document_file_is_not_queued_for_removal(world):
    """The 30-day window keeps a document's stored file (migration 20261106190000): the file is not queued
    while the document is active or recoverable; at 30 days it is queued."""
    s, a, wa, _, wb = world
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        rows = Plan.read(c).seed(c, wa, 'blob-retention')
        source = rows['kalmex_conversation_sources'][0]
        digest = uuid.uuid4().hex
        c.execute("insert into public.kalmex_chat_directory(id,user_id,author_id,kind) values(%s,%s,%s,'main') "
                  'on conflict(id) do nothing', (source['conversation_id'], wa, a.user_id))
        c.execute('update public.kalmex_conversation_sources set sha256=%s, deleted_at=null where id=%s', (digest, source['id']))
        path, stray, other = f'sources/{wa}/{digest}', f'sources/{wa}/{uuid.uuid4().hex}', f'sources/{wb}/{digest}'

        def queued(p):
            return c.execute('select count(*) from public.kalmex_chat_blob_cleanup where path=%s', (p,)).fetchone()[0]

        def queue(p, user=wa):
            c.execute('insert into public.kalmex_chat_blob_cleanup(path,user_id) values(%s,%s) on conflict do nothing', (p, user))
        # while the document is still active
        queue(path)
        assert queued(path) == 0
        for days in (0, 29):
            c.execute(f"update public.kalmex_conversation_sources set deleted_at=now()-interval '{days} days' where id=%s", (source['id'],))
            queue(path)
            assert queued(path) == 0, f'queued on day {days}'
        # another business's file with the same bytes is not held by this business's document
        queue(other, wb)
        assert queued(other) == 1
        # controls: a file no document uses is queued; at 30 days the expiry queues the document's file
        queue(stray)
        assert queued(stray) == 1
        c.execute("update public.kalmex_conversation_sources set deleted_at=now()-interval '30 days' where id=%s", (source['id'],))
        assert c.execute('select public.kalmex_recovery_expire(%s)', (wa,)).fetchone()[0] >= 1
        assert queued(path) == 1
        c.execute('delete from public.kalmex_chat_blob_cleanup where path = any(%s)', ([path, stray, other],))


def test_business_branch_uses_the_same_retention_rule(world):
    """The canonical migration is byte-identical to staging-deploy; only one copy is installed.

    Exercise its installed functions inside a rolled-back transaction.
    """
    from pathlib import Path
    s, a, wa, other, wb = world
    with psycopg.connect(s.stack.dsn()) as c:
        plan = Plan.read(c)
        rows = plan.seed(c,wa,'business-recovery')
        before_b = plan.checksum(c,wb)
        def person():
            c.execute("select set_config('request.jwt.claims',%s,true)",(json.dumps(a.claims),))
            c.execute("select set_config('request.headers',%s,true)",(json.dumps({'x-kalmex-workspace':wa}),))
            c.execute('set local role authenticated')
        # a person's last business cannot be deleted: a second one, inside this rolled-back transaction
        spare = c.execute("insert into public.workspaces (name, created_by) values ('Analytics spare', %s) returning id", (a.user_id,)).fetchone()[0]
        c.execute("insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, 'owner')", (spare, a.user_id))
        person()
        c.execute('select public.kalmex_delete_workspace(%s,%s)',(wa,'Analytics A'))
        assert c.execute('select * from kalmex_private.my_workspaces()').fetchall()==[]
        assert c.execute('select count(*) from public.tasks where user_id=%s',(wa,)).fetchone()[0]==0
        c.execute('reset role')
        c.execute("update public.workspaces set deleted_at=now()-interval '29 days' where id=%s",(wa,))
        person()
        assert c.execute('select public.kalmex_restore_workspace(%s)',(wa,)).fetchone()[0]['restored']
        assert c.execute('select count(*) from public.tasks where user_id=%s',(wa,)).fetchone()[0]==len(rows['tasks'])>0
        c.execute('reset role')
        c.execute("update public.workspaces set deleted_at=now()-interval '30 days' where id=%s",(wa,))
        person()
        with pytest.raises(psycopg.errors.InvalidParameterValue):
            with c.transaction():
                c.execute('select public.kalmex_restore_workspace(%s)',(wa,))
        c.execute('reset role')
        assert plan.checksum(c,wb)==before_b
        c.rollback()
    evidence('business-integration', {'source_commit':'ed7d687','restored_on_day':29,'restore_refused_on_day':30,
                                     'deleted_business_hidden':True,
                                     'other_business_unchanged':True})


@pytest.mark.parametrize('role', ['member', 'owner'])
def test_private_document_delete_denied(world, role):
    from db.tests.test_settings_isolation import member_of
    s, owner, wa, _, _ = world
    author = member_of(s, wa)
    caller = owner if role == 'owner' else member_of(s, wa)
    with psycopg.connect(s.stack.dsn()) as c:
        rows = Plan.read(c).seed(c, wa, 'private-delete-' + role)
        doc = rows['kalmex_conversation_sources'][0]['id']
        chat = rows['kalmex_conversation_sources'][0]['conversation_id']
        c.execute("insert into public.kalmex_chat_directory(id,user_id,author_id,kind) values(%s,%s,%s,'main') on conflict(id) do update set author_id=excluded.author_id, shared_at=null", (chat, wa, author.user_id))
        c.execute('update public.kalmex_conversation_sources set deleted_at=null where id=%s', (doc,))
        before = c.execute('select to_jsonb(s) from public.kalmex_conversation_sources s where id=%s', (doc,)).fetchone()[0]
    r = rest(s, 'POST', 'rpc/kalmex_recover_document', caller.token, wa,
             json={'p_user': wa, 'p_document': doc, 'p_restore': False})
    assert r.status_code == 403, r.text
    assert s.call('DELETE', f'/recovery/documents/{doc}', caller.token, wa).status_code == 404
    with psycopg.connect(s.stack.dsn()) as c:
        assert c.execute('select to_jsonb(s) from public.kalmex_conversation_sources s where id=%s', (doc,)).fetchone()[0] == before
        c.execute("select set_config('request.jwt.claims',%s,true)", (json.dumps(caller.claims),))
        c.execute("select set_config('request.headers',%s,true)", (json.dumps({'x-kalmex-workspace': wa}),))
        c.execute('set local role authenticated')
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with c.transaction():
                c.execute('select public.kalmex_recover_document(%s,%s,false)', (wa, doc))
        c.execute('reset role')
        assert c.execute('select to_jsonb(s) from public.kalmex_conversation_sources s where id=%s', (doc,)).fetchone()[0] == before
    # Positive control: the author can delete the same document.
    r = rest(s, 'POST', 'rpc/kalmex_recover_document', author.token, wa,
             json={'p_user': wa, 'p_document': doc, 'p_restore': False})
    assert r.status_code == 204, r.text
    with psycopg.connect(s.stack.dsn()) as c:
        assert c.execute('select deleted_at from public.kalmex_conversation_sources where id=%s', (doc,)).fetchone()[0] is not None


def test_recovery_admin_role_in_api_and_database(world):
    from db.tests.test_settings_isolation import member_of
    s, owner, wa, other, wb = world
    member = member_of(s, wa)
    peer = member_of(s, wa)
    admin = member_of(s, wa, 'admin')
    with psycopg.connect(s.stack.dsn()) as c:
        rows = Plan.read(c).seed(c, wa, 'role-recovery')
        doc = rows['kalmex_conversation_sources'][0]['id']
        chat = rows['kalmex_conversation_sources'][0]['conversation_id']
        c.execute("insert into public.kalmex_chat_directory(id,user_id,author_id,kind) values(%s,%s,%s,'main') on conflict(id) do update set author_id=excluded.author_id, shared_at=null", (chat,wa,member.user_id))
        c.execute('update public.kalmex_conversation_sources set deleted_at=now() where user_id=%s',(wa,))

    def reset_document(shared=False):
        with psycopg.connect(s.stack.dsn()) as c:
            c.execute('update public.kalmex_conversation_sources set deleted_at=now() where id=%s',(doc,))
            c.execute("update public.kalmex_chat_directory set shared_at=case when %s then now() else null end where id=%s",(shared,chat))

    def sql_restore(person, workspace, allowed):
        with psycopg.connect(s.stack.dsn()) as c:
            c.execute("select set_config('request.jwt.claims',%s,true)",(json.dumps(person.claims),))
            c.execute("select set_config('request.headers',%s,true)",(json.dumps({'x-kalmex-workspace':workspace}),))
            c.execute('set local role authenticated')
            if allowed:
                c.execute('select public.kalmex_recover_document(%s,%s,true)',(wa,doc))
                c.execute('reset role')             # an admin restores a colleague's shared file and still does not read it
                assert c.execute('select deleted_at from public.kalmex_conversation_sources where id=%s',(doc,)).fetchone()[0] is None
            else:
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with c.transaction():
                        c.execute('select public.kalmex_recover_document(%s,%s,true)',(wa,doc))
            c.rollback()

    denied = 0
    # A role never grants access to another person's private chat, including its recycle list.
    for person, ws in [(owner,wa),(admin,wa),(peer,wa),(other,wb),(other,wa)]:
        r=s.call('GET','/recovery/items',person.token,ws)
        if person == other and ws == wa:
            assert r.status_code == 403
        else:
            assert r.status_code == 200 and not r.json()['documents'], r.text
        assert s.call('POST',f'/recovery/documents/{doc}/restore',person.token,ws).status_code == (403 if person == other and ws == wa else 404)
        r=rest(s,'GET','kalmex_conversation_sources',person.token,ws,params={'id':'eq.'+doc})
        assert r.status_code == 200 and r.json() == [], r.text
        r=rest(s,'POST','rpc/kalmex_recover_document',person.token,ws,json={'p_user':wa,'p_document':doc,'p_restore':True})
        assert r.status_code == 403, r.text
        sql_restore(person,ws,False)
        denied += 5
    # The author can list and restore their private document through every boundary.
    for boundary in ('sql','rpc','api'):
        reset_document()
        r=s.call('GET','/recovery/items',member.token,wa)
        assert r.status_code == 200 and [d['id'] for d in r.json()['documents']] == [doc]
        r=rest(s,'GET','kalmex_conversation_sources',member.token,wa,params={'id':'eq.'+doc})
        assert r.status_code == 200 and len(r.json()) == 1
        if boundary == 'sql': sql_restore(member,wa,True)
        elif boundary == 'rpc':
            r=rest(s,'POST','rpc/kalmex_recover_document',member.token,wa,json={'p_user':wa,'p_document':doc,'p_restore':True})
            assert r.status_code == 204, r.text
        else:
            assert s.call('POST',f'/recovery/documents/{doc}/restore',member.token,wa).status_code == 200
        if boundary != 'sql':
            with psycopg.connect(s.stack.dsn()) as c:
                assert c.execute('select deleted_at from public.kalmex_conversation_sources where id=%s',(doc,)).fetchone()[0] is None
    # Sharing changes the recovery authority to business owners/admins, even for the author.
    reset_document(shared=True)
    for person in (member,peer):
        r=s.call('GET','/recovery/items',person.token,wa)
        assert r.status_code == 200 and r.json()['documents'] == []
        assert s.call('POST',f'/recovery/documents/{doc}/restore',person.token,wa).status_code == 404
        r=rest(s,'POST','rpc/kalmex_recover_document',person.token,wa,json={'p_user':wa,'p_document':doc,'p_restore':True})
        assert r.status_code == 403, r.text
        sql_restore(person,wa,False)
        denied += 4
    for person in (owner,admin):
        for boundary in ('sql','rpc','api'):
            reset_document(shared=True)
            r=s.call('GET','/recovery/items',person.token,wa)
            assert r.status_code == 200 and [d['id'] for d in r.json()['documents']] == [doc]
            if boundary == 'sql': sql_restore(person,wa,True)
            elif boundary == 'rpc':
                r=rest(s,'POST','rpc/kalmex_recover_document',person.token,wa,json={'p_user':wa,'p_document':doc,'p_restore':True})
                assert r.status_code == 204, r.text
            else:
                assert s.call('POST',f'/recovery/documents/{doc}/restore',person.token,wa).status_code == 200
            if boundary != 'sql':
                with psycopg.connect(s.stack.dsn()) as c:
                    assert c.execute('select deleted_at from public.kalmex_conversation_sources where id=%s',(doc,)).fetchone()[0] is None
    evidence('role', {'negative_checks':denied,'unauthorized_successes':0,'private_author_restore_boundaries':3,'shared_admin_owner_restore_boundaries':6})
