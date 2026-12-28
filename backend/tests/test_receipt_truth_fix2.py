"""RECEIPT-TRUTH fix round 2: an action that may have happened is never sent again by itself.

The second independent check found "may it have happened" decided in several places, each with its own idea of it,
so an action could slip through the gap between them and go out twice, or stay "Running" for ever. This file holds
that check's failing inputs (its probes W1b, W2 and W3, adapted from its scripts; each fails on the head of fix
round 1) and the tests of the fix:

  one answer        `receipts.happened` (of what `told` read) is the one answer to "may it have happened": what a
                    failed turn writes down and carries into its Retry, the repeat guard and the cards all ask it
  never running     a chat action's receipt still "running" while no turn works on it reads unknown, and is closed
                    as unknown when the stopped turn is released
  the database      the repeat guard asks for the earlier receipts of exactly this action, however long the thread;
                    the receipts card and the next turn's model get the newest receipts, not the oldest
  the ledger's tags a route shows a charge's tag only to a caller who can read what it names
  the rest          a job's retry whose check of the earlier attempt fails is unknown; the card's time limit before
                    the provider was asked says failed on the card and on the receipt; the English words of every error code
"""
from __future__ import annotations

import asyncio
import uuid

import httpx
import pytest

from services import chat_approvals
from services.agent import receipts
from services.agent.gate import content_hash, unconfirmed_before
from services.agent.receipts import Told
from services.agent.store import ChatRecords, receipt_view
from tests.test_receipt_truth import CONTENT, RUTH, Ledger, World
from tests.test_receipt_truth_fix import Hangs, install
from tests.older_rows import by_rule

DOOR = {'to': [RUTH], 'subject': 'Cabinet door', 'text': 'Hi Ruth, Ido comes to fix the door.'}   # what send() sends
DIGEST = content_hash('send_email', DOOR)


@pytest.fixture
def world():
    w = World()
    yield w
    w.close()


@pytest.fixture
def always(monkeypatch):
    from tests.agent_fakes import reads_declared_own
    reads_declared_own(monkeypatch, 'search_crm')     # Ruth's address is looked up in the CRM; the subject is receipts
    w = World(modes={'record': 'auto', 'send': 'auto'}, known=(RUTH,))   # Ruth: written to before, approved
    yield w
    w.close()


# ------------------------------------------------------------------ the one answer

@pytest.mark.parametrize('said,answer', [
    (Told('sent', 'done'), 'confirmed'), (Told('done', 'done'), 'confirmed'),
    (Told('unknown', 'unknown'), 'unconfirmed'),
    (Told('waiting', 'waiting'), 'unconfirmed'),            # handed over, the provider has not confirmed it
    (Told('waiting', 'running'), 'unconfirmed'),            # in flight under a turn that is working
    (Told('waiting', 'approved'), 'unconfirmed'),           # an approved card whose action is running
    (Told('waiting', 'waiting_approval'), ''), (Told('waiting', 'pending'), ''), (Told('waiting', 'paused'), ''),
    (Told('waiting', 'asked'), ''),
    (Told('failed', 'failed'), ''), (Told('failed', 'rejected'), ''), (Told('failed', 'expired'), ''),
    (Told('failed', 'blocked'), ''), (Told('failed', 'not_available'), ''),
])
def test_may_it_have_happened_has_one_answer(said, answer):
    assert receipts.happened(said) == answer


def card(state, **more):
    return {'id': 'a-' + state, 'kind': 'agent.send_email', 'state': state, 'details': {'content_hash': 'h-' + state},
            **more}


