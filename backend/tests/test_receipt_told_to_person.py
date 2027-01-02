"""What the person is told follows the receipt.

An outcome stored beside the status is not enough: a reader of the status alone would say "Failed" for what is not
known, and "Done" for what the provider only queued. This file holds such inputs and their tests:

  one reader      `receipts.told` is the one way an outcome is read: the approval card and the receipt view. Unknown says
                  "Not confirmed"; waiting says "Waiting for the provider"; only sent or done says done.
  no answer       once the provider was asked, a timeout, a dropped line or the card's time limit is unknown.
                  Before that: failed.
  seal            an outward done without its outcome or without who allowed it is refused; a kind not known here
                  is never done.
  cost by tag     every page of a tag's charges is read; a tag's cost is read only where the turn, the receipt or
                  the job itself can be read.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from services import chat_approvals
from services.agent import connectors, receipts
from services.agent.store import receipt_view
from tests.approved_action import Ledger, World

LOCALES = Path(__file__).resolve().parents[2] / 'frontend/src/shell/i18n/locales'
EN = json.loads((LOCALES / 'en.json').read_text('utf-8'))


@pytest.fixture
def world(monkeypatch):
    return World(monkeypatch)


# ------------------------------------------------------------------ the words the cards show

def shown_state(item) -> str:
    """The state a card shows, read the way the page reads it."""
    card = 'action_outcome' in item or 'can_decide' in item          # an approval: `outcome` there is the decision's
    state = item.get('state') or item.get('status')
    outcome = item.get('action_outcome') if card else item.get('outcome')
    if state == 'unknown' or outcome == 'unknown':
        return 'unknown'
    if state == 'waiting' or (outcome == 'waiting' and state in ('done', 'failed')):
        return 'waiting'
    if state == 'done' and outcome and outcome not in ('sent', 'done'):
        return 'failed' if outcome == 'failed' else 'unknown'
    return state


def card_words(card) -> list:
    """What the approval tells the person, as codes: its state, and for a failed one the error code it keeps. (The English
    sentences were drawn by the removed ApprovalCard; the codes are what the backend writes and what a screen must word.)"""
    state = shown_state(card)
    out = [state]
    if state == 'failed' and (card.get('error_code') or card.get('error')):
        out.append(card.get('error_code') or 'action_failed')
    return out


def receipt_words(r) -> list:
    """What the receipt row tells the person, as codes: its state and, unless done, its reason code."""
    state = shown_state(r)
    code = 'uncertain' if state == 'unknown' else 'waiting_provider' if state == 'waiting' else \
        (r.get('detail') or {}).get('reason_code') or ''
    out = [state]
    if state != 'done' and code:
        out.append(code)
    return out


# The approval chip and the request row use the same family of action sentences.
LIVE_WORD_FAMILIES = ('chat.actionOutcome.',)
NO_WORDS_YET = set()


# the reasons that stand on receipts of earlier versions; the log still shows those rows
EARLIER_REASONS = {'not_available', 'blocked', 'already', 'not_connected', 'not_supported', 'needs_the_owner', 'not_allowed', 'other',
                   'switched_off', 'timeout', 'already_running', 'missing_details', 'unknown_recipient', 'clash'}


def backend_codes() -> set:
    codes = set(receipts.WAITING) | set(chat_approvals.ACTION_ERRORS) | EARLIER_REASONS
    codes |= {'action_failed', 'service_error', 'uncertain', 'waiting_provider', 'unknown', 'waiting', 'done', 'failed'}
    return codes


def test_every_state_reason_and_error_code_a_stored_row_can_hold_has_words_a_person_sees():
    live = {key.removeprefix(prefix) for prefix in LIVE_WORD_FAMILIES for key, words in EN.items()
            if key.startswith(prefix) and isinstance(words, str) and words.strip()}
    gap = backend_codes() - live
    assert gap == NO_WORDS_YET == set(), f'backend codes without action sentences: {sorted(gap)}'


SAYS = {     # the provider's answer -> the outcome, what the card tells, what the receipt row tells (codes)
    'done': ({'customer_id': 'c-1', 'name': 'x'}, 'done', ['done'], ['done']),
    'nothing named': ({'status': 'accepted'}, 'unknown', ['unknown'], ['unknown', 'uncertain']),
    'no answer': (httpx.ReadTimeout('the answer did not come back'), 'unknown', ['unknown'], ['unknown', 'uncertain']),
    'refused': (connectors.ToolFailed('the service answered with an error (503)'), 'failed', ['failed', 'action_failed'], ['failed']),
}


@pytest.mark.parametrize('said', sorted(SAYS))
def test_the_card_and_the_receipt_say_what_the_outcome_says(world, said):
    answer, outcome, on_card, on_receipt = SAYS[said]
    world.provider.said['save_customer'] = answer
    card, r = world.approve('save_customer')
    assert card['action_outcome'] == r['outcome'] == outcome and len(world.provider.asked) == 1
    assert card_words(card) == on_card and receipt_words(r) == on_receipt
    if outcome != 'failed':
        assert 'failed' not in on_card + on_receipt
    if outcome != 'done':
        assert 'done' not in on_card + on_receipt and card['state'] != 'done' and r['status'] != 'done'


OLD = {'id': 'r1', 'turn_id': None, 'job_id': None, 'approval_id': 'a1', 'part': '', 'action': 'Send e-mail',
       'kind': 'record', 'summary': 'x', 'created_at': '', 'updated_at': ''}
WAITING_ROW = {**OLD, 'status': 'waiting_approval',
               'detail': {'outcome': 'waiting', 'allowed_by': {'by': 'approval', 'approval_id': 'a1',
                                                               'state': 'waiting'}}}


# the words an approval keeps when its action's result is not known (read with .get so this file is collected, and
# its tests fail one by one, on a tree without the fix)
NOT_CONFIRMED = chat_approvals.ACTION_ERRORS.get('not_confirmed', 'not_confirmed is not a known error')


def approval(**row):
    return chat_approvals.view({'id': 'a1', 'conversation_id': 'c', 'kind': 'agent.send_email', 'author_id': 'owner',
                                **row}, 'owner')


def test_vg_the_readers_of_an_approval_whose_result_never_came_back():
    old = (datetime.now(timezone.utc) - timedelta(minutes=11)).isoformat()
    never = approval(status='approved', decided_at=old)
    assert (never['state'], never['action_outcome']) == ('unknown', 'unknown')
    unknown = receipt_view(WAITING_ROW, never)
    timeout = receipt_view(WAITING_ROW, approval(status='failed', error=chat_approvals.ACTION_ERRORS['action_timeout']))
    assert (unknown['status'], unknown['outcome']) == ('unknown', 'unknown')
    assert (timeout['status'], timeout['outcome']) == ('unknown', 'unknown')
    # a receipt the base stored as "may have happened; not repeated" (no outcome field, reason code uncertain)
    base = receipt_view({**OLD, 'approval_id': None, 'status': 'failed',
                         'detail': {'tool': 'send_email', 'reason': 'may have happened; not repeated',
                                    'reason_code': 'uncertain'}})
    assert (base['status'], base['outcome']) == ('unknown', 'unknown')
    assert receipt_words(base) == ['unknown', 'uncertain']


@pytest.mark.parametrize('row,state,outcome', [
    ({'status': 'pending'}, 'pending', 'waiting'),
    ({'status': 'approved', 'decided_at': 'now'}, 'approved', 'waiting'),
    ({'status': 'rejected'}, 'rejected', 'failed'),
    ({'status': 'done', 'result': {'outcome': 'sent'}}, 'done', 'sent'),
    ({'status': 'done', 'result': {'outcome': 'done'}}, 'done', 'done'),
    ({'status': 'done', 'result': {'outcome': 'waiting'}}, 'waiting', 'waiting'),
    ({'status': 'done', 'result': {'outcome': 'unknown'}}, 'unknown', 'unknown'),
    ({'status': 'done', 'result': {'summary': 'x'}}, 'unknown', 'unknown'),       # a card of before outcomes
    ({'status': 'failed', 'error': 'the service answered with an error (503)'}, 'failed', 'failed'),
    ({'status': 'failed', 'error': NOT_CONFIRMED}, 'unknown', 'unknown'),
    ({'status': 'failed', 'error': chat_approvals.ACTION_ERRORS['action_timeout']}, 'unknown', 'unknown'),
    ({'status': 'failed', 'error': chat_approvals.ACTION_ERRORS['action_unavailable']}, 'failed', 'failed'),
])
def test_the_approval_card_tells_its_state_through_the_one_reader(row, state, outcome):
    if row.get('decided_at') == 'now':
        row = {**row, 'decided_at': datetime.now(timezone.utc).isoformat()}
    card = approval(**row)
    assert (card['state'], card['action_outcome']) == (state, outcome)
    assert receipts.told(approval=card) == receipts.told(approval={**row, 'kind': 'agent.send_email',
                                                                 'state': card['state']})
    seen = receipt_view(WAITING_ROW, card)
    assert seen['outcome'] == outcome
    assert seen['status'] == {'pending': 'waiting_approval', 'approved': 'running'}.get(state, state)


def test_an_action_of_other_code_that_finished_stays_done():
    """An approval that is not the agent's (its handler returns no outcome): done is its handler's own word."""
    card = chat_approvals.view({'id': 'a9', 'conversation_id': 'c', 'kind': 'email.send', 'author_id': 'owner',
                                'status': 'done', 'result': {'summary': 'Sent.'}}, 'owner')
    assert (card['state'], card['action_outcome']) == ('done', 'done')


def test_the_receipt_readers_never_tell_more_than_the_outcome():
    """`told` on every stored shape: a closed row speaks for itself, an open one is told by its card."""
    def row(status, **detail):
        return {**OLD, 'approval_id': None, 'status': status, 'detail': detail}
    cases = [
        (row('done', outcome='sent'), ('sent', 'done')),
        (row('failed', outcome='unknown', reason_code='uncertain'), ('unknown', 'unknown')),
        (row('failed', outcome='failed'), ('failed', 'failed')),
        (row('running', outcome='waiting', receipt={'status': 'queued'}), ('waiting', 'waiting')),
        # opened, the provider not answered, and no turn is working on it : never "running" for ever
        (row('running', outcome='waiting'), ('unknown', 'unknown')),
        (row('blocked', outcome='failed'), ('failed', 'blocked')),
        (row('done'), ('unknown', 'unknown')),                                  # an old row: done, nothing stated
        (row('done', outcome='failed'), ('failed', 'failed')),
        (row('done', outcome='waiting'), ('waiting', 'waiting')),
        ({**row('done', outcome='done'), 'kind': 'notify'}, ('unknown', 'unknown')),   # a kind not known here
        ({**row('done', outcome='sent'), 'kind': 'send'}, ('sent', 'done')),            # an e-mail that went out
        ({**row('done'), 'kind': 'send'}, ('unknown', 'unknown')),                      # nothing stated: never read as sent
        ({**row('done'), 'kind': 'read'}, ('done', 'done')),
        ({**row('done', answer='x'), 'kind': 'background'}, ('done', 'done')),
    ]
    for r, (outcome, state) in cases:
        t = receipts.told(r)
        assert (t.outcome, t.state) == (outcome, state), r
        view = receipt_view(r)
        assert (view['outcome'], view['status']) == (outcome, state)
        again = receipts.told(view)
        assert (again.outcome, again.state) == (outcome, state), 'reading a view gives the same'
        assert (state == 'done') == (outcome in ('sent', 'done')), 'only sent or done says done'
    # the same opened row while its turn is still working says running, and its view reads the same again
    t = receipts.told(row('running', outcome='waiting'), turn='working')
    assert (t.outcome, t.state) == ('waiting', 'running')
    again = receipts.told(receipt_view(row('running', outcome='waiting'), None, 'working'))
    assert (again.outcome, again.state) == ('waiting', 'running')


# ------------------------------------------------------------------ seal refuses what it cannot tell

ALLOWED = {'by': 'rule', 'rule_id': 'mode:send', 'mode': 'auto', 'words': 'Send messages and invites: automatic'}


def entry(status, kind='record', **detail):
    return {'kind': kind, 'status': status, 'action': 'Send e-mail', 'summary': 'x',
            'detail': {'tool': 'send_email', **detail}}


def test_vh_seal_refuses_a_done_send_with_no_outcome_and_no_allowed_by():
    with pytest.raises(ValueError):
        receipts.seal(entry('done', receipt={'id': 'm1'}))


@pytest.mark.parametrize('bad', [
    entry('done', allowed_by=ALLOWED),                                  # done, no outcome
    entry('done', outcome='sent'),                                      # done, nobody allowed it
    entry('done', outcome='sent', allowed_by={}),
    entry('done', outcome='sent', allowed_by={'by': 'nobody', 'ran': False}),
    entry('failed', outcome='unknown'),                                 # attempted, nobody allowed it
    entry('failed', reason_code='uncertain', reason='may have happened; not repeated'),
    entry('failed', receipt={'status': 'error'}, outcome='failed'),     # the provider answered: it ran
    entry('running'),
    entry('done', kind='notify'),                                       # a kind not known here, no outcome
])
def test_seal_refuses_an_attempted_action_that_does_not_say_its_outcome_and_who_allowed_it(bad):
    with pytest.raises(ValueError):
        receipts.seal(bad)


def test_seal_keeps_what_never_started_and_never_makes_an_unknown_kind_done():
    for status in ('blocked', 'not_available', 'failed'):
        got = receipts.seal(entry(status, reason='recipient not in the records'))
        assert got['detail']['allowed_by'] == {'by': 'nobody', 'ran': False} and got['detail']['outcome'] == 'failed'
    new = receipts.seal(entry('done', kind='notify', outcome='done', allowed_by=ALLOWED))
    assert (new['status'], new['detail']['outcome'], new['detail']['reason_code']) == ('failed', 'unknown', 'uncertain')
    assert receipts.told(new).state == 'unknown'
    own = receipts.seal({'kind': 'background', 'status': 'done', 'action': 'Background work', 'summary': 'x',
                         'detail': {'answer': 'ok'}}, job_id='j1')
    assert (own['status'], own['detail']['outcome']) == ('done', 'done')
    queued = receipts.seal(entry('done', outcome='waiting', receipt={'status': 'queued'}, allowed_by=ALLOWED))
    assert queued['status'] == 'running' and receipts.told(queued).state == 'waiting'


# ------------------------------------------------------------------ cost by tag

def charge(ws, tag, cost='0.01', status='settled', basis='measured'):
    return {'user_id': ws, 'build': tag, 'cost_usd': cost, 'status': status, 'basis': basis}


def test_cost_by_tag_reads_every_page_of_a_long_jobs_charges():
    from services.usage import ledger
    rows = [charge('ws', 'job:j1') for _ in range(2 * ledger.COST_PAGE + 345)]
    book = Ledger(rows, readable=['j1'])
    cost = ledger.cost_by_tag(book, 'ws', 'job:j1')
    assert cost['charges'] == 2 * ledger.COST_PAGE + 345 and cost['recorded'] and book.pages >= 3
    assert round(cost['total_usd'], 6) == round(0.01 * (2 * ledger.COST_PAGE + 345), 6)


def test_cost_by_tag_sums_only_this_business_and_counts_what_is_still_open():
    """The business filter and what is still open."""
    from services.usage.ledger import cost_by_tag
    rows = [charge('ws', 'turn:t1', '0.02'), charge('ws', 'turn:t1', None, status='reserved', basis='estimated'),
            charge('other', 'turn:t1', '5'), charge('ws', 'turn:t2', '7')]
    cost = cost_by_tag(Ledger(rows, readable=['t1']), 'ws', 'turn:t1')
    assert {k: v for k, v in cost.items() if k not in ('models', 'parts')} == {
        'tag': 'turn:t1', 'recorded': True, 'charges': 2, 'total_usd': 0.02, 'basis': 'estimated', 'open': 1}
    # The open charge is counted in its part, its cost is in no sum
    assert [(p['cost_usd'], p['charges'], p['open']) for p in cost['parts']] == [(0.02, 2, 1)]


def test_cost_by_tag_is_read_only_where_the_turn_the_receipt_or_the_job_itself_is_readable():
    from services.usage.ledger import cost_by_tag
    rows = [charge('ws', 'turn:t1', '0.02'), charge('ws', 'receipt:r1', '0.03'), charge('ws', 'job:j1', '0.04'),
            charge('ws', 'W18', '9')]
    nothing = {'recorded': False, 'charges': 0, 'total_usd': 0.0, 'basis': 'estimated', 'open': 0, 'models': [],
               'parts': []}
    member = Ledger(rows, readable=[])            # a member: the owner's private chat is not theirs to read
    for tag in ('turn:t1', 'receipt:r1', 'job:j1'):
        assert cost_by_tag(member, 'ws', tag) == {'tag': tag, **nothing}
    assert member.pages == 0, 'the ledger is not even asked'
    owner = Ledger(rows, readable=['t1', 'r1', 'j1'])
    assert [cost_by_tag(owner, 'ws', t)['total_usd'] for t in ('turn:t1', 'receipt:r1', 'job:j1')] == [0.02, 0.03, 0.04]
    # a tag that names no turn, receipt or job is not a cost anybody is given here
    assert cost_by_tag(Ledger(rows, readable=['W18', '']), 'ws', 'W18') == {'tag': 'W18', **nothing}
    assert cost_by_tag(Ledger(rows, readable=['']), 'ws', 'turn:') == {'tag': 'turn:', **nothing}
