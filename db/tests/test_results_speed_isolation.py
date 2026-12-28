"""RESULTS-LIST-SPEED: request metadata follows chat visibility on both read paths."""
import json
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psycopg
import pytest

from db.tests.test_chat_history_isolation import world, rest, as_person  # noqa: F401


@pytest.fixture
def linked_result(world):
    w = world
    with psycopg.connect(w['s'].stack.dsn(), autocommit=True) as c:
        request_id, seq = c.execute(
            'select id, seq from public.kalmex_requests where conversation_id=%s order by seq limit 1',
            (w['ty1'],)).fetchone()
    link_output(w, w['result'], request_id)
    assert w['call'](w['people']['y'], 'POST', f"/history/results/{w['result']}/share",
                     json={'shared': True}).status_code == 200
    yield w, str(request_id), seq
    w['call'](w['people']['y'], 'POST', f"/history/threads/{w['ty1']}/share", json={'shared': False})
    w['call'](w['people']['y'], 'POST', f"/history/results/{w['result']}/share", json={'shared': False})


def read_result(w, who, surface, rid=None):
    person = w['people'][who]
    ws = w['wb'] if who == 'b' else w['wa']
    rid = rid or w['result']
    table = {
        'view': 'kalmex_result_list',
        'sql': 'kalmex_result_list',
        'base-rest': 'kalmex_chat_results',
        'base-sql': 'kalmex_chat_results',
        'link-rest': 'kalmex_result_requests',
        'link-sql': 'kalmex_result_requests',
    }.get(surface)
    if table:
        key = 'result_id' if table == 'kalmex_result_requests' else 'id'
        if surface.endswith('sql'):
            with psycopg.connect(w['s'].stack.dsn()) as c:
                as_person(c, person, ws)
                row = c.execute(f'select row_to_json(v) from public.{table} v where {key}=%s', (rid,)).fetchone()
                return row[0] if row else None
        response = rest(w['s'], 'GET', f'{table}?select=*&{key}=eq.{rid}', person.token, ws)
        assert response.status_code == 200, response.text
        return response.json()[0] if response.json() else None
    path = f'/history/results/{rid}' if surface == 'reopen' else '/history/results'
    response = w['call'](person, 'GET', path, ws)
    if surface == 'reopen' and response.status_code == 404:
        return None
    assert response.status_code == 200, response.text
    return response.json() if surface == 'reopen' else next(
        (r for r in response.json()['results'] if r['id'] == rid), None)


RESULT_SURFACES = ['reopen', 'list', 'view', 'sql']
BASE_SURFACES = ['base-rest', 'base-sql']
LINK_SURFACES = ['link-rest', 'link-sql']


def assert_no_request_keys(row):
    for field in ('details', 'inputs'):
        assert not {'request_id', 'request_seq'}.intersection(row.get(field) or {})


@pytest.mark.parametrize('surface', RESULT_SURFACES + LINK_SURFACES)
def test_shared_result_request_is_private(linked_result, surface):
    w, request_id, seq = linked_result
    own = read_result(w, 'y', surface)
    assert own is not None
    assert_no_request_keys(own)
    assert (own['request_id'], own['request_seq']) == (request_id, seq)
    shared = read_result(w, 'x', surface)
    if surface in LINK_SURFACES:
        assert shared is None
    else:
        assert shared is not None
        assert shared.get('request_id') is None and shared.get('request_seq') is None
        assert_no_request_keys(shared)
        assert request_id not in json.dumps(shared)
    assert read_result(w, 'b', surface) is None

    assert w['call'](w['people']['y'], 'POST', f"/history/threads/{w['ty1']}/share",
                     json={'shared': True}).status_code == 200
    row = read_result(w, 'x', surface)
    assert row is not None
    assert_no_request_keys(row)
    assert (row['request_id'], row['request_seq']) == (request_id, seq)
    assert w['call'](w['people']['y'], 'POST', f"/history/threads/{w['ty1']}/share",
                     json={'shared': False}).status_code == 200
    assert read_result(w, 'x', surface) == shared


@pytest.mark.parametrize('surface', BASE_SURFACES)
def test_writer_preserves_legacy_result_details(linked_result, surface):
    w, request_id, seq = linked_result
    for person in ('y', 'x'):
        row = read_result(w, person, surface)
        assert (row['details']['request_id'], row['details']['request_seq']) == (request_id, seq)
    assert read_result(w, 'b', surface) is None


