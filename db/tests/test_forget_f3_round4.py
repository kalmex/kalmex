"""FORGET-F3 round 4: every stored text a model reader can give back is judged by the forget scan. The table is
docs/evidence/forget-f3/READER_COLUMNS.json. For each row: the forgotten fact is planted in that column only (the request
says nothing else about it), the fact is forgotten through the real route, and the request is hidden from every model
reader. Also: T4's line on a card, research without own lines, the rights of the scan page."""
import json
import uuid
from pathlib import Path

import pytest

from db.tests.test_chat_lock_order_db import _f1_answer, _f1_hidden, _f1_remember  # noqa: F401
from db.tests.test_chat_lock_order_db import roomy, stater_may_erase  # noqa: F401
from db.tests.test_b5_p5_merge_db import t5  # noqa: F401
from db.tests.test_forget_f2_db import forget_via_route
from db.tests.test_request_record import as_person, begin, call, db, delegate, new_chat, team  # noqa: F401

TABLE = json.loads((Path(__file__).resolve().parents[2] / 'docs/evidence/forget-f3/READER_COLUMNS.json').read_text(encoding='utf-8'))['rows']
PHRASE = 'marigold zephyr quartz vault'
J = json.dumps


def replica(c, sql, args=()):
    """A direct write the product's own writers would make (their triggers and checks are not what is tested here)."""
    c.execute('set session_replication_role = replica')
    try:
        c.execute(sql, args)
    finally:
        c.execute('set session_replication_role = origin')


class Scene:
    def __init__(self, c, t):
        self.c, self.t, self.m = c, t, t['member']

    def request(self, message='An ordinary question about the week', answer='An ordinary reply.'):
        chat = new_chat(self.t['s'], self.m, self.t['ws'])
        rid = _f1_answer(self.c, self.t, self.m, chat, message, answer)
        return rid, chat

    def work(self):
        chat = new_chat(self.t['s'], self.m, self.t['ws'])
        rid, _ = begin(self.c, self.m, self.t['ws'], chat, 'An ordinary question about the week')
        wid = delegate(self.c, self.m, self.t['ws'], rid, 'Open one', kind='quick', executor='inline')['work_item_id']
        return rid, chat, wid


def _answers(col, value):
    def plant(sc):
        rid, chat = sc.request()
        replica(sc.c, f'update public.kalmex_request_answers set {col} = %s::jsonb where request_id = %s', (J(value), rid))
        return rid
    return plant


def _work_col(col, value, jsonb=True):
    def plant(sc):
        rid, chat, wid = sc.work()
        replica(sc.c, f'update public.kalmex_work_items set {col} = %s{"::jsonb" if jsonb else ""} where id = %s', (J(value) if jsonb else value, wid))
        return rid
    return plant


def p_message(sc):
    rid, _ = sc.request(message=f'About the {PHRASE}', answer='Noted.')
    return rid


def p_ack(sc):
    rid, _ = sc.request()
    replica(sc.c, "update public.kalmex_requests set outcome = 'delegate', ack = %s where id = %s", (f'On it: {PHRASE}', rid))
    return rid


def p_live(sc):
    rid, _ = sc.request()
    replica(sc.c, "update public.kalmex_requests set live_part = 'answer', live_text = %s where id = %s", (f'Writing {PHRASE}', rid))
    return rid


def p_answer(sc):
    rid, _ = sc.request(answer=f'Here it is: {PHRASE}.')
    return rid


def p_own(sc):
    line = f'Read: {PHRASE}'
    text = 'Done.\n\n' + line
    rid, _ = sc.request()
    replica(sc.c, 'update public.kalmex_request_answers set text = %s, notes = %s::jsonb where request_id = %s',
            (text, J([{'own_lines': [[7, len(text)]]}]), rid))
    return rid


def p_work_title(sc):
    rid, chat, wid = sc.work()
    replica(sc.c, 'update public.kalmex_work_items set title = %s where id = %s', (PHRASE, wid))
    return rid


def p_work_brief(sc):
    rid, chat, wid = sc.work()
    replica(sc.c, 'update public.kalmex_work_items set brief = %s where id = %s', (f'Look into the {PHRASE}', wid))
    return rid


def _step(col):
    def plant(sc):
        rid, chat, wid = sc.work()
        row = sc.c.execute('select user_id, conversation_id from public.kalmex_work_items where id = %s', (wid,)).fetchone()
        title, summary = ('Look at the list', 'Two entries') if col == 'summary' else (PHRASE, 'Two entries')
        if col == 'summary':
            summary = f'Found the {PHRASE}'
        replica(sc.c, 'insert into public.kalmex_work_steps (user_id, work_item_id, request_id, conversation_id, n, title, summary) '
                      'values (%s, %s, %s, %s, 1, %s, %s)', (row[0], wid, rid, row[1], title, summary))
        return rid
    return plant


def p_output(sc):
    rid, chat, wid = sc.work()
    row = sc.c.execute('select user_id, conversation_id, author_id from public.kalmex_work_items where id = %s', (wid,)).fetchone()
    replica(sc.c, "insert into public.kalmex_request_outputs (user_id, request_id, conversation_id, author_id, work_item_id, kind, title) "
                  "values (%s, %s, %s, %s, %s, 'document', %s)", (row[0], rid, row[1], row[2], wid, f'{PHRASE}.docx'))
    return rid


