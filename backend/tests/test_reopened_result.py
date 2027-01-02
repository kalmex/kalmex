"""A reopened result names its request in its own read, and its cost is read by that request. No database."""
from __future__ import annotations


class _Table:
    def __init__(self, client, name):
        self.client, self.name, self.columns = client, name, ''

    def select(self, columns):
        self.columns = columns
        self.client.reads.append((self.name, columns))
        return self

    def __getattr__(self, _):
        return lambda *a, **k: self

    @property
    def not_(self):
        return self

    def execute(self):
        return type('R', (), {'data': self.client.rows.get(self.name, [])})()


class _Client:
    def __init__(self, rows):
        self.rows, self.reads = rows, []

    def table(self, name):
        return _Table(self, name)


def test_a_reopened_result_reads_its_request_in_its_own_query(monkeypatch):
    """Reopen gets request identity in its projection, and reads cost separately by that identity."""
    from services import chat_history
    from services.usage import ledger

    costs = []

    def request_cost(client, workspace, request):
        costs.append((client, workspace, request))
        return {'recorded': False}

    monkeypatch.setattr(ledger, 'request_cost', request_cost)
    old = {'id': 'res-1', 'conversation_id': 'c1', 'author_id': 'p1', 'cost_usd': 0,
           'details': {'format': 'report'}, 'request_id': None, 'request_seq': None,
           'conversation_title': None}
    new = {**old, 'id': 'res-2', 'conversation_id': 'c2', 'request_id': 'q2',
           'request_seq': 4, 'conversation_title': 'Tenders'}
    for row in (old, new):
        client = _Client({'kalmex_result_list': [row]})
        one = chat_history.result(client, 'ws-1', 'p1', '00000000-0000-4000-8000-000000000001')
        assert [r[0] for r in client.reads] == ['kalmex_result_list']
        assert (one['request_id'], one['request_seq'], one['chat_title']) == (
            row['request_id'], row['request_seq'], row['conversation_title'])
        assert 'conversation_title' not in one
        assert costs == ([(client, 'ws-1', 'q2')] if row['request_id'] else [])