def test_view_masks_keys_left_by_old_writer(linked_result):
    w, _, _ = linked_result
    for person in ('y', 'x'):
        for surface in ('view', 'sql', 'reopen'):
            assert_no_request_keys(read_result(w, person, surface))


@pytest.fixture
def unlinked_result(world):
    rid = str(uuid.uuid4())
    dsn = world['s'].stack.dsn()
    with psycopg.connect(dsn, autocommit=True) as c:
        c.execute('set session_replication_role=replica')
        c.execute("""
            insert into public.kalmex_chat_results
                (id, job_id, user_id, conversation_id, author_id, title, kind)
            select %s, gen_random_uuid(), user_id, conversation_id, author_id, 'Unlinked result', kind
            from public.kalmex_chat_results where id=%s
        """, (rid, world['result']))
    try:
        yield rid
    finally:
        with psycopg.connect(dsn) as c:
            c.execute('set local session_replication_role=replica')
            c.execute('delete from public.kalmex_request_outputs where result_id=%s', (rid,))
            c.execute('delete from public.kalmex_result_requests where result_id=%s', (rid,))
            c.execute('delete from public.kalmex_chat_results where id=%s', (rid,))


@pytest.mark.parametrize('surface', RESULT_SURFACES)
def test_result_without_output_has_null_request(world, unlinked_result, surface):
    row = read_result(world, 'y', surface, unlinked_result)
    assert row['request_id'] is None and row['request_seq'] is None


FILL = 'supabase/migrations/20261123120000_result_requests.sql'       # a change from before the start file: it is not published
HAS_FILL = (Path(__file__).resolve().parents[2] / FILL).is_file()


def fill_sql():
    return (Path(__file__).resolve().parents[2] / FILL).read_text(encoding='utf-8').split(
        'do $fill_result_requests$', 1)[1].split('$fill_result_requests$;', 1)[0]


def run_fill(conn):
    conn.execute(f'do $fill_result_requests${fill_sql()}$fill_result_requests$;')


def link_output(w, result_id, request_id):
    linked = rest(w['s'], 'POST', 'rpc/kalmex_request_output_add', w['people']['y'].token, w['wa'], json={
        'p_user': w['wa'], 'p_request': str(request_id),
        'p_output': {'kind': 'document', 'title': 'Result link', 'result_id': result_id},
    })
    assert linked.status_code == 200, linked.text


@pytest.fixture(scope='module')
def extra_requests(world):
    w = world

    def begin(cid):
        response = rest(w['s'], 'POST', 'rpc/kalmex_request_begin', w['people']['y'].token, w['wa'], json={
            'p_user': w['wa'], 'p_conversation': cid, 'p_request': str(uuid.uuid4()),
            'p_message': 'A result link test request', 'p_origin': 'person', 'p_origin_ref': None,
        })
        assert response.status_code == 200, response.text
        return response.json()

    # the world's chat already holds the requests of its own journey (each sent message is one): the next two follow it
    with psycopg.connect(w['s'].stack.dsn(), autocommit=True) as c:
        last = c.execute('select max(seq) from public.kalmex_requests where conversation_id=%s', (w['ty1'],)).fetchone()[0]
    assert last >= 3, 'the tests below read the requests at sequence 1 and 3 of this chat'
    assert begin(w['ty1'])['seq'] == last + 1
    assert begin(w['ty1'])['seq'] == last + 2
    return begin(w['ty2'])['request_id']


