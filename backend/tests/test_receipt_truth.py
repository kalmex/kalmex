"""Every action receipt states what happened and who allowed it. Offline: the program's own run of an approved action
(tests/approved_action.py) against a provider that answers as the test says, and stored rows.

  outcome      what the calendar or the customer list answered: only the receipt of what is there now is done; no answer, and one
               that names nothing, are `unknown`, stored as that and never as done or failed.
  allowed_by   the approval (its id and who approved), the "always" rule (its id and its words) or the person's
               own request; never empty for an outward action.
  cost         `cost_tags` names the tags of the one usage ledger a receipt's cost is read from.
  old rows     a receipt written before these fields reads as `unknown` and "not recorded".
"""
from __future__ import annotations

import uuid

import httpx
import pytest

from services.agent import receipts
from services.agent.connectors import NotConnected, ToolFailed
from services.agent.store import receipt_view
from services.connectors import calendar
from services.mind import actions
from tests.approved_action import CONTENT, MADE, World
from tests.older_rows import by_rule


@pytest.fixture
def world(monkeypatch):
    return World(monkeypatch)


# ------------------------------------------------------------------ every action a connection carries out, each answer

# what the connection says -> the one outcome the card and the line in the Action log tell
SAID = {
    'done': (None, 'done'),
    'it took it and did not say what became of it': (calendar.NoAnswer('e-1'), 'unknown'),
    'a refusal': (ToolFailed('the service answered with an error (503)'), 'failed'),
    'not connected': (NotConnected('This account is not connected.'), 'failed'),
    'no answer in time': (httpx.ReadTimeout('the answer did not come back'), 'unknown'),
    'a dropped line': (httpx.RemoteProtocolError('closed'), 'unknown'),
}


def test_the_cases_cover_every_action_of_kalmex_that_a_connection_carries_out():
    assert set(actions.MODE) - set(actions.OWN) == set(CONTENT)


@pytest.mark.parametrize('tool', sorted(CONTENT))
@pytest.mark.parametrize('said', sorted(SAID))
def test_an_approved_action_keeps_the_outcome_its_provider_answered(world, tool, said):
    answer, outcome = SAID[said]
    if answer is not None:
        world.provider.said[tool] = answer
    card, line = world.approve(tool)
    aid = world.row['id']
    (asked, content, key), = world.provider.asked
    assert (asked, key) == (tool, f'approval:{aid}' if tool == 'add_calendar_block' else None), 'asked once, a calendar under the key of the card'
    assert content == CONTENT[tool], 'with exactly what stands on the card'
    assert (card['state'], card['action_outcome']) == (line['status'], line['outcome']) == (outcome, outcome)
    assert line['detail']['outcome'] == outcome and line['key'] == f'approval:{aid}'
    assert line['allowed_by'] == {'by': 'approval', 'approval_id': aid, 'state': 'approved', 'approved_by': 'owner'}
    if outcome == 'unknown':
        assert card['error_code'] == 'not_confirmed' and 'not confirmed' in card['error']
        assert actions.state_of(world.row) == 'unsure', 'the card beside the chat does not call it failed'
    else:
        assert actions.state_of(world.row) == outcome
    if said in ('a refusal', 'not connected'):
        assert card['error'] == str(answer) and card['error'] in line['summary']
    if said == 'done':
        assert world.row['result']['receipt'] == MADE[tool]


@pytest.mark.parametrize('answer', [{}, {'name': 'Tom Baker'}])
def test_a_saved_customer_is_done_only_with_the_row_the_customer_list_wrote(world, answer):
    world.provider.said['save_customer'] = answer
    card, line = world.approve('save_customer')
    assert (card['state'], line['outcome']) == ('unknown', 'unknown'), 'no row came back: never done'


@pytest.mark.parametrize('tool, content', [('add_calendar_block', {'start': '2026-11-20T10:00', 'end': '2026-11-20T11:00'}), ('save_customer', {'email': 'tom@example.com'}),
                                           ('save_customer', {'name': 'Tom Baker', 'notes': 'x' * 1001}), ('delete_everything', {'name': 'x'})])