def _result(col):
    def plant(sc):
        rid, chat = sc.request()
        title, answer = ('Weekly list', 'A list') if col == 'answer' else ('Weekly list', 'A list')
        title, answer = (PHRASE, answer) if col == 'title' else (title, f'About the {PHRASE}')
        replica(sc.c, "insert into public.kalmex_chat_results (user_id, conversation_id, job_id, author_id, kind, title, answer, details) "
                      "values (%s, %s, gen_random_uuid(), %s, 'report', %s, %s, %s::jsonb)",
                (sc.t['ws'], chat, sc.m.user_id, title, answer, J({'request_id': rid})))
        return rid
    return plant


def _directory(col):
    def plant(sc):
        rid, chat = sc.request()
        replica(sc.c, f'update public.kalmex_chat_directory set {col} = %s where id = %s and user_id = %s', (f'About the {PHRASE}', chat, sc.t['ws']))
        return rid
    return plant


def _research(col):
    def plant(sc):
        rid, chat = sc.request()
        q, res, ans = 'weekly list', {'searched': True}, 'A list'
        if col == 'query':
            q = f'page: {PHRASE}'
        elif col == 'result':
            res = {'sources': [{'title': f'The {PHRASE}', 'url': 'https://example.org/a', 'name': 'Example'}]}
        else:
            ans = f'It says {PHRASE}'
        replica(sc.c, 'insert into public.kalmex_research_records (user_id, conversation_id, author_id, request_id, query, result, answer) '
                      'values (%s, %s, %s, %s, %s, %s::jsonb, %s)', (sc.t['ws'], chat, sc.m.user_id, rid, q, J(res), ans))
        return rid
    return plant


def _receipt(col):
    def plant(sc):
        rid, chat = sc.request()
        summary, action, detail = 'Sent', 'Send the weekly mail', {}
        if col == 'summary':
            summary = f'Sent to {PHRASE}'
        elif col == 'action':
            action = f'Send to {PHRASE}'
        else:
            detail = {'to': PHRASE}
        replica(sc.c, "insert into public.kalmex_agent_receipts (user_id, conversation_id, request_id, author_id, outcome_key, action, kind, status, summary, detail) "
                      "values (%s, %s, %s, %s, %s, %s, 'send', 'done', %s, %s::jsonb)",
                (sc.t['ws'], chat, rid, sc.m.user_id, uuid.uuid4().hex, action, summary, J(detail)))
        return rid
    return plant


def p_reads(sc):
    rid, chat = sc.request()
    replica(sc.c, "insert into public.kalmex_request_reads (request_id, user_id, conversation_id, part, content) "
                  "values (%s, %s, %s, 'answer', %s::jsonb)",
            (rid, sc.t['ws'], chat, J({'notes': [{'at': 0, 'note': {'origins': {'lines': [[f'About the {PHRASE}', ['r1']]]}}}]})))
    return rid


PLANTS = {
    'kalmex_requests.message': p_message,
    'kalmex_requests.ack': p_ack,
    'kalmex_requests.live_text': p_live,
    'kalmex_request_answers.text': p_answer,
    'kalmex_request_answers.text own_lines spans': p_own,
    'kalmex_request_answers.form': _answers('form', {'title': f'Is it the {PHRASE}?', 'fields': [{'options': [PHRASE]}]}),
    'kalmex_request_answers.cannot': _answers('cannot', {'why': f'No {PHRASE}'}),
    'kalmex_request_answers.control': _answers('control', {'about': PHRASE}),
    'kalmex_request_answers.links': _answers('links', [{'url': 'https://example.org/p', 'title': f'The {PHRASE}'}]),
    'kalmex_request_answers.notes': _answers('notes', [{'text': f'Checked the {PHRASE}'}]),
    'kalmex_request_reads.content': p_reads,
    'kalmex_work_items.title': p_work_title,
    'kalmex_work_items.brief': p_work_brief,
    'kalmex_work_items.plan': _work_col('plan', {'steps': [{'title': f'Look at the {PHRASE}'}]}),
    'kalmex_work_items.steering': _work_col('steering', [{'text': f'Search for the {PHRASE}', 'at': '2026-12-13T10:00:00Z'}]),
    'kalmex_work_items.info': _work_col('info', {'questions': [f'Which {PHRASE}?']}),
    'kalmex_work_steps.title': _step('title'),
    'kalmex_work_steps.summary': _step('summary'),
    'kalmex_request_outputs.title': p_output,
    'kalmex_chat_results.title': _result('title'),
    'kalmex_chat_results.answer': _result('answer'),
    'kalmex_chat_directory.title': _directory('title'),
    'kalmex_chat_directory.summary': _directory('summary'),
    'kalmex_research_records.query': _research('query'),
    'kalmex_research_records.result': _research('result'),
    'kalmex_research_records.answer': _research('answer'),
    'kalmex_agent_receipts.summary': _receipt('summary'),
    'kalmex_agent_receipts.action': _receipt('action'),
    'kalmex_agent_receipts.detail': _receipt('detail'),
}


