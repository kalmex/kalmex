"""An action that may have happened never says "Running" for ever, and its card and its receipt say one word.

  never running     a chat action's receipt still "running" while no turn works on it reads unknown, and is closed
                    as unknown when the stopped turn is released
  the hash          every receipt that holds an action keeps the name of exactly that action
  the ledger's tags a route shows a charge's tag only to a caller who can read what it names
  the rest          the card's time limit before the provider was asked says failed, after it not confirmed; the English
                    words of every error code
"""
from __future__ import annotations

import asyncio

import pytest

from services import chat_approvals
from services.agent import receipts
from services.agent.gate import content_hash
from services.agent.store import ChatRecords, receipt_view
from services.mind import actions
from tests.approved_action import Ledger, World
from tests.older_rows import by_rule

DOOR = {'to': ['ruth.bendavid@example.com'], 'subject': 'Cabinet door', 'text': 'Hi Ruth, Ido comes to fix the door.'}
DIGEST = content_hash('send_email', DOOR)


@pytest.fixture
def world(monkeypatch):
    return World(monkeypatch)


# ------------------------------------------------------------------ a receipt that a stopped turn left running

class Table:
    """The receipts table behind `ChatRecords`: `rows` is what the database holds for the thread, oldest first; the
    queries are answered as PostgREST would, and each is kept. A written receipt takes the place of its key's row."""

    def __init__(self, rows, turns=()):
        self.rows, self.turns, self.asked = list(rows), list(turns), []

    def table(self, name):
        return _Asked(self, name)

    def rpc(self, name, params):
        assert name == 'kalmex_agent_receipt_record' and params['p_job'] is None and params['p_approval'] is None
        at = next(i for i, r in enumerate(self.rows) if r['outcome_key'] == params['p_key'])
        self.rows[at] = {**self.rows[at], **params['p_entry']}
        return type('Call', (), {'execute': lambda _: type('Out', (), {'data': self.rows[at]})()})()


class _Asked:
    def __init__(self, db, name):
        self.db, self.name, self.q = db, name, {'table': name, 'eq': {}, 'is': {}}

    def select(self, fields):
        self.q['select'] = fields
        return self

    def eq(self, column, value):
        self.q['eq'][column] = value
        return self

    def is_(self, column, value):
        self.q['is'][column] = value
        return self

    def in_(self, column, values):
        self.q['in'] = (column, list(values))
        return self

    def order(self, column):
        return self

    def limit(self, n):
        return self

    def execute(self):
        self.db.asked.append(self.q)
        if self.name == 'kalmex_chat_turns':
            found = [t for t in self.db.turns if t['id'] in self.q['in'][1]]
        else:
            found = [r for r in self.db.rows if r['status'] == self.q['eq']['status'] and all(r[k] is None for k in self.q['is'])]

        class Out:
            data = found
        return Out()


def flying(i, turn_id):
    """The receipt written before an action that ran by itself: the provider was asked, its answer is not on it."""
    return {'id': f'r{i}', 'conversation_id': 'c1', 'turn_id': turn_id, 'job_id': None, 'approval_id': None, 'outcome_key': f'k{i}',
            'part': '', 'action': 'Send an e-mail', 'kind': 'record', 'status': 'running', 'summary': 'To Ruth', 'created_at': '', 'updated_at': '',
            'detail': {'tool': 'send_email', 'content': DOOR, 'outcome': 'waiting', 'allowed_by': by_rule('send'), 'content_hash': DIGEST}}


