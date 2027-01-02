"""A background job's reads and its one write match the asker's authenticated ones on local PostgREST."""
import asyncio
from uuid import uuid4

import psycopg
import pytest
from postgrest.exceptions import APIError


def test_work_tool_reads_match_the_asker_and_follow_live_access(app_stack):
    from services.agent import tool_context
    from services.background.job_client import WorkspaceBoundClient
    from services.mind import actions, context as chat_context, tools
    from services.supabase_client import ScopedClient

    app = app_stack
    owner, ws = app.owner_with_workspace('Tools parity')
    member = app.sign_up()
    with psycopg.connect(app.stack.dsn(), autocommit=True) as sql:
        sql.execute("insert into workspace_members (workspace_id,user_id,role) values (%s,%s,'member')",
                    (ws, member.user_id))

        def chat(person):
            response = app.call('POST', '/brain/v2/chats', person.token, ws)
            response.raise_for_status()
            return response.json()['conversation_id']

        member_chat, private_chat, shared_chat = chat(member), chat(owner), chat(owner)
        sql.execute('update kalmex_chat_directory set shared_at=now() where user_id=%s and id=%s', (ws, shared_chat))
        sql.execute("insert into tasks (user_id,title) values (%s,'Order shelves')", (ws,))
        sql.execute("insert into kalmex_customers (user_id,name) values (%s,'Dana Levi')", (ws,))

        private_file, private_image, member_file = (str(uuid4()) for _ in range(3))
        for file_id, cid, name, mime in (
            (private_file, private_chat, 'Private price list', 'text/csv'),
            (private_image, private_chat, 'Private menu', 'image/png'),
            (member_file, member_chat, 'Price list', 'text/plain'),
        ):
            sql.execute("insert into kalmex_conversation_sources (id,user_id,conversation_id,name,sha256,mime,pages)"
                        " values (%s,%s,%s,%s,%s,%s,'[{\"page\":1,\"text\":\"Tea: 4 USD\"}]')",
                        (file_id, ws, cid, name, uuid4().hex, mime))

        def ctx(person, cid, *, work=False):
            client = (WorkspaceBoundClient(ws, app.stack.url, app.stack.service_key) if work else
                      ScopedClient(app.stack.url, app.stack.anon_key, person.token, ws))
            return chat_context.Ctx(ws, person.user_id, cid, client=client, question='x')

        def can_read(context):
            return bool(context.client.rpc('kalmex_chat_read', {
                'p_user': context.workspace_id, 'p_chat': context.conversation_id}).execute().data)

        def read(context, name, **args):
            return asyncio.run(tools.run(name, args, context))

        signed = ctx(member, member_chat)
        worker = ctx(member, member_chat, work=True)
        assert not can_read(ctx(member, private_chat))
        for context in (signed, worker):
            assert can_read(context)
            for file_id in (private_file, private_image, str(uuid4())):
                assert read(context, 'read_file', id=file_id) == {'error': 'No file of this chat has this id.', 'files': []}

        for name, args in (
            ('get_tasks', {}), ('find_customers', {'query': ''}), ('read_file', {'id': member_file}),
        ):
            assert read(signed, name, **args) == read(worker, name, **args), name

        assert read(worker, 'get_tasks')['tasks'][0]['title'] == 'Order shelves'
        # a task a background job writes is its author's, as one written in the chat
        content = {'title': 'Order 20 sheets of 3 mm aluminium', 'due': '2026-12-28'}
        writer = tool_context.build(ws, member.user_id, member_chat, client=WorkspaceBoundClient(ws, app.stack.url, app.stack.service_key))
        saved = asyncio.run(actions._create_task(writer, content, 'member-task'))
        task_id = saved['task_id']
        # asked again after a stop it is the same task, not a second one
        assert asyncio.run(actions._create_task(writer, content, 'member-task'))['task_id'] == task_id
        assert sql.execute('select count(*) from tasks where user_id=%s and title=%s', (ws, content['title'])).fetchone() == (1,)
        assert sql.execute('select created_by from tasks where id=%s and user_id=%s',
                           (task_id, ws)).fetchone() == (str(member.user_id),)
        for context in (signed, worker):
            task = next(t for t in read(context, 'get_tasks')['tasks'] if t['id'] == task_id)
            assert task['title'] == saved['title'] == 'Order 20 sheets of 3 mm aluminium'
            assert task['due'] == saved['due_day'] == '2026-12-28'
            assert 'created_by' not in task
        assert read(worker, 'find_customers', query='')['matches'][0]['name'] == 'Dana Levi'
        assert read(worker, 'read_file', id=member_file)['content'] == 'Tea: 4 USD'

        sql.execute('insert into kalmex_chat_trash (user_id,chat_id,author_id,trashed_by) values (%s,%s,%s,%s)',
                    (ws, member_chat, member.user_id, member.user_id))
        assert not can_read(signed) and not can_read(worker)

        # a shared chat is read until the membership ends
        shared = ctx(member, shared_chat)
        assert can_read(shared)
        sql.execute('delete from workspace_members where workspace_id=%s and user_id=%s', (ws, member.user_id))
        with pytest.raises(APIError) as gone:
            can_read(shared)
        assert getattr(gone.value, 'code', None) == '42501'

        # A retained inline context keeps its old bearer credential after the request ends.
        owner_inline = ctx(owner, private_chat)
        assert can_read(owner_inline)
        sql.execute('delete from auth.sessions where id=%s', (owner.claims['session_id'],))
        with pytest.raises(APIError) as exc:
            can_read(owner_inline)
        assert getattr(exc.value, 'code', None) == '42501'


def test_a_job_is_given_the_askers_facts_as_the_chat_is_without_writes(app_stack):
    from db.tests.facts_read import facts_text
    from services.supabase_client import ScopedClient, bound_job, get_supabase

    app = app_stack
    owner, ws = app.owner_with_workspace('Standing facts')
    member = app.sign_up()
    with psycopg.connect(app.stack.dsn(), autocommit=True) as sql:
        sql.execute("insert into workspace_members (workspace_id,user_id,role) values (%s,%s,'member')",
                    (ws, member.user_id))
        for person, role, value in ((owner, 'owner', 'Owner private value'),
                                    (member, 'member', 'Member private value')):
            sql.execute(
                "insert into kalmex_stated_facts (user_id,scope,person_id,subject,label,value,authority,"
                "source_kind,source_quote,stated_at,stated_by,stated_by_role)"
                " values (%s,'personal',%s,'work-proof','Proof fact',%s,2,'screen',%s,now(),%s,%s)",
                (ws, person.user_id, value, value, person.user_id, role))

        def counts():
            return sql.execute(
                'select (select count(*) from kalmex_stated_facts where user_id=%s),'
                '(select count(*) from kalmex_private.fact_trail where user_id=%s)', (ws, ws)).fetchone()

        before = counts()
        signed = ScopedClient(app.stack.url, app.stack.anon_key, member.token, ws)
        chat_block = facts_text(signed, ws, member.user_id)
        with bound_job(ws):
            worker_block = facts_text(get_supabase(), ws, member.user_id)
        assert chat_block == worker_block
        assert 'Member private value' in worker_block and 'Owner private value' not in worker_block
        assert counts() == before == (2, 0)
