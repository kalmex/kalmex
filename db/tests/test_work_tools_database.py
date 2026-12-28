"""The work client's reads match the asker's authenticated reads on local PostgREST."""
import asyncio
from uuid import uuid4

import psycopg
import pytest
from postgrest.exceptions import APIError


def test_work_tool_reads_match_the_asker_and_follow_live_access(app_stack):
    from services.agent import connectors, tool_context, work_read
    from services.agent.tools import BY_NAME
    from services.agent.trusted_links import TrustedLinks
    from services.background.job_client import WorkspaceBoundClient
    from services.supabase_client import ScopedClient
    from db.tests.test_registry_work_db import quick_item
    from db.tests.test_research_isolation import writer_args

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
            (private_file, private_chat, 'Private price list', 'text/plain'),
            (private_image, private_chat, 'Private menu', 'image/png'),
            (member_file, member_chat, 'Price list', 'text/plain'),
        ):
            sql.execute("insert into kalmex_conversation_sources (id,user_id,conversation_id,name,sha256,mime,pages)"
                        " values (%s,%s,%s,%s,%s,%s,'[{\"page\":1,\"text\":\"Tea: 4 USD\"}]')",
                        (file_id, ws, cid, name, uuid4().hex, mime))

        def ctx(person, cid, *, work=False):
            client = (WorkspaceBoundClient(ws, app.stack.url, app.stack.service_key) if work else
                      ScopedClient(app.stack.url, app.stack.anon_key, person.token, ws))
            return tool_context.build(ws, person.user_id, cid, client=client, background=work)

        def can_read(context):
            return tool_context.can_read_work(context.client, context.workspace_id, context.person_id,
                                              context.conversation_id)

        def read(context, name, **args):
            return asyncio.run(work_read.read(BY_NAME[name], args, TrustedLinks(),
                                            conn=connectors.LIVE, ctx=context, work=context.background))

        for p, cid, phrase in ((member, member_chat, 'Member research'),
                               (owner, private_chat, 'Private owner research')):
            context = ctx(p, cid)
            context.client.rpc('kalmex_agent_receipt_record', writer_args({
                'p_user': ws, 'p_conversation': cid, 'p_query': phrase,
                'p_sources': {'results': [{'url': 'https://example.test', 'snippet': phrase}]},
                'p_answer': phrase,
            })).execute()
        signed = ctx(member, member_chat)
        worker = ctx(member, member_chat, work=True)
        assert not can_read(ctx(member, private_chat, work=True))
        for context in (signed, worker):
            assert can_read(context)
            for tool, file_id in (('read_document', private_file), ('read_image', private_image)):
                with pytest.raises(work_read.ReadRefused, match='file is not attached to this conversation'):
                    read(context, tool, id=file_id)

        for name, args in (
            ('get_tasks', {}), ('search_crm', {'query': 'Dana'}),
            ('read_document', {'id': member_file}), ('research_history', {}),
        ):
            assert read(signed, name, **args) == read(worker, name, **args), name

        assert read(worker, 'get_tasks')['tasks'][0]['title'] == 'Order shelves'
        # a task written by background work belongs to an action that work has claimed
        item, _ = quick_item(sql, member, ws, member_chat, 'create_task')
        sql.execute("insert into kalmex_private.work_actions (action_key,user_id,work_item_id,tool,generation)"
                    " values ('member-task',%s,%s,'create_task',1)", (ws, item))
        saved = asyncio.run(connectors.LIVE.act('create_task', {
            'title': 'Order 20 sheets of 3 mm aluminium', 'due': '2026-12-28',
        }, 'member-task', worker))
        assert saved.outcome == 'done'
        task_id = saved.answer['task_id']
        assert sql.execute('select created_by,agent from tasks where id=%s and user_id=%s',
                           (task_id, ws)).fetchone() == (str(member.user_id), 'kalmex')
        for context in (signed, worker):
            task = next(t for t in read(context, 'get_tasks')['tasks'] if t['id'] == task_id)
            assert task['title'] == saved.answer['title'] == 'Order 20 sheets of 3 mm aluminium'
            assert task['due_date'] == saved.answer['due_day'] == '2026-12-28'
            assert 'created_by' not in task
        assert read(worker, 'search_crm', query='Dana')['matches'][0]['name'] == 'Dana Levi'
        assert read(worker, 'read_document', id=member_file).text == 'Tea: 4 USD'
        assert [row['query'] for row in read(worker, 'research_history')['items']] == ['Member research']

        sql.execute('insert into kalmex_chat_trash (user_id,chat_id,author_id,trashed_by) values (%s,%s,%s,%s)',
                    (ws, member_chat, member.user_id, member.user_id))
        assert not can_read(signed) and not can_read(worker)

        # A shared chat stays visible to the service credential after membership changes. The work must still stop.
        shared_worker = ctx(member, shared_chat, work=True)
        assert can_read(shared_worker)
        sql.execute('delete from workspace_members where workspace_id=%s and user_id=%s', (ws, member.user_id))
        assert not can_read(shared_worker)

        # A retained inline context keeps its old bearer credential after the request ends.
        owner_inline = ctx(owner, private_chat)
        assert can_read(owner_inline)
        sql.execute('delete from auth.sessions where id=%s', (owner.claims['session_id'],))
        with pytest.raises(APIError) as exc:
            can_read(owner_inline)
        assert getattr(exc.value, 'code', None) == '42501'



def test_a_job_is_given_the_askers_facts_as_the_chat_is_without_writes(app_stack):
    from db.tests.facts_read import facts_text
    from services.agent import connectors, tool_context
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
            client = get_supabase()
            worker_block = facts_text(client, ws, member.user_id)
            context = tool_context.build(ws, member.user_id, 'chat', client=client, background=True)
            for name in ('recall', 'remember'):
                with pytest.raises(connectors.NotConnected):
                    asyncio.run(connectors.LIVE.call(name, {}, context))
        assert chat_block == worker_block
        assert 'Member private value' in worker_block and 'Owner private value' not in worker_block
        assert counts() == before == (2, 0)
