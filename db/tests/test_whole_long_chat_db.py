"""Database checks for the guarded long-chat history reader."""
import statistics
import time
import uuid

import psycopg
import pytest
from postgrest import SyncPostgrestClient


from db.tests.test_request_record import as_person, begin, call, db, new_chat, team  # noqa: F401


def read_page(conn, workspace, chat, after, limit=201):
    return call(conn, "kalmex_chat_rows_for_model", workspace, chat, limit, after, None)


def test_long_chat_pages_use_the_same_chat_access_as_the_original_reader(team):
    with db(team["s"]) as conn:
        for person, workspace in ((team["member"], team["ws"]), (team["other"], team["other_ws"])):
            with pytest.raises(psycopg.errors.InsufficientPrivilege), as_person(conn, person, workspace):
                read_page(conn, workspace, team["owner_chat"], 0)


def test_400_requests_read_in_order_from_database(team):
    stack, workspace, owner = team["s"], team["ws"], team["owner"]
    chat = new_chat(stack, owner, workspace)
    with db(stack) as conn:
        first, _ = begin(conn, owner, workspace, chat, "opening")
        conn.execute("""
            with source as (
                select gen_random_uuid() id, user_id, conversation_id, author_id, seq + n seq, 'exchange ' || n message
                from public.kalmex_requests cross join generate_series(1, 399) n where id = %s
            ), turns as (
                insert into public.kalmex_chat_turns (id, user_id, conversation_id, author_id, message, status)
                select id, user_id, conversation_id, author_id, message, 'done' from source returning id
            )
            insert into public.kalmex_requests
                (id, user_id, conversation_id, author_id, seq, message, origin)
            select s.id, user_id, conversation_id, author_id, seq, message, 'person'
            from source s join turns t using (id)
        """, (first,))
        timings = []
        with as_person(conn, owner, workspace):
            for _ in range(11):
                started = time.perf_counter()
                first_page = read_page(conn, workspace, chat, 0)
                second_page = read_page(conn, workspace, chat, first_page["next_after"])
                timings.append((time.perf_counter() - started) * 1000)
                rows = first_page["rows"] + second_page["rows"]
                assert len(rows) == 400
                assert rows[0]["id"] == first and rows[0]["message"] == "opening"
                assert rows[-1]["message"] == "exchange 399"
                assert second_page["next_after"] is None
        median = statistics.median(timings)
        print(f"400 requests from PostgreSQL, median {median:.2f} ms, n={len(timings)}")
        assert median <= 150

    from services.brain.record import DbRecord

    with SyncPostgrestClient(stack.stack.url + "/rest/v1", headers={
        "Authorization": f"Bearer {owner.token}", "apikey": stack.stack.anon_key, "X-Kalmex-Workspace": workspace,
    }) as client:
        record = DbRecord(client, workspace, chat)
        timings = []
        for _ in range(11):
            started = time.perf_counter()
            rows = record.chat_rows()
            timings.append((time.perf_counter() - started) * 1000)
            assert len(rows) == 400 and rows[0]["message"] == "opening"
        median = statistics.median(timings)
        print(f"400 requests through DbRecord and PostgREST, median {median:.2f} ms, n={len(timings)}")
        assert median <= 150

def summary_op(conn, workspace, chat, op, ticket, **data):
    return call(conn, "kalmex_chat_summary_write", workspace, chat, op, str(ticket), data)




def test_summary_claim_is_exclusive_and_forget_invalidates_in_flight_save(team):
    stack, workspace, owner = team["s"], team["ws"], team["owner"]
    chat = new_chat(stack, owner, workspace)
    with db(stack) as conn:
        first, _ = begin(conn, owner, workspace, chat, "The wedding cake is 450")
        with as_person(conn, owner, workspace):
            call(conn, "kalmex_request_answer", workspace, first, {"kind": "answer", "text": "Saved"})
            one, two = uuid.uuid4(), uuid.uuid4()
            assert summary_op(conn, workspace, chat, "claim", one, upto=1, tokens=32000, growth=4000)
            assert not summary_op(conn, workspace, chat, "claim", two, upto=1, tokens=32000, growth=4000)
            assert summary_op(conn, workspace, chat, "attempt", one)
        forget = uuid.uuid4()
        conn.execute("""
            insert into kalmex_private.forgets (id, user_id, person_id, roots, facts, first_stated_at)
            values (%s, %s, %s, '{}', '{}', now())
        """, (forget, workspace, owner.user_id))
        conn.execute("""
            insert into kalmex_private.model_hidden (forget_id, user_id, conversation_id, reader_id, reader, rule)
            values (%s, %s, %s, %s, 'request', 'R1')
        """, (forget, workspace, chat, first))
        conn.execute("update kalmex_private.forgets set state='done' where id=%s", (forget,))
        with as_person(conn, owner, workspace):
            assert not summary_op(conn, workspace, chat, "save", one, notes="Cake discussed",
                                  figures=[{"seq": 1, "quote": "The wedding cake is 450"}], model="test")
            context = call(conn, "kalmex_chat_context", workspace, chat)
            assert context.get("summary") is None and context["summarizing"] is False
            assert not summary_op(conn, workspace, chat, "attempt", one)


