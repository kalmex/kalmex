"""B4 fix round 1: the units that need no database. Offline: no model, no network.

  - the engine looks at the flags before every tool call, and at a paid call the work refused after every tool call
  - the work's spending hook: what a call is in token counts; the meter sends nothing the work refused and settles
    the work from the call's own ledger row
  - an error nobody listed ends the work in plain words (engine) or ends the handle (worker), never a silent retry
  - short work waiting for an inline slot stays queued, its starter's lease beaten, until it has one
  - a work receipt reads its request's tag
"""
from __future__ import annotations

from tests.work_items import WORK_MODELS  # noqa: E402,F401

import json

import httpx

from services.ai import ToolCall


class FakeLease:
    def __init__(self):
        self.token, self.stop, self.pause, self.beats = 'lease-1', False, False, 0

    def beat(self):
        self.beats += 1
        return {}

    def release(self):
        pass


class FakeDb:
    ws = 'ws-1'

    def __init__(self):
        self.answers, self.updates, self.reserved, self.settled = [], [], [], []

    def request(self, rid):
        return {'message': 'Find the tenders'}

    def before_model(self, item, lease, *, plan=None, requests=(), untraced=None):
        return 'allowed'

    def answer(self, wid, lease, answer):
        self.answers.append(answer)
        return {}

    def update(self, wid, lease, change):
        self.updates.append(change)
        return {}

    def item(self, wid):
        return {'id': wid, 'state': 'queued', 'kind': 'quick'}


def _item(kind='long'):
    return {'models': WORK_MODELS, 'id': 'w', 'request_id': 'r', 'kind': kind, 'title': 'Tenders', 'author_id': 'p', 'conversation_id': 'c',
            'plan': {'title': 'Tenders', 'tools': ['web_search'], 'approved': {'plan_id': 'v'},
                     'steps': [{'n': 1, 'title': 'Search', 'tools': ['web_search'], 'counts': {'rounds': 2}}]}}


class FakeSpend:
    def __init__(self, refusals):
        self.refusals = list(refusals)

    def take_refusal(self):
        return self.refusals.pop(0) if self.refusals else None


def _calls(n):
    return [ToolCall(f'c{i}', 'web_search', {'query': 'tenders'}) for i in range(n)]


def _call(url, body):
    from services.usage import meter
    return meter.Call(meter.provider_of(httpx.Request('POST', url, json=body)) or 'none',
                      httpx.Request('POST', url, json=body))


def test_a_work_receipt_reads_its_requests_tag():
    """VERIFY M7: the store selects request_id and work_item_id, so a work receipt's cost is its request's tag."""
    from services.agent import store
    fields = set(store.RECEIPT_FIELDS.split(','))
    assert {'request_id', 'work_item_id'} <= fields
    row = {'id': 'rc', 'turn_id': None, 'job_id': 'handle', 'request_id': 'r1', 'work_item_id': 'w1', 'kind': 'send',
           'status': 'done', 'detail': {}}
    got = store.receipt_view({k: v for k, v in row.items() if k in fields})
    assert got['cost_tags'] == {'receipt': None, 'turn': 'turn:r1', 'job': None}

def test_a_journeys_report_holds_no_token():
    """VERIFY B3: the journey format masks lease tokens, stop tokens and action keys where it
    prints and reports a check, so an evidence file written from a run never holds one."""
    import sys
    import uuid
    from pathlib import Path
    root = str(Path(__file__).resolve().parents[2])
    if root not in sys.path:
        sys.path.insert(0, root)
    from db.tests import planner_fakes
    j = planner_fakes.Journey('PX', 'masking')
    lease = uuid.uuid4()
    stop = 'ab' * 32
    j.check('6.1', 'a lease', True, {'old': {'token': lease, 'generation': 3}, 'stop_token': stop, 'state': 'running'})
    j.check('6.1', 'a token by itself', True, [stop, 'running'])
    j.check('6.3', 'a row printed as text', True, [str({'kind': 'long', 'token': str(lease), 'action': 'plan'}),
                                                   f'stop_token={stop}'])
    text = json.dumps(j.entry, default=str)
    assert str(lease) not in text and stop not in text
    assert '"generation": 3' in text and 'running' in text
    planner_fakes.Journey.report['journeys'] = [x for x in planner_fakes.Journey.report['journeys'] if x['id'] != 'PX']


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
