import json
import uuid

import psycopg
import pytest

from db import migrate
from db.tests.test_chat_history_isolation import as_person, rest


@pytest.fixture(scope='module')
def authored_chat(app_stack):
    owner, workspace = app_stack.owner_with_workspace('Local trash workspace')
    member = app_stack.sign_up()
    with psycopg.connect(app_stack.stack.dsn(), autocommit=True) as db:
        db.execute(
            "insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, 'member')",
            (workspace, member.user_id),
        )
    opened = app_stack.call('POST', '/brain/v2/chats', owner.token, workspace=workspace)
    assert opened.status_code == 201, opened.text
    yield app_stack, owner, member, workspace, opened.json()['conversation_id']


def trash_rpc(stack, operation, person, workspace, **arguments):
    response = rest(stack, 'POST', f'rpc/kalmex_chat_{operation}', person.token, workspace,
                    content=json.dumps({'p_user': workspace, **arguments}))
    assert response.status_code == 200, response.text
    return response.json()


def _flags_refreshed():
    """The backend reads the flags from a copy it refreshes every 15 seconds (services/feature_flags.py). A test that
    changes a flag in the database and then calls a route must refresh that copy, or the route answers from whatever an
    earlier test left in it (the 10 Dec failures of this file: a route answering `unavailable` after the flag was set, and
    the reverse)."""
    from services import feature_flags
    assert feature_flags.store.refresh_now(10)


def test_a_business_nobody_named_by_hand_trashes_and_restores_a_chat(authored_chat):
    """S18.335: trash has no rollout switch. A business that was never switched on by hand (this one has no flag row
    of its own) trashes a chat and gets it back, in the stage with and without the files waiting for review."""
    stack, owner, _, workspace, chat = authored_chat
    with psycopg.connect(stack.stack.dsn(), autocommit=True) as db:
        assert db.execute("select to_regprocedure('kalmex_private.chat_trash_access_ready()') is not null"
                          ).fetchone()[0] is True
        assert db.execute('select count(*) from public.kalmex_flag_workspaces where workspace_id = %s',
                          (workspace,)).fetchone()[0] == 0, 'the business must not be named by hand'
        try:
            removed = stack.call('DELETE', f'/chats/{chat}', owner.token, workspace=workspace)
            assert removed.status_code == 200 and removed.json()['outcome'] == 'trashed', removed.text
            assert trash_rpc(stack, 'restore', owner, workspace, p_chat=chat)['outcome'] == 'restored'
        finally:
            db.execute('delete from public.kalmex_chat_trash where user_id = %s and chat_id = %s', (workspace, chat))


def test_trash_table_rejects_direct_person_writes(authored_chat):
    stack, owner, _, workspace, chat = authored_chat
    reply = rest(stack, 'POST', 'kalmex_chat_trash', owner.token, workspace,
                 content=json.dumps({'user_id': workspace, 'chat_id': chat, 'author_id': owner.user_id,
                                     'trashed_by': owner.user_id}))
    assert reply.status_code == 403, reply.text


def test_private_notice_has_no_cross_person_reader(authored_chat):
    stack, author, member, workspace, chat = authored_chat
    with psycopg.connect(stack.stack.dsn(), autocommit=True) as db:
        job, = db.execute("""
            insert into public.kalmex_jobs (id, user_id, kind, request, context, status)
            values (gen_random_uuid(), %s, 'test:chat', 'Notice fixture',
                    jsonb_build_object('conversation_id', %s::text), 'completed') returning id
        """, (workspace, chat)).fetchone()
        notice, = db.execute("""
            insert into public.kalmex_outbox (user_id, job_id, channel, payload, release_at)
            values (%s, %s, 'test', '{"body":"Private notice fixture"}', now()) returning id
        """, (workspace, job)).fetchone()
        try:
            for person, visible in ((author, True), (member, False)):
                with db.transaction():
                    as_person(db, person, workspace)
                    row = db.execute('select payload from public.kalmex_outbox where id = %s', (notice,)).fetchone()
                    assert bool(row) is visible
            with db.transaction():
                as_person(db, member, workspace)
                readers = db.execute("""
                    select p.proname from pg_proc p join pg_namespace n on n.oid = p.pronamespace
                    where n.nspname = 'public' and has_function_privilege('authenticated', p.oid, 'execute')
                      and p.prorettype = 'public.kalmex_outbox'::regtype
                """).fetchall()
                assert readers == []
            response = stack.call('GET', '/background/outbox', member.token, workspace=workspace)
            assert response.status_code == 200 and 'Private notice fixture' not in response.text
        finally:
            db.execute('delete from public.kalmex_outbox where id = %s', (notice,))


@pytest.mark.needs_source('supabase/migrations/20261023000300_workspace_function_guards.sql')
def test_release_n_is_never_ready_without_final_policies(new_db, monkeypatch):
    _, dsn = new_db
    monkeypatch.setenv('KALMEX_APPLY_REVIEW', '1')
    migrate.apply_release(dsn, shim=True, until='20261128210800', log=lambda *_: None)
    with psycopg.connect(dsn) as db:
        db.execute("""
            insert into public.kalmex_feature_flags (key, enabled, everyone, description)
            values ('chat_trash', true, true, 'Disposable release N flag')
            on conflict (key) do update set enabled = true, everyone = true
        """)
        assert db.execute('select kalmex_private.kalmex_chat_trash(gen_random_uuid(), gen_random_uuid())'
                          ).fetchone() == ({'outcome': 'unavailable'},)
        assert db.execute('select kalmex_private.kalmex_chat_erase(gen_random_uuid(), gen_random_uuid())'
                          ).fetchone() == ({'outcome': 'unavailable'},)
        assert db.execute("select to_regprocedure('kalmex_private.chat_trash_access_ready()')").fetchone() == (None,)
        assert db.execute("select has_table_privilege('authenticated', 'public.kalmex_chat_trash', 'SELECT')"
                          ).fetchone() == (False,)
    migrate.apply_release(dsn, shim=True, log=lambda *_: None)
    with psycopg.connect(dsn) as db:
        assert db.execute("select kalmex_private.chat_trash_access_ready()").fetchone() == (True,)


def test_reviewed_direct_sql_blocks_chat_rows_and_restores_existing_access(authored_chat):
    stack, author, member, workspace, chat = authored_chat
    other, other_workspace = stack.owner_with_workspace('Direct chat read isolation')
    dsn = stack.stack.dsn()
    with psycopg.connect(dsn, autocommit=True) as admin:
        if admin.execute("select to_regprocedure('kalmex_private.chat_trash_access_ready()')").fetchone()[0] is None:
            pytest.skip('requires the review-stage migrations')
        admin.execute("update public.kalmex_chat_directory set shared_at = now() where id = %s", (chat,))

        def read(person, active_workspace):
            with psycopg.connect(dsn) as db:
                as_person(db, person, active_workspace)
                return db.execute(
                    'select id::text from public.kalmex_chat_directory where id = %s', (chat,),
                ).fetchall()

        assert read(author, workspace) == read(member, workspace) == [(chat,)]
        assert read(other, other_workspace) == []
        with psycopg.connect(dsn) as db:
            as_person(db, author, workspace)
            assert db.execute('update public.kalmex_chat_directory set title = title where id = %s',
                              (chat,)).rowcount == 1
        admin.execute("""
            insert into public.kalmex_chat_trash (user_id, chat_id, author_id, trashed_by)
            values (%s, %s, %s, %s)
        """, (workspace, chat, author.user_id, author.user_id))
        try:
            assert read(author, workspace) == read(member, workspace) == read(other, other_workspace) == []
            with psycopg.connect(dsn) as db:
                as_person(db, author, workspace)
                assert db.execute('update public.kalmex_chat_directory set title = title where id = %s',
                                  (chat,)).rowcount == 0
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    db.execute('select * from public.kalmex_chat_trash')
            # The sets sit in kalmex_private, like chats_readable_by: a person lists only the chats of their own
            # business (direct SQL, not REST); a person of another business gets nothing of this one.
            with psycopg.connect(dsn) as db:
                as_person(db, author, workspace)
                assert [(str(w), str(c)) for w, c in db.execute(
                    'select workspace_id, chat_id from kalmex_private.trash_hidden_chats(false)').fetchall()
                    ] == [(str(workspace), str(chat))]
                assert db.execute("select count(*) from kalmex_private.trash_hidden_links('turn')"
                                  ).fetchone()[0] >= 0
            with psycopg.connect(dsn) as db:
                as_person(db, other, other_workspace)
                assert db.execute('select count(*) from kalmex_private.trash_hidden_chats(false)').fetchone()[0] == 0
                assert db.execute("select count(*) from kalmex_private.trash_hidden_links('turn')").fetchone()[0] == 0
            assert trash_rpc(stack, 'restore', author, workspace, p_chat=chat)['outcome'] == 'restored'
            assert len(read(author, workspace)) == len(read(member, workspace)) == 1
            assert read(other, other_workspace) == []
        finally:
            admin.execute('delete from public.kalmex_chat_trash where user_id = %s and chat_id = %s',
                          (workspace, chat))