def test_the_repeat_guard_reads_each_earlier_receipt_through_the_one_reader():
    """The check's planted mistake X2 (the guard reading the stored outcome): what a receipt tells can differ
    from the word stored on it, and the guard goes by what it tells."""
    base = {'id': 'r1', 'turn_id': None, 'job_id': None, 'approval_id': None, 'outcome_key': 'turn:t:c1',
            'action': 'Send an e-mail', 'kind': 'record', 'summary': 'To Ruth', 'created_at': '', 'updated_at': ''}
    # written before outcomes existed: done, nothing stated. Told as unknown, so not repeated by itself
    old = receipt_view({**base, 'status': 'done', 'detail': {'tool': 'send_email', 'content': DOOR}})
    assert unconfirmed_before([old])[DIGEST]['outcome'] == 'unknown'
    # a card that was approved and whose result never came back: the receipt still says it waits, the card
    # says unknown, and the card is what it tells
    waits = {**base, 'approval_id': 'a1', 'status': 'waiting_approval', 'detail': {
        'tool': 'send_email', 'content': DOOR, 'outcome': 'waiting',
        'allowed_by': receipts.by_approval('a1', state='waiting')}}
    assert unconfirmed_before([receipt_view(waits, {'id': 'a1', 'state': 'pending'})]) == {}
    assert unconfirmed_before([receipt_view(waits, {'id': 'a1', 'state': 'unknown'})])[DIGEST]['receipt_id'] == 'r1'
    # and one that says sent since ends it
    sent = receipt_view({**base, 'id': 'r2', 'status': 'done', 'detail': {
        'tool': 'send_email', 'content': DOOR, 'outcome': 'sent', 'allowed_by': by_rule('send')}})
    assert unconfirmed_before([old, sent]) == {}


# ------------------------------------------------------------------ B1: the turn fails after an unknown send


def left_running(w, turn_status=None):
    """The receipt `gate._started` writes before an "always" send, and the provider has the send; the process
    died before the end of the turn (`turn_status` None: its row is gone too)."""
    old_turn = str(uuid.uuid4())
    if turn_status:
        # the receipt was opened while its turn was the working one (the database takes it only then), and the turn
        # ended after that
        w.store.turns[old_turn] = {'id': old_turn, 'message': 'Tell Ruth', 'reply': '', 'status': 'working',
                                   'metrics': {}, 'created_at': '2026-10-29T05:00:00+00:00'}
        w.store.order.append(old_turn)
    key = f'turn:{old_turn}:c1'
    w.fake.actions.append({'tool': 'send_email', 'key': key, 'content': DOOR,
                           'receipt': {'id': 'm0', 'status': 'sent'}, 'workspace': w.ws, 'tags': {}})
    w.store.receipt(key, {'kind': 'record', 'status': 'running', 'action': 'Send an e-mail', 'summary': 'To Ruth',
                          'detail': {'tool': 'send_email', 'content': DOOR, 'allowed_by': by_rule('send')}},
                    turn_id=old_turn)
    if turn_status:
        w.store.turns[old_turn]['status'] = turn_status
    return key


@pytest.mark.parametrize('turn_status', [None, 'failed'])
def test_w2_a_receipt_left_running_by_a_dead_process_reads_unknown_and_is_not_sent_again(always, turn_status):
    """The check's probe W2. On the head of fix round 1: the view says running, the model reads waiting with no
    note, and the same request sends it a second time."""
    key = left_running(always, turn_status)
    (view,) = always.store.receipts()
    assert (view['status'], view['outcome'], view.get('left_running')) == ('unknown', 'unknown', True)
    (line,) = receipts.summary_for_model(always.store.receipts())
    assert (line['status'], line['outcome']) == ('unknown', 'unknown') and 'Not confirmed' in line['note']
    assert receipts.close_left_running(always.store, always.store.left_running()) == 1
    assert always.fake.count('send_email') == 1
    row = always.store.receipts_by_key[key]
    assert row['status'] == 'failed' and row['detail']['outcome'] == 'unknown'
    assert row['detail']['reason_code'] == 'uncertain' and receipts.LEFT_RUNNING in row['detail']['reason']
    assert row['detail']['allowed_by']['by'] == 'rule' and row['detail']['content'] == DOOR
    assert 'left_running' not in always.store.receipts()[0]


def test_an_action_in_flight_under_a_working_turn_says_running_and_still_stops_a_second_send(always):
    left_running(always, 'working')
    (view,) = always.store.receipts()
    assert (view['status'], view['outcome'], view.get('turn_state')) == ('running', 'waiting', 'working')
    assert always.store.left_running() == []
    assert receipts.close_left_running(always.store, always.store.receipts()) == 0
    assert unconfirmed_before(always.store.same_action('send_email', DOOR))[DIGEST]['outcome'] == 'waiting'