def test_an_action_in_flight_is_told_by_the_state_of_its_turn_and_a_dead_one_is_closed_as_unknown(monkeypatch):
    """The one stale-turn rule (services/chat_history.py `turn_state`, what offers Retry) decides."""
    from datetime import datetime, timezone

    from services import chat_history
    now = 1_800_000_000.0
    monkeypatch.setattr(chat_history.time, 'time', lambda: now)

    def turn(tid, status, seconds_ago):
        return {'id': tid, 'status': status, 'created_at': datetime.fromtimestamp(now - seconds_ago, timezone.utc).isoformat(),
                'started_at': None, 'partial_at': None}
    done = {**flying(5, None), 'status': 'done', 'detail': {'tool': 'send_email', 'outcome': 'sent', 'allowed_by': by_rule('send')}}
    waiting = {**flying(6, None), 'status': 'waiting_approval', 'approval_id': 'a1'}
    db = Table([flying(1, 't-live'), flying(2, 't-dead'), flying(3, 't-gone'), flying(4, 't-failed'), done, waiting],
               [turn('t-live', 'working', 20), turn('t-dead', 'working', chat_history.STALE_SECONDS + 5), turn('t-failed', 'failed', 20)])
    store = ChatRecords(db, 'ws', 'owner', 'c1')
    left = store.left_running()
    assert [v['id'] for v in left] == ['r2', 'r3', 'r4'], 'the one whose turn works is in flight, not left'
    assert all((v['status'], v['outcome'], v['left_running']) == ('unknown', 'unknown', True) for v in left)
    asked, turns = db.asked
    assert asked['eq'] == {'user_id': 'ws', 'conversation_id': 'c1', 'status': 'running'}
    assert asked['is'] == {'job_id': 'null', 'approval_id': 'null'}
    assert turns['in'] == ('id', ['t-dead', 't-failed', 't-gone', 't-live']) and turns['eq']['conversation_id'] == 'c1'

    assert receipts.close_left_running(store, left) == 3
    for row in db.rows[1:4]:
        assert row['status'] == 'failed' and row['detail']['outcome'] == 'unknown' and row['detail']['reason_code'] == 'uncertain'
        assert receipts.LEFT_RUNNING in row['detail']['reason'] and row['detail']['content'] == DOOR
        assert row['detail']['allowed_by']['by'] == 'rule'
        view = receipt_view(row)
        assert view['outcome'] == 'unknown' and 'left_running' not in view
    assert db.rows[0] == flying(1, 't-live') and db.rows[4:] == [done, waiting], 'nothing else is touched'
    assert store.left_running() == []


def test_a_thread_with_nothing_in_flight_asks_nothing_about_turns():
    quiet = Table([])
    assert ChatRecords(quiet, 'ws', 'owner', 'c1').left_running() == []
    assert [q['table'] for q in quiet.asked] == ['kalmex_agent_receipts']


def test_only_a_view_that_was_left_running_and_says_who_allowed_it_is_closed():
    working = receipt_view(flying(1, 't1'), None, 'working')
    assert (working['status'], working['outcome'], working['turn_state']) == ('running', 'waiting', 'working')
    assert receipts.close_left_running(ChatRecords(None, 'ws', 'owner', 'c1'), [working]) == 0
    # a view that does not say who allowed it is nothing this code wrote: left as it is, still read unknown
    assert receipts.left_running({'kind': 'record', 'detail': {'tool': 'send_email'}}) is None


def test_every_receipt_that_holds_an_action_keeps_its_hash():
    sealed = receipts.seal({'kind': 'record', 'status': 'waiting_approval', 'detail': {'tool': 'send_email',
                                                                                     'content': DOOR}})
    assert sealed['detail']['content_hash'] == DIGEST == receipts.action_hash('send_email', DOOR)
    assert 'content_hash' not in receipts.seal({'kind': 'read', 'status': 'done', 'detail': {}})['detail']


# ------------------------------------------------------------------ the ledger's tags

def test_a_ledger_row_shows_its_tag_only_to_a_caller_who_can_read_what_it_names():
    from services.usage.ledger import readable_tags, shown
    rows = [{'id': 1, 'build': 'turn:t1', 'cost_usd': '0.02'}, {'id': 2, 'build': 'turn:t1', 'cost_usd': '0.01'},
            {'id': 3, 'build': 'turn:t2', 'cost_usd': '0.03'}, {'id': 4, 'build': 'receipt:r1', 'cost_usd': '0.04'},
            {'id': 5, 'build': 'job:j1', 'cost_usd': '0.05'}, {'id': 6, 'build': '', 'cost_usd': '0.06'},
            {'id': 7, 'build': None, 'cost_usd': '0.07'}, {'id': 8, 'build': 'W18', 'cost_usd': '0.08'}]
    member = Ledger([], readable=[])              # the owner's chat is private: none of it is the member's to read
    seen = shown(member, 'ws', rows)
    assert [r['build'] for r in seen] == ['', '', '', '', '', '', None, ''], 'every tag is blanked'
    assert [r['cost_usd'] for r in seen] == [r['cost_usd'] for r in rows], 'the rows themselves stay'
    owner = Ledger([], readable=['t1', 't2', 'r1', 'j1'])
    assert [r['build'] for r in shown(owner, 'ws', rows)] == ['turn:t1', 'turn:t1', 'turn:t2', 'receipt:r1',
                                                              'job:j1', '', None, '']
    assert owner.asked == 3, 'one question per table, not one per row'
    partly = Ledger([], readable=['t2', 'j1'])    # a shared chat's turn and a job of the member's own
    assert [r['build'] for r in shown(partly, 'ws', rows)] == ['', '', 'turn:t2', '', 'job:j1', '', None, '']
    assert readable_tags(owner, 'ws', ['turn:t1', 'turn:nope', 'W18', '', None, 'turn:']) == {'turn:t1'}
    untagged = Ledger([], readable=['t1'])
    assert shown(untagged, 'ws', rows[5:7]) == rows[5:7] and not hasattr(untagged, 'asked'), 'no tag, no question'