def test_reviewed_trash_policies_cover_authenticated_chat_content(new_db):
    _, dsn = new_db
    migrate.apply_release(dsn, shim=True, log=lambda *_: None)
    with psycopg.connect(dsn) as db:
        if db.execute("select to_regprocedure('kalmex_private.chat_trash_access_ready()')").fetchone()[0] is None:
            pytest.skip('requires the review-stage migrations')
        uncovered = db.execute("""
            with content as (
                select distinct table_name
                from kalmex_private.chat_erase_sources
                where schema_name = 'public'
                  and (treatment <> 'K' or table_name in ('kalmex_chat_results', 'kalmex_memory_vectors'))
                union select 'kalmex_conversation_fact_events'
            ), commands as (
                select t.table_name, c.command
                from content t cross join (values ('SELECT'), ('INSERT'), ('UPDATE'), ('DELETE')) c(command)
                where (has_table_privilege('authenticated', 'public.' || t.table_name, 'SELECT')
                    or has_any_column_privilege('authenticated', 'public.' || t.table_name, 'SELECT'))
                  and (c.command = 'SELECT' or exists (
                      select 1 from pg_policies p where p.schemaname = 'public' and p.tablename = t.table_name
                        and p.cmd in ('ALL', c.command) and p.policyname not like 'chat_trash_%'
                  ))
            )
            select t.table_name, t.command
            from commands t
            where not exists (
                select 1 from pg_policies p where p.schemaname = 'public' and p.tablename = t.table_name
                  and p.cmd = t.command and p.policyname = 'chat_trash_' || lower(t.command)
                  and p.permissive = 'RESTRICTIVE' and p.roles = array['authenticated']::name[]
            )
            order by 1, 2
        """).fetchall()
        assert uncovered == []


def test_reviewed_trash_hides_a_photos_transcribed_text_and_restore_gives_it_back(authored_chat):
    """A photo's transcribed text goes with the chat its attachment is in: the author reads it, the chat goes to the
    trash and the author's own read finds nothing, restore brings it back (the attachment's own chat policy already hides the row through the allow policy; the table's restrictive policy is the structural cover the coverage test demands, shown absent by its failure).
    A page picture has no chat and stays readable throughout. The same read by the service role is not a person's read and
    is not changed here."""
    stack, owner, _, workspace, chat = authored_chat
    dsn = stack.stack.dsn()
    with psycopg.connect(dsn, autocommit=True) as admin:
        if admin.execute("select to_regprocedure('kalmex_private.chat_trash_access_ready()')").fetchone()[0] is None:
            pytest.skip('requires the review-stage migrations')
        source, = admin.execute(
            "insert into public.kalmex_conversation_sources (id, user_id, conversation_id, name, sha256, mime) "
            "values (gen_random_uuid(), %s, %s, 'photo.png', %s, 'image/png') returning id",
            (workspace, chat, 'b' * 64)).fetchone()
        photo, page = uuid.uuid4(), uuid.uuid4()
        for key, kind, attachment, text in ((photo, 'photo', source, 'Invoice total 120'),
                                            (page, 'page picture', None, 'Menu of a page')):
            admin.execute(
                "insert into public.kalmex_picture_transcriptions (user_id, author_id, source_key, attachment_id, label, "
                "kind, text, claim_id, claim_until) values (%s, %s, %s, %s, 'label', %s, %s, gen_random_uuid(), now())",
                (workspace, owner.user_id, key, attachment, kind, text))

        def texts():
            with psycopg.connect(dsn) as db:
                as_person(db, owner, workspace)
                return sorted(r[0] for r in db.execute(
                    'select text from public.kalmex_picture_transcriptions where user_id = %s', (workspace,)))

        try:
            assert texts() == ['Invoice total 120', 'Menu of a page']
            admin.execute("insert into public.kalmex_chat_trash (user_id, chat_id, author_id, trashed_by) "
                          "values (%s, %s, %s, %s) on conflict do nothing", (workspace, chat, owner.user_id, owner.user_id))
            assert texts() == ['Menu of a page']
            assert trash_rpc(stack, 'restore', owner, workspace, p_chat=chat)['outcome'] == 'restored'
            assert texts() == ['Invoice total 120', 'Menu of a page']
        finally:
            admin.execute('delete from public.kalmex_chat_trash where user_id = %s and chat_id = %s', (workspace, chat))
            admin.execute('delete from public.kalmex_picture_transcriptions where user_id = %s', (workspace,))
            admin.execute('delete from public.kalmex_conversation_sources where id = %s', (source,))


def test_in_flight_reply_blocks_trash(authored_chat):
    stack, _, _, workspace, chat = authored_chat
    with psycopg.connect(stack.stack.dsn()) as db:
        assert db.execute(
            'select kalmex_private.chat_trash_blocker(%s, %s)', (workspace, chat),
        ).fetchone() == (None,)
        db.execute('''
            insert into public.kalmex_chat_turns (id, user_id, conversation_id, message)
            values (gen_random_uuid(), %s, %s, 'Local working reply')
        ''', (workspace, chat))
        assert db.execute(
            'select kalmex_private.chat_trash_blocker(%s, %s)', (workspace, chat),
        ).fetchone() == ('busy',)
        db.rollback()



def test_only_the_author_lists_and_restores_trash(authored_chat):
    stack, owner, member, workspace, chat = authored_chat
    with psycopg.connect(stack.stack.dsn(), autocommit=True) as db:
        db.execute("""
            insert into public.kalmex_chat_trash (user_id, chat_id, author_id, trashed_by)
            values (%s, %s, %s, %s)
        """, (workspace, chat, owner.user_id, owner.user_id))
        try:
            assert trash_rpc(stack, 'trash_list', member, workspace) == []
            assert stack.call('GET', '/chats/trash', owner.token, workspace=workspace).status_code == 200
            threads = stack.call('GET', '/history/threads', owner.token, workspace=workspace)
            assert threads.status_code == 200, threads.text
            assert all(row['id'] != chat for row in threads.json()['threads'])
            assert trash_rpc(stack, 'restore', member, workspace, p_chat=chat) == {'outcome': 'not_found'}
            rows = trash_rpc(stack, 'trash_list', owner, workspace)
            assert [(row['id'], row['days_left']) for row in rows] == [(chat, 30)]
            assert trash_rpc(stack, 'restore', owner, workspace, p_chat=chat) == {
                'outcome': 'restored', 'id': chat,
            }
            assert trash_rpc(stack, 'trash_list', owner, workspace) == []
        finally:
            db.execute('delete from public.kalmex_chat_trash where user_id = %s and chat_id = %s',
                       (workspace, chat))


def test_erase_audit_counts_refuse_text(authored_chat):
    stack, _, _, workspace, chat = authored_chat
    with psycopg.connect(stack.stack.dsn()) as db:
        with pytest.raises(psycopg.errors.CheckViolation):
            db.execute("""
                insert into public.kalmex_chat_erase_log (user_id, chat_id, counts)
                values (%s, %s, '{"kalmex_chat_turns": "Disposable chat text"}')
            """, (workspace, chat))


# These tables contain chat data or provenance without a named database foreign key.
JSON_OR_LEGACY_LINKS = (
    'agent_questions',
    'ai_request_log',
    'kalmex_chat_directory',
    'kalmex_chat_sessions',
    'kalmex_chat_reviews',
    'kalmex_chat_blob_cleanup',
    'kalmex_jobs',
    'kalmex_job_actions',
    'kalmex_memory_vectors',
    'kalmex_session_receipts',
    'kalmex_usage_ledger',
    'kalmex_service_logs',
    'kalmex_work_spend',
    'leases',
    # the conversation role's released holders: a request id and a worker name, no foreign key
    'front_released',
)

