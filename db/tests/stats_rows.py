"""Planting helpers for tests: messages written as the database owner inside the test's own transaction (triggers and references off for
it, rolled back at the end), so no writer function is needed. Not a test file."""
from __future__ import annotations

import itertools
import json
import uuid

from db.tests.test_request_record import as_person, call
from services.brain.stats import KEYS

_SEQ = itertools.count(900_000)
ALWAYS = ('count', 'usd_total')          # a cell's count and cost are shown, however small it is


def setup(c, ws, zone='UTC'):
    """Owner rights for the planting; the business's zone."""
    c.execute('reset role')
    c.execute('set local session_replication_role = replica')
    c.execute("insert into public.workspace_settings (user_id, timezone) values (%s, %s) "
              "on conflict (user_id) do update set timezone = excluded.timezone", (ws, zone))


def request(c, ws, author, *, cid=None, at='2026-10-10 12:00+00', outcome='answer', first=None, complete=None,
            reason='conversation_fixed', notes=(), cost=None, origin='person') -> str:
    """One message as the program stores it. `outcome` failed or received: it has no answer, and nothing of its model or its times."""
    rid, cid, ended = str(uuid.uuid4()), cid or str(uuid.uuid4()), outcome in ('answer', 'ask')
    routing = {'conversation': 'claude-sonnet-5-5@low', 'reason': reason, **({'first_word_ms': first} if first is not None else {})}
    c.execute("insert into public.kalmex_requests (id, user_id, conversation_id, author_id, seq, message, state, outcome, origin, "
              "routing, timing, created_at) values (%s, %s, %s, %s, %s, 'Private words PLANT-9', %s, %s, %s, %s::jsonb, "
              "%s::jsonb, %s::timestamptz)",
              (rid, ws, cid, author, next(_SEQ), 'answered' if ended else outcome, outcome if ended else None, origin,
               json.dumps(routing if ended else {}), json.dumps({'committed': complete} if complete is not None else {}), at))
    if ended:
        c.execute("insert into public.kalmex_request_answers (request_id, user_id, conversation_id, kind, text, written_by, "
                  "notes) values (%s, %s, %s, %s, 'Answer words PLANT-9', 'conversation', %s::jsonb)",
                  (rid, ws, cid, outcome, json.dumps(list(notes))))
    if cost is not None:
        charge(c, ws, rid, cost)
    return rid


def charge(c, ws, rid, cost, status='settled'):
    c.execute("insert into public.kalmex_usage_ledger (id, user_id, provider, feature, build, specialist, status, basis, estimate_usd, "
              "cost_usd, settled_at) values (%s, %s, 'anthropic', 'conversation', %s, 'conversation', %s, 'measured', %s, %s, now())",
              (str(uuid.uuid4()), ws, f'turn:{rid}', status, cost, None if status == 'reserved' else cost))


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


def cell(answer, day, outcome='all'):
    return next(r for r in answer['rows'] if (r['day'], r['outcome']) == (day, outcome))


def shown(row) -> list[str]:
    """The figures of a row that are shown (not null), count and cost aside."""
    return [k for k in KEYS if k not in ALWAYS and row[k] is not None]