def test_closing_what_a_stopped_turn_left_running_touches_nothing_else(always):
    key = left_running(always, 'failed')
    done = always.store.receipt('turn:t:c9', {'kind': 'record', 'status': 'done', 'action': 'Send', 'summary': 'x',
                                              'detail': {'tool': 'send_email', 'content': {'to': ['a']},
                                                         'outcome': 'sent', 'allowed_by': by_rule('send')}})
    always.card('create_task', CONTENT['create_task'])
    assert [v['key'] for v in always.store.left_running()] == [key]
    assert receipts.close_left_running(always.store, always.store.left_running()) == 1
    assert always.store.left_running() == [] and always.store.receipts_by_key['turn:t:c9'] == done
    assert sorted(v['status'] for v in always.store.receipts()) == ['done', 'unknown', 'waiting_approval']
    # a view that does not say who allowed it is nothing this code wrote: left as it is, still read unknown
    assert receipts.left_running({'kind': 'record', 'detail': {'tool': 'send_email'}}) is None


# ------------------------------------------------------------------ handed over: the provider has not confirmed

# ------------------------------------------------------------------ B3: a long thread

@pytest.mark.parametrize('position', [0, 205])
def test_the_same_action_is_found_whether_or_not_it_is_on_the_receipts_page(position):
    rows = [stored(i) for i in range(206)]
    rows[position] = unknown_send(position)
    store = ChatRecords(Table(rows), 'ws', 'owner', 'c1')
    page = store.receipts()
    assert len(page) == 200 and any(row['kind'] == 'record' for row in page) == (position >= 6)
    action = unconfirmed_before(store.same_action('send_email', DOOR))
    assert action[DIGEST]['outcome'] == 'unknown'


def test_the_next_turns_model_gets_the_newest_receipts_each_with_what_it_must_not_say():
    """The check's planted mistakes X12 (the 12 oldest instead of the newest) and X5 (a waiting action without
    its note)."""
    def row(i, status, **detail):
        return receipt_view({'id': f'r{i}', 'kind': 'record', 'status': status, 'action': 'Send', 'summary': f'n{i}',
                             'detail': {'tool': 'send_email', 'allowed_by': by_rule('send'), **detail}})
    rows = [row(i, 'done', outcome='sent') for i in range(20)]
    rows += [row(20, 'running', outcome='waiting', receipt={'status': 'queued'}),
             row(21, 'failed', outcome='unknown', reason_code='uncertain')]
    lines = receipts.summary_for_model(rows)
    assert [x['what'] for x in lines] == [f'n{i}' for i in range(10, 22)], 'the newest twelve, oldest first'
    waiting, unknown = lines[-2], lines[-1]
    assert (waiting['status'], waiting['outcome']) == ('waiting', 'waiting')
    assert 'Never say it was done' in waiting['note'] and 'not confirmed it yet' in waiting['note']
    assert 'Not confirmed' in unknown['note'] and 'Never say it was done or that it failed' in unknown['note']
    assert all('note' not in x for x in lines[:-2]), 'a confirmed action carries no warning'


class Table:
    """The receipts table behind `ChatRecords`: `rows` is what the database holds for the thread, oldest first; the
    queries are answered as PostgREST would (order, limit, range), and each is kept."""

    def __init__(self, rows, turns=()):
        self.rows, self.turns, self.asked = list(rows), list(turns), []

    def table(self, name):
        return _Asked(self, name)