CHAT_COLUMNS = """
with recursive linked(oid) as (
    select t.oid
      from pg_class t join pg_namespace n on n.oid = t.relnamespace
     where n.nspname in ('public', 'kalmex_private') and t.relkind in ('r', 'p')
       and (t.relname = any(%s) or exists (
           select 1 from pg_attribute a
            where a.attrelid = t.oid and a.attnum > 0 and not a.attisdropped
              and a.attname in ('chat_id', 'conversation_id', 'source_thread_id', 'source_turn_id')
       ))
    union
    select fk.conrelid
      from pg_constraint fk join linked l on l.oid = fk.confrelid
      join pg_class t on t.oid = fk.conrelid
      join pg_namespace n on n.oid = t.relnamespace
     where fk.contype = 'f' and n.nspname in ('public', 'kalmex_private')
)
select n.nspname, t.relname, a.attname
  from linked l join pg_class t on t.oid = l.oid
  join pg_namespace n on n.oid = t.relnamespace
  join pg_attribute a on a.attrelid = t.oid and a.attnum > 0 and not a.attisdropped
  join pg_type ty on ty.oid = a.atttypid
 where ty.typname in ('text', 'varchar', 'jsonb', 'tsvector', 'vector', 'bytea')
   and t.relname not in ('kalmex_chat_erase_log', 'kalmex_chat_trash')
 order by 1, 2, 3
"""


def test_chat_erase_registry_covers_existing_and_new_text_columns(new_db):
    _, dsn = new_db
    migrate.apply_release(dsn, shim=True, log=lambda *_: None)
    with psycopg.connect(dsn) as db:
        links = list(JSON_OR_LEGACY_LINKS)
        if db.execute("select to_regprocedure('kalmex_private.chat_trash_access_ready()')").fetchone()[0]:
            links.append('kalmex_conversation_fact_events')
        actual = set(db.execute(CHAT_COLUMNS, (links,)))
        recorded = set(db.execute(
            'select schema_name, table_name, column_name from kalmex_private.chat_erase_sources'
        ))
        assert actual <= recorded, sorted(actual - recorded)

