"""RECEIPT-TRUTH fix round 3 (the third independent check), offline: a scripted model (no AI call), fake connections,
the in-memory store with the database's rules for opening an action, and stand-ins of the data API.

  C2  an automatic action of a chat turn is put on record before the provider is asked, and that record is its
      claim: a reply that is no longer the working one does not start its next action, a second reply does not
      start exactly the same action while the first has no answer, and an action whose record cannot be written is
      not carried out at all (services/agent/gate.py `_started`, services/agent/store.py `ActionNotStarted`). The
      same rules in the database, with two real connections, are in db/tests/test_receipt_truth_round3.py.
  Y9  one malformed tag on a ledger page never makes the other tags of the page readable.
  Y15 every page of GET /usage/ledger shows only the tags its caller may read, not only the first.
"""
from __future__ import annotations

import asyncio
import uuid

import pytest
from postgrest.exceptions import APIError

from services.agent import receipts
from services.agent.gate import content_hash
from services.agent.store import ChatRecords
from tests.test_receipt_truth import RUTH, World
from tests.older_rows import by_rule

BLOCK = {'title': 'Visit Ruth', 'start': '2026-11-25T10:00:00', 'end': '2026-11-25T11:00:00'}
MAIL = {'to': [RUTH], 'subject': 'Visit', 'text': 'Hi Ruth, we come to fix it.'}


@pytest.fixture
def always(monkeypatch):
    from tests.agent_fakes import reads_declared_own
    reads_declared_own(monkeypatch, 'search_crm')     # Ruth's address is looked up in the CRM; the subject is receipts
    w = World(modes={'record': 'auto', 'send': 'auto'}, known=(RUTH,))   # Ruth: written to before, approved
    yield w
    w.close()


# ------------------------------------------------------------------ C2: a reply that is no longer the working one


def test_once_the_first_has_its_answer_the_same_action_may_be_opened_again(always):
    from services.agent.store import ActionNotStarted
    store, tid = always.store, str(uuid.uuid4())
    store.turns[tid] = {'id': tid, 'message': 'x', 'reply': '', 'status': 'working', 'metrics': {},
                        'created_at': '2026-11-14T08:00:00+00:00'}
    opening = {'kind': 'send', 'status': 'running', 'action': 'Send', 'summary': 'x',
               'detail': {'tool': 'send_email', 'content': MAIL, 'allowed_by': by_rule('send'), 'claim': True}}
    store.receipt(f'turn:{tid}:a', opening, turn_id=tid)
    with pytest.raises(ActionNotStarted) as refused:
        store.receipt(f'turn:{tid}:b', opening, turn_id=tid)
    assert refused.value.why == 'in_flight'
    store.receipt(f'turn:{tid}:a', {**opening, 'status': 'done', 'detail': {**opening['detail'], 'outcome': 'sent'}},
                  turn_id=tid)
    assert store.receipt(f'turn:{tid}:b', opening, turn_id=tid)['status'] == 'running'


# ------------------------------------------------------------------ C2: not on record, not started


class Refusing:
    """A client whose receipt writer answers with this PostgREST error."""

    def __init__(self, error):
        self.error = error

    def rpc(self, *_):
        return self

    def execute(self):
        raise APIError(self.error)


OPENING = {'kind': 'send', 'status': 'running', 'action': 'Send', 'summary': 'x',
           'detail': {'tool': 'send_email', 'content': MAIL, 'allowed_by': by_rule('send'), 'claim': True}}


IN_FLIGHT_INDEX = 'kalmex_agent_receipts_one_action_started'      # 20261114100200_agent_action_claim.sql


@pytest.mark.parametrize('error,why', [
    ({'code': '55000', 'message': 'this reply is no longer the working one, so the action was not started',
      'hint': 'turn not working', 'details': None}, 'turn_not_working'),
    ({'code': '23505', 'message': f'duplicate key value violates unique constraint "{IN_FLIGHT_INDEX}"',
      'hint': None, 'details': 'Key (user_id, ...) already exists.'}, 'in_flight'),
])
def test_the_database_store_tells_why_an_opening_was_refused(error, why):
    from services.agent.store import ActionNotStarted
    store = ChatRecords(Refusing(error), 'ws', 'owner', 'c1')
    with pytest.raises(ActionNotStarted) as got:
        store.receipt('turn:t:c1', OPENING, turn_id='t')
    assert got.value.why == why
    # the same error on any other write is the error itself (nothing else is an opening)
    with pytest.raises(APIError):
        store.receipt('turn:t:c1', {**OPENING, 'status': 'done', 'detail': {**OPENING['detail'], 'outcome': 'sent'}},
                      turn_id='t')
    other = ChatRecords(Refusing({'code': '23505', 'message': 'duplicate key value violates unique constraint "other"',
                              'hint': None, 'details': None}), 'ws', 'owner', 'c1')
    with pytest.raises(APIError):
        other.receipt('turn:t:c1', OPENING, turn_id='t')


