"""Checks of the model-only read through the same database and grants as the app."""
import json
import uuid

import psycopg
import pytest

from db.tests.test_request_record import as_person, begin, call, db, new_chat, team  # noqa: F401


def forget(conn, person, ws, fact) -> dict:
    """One fact forgotten everywhere, in the two steps the program takes."""
    with as_person(conn, person, ws):
        return call(conn, 'kalmex_fact_forget_finish', ws, call(conn, 'kalmex_fact_forget_begin', ws, fact))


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
                return call(conn, 'kalmex_chat_rows_for_model', ws, chat, 40, None, None)['rows']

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
                call(conn, 'kalmex_chat_rows_for_model', ws, chat, 40, None, None)


SECRET = 'violetcinderseat'


def test_a_late_answer_to_a_hidden_request_remains_available_only_to_the_screen(team):
    from db.tests.test_chat_lock_order_db import remember_from
    from db.tests.test_registry_results_chats_rights import client_of
    from services.brain.record import DbRecord

    stack, ws, owner = (team[k] for k in ('s', 'ws', 'owner'))
    chat = new_chat(stack, owner, ws)
    with db(stack) as conn:
        source, _ = begin(conn, owner, ws, chat, f'Use https://example.org/{SECRET} as the fallback for {SECRET}')
        with as_person(conn, owner, ws):
            call(conn, 'kalmex_request_answer', ws, source, {'kind': 'answer', 'text': f'The saved answer is {SECRET}.'})
        fact, _ = remember_from(conn, team, source)
        current, _ = begin(conn, owner, ws, chat, 'What was the fallback?')
        record = DbRecord(client_of(team, owner), ws, chat)
        assert current in [row['id'] for row in record.chat_rows()]
        assert forget(conn, owner, ws, fact)['forgotten'] == 1
        with as_person(conn, owner, ws):
            call(conn, 'kalmex_request_answer', ws, current, {'kind': 'answer', 'text': f'The late answer is {SECRET}.'})
    assert current not in [row['id'] for row in record.chat_rows()]
    assert SECRET in record.answer_of(current)['text']