class UsageDb:
    """What the usage route reads with the caller's own client: the ledger's rows of the business, and, under the
    row rules of this caller, the turns, receipts and jobs they can read (`readable`: their ids)."""

    def __init__(self, rows, readable=()):
        self.rows, self.readable = rows, {str(x) for x in readable}

    def table(self, name):
        return _UsageQuery(self, name)


class _UsageQuery:
    def __init__(self, db, name):
        self.db, self.name, self.eqs, self.ids, self.window, self.most = db, name, {}, None, None, None

    def select(self, *_):
        return self

    def eq(self, column, value):
        self.eqs[column] = value
        return self

    def in_(self, column, values):
        assert column == 'id'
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
            found = [r for r in self.db.rows if all(r.get(k) == v for k, v in self.eqs.items())]
            if self.window:
                found = found[self.window[0]:self.window[1] + 1]
        else:
            wanted = self.ids if self.ids is not None else [str(self.eqs.get('id'))]
            found = [{'id': ref, 'conversation_id': 'c'} for ref in wanted if ref in self.db.readable]
        if self.most:
            found = found[:self.most]

        class Out:
            data = found
        return Out()


CHARGES = [{'id': 'l1', 'user_id': 'ws', 'build': 'turn:t1', 'cost_usd': '0.02', 'status': 'settled',
            'basis': 'measured'},
           {'id': 'l2', 'user_id': 'ws', 'build': 'job:j1', 'cost_usd': '0.05', 'status': 'settled',
            'basis': 'measured'},
           {'id': 'l3', 'user_id': 'ws', 'build': '', 'cost_usd': '0.01', 'status': 'settled', 'basis': 'measured'},
           {'id': 'l4', 'user_id': 'other', 'build': 'turn:t9', 'cost_usd': '9', 'status': 'settled',
            'basis': 'measured'}]


def as_person(monkeypatch, readable):
    """The route that shows charges, called as a person whose row rules let `readable` through (a work
    item's cost is its ledger rows through work.items)."""
    from routers import usage as routes
    book = UsageDb(CHARGES, readable=readable)
    monkeypatch.setattr(routes, 'get_supabase', lambda: book)
    return asyncio.run(routes.ledger_rows(limit=30, offset=0, user_id='ws'))


def test_a_member_reads_no_tag_of_the_owners_private_turns_from_the_usage_route(monkeypatch):
    """Tags through `GET /usage/ledger` (the row rules themselves are in the
    database test). A member must not read every tag."""
    page = as_person(monkeypatch, [])
    assert [r['build'] for r in page['charges']] == ['', '', ''] and page['next_offset'] is None
    assert [r['cost_usd'] for r in page['charges']] == ['0.02', '0.05', '0.01'], 'the rows themselves stay'


def test_the_owner_reads_the_tags_of_their_own_turns_and_jobs_from_the_usage_route(monkeypatch):
    page = as_person(monkeypatch, ['t1', 'j1'])
    assert [r['build'] for r in page['charges']] == ['turn:t1', 'job:j1', '']


def test_a_shared_turn_is_shown_and_a_private_job_is_not(monkeypatch):
    page = as_person(monkeypatch, ['t1'])
    assert [r['build'] for r in page['charges']] == ['turn:t1', '', '']


# ------------------------------------------------------------------ one word for one action

async def hangs():
    await asyncio.sleep(30)


