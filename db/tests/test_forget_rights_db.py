"""Checker: rights of the functions that read for the model, an answer after a stranger's forget, speed."""
import json
import os
import subprocess
import textwrap
import time
import uuid
from pathlib import Path

import psycopg
import pytest

from db.tests.test_registry_results_chats_rights import client_of
from db.tests.test_request_record import as_person, begin, call, db, new_chat, team  # noqa: F401

ROOT = Path(__file__).resolve().parents[2]


def facts_row(conn, ws, person, facts=(), state='done', hidden=(), chat=None, rule='R1'):
    fid = uuid.uuid4()
    conn.execute("insert into kalmex_private.forgets (id,user_id,person_id,roots,facts,first_stated_at,state) values "
                 "(%s,%s,%s,%s::uuid[],%s::uuid[],now(),%s)", (fid, ws, person, list(facts), list(facts), state))
    for h in hidden:
        conn.execute("insert into kalmex_private.model_hidden (forget_id,user_id,conversation_id,reader_id,reader,rule) "
                     "values (%s,%s,%s,%s,'request',%s)", (fid, ws, chat, h, rule))
    return fid


def answered(conn, ws, person, chat, answer, message='Make the harbour list'):
    rid, _ = begin(conn, person, ws, chat, message)
    with as_person(conn, person, ws):
        call(conn, 'kalmex_request_answer', ws, rid, {'kind': 'answer', 'text': answer})
    return rid


def test_chk_an_answer_after_a_strangers_private_forget(team):
    """A message was answered; then another person forgets a private thing of their own."""
    from services.brain.model_feed import chat_rows
    s, ws, owner, member = (team[k] for k in ('s', 'ws', 'owner', 'member'))
    with db(s) as c:
        chat = new_chat(s, owner, ws)
        rid = answered(c, ws, owner, chat, 'Two harbours are open.')
        client = client_of(team, owner)

        def stands():
            """The answer in the chat, as its author reads it, and what the model may still read of the chat."""
            said = client.table('kalmex_request_answers').select('text').eq('request_id', rid).execute().data
            return said, json.dumps(chat_rows(client, ws, chat, 40), sort_keys=True, default=str)
        before = stands()
        assert before[0] == [{'text': 'Two harbours are open.'}] and 'Two harbours are open.' in before[1]
        facts_row(c, ws, member.user_id, [uuid.uuid4()])
        assert stands() == before


def test_chk_rights_of_every_new_function(team):
    s, ws, owner, admin, member, other, ows = (team[k] for k in ('s', 'ws', 'owner', 'admin', 'member', 'other', 'other_ws'))
    left = s.sign_up()
    out = {}
    with db(s) as c:
        c.execute("insert into public.workspace_members (workspace_id,user_id,role) values (%s,%s,'member')", (ws, left.user_id))
        chat = new_chat(s, owner, ws)
        rid, _ = begin(c, owner, ws, chat, 'Private words of the owner')
        c.execute('delete from public.workspace_members where workspace_id=%s and user_id=%s', (ws, left.user_id))
        calls = {
            'rows': ("select public.kalmex_chat_rows_for_model(%s,%s,40,null,null)", lambda w: (w, chat)),
            'ids request': ("select public.kalmex_model_visible_ids(%s,'request',array[%s]::uuid[])", lambda w: (w, rid)),
            'ids chat': ("select public.kalmex_model_visible_ids(%s,'chat',array[%s]::uuid[])", lambda w: (w, chat)),
            'ids turn': ("select public.kalmex_model_visible_ids(%s,'turn',array[%s]::uuid[])", lambda w: (w, rid)),
            'p hidden': ("select kalmex_private.model_chat_affected(%s,%s)", lambda w: (w, chat)),
            'p request': ("select kalmex_private.model_request_hidden(%s,%s)", lambda w: (w, rid)),
        }
        who = {'admin': (admin, ws), 'member': (member, ws), 'other business': (other, ows),
               'other naming ours': (other, ws), 'left': (left, ws)}
        for p, (person, w) in who.items():
            for name, (sql, args) in calls.items():
                try:
                    with as_person(c, person, w):
                        got = c.execute(sql, args(w)).fetchone()[0]
                    out[f'{p}: {name}'] = json.dumps(got, default=str)[:110]
                except psycopg.Error as exc:
                    out[f'{p}: {name}'] = exc.sqlstate
        for name, (sql, args) in calls.items():
            try:
                with c.transaction():
                    c.execute('set local role anon')
                    c.execute(sql, args(ws))
                out[f'anon: {name}'] = 'RAN'
            except psycopg.Error as exc:
                out[f'anon: {name}'] = exc.sqlstate
    print('RIGHTS', json.dumps(out, indent=1))
    text = json.dumps(out)
    assert 'Private' not in text and 'RAN' not in text and rid not in text and chat not in text


def old_chat_rows():
    """DbRecord.chat_rows as it was before the whole chat is read, from git: the newest 40."""
    from services.brain import record
    got = subprocess.run(['git', 'show', '328670d55:backend/services/brain/record.py'], cwd=ROOT, capture_output=True,
                         text=True, encoding='utf-8')
    if got.returncode:
        pytest.skip('compares with the code from before the first public version, which this copy does not have')
    src = got.stdout
    i = src.index('    def chat_rows(self, limit: int = 40)')
    body = src[i:src.index('    def answer_of', i)]
    ns = dict(vars(record))
    exec(textwrap.dedent(body), ns)
    return ns['chat_rows']


@pytest.mark.skipif(not os.environ.get('CHK_SPEED'), reason='speed: on a quiet machine')
def test_chk_speed_of_the_history_read(team):
    from services.brain.record import DbRecord
    s, ws, owner = (team[k] for k in ('s', 'ws', 'owner'))
    old, client = old_chat_rows(), client_of(team, owner)

    def p(xs, q):
        return round(sorted(xs)[int(len(xs) * q) - 1] * 1000, 1)
    with db(s) as c:
        chat = new_chat(s, owner, ws)
        rids = []
        for k in range(1000):
            rid, _ = begin(c, owner, ws, chat, f'Message {k} ' + 'words ' * 30)
            rids.append(rid)
            with as_person(c, owner, ws):
                call(c, 'kalmex_request_answer', ws, rid, {'kind': 'answer', 'text': f'Answer {k} ' + 'words ' * 120})
        rec = DbRecord(client, ws, chat)

        def measure(name):
            c.execute('analyze')
            [old(rec) or rec.chat_rows() for _ in range(10)]
            ta, tb = [], []
            for _ in range(200):
                t = time.perf_counter(); old(rec); ta.append(time.perf_counter() - t)
                t = time.perf_counter(); rec.chat_rows(); tb.append(time.perf_counter() - t)
            print('SPEED', name, {'before p50/p90': (p(ta, .5), p(ta, .9)), 'after p50/p90': (p(tb, .5), p(tb, .9))})
            return p(tb, .9) - p(ta, .9)
        d1 = measure('1000 requests, no forget')
        for g in range(40):
            facts_row(c, ws, owner.user_id, [uuid.uuid4()], 'done', rids[g * 20:g * 20 + 10], chat)
        d2 = measure('1000 requests, 40 forgets, 400 hidden rows')
        print('SPEED deltas p90', d1, d2)
        assert d1 <= 10 and d2 <= 10
