"""RECEIPT-TRUTH: every action receipt states what happened, who allowed it and what it cost. Offline: a scripted
model (no AI call), the fictional business behind fake connectors, the in-memory store with single-use approvals.

  outcome      read from the provider's answer where the action is carried out (connectors.outcome_of, the typed
               result of `act`): a send is `sent` only when the provider said so; an answer that does not say is
               `unknown`, stored as it is and never as done. Every outward tool of the catalog, each outcome.
  allowed_by   the approval (its id and who approved), the "always" rule (its id and its words) or the person's
               own request; never empty for an outward action.
  cost         every paid call of a chat turn is tagged `turn:<id>`, what an outward action spends is tagged
               `receipt:<id>`; a turn's cost is the sum of its tag in the one usage ledger.
  old rows     a receipt written before these fields reads as `unknown` and "not recorded".
"""
from __future__ import annotations

import asyncio
import uuid
import pytest

from services.agent import autonomy, connectors, handlers, receipts
from services.agent.connectors import ActResult, outcome_of
from services.agent.gate import approval_payload
from services.agent.store import receipt_view
from tests.memory_store import MemoryStore
from services.agent.tools import CATALOG
from services.background import clock
from tests.agent_fakes import FakeConnectors, FakeWorld
from tests.older_rows import by_rule

NOW = '2026-10-29T07:30:00+02:00'
RUTH = 'ruth.bendavid@example.com'


class World:
    def __init__(self, modes=None, known=()):
        self.ws = 'receipt-truth-' + uuid.uuid4().hex[:8]
        clock.pin_timezone(self.ws, 'Asia/Jerusalem')
        self.store = MemoryStore(self.ws, 'owner', 'thread', modes=modes)
        # S18 - B6-P2-REDESIGN: an automatic send goes only to someone the person already sent to with their own
        # approval (services/agent/auto_send.py); `known` are such earlier sends, of other chats
        handlers.use_memory_store(self.ws, self.store)
        autonomy.set_memory_pause(self.ws, False)
        self.fake = FakeWorld()
        self.conn = FakeConnectors(self.fake)
        connectors.install(self.ws, self.conn)
        self.tid = None

    def card(self, tool, content, repeats=None):
        """A card of this tool with this content, as a turn puts it up, with its waiting receipt."""
        spec = next(s for s in CATALOG if s.name == tool)
        row = asyncio.run(self.store.propose(kind='agent.' + tool, title=spec.label, summary=spec.label,
                                             payload=approval_payload(tool, content, repeats=repeats), turn_id=None))
        self.store.receipt(f"approval:{row['id']}", {'kind': spec.kind, 'status': 'waiting_approval',
                                                     'action': spec.label, 'summary': spec.label,
                                                     'detail': {'tool': tool, 'content': content}},
                           approval_id=row['id'])
        return row['id']

    def decide(self, aid, approve=True):
        return asyncio.run(self.store.decide(aid, approve))

    def receipt_of(self, aid):
        return next(r for r in self.store.receipts() if r['approval_id'] == aid)

    def close(self):
        connectors.uninstall(self.ws)
        handlers.drop_memory_store(self.ws)
        autonomy.clear_memory_pause(self.ws)


@pytest.fixture
def world():
    w = World()
    yield w
    w.close()


# ------------------------------------------------------------------ the outcome, read from the provider's answer

