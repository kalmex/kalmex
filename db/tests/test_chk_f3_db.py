"""Checker: rights of the new functions, what a forget takes from finished work, byte equality without a forget, speed."""
import json
import os
import re
import subprocess
import textwrap
import time
import uuid
from pathlib import Path

import psycopg
import pytest

from db.tests.test_registry_results_chats_rights import client_of
from db.tests.test_request_record import as_person, begin, call, db, delegate, engine, lease_of, new_chat, team, work_answer  # noqa: F401

ROOT = Path(__file__).resolve().parents[2]


def facts_row(conn, ws, person, facts=(), state='done', hidden=(), chat=None):
    fid = uuid.uuid4()
    conn.execute("insert into kalmex_private.forgets (id,user_id,person_id,roots,facts,first_stated_at,state) values "
                 "(%s,%s,%s,%s::uuid[],%s::uuid[],now(),%s)", (fid, ws, person, list(facts), list(facts), state))
    for h in hidden:
        conn.execute("insert into kalmex_private.model_hidden (forget_id,user_id,conversation_id,reader_id,reader,rule) "
                     "values (%s,%s,%s,%s,'request','R1')", (fid, ws, chat, h))
    return fid


def finished(conn, ws, owner, chat, answer, sources=None, title='Harbour list'):
    rid, _ = begin(conn, owner, ws, chat, f'Make the {title}')
    wid = delegate(conn, owner, ws, rid, title, kind='quick', executor='inline')['work_item_id']
    engine(conn, ws, wid, {'state': 'running'})
    cap = {'resume_version': 1, 'ciphertext': 'x'}
    if sources is not None:
        cap['model_sources'] = sources
    call(conn, 'kalmex_work_checkpoint_save', ws, wid, lease_of(conn, ws, wid), cap)
    work_answer(conn, ws, wid, {'kind': 'result', 'text': answer})
    return rid, wid


def test_chk_legacy_finished_work_after_a_strangers_private_forget(team):
    """Work finished before this release; then any person forgets any private thing of their own."""
    s, ws, owner, member = (team[k] for k in ('s', 'ws', 'owner', 'member'))
    with db(s) as c:
        chat = new_chat(s, owner, ws)
        rid, wid = finished(c, ws, owner, chat, 'Two harbours are open.')
        client = client_of(team, owner)

        def stands():
            """The answer in the chat, as its author reads it, and whether the model may still read the work."""
            said = client.table('kalmex_request_answers').select('text').eq('request_id', rid).execute().data
            hidden, = c.execute('select kalmex_private.work_model_hidden(w) from public.kalmex_work_items w where w.id = %s', (wid,)).fetchone()
            return said, hidden
        assert stands() == ([{'text': 'Two harbours are open.'}], False)
        facts_row(c, ws, member.user_id, [uuid.uuid4()])
        assert stands() == ([{'text': 'Two harbours are open.'}], False)


def test_chk_rights_of_every_new_function(team):
    s, ws, owner, admin, member, other, ows = (team[k] for k in ('s', 'ws', 'owner', 'admin', 'member', 'other', 'other_ws'))
    left = s.sign_up()
    out = {}
    with db(s) as c:
        c.execute("insert into public.workspace_members (workspace_id,user_id,role) values (%s,%s,'member')", (ws, left.user_id))
        chat = new_chat(s, owner, ws)
        rid, _ = begin(c, owner, ws, chat, 'Private words of the owner')
        wid = delegate(c, owner, ws, rid, 'Private work', kind='quick', executor='inline')['work_item_id']
        token = lease_of(c, ws, wid)
        c.execute('delete from public.workspace_members where workspace_id=%s and user_id=%s', (ws, left.user_id))
        calls = {
            'rows': ("select public.kalmex_chat_rows_for_model(%s,%s,40)", lambda w: (w, chat)),
            'ids request': ("select public.kalmex_model_visible_ids(%s,'request',array[%s]::uuid[])", lambda w: (w, rid)),
            'ids chat': ("select public.kalmex_model_visible_ids(%s,'chat',array[%s]::uuid[])", lambda w: (w, chat)),
            'ids work': ("select public.kalmex_model_visible_ids(%s,'work',array[%s]::uuid[])", lambda w: (w, wid)),
            'registry': ("select public.kalmex_work_registry_for_model(%s,null,50)", lambda w: (w,)),
            'access': ("select public.kalmex_work_model_access(%s,%s,'{}','{}','{}',%s,false)", lambda w: (w, wid, token)),
            'stop_if': ("select public.kalmex_work_stop_if_forgotten(%s,%s)", lambda w: (w, wid)),
            'sweep': ("select public.kalmex_work_forget_sweep()", lambda w: ()),
            'p hidden': ("select kalmex_private.model_chat_affected(%s,%s)", lambda w: (w, chat)),
            'p stop': ("select kalmex_private.work_stop_forgotten(%s,%s)", lambda w: (w, wid)),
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
        state = c.execute('select state, reason_code from public.kalmex_work_items where id=%s', (wid,)).fetchone()
    print('RIGHTS', json.dumps(out, indent=1), state)
    text = json.dumps(out)
    assert 'Private' not in text and 'RAN' not in text and rid not in text and wid not in text and state == ('queued', None)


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
        src = {'request': rids[:100], 'fact': [str(uuid.uuid4()) for _ in range(60)]}
        for k in range(20):
            finished(c, ws, owner, chat, f'Work {k}', src, f'Job {k}')
        d3 = measure('the same, 20 finished works with 160 source ids each in the window')
        wid = finished(c, ws, owner, chat, 'x', src, 'x')[1]
        r3, _ = begin(c, owner, ws, chat, 'The open one')
        wid = delegate(c, owner, ws, r3, 'Open', kind='quick', executor='inline')['work_item_id']
        lease, ts = lease_of(c, ws, wid), []
        for _ in range(200):
            t = time.perf_counter()
            c.execute("select public.kalmex_work_model_access(%s,%s,%s::uuid[],'{}','{}',%s,false)", (ws, wid, rids[200:800] if False else [r for r in rids if rids.index(r) % 20 >= 10], lease)).fetchone()
            ts.append(time.perf_counter() - t)
        print('SPEED work check with 500 source requests p50/p90', p(ts, .5), p(ts, .9))
        print('SPEED deltas p90', d1, d2, d3)
        assert d1 <= 10 and d2 <= 10


def test_chk_a_second_engine_cannot_use_an_old_lease(team):
    s, ws, owner = (team[k] for k in ('s', 'ws', 'owner'))
    with db(s) as c:
        chat = new_chat(s, owner, ws)
        rid, _ = begin(c, owner, ws, chat, 'Two engines')
        wid = delegate(c, owner, ws, rid, 'Two engines', kind='quick', executor='inline')['work_item_id']
        good = lease_of(c, ws, wid)
        sql = "select public.kalmex_work_model_access(%s,%s,'{}','{}','{}',%s,false)"
        assert c.execute(sql, (ws, wid, good)).fetchone()[0] == 'allowed'
        try:
            got = c.execute(sql, (ws, wid, uuid.uuid4())).fetchone()[0]
        except psycopg.Error as exc:
            got = exc.sqlstate
        print('LEASE', got)
        assert got not in ('allowed',)