def test_reviewed_lifecycle_hides_claims_restores_and_scrubs_outbox(authored_chat):
    stack, owner, member, workspace, chat = authored_chat
    with psycopg.connect(stack.stack.dsn(), autocommit=True) as db:
        if db.execute("select to_regprocedure('kalmex_private.chat_trash_access_ready()')").fetchone()[0] is None:
            pytest.skip('requires the review-stage migrations')
        _flags_refreshed()
        job, = db.execute("""
            insert into public.kalmex_jobs (id, user_id, kind, request, context, status)
            values (gen_random_uuid(), %s, 'test:chat', 'Copied chat text',
                    jsonb_build_object('conversation_id', %s::text), 'completed') returning id
        """, (workspace, chat)).fetchone()

        def outbox_row(status):
            return db.execute("""
                insert into public.kalmex_outbox
                    (user_id, job_id, channel, payload, reason, error, dedupe_key, release_at, status)
                values (%s, %s, 'test', '{"body":"Copied chat text"}', 'Copied chat text', 'Copied chat text',
                        'Copied chat text: ' || %s, now(), %s) returning id
            """, (workspace, job, status, status)).fetchone()[0]

        memory, = db.execute(
            "insert into public.memories (user_id, content, chat_id) values (%s, 'Learned value', %s) returning id",
            (workspace, chat),
        ).fetchone()
        completed, original_title, original_request = db.execute(
            "select id, title, inputs->>'request' from public.kalmex_chat_results where job_id = %s", (job,),
        ).fetchone()
        assert original_title and original_request == 'Copied chat text'
        db.execute("""
            update public.kalmex_chat_sessions
            set note = 'Copied chat text', context_summary = '{"excerpt":"Copied chat text"}'
            where user_id = %s and id = %s
        """, (workspace, chat))
        db.execute("""
            update public.kalmex_jobs set context = context || '{"excerpt":"Copied chat text"}',
                progress = '{"excerpt":"Copied chat text"}', result = '{"excerpt":"Copied chat text"}',
                questions = '["Copied chat text"]', action_receipts = '["Copied chat text"]',
                external_receipt = '{"excerpt":"Copied chat text"}', failure_reason = 'Copied chat text',
                last_error = 'Copied chat text', paused_reason = 'Copied chat text',
                schedule_key = 'Copied chat text', period = 'Copied chat text', worker_id = 'Copied chat text'
            where user_id = %s and id = %s
        """, (workspace, job))
        db.execute("""
            insert into public.kalmex_job_actions (user_id, job_id, provider, action_key, error, receipt)
            values (%s, %s, 'local test', 'fixture', 'Copied chat text', '{"excerpt":"Copied chat text"}')
        """, (workspace, job))
        turn, = db.execute("""
            insert into public.kalmex_chat_turns (id, user_id, conversation_id, author_id, message, status)
            values (gen_random_uuid(), %s, %s, %s, 'Copied chat text', 'done') returning id
        """, (workspace, chat, owner.user_id)).fetchone()
        db.execute("""
            insert into public.kalmex_requests (id, user_id, conversation_id, author_id, seq, message)
            values (%s, %s, %s, %s, 1, 'Copied chat text')
        """, (turn, workspace, chat, owner.user_id))
        db.execute("update public.kalmex_requests set state = 'failed' where id = %s", (turn,))
        db.execute("""
            insert into public.kalmex_conversation_facts (user_id, conversation_id, turn_id, scope, key, value, evidence)
            values (%s, %s, %s, 'business', 'local-test', 'Learned value', 'Copied chat text')
        """, (workspace, chat, turn))
        db.execute("""
            insert into public.kalmex_conversation_fact_events (user_id, turn_id, scope, key, value, action, evidence)
            values (%s, %s, 'business', 'local-test', 'Learned value', 'remembered', 'Copied chat text')
        """, (workspace, turn))
        db.execute("""
            insert into public.kalmex_stated_facts
                (user_id, scope, subject, label, value, authority, source_kind, source_thread_id,
                 source_turn_id, source_quote, stated_at, stated_by, stated_by_role)
            values (%s, 'business', 'local-test', 'Item', 'Learned value', 4, 'chat', %s, %s,
                    'Copied chat text', now(), %s, 'owner')
        """, (workspace, chat, turn, owner.user_id))
        for kind in ('task', 'loop', 'record'):
            table = psycopg.sql.Identifier(f'kalmex_owner_{kind}_receipts')
            db.execute(psycopg.sql.SQL("""
                insert into public.{} (user_id, conversation_id, work_id, revision, job_id, plan, receipt)
                values (%s, %s, gen_random_uuid(), 1, %s, %s, %s)
            """).format(table), (workspace, chat, job, '{"excerpt":"Copied chat text"}',
                                 '{"excerpt":"Copied chat text"}'))
        receipt, = db.execute("""
            insert into public.kalmex_agent_receipts
                (user_id, conversation_id, job_id, author_id, outcome_key, action, kind, status,
                 summary, detail, part, turn_id, request_id)
            values (%s, %s, %s, %s, 'test:erase-receipt', 'Copied chat text', 'send', 'done', 'Copied chat text',
                    '{"excerpt":"Copied chat text","cost_usd":0.25}', 'Copied chat text', %s, %s) returning id
        """, (workspace, chat, job, owner.user_id, turn, turn)).fetchone()
        digest = 'a' * 64
        db.execute(
            "insert into public.kalmex_conversation_sources (id, user_id, conversation_id, name, sha256, mime) "
            "values (gen_random_uuid(), %s, %s, 'Copied chat text', %s, 'text/plain')",
            (workspace, chat, digest),
        )
        sending = outbox_row('sending')
        held = outbox_row('held')
        sent = outbox_row('sent')
        try:
            unseeded = []
            for table, column in db.execute("""
                select table_name, column_name from kalmex_private.chat_erase_sources
                where schema_name = 'public' and treatment = 'W' order by 1, 2
            """):
                query = psycopg.sql.SQL(
                    'select 1 from public.{} where user_id = %s and strpos({}::text, %s) > 0 limit 1'
                ).format(psycopg.sql.Identifier(table), psycopg.sql.Identifier(column))
                if db.execute(query, (workspace, 'Copied chat text')).fetchone() is None:
                    unseeded.append((table, column))
            assert unseeded == []
            assert trash_rpc(stack, 'trash', member, workspace, p_chat=chat) == {'outcome': 'not_found'}
            approval, = db.execute("""
                insert into public.kalmex_chat_approvals
                    (user_id, conversation_id, author_id, kind, title, expires_at)
                values (%s, %s, %s, 'agent.create_scheduled_job', 'Copied chat text', now()) returning id
            """, (workspace, chat, owner.user_id)).fetchone()
            schedule, = db.execute("""
                insert into public.kalmex_agent_schedules
                    (user_id, conversation_id, author_id, approval_id, title, request, rule)
                values (%s, %s, %s, %s, 'Copied chat text', 'Copied chat text', '{}') returning id
            """, (workspace, chat, owner.user_id, approval)).fetchone()
            assert trash_rpc(stack, 'trash', owner, workspace, p_chat=chat)['outcome'] == 'active_schedule'
            db.execute("update public.kalmex_agent_schedules set status = 'stopped' where id = %s", (schedule,))
            removed = stack.call('DELETE', f'/chats/{chat}', owner.token, workspace=workspace)
            assert removed.status_code == 200 and removed.json()['outcome'] == 'trashed', removed.text
            assert trash_rpc(stack, 'trash_list', member, workspace) == []
            search = stack.call('GET', '/history/threads', owner.token, workspace=workspace)
            assert search.status_code == 200, search.text
            assert all(row['id'] != chat for row in search.json()['threads'])
            snapshot = stack.call('GET', f'/brain/v2/chats/{chat}/state', owner.token, workspace=workspace)
            assert snapshot.status_code == 404, snapshot.text
            outbox = stack.call('GET', '/background/outbox', owner.token, workspace=workspace)
            assert outbox.status_code == 200, outbox.text
            assert str(held) not in {row['id'] for row in outbox.json()['messages']}
            outbox_rpc = rest(stack, 'POST', 'rpc/kalmex_chat_outbox_list', member.token, workspace,
                              content=json.dumps({'p_user': workspace}))
            assert outbox_rpc.status_code == 404, outbox_rpc.text
            direct = db.execute('select public.kalmex_chat_summaries_search(%s)', (workspace,)).fetchone()[0]
            assert all(row['id'] != chat for row in direct['items'])
            assert db.execute('select public.kalmex_outbox_due(%s, now())', (workspace,)).fetchone() == ([],)
            assert db.execute('select public.kalmex_outbox_claim(%s, %s, now())', (workspace, held)).fetchone() == (None,)
            assert stack.call('POST', f'/chats/{chat}/restore', member.token, workspace=workspace).status_code == 404
            restored = stack.call('POST', f'/chats/{chat}/restore', owner.token, workspace=workspace)
            assert restored.status_code == 200 and restored.json()['outcome'] == 'restored', restored.text
            restored_outbox = stack.call('GET', '/background/outbox', owner.token, workspace=workspace)
            assert restored_outbox.status_code == 200, restored_outbox.text
            assert str(held) in {row['id'] for row in restored_outbox.json()['messages']}
            claim, = db.execute('select public.kalmex_outbox_claim(%s, %s, now())', (workspace, held)).fetchone()
            assert claim['payload'] == {'body': 'Copied chat text'}
            assert db.execute('select public.kalmex_outbox_repair(%s, 600)', (workspace,)).fetchone() == (0,)
            db.execute("update public.kalmex_outbox set status = 'held', claim_token = null where id = %s", (held,))
            assert trash_rpc(stack, 'trash', owner, workspace, p_chat=chat)['outcome'] == 'trashed'
            assert trash_rpc(stack, 'erase', owner, workspace, p_chat=chat)['outcome'] == 'busy'
            db.execute("update public.kalmex_outbox set status = 'failed' where id = %s", (sending,))
            with psycopg.connect(stack.stack.dsn()) as lock_holder:
                lock_holder.execute('select 1 from public.kalmex_outbox where id = %s for no key update', (held,))
                assert trash_rpc(stack, 'erase', owner, workspace, p_chat=chat)['outcome'] == 'busy'
            assert stack.call('DELETE', f'/chats/{chat}/erase', member.token, workspace=workspace).status_code == 404
            erased = stack.call('DELETE', f'/chats/{chat}/erase', owner.token, workspace=workspace)
            assert erased.status_code == 200 and erased.json()['outcome'] == 'erased', erased.text
            assert trash_rpc(stack, 'restore', owner, workspace, p_chat=chat)['outcome'] == 'not_found'
            db.execute('set role service_role')
            assert db.execute('select status, payload, reason from public.kalmex_outbox where id = %s', (sent,)).fetchone() == (
                'sent', {}, '',
            )
            assert db.execute('select 1 from public.kalmex_outbox where id = %s', (held,)).fetchone() is None
            assert db.execute('select chat_id, content from public.memories where id = %s', (memory,)).fetchone() == (
                None, 'Learned value',
            )
            assert db.execute("select title, inputs->>'request' from public.kalmex_chat_results where id = %s",
                              (completed,)).fetchone() == (original_title, original_request)
            assert db.execute('select action, status, summary, detail, turn_id, request_id '
                              'from public.kalmex_agent_receipts where id = %s',
                              (receipt,)).fetchone() == ('send', 'done', '', {'cost_usd': 0.25}, None, None)
            assert db.execute('select source_thread_id, source_turn_id, value from public.kalmex_stated_facts '
                              "where user_id = %s and subject = 'local-test'", (workspace,)).fetchone() == (
                None, None, 'Learned value',
            )
            assert db.execute('select 1 from public.kalmex_conversation_sources where conversation_id = %s',
                              (chat,)).fetchone() is None
            assert db.execute('select 1 from public.kalmex_chat_blob_cleanup where user_id = %s and path = %s',
                              (workspace, f'sources/{workspace}/{digest}')).fetchone() == (1,)
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                db.execute("insert into public.kalmex_chat_turns (id, user_id, conversation_id, message)"
                           " values (gen_random_uuid(), %s, %s, 'Late reply')", (workspace, chat))
            db.execute('reset role')
            survivors = set()
            relations = db.execute(
                "select table_schema, table_name from information_schema.tables "
                "where table_type = 'BASE TABLE' and table_schema in ('public', 'kalmex_private')"
            )
            for schema, table in relations:
                query = psycopg.sql.SQL(
                    'select 1 from {}.{} t where strpos(to_jsonb(t)::text, %s) > 0 limit 1'
                ).format(psycopg.sql.Identifier(schema), psycopg.sql.Identifier(table))
                if db.execute(query, ('Copied chat text',)).fetchone():
                    survivors.add((schema, table))
            assert survivors == {('public', 'kalmex_chat_results')}
            assert db.execute('select public.kalmex_outbox_claim(%s, %s, now())', (workspace, held)).fetchone() == (None,)
        finally:
            db.execute('reset role')
            _flags_refreshed()


def test_multi_chat_review_survives_and_late_chat_writes_are_refused(authored_chat):
    stack, owner, _, workspace, _ = authored_chat
    opened = [stack.call('POST', '/brain/v2/chats', owner.token, workspace=workspace) for _ in range(2)]
    assert all(r.status_code == 201 for r in opened)
    chat, other = (r.json()['conversation_id'] for r in opened)
    with psycopg.connect(stack.stack.dsn(), autocommit=True) as db:
        if not db.execute("select to_regprocedure('kalmex_private.chat_trash_access_ready()')").fetchone()[0]:
            pytest.skip('requires release N+1')
        review, = db.execute("""
            insert into public.kalmex_chat_reviews
                (id, user_id, author_id, question, answer, error, coverage, status)
            values (gen_random_uuid(), %s, %s, 'Removed text', 'Combined answer includes removed text', '',
                    jsonb_build_object('chat_ids', jsonb_build_array(%s::text, %s::text)), 'ready')
            returning id
        """, (workspace, owner.user_id, chat, other)).fetchone()
        unrelated, = db.execute("""
            insert into public.kalmex_chat_reviews (id, user_id, author_id, question, answer, coverage)
            values (gen_random_uuid(), %s, %s, 'Another question', 'Another answer', '{"chat_ids":"old-format"}')
            returning id
        """, (workspace, owner.user_id)).fetchone()
        db.execute("""
            insert into public.kalmex_chat_trash (user_id, chat_id, author_id, trashed_by)
            values (%s, %s, %s, %s)
        """, (workspace, chat, owner.user_id, owner.user_id))
        assert trash_rpc(stack, 'erase', owner, workspace, p_chat=chat)['outcome'] == 'erased'
        assert db.execute('select coverage, question, answer, error from public.kalmex_chat_reviews where id = %s',
                          (review,)).fetchone() == ({'chat_ids': [other]}, '', '', '')
        assert db.execute('select answer from public.kalmex_chat_reviews where id = %s',
                          (unrelated,)).fetchone() == ('Another answer',)
        db.execute('set role service_role')
        statements = (
            ("insert into public.kalmex_conversation_sources (id, user_id, conversation_id, name, sha256, mime) "
             "values (gen_random_uuid(), %s, %s, 'Late text', repeat('b',64), 'text/plain')", (workspace, chat)),
            ("insert into public.kalmex_work_context (user_id, conversation_id, work_id, sequence, record) "
             "values (%s, %s, gen_random_uuid(), 1, '{\"text\":\"Late text\"}')", (workspace, chat)),
            ("insert into public.kalmex_research_records (user_id, conversation_id, author_id, query, result, answer) "
             "values (%s, %s, %s, 'Late text', '{}', 'Late text')", (workspace, chat, owner.user_id)),
        )
        for statement, values in statements:
            with pytest.raises(psycopg.errors.InsufficientPrivilege, match='Conversation unavailable'):
                db.execute(statement, values)

