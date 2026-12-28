"""History reopens saved results, pages older messages and preserves titles on the current chat route."""
from __future__ import annotations

import json
import os
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx
import psycopg
import pytest

from db.tests import chat_fakes

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / 'docs' / 'evidence' / 's13'
LEDGER_TABLES = ('kalmex_work_spend', 'kalmex_session_receipts', 'kalmex_spend_sessions',
                 'kalmex_session_spend_scopes', 'kalmex_spending_decisions', 'kalmex_work_allowances', 'expenses',
                 'ai_request_log', 'kalmex_usage_ledger')


def write_evidence(name: str, data: dict):
    if os.getenv('KALMEX_WRITE_EVIDENCE') == '1':
        EVIDENCE.mkdir(parents=True, exist_ok=True)
        (EVIDENCE / name).write_text(json.dumps(data, indent=1, default=str) + '\n', encoding='utf-8', newline='\n')


@pytest.fixture(scope='module')
def net():
    counter = chat_fakes.NetworkCounter().install()
    yield counter
    counter.remove()


@pytest.fixture(scope='module')
def stack(app_stack, net):
    server = chat_fakes.serve(app_stack.main.app)
    yield {'s': app_stack, 'url': server.url, 'http': httpx.Client(base_url=server.url, timeout=30)}
    server.stop()


@pytest.fixture
def model(monkeypatch):
    return chat_fakes.CountingProvider().install(monkeypatch)


def headers(token, workspace):
    return {'Authorization': f'Bearer {token}', 'X-Kalmex-Workspace': workspace}


def api(stack, method, path, person, workspace, **kw):
    r = stack['http'].request(method, path, headers=headers(person.token, workspace), **kw)
    return r


def timed(stack, method, path, person, workspace, **kw):
    t0 = time.perf_counter()
    r = api(stack, method, path, person, workspace, **kw)
    return r, round((time.perf_counter() - t0) * 1000, 1)


def db(stack):
    return psycopg.connect(stack['s'].stack.dsn(), autocommit=True)


def ledger_counts(stack, ws) -> dict:
    with db(stack) as c:
        return {t: c.execute(f'select count(*) from public.{t} where user_id = %s', (ws,)).fetchone()[0]
                for t in LEDGER_TABLES} | {
            'kalmex_jobs': c.execute('select count(*) from public.kalmex_jobs where user_id = %s', (ws,)).fetchone()[0],
            'kalmex_chat_turns': c.execute('select count(*) from public.kalmex_chat_turns where user_id = %s', (ws,)).fetchone()[0]}


def new_session(stack, person, ws) -> str:
    r = api(stack, 'POST', '/brain/v2/chats', person, ws)
    assert r.status_code == 201, r.text
    return r.json()['conversation_id']


# ------------------------------------------------------------------ 1. reopen last week's report

REPORT_REQUEST = 'Write a report on our sales for last week, one page long.'
REPORT_TEXT = ('# Sales last week\n## Brief\nSales rose on Tuesday and Thursday.\n## Conclusions\n'
               'Keep the Thursday offer. Call back the two open quotes.')


REPORT_TASK = 'Report on our sales for last week, one page long.'


def move_clock_back(stack, ws, days=7):
    """Every stored time of this business moves a week into the past: the report was made last week."""
    shift = f"interval '{days} days'"
    with db(stack) as c:
        c.execute(f'update public.kalmex_chat_results set completed_at = completed_at - {shift}, created_at = created_at - {shift} where user_id = %s', (ws,))
        c.execute(f'update public.kalmex_jobs set created_at = created_at - {shift}, updated_at = updated_at - {shift}, finished_at = finished_at - {shift} where user_id = %s', (ws,))
        c.execute(f'update public.kalmex_chat_turns set created_at = created_at - {shift} where user_id = %s', (ws,))
        c.execute(f'update public.kalmex_chat_sessions set created_at = created_at - {shift} where user_id = %s', (ws,))
        c.execute(f'update public.kalmex_chat_directory set started_at = started_at - {shift}, last_message_at = last_message_at - {shift} where user_id = %s', (ws,))
        c.execute(f'update public.kalmex_work_spend set created_at = created_at - {shift}, measured_at = measured_at - {shift} where user_id = %s', (ws,))


# ------------------------------------------------------------------ 2. long history

def seed_long_conversation(stack, person, ws, cid, messages=5000):
    turns = messages // 2
    with db(stack) as c:
        c.execute("""
            insert into public.kalmex_chat_turns (id, user_id, conversation_id, author_id, message, reply, status, metrics, created_at)
            select gen_random_uuid(), %s, %s, %s, 'Message number ' || g, 'Reply number ' || g, 'done',
                   jsonb_build_object('model', 'counting-fake', 'estimated_cost_usd', 0.0001),
                   now() - interval '3 days' + make_interval(secs => g)
            from generate_series(1, %s) g""", (ws, cid, person.user_id, turns))
        stored = c.execute("select count(*) + count(*) filter (where status in ('done', 'failed')) "
                           "from public.kalmex_chat_turns where conversation_id = %s", (cid,)).fetchone()[0]
    return stored