def test_the_claim_is_the_hash_of_exactly_the_action():
    sealed = receipts.seal(OPENING, turn_id='t')
    assert sealed['detail']['content_hash'] == content_hash('send_email', MAIL)
    assert 'receipt' not in sealed['detail'] and sealed['status'] == 'running'


# ------------------------------------------------------------------ Y9 and Y15: the usage routes' own check

UUIDISH = __import__('re').compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')


class DataApi:
    """What the data API answers the caller's own client: ledger rows of the business (`rows`, newest first) and,
    under the caller's row rules, the ids of the turns, receipts and jobs they can read. An id that is not a uuid in
    a filter on a uuid column is refused as PostgREST refuses it (22P02), for the whole request."""

    def __init__(self, rows, readable):
        self.rows, self.readable = rows, {str(x) for x in readable}

    def table(self, name):
        return _Ask(self, name)


class _Ask:
    def __init__(self, api, name):
        self.api, self.name, self.ids, self.eqs, self.window, self.most = api, name, None, {}, None, None

    def select(self, *_, **__):
        return self

    def eq(self, column, value):
        if column == 'id' and self.name != 'kalmex_usage_ledger':
            self.ids = [str(value)]
        else:
            self.eqs[column] = value
        return self

    def in_(self, column, values):
        self.ids = [str(v) for v in values]
        return self

    def order(self, *_, **__):
        return self

    def limit(self, n):
        self.most = n
        return self

    def range(self, start, end):
        self.window = (start, end)
        return self

    def execute(self):
        if self.name == 'kalmex_usage_ledger':
            found = [r for r in self.api.rows if all(r.get(k) == v for k, v in self.eqs.items())]
            if self.window:
                found = found[self.window[0]:self.window[1] + 1]
        else:
            if any(not UUIDISH.match(i) for i in self.ids or ()):
                raise APIError({'code': '22P02', 'message': 'invalid input syntax for type uuid', 'hint': None,
                                'details': None})
            found = [{'id': i, 'conversation_id': 'c'} for i in self.ids or () if i in self.api.readable]
        if self.most:
            found = found[:self.most]

        class Out:
            data = found
        return Out()


OWNERS = [str(uuid.uuid4()) for _ in range(4)]        # the owner's private turns
MINE = str(uuid.uuid4())                               # the member's own turn


def charge(n, build):
    return {'id': f'l{n}', 'user_id': 'ws', 'build': build, 'cost_usd': f'0.0{n}', 'status': 'settled',
            'basis': 'measured'}


def test_one_malformed_tag_on_a_page_never_makes_the_other_tags_readable():
    """The check's Y9: when one tag of a page is not a well-formed id, the page's ids are asked one by one; a mistake
    there that takes the whole page as readable showed the owner's private turns to a member."""
    from services.usage.ledger import shown
    rows = [charge(1, f'turn:{OWNERS[0]}'), charge(2, 'turn:not-an-id'), charge(3, f'turn:{MINE}'),
            charge(4, f'turn:{OWNERS[1]}'), charge(5, '')]
    seen = shown(DataApi(rows, readable=[MINE]), 'ws', rows)
    assert [r['build'] for r in seen] == ['', '', f'turn:{MINE}', '', '']
    assert [r['cost_usd'] for r in seen] == [r['cost_usd'] for r in rows]


def test_every_page_of_the_ledger_route_shows_only_the_tags_its_caller_may_read(monkeypatch):
    """The check's Y15: the first page was checked and the next ones were not."""
    from routers import usage as routes
    rows = [charge(1, f'turn:{MINE}'), charge(2, ''), charge(3, f'turn:{OWNERS[0]}'), charge(4, f'turn:{OWNERS[1]}'),
            charge(5, f'turn:{OWNERS[2]}'), charge(6, f'turn:{MINE}')]
    monkeypatch.setattr(routes, 'get_supabase', lambda: DataApi(rows, readable=[MINE]))
    pages, offset = [], 0
    while offset is not None:
        page = asyncio.run(routes.ledger_rows(limit=2, offset=offset, user_id='ws'))
        pages.append([r['build'] for r in page['charges']])
        offset = page['next_offset']
    assert pages == [[f'turn:{MINE}', ''], ['', ''], ['', f'turn:{MINE}']]