ANSWERS = [
    # kind, the provider's answer, the outcome it shows
    ('send', {'id': 'm1', 'status': 'sent'}, 'sent'),
    ('send', {'id': 'm1', 'status': 'delivered'}, 'sent'),
    ('send', {'id': 'm1', 'sent': True}, 'sent'),
    ('pay', {'id': 'p1', 'status': 'sent'}, 'sent'),
    ('send', {'id': 'm1', 'at': 1.0}, 'unknown'),                     # an id and a time: accepted, nothing more
    ('send', {'id': 'm1', 'status': 'accepted'}, 'unknown'),
    ('send', {'id': 'm1', 'status': 'done'}, 'unknown'),              # "done" is not the word of a delivered send
    ('send', {'id': 'm1', 'ok': True}, 'unknown'),
    ('send', {'id': 'm1', 'sent': 'yes'}, 'unknown'),
    ('send', {'id': 'm1', 'status': ['sent']}, 'unknown'),
    ('send', {}, 'unknown'),
    ('send', None, 'unknown'),
    ('send', 'sent', 'unknown'),
    ('send', {'status': 'queued'}, 'waiting'),
    ('post', {'status': 'scheduled'}, 'waiting'),
    ('send', {'status': 'bounced'}, 'failed'),
    ('send', {'status': 'sent', 'error': 'mailbox full'}, 'failed'),
    ('record', {'ok': False}, 'failed'),
    ('record', {'status': 'error'}, 'failed'),
    ('delete', {'status': 'cancelled'}, 'failed'),
    ('record', {'id': 'e1', 'status': 'created'}, 'done'),
    ('post', {'status': 'published'}, 'done'),
    ('delete', {'status': 'deleted'}, 'done'),
    ('schedule', {'ok': True}, 'done'),
    ('record', {'id': 'e1'}, 'unknown'),
    ('record', {'status': 'partial'}, 'unknown'),
    ('record', {'status': 'unknown'}, 'unknown'),
    ('record', {'status': 'sent'}, 'unknown'),                        # not the word of a record that was changed
    ('in_app', {'status': 'done'}, 'unknown'),                        # a kind not known here
    ('', {'status': 'sent'}, 'unknown'),
]


@pytest.mark.parametrize('kind,answer,outcome', ANSWERS)
def test_the_outcome_is_read_from_what_the_provider_answered(kind, answer, outcome):
    assert outcome_of(kind, answer) == outcome


def test_a_result_that_is_not_typed_states_no_outcome():
    assert ActResult.read({'id': 'send_email-1', 'at': 1.0}).outcome == 'unknown'
    assert ActResult.read(None).outcome == 'unknown' and ActResult.read(None).answer == {}
    assert ActResult('delivered-maybe', {'id': 1}).outcome == 'unknown'
    kept = ActResult('sent', {'id': 'm1', 'status': 'sent'}).as_dict()
    assert ActResult.read(kept) == ActResult('sent', {'id': 'm1', 'status': 'sent'})


# ------------------------------------------------------------------ every outward tool of the catalog, each outcome

CONTENT = {
    'add_calendar_block': {'title': 'Supplier meeting', 'start': '2026-11-20T10:00:00', 'end': '2026-11-20T11:00:00'},
    'create_task': {'title': 'Call the supplier'},
    'save_customer': {'name': 'Tom Baker', 'email': 'tom@example.com'},
    'delete_email': {'id': 'm-17'},
    'forget': {'fact': 'the old supplier'},
    'send_email': {'to': ['ruth@example.com'], 'subject': 'Order', 'text': 'Hello Ruth'},
}
# what the provider says -> (the outcome on the receipt, the state its readers get, the card's state): the state
# follows the outcome everywhere (fix round 1): not confirmed is never "failed", handed over is never "done"
SAID = {
    'confirmed': (None, 'confirmed', 'done', 'done'),
    'queued': ({'status': 'queued'}, 'waiting', 'waiting', 'waiting'),
    'an error': ({'status': 'error', 'error': 'quota'}, 'failed', 'failed', 'failed'),
    'an id only': ({}, 'unknown', 'unknown', 'unknown'),
    'accepted': ({'status': 'accepted'}, 'unknown', 'unknown', 'unknown'),
}


def test_the_cases_cover_every_outward_tool_of_the_catalog():
    outward = {s.name for s in CATALOG if s.outward and s.kind != 'money'}
    assert outward == set(CONTENT)


