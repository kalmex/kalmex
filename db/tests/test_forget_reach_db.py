"""A forget reaches research records, a finished work, steering notes, a dead forget, in the
database itself."""
import json
import uuid

import psycopg
import pytest

from db.tests.test_request_record import as_person, begin, call, db, delegate, lease_of, new_chat, team  # noqa: F401
from db.tests.test_forget_work_rights_db import facts_row, finished


def _keep(conn, ws, chat, rid, answer):
    from db.tests.test_chat_lock_order_db import as_server
    with as_server(conn, ws):
        return call(conn, 'kalmex_research_keep', ws, chat, rid, 'harbour tenders', {'searched': True}, answer)


def _note(conn, wid, person, text, request=None):
    """A person's note on running work, as an earlier version kept it: with the request it came in, or without one."""
    conn.execute('update public.kalmex_work_items set steering = steering || jsonb_build_array(jsonb_strip_nulls('
                 "jsonb_build_object('at', now(), 'by', %s::uuid, 'text', %s::text, 'request_id', %s::uuid))) where id = %s",
                 (person.user_id, text, request, wid))


def _research(conn, ws, owner):
    with as_person(conn, owner, ws):
        return [r[0] for r in conn.execute(
            'select answer from public.kalmex_chat_research_for_model(%s)', (ws,)).fetchall()]


def test_research_of_a_hidden_request_is_left_out_and_old_records_wait_for_a_clean_chat(team):
    s, ws, owner = (team[k] for k in ('s', 'ws', 'owner'))
    with db(s) as c:
        chat, clean = new_chat(s, owner, ws), new_chat(s, owner, ws)
        r1, _ = begin(c, owner, ws, chat, 'First')
        r2, _ = begin(c, owner, ws, chat, 'Second')
        r3, _ = begin(c, owner, ws, clean, 'Clean')
        _keep(c, ws, chat, r1, 'ANSWER-ONE')
        _keep(c, ws, chat, r2, 'ANSWER-TWO')
        _keep(c, ws, clean, r3, 'ANSWER-CLEAN')
        # an old record (no request id), as the release before this one writes it
        c.execute("insert into public.kalmex_research_records(user_id,conversation_id,author_id,query,result,answer) "
                  "values (%s,%s,%s,'q','{}'::jsonb,'OLD-HIDDEN-CHAT')", (ws, chat, owner.user_id))
        c.execute("insert into public.kalmex_research_records(user_id,conversation_id,author_id,query,result,answer) "
                  "values (%s,%s,%s,'q','{}'::jsonb,'OLD-CLEAN-CHAT')", (ws, clean, owner.user_id))
        before = _research(c, ws, owner)
        assert {'ANSWER-ONE', 'ANSWER-TWO', 'ANSWER-CLEAN', 'OLD-HIDDEN-CHAT', 'OLD-CLEAN-CHAT'} <= set(before)
        facts_row(c, ws, owner.user_id, [uuid.uuid4()], 'done', [r1], chat)
        after = _research(c, ws, owner)
        assert 'ANSWER-ONE' not in after and 'OLD-HIDDEN-CHAT' not in after
        assert {'ANSWER-TWO', 'ANSWER-CLEAN', 'OLD-CLEAN-CHAT'} <= set(after)
        # a hidden request gets no new record
        assert _keep(c, ws, chat, r1, 'ANSWER-LATE') == {'id': None}


def test_research_keep_is_the_servers_and_names_a_request_of_the_chat(team):
    s, ws, owner, other = (team[k] for k in ('s', 'ws', 'owner', 'other'))
    with db(s) as c:
        chat, elsewhere = new_chat(s, owner, ws), new_chat(s, owner, ws)
        rid, _ = begin(c, owner, ws, chat, 'Mine')
        with as_person(c, owner, ws), pytest.raises(psycopg.Error):
            call(c, 'kalmex_research_keep', ws, chat, rid, 'q', {}, 'a')
        from db.tests.test_chat_lock_order_db import as_server
        with as_server(c, ws), pytest.raises(psycopg.Error):
            call(c, 'kalmex_research_keep', ws, elsewhere, rid, 'q', {}, 'a')


def test_a_finished_work_reads_on_after_an_unrelated_forget_and_goes_with_its_own_request(team):
    s, ws, owner, member = (team[k] for k in ('s', 'ws', 'owner', 'member'))
    with db(s) as c:
        chat = new_chat(s, owner, ws)
        rid, wid = finished(c, ws, owner, chat, 'Two harbours are open.', {'request': [], 'fact': [str(uuid.uuid4())]})
        facts_row(c, ws, member.user_id, [uuid.uuid4()])          # an unrelated forget by another person
        hidden = lambda: c.execute('select kalmex_private.work_model_hidden(w) from public.kalmex_work_items w '
                                   'where id=%s', (wid,)).fetchone()[0]
        assert hidden() is False
        facts_row(c, ws, owner.user_id, [uuid.uuid4()], 'done', [rid], chat)    # its own request is hidden by a rule
        assert hidden() is True


