"""What a document made in work of an earlier version shows on History (Results), through the real route: its request's
settled ledger total (the work's and the conversation's charges under turn:<request>), though its saved row says $0 / none;
the lists show no cost. Fakes only: no model, no outside service.
"""
from __future__ import annotations

import uuid

import pytest

from db.tests import earlier_work
from db.tests.test_work_rules_db import ledger_row, quick_running, row
from db.tests.test_request_record import db, team  # noqa: F401


def test_ma_history_and_results_show_the_requests_ledger_total_for_a_document_a_work_made(team):
    t = team
    s, owner, ws = t['s'], t['owner'], t['ws']
    with db(s) as c:
        wid, rid, _ = quick_running(c, t)
        # the request's charges: the work's call and the conversation's (both under turn:<request>)
        ledger_row(c, ws, rid, 0.00196, 'work.do')
        ledger_row(c, ws, rid, 0.00068, 'conversation.answer')
        job = str(uuid.uuid4())
        earlier_work.save_document(c, ws, wid, {
            'job_id': job, 'output_id': str(uuid.uuid4()), 'title': 'Tender list',
            'result': {'answer': 'Three tenders: A, B and C.', 'format': 'report'}})
        res, cost, basis = c.execute('select id, cost_usd, cost_basis from public.kalmex_chat_results '
                                     'where user_id = %s and job_id = %s', (ws, job)).fetchone()
        # what the trigger saved for it: the job's own ledger holds nothing
        assert float(cost) == 0 and basis == 'none'
        total = float(c.execute('select sum(cost_usd) from public.kalmex_usage_ledger where build = %s',
                                (f'turn:{rid}',)).fetchone()[0])
        cid = str(row(c, wid)['conversation_id'])
    r = s.call('GET', f'/history/results/{res}', owner.token, ws)
    assert r.status_code == 200, r.text
    got = r.json()
    assert got['request_id'] == str(rid)
    assert got['cost_usd'] == pytest.approx(total) and got['cost_basis'] == 'measured', (got['cost_usd'], total)
    for path in ('/history/results', f'/history/threads/{cid}/results'):
        r = s.call('GET', path, owner.token, ws)
        assert r.status_code == 200, r.text
        mine = [x for x in r.json()['results'] if x['id'] == str(res)]
        assert mine and 'cost_usd' not in mine[0] and 'cost_basis' not in mine[0], mine