class _Asked:
    def __init__(self, db, name):
        self.db, self.name, self.q = db, name, {'table': name, 'eq': {}, 'order': [], 'or': None, 'is': {}}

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

    def or_(self, text):
        self.q['or'] = text
        return self

    def order(self, column, desc=False):
        self.q['order'].append((column, desc))
        return self

    def limit(self, n):
        self.q['limit'] = n
        return self

    def range(self, start, end):
        self.q['range'] = (start, end)
        return self

    def execute(self):
        self.db.asked.append(self.q)
        if self.name == 'kalmex_chat_turns':
            found = [t for t in self.db.turns if t['id'] in self.q['in'][1]]
        else:
            found = [r for r in self.db.rows if all(r.get(k) == v for k, v in self.q['eq'].items()
                                                    if k in ('status',))]
            if self.q['or']:
                digest = self.q['or'].split('detail->>content_hash.eq.')[1].split(',')[0]
                tool = self.q['or'].split('detail->>tool.eq.')[1].rstrip(')')
                found = [r for r in found if r['detail'].get('content_hash') == digest
                         or ('content_hash' not in r['detail'] and r['detail'].get('tool') == tool)]
            if self.q['order'] and self.q['order'][0][1]:
                found = list(reversed(found))
            if 'range' in self.q:
                found = found[self.q['range'][0]:self.q['range'][1] + 1]
            if 'limit' in self.q:
                found = found[:self.q['limit']]

        class Out:
            data = found
        return Out()


def stored(i, status='done', kind='read', **detail):
    entry = receipts.seal({'kind': kind, 'status': status, 'action': 'x', 'summary': f'n{i}', 'detail': detail})
    return {'id': f'r{i}', 'conversation_id': 'c1', 'turn_id': None, 'job_id': None, 'approval_id': None,
            'outcome_key': f'k{i}', 'part': '', 'action': 'x', 'kind': kind, 'status': entry['status'],
            'summary': f'n{i}', 'detail': entry['detail'], 'created_at': f'2026-11-13T10:{i // 60:02d}:{i % 60:02d}',
            'updated_at': ''}


def unknown_send(i, content=DOOR):
    return stored(i, 'failed', 'record', tool='send_email', content=content, allowed_by=by_rule('send'),
                  **receipts.no_answer(httpx.ReadTimeout('x')))


def test_the_database_store_reads_the_newest_receipts_of_a_thread():
    db = Table([stored(i) for i in range(260)])
    shown = ChatRecords(db, 'ws', 'owner', 'c1').receipts()
    assert [r['id'] for r in shown] == [f'r{i}' for i in range(60, 260)], 'the newest 200, oldest first'
    (q,) = db.asked
    assert q['order'] == [('created_at', True), ('id', True)] and q['limit'] == 200
    assert q['eq'] == {'user_id': 'ws', 'conversation_id': 'c1'}


def test_the_repeat_guard_asks_the_database_for_exactly_this_action_however_long_the_thread():
    from services.agent import store as store_mod
    other = {**DOOR, 'subject': 'Another door'}
    rows = [stored(i) for i in range(300)]
    rows.insert(3, unknown_send(900))                        # far back: older than every page of the thread
    rows.insert(4, unknown_send(901, other))                 # the same tool, another action
    db = Table(rows)
    same = ChatRecords(db, 'ws', 'owner', 'c1').same_action('send_email', DOOR)
    assert [r['id'] for r in same] == ['r900'] and unconfirmed_before(same)[DIGEST]['receipt_id'] == 'r900'
    (q,) = db.asked
    assert q['eq'] == {'user_id': 'ws', 'conversation_id': 'c1'}, 'this thread of this business only'
    assert q['or'] == (f'detail->>content_hash.eq.{DIGEST},'
                       'and(detail->>content_hash.is.null,detail->>tool.eq.send_email)')
    assert q['order'] == [('created_at', True), ('id', True)]
    # a receipt written before the hash was kept is found by its tool and compared here
    legacy = unknown_send(902)
    del legacy['detail']['content_hash']
    not_it = unknown_send(903, other)
    del not_it['detail']['content_hash']
    same = ChatRecords(Table([legacy, not_it]), 'ws', 'owner', 'c1').same_action('send_email', DOOR)
    assert [r['id'] for r in same] == ['r902']
    # more receipts of this action than one page holds: read back until one says whether it may have happened
    failed = dict(tool='send_email', content=DOOR, outcome='failed', reason='the service answered with an error',
                  allowed_by=by_rule('send'))
    many = [unknown_send(1)] + [stored(i, 'failed', 'record', **failed) for i in range(2, store_mod.SAME_ACTION_PAGE + 40)]
    db = Table(many)
    same = ChatRecords(db, 'ws', 'owner', 'c1').same_action('send_email', DOOR)
    assert len(db.asked) == 2 and same[0]['id'] == 'r1' and len(same) == len(many)
    assert unconfirmed_before(same)[DIGEST]['receipt_id'] == 'r1', 'a later failure settles nothing'
    # the newest one that may have happened decides: the pages behind it are not read
    db = Table(many + [stored(999, 'done', 'record', tool='send_email', content=DOOR, outcome='sent',
                              allowed_by=by_rule('send'))])
    same = ChatRecords(db, 'ws', 'owner', 'c1').same_action('send_email', DOOR)
    assert len(db.asked) == 1 and unconfirmed_before(same) == {}