def finished_exchange(conn, team, chat, message):
    rid, begun = begin(conn, team["owner"], team["ws"], chat, message)
    with as_person(conn, team["owner"], team["ws"]):
        call(conn, "kalmex_request_answer", team["ws"], rid, {"kind": "answer", "text": "Saved"})
    return rid, begun["seq"]


def test_saved_summary_is_shared_read_only_and_hidden_atomically_on_forget(team):
    stack, workspace, owner, member = (team[k] for k in ("s", "ws", "owner", "member"))
    chat = new_chat(stack, owner, workspace)
    with db(stack) as conn:
        rid, seq = finished_exchange(conn, team, chat, "The wedding cake is 450")
        with as_person(conn, owner, workspace):
            ticket = uuid.uuid4()
            assert summary_op(conn, workspace, chat, "claim", ticket, upto=seq, tokens=32000, growth=4000)
            assert summary_op(conn, workspace, chat, "attempt", ticket)
            assert not summary_op(conn, workspace, chat, "save", ticket, notes="Cake discussed",
                                  figures=[{"seq": seq, "quote": "The birthday cake is 450"}], model="test")
            assert summary_op(conn, workspace, chat, "save", ticket, notes="Cake discussed",
                              figures=[{"seq": seq, "quote": "The wedding cake is 450"}], model="test")
        with pytest.raises(psycopg.errors.InsufficientPrivilege), as_person(conn, member, workspace):
            call(conn, "kalmex_chat_context", workspace, chat)
        with as_person(conn, owner, workspace):
            call(conn, "kalmex_chat_share", workspace, chat, True)
        with as_person(conn, member, workspace):
            context = call(conn, "kalmex_chat_context", workspace, chat)
            assert context["summarized_upto_seq"] == seq and "450" in context["summary"]
            assert not summary_op(conn, workspace, chat, "claim", uuid.uuid4(), upto=100, tokens=32000, growth=4000)
        conn.execute(
            "insert into public.kalmex_feature_flags (key, enabled, everyone, description) "
            "values ('chat_trash', true, true, 'Local summary test') "
            "on conflict (key) do update set enabled=true, everyone=true"
        )
        with as_person(conn, owner, workspace):
            assert call(conn, "kalmex_chat_trash", workspace, chat)["outcome"] == "trashed"
        for viewer in (owner, member):
            with pytest.raises(psycopg.errors.InsufficientPrivilege), as_person(conn, viewer, workspace):
                call(conn, "kalmex_chat_context", workspace, chat)
        with as_person(conn, owner, workspace):
            assert call(conn, "kalmex_chat_restore", workspace, chat)["outcome"] == "restored"
        forget = uuid.uuid4()
        conn.execute("""
            insert into kalmex_private.forgets (id, user_id, person_id, roots, facts, first_stated_at)
            values (%s,%s,%s,'{}','{}',now())
        """, (forget, workspace, owner.user_id))
        conn.execute("""
            insert into kalmex_private.model_hidden (forget_id, user_id, conversation_id, reader_id, reader, rule)
            values (%s,%s,%s,%s,'request','R1')
        """, (forget, workspace, chat, rid))
        with conn.transaction():
            conn.execute("update kalmex_private.forgets set state='done' where id=%s", (forget,))
            with as_person(conn, member, workspace):
                context = call(conn, "kalmex_chat_context", workspace, chat)
                assert "summary" not in context and "figures" not in context
        assert conn.execute(
            "select summary_upto_seq, summary_figures from public.kalmex_chat_directory where id=%s", (chat,)
        ).fetchone() == (None, None)