@pytest.mark.parametrize('tool', sorted(CONTENT))
@pytest.mark.parametrize('said', sorted(SAID))
def test_an_approved_action_keeps_the_outcome_its_provider_answered(world, tool, said):
    answer, outcome, status, state = SAID[said]
    spec = next(s for s in CATALOG if s.name == tool)
    if answer is not None:
        world.fake.answers[tool] = answer
    if outcome == 'confirmed':
        outcome = 'sent' if spec.kind in ('send', 'pay') else 'done'
    aid = world.card(tool, CONTENT[tool])
    waiting = world.receipt_of(aid)
    assert waiting['outcome'] == 'waiting' and waiting['status'] == 'waiting_approval'
    assert waiting['allowed_by'] == {'by': 'approval', 'approval_id': aid, 'state': 'waiting'}
    card = world.decide(aid)
    assert world.fake.count(tool) == 1 and card['state'] == state
    assert card['action_outcome'] == outcome, 'the card and the receipt tell the same outcome'
    r = world.receipt_of(aid)
    assert (r['outcome'], r['status']) == (outcome, status), r
    assert r['detail']['outcome'] == outcome
    assert r['allowed_by'] == {'by': 'approval', 'approval_id': aid, 'state': 'approved', 'approved_by': 'owner'}
    if said != 'confirmed':
        assert r['outcome'] not in ('sent', 'done') and r['status'] != 'done'
    if outcome == 'unknown':
        assert r['detail']['reason_code'] == 'uncertain' and 'not confirmed' in card['error']
        assert card['error_code'] == 'not_confirmed'
    world.decide(aid)
    assert world.fake.count(tool) == 1, 'an unconfirmed action is never repeated by itself'


@pytest.mark.parametrize('tool', sorted(CONTENT))
def test_an_approved_action_whose_connection_fails_is_failed_with_who_approved(world, tool):
    world.fake.failures[tool] = 'error'
    aid = world.card(tool, CONTENT[tool])
    assert world.decide(aid)['state'] == 'failed'
    r = world.receipt_of(aid)
    assert (r['outcome'], r['status']) == ('failed', 'failed') and '503' in r['detail']['reason']
    assert r['allowed_by']['by'] == 'approval' and r['allowed_by']['approved_by'] == 'owner'


def test_a_rejected_card_never_ran_and_its_receipt_says_so(world):
    aid = world.card('create_task', CONTENT['create_task'])
    world.decide(aid, approve=False)
    r = world.receipt_of(aid)
    assert world.fake.count() == 0 and (r['status'], r['outcome']) == ('rejected', 'failed')


# ------------------------------------------------------------------ who allowed it


def test_approved_record_keeps_the_provider_title_in_the_log(world):
    world.fake.answers['create_task'] = {'status': 'done', 'title': 'Stored call', 'due_day': '2026-12-28'}
    aid = world.card('create_task', CONTENT['create_task'])
    assert world.decide(aid)['state'] == 'done'
    assert world.receipt_of(aid)['summary'] == (
        'Stored call, Monday 28 Dec. Open Tasks to see it, or ask me for your tasks.')


def test_an_approved_send_is_allowed_by_the_approval_and_who_approved(world):
    aid = world.card('create_task', CONTENT['create_task'])
    waiting = world.receipt_of(aid)
    assert waiting['allowed_by'] == {'by': 'approval', 'approval_id': aid, 'state': 'waiting'}
    assert world.decide(aid)['state'] == 'done'
    rec = world.receipt_of(aid)
    assert (rec['status'], rec['outcome']) == ('done', 'done') and rec['id'] == waiting['id']
    assert rec['allowed_by'] == {'by': 'approval', 'approval_id': aid, 'state': 'approved', 'approved_by': 'owner'}
    assert rec['cost_tags']['receipt'] == f"receipt:{rec['id']}"


def test_a_stored_read_keeps_its_requesting_person(world):
    tid = str(uuid.uuid4())
    row = world.store.receipt(f'turn:{tid}:read', {'action': 'Search CRM', 'kind': 'read', 'status': 'done',
                              'summary': 'Read the customer record',
                              'detail': {'tool': 'search_crm', 'outcome': 'done',
                                         'allowed_by': receipts.by_request(tid, person_id='owner')}}, turn_id=tid)
    view = receipt_view(row)
    assert view['outcome'] == 'done'
    assert view['allowed_by'] == {'by': 'request', 'turn_id': tid, 'person_id': 'owner'}


