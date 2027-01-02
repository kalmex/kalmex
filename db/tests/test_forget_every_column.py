"""Every stored text a model reader can give back is judged by the forget scan.
For each such column: the forgotten fact is planted in that column only (the request
says nothing else about it), the fact is forgotten through the real route, and the request is hidden from every model
reader. Also: a short code, and the fact said again afterwards."""
import json
import uuid
from pathlib import Path

import pytest

from db.tests.test_chat_lock_order_db import _f1_answer, _f1_hidden, _f1_remember  # noqa: F401
from db.tests.test_chat_lock_order_db import stater_may_erase  # noqa: F401
from db.tests.message_writer import t5  # noqa: F401
from db.tests.test_forget_scan_db import forget_via_route
from db.tests.test_request_record import as_person, call, db, new_chat, team  # noqa: F401

TABLE = json.loads((Path(__file__).resolve().parents[2] / 'docs/contracts/forget/READER_COLUMNS.json').read_text(encoding='utf-8'))['rows']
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


def _answers(col, value):
    def plant(sc):
        rid, chat = sc.request()
        replica(sc.c, f'update public.kalmex_request_answers set {col} = %s::jsonb where request_id = %s', (J(value), rid))
        return rid
    return plant


def p_message(sc):
    rid, _ = sc.request(message=f'About the {PHRASE}', answer='Noted.')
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


def p_output(sc):
    rid, chat = sc.request()
    replica(sc.c, "insert into public.kalmex_request_outputs (user_id, request_id, conversation_id, author_id, kind, title) "
                  "values (%s, %s, %s, %s, 'document', %s)", (sc.t['ws'], rid, chat, sc.m.user_id, f'{PHRASE}.docx'))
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
    'kalmex_requests.live_text': p_live,
    'kalmex_request_answers.text': p_answer,
    'kalmex_request_answers.text own_lines spans': p_own,
    'kalmex_request_answers.form': _answers('form', {'title': f'Is it the {PHRASE}?', 'fields': [{'options': [PHRASE]}]}),
    'kalmex_request_answers.cannot': _answers('cannot', {'why': f'No {PHRASE}'}),
    'kalmex_request_answers.links': _answers('links', [{'url': 'https://example.org/p', 'title': f'The {PHRASE}'}]),
    'kalmex_request_answers.notes': _answers('notes', [{'text': f'Checked the {PHRASE}'}]),
    'kalmex_request_reads.content': p_reads,
    'kalmex_request_outputs.title': p_output,
    'kalmex_chat_results.title': _result('title'),
    'kalmex_chat_results.answer': _result('answer'),
    'kalmex_chat_directory.title': _directory('title'),
    'kalmex_agent_receipts.summary': _receipt('summary'),
    'kalmex_agent_receipts.action': _receipt('action'),
    'kalmex_agent_receipts.detail': _receipt('detail'),
}


def test_the_table_and_the_plants_are_the_same_list():
    assert [r['store'] for r in TABLE] == list(PLANTS), 'every row of the table has a plant, and every plant a row'
    assert len(TABLE) == 16 and sum(1 for r in TABLE if not r['judged_before']) == 14


@pytest.mark.usefixtures('stater_may_erase')
def test_every_column_a_reader_returns_is_judged_by_the_scan(t5):
    t = t5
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
        replica(c, "update public.kalmex_requests set state = 'answered' where id = any(%s)", (ids,))
    r = forget_via_route(t, member, fid)
    assert r.status_code == 200, r.text
    with db(s) as c:
        rules = {rid: {x[0] for x in c.execute('select rule from kalmex_private.model_hidden where reader_id = %s', (rid,)).fetchall()}
                 for rid in planted.values()}
        left = {store: rid for store, rid in planted.items() if not _f1_hidden(c, t, rid) or not rules[rid] & {'R3', 'R4'}}
        print('rows', len(planted), 'still readable', sorted(left))
        assert not left, f'a column no scan place judges: {sorted(left)}'
        assert not _f1_hidden(c, t, control), 'an ordinary request stays'
        assert not [x for x in crowd if _f1_hidden(c, t, x)], 'common words hide nothing'
        # the planted results name a job that does not exist: leave no broken foreign key behind
        c.execute("delete from public.kalmex_chat_results where details ->> 'request_id' = any(%s)", ([str(x) for x in planted.values()],))


@pytest.mark.usefixtures('stater_may_erase')
def test_short_code_title_form_and_retelling(t5):
    t = t5
    with db(t['s']) as c:
        sc = Scene(c, t)
        source, _ = sc.request('Remember the gate code 41')
        fid = _f1_remember(c, t, sc.m, source, 'gate code 41', label='Gate code', value='41')
        titled, chat = sc.request()
        replica(c, "update kalmex_chat_directory set title=%s where id=%s and user_id=%s",
                ('Weekly access notes. Gate code 41.', chat, t['ws']))
        form = _answers('form', {'title': 'Use gate code 41', 'fields': []})(sc)
        invoice, _ = sc.request('Invoice for 41 EUR')
        bare, _ = sc.request('41')
    assert forget_via_route(t, sc.m, fid).status_code == 200
    with db(t['s']) as c:
        again, fresh = Scene(c, t).request('The gate code is 41 again')
        with as_person(c, sc.m, t['ws']):
            assert not call(c, 'kalmex_chat_rows_for_model', t['ws'], chat, 40, None, None)['rows']
            assert 'gate code is 41' in J(call(c, 'kalmex_chat_rows_for_model', t['ws'], fresh, 40, None, None))
        assert all(_f1_hidden(c, t, rid) for rid in (titled, form))
        assert not any(_f1_hidden(c, t, rid) for rid in (invoice, bare, again))
