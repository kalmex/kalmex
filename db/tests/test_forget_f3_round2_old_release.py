"""Second checker, part c: the release that runs today (core-dev's statements) on the new database."""
import json
import uuid

import psycopg

from db.tests.test_chk_f3_db import facts_row, finished
from db.tests.test_chat_lock_order_db import as_server
from db.tests.test_request_record import as_person, begin, call, db, delegate, engine, lease_of, new_chat, team  # noqa: F401


def test_old_research_writer_and_reader_still_work(team):
    s, ws, owner = (team[k] for k in ('s', 'ws', 'owner'))
    with db(s) as c:
        chat = new_chat(s, owner, ws)
        rid, _ = begin(c, owner, ws, chat, 'Old writer')
        with as_server(c, ws):
            got = call(c, 'kalmex_agent_receipt_record', ws, chat, rid, None, None, 'research', {
                'kind': 'private_research', 'query': 'q', 'sources': {'searched': True}, 'answer': 'OLD-WRITER'})
        with as_person(c, owner, ws):
            rows = c.execute('select answer, request_id from public.kalmex_chat_research_list(%s)', (ws,)).fetchall()
            new = c.execute('select answer from public.kalmex_chat_research_for_model(%s)', (ws,)).fetchall()
        print('OLDR', got, rows, new)
        assert ('OLD-WRITER', None) in rows and ('OLD-WRITER',) in new


def test_old_release_notes_and_open_work_after_a_forget(team):
    """Open work of the release before (plan and checkpoint without a list), a forget, then the old engine's own writes."""
    s, ws, owner, member = (team[k] for k in ('s', 'ws', 'owner', 'member'))
    out = {}
    with db(s) as c:
        chat = new_chat(s, owner, ws)
        for kind in ('queued', 'running'):
            rid, _ = begin(c, owner, ws, chat, f'Open {kind}')
            wid = delegate(c, owner, ws, rid, 'Open', kind='quick', executor='inline')['work_item_id']
            if kind == 'running':
                engine(c, ws, wid, {'state': 'running'})
                call(c, 'kalmex_work_checkpoint_save', ws, wid, lease_of(c, ws, wid), {'resume_version': 1, 'ciphertext': 'x'})
            facts_row(c, ws, member.user_id, [uuid.uuid4()])            # a colleague's private forget
            c.execute("insert into kalmex_private.forgets (user_id,person_id,roots,facts,first_stated_at,state) values (%s,%s,'{}','{}',now(),'done')", (ws, member.user_id))
            tok = lease_of(c, ws, wid)
            try:
                with c.transaction():
                    engine(c, ws, wid, {'state': 'running'}) if kind == 'queued' else call(c, 'kalmex_work_checkpoint_save', ws, wid, tok, {'resume_version': 1, 'ciphertext': 'y'})
                    out[kind + ' write'] = 'ok'
            except psycopg.Error as e:
                out[kind + ' write'] = (e.sqlstate, e.diag.message_hint)
            out[kind + ' judged'] = c.execute('select kalmex_private.work_model_hidden(w) from public.kalmex_work_items w where id=%s', (wid,)).fetchone()[0]
    print('OLDW', json.dumps(out))
