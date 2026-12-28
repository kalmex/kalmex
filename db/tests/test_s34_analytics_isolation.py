"""S34 consent, daily cohorts, content exclusion, recovery and cross-business negative checks."""
import json
import uuid

import psycopg
import pytest

from db.tests.seed import Plan
from db.tests.test_s34_recovery import evidence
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


def consent(world, allowed):
    s, person, workspace, _, _ = world
    r = rest(s, 'POST', 'rpc/kalmex_product_consent', person.token, workspace,
             json={'p_user': workspace, 'p_allowed': allowed})
    assert r.status_code == 200, r.text


def event(world, name, dimension='none'):
    s, person, workspace, _, _ = world
    r = rest(s, 'POST', 'rpc/kalmex_product_event_v2', person.token, workspace,
             json={'p_user': workspace, 'p_event': name, 'p_dimension': dimension, 'p_amount': 0})
    assert r.status_code == 200, r.text
    return r.json()


def test_declined_consent_zero_events_and_withdrawal_erases(world):
    s, a, wa, _, _ = world
    consent(world, False)
    for name, dimension in (('signup', 'none'), ('return', 'none'), ('feature', 'chat')):
        assert event(world, name, dimension) is False
    with psycopg.connect(s.stack.dsn()) as c:
        assert c.execute('select count(*) from public.product_analytics_events where user_id=%s', (wa,)).fetchone()[0] == 0
    consent(world, True)
    assert event(world, 'signup')
    consent(world, False)
    with psycopg.connect(s.stack.dsn()) as c:
        assert c.execute('select count(*) from public.product_analytics_events where user_id=%s', (wa,)).fetchone()[0] == 0
    evidence('consent', {'declined_events': 0, 'events_after_withdrawal': 0, 'passed': True})


def test_return_uses_the_account_day_and_is_idempotent(world):
    s, a, wa, _, _ = world
    consent(world, True)

    def recorded_days():
        with psycopg.connect(s.stack.dsn()) as c:
            return c.execute("""
                select ((occurred_at at time zone 'UTC')::date - (now() at time zone 'UTC')::date)
                from public.product_analytics_events
                where user_id = %s and person_id = %s and event = 'return'
                order by occurred_at
            """, (wa, a.user_id)).fetchall()

    with psycopg.connect(s.stack.dsn()) as c:
        c.execute("update auth.users set created_at = now() where id = %s", (a.user_id,))
    assert event(world, 'return') is False
    assert recorded_days() == []

    with psycopg.connect(s.stack.dsn()) as c:
        c.execute("update auth.users set created_at = now() - interval '2 days' where id = %s", (a.user_id,))
    assert event(world, 'return') is True
    assert event(world, 'return') is True
    assert recorded_days() == [(0,)]

    with psycopg.connect(s.stack.dsn()) as c:
        c.execute("""
            update public.product_analytics_events set occurred_at = occurred_at - interval '1 day'
            where user_id = %s and person_id = %s and event = 'return'
        """, (wa, a.user_id))
    assert event(world, 'return') is True
    assert event(world, 'return') is True
    assert recorded_days() == [(-1,), (0,)]


def test_analytics_rpc_roles_match_their_callers(world):
    s, _, _, _, _ = world
    with psycopg.connect(s.stack.dsn()) as c:
        rows = c.execute("""
            select p.proname, has_function_privilege('anon', p.oid, 'execute'),
                   has_function_privilege('authenticated', p.oid, 'execute'),
                   has_function_privilege('service_role', p.oid, 'execute')
            from pg_proc p join pg_namespace n on n.oid = p.pronamespace
            where n.nspname in ('public', 'kalmex_private') and p.proname = any(%s)
        """, (['analytics_live_pairs', 'analytics_consent_locked', 'kalmex_product_event_v2',
               'kalmex_product_event_v3', 'kalmex_product_first_win',
               'kalmex_product_report_v2', 'kalmex_product_repeat_ran'],)).fetchall()
    assert set(rows) == {
        ('analytics_live_pairs', False, False, False),
        ('analytics_consent_locked', False, False, False),
        ('kalmex_product_event_v2', False, True, True),
        ('kalmex_product_event_v3', False, True, True),
        ('kalmex_product_first_win', False, False, True),
        ('kalmex_product_report_v2', False, True, True),
        ('kalmex_product_repeat_ran', False, False, True),
    }


