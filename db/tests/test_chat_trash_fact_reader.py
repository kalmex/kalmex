"""Trash visibility for database readers and the real background reply path, with an offline model."""
import json
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from postgrest import SyncPostgrestClient
from postgrest.exceptions import APIError

from db.tests.test_two_releases_together_db import t5  # noqa: F401
from db.tests.test_chat_lock_order_db import Scene, _trashed, remember_from, roomy  # noqa: F401
from db.tests.test_request_record import as_person, begin, call, db, new_chat, team  # noqa: F401

READER = 'kalmex_fact_read_v3'


@pytest.fixture
def source(roomy):  # noqa: F811
    t = roomy
    ws = t['ws']
    with db(t['s']) as c:
        if not c.execute("select to_regprocedure('kalmex_private.chat_trash_access_ready()') is not null").fetchone()[0]:
            pytest.skip('the trash acts only with the next release applied')
        scene = Scene(c, t, 'received')
        word = uuid.uuid4().hex[:8].translate(str.maketrans('0123456789', 'ghijklmnop'))
        rid = begin(c, t['owner'], ws, scene.cid, message=f'Note w{word}')[0]
        with as_person(c, t['owner'], ws):
            call(c, 'kalmex_request_answer', ws, rid, {'kind': 'answer', 'text': 'Noted.'})
        fid, word = remember_from(c, t, rid)
        yield scene, fid, word


def restore(scene):
    with as_person(scene.c, scene.t['owner'], scene.t['ws']):
        assert call(scene.c, 'kalmex_chat_restore', scene.t['ws'], scene.cid)['outcome'] == 'restored'


@pytest.fixture
def fact_requests(source, monkeypatch):
    """Observe real HTTP requests to the test stack, including generic table requests."""
    scene, _, _ = source
    base = scene.t['s'].stack.url + '/rest/v1/'
    requests = []
    send = httpx.Client.send

    def watch(client, request, *args, **kwargs):
        if str(request.url).startswith(base):
            path = request.url.path.removeprefix('/rest/v1/')
            if path == 'kalmex_stated_facts' or path.startswith('rpc/kalmex_fact_'):
                requests.append((path, dict(request.url.params), json.loads(request.content or b"{}")))
        return send(client, request, *args, **kwargs)

    monkeypatch.setattr(httpx.Client, 'send', watch)
    return requests


def rest(scene, token):
    stack = scene.t['s'].stack
    return SyncPostgrestClient(stack.url + '/rest/v1', headers={
        'Authorization': f'Bearer {token}', 'apikey': stack.anon_key, 'X-Kalmex-Workspace': scene.t['ws'],
    })


@pytest.mark.parametrize('turn_only', [False, True], ids=['source-chat', 'source-turn'])
def test_a_trashed_chats_facts_hide_and_come_back_on_restore(source, fact_requests, turn_only):
    scene, fid, word = source
    t, ws = scene.t, scene.t['ws']
    if turn_only:
        scene.c.execute('update public.kalmex_stated_facts set source_thread_id = null where id = %s', (fid,))
    else:
        scene.c.execute('update public.kalmex_stated_facts set source_turn_id = null where id = %s', (fid,))
    expected = (word, None if turn_only else scene.cid)

    subject = scene.c.execute('select subject from public.kalmex_stated_facts where id = %s', (fid,)).fetchone()[0]

    def reads(filters):
        tokens = {name: t[name].token for name in ('owner', 'admin', 'member')}
        tokens['server role'] = t['s'].stack.service_key
        result = {}
        for role, token in tokens.items():
            with rest(scene, token) as client:
                rows = client.rpc(READER, {'p_user': ws, **filters}).execute().data
            result[role] = {row['id']: (row['value'], row['source_thread_id']) for row in rows}.get(fid)
        return result

    visible = dict.fromkeys(('owner', 'admin', 'member', 'server role'), expected)
    doors = ({}, {'p_ids': [fid]}, {'p_subject': subject})
    assert all(reads(filters) == visible for filters in doors)
    _trashed(scene)
    assert all(reads(filters) == dict.fromkeys(visible) for filters in doors)
    restore(scene)
    assert all(reads(filters) == visible for filters in doors)
    assert [path for path, _, _ in fact_requests] == [f'rpc/{READER}'] * 36


def test_a_job_reads_facts_only_through_the_reader(source, fact_requests, monkeypatch):
    from db.tests.facts_read import facts_text
    from services import supabase_client
    from services.stated_facts import provider

    scene, _, word = source
    t = scene.t
    ws, person = t['ws'], t['member'].user_id
    monkeypatch.setattr(provider, 'mode', lambda _: 'automatic')

    def work_context(client):
        return facts_text(client, ws, person)

    with supabase_client.bound_job(ws):
        client = supabase_client.get_supabase()
        assert word in work_context(client)
        _trashed(scene)
        assert word not in work_context(client)
        restore(scene)
        assert word in work_context(client)
    assert [path for path, _, _ in fact_requests] == [f'rpc/{READER}'] * 3