def test_erase_removes_the_front_rows_of_the_chats_requests_only(authored_chat):
    """The conversation role's writer leases and released holders of an erased chat's requests go with it (the leases
    by their request's cascade, the released holders by the erase); the rows of another chat's request stay."""
    stack, owner, _, workspace, _ = authored_chat
    opened = [stack.call('POST', '/brain/v2/chats', owner.token, workspace=workspace) for _ in range(2)]
    assert all(r.status_code == 201 for r in opened)
    chat, other = (r.json()['conversation_id'] for r in opened)
    with psycopg.connect(stack.stack.dsn(), autocommit=True) as db:
        if not db.execute("select to_regprocedure('kalmex_private.chat_trash_access_ready()')").fetchone()[0]:
            pytest.skip('requires release N+1')
        requests = {}
        for cid in (chat, other):
            turn, = db.execute("""
                insert into public.kalmex_chat_turns (id, user_id, conversation_id, author_id, message, status)
                values (gen_random_uuid(), %s, %s, %s, 'Front rows fixture', 'done') returning id
            """, (workspace, cid, owner.user_id)).fetchone()
            db.execute("""
                insert into public.kalmex_requests (id, user_id, conversation_id, author_id, seq, message)
                values (%s, %s, %s, %s, 1, 'Front rows fixture')
            """, (turn, workspace, cid, owner.user_id))
            db.execute("update public.kalmex_requests set state = 'failed' where id = %s", (turn,))
            db.execute("""
                insert into kalmex_private.front_leases (request_id, user_id, token, generation, holder, beat_at, until)
                values (%s, %s, gen_random_uuid(), 1, 'route-a', now(), now())
            """, (turn, workspace))
            db.execute("""
                insert into kalmex_private.front_released (request_id, holder, user_id) values
                (%s, 'route-a', %s), (%s, 'route-b', %s)
            """, (turn, workspace, turn, workspace))
            db.execute('''insert into public.kalmex_turn_marks(user_id,conversation_id,turn_id,role,kind,label,at,by)
                          values (%s,%s,%s,'source','erased','Private label',now(),%s)''',
                       (workspace, cid, turn, owner.user_id))
            requests[cid] = turn

        def rows(request):
            return (db.execute('select count(*) from kalmex_private.front_leases where request_id = %s',
                               (request,)).fetchone()[0],
                    db.execute('select count(*) from kalmex_private.front_released where request_id = %s',
                               (request,)).fetchone()[0])

        assert rows(requests[chat]) == rows(requests[other]) == (1, 2)
        db.execute("""
            insert into public.kalmex_chat_trash (user_id, chat_id, author_id, trashed_by)
            values (%s, %s, %s, %s)
        """, (workspace, chat, owner.user_id, owner.user_id))
        assert trash_rpc(stack, 'erase', owner, workspace, p_chat=chat)['outcome'] == 'erased'
        assert db.execute('select conversation_id::text from public.kalmex_turn_marks where turn_id in (%s,%s)',
                          (requests[chat], requests[other])).fetchall() == [(str(other),)]
        assert rows(requests[chat]) == (0, 0)
        assert rows(requests[other]) == (1, 2)
        counts, = db.execute('select counts from public.kalmex_chat_erase_log where user_id = %s and chat_id = %s',
                             (workspace, chat)).fetchone()
        assert (counts['front_leases'], counts['front_released']) == (1, 2)


def test_a_person_erases_a_chat_with_an_older_job_whose_data_names_its_author(authored_chat):
    """Jobs from before 6 Dec still name their author inside their data. The erase scrub rewrites that data; the author
    stamp refused it, so the person could not erase the chat (it stayed whole in the Trash). The author column stays."""
    stack, owner, _, workspace, _ = authored_chat
    opened = [stack.call('POST', '/brain/v2/chats', owner.token, workspace=workspace) for _ in range(2)]
    assert all(r.status_code == 201 for r in opened)
    chat, other = (r.json()['conversation_id'] for r in opened)
    with psycopg.connect(stack.stack.dsn(), autocommit=True) as db:
        if not db.execute("select to_regprocedure('kalmex_private.chat_trash_access_ready()')").fetchone()[0]:
            pytest.skip('requires release N+1')
        jobs = {}
        for cid in (chat, other):
            jobs[cid], = db.execute("""
                insert into public.kalmex_jobs (id, user_id, kind, request, context, status, author_id)
                values (gen_random_uuid(), %s, 'test:chat', 'Older job request',
                        jsonb_build_object('conversation_id', %s::text, 'author_id', %s::text, 'excerpt', 'Older job text'),
                        'completed', %s) returning id
            """, (workspace, cid, owner.user_id, owner.user_id)).fetchone()
        db.execute("""
            insert into public.kalmex_chat_trash (user_id, chat_id, author_id, trashed_by)
            values (%s, %s, %s, %s)
        """, (workspace, chat, owner.user_id, owner.user_id))
        assert trash_rpc(stack, 'erase', owner, workspace, p_chat=chat)['outcome'] == 'erased'
        request, context, author = db.execute('select request, context, author_id from public.kalmex_jobs where id = %s',
                                              (jobs[chat],)).fetchone()
        assert (request, context, str(author)) == ('', {'conversation_id': chat}, str(owner.user_id))
        # the other chat's job is untouched, and a person's own statement still may not change the copy of the author
        assert db.execute('select context from public.kalmex_jobs where id = %s', (jobs[other],)).fetchone()[0][
            'author_id'] == str(owner.user_id)
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match='author never changes'):
            with db.transaction():
                as_person(db, owner, workspace)
                db.execute("update public.kalmex_jobs set context = context || jsonb_build_object('author_id', %s::text) "
                           "where id = %s", (str(uuid.uuid4()), jobs[other]))


