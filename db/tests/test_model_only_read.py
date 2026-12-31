"""Checks of the model-only read through the same database and grants as the app."""
import json
import uuid

import psycopg
import pytest

from db.tests import earlier_work
from db.tests.test_request_record import as_person, begin, call, db, new_chat, team  # noqa: F401


def forget(conn, person, ws, fact) -> dict:
    """One fact forgotten everywhere, in the two steps the program takes."""
    with as_person(conn, person, ws):
        return call(conn, 'kalmex_fact_forget_finish', ws, call(conn, 'kalmex_fact_forget_begin', ws, fact))


def work_hidden(conn, wid, facts=(), legacy=False) -> bool:
    """May this work go on, or did it use something that was forgotten?"""
    return conn.execute("select kalmex_private.work_model_hidden(w, '{}', '{}', %s::uuid[], %s) "
                        'from public.kalmex_work_items w where w.id = %s', (list(facts), legacy, wid)).fetchone()[0]


def sweep_after_the_yes(conn, wid) -> tuple:
    """The sweep reaches work that waited for a person's yes to one action, now decided: what the work became, and why."""
    with conn.transaction():
        conn.execute('set local session_replication_role = replica')
        conn.execute("update public.kalmex_work_items set state = 'waiting_approval', waiting_for = 'action' where id = %s", (wid,))
        conn.execute("update public.kalmex_chat_approvals a set status = 'expired' from public.kalmex_work_items w "
                     "where w.id = %s and a.conversation_id = w.conversation_id and a.status = 'pending'", (wid,))
    call(conn, 'kalmex_work_sweep_v2', True, True)
    return conn.execute('select state, reason_code from public.kalmex_work_items where id = %s', (wid,)).fetchone()


def test_model_history_leaves_out_only_committed_forgets(team):
    stack, ws, owner = team['s'], team['ws'], team['owner']
    chat = new_chat(stack, owner, ws)
    with db(stack) as conn:
        first, _ = begin(conn, owner, ws, chat, 'First visible turn')
        hidden, _ = begin(conn, owner, ws, chat, 'Hidden request probe')
        last, _ = begin(conn, owner, ws, chat, 'Last visible turn')
        with as_person(conn, owner, ws):
            call(conn, 'kalmex_request_answer', ws, hidden, {'kind': 'answer', 'text': 'Hidden answer probe'})
        forget = uuid.uuid4()
        conn.execute(
            "insert into kalmex_private.forgets (id,user_id,person_id,roots,facts,first_stated_at) "
            "values (%s,%s,%s,'{}','{}',now())", (forget, ws, owner.user_id))
        conn.execute(
            "insert into kalmex_private.model_hidden (forget_id,user_id,conversation_id,reader_id,reader,rule) "
            "values (%s,%s,%s,%s,'request','R1')", (forget, ws, chat, hidden))

        def history():
            with as_person(conn, owner, ws):
                return call(conn, 'kalmex_chat_rows_for_model', ws, chat, 40)

        for state in ('begun', 'scanned', 'expired'):
            conn.execute("update kalmex_private.forgets set state=%s where id=%s", (state, forget))
            assert [row['id'] for row in history()] == [first, hidden, last]
        conn.execute("update kalmex_private.forgets set state='done' where id=%s", (forget,))
        rows = history()
        assert [(row['id'], row['hidden_before']) for row in rows] == [(first, 0), (last, 1)]
        assert 'Hidden' not in json.dumps(rows)
        assert conn.execute('select message from public.kalmex_requests where id=%s', (hidden,)).fetchone()[0] ==             'Hidden request probe'
        assert conn.execute('select text from public.kalmex_request_answers where request_id=%s', (hidden,)).fetchone()[0] ==             'Hidden answer probe'


def test_model_history_refuses_private_and_cross_workspace_chats(team):
    ws, chat = team['ws'], team['owner_chat']
    with db(team['s']) as conn:
        for person, workspace in ((team['member'], ws), (team['other'], team['other_ws'])):
            with pytest.raises(psycopg.errors.InsufficientPrivilege), as_person(conn, person, workspace):
                call(conn, 'kalmex_chat_rows_for_model', ws, chat, 40)

