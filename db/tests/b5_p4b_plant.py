"""Planting helpers for P4b's fix round 1 tests: rows written as the database owner inside the test's
own transaction (triggers and references off for it, rolled back at the end), so no writer function of a later piece
is needed. Not a test file."""
from __future__ import annotations

import itertools
import json
import uuid

from db.tests.test_request_record import as_person, call

_SEQ = itertools.count(900_000)
KEYS = ['count', 'first_words_ms_p50', 'first_words_ms_p90', 'complete_ms_p50', 'complete_ms_p90',
        'composer_free_ms_p50', 'composer_free_ms_p90'] + [
    f'{p}_ms_{q}' for p in ('auth', 'begin', 'snapshot', 'prompt', 'pool_wait', 'model_start', 'first_token', 'outcome')
    for q in ('p50', 'p90')] + [
    'stepped_rule_share', 'stepped_unsure_share', 'fallback_share', 'lookup_share', 'cold_share', 'recall_skipped_share',
    'failed_share', 'note_share', 'work_done_ms_p50', 'work_done_ms_p90', 'work_stopped_share', 'work_failed_share',
    'usd_total', 'usd_mean']
ALWAYS = ('count', 'usd_total')          # D3: a cell's count and cost are shown as before


def setup(c, ws, zone='UTC'):
    """Owner rights for the planting; the business's zone."""
    c.execute('reset role')
    c.execute('set local session_replication_role = replica')
    c.execute("insert into public.workspace_settings (user_id, timezone) values (%s, %s) "
              "on conflict (user_id) do update set timezone = excluded.timezone", (ws, zone))


def request(c, ws, author, *, cid=None, at='2026-10-10 12:00+00', outcome='answer', state='answered', timing=None,
            reason='conversation_fixed', notes=None, cost=None, work=None) -> str:
    rid = str(uuid.uuid4())
    cid = cid or str(uuid.uuid4())
    c.execute("insert into public.kalmex_requests (id, user_id, conversation_id, author_id, seq, message, state, outcome, "
              "routing, timing, created_at) values (%s, %s, %s, %s, %s, 'Private words PLANT-9', %s, %s, %s::jsonb, "
              "%s::jsonb, %s::timestamptz)",
              (rid, ws, cid, author, next(_SEQ), state, outcome,
               json.dumps({'conversation': 'claude-sonnet-5-5@low', 'reason': reason}), json.dumps(timing or {}), at))
    if notes is not None:
        c.execute("insert into public.kalmex_request_answers (request_id, user_id, conversation_id, kind, text, written_by, "
                  "notes) values (%s, %s, %s, 'answer', 'Answer words PLANT-9', 'conversation', %s::jsonb)",
                  (rid, ws, cid, json.dumps(notes)))
    if cost is not None:
        c.execute("insert into public.kalmex_usage_ledger (id, user_id, provider, feature, build, specialist, status, basis, "
                  "estimate_usd, cost_usd, settled_at) values (%s, %s, 'anthropic', 'conversation', %s, 'conversation', "
                  "'settled', 'measured', %s, %s, now())", (str(uuid.uuid4()), ws, f'turn:{rid}', cost, cost))
    if work is not None:
        state_, seconds = work
        c.execute("insert into public.kalmex_work_items (id, user_id, request_id, conversation_id, author_id, kind, executor, "
                  "title, state, budget_usd, created_at, finished_at, item_number) values (%s, %s, %s, %s, %s, 'quick', "
                  "'inline', 'Work title PLANT-9', %s, 0.5, %s::timestamptz, %s::timestamptz + make_interval(secs => %s), "
                  "(select coalesce(max(z.item_number), 0) + 1 from public.kalmex_work_items z "
                  "where z.conversation_id = %s))",    # the number given here too, triggers on or off
                  (str(uuid.uuid4()), ws, rid, cid, author, state_, at, at, seconds, cid))
    return rid


def turn(c, ws, author, *, at='2026-10-10 12:00+00', status='done', metrics=None, cid=None) -> str:
    tid = str(uuid.uuid4())
    c.execute("insert into public.kalmex_chat_turns (id, user_id, conversation_id, message, reply, status, metrics, "
              "created_at, author_id) values (%s, %s, %s, 'Private words PLANT-9', 'Reply words PLANT-9', %s, %s::jsonb, "
              "%s::timestamptz, %s)", (tid, ws, cid or str(uuid.uuid4()), status, json.dumps(metrics or {}), at, author))
    return tid


def stats(c, person, ws, day_from, day_to):
    """The function as the signed-in person, then back to the owner's rights (SET LOCAL outlives the savepoint)."""
    try:
        with as_person(c, person, ws):
            return call(c, 'kalmex_brain_stats', ws, day_from, day_to)
    finally:
        c.execute('reset role')


def refusal(fn) -> tuple[str, str] | None:
    import psycopg
    try:
        fn()
    except psycopg.Error as exc:
        return exc.sqlstate, exc.diag.message_primary
    return None


def cell(answer, flow, day, outcome='all'):
    return next(r for r in answer['rows'] if (r['flow'], r['day'], r['outcome']) == (flow, day, outcome))


def shown(row) -> list[str]:
    """The figures of a row that are shown (not null), count and cost aside."""
    return [k for k in KEYS if k not in ALWAYS and row[k] is not None]