def test_a_saved_result_of_a_trashed_chat_hides_its_chat_and_keeps_only_the_result_after_erase(authored_chat):
    """The results line (20261123120000): a saved result's request link (kalmex_result_requests) and its chat's title
    (kalmex_result_list.conversation_title) follow the chat. While the chat is in the trash neither reaches the author
    or a member, through the view, the link table, the list or the reopen. After the erase the link rows are gone (their
    request's cascade, counted in the erase log) and the finished Result stays, with a null request and no title."""
    stack, owner, member, workspace, _ = authored_chat
    opened = stack.call('POST', '/brain/v2/chats', owner.token, workspace=workspace)
    assert opened.status_code == 201, opened.text
    chat = opened.json()['conversation_id']
    title = 'Quarterly supplier review'
    with psycopg.connect(stack.stack.dsn(), autocommit=True) as db:
        if not db.execute("select to_regprocedure('kalmex_private.chat_trash_access_ready()')").fetchone()[0]:
            pytest.skip('requires release N+1')
        db.execute('update public.kalmex_chat_directory set title = %s, shared_at = now() where id = %s', (title, chat))
        turn, = db.execute("""
            insert into public.kalmex_chat_turns (id, user_id, conversation_id, author_id, message, status)
            values (gen_random_uuid(), %s, %s, %s, 'Result link fixture', 'done') returning id
        """, (workspace, chat, owner.user_id)).fetchone()
        db.execute("""
            insert into public.kalmex_requests (id, user_id, conversation_id, author_id, seq, message)
            values (%s, %s, %s, %s, 1, 'Result link fixture')
        """, (turn, workspace, chat, owner.user_id))
        db.execute("update public.kalmex_requests set state = 'failed' where id = %s", (turn,))
        job, = db.execute("""
            insert into public.kalmex_jobs (id, user_id, kind, request, context, status)
            values (gen_random_uuid(), %s, 'test:chat', 'Result link fixture',
                    jsonb_build_object('conversation_id', %s::text), 'completed') returning id
        """, (workspace, chat)).fetchone()
        result, = db.execute('select id from public.kalmex_chat_results where job_id = %s', (job,)).fetchone()
        db.execute('update public.kalmex_chat_results set shared_at = now(), shared_by = %s where id = %s',
                   (owner.user_id, result))
        db.execute("""
            insert into public.kalmex_result_requests (result_id, user_id, conversation_id, request_id, request_seq)
            values (%s, %s, %s, %s, 1)
        """, (result, workspace, chat, turn))
        result, turn = str(result), str(turn)

        def surfaces(person):
            """What one person reads of the result: (view row, link row, list item, reopen) or None each."""
            def table(name, key):
                got = rest(stack, 'GET', f'{name}?select=*&{key}=eq.{result}', person.token, workspace)
                assert got.status_code == 200, got.text
                return got.json()[0] if got.json() else None
            listed = stack.call('GET', '/history/results', person.token, workspace=workspace)
            assert listed.status_code == 200, listed.text
            item = next((r for r in listed.json()['results'] if r['id'] == result), None)
            reopened = stack.call('GET', f'/history/results/{result}', person.token, workspace=workspace)
            assert reopened.status_code in (200, 404), reopened.text
            return (table('kalmex_result_list', 'id'), table('kalmex_result_requests', 'result_id'), item,
                    reopened.json() if reopened.status_code == 200 else None)

        for person in (owner, member):
            view, link, item, reopen = surfaces(person)
            assert view['conversation_title'] == title and view['request_id'] == turn
            assert link['request_id'] == turn
            assert item['conversation_title'] == title and item['request_id'] == turn
            assert reopen['chat_title'] == title and reopen['request_id'] == turn

        db.execute("""
            insert into public.kalmex_chat_trash (user_id, chat_id, author_id, trashed_by)
            values (%s, %s, %s, %s)
        """, (workspace, chat, owner.user_id, owner.user_id))
        for person in (owner, member):
            got = surfaces(person)
            assert title not in json.dumps(got, default=str) and turn not in json.dumps(got, default=str), got
            assert got[1] is None

        assert trash_rpc(stack, 'erase', owner, workspace, p_chat=chat)['outcome'] == 'erased'
        assert db.execute('select count(*) from public.kalmex_result_requests where result_id = %s',
                          (result,)).fetchone() == (0,)
        assert db.execute('select count(*) from public.kalmex_chat_results where id = %s', (result,)).fetchone() == (1,)
        counts, = db.execute('select counts from public.kalmex_chat_erase_log where user_id = %s and chat_id = %s',
                             (workspace, chat)).fetchone()
        assert counts['kalmex_result_requests'] == 1
        for person in (owner, member):
            view, link, item, reopen = surfaces(person)
            assert view is not None and view['conversation_title'] is None and view['request_id'] is None
            assert view['request_seq'] is None and link is None
            assert reopen is not None and reopen['chat_title'] is None and reopen['request_id'] is None
            assert title not in json.dumps([view, item, reopen], default=str)


def test_erase_races_outbox_claim_for_200_chats(authored_chat):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from uuid import uuid4

    stack, owner, _, workspace, _ = authored_chat
    dsn = stack.stack.dsn()
    with psycopg.connect(dsn, autocommit=True) as control:
        if control.execute("select to_regprocedure('kalmex_private.chat_trash_access_ready()')").fetchone()[0] is None:
            pytest.skip('requires the review-stage migrations')
        try:
            with (
                psycopg.connect(dsn, autocommit=True) as claimant,
                psycopg.connect(dsn, autocommit=True) as eraser,
                ThreadPoolExecutor(max_workers=2) as executor,
            ):
                for db in (claimant, eraser):
                    db.execute("set statement_timeout = '5s'")
                eraser.execute('set role authenticated')
                eraser.execute("select set_config('request.jwt.claims', %s, false)", (json.dumps(owner.claims),))

                for _ in range(200):
                    chat = uuid4()
                    control.execute(
                        'insert into public.kalmex_chat_sessions (id, user_id, author_id) values (%s, %s, %s)',
                        (chat, workspace, owner.user_id),
                    )
                    row, = control.execute("""
                        insert into public.kalmex_outbox (user_id, channel, release_at, payload)
                        values (%s, 'test', now(), jsonb_build_object('data', jsonb_build_object('conversation', %s::text)))
                        returning id
                    """, (workspace, chat)).fetchone()
                    start = Barrier(2, timeout=5)

                    def claim():
                        start.wait()
                        return claimant.execute('select public.kalmex_outbox_claim(%s, %s, now())',
                                                (workspace, row)).fetchone()[0]

                    def trash_and_erase():
                        start.wait()
                        assert eraser.execute('select public.kalmex_chat_trash(%s, %s)',
                                              (workspace, chat)).fetchone()[0]['outcome'] == 'trashed'
                        return eraser.execute('select public.kalmex_chat_erase(%s, %s)',
                                              (workspace, chat)).fetchone()[0]['outcome']

                    claim_result = executor.submit(claim)
                    erase_result = executor.submit(trash_and_erase)
                    won = bool(claim_result.result(timeout=10))
                    outcome = erase_result.result(timeout=10)
                    assert outcome in ('erased', 'busy')
                    assert not (won and outcome == 'erased')
                    if outcome == 'busy':
                        control.execute("update public.kalmex_outbox set status = 'failed', claim_token = null where id = %s "
                                        "and status = 'sending'", (row,))
                        assert eraser.execute('select public.kalmex_chat_erase(%s, %s)',
                                              (workspace, chat)).fetchone()[0]['outcome'] == 'erased'
                    assert claimant.execute('select public.kalmex_outbox_claim(%s, %s, now())',
                                            (workspace, row)).fetchone() == (None,)
        finally:
            pass


def test_outbox_completion_ignores_a_token_replaced_during_send(authored_chat, monkeypatch):
    import asyncio
    from datetime import datetime, timezone

    from services.background import outbox
    from services.supabase_client import bound_job

    stack, _, _, _, _ = authored_chat
    _, workspace = stack.owner_with_workspace('Disposable send fence workspace')
    with psycopg.connect(stack.stack.dsn(), autocommit=True) as db:
        row, = db.execute(
            "insert into public.kalmex_outbox (user_id, channel, release_at) "
            "values (%s, 'test', now() - interval '1 hour') returning id", (workspace,),
        ).fetchone()

        async def provider(_payload):
            db.execute('update public.kalmex_outbox set claim_token = gen_random_uuid() where id = %s', (row,))
            return True

        monkeypatch.setitem(outbox.CHANNELS, 'test', provider)
        monkeypatch.setattr(outbox.clock, 'in_quiet_hours', lambda *_: False)
        with bound_job(workspace):
            result = asyncio.run(outbox.release_due(workspace, datetime.now(timezone.utc)))
        assert result == {'sent': 0, 'failed': 0, 'checked': 1}
        assert db.execute('select status from public.kalmex_outbox where id = %s', (row,)).fetchone() == ('sending',)
        with bound_job(workspace):
            assert workspace in asyncio.run(outbox.workspaces_with_due())
        db.execute("update public.kalmex_outbox set claimed_at = now() - interval '601 seconds' where id = %s", (row,))
        monkeypatch.setattr(outbox.clock, 'in_quiet_hours', lambda *_: True)
        with bound_job(workspace):
            assert asyncio.run(outbox.release_due(workspace)) == {'sent': 0, 'held': 'quiet hours'}
        assert db.execute('select status, claim_token from public.kalmex_outbox where id = %s',
                          (row,)).fetchone() == ('failed', None)