def test_first_win_writer_requires_the_server_even_if_execute_is_granted(world):
    s, a, wa, _, _ = world
    consent(world, True)
    args = {'p_user': wa, 'p_person': a.user_id}
    refused = rest(s, 'POST', 'rpc/kalmex_product_first_win', a.token, wa, json=args)
    assert refused.status_code == 403 and refused.json()['code'] == '42501', refused.text

    with psycopg.connect(s.stack.dsn()) as c:
        # Exercise the body guard independently of the execute privilege, inside a rolled-back transaction.
        c.execute('grant execute on function public.kalmex_product_first_win(uuid, uuid) to authenticated')
        c.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(a.claims),))
        c.execute("select set_config('request.headers', %s, true)", (json.dumps({'x-kalmex-workspace': wa}),))
        c.execute('set local role authenticated')
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match='server required'), c.transaction():
            c.execute('select public.kalmex_product_first_win(%s, %s)', (wa, a.user_id))
        c.rollback()


def test_shared_collector_rejects_first_win_for_both_roles(world):
    s, a, wa, _, _ = world
    fn = 'kalmex_product_event_v3'
    args = {'p_user': wa, 'p_event': 'first_win'}
    for allowed in (False, True):
        consent(world, allowed)
        refused = rest(s, 'POST', 'rpc/' + fn, a.token, wa, json=args)
        assert refused.status_code == 403 and refused.json()['message'] == 'server required', refused.text
    with psycopg.connect(s.stack.dsn()) as c:
        c.execute('set local role service_role')
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match='server required'), c.transaction():
            c.execute("select public.kalmex_product_event_v3(%s, 'first_win')", (wa,))
    kept = rest(s, 'POST', 'rpc/' + fn, a.token, wa, json={**args, 'p_event': 'feature', 'p_dimension': 'chat'})
    assert kept.status_code == 200 and kept.json() is True, kept.text


def test_first_win_trusted_writer_checks_workspace_membership_consent_and_duplicate(world):
    s, a, wa, other, wb = world

    def record(c, workspace=wa, person=a.user_id):
        return c.execute('select public.kalmex_product_first_win(%s, %s)', (workspace, person)).fetchone()[0]

    with psycopg.connect(s.stack.dsn()) as c:
        c.execute('set local role service_role')
        c.execute("select set_config('request.headers', %s, true)", (json.dumps({'x-kalmex-workspace': wa}),))
        for workspace, person in ((wb, other.user_id), (wa, other.user_id)):
            with pytest.raises(psycopg.errors.InsufficientPrivilege, match='workspace access denied'), c.transaction():
                record(c, workspace, person)
        assert record(c) is False

    consent(world, True)
    with psycopg.connect(s.stack.dsn()) as c:
        c.execute('set local role service_role')
        assert record(c) is True
        assert record(c) is False
    with psycopg.connect(s.stack.dsn()) as c:
        assert c.execute(
            "select person_id::text from public.product_analytics_events where user_id = %s and event = 'first_win'",
            (wa,),
        ).fetchall() == [(str(a.user_id),)]


def test_repeat_writer_checks_completion_author_consent_and_retry(world):
    s, author, wa, other, wb = world
    session = s.call('POST', '/brain/v2/chats', author.token, wa)
    assert session.status_code in (200, 201), session.text
    chat = session.json()['conversation_id']
    with psycopg.connect(s.stack.dsn()) as c:
        approval, = c.execute("""
            insert into public.kalmex_chat_approvals
                (user_id, conversation_id, author_id, kind, title, expires_at)
            values (%s, %s, %s, 'agent.create_scheduled_job', 'Repeat', now()) returning id
        """, (wa, chat, author.user_id)).fetchone()
        schedule, = c.execute("""
            insert into public.kalmex_agent_schedules
                (user_id, conversation_id, author_id, approval_id, title, request, rule)
            values (%s, %s, %s, %s, 'Repeat', 'Make a summary', '{}') returning id
        """, (wa, chat, author.user_id, approval)).fetchone()

    args = {'p_user': wa, 'p_person': author.user_id, 'p_schedule': str(schedule), 'p_period': '2026-11-29T09:00', 'p_collect': True}
    fn = 'kalmex_product_repeat_ran'
    refused = rest(s, 'POST', 'rpc/' + fn, author.token, wa, json=args)
    assert refused.status_code in (401, 403), refused.text

    def record(c, workspace=wa, person=author.user_id, period=args['p_period'], collect=True):
        return c.execute('select public.kalmex_product_repeat_ran(%s, %s, %s, %s, %s)',
                         (workspace, person, schedule, period, collect)).fetchone()[0]

    with psycopg.connect(s.stack.dsn()) as c:
        assert record(c, period='2026-11-27T09:00') is False
        assert c.execute('select runs from public.kalmex_agent_schedules where id = %s', (schedule,)).fetchone() == (1,)

    consent(world, True)
    with psycopg.connect(s.stack.dsn()) as c:
        assert record(c, period='2026-11-27T09:00') is False
        for workspace, person in ((wb, other.user_id), (wa, other.user_id)):
            with pytest.raises(psycopg.errors.InsufficientPrivilege), c.transaction():
                record(c, workspace=workspace, person=person)
        assert record(c, period='2026-11-28T09:00', collect=False) is False
        assert record(c) is True
        assert record(c) is False
        assert c.execute('select runs from public.kalmex_agent_schedules where id = %s', (schedule,)).fetchone() == (3,)
        assert c.execute("""
            select person_id::text from public.product_analytics_events
            where user_id = %s and event = 'feature' and dimension = 'loops'
        """, (wa,)).fetchall() == [(str(author.user_id),)]
    consent(world, False)
    with psycopg.connect(s.stack.dsn()) as c:
        assert record(c) is False
        assert c.execute('select count(*) from public.product_analytics_events where user_id = %s', (wa,)).fetchone()[0] == 0