def test_the_cards_time_limit_after_the_provider_took_it_says_not_confirmed(world, monkeypatch):
    monkeypatch.setattr(chat_approvals, 'RUN_TIMEOUT', 0.4)
    world.provider.said['add_calendar_block'] = hangs
    card, _ = world.approve('add_calendar_block')
    assert len(world.provider.asked) == 1
    assert (card['state'], card['action_outcome'], card['error_code']) == ('unknown', 'unknown', 'action_timeout')
    assert actions.state_of(world.row) == 'unsure'


def test_the_cards_time_limit_of_an_action_no_provider_is_asked_for_says_failed(world, monkeypatch):
    monkeypatch.setattr(chat_approvals, 'RUN_TIMEOUT', 0.2)
    monkeypatch.setitem(actions.OWN, 'create_task', lambda ctx, content, key: hangs())
    card, _ = world.approve('create_task', {'title': 'Call the supplier'})
    assert (card['state'], card['action_outcome'], card['error_code']) == ('failed', 'failed', 'action_not_started')
    assert card['error'] == chat_approvals.ACTION_ERRORS['action_not_started'] and actions.state_of(world.row) == 'failed'


def test_a_handler_that_never_says_whether_it_asked_is_not_known_at_the_time_limit(monkeypatch):
    async def run(ctx, payload):
        await asyncio.sleep(30)
    monkeypatch.setitem(chat_approvals.HANDLERS, 'other.thing', chat_approvals.ActionHandler('other.thing', 'Another action', run))
    monkeypatch.setattr(chat_approvals, 'RUN_TIMEOUT', 0.2)
    said = {}
    monkeypatch.setattr(chat_approvals, '_rpc', lambda client, name, params: said.update(params) or {})
    asyncio.run(chat_approvals.execute(None, 'ws', {'id': 'a1', 'kind': 'other.thing', 'conversation_id': 'c',
                                                    'payload': {}}, 'claim', 'owner'))
    assert said['p_error'] == chat_approvals.ACTION_ERRORS['action_timeout'] and said['p_ok'] is False


def test_w5_a_card_and_a_receipt_stored_before_this_round_say_one_word():
    """A pair as an earlier version stored it (the card only knew "time limit", the receipt said it
    never started). One action, one word: the less certain one."""
    row = {'id': 'r1', 'approval_id': 'a1', 'kind': 'record', 'status': 'failed', 'action': 'Send an e-mail',
           'summary': 'x', 'detail': receipts.seal({'kind': 'record', 'status': 'failed', 'detail': {
               'outcome': 'failed', 'reason': 'this run was stopped before the action started',
               'allowed_by': receipts.by_approval('a1', 'owner')}})['detail']}
    shown = chat_approvals.view({'id': 'a1', 'conversation_id': 'c', 'kind': 'agent.send_email', 'status': 'failed',
                                 'author_id': 'owner', 'error': chat_approvals.ACTION_ERRORS['action_timeout']},
                                'owner')
    assert shown['state'] == receipt_view(row, shown)['status'] == 'unknown'
    # a failure the card knows as a failure stays failed on both
    failed = chat_approvals.view({'id': 'a1', 'conversation_id': 'c', 'kind': 'agent.send_email', 'status': 'failed',
                                  'author_id': 'owner', 'error': 'The service answered with an error.'}, 'owner')
    assert failed['state'] == receipt_view(row, failed)['status'] == 'failed'


def test_every_error_a_card_can_keep_is_a_known_code_with_its_stored_words():
    """`not_confirmed` had no words (a card shown failed with it would print the raw key). The words a card keeps
    are the English ones stored beside the code (ACTION_ERRORS); the sentences of the removed card (chat.card.actionError.*) are
    gone, and `action_failed` (a free error text) keeps no stored words: it is listed by the gap test of test_receipt_told_to_person.py."""
    codes = sorted(chat_approvals.ACTION_ERRORS) + ['action_failed']
    assert {'not_confirmed', 'action_timeout', 'action_not_started', 'action_unavailable'} <= set(codes)
    for code in sorted(chat_approvals.ACTION_ERRORS):
        assert chat_approvals.ACTION_ERRORS[code], code
        assert chat_approvals.error_code(chat_approvals.ACTION_ERRORS[code]) == code
    assert 'action_not_started' not in receipts.UNKNOWN_ERRORS, 'nothing was done: failed, never "not confirmed"'
