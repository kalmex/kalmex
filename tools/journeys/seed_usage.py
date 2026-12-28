"""Real rows for one business of a journey stack, so the design checks see a full Usage window and a full
Background work window: ledger charges of every size the cost format knows, a held message, and jobs in a throwaway journey database.

    KALMEX_SEED_TOKEN=<the signed-in person's access token> python tools/journeys/seed_usage.py <workspace id>
"""
from __future__ import annotations

import base64
import json
import os
import sys
import uuid
from contextlib import contextmanager


import psycopg

CHARGES = [  # feature (as the meter writes it), specialist, model, cost (None: still reserved), basis
    ('request:POST /brain/v2/chats/x/requests', 'conversation', 'claude-opus-5-5', 0.0056, 'measured'),
    ('router:chat', 'conversation', 'claude-opus-5-5', 0.04, 'measured'),      # a second meter key for "Chat"
    ('research', 'researcher', 'claude-sonnet-5-5', 12.5, 'measured'),
    ('agent_report', 'analyst', 'gpt-6.1-sol', 0.0421, 'estimated'),
    ('speech', 'voice', 'claude-haiku-5-5', 0.00004, 'measured'),
    ('weekly_report', 'analyst', 'claude-opus-5-5', 1234.5678, 'measured'),
    ('platform:ai_model_lists', 'system', 'gemini-3-pro', None, ''),
]

# the work of the new chat: (title, kind, what the engine did, the work's settled charge or None)
WORK = [
    ('Find bakery suppliers near Haifa', 'quick', 'running', 0.0312),
    ('Summarise the supplier e-mails of the week', 'quick', 'done', 0.2875),
    ('Compare this month\'s tile sales with last month', 'quick', 'failed', None),
    ('Draft the spring newsletter', 'long', 'stopped', None),
]


def claims_of(token: str) -> dict:
    """The access token's claims, as the data API hands them to the database (the stack signed them itself)."""
    body = token.split('.')[1]
    return json.loads(base64.urlsafe_b64decode(body + '=' * (-len(body) % 4)))


@contextmanager
def as_person(c, claims: dict, ws: str):
    with c.transaction():
        c.execute('set local role authenticated')
        c.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(claims),))
        c.execute("select set_config('request.headers', %s, true)", (json.dumps({'x-kalmex-workspace': ws}),))
        yield c


def call(c, fn: str, *args):
    return c.execute(f"select public.{fn}({', '.join(['%s'] * len(args))})",
                     [json.dumps(a) if isinstance(a, (dict, list)) else a for a in args]).fetchone()[0]


def seed_work(c, ws: str, claims: dict) -> dict:
    """The work of WORK in the newest chat of the person `claims` names (the chat the journey is in, so the screen it
    resumes stays the same), else in a new chat of theirs: {title: (work item id, chat id)}."""
    with as_person(c, claims, ws):
        newest = c.execute('select id from public.kalmex_chat_sessions where user_id = %s order by created_at desc '
                           'limit 1', (ws,)).fetchone()
        cid = str(newest[0]) if newest else str(uuid.uuid4())
        if not newest:
            c.execute('insert into public.kalmex_chat_sessions (id, user_id) values (%s, %s)', (cid, ws))
    out = {}
    for title, kind, state, cost in WORK:
        rid = str(uuid.uuid4())
        with as_person(c, claims, ws):
            call(c, 'kalmex_request_begin', ws, cid, rid, f'Please do this: {title}', None, None)
            who = c.execute('select kalmex_private.signed_in_person()').fetchone()[0]
        wid = str(uuid.uuid4())
        c.execute('insert into public.kalmex_mind_jobs '
                  '(id, user_id, conversation_id, author_id, request_id, title, goal, state, cost_usd) '
                  'values (%s,%s,%s,%s,%s,%s,%s,%s,%s)', (wid, ws, cid, who, rid, title, title, state, cost or 0))
        out[title] = (wid, cid)
    return out


def main(argv: list[str]) -> int:
    if len(argv) != 1 or argv[0].startswith('-'):
        print(__doc__)
        return 0 if argv == ['--help'] else 2
    ws = argv[0]
    dsn = os.environ['KALMEX_DSN']
    claims = claims_of(os.environ['KALMEX_SEED_TOKEN'])
    with psycopg.connect(dsn, autocommit=True) as c:
        work = seed_work(c, ws, claims)
        for feature, specialist, model, cost, basis in CHARGES:
            provider = model.split('-')[0].replace('claude', 'anthropic').replace('gpt', 'openai').replace('gemini', 'google')
            c.execute('insert into public.kalmex_usage_ledger (id, user_id, provider, model, feature, specialist, build, '
                      'status, basis, estimate_usd, cost_usd, settled_at) values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, '
                      'case when %s::numeric is null then null else now() end)',
                      (str(uuid.uuid4()), ws, provider, model, feature, specialist, '',
                       'reserved' if cost is None else 'settled', basis, cost if cost is not None else 0.5, cost, cost))
        c.execute("insert into public.kalmex_outbox (user_id, channel, payload, release_at) values "
                  "(%s, 'email', %s, now() + interval '8 hours')", (ws, json.dumps({'text': 'Your weekly report is ready'})))
    print(json.dumps({title: wid for title, (wid, _) in work.items()}))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