def test_1000_events_have_no_content_capable_fields(world):
    s, a, wa, _, _ = world
    consent(world, True)
    # Real guarded SQL calls with the same token claims PostgREST uses; 1000 network calls add no coverage.
    with psycopg.connect(s.stack.dsn()) as c:
        c.execute("select set_config('request.jwt.claims',%s,true)", (json.dumps(a.claims),))
        c.execute("select set_config('request.headers',%s,true)", (json.dumps({'x-kalmex-workspace': wa}),))
        c.execute('set local role authenticated')
        c.execute("select public.kalmex_product_event_v2(%s,'feature','chat',0) from generate_series(1,1000)", (wa,))
    with psycopg.connect(s.stack.dsn()) as c:
        rows = c.execute('select to_jsonb(e) from public.product_analytics_events e where user_id=%s', (wa,)).fetchall()
        assert len(rows) == 1000
        expected = {'id','user_id','person_id','event','dimension','amount','occurred_at','activity_source'}
        assert all(set(row[0]) == expected for row in rows), 'product_analytics_events content-capable column'
        assert all(row[0]['event'] == 'feature' and row[0]['dimension'] == 'chat' for row in rows)
        # Every variable-length column must be exhaustively constrained by a finite allowlist.
        text_cols = {r[0] for r in c.execute("select column_name from information_schema.columns where table_schema='public' "
                    "and table_name='product_analytics_events' and data_type in ('text','character varying','json','jsonb')")}
        assert text_cols == {'event','dimension'}, 'product_analytics_events content-capable field'
        sources = {r[0] for r in c.execute("select unnest(enum_range(null::kalmex_private.analytics_activity_source))")}
        assert sources == {'daily_visit', 'schedule_completion'}
    for body in ({'event':'feature','dimension':'chat','message':'private message'},
                 {'event':'private message'}, {'event':'feature','dimension':'private message'},
                 {'event':'return','amount':'private message'}):
        r = rest(s, 'POST', 'rpc/kalmex_product_event_v2', a.token, wa,
                 json={'p_user': wa, **{'p_' + k: v for k, v in body.items()}})
        assert r.status_code >= 400, r.text
    bad = rest(s, 'POST', 'rpc/kalmex_product_event_v2', a.token, wa,
               json={'p_user':wa,'p_event':'feature','p_dimension':'private message'})
    assert bad.status_code == 400, bad.text
    evidence('no-content', {'inspected_events': 1000, 'content_fields': 0, 'injected_payloads_rejected': 5, 'passed': True})