def test_sweep_skips_day_29_and_resumes_after_one_committed_erase(authored_chat):
    stack, owner, _, workspace, _ = authored_chat
    with psycopg.connect(stack.stack.dsn(), autocommit=True) as db:
        if db.execute("select to_regprocedure('kalmex_private.chat_trash_access_ready()')").fetchone()[0] is None:
            pytest.skip('requires the review-stage migrations')
        ids = []
        for days in (29, 30, 30):
            chat, = db.execute(
                'insert into public.kalmex_chat_sessions (id, user_id, author_id) '
                'values (gen_random_uuid(), %s, %s) returning id', (workspace, owner.user_id),
            ).fetchone()
            db.execute("""
                insert into public.kalmex_chat_trash (user_id, chat_id, author_id, trashed_by, trashed_at, erase_after)
                values (%s, %s, %s, %s, now() - make_interval(days => %s), now() + make_interval(days => 30 - %s))
            """, (workspace, chat, owner.user_id, owner.user_id, days, days))
            ids.append(str(chat))

        db.execute('set role service_role')
        due, = db.execute('select public.kalmex_chat_erase_due(%s)', (workspace,)).fetchone()
        assert set(due) == set(ids[1:])
        assert db.execute('select public.kalmex_chat_erase(%s, %s)', (workspace, ids[0])).fetchone() == (
            {'outcome': 'not_found'},
        )
        first, = db.execute('select public.kalmex_chat_erase(%s, %s)', (workspace, due[0])).fetchone()
        assert first['outcome'] == 'erased'

    # The next dispatcher process sees only the remaining due chat after the first one committed.
    with psycopg.connect(stack.stack.dsn(), autocommit=True) as db:
        db.execute('set role service_role')
        assert db.execute('select public.kalmex_chat_erase_due(%s)', (workspace,)).fetchone() == ([due[1]],)
        assert db.execute('select public.kalmex_chat_erase(%s, %s)', (workspace, due[1])).fetchone()[0]['outcome'] == 'erased'
        assert db.execute('select public.kalmex_chat_erase_due(%s)', (workspace,)).fetchone() == ([],)
        assert db.execute('select count(*) from public.kalmex_chat_erase_log where user_id = %s and chat_id = any(%s::uuid[])',
                          (workspace, due)).fetchone() == (2,)

def test_trashed_shared_chat_is_available_only_to_its_author(authored_chat):
    stack, owner, author, workspace, _ = authored_chat
    admin = stack.sign_up()
    other, other_workspace = stack.owner_with_workspace('Other disposable workspace')
    with psycopg.connect(stack.stack.dsn(), autocommit=True) as db:
        if db.execute("select to_regprocedure('kalmex_private.chat_trash_access_ready()')").fetchone()[0] is None:
            pytest.skip('requires the review-stage migrations')
        db.execute("insert into public.workspace_members (workspace_id, user_id, role) values (%s,%s,'admin')",
                   (workspace, admin.user_id))
        session = stack.call('POST', '/brain/v2/chats', author.token, workspace=workspace)
        assert session.status_code == 201, session.text
        chat = session.json()['conversation_id']
        db.execute('update public.kalmex_chat_directory set shared_at = now() where user_id = %s and id = %s',
                   (workspace, chat))
        db.execute("""
            insert into public.kalmex_chat_trash (user_id, chat_id, author_id, trashed_by)
            values (%s, %s, %s, %s)
        """, (workspace, chat, author.user_id, author.user_id))

        for person in (owner, admin):
            assert all(row['id'] != chat for row in trash_rpc(stack, 'trash_list', person, workspace))
            assert trash_rpc(stack, 'restore', person, workspace, p_chat=chat)['outcome'] == 'not_found'
            assert trash_rpc(stack, 'erase', person, workspace, p_chat=chat)['outcome'] == 'not_found'
            assert stack.call('GET', f'/history/threads/{chat}', person.token, workspace=workspace).status_code == 404
        assert trash_rpc(stack, 'trash_list', other, other_workspace) == []
        cross = rest(stack, 'POST', 'rpc/kalmex_chat_restore', other.token, other_workspace,
                     content=json.dumps({'p_user': other_workspace, 'p_chat': chat}))
        assert cross.status_code in (400, 403), cross.text
        assert stack.call('POST', f'/chats/{chat}/restore', other.token, workspace=other_workspace).status_code == 404
        assert stack.call('DELETE', f'/chats/{chat}/erase', other.token, workspace=other_workspace).status_code == 404
        assert stack.call('GET', '/chats/trash', workspace=workspace).status_code == 401
        assert [row['id'] for row in trash_rpc(stack, 'trash_list', author, workspace)] == [chat]
        db.execute('delete from public.workspace_members where workspace_id = %s and user_id = %s',
                   (workspace, author.user_id))
        denied = rest(stack, 'POST', 'rpc/kalmex_chat_trash_list', author.token, workspace,
                      content=json.dumps({'p_user': workspace}))
        assert denied.status_code == 403, denied.text

def test_erase_does_not_wait_for_a_turn_locked_by_a_reply_writer(authored_chat):
    stack, owner, _, workspace, _ = authored_chat
    dsn = stack.stack.dsn()
    with psycopg.connect(dsn, autocommit=True) as db:
        if db.execute("select to_regprocedure('kalmex_private.chat_trash_access_ready()')").fetchone()[0] is None:
            pytest.skip('requires the review-stage migrations')
        chat, = db.execute(
            'insert into public.kalmex_chat_sessions (id, user_id, author_id) '
            'values (gen_random_uuid(), %s, %s) returning id', (workspace, owner.user_id),
        ).fetchone()
        turn, = db.execute("""
            insert into public.kalmex_chat_turns (id, user_id, conversation_id, message, status)
            values (gen_random_uuid(), %s, %s, 'Local example', 'done') returning id
        """, (workspace, chat)).fetchone()
        db.execute("""
            insert into public.kalmex_chat_trash (user_id, chat_id, author_id, trashed_by, erase_after)
            values (%s, %s, %s, %s, now())
        """, (workspace, chat, owner.user_id, owner.user_id))

        with psycopg.connect(dsn) as writer:
            writer.execute('select 1 from public.kalmex_chat_turns where id = %s for no key update', (turn,))
            db.execute("set statement_timeout = '2s'")
            db.execute('set role service_role')
            assert db.execute('select public.kalmex_chat_erase(%s, %s)', (workspace, chat)).fetchone() == (
                {'outcome': 'busy'},
            )
        assert db.execute('select public.kalmex_chat_erase(%s, %s)', (workspace, chat)).fetchone()[0]['outcome'] == 'erased'

@pytest.mark.parametrize('operation', ['trash', 'restore', 'erase'])
def test_lifecycle_operation_finishes_while_a_reply_writer_has_a_turn(authored_chat, operation):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    stack, owner, _, workspace, _ = authored_chat
    dsn = stack.stack.dsn()
    with psycopg.connect(dsn, autocommit=True) as db:
        if db.execute("select to_regprocedure('kalmex_private.chat_trash_access_ready()')").fetchone()[0] is None:
            pytest.skip('requires the review-stage migrations')
        chat, = db.execute(
            'insert into public.kalmex_chat_sessions (id, user_id, author_id) '
            'values (gen_random_uuid(), %s, %s) returning id', (workspace, owner.user_id),
        ).fetchone()
        turn, = db.execute("""
            insert into public.kalmex_chat_turns (id, user_id, conversation_id, message, status)
            values (gen_random_uuid(), %s, %s, 'Local example', 'done') returning id
        """, (workspace, chat)).fetchone()
        if operation != 'trash':
            db.execute("""
                insert into public.kalmex_chat_trash (user_id, chat_id, author_id, trashed_by)
                values (%s, %s, %s, %s)
            """, (workspace, chat, owner.user_id, owner.user_id))
        start = Barrier(2, timeout=5)

        def reply():
            with psycopg.connect(dsn) as writer:
                writer.execute("set local statement_timeout = '7s'")
                writer.execute('select 1 from public.kalmex_chat_turns where id = %s for no key update', (turn,))
                start.wait()
                writer.execute('select pg_advisory_xact_lock(hashtextextended(%s, 0))', (str(chat),))
                writer.execute("update public.kalmex_chat_turns set reply = 'Local reply' where id = %s", (turn,))

        def act():
            with psycopg.connect(dsn) as actor:
                actor.execute("set local statement_timeout = '7s'")
                actor.execute('set local role authenticated')
                actor.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(owner.claims),))
                start.wait()
                fn = 'public.kalmex_chat_' + operation
                return actor.execute(f'select {fn}(%s, %s)', (workspace, chat)).fetchone()[0]['outcome']

        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                writing = pool.submit(reply)
                change = pool.submit(act)
                assert change.result(timeout=9) in {
                    'trash': {'trashed'}, 'restore': {'restored'}, 'erase': {'erased', 'busy'},
                }[operation]
                writing.result(timeout=9)
        finally:
            pass