def test_archived_receipts_keep_each_original_outcome_and_authorization(world):
    tid = str(uuid.uuid4())
    author = receipts.by_request(tid, person_id='owner')
    entries = [('read', 'failed', 'failed', author), ('record', 'done', 'done', by_rule('record')),
               ('send', 'blocked', 'failed', {'by': 'nobody', 'ran': False}),
               ('money', 'blocked', 'failed', {'by': 'nobody', 'ran': False}),
               ('draft', 'done', 'done', author)]
    for n, (kind, status, outcome, authority) in enumerate(entries):
        row = world.store.receipt(f'turn:{tid}:{n}', {'kind': kind, 'status': status, 'action': kind, 'summary': kind,
                                 'detail': {'outcome': outcome, 'allowed_by': authority}}, turn_id=tid)
        view = receipt_view(row)
        assert view['allowed_by'] == authority and view['outcome'] == outcome
        assert view['detail']['allowed_by'] == authority and view['detail']['outcome'] == outcome


def test_a_receipt_of_an_outward_action_that_ran_is_refused_without_who_allowed_it(world):
    entry = {'kind': 'send', 'status': 'done', 'action': 'Send e-mail', 'summary': 'x',
             'detail': {'tool': 'send_email', 'outcome': 'sent', 'receipt': {'status': 'sent'}}}
    with pytest.raises(ValueError):
        world.store.receipt('turn:t:c1', entry)
    with pytest.raises(ValueError):
        receipts.seal({**entry, 'detail': {**entry['detail'], 'allowed_by': {}}})
    assert not world.store.receipts()


def test_a_done_without_the_providers_word_is_refused_and_an_unknown_one_is_kept_unknown(world):
    """Whatever writes it: a status alone never makes an outward action done (fix round 1: it is refused when
    written), and a stated unknown is stored closed and read as unknown, never as failed."""
    allowed = by_rule('send')
    with pytest.raises(ValueError):
        world.store.receipt('turn:t:c2', {'kind': 'send', 'status': 'done', 'action': 'Send e-mail', 'summary': 'x',
                                          'detail': {'tool': 'send_email', 'allowed_by': allowed}})
    row = world.store.receipt('turn:t:c2', {'kind': 'send', 'status': 'done', 'action': 'Send e-mail', 'summary': 'x',
                                            'detail': {'tool': 'send_email', 'outcome': 'unknown',
                                                       'allowed_by': allowed}})
    assert (row['status'], row['detail']['outcome'], row['detail']['reason_code']) == ('failed', 'unknown', 'uncertain')
    (shown,) = world.store.receipts()
    assert (shown['status'], shown['outcome']) == ('unknown', 'unknown')
    row = world.store.receipt('turn:t:c3', {'kind': 'send', 'status': 'failed', 'action': 'Send e-mail',
                                            'summary': 'x', 'detail': {'outcome': 'sent', 'allowed_by': allowed}})
    assert row['detail']['outcome'] == 'failed', 'a failed receipt cannot say sent'


# ------------------------------------------------------------------ the cost, by tag

class Ledger:
    """The usage ledger's rows behind the queries `cost_by_tag` makes: whether the caller can read what the tag
    names (the turn, the receipt or the job: `readable` holds the ids this caller's row rules let through), then
    the tag's charges, page by page."""

    def __init__(self, rows, readable=()):
        self.rows, self.readable, self.pages = rows, {str(x) for x in readable}, 0

    def table(self, name):
        assert name in ('kalmex_usage_ledger', 'kalmex_chat_turns', 'kalmex_agent_receipts', 'kalmex_jobs')
        return _Query(self, name)


class _Query:
    def __init__(self, ledger, name):
        self.ledger, self.name, self.filters, self.window = ledger, name, {}, None

    def select(self, *_):
        return self

    def eq(self, column, value):
        self.filters[column] = value
        return self

    def in_(self, column, values):
        assert column == 'id'
        self.many = [str(v) for v in values]
        return self

    def order(self, *_, **__):
        return self

    def limit(self, *_):
        return self

    def range(self, start, end):
        self.window = (start, end)
        return self

    def execute(self):
        if self.name != 'kalmex_usage_ledger':
            self.ledger.asked = getattr(self.ledger, 'asked', 0) + 1
            wanted = getattr(self, 'many', None) or [str(self.filters.get('id'))]
            found = [{'id': ref} for ref in wanted if ref in self.ledger.readable]
        else:
            found = [r for r in self.ledger.rows if all(r.get(k) == v for k, v in self.filters.items())]
            assert self.window is not None, 'the charges are read in pages'
            self.ledger.pages += 1
            found = found[self.window[0]:self.window[1] + 1]

        class Out:
            data = found
        return Out()