def test_other_business_cannot_read_write_call_or_restore(world):
    s, a, wa, other, wb = world
    with psycopg.connect(s.stack.dsn()) as c:
        rows = Plan.read(c).seed(c, wa, 'private-a')
    lid = rows['loops'][0]['id']
    doc = rows['kalmex_conversation_sources'][0]['id']
    denied = 0
    assert s.call('GET', '/recovery/items', other.token, wa).status_code == 403
    denied += 1
    for fn, args in [('kalmex_product_report_v2', {}), ('kalmex_product_consent', {'p_allowed': True}),
                     ('kalmex_product_event_v2', {'p_event': 'signup'})]:
        response = rest(s, 'POST', 'rpc/' + fn, other.token, wa, json={'p_user': wa, **args})
        assert response.status_code == 403, (fn, response.text)
        denied += 1
    for path in (f'/recovery/documents/{doc}/restore',f'/recovery/loops/{lid}/restore'):
        r = s.call('POST',path,other.token,wb)
        assert r.status_code == 404, (path,r.text)
        denied += 1
    for fn, args in [('kalmex_recover_document', {'p_document':doc}), ('kalmex_recover_loop',{'p_loop':lid}),
                     ('kalmex_product_event_v2',{'p_event':'signup'}), ('kalmex_product_report_v2',{})]:
        for target in ([wb,wa] if 'recover' in fn else [wa]):
            r = rest(s,'POST','rpc/'+fn,other.token,wb,json={'p_user':target,**args})
            assert r.status_code in (400,403), (fn,r.text)
            denied += 1
    for table in ('product_analytics_consent','product_analytics_events'):
        r = rest(s,'GET',table,other.token,wb,params={'user_id':'eq.'+wa})
        assert r.status_code == 200 and r.json() == [], table
        denied += 1
    evidence('authorization', {'attempts':denied,'successes':0,'passed':True})


def test_soft_delete_recover_and_expire_documents_and_loops(world):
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
    lid, key = rows['loops'][0]['id'], rows['loops'][0]['loop_key']
    doc = rows['kalmex_conversation_sources'][0]['id']
    for fn, args in [('kalmex_recover_document',{'p_document':doc}),('kalmex_recover_loop',{'p_loop':lid})]:
        r = rest(s,'POST','rpc/'+fn,a.token,wa,json={'p_user':wa,**args,'p_restore':False})
        assert r.status_code == 204, r.text
    r = call(world,'GET','/recovery/items')
    assert r.status_code == 200 and r.json()['loops'] and r.json()['documents'], r.text
    with psycopg.connect(s.stack.dsn()) as c:
        for table in ('loops','kalmex_conversation_sources'):
            c.execute(f"update public.{table} set deleted_at=now()-interval '29 days' where user_id=%s",(wa,))
    # Direct writes cannot turn a deleted row active or enabled again.
    for table in ('loops','kalmex_conversation_sources'):
        r = rest(s,'PATCH',table,a.token,wa,params={'user_id':'eq.'+wa},json={'deleted_at':None})
        assert r.status_code == 403, r.text
    for path in (f'/recovery/documents/{doc}/restore', f'/recovery/loops/{lid}/restore'):
        r = call(world,'POST',path)
        assert r.status_code == 200, r.text
    with service_scope('job:chat_memory'):
        assert get_supabase().storage.from_('kalmex-work-private').download(f'sources/{wa}/{digest}') == data
    with psycopg.connect(s.stack.dsn()) as c:
        for table in ('loops','kalmex_conversation_sources'):
            assert c.execute(f'select deleted_at from public.{table} where user_id=%s',(wa,)).fetchone()[0] is None
            c.execute(f"update public.{table} set deleted_at=now()-interval '30 days' where user_id=%s",(wa,))
    for path in (f'/recovery/documents/{doc}/restore',f'/recovery/loops/{lid}/restore'):
        assert call(world,'POST',path).status_code == 422
    with psycopg.connect(s.stack.dsn()) as c:
        assert c.execute('select public.kalmex_recovery_expire(%s)',(wa,)).fetchone()[0] == 2
        for table in ('loops','kalmex_conversation_sources'):
            assert c.execute(f'select count(*) from public.{table} where user_id=%s',(wa,)).fetchone()[0] == 0
        assert c.execute('select count(*) from public.loop_runs where user_id=%s and loop_key=%s',(wa,key)).fetchone()[0] == 0
        assert c.execute('select count(*) from public.deleted_loop_keys where user_id=%s and loop_key=%s',(wa,key)).fetchone()[0] == 1
        # the expired document's file is queued for the file cleanup job (the 30-day window has passed)
        assert c.execute('select count(*) from public.kalmex_chat_blob_cleanup where path=%s',(f'sources/{wa}/{digest}',)).fetchone()[0] == 1
    # An expired loop is not seeded again: no route makes or lists loops any more (S111: the loops screens went
    # with the imported product's flows), and no row returns.
    for method, path, body in (('POST', f'/loops/{key}/settings', {'enabled': True}), ('GET', '/loops', None)):
        r = call(world, method, path, body)
        assert r.status_code == 404, r.text
    with psycopg.connect(s.stack.dsn()) as c:
        assert c.execute('select count(*) from public.loops where user_id=%s and loop_key=%s',(wa,key)).fetchone()[0] == 0
    evidence('soft-delete', {'recovered_on_day':29,'recovered':2,'expired':2,'after_deadline_restores_denied':2,
                            'direct_timestamp_changes_denied':2,'file_bytes_recovered':True,'expired_bytes_queued':True,
                            'expired_loop_cannot_recreate':True})


