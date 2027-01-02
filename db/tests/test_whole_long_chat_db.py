"""Database checks for the guarded long-chat history reader."""
import statistics
import time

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


def finished_exchange(conn, team, chat, message):
    rid, _ = begin(conn, team["owner"], team["ws"], chat, message)
    with as_person(conn, team["owner"], team["ws"]):
        call(conn, "kalmex_request_answer", team["ws"], rid, {"kind": "answer", "text": "Saved"})
    return rid


def test_how_full_a_chat_is_only_its_readers_are_told(team):
    stack, workspace, owner, member = (team[k] for k in ("s", "ws", "owner", "member"))
    chat = new_chat(stack, owner, workspace)
    context = lambda conn: call(conn, "kalmex_chat_context", workspace, chat)                    # noqa: E731
    full = {"used_tokens": 1200, "budget_tokens": 60000, "percent": 2}
    with db(stack) as conn:
        rid, _ = begin(conn, owner, workspace, chat, "The wedding cake is 450")
        with as_person(conn, owner, workspace):
            assert context(conn) == {}
            call(conn, "kalmex_request_answer", workspace, rid, {"kind": "answer", "text": "Saved", "routing": {"context": full}})
            assert context(conn) == full
        with pytest.raises(psycopg.errors.InsufficientPrivilege), as_person(conn, member, workspace):
            context(conn)
        with as_person(conn, owner, workspace):
            call(conn, "kalmex_chat_share", workspace, chat, True)
        with as_person(conn, member, workspace):
            assert context(conn) == full
        with as_person(conn, owner, workspace):
            assert call(conn, "kalmex_chat_trash", workspace, chat)["outcome"] == "trashed"
        for viewer in (owner, member):
            with pytest.raises(psycopg.errors.InsufficientPrivilege), as_person(conn, viewer, workspace):
                context(conn)


def test_a_corrected_fact_leaves_the_persons_own_message_as_it_was(team):
    stack, workspace, owner = (team[k] for k in ("s", "ws", "owner"))
    chat = new_chat(stack, owner, workspace)
    with db(stack) as conn:
        rid = finished_exchange(conn, team, chat, "Wedding cake is 450")
        with as_person(conn, owner, workspace):
            fact = call(conn, "kalmex_fact_remember", workspace, rid, [
                {"scope": "business", "subject": "wedding.cake", "label": "Wedding cake",
                 "value": "450", "quote": "Wedding cake is 450"},
            ])[0]["id"]
            call(conn, "kalmex_fact_correct", workspace, fact, "475", None, None)
            assert not read_page(conn, workspace, chat, 0)["rows"], "Kalmex reads the correction, not the replaced words"
        assert conn.execute("select message from public.kalmex_requests where id = %s", (rid,)).fetchone()[0] == \
            "Wedding cake is 450", "the person's own message stands"