def test_the_database_store_tells_an_action_in_flight_by_the_state_of_its_turn(monkeypatch):
    """The one stale-turn rule (services/chat_history.py `turn_state`, what offers Retry) decides."""
    from services import chat_history
    flying = {**stored(1, 'failed', 'record', tool='send_email', content=DOOR, outcome='failed',
                       allowed_by=by_rule('send')), 'status': 'running', 'turn_id': 't-live'}
    flying['detail'] = {'tool': 'send_email', 'content': DOOR, 'outcome': 'waiting',
                        'allowed_by': by_rule('send'), 'content_hash': DIGEST}
    dead = {**flying, 'id': 'r2', 'outcome_key': 'k2', 'turn_id': 't-dead'}
    gone = {**flying, 'id': 'r3', 'outcome_key': 'k3', 'turn_id': 't-gone'}
    now = 1_800_000_000.0
    monkeypatch.setattr(chat_history.time, 'time', lambda: now)

    def at(seconds_ago):
        from datetime import datetime, timezone
        return datetime.fromtimestamp(now - seconds_ago, timezone.utc).isoformat()
    turns = [{'id': 't-live', 'status': 'working', 'created_at': at(20), 'started_at': None, 'partial_at': None},
             {'id': 't-dead', 'status': 'working', 'created_at': at(chat_history.STALE_SECONDS + 5),
              'started_at': None, 'partial_at': None}]
    db = Table([flying, dead, gone], turns)
    store = ChatRecords(db, 'ws', 'owner', 'c1')
    shown = store.receipts()
    assert [(r['status'], r['outcome']) for r in shown] == [('running', 'waiting'), ('unknown', 'unknown'),
                                                            ('unknown', 'unknown')]
    assert [r.get('left_running') for r in shown] == [None, True, True] and shown[0]['turn_state'] == 'working'
    asked = [q for q in db.asked if q['table'] == 'kalmex_chat_turns']
    assert asked[0]['in'] == ('id', ['t-dead', 't-gone', 't-live']) and asked[0]['eq']['conversation_id'] == 'c1'
    assert [v['id'] for v in store.left_running()] == ['r2', 'r3']
    left = [q for q in db.asked if q['table'] == 'kalmex_agent_receipts'][-1]
    assert left['eq']['status'] == 'running' and left['is'] == {'job_id': 'null', 'approval_id': 'null'}
    # a thread with nothing in flight asks nothing about turns
    quiet = Table([stored(i) for i in range(5)])
    ChatRecords(quiet, 'ws', 'owner', 'c1').receipts()
    assert [q['table'] for q in quiet.asked] == ['kalmex_agent_receipts']


def test_every_receipt_that_holds_an_action_keeps_its_hash():
    sealed = receipts.seal({'kind': 'record', 'status': 'waiting_approval', 'detail': {'tool': 'send_email',
                                                                                     'content': DOOR}})
    assert sealed['detail']['content_hash'] == DIGEST == receipts.action_hash('send_email', DOOR)
    assert receipts.hash_of(sealed) == DIGEST
    assert receipts.hash_of({'detail': {'tool': 'send_email', 'content': DOOR}}) == DIGEST, 'an older receipt'
    assert 'content_hash' not in receipts.seal({'kind': 'read', 'status': 'done', 'detail': {}})['detail']
    assert receipts.hash_of({'detail': {'tool': 'send_email'}}) is None and receipts.hash_of({}) is None


# ------------------------------------------------------------------ B4: the ledger's tags