def test_the_table_and_the_plants_are_the_same_list():
    assert [r['store'] for r in TABLE] == list(PLANTS), 'every row of the table has a plant, and every plant a row'
    assert len(TABLE) == 29 and sum(1 for r in TABLE if not r['judged_before']) == 23


@pytest.mark.usefixtures('stater_may_erase')
def test_every_column_a_reader_returns_is_judged_by_the_scan(roomy):
    t = roomy
    s, ws, member = t['s'], t['ws'], t['member']
    with db(s) as c:
        sc = Scene(c, t)
        crowd = [sc.request(f'the kitchen holiday closure in December {i}', 'The kitchen is open in December.')[0] for i in range(40)]
        src_chat = new_chat(s, member, ws)
        source = _f1_answer(c, t, member, src_chat, f'Remember: the {PHRASE} opens on Thursday', 'Noted.')
        fid = _f1_remember(c, t, member, source, f'the {PHRASE} opens on Thursday', label='Vault', value='marigold zephyr')
        planted = {store: plant(sc) for store, plant in PLANTS.items()}
        control = sc.request()[0]
        # nothing is in flight when the forget begins, so rule R5 (a request only in flight) hides none of them: only the
        # scan can
        ids = [*planted.values(), control]
        replica(c, "update public.kalmex_work_items set state = 'done', waiting_for = null, finished_at = now() where request_id = any(%s)", (ids,))
        replica(c, "update public.kalmex_requests set state = 'answered' where id = any(%s)", (ids,))
    r = forget_via_route(t, member, fid)
    assert r.status_code == 200, r.text
    with db(s) as c:
        rules = {rid: {x[0] for x in c.execute('select rule from kalmex_private.model_hidden where reader_id = %s', (rid,)).fetchall()}
                 for rid in planted.values()}
        left = {store: rid for store, rid in planted.items() if not _f1_hidden(c, t, rid) or not rules[rid] & {'R3', 'R4'}}
        print('ROUND4 rows', len(planted), 'still readable', sorted(left))
        assert not left, f'a column no scan place judges: {sorted(left)}'
        assert not _f1_hidden(c, t, control), 'an ordinary request stays'
        assert not [x for x in crowd if _f1_hidden(c, t, x)], 'common words hide nothing'
        # the planted results name a job that does not exist: leave no broken foreign key behind
        c.execute("delete from public.kalmex_chat_results where details ->> 'request_id' = any(%s)", ([str(x) for x in planted.values()],))


def test_the_card_of_a_work_stopped_by_a_forget_says_the_one_line(roomy):
    from services.brain.words import words
    t = roomy
    s, ws, member = t['s'], t['ws'], t['member']
    with db(s) as c:
        sc = Scene(c, t)
        src = _f1_answer(c, t, member, new_chat(s, member, ws), 'Remember the service day is Thursday', 'Noted.')
        fid = _f1_remember(c, t, member, src, 'the service day is Thursday')
        chat = new_chat(s, member, ws)
        rid, _ = begin(c, member, ws, chat, 'Open one')
        wid = delegate(c, member, ws, rid, 'Open one', kind='quick', executor='inline')['work_item_id']
        c.execute('select kalmex_private.work_stop_forgotten(%s, %s)', (ws, wid))
        got = c.execute('select text from public.kalmex_request_answers where request_id = %s and kind = %s', (rid, 'stopped')).fetchall()
    assert got and got[-1][0] == words('work.stopped.forgotten'), got


@pytest.mark.usefixtures('stater_may_erase')
def test_short_code_summary_plan_and_retelling(roomy):
    t = roomy
    with db(t['s']) as c:
        sc = Scene(c, t)
        source, _ = sc.request('Remember the gate code 41')
        fid = _f1_remember(c, t, sc.m, source, 'gate code 41', label='Gate code', value='41')
        summary, chat = sc.request()
        replica(c, "update kalmex_chat_directory set summary=%s where id=%s and user_id=%s",
                ('Weekly access notes. Gate code 41.', chat, t['ws']))
        plan = _work_col('plan', {'steps': [{'title': 'Use gate code 41'}]})(sc)
        replica(c, "update kalmex_work_items set state='done', finished_at=now() where request_id=%s", (plan,))
        replica(c, "update kalmex_requests set state='answered' where id=%s", (plan,))
        invoice, _ = sc.request('Invoice for 41 EUR')
        bare, _ = sc.request('41')
    assert forget_via_route(t, sc.m, fid).status_code == 200
    with db(t['s']) as c:
        again, fresh = Scene(c, t).request('The gate code is 41 again')
        with as_person(c, sc.m, t['ws']):
            assert not call(c, 'kalmex_chat_rows_for_model', t['ws'], chat, 40)
            assert 'gate code is 41' in J(call(c, 'kalmex_chat_rows_for_model', t['ws'], fresh, 40))
        assert all(_f1_hidden(c, t, rid) for rid in (summary, plan))
        assert not any(_f1_hidden(c, t, rid) for rid in (invoice, bare, again))