def test_summary_crash_recovers_and_exhausted_attempts_wait_until_growth(team):
    stack, workspace, owner = (team[k] for k in ("s", "ws", "owner"))
    chat = new_chat(stack, owner, workspace)
    with db(stack) as conn:
        _, seq = finished_exchange(conn, team, chat, "Keep this note")
        first, second = uuid.uuid4(), uuid.uuid4()
        with as_person(conn, owner, workspace):
            assert summary_op(conn, workspace, chat, "claim", first, upto=seq, tokens=32000, growth=4000)
            assert summary_op(conn, workspace, chat, "attempt", first)
        conn.execute("update public.kalmex_chat_directory set summary_expires_at=now()-interval '1 sec' where id=%s",
                     (chat,))
        with as_person(conn, owner, workspace):
            assert summary_op(conn, workspace, chat, "claim", second, upto=seq, tokens=32000, growth=4000)
            assert not summary_op(conn, workspace, chat, "attempt", first)
            assert summary_op(conn, workspace, chat, "attempt", second)
            assert not summary_op(conn, workspace, chat, "attempt", second)
            assert summary_op(conn, workspace, chat, "fail", second)
            assert not summary_op(conn, workspace, chat, "claim", uuid.uuid4(), upto=seq, tokens=35999, growth=4000)
            assert summary_op(conn, workspace, chat, "claim", uuid.uuid4(), upto=seq, tokens=36000, growth=4000)


def test_member_removed_during_summary_cannot_finish_it(team):
    stack, workspace = team["s"], team["ws"]
    member = stack.sign_up()
    with db(stack) as conn:
        conn.execute("insert into public.workspace_members (workspace_id,user_id,role) values (%s,%s,'member')",
                     (workspace, member.user_id))
        chat = new_chat(stack, member, workspace)
        _, seq = finished_exchange(conn, {**team, "owner": member}, chat, "Author's private note")
        ticket = uuid.uuid4()
        with as_person(conn, member, workspace):
            assert summary_op(conn, workspace, chat, "claim", ticket, upto=seq, tokens=32000, growth=4000)
            assert summary_op(conn, workspace, chat, "attempt", ticket)
        conn.execute("delete from public.workspace_members where workspace_id=%s and user_id=%s",
                     (workspace, member.user_id))
        with pytest.raises(psycopg.errors.InsufficientPrivilege), as_person(conn, member, workspace):
            summary_op(conn, workspace, chat, "save", ticket, notes="Private note", figures=[], model="test")
        assert conn.execute("select summary_upto_seq from public.kalmex_chat_directory where id=%s", (chat,)).fetchone() == (None,)


def test_correcting_saved_fact_clears_summary_without_rewriting_origins(team):
    stack, workspace, owner = (team[k] for k in ("s", "ws", "owner"))
    chat = new_chat(stack, owner, workspace)
    with db(stack) as conn:
        rid, seq = finished_exchange(conn, team, chat, "Wedding cake is 450")
        ticket = uuid.uuid4()
        with as_person(conn, owner, workspace):
            fact = call(conn, "kalmex_fact_remember", workspace, rid, [
                {"scope": "business", "subject": "wedding.cake", "label": "Wedding cake",
                 "value": "450", "quote": "Wedding cake is 450"},
            ])[0]["id"]
            assert summary_op(conn, workspace, chat, "claim", ticket, upto=seq, tokens=32000, growth=4000)
            assert summary_op(conn, workspace, chat, "attempt", ticket)
            assert summary_op(conn, workspace, chat, "save", ticket, notes="Cake discussed",
                              figures=[{"seq": seq, "quote": "Wedding cake is 450"}], model="test")
            call(conn, "kalmex_fact_correct", workspace, fact, "475", None, None)
            context = call(conn, "kalmex_chat_context", workspace, chat)
            assert "summary" not in context and "figures" not in context
            assert not read_page(conn, workspace, chat, 0)["rows"], "Kalmex reads the correction, not the replaced words"
        assert conn.execute("select message from public.kalmex_requests where id = %s", (rid,)).fetchone()[0] == \
            "Wedding cake is 450", "the person's own message stands"
