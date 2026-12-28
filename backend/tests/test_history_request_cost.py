"""S18 - WORK-HANDOFF-S1-FIX2 (codex WORK-HANDOFF-S1-FIX2.md design point M-A; check CHECK-S1-FIX.md M-A): a saved
result shows the one cost of its request. A document a work made is saved by kalmex_work_made_save as a job of its
own, so the S13 trigger (kalmex_private.chat_result_cost, the job's own ledger rows only) saves it with cost 0, basis
none, while the work's charges sit under the request's tag. History and Results now read the request's settled ledger
total through `ledger.request_cost`, the read behind the chat's price mark; never the saved row's own figure, and
never 0 for no record. Fakes only: the saved row and the ledger's answer are given.

  M-A  a result made by a request shows the request's ledger total, though its saved row says $0 / none
  M-A  a charge of the request still open: no amount (not settled yet); no charge recorded: no amount (never 0)
  M-A  a result older than the request record keeps its saved figure, and a saved none stays none (never 0)
  M-A  the list shows no cost (each opened result reads its own)
  plant S1F2-P4 (db/tools/work_life_mutations.py): the saved row's own cost shown again turns test_ma red
"""
from __future__ import annotations

import pytest

from services import chat_history
from services.usage import ledger

WS, ME, RID, RES = 'ws-1', 'person-1', 'req-1', '6f1e0a3c-0c4b-4d4e-9a52-2f6d0c1b7e01'
SAVED = {'id': 'res-1', 'conversation_id': 'c-1', 'job_id': 'j-1', 'kind': 'report', 'title': 'Tender list',
         'answer': '# Tenders\n\nA, B and C.', 'model': 'claude-sonnet-5-5', 'provider': 'anthropic',
         # what the S13 trigger saved for a work's document: the job's own ledger holds nothing
         'cost_usd': 0, 'cost_basis': 'none', 'ledger_table': None, 'ledger_ref': None, 'details': {},
         'completed_at': '2026-11-27T10:00:00Z', 'author_id': ME, 'shared_at': None, 'conversation_title': 'Chat',
         'request_id': RID, 'request_seq': 3}


class Query:
    def __init__(self, rows):
        self.rows = rows

    def select(self, *_a, **_k):
        return self

    def eq(self, *_a, **_k):
        return self

    def order(self, *_a, **_k):
        return self

    @property
    def not_(self):
        return self

    def is_(self, *_a, **_k):
        return self

    def neq(self, *_a, **_k):
        return self

    def limit(self, *_a, **_k):
        return self

    def range(self, *_a, **_k):
        return self

    def execute(self):
        return type('R', (), {'data': [dict(r) for r in self.rows]})()


class Client:
    def __init__(self, rows):
        self.rows = rows

    def table(self, name):
        assert name == 'kalmex_result_list', name
        return Query(self.rows)


@pytest.fixture
def ledger_says(monkeypatch):
    asked = []

    def set_to(answer):
        def request_cost(client, workspace_id, request_id):
            asked.append((workspace_id, request_id))
            return answer
        monkeypatch.setattr(ledger, 'request_cost', request_cost)
        return asked
    return set_to


def test_ma_a_document_a_work_made_shows_its_requests_ledger_total(ledger_says):
    asked = ledger_says({'tag': f'turn:{RID}', 'recorded': True, 'charges': 3, 'total_usd': 0.00264,
                         'basis': 'measured', 'open': 0, 'models': [], 'parts': []})
    got = chat_history.result(Client([SAVED]), WS, ME, RES)
    assert asked == [(WS, RID)]
    assert (got['cost_usd'], got['cost_basis']) == (0.00264, 'measured')


def test_ma_a_charge_still_open_shows_no_amount(ledger_says):
    ledger_says({'tag': f'turn:{RID}', 'recorded': True, 'charges': 2, 'total_usd': 0.00068, 'basis': 'estimated',
                 'open': 1, 'models': [], 'parts': []})
    got = chat_history.result(Client([SAVED]), WS, ME, RES)
    assert (got['cost_usd'], got['cost_basis']) == (None, 'open')


def test_ma_no_charge_recorded_shows_no_amount_never_zero(ledger_says):
    ledger_says({'tag': f'turn:{RID}', 'recorded': False, 'charges': 0, 'total_usd': 0.0, 'basis': 'estimated',
                 'open': 0, 'models': [], 'parts': []})
    got = chat_history.result(Client([SAVED]), WS, ME, RES)
    assert (got['cost_usd'], got['cost_basis']) == (None, 'none')


def test_ma_a_result_older_than_the_request_record_keeps_its_saved_figure(ledger_says):
    asked = ledger_says({})
    old = {**SAVED, 'request_id': None, 'request_seq': None, 'cost_usd': 0.0421, 'cost_basis': 'measured'}
    got = chat_history.result(Client([old]), WS, ME, RES)
    assert asked == [] and (got['cost_usd'], got['cost_basis']) == (0.0421, 'measured')
    none = {**old, 'cost_usd': 0, 'cost_basis': 'none'}
    got = chat_history.result(Client([none]), WS, ME, RES)
    assert (got['cost_usd'], got['cost_basis']) == (None, 'none')


def test_ma_the_list_shows_no_cost_and_reads_no_ledger(ledger_says):
    asked = ledger_says({})
    page = chat_history.list_results(Client([SAVED]), WS, ME)
    assert asked == [] and page['results'] and all('cost_usd' not in r and 'cost_basis' not in r
                                                   for r in page['results'])
    assert 'cost_usd' not in chat_history.RESULT_LIST_FIELDS