def test_rule_r5_alone_does_not_stop_a_work_but_a_rule_that_read_its_words_does(team):
    s, ws, owner = (team[k] for k in ('s', 'ws', 'owner'))
    with db(s) as c:
        chat = new_chat(s, owner, ws)
        rid, _ = begin(c, owner, ws, chat, 'Open one')
        wid = delegate(c, owner, ws, rid, 'Open', kind='quick', executor='inline')['work_item_id']
        fid = facts_row(c, ws, owner.user_id, [uuid.uuid4()], 'done', [rid], chat)
        hid = lambda: c.execute('select kalmex_private.work_model_hidden(w) from public.kalmex_work_items w '
                                'where id=%s', (wid,)).fetchone()[0]
        c.execute("update kalmex_private.model_hidden set rule='R5' where forget_id=%s", (fid,))
        assert hid() is False
        c.execute("update kalmex_private.model_hidden set rule='R1' where forget_id=%s", (fid,))
        assert hid() is True


def test_a_steering_note_is_judged_by_its_own_request(team):
    s, ws, owner = (team[k] for k in ('s', 'ws', 'owner'))
    with db(s) as c:
        chat = new_chat(s, owner, ws)
        rid, _ = begin(c, owner, ws, chat, 'Open one')
        wid = delegate(c, owner, ws, rid, 'Open', kind='quick', executor='inline')['work_item_id']
        said, _ = begin(c, owner, ws, chat, 'Use the word zircon')
        other, _ = begin(c, owner, ws, chat, 'Something else')
        _note(c, wid, owner, 'Use zircon.', said)
        note = c.execute('select steering from public.kalmex_work_items where id=%s', (wid,)).fetchone()[0][-1]
        assert note['request_id'] == said
        hid = lambda: c.execute('select kalmex_private.work_model_hidden(w) from public.kalmex_work_items w '
                                'where id=%s', (wid,)).fetchone()[0]
        facts_row(c, ws, owner.user_id, [uuid.uuid4()], 'done', [other], chat)   # an unrelated request is hidden
        assert hid() is False
        facts_row(c, ws, owner.user_id, [uuid.uuid4()], 'done', [said], chat)    # the note's request is hidden
        assert hid() is True


def test_a_note_with_no_request_stops_the_work_for_any_forget_after_it_not_before(team):
    s, ws, owner = (team[k] for k in ('s', 'ws', 'owner'))
    with db(s) as c:
        chat = new_chat(s, owner, ws)
        rid, _ = begin(c, owner, ws, chat, 'Open one')
        wid = delegate(c, owner, ws, rid, 'Open', kind='quick', executor='inline')['work_item_id']
        facts_row(c, ws, owner.user_id, [uuid.uuid4()])           # before the note
        _note(c, wid, owner, 'A note from the Work page.')
        hid = lambda: c.execute('select kalmex_private.work_model_hidden(w) from public.kalmex_work_items w '
                                'where id=%s', (wid,)).fetchone()[0]
        assert hid() is False
        c.execute("insert into kalmex_private.forgets (user_id,person_id,roots,facts,first_stated_at,state) "
                  "values (%s,%s,'{}','{}',now(),'done')", (ws, owner.user_id))
        assert hid() is True


def test_a_forget_that_died_stops_holding_work_after_ten_minutes(team):
    s, ws, owner = (team[k] for k in ('s', 'ws', 'owner'))
    with db(s) as c:
        chat = new_chat(s, owner, ws)
        rid, _ = begin(c, owner, ws, chat, 'Open one')
        wid = delegate(c, owner, ws, rid, 'Open', kind='quick', executor='inline')['work_item_id']
        fact = uuid.uuid4()
        sources = {'request': [], 'fact': [str(fact)]}
        lease = lease_of(c, ws, wid)
        call(c, 'kalmex_work_update', ws, wid, lease, {
            'checkpoint': {'resume_version': 1, 'ciphertext': 'x', 'model_sources': sources}, 'heartbeat': True})
        g = facts_row(c, ws, owner.user_id, [fact], 'begun')
        hid = lambda: c.execute('select kalmex_private.work_model_hidden(w) from public.kalmex_work_items w '
                                'where id=%s', (wid,)).fetchone()[0]
        assert hid() is True
        c.execute("update kalmex_private.forgets set begun_at = now() - interval '3 hours' where id=%s", (g,))
        assert hid() is False