def test_what_can_not_be_done_fails_before_anything_is_asked(world, tool, content):
    """A block without a title, a customer without a name, notes longer than a card shows, and a tool nobody has."""
    card, _ = world.approve(tool, content)
    assert world.provider.asked == [] and card['state'] == 'failed'


def test_an_action_of_a_paused_business_never_reaches_the_provider(world):
    world.paused = True
    card, line = world.approve('save_customer')
    assert world.provider.asked == [] and line is None
    assert (card['state'], card['action_outcome'], card['error_code']) == ('failed', 'failed', 'action_failed')


# ------------------------------------------------------------------ who allowed it

def test_a_stored_read_keeps_its_requesting_person():
    tid = str(uuid.uuid4())
    view = receipt_view(receipts.seal({'action': 'Find a customer', 'kind': 'read', 'status': 'done',
                                       'summary': 'Read the customer record',
                                       'detail': {'tool': 'find_customer', 'outcome': 'done',
                                                  'allowed_by': receipts.by_request(tid, person_id='owner')}}, turn_id=tid))
    assert view['outcome'] == 'done'
    assert view['allowed_by'] == {'by': 'request', 'turn_id': tid, 'person_id': 'owner'}


def test_archived_receipts_keep_each_original_outcome_and_authorization():
    tid = str(uuid.uuid4())
    author = receipts.by_request(tid, person_id='owner')
    entries = [('read', 'failed', 'failed', author), ('record', 'done', 'done', by_rule('record')),
               ('send', 'blocked', 'failed', {'by': 'nobody', 'ran': False}),
               ('money', 'blocked', 'failed', {'by': 'nobody', 'ran': False}),
               ('draft', 'done', 'done', author)]
    for kind, status, outcome, authority in entries:
        view = receipt_view(receipts.seal({'kind': kind, 'status': status, 'action': kind, 'summary': kind,
                                           'detail': {'outcome': outcome, 'allowed_by': authority}}, turn_id=tid))
        assert view['allowed_by'] == authority and view['outcome'] == outcome
        assert view['detail']['allowed_by'] == authority and view['detail']['outcome'] == outcome


def test_a_receipt_of_an_outward_action_that_ran_is_refused_without_who_allowed_it():
    entry = {'kind': 'send', 'status': 'done', 'action': 'Send e-mail', 'summary': 'x',
             'detail': {'tool': 'send_email', 'outcome': 'sent', 'receipt': {'status': 'sent'}}}
    with pytest.raises(ValueError):
        receipts.seal(entry)
    with pytest.raises(ValueError):
        receipts.seal({**entry, 'detail': {**entry['detail'], 'allowed_by': {}}})


def test_a_done_without_the_providers_word_is_refused_and_an_unknown_one_is_kept_unknown():
    """Whatever writes it: a status alone never makes an outward action done (it is refused when
    written), and a stated unknown is stored closed and read as unknown, never as failed."""
    allowed = by_rule('send')

    def sealed(status, **detail):
        return receipts.seal({'kind': 'send', 'status': status, 'action': 'Send e-mail', 'summary': 'x',
                              'detail': {'tool': 'send_email', 'allowed_by': allowed, **detail}})
    with pytest.raises(ValueError):
        sealed('done')
    row = sealed('done', outcome='unknown')
    assert (row['status'], row['detail']['outcome'], row['detail']['reason_code']) == ('failed', 'unknown', 'uncertain')
    shown = receipt_view(row)
    assert (shown['status'], shown['outcome']) == ('unknown', 'unknown')
    assert sealed('failed', outcome='sent')['detail']['outcome'] == 'failed', 'a failed receipt cannot say sent'


# ------------------------------------------------------------------ the cost, by tag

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
    # does one left "running" that no turn is working on (nothing says "Running" for ever)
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
