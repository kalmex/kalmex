"""Research stays in one business and private to its author, through SQL, REST and the API."""
import json
from pathlib import Path
import jwt

import psycopg
import pytest

from db.tests.test_agent_isolation import rest, empty_or_refused


def writer_args(payload):
    return {'p_user': payload['p_user'], 'p_conversation': payload['p_conversation'],
            'p_turn': None, 'p_job': None, 'p_approval': None, 'p_key': 'research',
            'p_entry': {'kind': 'private_research', 'query': payload['p_query'],
                        'sources': payload['p_sources'], 'answer': payload['p_answer']}}


@pytest.fixture(scope='module')
def world(app_stack):
    s = app_stack
    a, wa = s.owner_with_workspace('Research A')
    b, wb = s.owner_with_workspace('Research B')
    m = s.sign_up()
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("insert into workspace_members(workspace_id,user_id,role) values (%s,%s,'admin')", (wa,m.user_id))
    cid = s.call('POST', '/brain/v2/chats', a.token, wa).json()['conversation_id']
    payload = {'p_user': wa, 'p_conversation': cid, 'p_query': 'A private question',
               'p_sources': {'results': [{'url': 'https://example.org', 'snippet': 'A private fact'}]},
               'p_answer': 'A private fact https://example.org'}
    from services.supabase_client import RequestAccess, get_supabase, request_access
    with request_access(RequestAccess(a.token, wa, 'POST /brain/v2/chats/{cid}/requests')):
        row = get_supabase().rpc('kalmex_agent_receipt_record', writer_args(payload)).execute().data
    assert rest(s, 'GET', 'kalmex_agent_receipts?select=*', a.token, wa).json() == []
    return s, a, wa, b, wb, m, cid, payload, row['id']


def test_owner_positive_and_others_cannot_read_list_write_or_use(world):
    s, a, wa, b, wb, m, cid, payload, rid = world
    query = f'rpc/kalmex_chat_research_for_model?conversation_id=eq.{cid}'
    mine = rest(s, 'POST', query, a.token, wa, json={'p_user': wa})
    assert mine.status_code == 200 and [row['id'] for row in mine.json()] == [rid]
    assert rest(s, 'GET', 'kalmex_research_records', a.token, wa).json()[0]['id'] == rid
    assert rest(s, 'GET', f'kalmex_research_records?id=eq.{rid}', a.token, wa).status_code == 200
    for person, ws in ((b, wb), (b, wa), (m, wa)):
        assert empty_or_refused(rest(s, 'POST', query, person.token, ws, json={'p_user': wa}))
        r = s.call('GET', '/history/threads', person.token, ws)
        assert r.status_code in (200, 403) and cid not in r.text
        assert s.call('GET', f'/history/threads/{cid}', person.token, ws).status_code in (403,404)
        assert empty_or_refused(rest(s, 'GET', 'kalmex_research_records?select=*', person.token, ws))
        assert empty_or_refused(rest(s, 'GET', f'kalmex_research_records?id=eq.{rid}', person.token, ws))
        assert rest(s, 'POST', 'rpc/kalmex_research_save', person.token, ws,
                    json={**payload, 'p_user': ws}).status_code >= 400
        for method in ('PATCH', 'DELETE'):
            assert empty_or_refused(rest(s, method, f'kalmex_research_records?id=eq.{rid}', person.token, ws,
                                          **({'json': {'answer': 'forged'}} if method == 'PATCH' else {})))
        with psycopg.connect(s.stack.dsn()) as c:
            c.execute('set local role authenticated')
            c.execute("select set_config('request.jwt.claims',%s,true)",
                      (json.dumps(jwt.decode(person.token, options={'verify_signature': False})),))
            c.execute("select set_config('request.headers',%s,true)", (json.dumps({'x-kalmex-workspace': ws}),))
            assert c.execute('select id from kalmex_research_records').fetchall() == []
    assert rest(s, 'GET', f'kalmex_research_records?id=eq.{rid}', a.token, wa).json()[0]['answer'] == payload['p_answer']


def test_person_cannot_forge_rows_or_cross_business_references(world):
    s, a, wa, b, wb, m, cid, payload, rid = world
    for person, ws in ((a,wa), (b,wb), (m,wa)):
        for fn in ('kalmex_research_save', 'kalmex_agent_receipt_record'):
            forged = {**payload, 'p_user': ws, 'p_answer': 'forged'}
            assert rest(s, 'POST', 'rpc/' + fn, person.token, ws,
                        json=writer_args(forged) if fn == 'kalmex_agent_receipt_record' else forged
                        ).status_code >= 400, fn + ': person forged research'
        assert rest(s, 'POST', 'kalmex_research_records', person.token, ws, json={
            'user_id': wa, 'conversation_id': cid, 'author_id': person.user_id,
            'query': 'forged', 'answer': 'forged'}).status_code >= 400
    with psycopg.connect(s.stack.dsn()) as c:
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            c.execute('insert into kalmex_research_records(user_id,conversation_id,author_id,query) '
                      'values (%s,%s,%s,%s)', (wb,cid,b.user_id,'wrong reference'))


def test_server_writer_still_checks_workspace_and_chat(world):
    s, a, wa, b, wb, m, cid, payload, rid = world
    assert rest(s, 'POST', 'rpc/kalmex_agent_receipt_record', s.stack.service_key, wb,
                json=writer_args(payload)).status_code >= 400
    assert rest(s, 'POST', 'rpc/kalmex_agent_receipt_record', s.stack.service_key, wb,
                json=writer_args({**payload, 'p_user': wb})).status_code >= 400
    assert rest(s, 'GET', f'kalmex_research_records?id=eq.{rid}', a.token, wa).json()[0]['answer'] == payload['p_answer']


@pytest.mark.needs_source('supabase/migrations/20261102002200_research_server_writer.sql')
def test_upgrade_closes_pre_fix_person_execute_grant(world):
    s, a, wa, b, wb, m, cid, payload, rid = world
    signature = 'public.kalmex_research_save(uuid,uuid,text,jsonb,text)'
    migration = Path(__file__).resolve().parents[2] / 'supabase/migrations/20261102002200_research_server_writer.sql'
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute(f'grant execute on function {signature} to authenticated')
        assert c.execute("select has_function_privilege('authenticated', %s, 'execute')", (signature,)).fetchone()[0]
        c.execute(migration.read_text(encoding='utf-8'))
        assert not c.execute("select has_function_privilege('authenticated', %s, 'execute')", (signature,)).fetchone()[0]


def test_no_person_may_save_research_straight_into_the_database(world):
    s, a, wa, b, wb, m, cid, payload, rid = world
    with psycopg.connect(s.stack.dsn()) as c:
        assert not c.execute("select has_function_privilege('authenticated', "
                             "'public.kalmex_research_save(uuid,uuid,text,jsonb,text)', 'execute')").fetchone()[0]
    assert rest(s, 'POST', 'rpc/kalmex_research_save', a.token, wa, json=payload).status_code == 403


@pytest.mark.needs_source('supabase/migrations/20261029220100_research_function_guards.sql')
def test_research_guard_parts_are_current(new_db):
    from db import migrate
    from db.tools import function_guards
    _, dsn = new_db
    for part in (p for p in function_guards.PARTS if p.out.name in (
            '20261029200100_agent_runtime_function_guards.sql', '20261029220100_research_function_guards.sql')):
        migrate.apply_release(dsn, shim=True, until=part.until, log=lambda *_: None)
        assert function_guards.build(dsn, part) == part.out.read_text(encoding='utf-8')