def test_facts_window_uses_the_same_reader_for_its_list_and_id_gate(source, fact_requests):
    scene, fid, word = source
    t, ws = scene.t, scene.t['ws']
    app, member = t['s'], t['member']

    def check(expected):
        listing = app.call('GET', '/facts', member.token, ws)
        assert listing.status_code == 200
        assert any(row['id'] == fid for row in listing.json()['facts']) is expected
        detail = app.call('GET', f'/facts/{fid}', member.token, ws)
        if expected:
            assert detail.status_code == 200 and detail.json()['value'] == word
        else:
            assert detail.status_code == 404
            assert detail.json() == {'detail': 'unavailable', 'code': 'unavailable'}

    path = f'rpc/{READER}'
    subject = scene.c.execute('select subject from public.kalmex_stated_facts where id = %s', (fid,)).fetchone()[0]
    from services.stated_facts.store import REVIEW
    listing = (path, {}, {'p_user': ws, 'p_statuses': list(REVIEW)})
    gate = (path, {'select': 'id'}, {'p_user': ws, 'p_ids': [fid]})
    detail = (path, {}, {**listing[2], 'p_ids': [fid]})
    history = (path, {}, {**listing[2], 'p_subject': subject})

    check(True)
    _trashed(scene)
    check(False)
    restore(scene)
    check(True)
    assert fact_requests == [listing, gate, detail, history, listing, gate, listing, gate, detail, history]


def test_fact_reader_requires_workspace_access(source):
    scene, _, _ = source
    with rest(scene, scene.t['other'].token) as client, pytest.raises(APIError) as denied:
        client.rpc(READER, {'p_user': scene.t['ws']}).execute()
    assert denied.value.code == '42501'


@pytest.mark.parametrize('erase_first', [False, True], ids=['forget-first', 'erase-first'])
def test_forget_and_erase_remove_the_chat_read_trail_in_either_order(source, erase_first):
    scene, fid, _ = source
    t, c = scene.t, scene.c
    owner, ws = t['owner'], t['ws']
    rid = begin(c, owner, ws, scene.cid, message=f'Ask w{uuid.uuid4().hex[:8]}')[0]
    c.execute(
        "insert into kalmex_private.fact_trail (user_id, fact_id, reader_id, reader, read_by) "
        "values (%s, %s, %s, 'request', %s)",
        (ws, fid, rid, owner.user_id),
    )
    with as_person(c, owner, ws):
        call(c, 'kalmex_request_answer', ws, rid, {'kind': 'answer', 'text': 'Answered.'})
    reader_ids = [row[0] for row in c.execute("""
        select id from public.kalmex_requests where conversation_id = %s
        union select id from public.kalmex_chat_turns where conversation_id = %s
    """, (scene.cid, scene.cid))]

    def forget():
        with as_person(c, owner, ws):
            pending = call(c, 'kalmex_fact_forget_begin', ws, fid)
            assert call(c, 'kalmex_fact_forget_finish', ws, pending)['forgotten'] == 1

    def erase():
        _trashed(scene)
        with as_person(c, owner, ws):
            assert call(c, 'kalmex_chat_erase', ws, scene.cid)['outcome'] == 'erased'

    actions = (erase, forget) if erase_first else (forget, erase)
    for action in actions:
        action()

    left = c.execute("""
        select (select count(*) from kalmex_private.fact_trail where reader_id = any(%(ids)s)),
               (select count(*) from kalmex_private.model_hidden
                  where conversation_id = %(chat)s or reader_id = any(%(ids)s)),
               (select count(*) from kalmex_private.forget_removals where request_id = any(%(ids)s)),
               (select count(*) from kalmex_private.forgets where r5_request_ids && %(ids)s),
               (select count(*) from public.kalmex_chat_turns where conversation_id = %(chat)s),
               (select count(*) from public.kalmex_requests where conversation_id = %(chat)s)
    """, {'chat': scene.cid, 'ids': reader_ids}).fetchone()
    assert left == (0, 0, 0, 0, 0, 0)


@pytest.mark.parametrize('by_id', [True, False], ids=['id', 'list'])
def test_fact_read_waits_for_an_open_forget(source, by_id):
    scene, fid, _ = source
    t, ws = scene.t, scene.t['ws']
    started = threading.Event()
    reader_pid = []

    def read():
        with db(t['s']) as conn, as_person(conn, t['owner'], ws):
            reader_pid.append(conn.info.backend_pid)
            conn.execute("set local statement_timeout = '10s'")
            started.set()
            ids = [fid] if by_id else None
            return conn.execute(
                f'select id::text from public.{READER}(%s, p_ids => %s::uuid[])', (ws, ids),
            ).fetchall()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with db(t['s']) as holder, as_person(holder, t['owner'], ws):
            forget = call(holder, 'kalmex_fact_forget_begin', ws, fid)
            assert call(holder, 'kalmex_fact_forget_finish', ws, forget)['forgotten'] == 1
            request = pool.submit(read)
            assert started.wait(5)
            deadline = time.monotonic() + 5
            while not request.done() and time.monotonic() < deadline:
                blocked = scene.c.execute('select pg_blocking_pids(%s)', (reader_pid[0],)).fetchone()[0]
                if holder.info.backend_pid in blocked:
                    break
                time.sleep(0.02)
            else:
                pytest.fail('the facts reader did not wait for the open forget')
        assert (fid,) not in request.result(timeout=5)


def test_a_forget_reads_an_earlier_value_whose_chat_is_in_trash(source):
    """The fact reader leaves a trashed chat's value out, so the forget reads the values itself:
    the scan must know the words of a value that is deleted with the fact."""
    scene, fid, word = source
    t, ws = scene.t, scene.t['ws']
    _trashed(scene)
    with as_person(scene.c, t['owner'], ws):
        assert fid not in {r[0] for r in scene.c.execute(f'select id::text from public.{READER}(%s)', (ws,)).fetchall()}
        forget = call(scene.c, 'kalmex_fact_forget_begin', ws, fid)
        rows = call(scene.c, 'kalmex_fact_forget_facts', ws, forget)
    assert word in [r['value'] for r in rows] and word in [r['source_quote'] for r in rows]