@pytest.mark.parametrize('state', ['received', 'working'])
def test_legacy_delete_refuses_live_requests_during_compatibility(authored_chat, state):
    stack, owner, _, workspace, _ = authored_chat
    with psycopg.connect(stack.stack.dsn(), autocommit=True) as db:
        if db.execute("select to_regprocedure('kalmex_private.reject_erased_chat_insert()')").fetchone()[0] is None:
            pytest.skip('requires release N')
        chat, = db.execute(
            'insert into public.kalmex_chat_sessions (id, user_id, author_id) '
            'values (gen_random_uuid(), %s, %s) returning id', (workspace, owner.user_id),
        ).fetchone()
        turn, = db.execute("""
            insert into public.kalmex_chat_turns (id, user_id, conversation_id, message, status)
            values (gen_random_uuid(), %s, %s, 'Local draft', 'done') returning id
        """, (workspace, chat)).fetchone()
        db.execute("""
            insert into public.kalmex_requests
                (id, user_id, conversation_id, author_id, seq, message)
            values (%s, %s, %s, %s, 1, 'Local draft')
        """, (turn, workspace, chat, owner.user_id))
        if state == 'working':
            db.execute("""
                insert into public.kalmex_work_items
                    (user_id, request_id, conversation_id, author_id, kind, executor, title, budget_usd)
                values (%s, %s, %s, %s, 'quick', 'inline', 'Local work', 1)
            """, (workspace, turn, chat, owner.user_id))
            db.execute("update public.kalmex_requests set state = 'working', outcome = 'delegate' where id = %s",
                       (turn,))
        reply = rest(stack, 'POST', 'rpc/kalmex_chat_delete', owner.token, workspace,
                     content=json.dumps({'p_user': workspace, 'p_chat': str(chat)}))
        assert reply.status_code >= 400, f'Legacy delete unexpectedly returned HTTP {reply.status_code}'
        assert reply.json()['code'] == '55000', reply.text
        assert db.execute('select 1 from public.kalmex_chat_sessions where id = %s', (chat,)).fetchone() == (1,)


def _notes_seen(stack, person, workspace, after):
    """The person's live notes above `after` as the person reads them (the notes' row rule), (seq, kind, ref, chat)."""
    got = rest(stack, 'GET', f'kalmex_live_notes?seq=gt.{after}&select=seq,kind,ref,chat&order=seq',
               person.token, workspace)
    assert got.status_code == 200, got.text
    return [(n['seq'], n['kind'], n['ref'], n['chat']) for n in got.json()]


def _mark(db, workspace, person):
    got = db.execute('select seq from kalmex_private.live_marks where user_id = %s and person_id = %s',
                     (workspace, person.user_id)).fetchone()
    return int(got[0]) if got else 0


def test_trash_and_restore_tell_every_reader_of_the_chat_live(authored_chat):
    """S14 - CHAT-TRASH-LAND-FIX (check M1): trash and restore change who may see a chat, so they write a chats.chats note
    to everyone who could read it a moment before (trash: a note naming nothing, readable although the chat is now
    hidden) and to its readers again (restore: a note naming the chat). Author and a member of a shared chat; a member
    of a private chat gets nothing. The screens read the chat list again on chats.chats (ChatsWindow, useLive), and what
    waits and the list of work on theirs: the trash takes a chat's cards and jobs along."""
    stack, owner, _, workspace, _ = authored_chat
    member, second = stack.sign_up(), stack.sign_up()     # members of their own (another test removes the fixture's)
    with psycopg.connect(stack.stack.dsn(), autocommit=True) as db:
        if db.execute("select to_regprocedure('kalmex_private.chat_trash_access_ready()')").fetchone()[0] is None:
            pytest.skip('requires the next release (the readiness marker)')
        for person in (member, second):
            db.execute("insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, 'member')",
                       (workspace, person.user_id))
        chats = []
        for _ in range(2):
            made = stack.call('POST', '/brain/v2/chats', owner.token, workspace=workspace)
            assert made.status_code == 201, made.text
            chats.append(made.json()['conversation_id'])
        shared, private = chats
        db.execute('update public.kalmex_chat_directory set shared_at = now() where user_id = %s and id = %s',
                   (workspace, shared))
        people = (owner, member, second)
        gone = [(kind, None, None) for kind in ('actions.waiting', 'chats.chats', 'work.items')]

        before = {p.user_id: _mark(db, workspace, p) for p in people}
        assert trash_rpc(stack, 'trash', owner, workspace, p_chat=shared)['outcome'] == 'trashed'
        for p in (owner, member, second):       # shared: every member could read it a moment before
            assert [n[1:] for n in _notes_seen(stack, p, workspace, before[p.user_id])] == gone, p.email
        before = {p.user_id: _mark(db, workspace, p) for p in people}
        assert trash_rpc(stack, 'restore', owner, workspace, p_chat=shared)['outcome'] == 'restored'
        for p in people:
            got = _notes_seen(stack, p, workspace, before[p.user_id])
            assert [n[1:] for n in got] == [(kind, shared, shared) for kind, _, _ in gone], (p.email, got)

        before = {p.user_id: _mark(db, workspace, p) for p in people}
        assert trash_rpc(stack, 'trash', owner, workspace, p_chat=private)['outcome'] == 'trashed'
        assert [n[1:] for n in _notes_seen(stack, owner, workspace, before[owner.user_id])] == gone
        for p in (member, second):              # a private chat: nobody else could read it, nobody else is told
            assert _mark(db, workspace, p) == before[p.user_id], p.email
        assert trash_rpc(stack, 'restore', owner, workspace, p_chat=private)['outcome'] == 'restored'


def test_every_chat_item_of_a_trashed_chat_answers_with_the_one_outcome(authored_chat):
    """S14 - CHAT-TRASH-LAND-FIX (check M3): a chat item opened by its own id (a saved Result and its share link, a
    job's receipt, the chat itself) answers the author and a member alike with the one outcome while its chat is in
    the trash, the same as an item that never existed: 404 `unavailable`, never words of its own (backend
    services/chat_outcome.py; the routes are found by backend/tests/test_chat_item_outcome.py). A job's receipt by its
    id (/usage/jobs/{job_id}/receipt) is no longer a door: core-dev removed that route with registry slice 2."""
    import uuid
    stack, owner, _, workspace, _ = authored_chat
    member = stack.sign_up()
    opened = stack.call('POST', '/brain/v2/chats', owner.token, workspace=workspace)
    assert opened.status_code == 201, opened.text
    chat = opened.json()['conversation_id']
    with psycopg.connect(stack.stack.dsn(), autocommit=True) as db:
        if not db.execute("select to_regprocedure('kalmex_private.chat_trash_access_ready()')").fetchone()[0]:
            pytest.skip('requires the next release (the readiness marker)')
        db.execute("insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, 'member')",
                   (workspace, member.user_id))
        db.execute('update public.kalmex_chat_directory set shared_at = now() where id = %s', (chat,))
        job, = db.execute("""
            insert into public.kalmex_jobs (id, user_id, kind, request, context, status)
            values (gen_random_uuid(), %s, 'test:chat', 'Outcome fixture',
                    jsonb_build_object('conversation_id', %s::text), 'completed') returning id
        """, (workspace, chat)).fetchone()
        result, = db.execute('select id from public.kalmex_chat_results where job_id = %s', (job,)).fetchone()
        db.execute('update public.kalmex_chat_results set shared_at = now(), shared_by = %s where id = %s',
                   (owner.user_id, result))
        doors = [f'/history/results/{result}', f'/history/threads/{chat}']
        for person in (owner, member):
            for path in doors:
                got = stack.call('GET', path, person.token, workspace=workspace)
                assert got.status_code == 200, (path, got.status_code, got.text[:200])
        db.execute("insert into public.kalmex_chat_trash (user_id, chat_id, author_id, trashed_by) values (%s, %s, %s, %s)",
                   (workspace, chat, owner.user_id, owner.user_id))
        try:
            missing = [f'/history/results/{uuid.uuid4()}']
            for person in (owner, member):
                for path in doors + missing:
                    got = stack.call('GET', path, person.token, workspace=workspace)
                    assert got.status_code == 404 and got.json()['detail'] == 'unavailable', (
                        person.email, path, got.status_code, got.text[:200])
        finally:
            db.execute('delete from public.kalmex_chat_trash where user_id = %s and chat_id = %s', (workspace, chat))
        for person in (owner, member):
            assert stack.call('GET', doors[0], person.token, workspace=workspace).status_code == 200