def scroll_to_start(stack, person, ws, cid, *, during=None):
    pages, seen, order = [], [], []
    r, ms = timed(stack, 'GET', f'/history/threads/{cid}/messages', person, ws)
    assert r.status_code == 200, r.text
    body = r.json()
    pages.append({'page': 1, 'ms': ms, 'messages': len(body['messages'])})
    stored = body['message_count']
    seen.extend(m['id'] for m in body['messages'])
    order.append([m['id'] for m in body['messages']])
    cursor = body['next_before']
    n = 1
    while cursor:
        if during:
            during(n)
        r, ms = timed(stack, 'GET', f'/history/threads/{cid}/messages', person, ws, params={'before': cursor})
        assert r.status_code == 200, r.text
        body = r.json()
        n += 1
        pages.append({'page': n, 'ms': ms, 'messages': len(body['messages'])})
        seen.extend(m['id'] for m in body['messages'])
        order.insert(0, [m['id'] for m in body['messages']])
        cursor = body['next_before']
    return pages, seen, stored, [i for page in order for i in page]


def test_2_long_history(stack, model, net):
    s = stack['s']
    person, ws = s.owner_with_workspace('Long history')
    cid = new_session(stack, person, ws)
    stored = seed_long_conversation(stack, person, ws, cid)
    calls_before = model.count()
    pages, seen, api_count, ordered = scroll_to_start(stack, person, ws, cid)
    with db(stack) as c:
        truth = [r[0] for r in c.execute('select id from public.kalmex_chat_turns where conversation_id = %s '
                                         'order by created_at, id', (cid,)).fetchall()]
    expected = [f'{t}:{kind}' for t in truth for kind in ('message', 'reply')]
    first_ms, older = pages[0]['ms'], [p['ms'] for p in pages[1:]]
    # the same scroll while new messages arrive at the newest end
    def arrive(n):
        with db(stack) as c:
            c.execute("insert into public.kalmex_chat_turns (id, user_id, conversation_id, author_id, message, reply, status) "
                      "values (gen_random_uuid(), %s, %s, %s, 'arrived while scrolling ' || %s, 'reply', 'done')",
                      (ws, cid, person.user_id, n))
    pages2, seen2, api_count2, _ = scroll_to_start(stack, person, ws, cid, during=arrive)
    report = {
        'test': 'S13 test 2: long history',
        'stored_messages': stored, 'message_count_reported': api_count, 'messages_received': len(seen),
        'unique_messages_received': len(set(seen)), 'lost': len(set(expected) - set(seen)),
        'doubled': len(seen) - len(set(seen)), 'in_order': ordered == expected,
        'pages': len(pages), 'first_page_ms': first_ms,
        'older_page_ms_max': max(older), 'older_page_ms_median': statistics.median(older),
        'older_page_ms_p95': sorted(older)[int(len(older) * 0.95) - 1],
        'page_timings': pages,
        'while_new_messages_arrive': {'pages': len(pages2), 'received': len(seen2), 'unique': len(set(seen2)),
                                      'original_messages_all_received': set(expected) <= set(seen2),
                                      'older_page_ms_max': max(p['ms'] for p in pages2[1:])},
        'ai_calls': model.count() - calls_before,
    }
    write_evidence('test2-long-history.json', report)
    print('\n[s13 test 2] ' + json.dumps({k: report[k] for k in ('stored_messages', 'messages_received', 'lost',
                                                                  'doubled', 'first_page_ms', 'older_page_ms_max')}))
    assert stored == 5000 and api_count == stored
    assert len(seen) == stored and len(set(seen)) == stored and ordered == expected
    assert first_ms < 1000, pages[:3]
    assert max(older) < 500, sorted(older)[-5:]
    assert set(expected) <= set(seen2) and len(seen2) == len(set(seen2))
    assert report['ai_calls'] == 0


# ------------------------------------------------------------------ the generated guards are current

@pytest.mark.needs_source('supabase/migrations/20261023000300_workspace_function_guards.sql')
def test_chat_history_function_guards_are_current(new_db):
    from db import migrate
    from db.tools import function_guards
    _, dsn = new_db
    part = next(p for p in function_guards.PARTS if p.chat)          # part 3
    migrate.apply_release(dsn, shim=True, log=lambda *_: None, until=part.until)
    assert function_guards.build(dsn, part) == part.out.read_text(encoding='utf-8'), \
        'rerun: python -m db.tools.function_guards --part 3 --dsn <a database built up to ' + part.until + '>'