def test_a_ledger_row_shows_its_tag_only_to_a_caller_who_can_read_what_it_names():
    from services.usage.ledger import readable_tags, shown
    rows = [{'id': 1, 'build': 'turn:t1', 'cost_usd': '0.02'}, {'id': 2, 'build': 'turn:t1', 'cost_usd': '0.01'},
            {'id': 3, 'build': 'turn:t2', 'cost_usd': '0.03'}, {'id': 4, 'build': 'receipt:r1', 'cost_usd': '0.04'},
            {'id': 5, 'build': 'job:j1', 'cost_usd': '0.05'}, {'id': 6, 'build': '', 'cost_usd': '0.06'},
            {'id': 7, 'build': None, 'cost_usd': '0.07'}, {'id': 8, 'build': 'S18', 'cost_usd': '0.08'}]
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
    assert readable_tags(owner, 'ws', ['turn:t1', 'turn:nope', 'S18', '', None, 'turn:']) == {'turn:t1'}
    untagged = Ledger([], readable=['t1'])
    assert shown(untagged, 'ws', rows[5:7]) == rows[5:7] and not hasattr(untagged, 'asked'), 'no tag, no question'


class UsageDb:
    """What the usage routes read with the caller's own client: the ledger's rows of the business, and, under the
    row rules of this caller, the turns, receipts and jobs they can read (`readable`: their ids)."""

    def __init__(self, rows, readable=(), estimate=None):
        self.rows, self.readable, self.estimate, self.asked = rows, {str(x) for x in readable}, estimate, []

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
        self.db.asked.append(self.name)
        if self.name == 'kalmex_usage_ledger':
            found = [r for r in self.db.rows if all(r.get(k) == v for k, v in self.eqs.items())]
            if self.window:
                found = found[self.window[0]:self.window[1] + 1]
        else:
            wanted = self.ids if self.ids is not None else [str(self.eqs.get('id'))]
            found = [{'id': ref, 'conversation_id': 'c', 'context': {'estimate': self.db.estimate}} for ref in wanted
                     if ref in self.db.readable]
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
    """The two routes that show charges, called as a person whose row rules let `readable` through (the old job
    receipt route of kalmex_jobs is gone: a work item's cost is its ledger rows through work.items, S18 -
    REGISTRY-SLICE-2)."""
    from routers import usage as routes
    book = UsageDb(CHARGES, readable=readable, estimate={'usd': 0.1})
    monkeypatch.setattr(routes, 'get_supabase', lambda: book)
    return (asyncio.run(routes.ledger_rows(limit=30, offset=0, user_id='ws')),
            asyncio.run(routes.receipt('l1', user_id='ws')))


def test_a_member_reads_no_tag_of_the_owners_private_turns_from_the_usage_routes(monkeypatch):
    """The check's B4, through `GET /usage/ledger` and `/usage/receipts/{id}` (the row rules themselves are in the
    database test). On the head of fix round 1 every member read every tag."""
    page, one = as_person(monkeypatch, [])
    assert [r['build'] for r in page['charges']] == ['', '', ''] and page['next_offset'] is None
    assert [r['cost_usd'] for r in page['charges']] == ['0.02', '0.05', '0.01'], 'the rows themselves stay'
    assert one['charges'][0]['build'] == '' and one['total_usd'] == 0.02


def test_the_owner_reads_the_tags_of_their_own_turns_and_jobs_from_the_usage_routes(monkeypatch):
    page, one = as_person(monkeypatch, ['t1', 'j1'])
    assert [r['build'] for r in page['charges']] == ['turn:t1', 'job:j1', '']
    assert one['charges'][0]['build'] == 'turn:t1'


def test_a_shared_turn_is_shown_and_a_private_job_is_not(monkeypatch):
    page, _ = as_person(monkeypatch, ['t1'])
    assert [r['build'] for r in page['charges']] == ['turn:t1', '', '']


# ------------------------------------------------------------------ the rest of the check's report