def test_admin_forget_stops_private_work_with_the_source_in_its_checkpoint(team):
    from db.tests.test_chat_lock_order_db import remember_from
    from db.tests.test_request_record import delegate

    stack, ws, owner, admin = (team[k] for k in ('s', 'ws', 'owner', 'admin'))
    chat = new_chat(stack, owner, ws)
    with db(stack) as conn:
        source, _ = begin(conn, owner, ws, chat, 'The delivery code is willow')
        with as_person(conn, owner, ws):
            call(conn, 'kalmex_request_answer', ws, source, {'kind': 'answer', 'text': 'Noted.'})
        fact, _ = remember_from(conn, team, source)
        rid, _ = begin(conn, owner, ws, chat, 'Please do the related work')
        work = delegate(conn, owner, ws, rid, 'Check delivery', kind='quick', executor='inline')['work_item_id']
        token = earlier_work.hold(conn, ws, 'work', work, 'starter')
        capsule = {'resume_version': 1, 'ciphertext': 'fixture', 'model_sources': {'request': [source], 'fact': [fact]}}
        call(conn, 'kalmex_work_update', ws, work, token, {'checkpoint': capsule, 'heartbeat': True})
        assert not work_hidden(conn, work)
        assert forget(conn, admin, ws, fact)['forgotten'] == 1

        assert not conn.execute("select kalmex_private.model_is_hidden(%s,'request',%s)", (ws, rid)).fetchone()[0]
        assert work_hidden(conn, work)
        assert sweep_after_the_yes(conn, work) == ('stopped', 'forgotten')

SECRET = 'violetcinderseat'


@pytest.fixture
def model_scene(team, monkeypatch):
    from db.tests.test_registry_results_chats_rights import client_of
    from db.tests.test_chat_lock_order_db import remember_from
    from db.tests.test_request_record import delegate
    from services import supabase_client
    from services.agent import memory
    from services.stated_facts import provider

    stack, ws, owner = (team[k] for k in ('s', 'ws', 'owner'))
    chat, fresh = new_chat(stack, owner, ws), new_chat(stack, owner, ws)
    client = client_of(team, owner)
    monkeypatch.setattr(supabase_client, 'get_supabase', lambda: client)
    monkeypatch.setattr(memory, '_provider', provider.StatedFactsMemory())
    monkeypatch.setattr(provider, 'mode', lambda _: 'automatic')
    with db(stack) as conn:
        source, _ = begin(conn, owner, ws, chat, f'Use https://example.org/{SECRET} as the fallback for {SECRET}')
        with as_person(conn, owner, ws):
            call(conn, 'kalmex_request_answer', ws, source, {
                'kind': 'answer', 'text': f'The saved answer is {SECRET}.',
                'form': {'value': SECRET}, 'notes': [{provider.CONFIRM_KEY: [{'replaces': SECRET, 'value': SECRET}]}],
            })
        conn.execute('update public.kalmex_chat_directory set summary=%s where id=%s',
                     (f'Stored chat summary with {SECRET}', chat))
        fid, _ = remember_from(conn, team, source)
        repeated, _ = begin(conn, owner, ws, chat, f'The follow-up asks about {SECRET}')
        with as_person(conn, owner, ws):
            conn.execute('select public.kalmex_fact_trail(%s,%s,%s::uuid[])', (ws, repeated, [fid]))
            call(conn, 'kalmex_request_answer', ws, repeated, {
                'kind': 'answer', 'text': f'The reply confirms {SECRET}.',
                'form': {'value': SECRET}, 'notes': [{provider.CONFIRM_KEY: [{'replaces': SECRET, 'value': SECRET}]}],
            })
        work_req, _ = begin(conn, owner, ws, chat, f'Work on https://example.org/{SECRET}')
        with as_person(conn, owner, ws):
            conn.execute('select public.kalmex_fact_trail(%s,%s,%s::uuid[])', (ws, work_req, [fid]))
        wid = delegate(conn, owner, ws, work_req, f'Check {SECRET}', kind='quick', executor='inline')['work_item_id']
        current, begun = begin(conn, owner, ws, chat, 'What was the fallback?')
        result_id = uuid.uuid4()
        job_id = uuid.uuid4()
        conn.execute("insert into public.kalmex_jobs(id,user_id,kind,request,status) "
                     "values (%s,%s,'agent_task','fixture','completed')", (job_id, ws))
        conn.execute("insert into public.kalmex_chat_results(id,user_id,conversation_id,job_id,author_id,kind,title,answer) "
                     "values (%s,%s,%s,%s,%s,'report',%s,%s)",
                     (result_id, ws, chat, job_id, owner.user_id, SECRET, f'The report says {SECRET}.'))
        conn.execute("insert into public.kalmex_result_requests(result_id,user_id,conversation_id,request_id,request_seq) "
                     "select %s,user_id,conversation_id,id,seq from public.kalmex_requests where id=%s", (result_id, source))
        yield conn, client, ws, owner, chat, fresh, source, current, begun, fid, wid


