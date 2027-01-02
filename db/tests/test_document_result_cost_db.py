"""What a document shows on History (Results), through the real route: its message's settled ledger total (every charge under
turn:<request>), though its saved row says $0 / none; the lists show no cost. Fakes only: no model, no outside service.
"""
from __future__ import annotations

import uuid

import pytest

from db.tests.test_document_results_db import save_document
from db.tests.test_request_record import db, team  # noqa: F401


def charge(c, ws, rid, cost, feature):
    c.execute("insert into public.kalmex_usage_ledger (id, user_id, provider, feature, build, specialist, status, basis, "
              "estimate_usd, cost_usd, settled_at) values (%s, %s, 'anthropic', %s, %s, 'conversation', 'settled', 'measured', "
              '%s, %s, now())', (str(uuid.uuid4()), ws, feature, f'turn:{rid}', cost, cost))


def test_history_and_results_show_the_messages_ledger_total_for_its_document(team):
    t = team
    s, owner, ws = t['s'], t['owner'], t['ws']
    with db(s) as c:
        res, rid = save_document(c, owner, ws, t['owner_chat'], 'Tender list', 'Three tenders: A, B and C.')
        charge(c, ws, rid, 0.00196, 'web_search')
        charge(c, ws, rid, 0.00068, 'conversation')
        cost, basis = c.execute('select cost_usd, cost_basis from public.kalmex_chat_results where id = %s', (res,)).fetchone()
        # what the trigger saved for it: the job's own ledger holds nothing
        assert float(cost) == 0 and basis == 'none'
        total = float(c.execute('select sum(cost_usd) from public.kalmex_usage_ledger where build = %s',
                                (f'turn:{rid}',)).fetchone()[0])
    r = s.call('GET', f'/history/results/{res}', owner.token, ws)
    assert r.status_code == 200, r.text
    got = r.json()
    assert got['request_id'] == str(rid)
    assert got['cost_usd'] == pytest.approx(total) and got['cost_basis'] == 'measured', (got['cost_usd'], total)
    r = s.call('GET', '/history/results', owner.token, ws)
    assert r.status_code == 200, r.text
    mine = [x for x in r.json()['results'] if x['id'] == str(res)]
    assert mine and 'cost_usd' not in mine[0] and 'cost_basis' not in mine[0], mine