def run_card(world, monkeypatch, limit=0.4):
    """The card's action through `chat_approvals.execute`, stopped at its time limit; (the card, its receipt)."""
    aid = world.card('create_task', CONTENT['create_task'])
    row = world.store.approvals_by_id[aid]
    monkeypatch.setattr(chat_approvals, 'RUN_TIMEOUT', limit)

    def finish(client, name, params):
        assert name == 'kalmex_chat_approval_finish'
        row.update(status='done' if params['p_ok'] else 'failed', error=params['p_error'],
                   result=params['p_result'])
        return dict(row)
    monkeypatch.setattr(chat_approvals, '_rpc', finish)
    final = asyncio.run(chat_approvals.execute(None, world.ws, dict(row, status='approved'), 'claim', 'owner'))
    return chat_approvals.view(final, 'owner'), world.receipt_of(aid)


def test_the_cards_time_limit_before_the_provider_was_asked_says_failed_on_the_card_and_the_receipt(world, monkeypatch):
    """The check's N2: the receipt said "Failed" and the card "Not confirmed" for one action on one screen."""
    from services.agent import autonomy

    async def never(*_):
        await asyncio.sleep(30)
    monkeypatch.setattr(autonomy, 'is_paused', never)
    shown, receipt = run_card(world, monkeypatch)
    assert world.fake.count('create_task') == 0
    assert (shown['state'], shown['action_outcome'], shown['error_code']) == ('failed', 'failed', 'action_not_started')
    assert (receipt['status'], receipt['outcome']) == ('failed', 'failed')
    assert shown['error'] == chat_approvals.ACTION_ERRORS['action_not_started']


def test_the_cards_time_limit_after_the_provider_took_it_says_not_confirmed_on_both(world, monkeypatch):
    install(world, Hangs)
    shown, receipt = run_card(world, monkeypatch)
    assert world.fake.count('create_task') == 1
    assert (shown['state'], shown['action_outcome'], shown['error_code']) == ('unknown', 'unknown', 'action_timeout')
    assert (receipt['status'], receipt['outcome']) == ('unknown', 'unknown')


def test_a_handler_that_never_says_whether_it_asked_is_not_known_at_the_time_limit(monkeypatch):
    async def run(ctx, payload):
        await asyncio.sleep(30)
    monkeypatch.setitem(chat_approvals.HANDLERS, 'other.thing', chat_approvals.ActionHandler(
        **{**chat_approvals.HANDLERS['agent.create_task'].__dict__, 'kind': 'other.thing', 'run': run}))
    monkeypatch.setattr(chat_approvals, 'RUN_TIMEOUT', 0.2)
    said = {}
    monkeypatch.setattr(chat_approvals, '_rpc', lambda client, name, params: said.update(params) or {})
    asyncio.run(chat_approvals.execute(None, 'ws', {'id': 'a1', 'kind': 'other.thing', 'conversation_id': 'c',
                                                    'payload': {}}, 'claim', 'owner'))
    assert said['p_error'] == chat_approvals.ACTION_ERRORS['action_timeout'] and said['p_ok'] is False


def test_w5_a_card_and_a_receipt_stored_before_this_round_say_one_word():
    """The check's probe W5: a pair as fix round 1 stored it (the card only knew "time limit", the receipt said it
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
    """The check's N3: `not_confirmed` had no words (a card shown failed with it would print the raw key). The words a card keeps
    are the English ones stored beside the code (ACTION_ERRORS); the sentences of the removed card (chat.card.actionError.*) are
    gone, and `action_failed` (a free error text) keeps no stored words: it is listed by the gap test of test_receipt_truth_fix.py."""
    codes = sorted(chat_approvals.ACTION_ERRORS) + ['action_failed']
    assert {'not_confirmed', 'action_timeout', 'action_not_started', 'action_unavailable'} <= set(codes)
    for code in sorted(chat_approvals.ACTION_ERRORS):
        assert chat_approvals.ACTION_ERRORS[code], code
        assert chat_approvals.error_code(chat_approvals.ACTION_ERRORS[code]) == code
    assert 'action_not_started' not in receipts.UNKNOWN_ERRORS, 'nothing was done: failed, never "not confirmed"'


def _no_row(at):
    """A business with no Region row at the instant `at` (S18 - BUSINESS-READ-S1-FIX: the old context block reads the
    step's one business snapshot)."""
    from services import business_context, workspace_settings
    return business_context.build('ws', workspace_settings.DEFAULT, saved=False, raw={}, name=None, at=at)