def test_recoverable_document_file_is_not_queued_for_removal(world):
    """The 30-day window keeps a document's stored file (migration 20261106190000): deleting its chat
    does not queue the file while the document is active or recoverable; at 30 days it is queued."""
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
        # the chat deletion queues while the document is still active, then the document is soft-deleted
        c.execute('select public.kalmex_chat_delete(%s,%s)', (wa, source['conversation_id']))
        assert c.execute('select deleted_at from public.kalmex_conversation_sources where id=%s',
                         (source['id'],)).fetchone()[0] is not None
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
        assert c.execute('select count(*) from public.loops where user_id=%s',(wa,)).fetchone()[0]==0
        c.execute('reset role')
        c.execute("update public.workspaces set deleted_at=now()-interval '29 days' where id=%s",(wa,))
        person()
        assert c.execute('select public.kalmex_restore_workspace(%s)',(wa,)).fetchone()[0]['restored']
        assert c.execute('select count(*) from public.loops where user_id=%s',(wa,)).fetchone()[0]==len(rows['loops'])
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
        lid, doc = rows['loops'][0]['id'], rows['kalmex_conversation_sources'][0]['id']
        chat = rows['kalmex_conversation_sources'][0]['conversation_id']
        c.execute("insert into public.kalmex_chat_directory(id,user_id,author_id,kind) values(%s,%s,%s,'main') on conflict(id) do update set author_id=excluded.author_id, shared_at=null", (chat,wa,member.user_id))
        for table in ('loops','kalmex_conversation_sources'):
            c.execute(f'update public.{table} set deleted_at=now() where user_id=%s',(wa,))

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
        assert r.json()['loops'] == []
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
        assert r.status_code == 200 and r.json() == {'loops':[],'documents':[]}
        assert s.call('POST',f'/recovery/documents/{doc}/restore',person.token,wa).status_code == 404
        r=rest(s,'POST','rpc/kalmex_recover_document',person.token,wa,json={'p_user':wa,'p_document':doc,'p_restore':True})
        assert r.status_code == 403, r.text
        sql_restore(person,wa,False)
        assert s.call('POST',f'/recovery/loops/{lid}/restore',person.token,wa).status_code in (403,404)
        r=rest(s,'POST','rpc/kalmex_recover_loop',person.token,wa,json={'p_user':wa,'p_loop':lid,'p_restore':True})
        assert r.status_code == 403, r.text
        denied += 6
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
    assert s.call('POST',f'/recovery/loops/{lid}/restore',admin.token,wa).status_code == 200
    evidence('fix2-role', {'negative_checks':denied,'unauthorized_successes':0,'private_author_restore_boundaries':3,'shared_admin_owner_restore_boundaries':6})


def test_deleted_builtin_keeps_suppression_after_expiry_and_removes_it_on_restore(world):
    """The database trigger must preserve the deleted key even after its row expires."""
    s, a, wa, _, _ = world
    with psycopg.connect(s.stack.dsn()) as c:
        row = Plan.read(c).seed(c, wa, 'deleted-builtin')['loops'][0]
        key = c.execute('select loop_key from public.loops where id=%s', (row['id'],)).fetchone()[0]
    def recover(restore):
        response = rest(s, 'POST', 'rpc/kalmex_recover_loop', a.token, wa,
                        json={'p_user': wa, 'p_loop': row['id'], 'p_restore': restore})
        assert response.status_code == 204, response.text
    def suppressed():
        with psycopg.connect(s.stack.dsn()) as c:
            return c.execute('select count(*) from public.deleted_loop_keys where user_id=%s and loop_key=%s',
                             (wa, key)).fetchone()[0]
    recover(False)
    assert suppressed() == 1, 'deleted built-in must have a suppression key'
    recover(True)
    assert suppressed() == 0, 'restoring removes the suppression key'
    recover(False)
    with psycopg.connect(s.stack.dsn()) as c:
        c.execute('delete from public.loops where id=%s', (row['id'],))
    assert suppressed() == 1, 'expiry must not allow a deleted built-in to return'