def test_what_an_approved_action_spends_is_tagged_with_its_receipt(world):
    aid = world.card('create_task', CONTENT['create_task'])
    world.decide(aid)
    rec = world.receipt_of(aid)
    assert world.fake.actions[0]['tags'].get('build') == f"receipt:{rec['id']}" == rec['cost_tags']['receipt']


def test_the_cost_of_an_archived_job_receipt_stays_with_the_job():
    job = str(uuid.uuid4())
    view = receipt_view({'id': 'archived-receipt', 'job_id': job, 'turn_id': str(uuid.uuid4()), 'status': 'done',
                         'kind': 'record', 'detail': {'outcome': 'done', 'allowed_by': by_rule('record')}})
    assert view['cost_tags'] == {'receipt': None, 'turn': None, 'job': f'job:{job}'}
    assert view['allowed_by'] == by_rule('record') and view['outcome'] == 'done'


# ------------------------------------------------------------------ receipts written before these fields

OLD = {'id': 'r1', 'turn_id': None, 'job_id': None, 'approval_id': None, 'part': '', 'action': 'Send e-mail',
       'kind': 'send', 'summary': 'To ruth', 'created_at': '', 'updated_at': ''}


@pytest.mark.parametrize('status,outcome', [('done', 'unknown'), ('failed', 'failed'), ('blocked', 'failed'),
                                            ('rejected', 'failed'), ('waiting_approval', 'waiting'),
                                            ('running', 'unknown')])
def test_an_older_receipt_stays_readable_and_guesses_nothing(status, outcome):
    old = receipt_view({**OLD, 'status': status, 'detail': {'tool': 'send_email',
                                                            'receipt': {'id': 'send_email-1', 'at': 1.0}}})
    assert old['outcome'] == outcome and old['allowed_by'] == {'by': 'not recorded'}
    # the state its readers get follows the outcome: an old "done" send nobody confirmed reads "unknown", and so
    # does one left "running" that no turn is working on (fix round 2: nothing says "Running" for ever)
    assert old['status'] == ('unknown' if outcome == 'unknown' else status)
    assert old['cost_tags'] == {'receipt': 'receipt:r1', 'turn': None, 'job': None}
    assert 'outcome' not in old['detail'], 'nothing is written back on an old receipt'


def test_an_action_in_flight_says_running_only_while_its_turn_works():
    row = {**OLD, 'turn_id': 't1', 'status': 'running', 'detail': {'tool': 'send_email', 'content': {'to': ['x']}}}
    working = receipt_view(row, None, 'working')
    assert (working['status'], working['outcome'], working.get('turn_state')) == ('running', 'waiting', 'working')
    assert 'left_running' not in working
    for state in (None, 'failed', 'stopped', 'done'):
        left = receipt_view(row, None, state)
        assert (left['status'], left['outcome'], left.get('left_running')) == ('unknown', 'unknown', True), state


def test_a_card_done_whose_receipt_was_never_updated_is_unknown_not_sent():
    row = {**OLD, 'approval_id': 'a1', 'status': 'waiting_approval',
           'detail': {'outcome': 'waiting', 'allowed_by': {'by': 'approval', 'approval_id': 'a1', 'state': 'waiting'}}}
    shown = receipt_view(row, {'id': 'a1', 'state': 'done'})
    assert (shown['status'], shown['outcome']) == ('unknown', 'unknown')
    settled = {**row, 'status': 'failed', 'detail': {**row['detail'], 'outcome': 'unknown'}}
    assert receipt_view(settled, {'id': 'a1', 'state': 'done'})['outcome'] == 'unknown'