@pytest.mark.parametrize('reverse', [False, True])
def test_result_request_keeps_lowest_sequence(world, unlinked_result, extra_requests, reverse):
    dsn = world['s'].stack.dsn()
    with psycopg.connect(dsn, autocommit=True) as c:
        requests = c.execute(
            'select id, seq from public.kalmex_requests where conversation_id=%s and seq in (1,3) order by seq',
            (world['ty1'],),
        ).fetchall()
        assert len(requests) == 2
        request_id, seq = requests[0]
        for candidate, _ in reversed(requests) if reverse else requests:
            link_output(world, unlinked_result, candidate)
        query = 'select request_id, request_seq from public.kalmex_result_requests where result_id=%s'
        assert c.execute(query, (unlinked_result,)).fetchone() == (request_id, seq)
        if HAS_FILL:         # the one-time fill of older rows gives the same; who may see what is checked below either way
            c.execute('delete from public.kalmex_result_requests where result_id=%s', (unlinked_result,))
            run_fill(c)
            assert c.execute(query, (unlinked_result,)).fetchone() == (request_id, seq)

        shared = world['call'](world['people']['y'], 'POST', f'/history/results/{unlinked_result}/share',
                               json={'shared': True})
        assert shared.status_code == 200, shared.text
        for surface in RESULT_SURFACES + LINK_SURFACES:
            row = read_result(world, 'x', surface, unlinked_result)
            if surface in LINK_SURFACES:
                assert row is None
            else:
                assert row is not None
                assert row.get('request_id') is None and row.get('request_seq') is None
                assert_no_request_keys(row)


@pytest.mark.needs_source(FILL)
def test_fill_ignores_mismatched_output_and_is_idempotent(world, unlinked_result, extra_requests):
    w = world
    with psycopg.connect(w['s'].stack.dsn(), autocommit=True) as c:
        notices = []
        c.add_notice_handler(lambda notice: notices.append(notice.message_primary))
        c.execute("""
            insert into public.kalmex_request_outputs
                (user_id, request_id, conversation_id, author_id, kind, title, result_id)
            values (%s, %s, %s, %s, 'document', 'Legacy mismatch', %s)
        """, (w['wa'], extra_requests, w['ty2'], w['people']['y'].user_id, unlinked_result))
        snapshot = "select md5(string_agg(to_jsonb(r)::text, '' order by id)) from public.kalmex_chat_results r"
        before = c.execute(snapshot).fetchone()
        run_fill(c)
        assert not c.execute(
            'select 1 from public.kalmex_result_requests where result_id=%s', (unlinked_result,)
        ).fetchone()
        assert notices[-1].endswith('1 mismatched output links skipped')
        assert c.execute(snapshot).fetchone() == before
        run_fill(c)
        assert notices[-1].startswith('Result request fill: 0 filled,')
        assert c.execute(snapshot).fetchone() == before


@pytest.mark.needs_source(FILL)
def test_fill_catches_older_output_committed_between_passes(world, unlinked_result, extra_requests):
    dsn = world['s'].stack.dsn()
    with psycopg.connect(dsn, autocommit=True) as writer, psycopg.connect(dsn, autocommit=True) as fill:
        first, third = writer.execute(
            'select id from public.kalmex_requests where conversation_id=%s and seq in (1,3) order by seq',
            (world['ty1'],),
        ).fetchall()

        def legacy_link(request):
            writer.execute("""
                insert into public.kalmex_request_outputs
                    (user_id, request_id, conversation_id, author_id, kind, title, result_id)
                values (%s, %s, %s, %s, 'document', 'Legacy output', %s)
            """, (world['wa'], request, world['ty1'], world['people']['y'].user_id, unlinked_result))

        legacy_link(third[0])
        lock_key = 41875237
        sql = fill_sql().replace('if pass = 2 then',
                               f'if pass = 2 then\n      perform pg_advisory_xact_lock({lock_key});')
        writer.execute('select pg_advisory_lock(%s)', (lock_key,))
        fill.execute("set statement_timeout = '20s'")
        with ThreadPoolExecutor(max_workers=1) as executor:
            task = executor.submit(fill.execute, f'do $fill_result_requests${sql}$fill_result_requests$;')
            try:
                deadline = time.monotonic() + 10
                while not writer.execute(
                    "select 1 from pg_locks where pid=%s and locktype='advisory' and not granted",
                    (fill.info.backend_pid,),
                ).fetchone():
                    if task.done():
                        task.result()
                    assert time.monotonic() < deadline, 'fill did not reach the catch-up pass'
                    time.sleep(0.02)
                legacy_link(first[0])
            finally:
                writer.execute('select pg_advisory_unlock(%s)', (lock_key,))
            task.result()
        assert_no_request_keys(read_result(world, 'y', 'base-sql', unlinked_result))
        assert writer.execute(
            'select request_id, request_seq from public.kalmex_result_requests where result_id=%s',
            (unlinked_result,),
        ).fetchone() == (first[0], 1)