def test_hidden_work_cannot_start_or_approve_through_the_database(team, request):
    # decide before the scene is built: a skipped test must not leave its fact behind for the next one
    with db(team['s']) as probe:
        if not probe.execute("select to_regprocedure('kalmex_private.refuse_forgotten_work_start()')").fetchone()[0]:
            pytest.skip('work state gates are in the review migration')
    conn, _, ws, owner, chat, _, _, _, _, fact, wid = request.getfixturevalue('model_scene')
    token = earlier_work.hold(conn, ws, 'work', wid, 'starter')
    approval = uuid.uuid4()
    conn.execute(
        "insert into public.kalmex_chat_approvals(id,user_id,conversation_id,author_id,kind,title,summary,payload,"
        "expires_at) values (%s,%s,%s,%s,'work.act','Fixture','',%s::jsonb,now()+interval '1 minute')",
        (approval, ws, chat, owner.user_id, json.dumps({'work_item_id': wid})))
    assert forget(conn, owner, ws, fact)['forgotten'] == 1
    with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState) as start:
        call(conn, 'kalmex_work_update', ws, wid, token, {'state': 'running'})
    assert start.value.diag.message_hint == 'forgotten'
    with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState), as_person(conn, owner, ws):
        call(conn, 'kalmex_chat_approval_decide', ws, chat, approval, True, None)
    assert conn.execute('select status from public.kalmex_chat_approvals where id=%s', (approval,)).fetchone()[0] == 'pending'
    assert work_hidden(conn, wid)
    assert sweep_after_the_yes(conn, wid) == ('stopped', 'forgotten')


def test_a_late_answer_to_a_hidden_request_remains_available_only_to_the_screen(model_scene):
    from services.brain.record import DbRecord

    conn, client, ws, owner, chat, _, _, current, _, fact, _ = model_scene
    assert forget(conn, owner, ws, fact)['forgotten'] == 1
    with as_person(conn, owner, ws):
        call(conn, 'kalmex_request_answer', ws, current, {'kind': 'answer', 'text': f'The late answer is {SECRET}.'})
    record = DbRecord(client, ws, chat)
    assert current not in [row['id'] for row in record.chat_rows()]
    assert SECRET in record.answer_of(current)['text']

@pytest.mark.parametrize('state', ['begun', 'scanned', 'done', 'expired'])
def test_work_uses_provenance_and_only_live_forget_states(team, state):
    from db.tests.test_request_record import delegate

    stack, ws, owner = (team[k] for k in ('s', 'ws', 'owner'))
    chat = new_chat(stack, owner, ws)
    with db(stack) as conn:
        jobs = []
        for name in ('related', 'unrelated', 'legacy'):
            rid, _ = begin(conn, owner, ws, chat, f'Check the {name} policy')
            wid = delegate(conn, owner, ws, rid, name, kind='quick', executor='inline')['work_item_id']
            jobs.append(wid)
        fact = uuid.uuid4()
        conn.execute("insert into kalmex_private.forgets (user_id,person_id,roots,facts,first_stated_at,state) "
                     "values (%s,%s,%s::uuid[],%s::uuid[],now(),%s)", (ws, owner.user_id, [fact], [fact], state))
        for name, wid in zip(('related', 'unrelated', 'legacy'), jobs):
            hidden = work_hidden(conn, wid, [fact] if name == 'related' else [], name == 'legacy')
            assert hidden is (state != 'expired' and name != 'unrelated'), name
