"""RECEIPT-TRUTH fix round 1: what the person is told follows the receipt.

The independent check of the first round found the outcome stored beside the old status, so every reader of the
status still said "Failed" for what was not known, and "Done" for what the provider only queued. This file holds
that check's failing inputs (its probes VA to VK, adapted from its scripts; each fails on the first round's head)
and the tests of the fix:

  one reader      `receipts.told` is the one way an outcome is read: the approval card, the receipts card, the next
                  turn's model, the receipt view. Unknown says "Not confirmed"; waiting says "Waiting for the
                  provider"; only sent or done says done. The words, in English and Hebrew.
  no answer       once the provider was asked, a timeout, a dropped line, a cancelled turn or the card's time limit
                  is unknown, with who allowed it, and the receipt is closed. Before that: failed.
  seal            an outward done without its outcome or without who allowed it is refused; a kind not known here
                  is never done.
  no second send  an action whose earlier receipt is unknown is not repeated by a retry or by the same request
                  again: the person is asked, with the earlier receipt, on a card; an approved repeat reuses the
                  earlier receipt's key.
  cost by tag     every page of a tag's charges is read; a tag's cost is read only where the turn, the receipt or
                  the job itself can be read; a job's receipt names only the job's tag.
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from services import chat_approvals
from services.agent import connectors, receipts
from services.agent.connectors import ActResult
from services.agent.store import receipt_view
from tests.agent_fakes import FakeConnectors
from tests.test_receipt_truth import CONTENT, NOW, Ledger, World

LOCALES = Path(__file__).resolve().parents[2] / 'frontend/src/shell/i18n/locales'
EN = json.loads((LOCALES / 'en.json').read_text('utf-8'))
HE = json.loads((LOCALES / 'he.json').read_text('utf-8'))


@pytest.fixture
def world():
    w = World()
    yield w
    w.close()


# ------------------------------------------------------------------ the words the cards show (ChatCards.jsx)

def shown_state(item) -> str:
    """cards.js `outcomeState`, the one way a card reads an outcome."""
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


def backend_codes() -> set:
    codes = set(receipts.FAILED) | set(receipts.WAITING) | set(receipts.CANNOT) | {code for _, code in receipts.RULES}
    codes |= set(chat_approvals.ACTION_ERRORS) | {'action_failed', 'uncertain', 'waiting_provider', 'unknown', 'waiting', 'done', 'failed'}
    codes.add('not_started')  # gate._not_started records a failure before the provider was asked
    return codes


def test_every_state_reason_and_error_code_the_backend_can_write_has_words_a_person_sees():
    live = {key.removeprefix(prefix) for prefix in LIVE_WORD_FAMILIES for key, words in EN.items()
            if key.startswith(prefix) and isinstance(words, str) and words.strip()}
    gap = backend_codes() - live
    assert gap == NO_WORDS_YET == set(), f'backend codes without action sentences: {sorted(gap)}'


SAYS = {     # the provider's answer -> the outcome, what the card tells, what the receipt row tells (codes)
    'done': (None, 'done', ['done'], ['done']),
    'queued': ({'status': 'queued'}, 'waiting', ['waiting'], ['waiting', 'waiting_provider']),
    'accepted': ({'status': 'accepted'}, 'unknown', ['unknown'], ['unknown', 'uncertain']),
    'error': ({'status': 'error', 'error': 'quota'}, 'failed', ['failed', 'action_failed'], ['failed']),
}


@pytest.mark.parametrize('said', sorted(SAYS))
def test_the_card_and_the_receipt_say_what_the_outcome_says(world, said):
    answer, outcome, on_card, on_receipt = SAYS[said]
    if answer is not None:
        world.fake.answers['create_task'] = answer
    aid = world.card('create_task', CONTENT['create_task'])
    card = world.decide(aid)
    r = world.receipt_of(aid)
    assert card['action_outcome'] == r['outcome'] == outcome
    assert card_words(card) == on_card and receipt_words(r) == on_receipt
    if outcome != 'failed':
        assert 'failed' not in on_card + on_receipt
    if outcome not in ('sent', 'done'):
        assert 'done' not in on_card + on_receipt and card['state'] != 'done' and r['status'] != 'done'


# ------------------------------------------------------------------ the checker's probes (B1 to B5, N5)

def test_va_ambiguous_approved_send_is_not_called_failed(world):
    world.fake.answers['create_task'] = {'status': 'accepted'}
    aid = world.card('create_task', CONTENT['create_task'])
    card = world.decide(aid)
    r = world.receipt_of(aid)
    said = ' '.join(card_words(card) + receipt_words(r)).lower()
    assert 'failed' not in said, f'an unknown outcome is told to the person as failed: {said}'
    assert (card['state'], card['error_code'], r['status'], r['outcome']) == \
        ('unknown', 'not_confirmed', 'unknown', 'unknown')


def test_vb_queued_approved_send_is_not_called_done(world):
    world.fake.answers['create_task'] = {'status': 'queued'}
    aid = world.card('create_task', CONTENT['create_task'])
    card = world.decide(aid)
    r = world.receipt_of(aid)
    assert card['state'] == 'waiting' and card['status'] == 'done', 'the handler finished; the provider has not'
    assert (r['status'], r['outcome']) == ('waiting', 'waiting')
    assert world.decide(aid)['state'] == 'waiting' and world.fake.count('create_task') == 1


def test_an_unknown_card_is_shown_to_the_reader_as_not_confirmed(world):
    world.fake.answers['create_task'] = {'status': 'accepted'}
    aid = world.card('create_task', CONTENT['create_task'])
    world.decide(aid)
    (row,) = receipts.summary_for_model(world.store.receipts())
    assert (row['status'], row['outcome']) == ('unknown', 'unknown')
    assert 'Not confirmed: it may have happened' in row['note']


class SentThenTimeout(FakeConnectors):
    """The provider took the action (it is in the world), then the answer timed out on the way back."""

    async def act(self, tool, content, key, ctx):
        await super().act(tool, content, key, ctx)
        raise httpx.ReadTimeout('the answer did not come back')


class Hangs(FakeConnectors):
    """The provider took the action and its answer never comes."""

    async def act(self, tool, content, key, ctx):
        await super().act(tool, content, key, ctx)
        await asyncio.sleep(30)


def install(w, kind):
    conn = kind(w.fake)
    connectors.install(w.ws, conn)
    w.conn = conn
    return conn


def test_vd_approved_send_whose_answer_timed_out_is_unknown(world):
    install(world, SentThenTimeout)
    aid = world.card('create_task', CONTENT['create_task'])
    card = world.decide(aid)
    r = world.receipt_of(aid)
    assert world.fake.count('create_task') == 1
    assert (r['status'], r['outcome'], r['detail']['reason_code']) == ('unknown', 'unknown', 'uncertain')
    assert r['allowed_by'] == {'by': 'approval', 'approval_id': aid, 'state': 'approved', 'approved_by': 'owner'}
    assert card['state'] == 'unknown' and card_words(card)[0] == 'unknown'


def test_an_approved_action_the_connection_refused_is_failed_not_unknown(world):
    """The connection's own "no" (a 503, not connected) is a stated failure: nothing was done."""
    world.fake.failures['create_task'] = 'error'
    aid = world.card('create_task', CONTENT['create_task'])
    card = world.decide(aid)
    r = world.receipt_of(aid)
    assert (card['state'], r['status'], r['outcome']) == ('failed', 'failed', 'failed')


def test_an_exception_before_the_provider_is_asked_is_failed(world):
    from services.agent import autonomy
    autonomy.set_memory_pause(world.ws, True)
    aid = world.card('create_task', CONTENT['create_task'])
    card = world.decide(aid)
    r = world.receipt_of(aid)
    assert world.fake.count() == 0 and (card['state'], r['status'], r['outcome']) == ('failed', 'failed', 'failed')
    assert r['allowed_by']['by'] == 'approval'


def test_the_card_time_limit_after_the_provider_took_it_is_unknown(world, monkeypatch):
    """chat_approvals.execute stops the run at RUN_TIMEOUT: the handler closes its receipt as unknown first."""
    install(world, Hangs)
    aid = world.card('create_task', CONTENT['create_task'])
    row = world.store.approvals_by_id[aid]
    payload = dict(row['payload'])
    ctx = chat_approvals.ActionContext(world.ws, 'owner', world.store.cid, aid, None)
    handler = chat_approvals.HANDLERS[row['kind']]

    async def go():
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(handler.run(ctx, payload), timeout=0.5)
    asyncio.run(go())
    r = world.receipt_of(aid)
    assert world.fake.count('create_task') == 1 and r['detail']['outcome'] == 'unknown'
    row.update(status='failed', error=chat_approvals.ACTION_ERRORS['action_timeout'])
    card = chat_approvals.view(row, 'owner')
    assert (card['state'], card['action_outcome'], card['error_code']) == ('unknown', 'unknown', 'action_timeout')
    r = world.receipt_of(aid)
    assert (r['status'], r['outcome']) == ('unknown', 'unknown') and r['allowed_by']['approved_by'] == 'owner'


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
    ({'status': 'approved', 'decided_at': NOW}, 'approved', 'waiting'),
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
    if row.get('decided_at') == NOW:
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
        # opened, the provider not answered, and no turn is working on it (fix round 2): never "running" for ever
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


def test_acted_takes_its_status_from_the_outcome():
    assert receipts.acted(ActResult('sent', {'status': 'sent'}))[0] == 'done'
    assert receipts.acted(ActResult('done', {'status': 'done'}))[0] == 'done'
    assert receipts.acted(ActResult('waiting', {'status': 'queued'}))[0] == 'running', 'handed over is not done'
    status, extra = receipts.acted(ActResult('unknown', {'id': 1}))
    assert status == 'failed' and extra['reason_code'] == 'uncertain' and extra['outcome'] == 'unknown'
    assert receipts.acted(ActResult('failed', {'status': 'error'}))[0] == 'failed'


# ------------------------------------------------------------------ background work

def test_a_work_receipt_names_only_its_request_tag():
    assert receipts.cost_tags('receipt-1', 'turn-1', 'worker-handle', request_id='request-1', work_item_id='work-1') == {
        'receipt': None, 'turn': 'turn:request-1', 'job': None}


# ------------------------------------------------------------------ no second send

def test_an_approved_repeat_is_carried_out_with_the_earlier_receipts_key(world):
    install(world, SentThenTimeout)
    first = world.card('create_task', CONTENT['create_task'])
    assert world.decide(first)['state'] == 'unknown'
    prior = world.receipt_of(first)
    repeat = world.card('create_task', CONTENT['create_task'], repeats={'key': prior['key'], 'receipt_id': prior['id']})
    seen = []
    class Keys(FakeConnectors):
        async def act(self, tool, content, key, ctx):
            seen.append(key)
            return await super().act(tool, content, key, ctx)

    install(world, Keys)
    assert world.decide(repeat)['state'] == 'done'
    assert seen == [prior['key']] and world.fake.count('create_task') == 1
    receipt = world.receipt_of(repeat)
    assert receipt['status'] == 'done' and receipt['outcome'] == 'done' and receipt['allowed_by']['by'] == 'approval'


def test_the_gate_reads_which_actions_are_unconfirmed_from_the_receipts():
    from services.agent.gate import content_hash, unconfirmed_before
    content = CONTENT['create_task']
    digest = content_hash('create_task', content)

    def row(rid, status, **detail):
        return receipt_view({**OLD, 'id': rid, 'approval_id': None, 'outcome_key': f'turn:t:{rid}', 'status': status,
                             'detail': {'tool': 'create_task', 'content': content, **detail}})
    unknown = row('r1', 'failed', outcome='unknown', reason_code='uncertain')
    assert unconfirmed_before([unknown])[digest]['receipt_id'] == 'r1'
    assert unconfirmed_before([unknown])[digest]['key'] == 'turn:t:r1'
    assert unconfirmed_before([unknown, row('r2', 'done', outcome='sent')]) == {}, 'confirmed since'
    assert digest in unconfirmed_before([unknown, row('r2', 'failed', outcome='failed')]), 'a later failure settles nothing'
    assert unconfirmed_before([row('r3', 'failed', outcome='failed'), row('r4', 'blocked')]) == {}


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
    """The checker's planted mistakes V20 (the business filter) and V22 (`open`)."""
    from services.usage.ledger import cost_by_tag
    rows = [charge('ws', 'turn:t1', '0.02'), charge('ws', 'turn:t1', None, status='reserved', basis='estimated'),
            charge('other', 'turn:t1', '5'), charge('ws', 'turn:t2', '7')]
    cost = cost_by_tag(Ledger(rows, readable=['t1']), 'ws', 'turn:t1')
    assert {k: v for k, v in cost.items() if k not in ('models', 'parts')} == {
        'tag': 'turn:t1', 'recorded': True, 'charges': 2, 'total_usd': 0.02, 'basis': 'estimated', 'open': 1}
    # S18 - REGISTRY-SLICE-1: the open charge is counted in its part, its cost is in no sum
    assert [(p['cost_usd'], p['charges'], p['open']) for p in cost['parts']] == [(0.02, 2, 1)]


def test_cost_by_tag_is_read_only_where_the_turn_the_receipt_or_the_job_itself_is_readable():
    from services.usage.ledger import cost_by_tag
    rows = [charge('ws', 'turn:t1', '0.02'), charge('ws', 'receipt:r1', '0.03'), charge('ws', 'job:j1', '0.04'),
            charge('ws', 'S18', '9')]
    nothing = {'recorded': False, 'charges': 0, 'total_usd': 0.0, 'basis': 'estimated', 'open': 0, 'models': [],
               'parts': []}
    member = Ledger(rows, readable=[])            # a member: the owner's private chat is not theirs to read
    for tag in ('turn:t1', 'receipt:r1', 'job:j1'):
        assert cost_by_tag(member, 'ws', tag) == {'tag': tag, **nothing}
    assert member.pages == 0, 'the ledger is not even asked'
    owner = Ledger(rows, readable=['t1', 'r1', 'j1'])
    assert [cost_by_tag(owner, 'ws', t)['total_usd'] for t in ('turn:t1', 'receipt:r1', 'job:j1')] == [0.02, 0.03, 0.04]
    # a tag that names no turn, receipt or job is not a cost anybody is given here
    assert cost_by_tag(Ledger(rows, readable=['S18', '']), 'ws', 'S18') == {'tag': 'S18', **nothing}
    assert cost_by_tag(Ledger(rows, readable=['']), 'ws', 'turn:') == {'tag': 'turn:', **nothing}


# ------------------------------------------------------------------ the live connection (planted mistake V5)

def test_a_live_task_is_done_only_with_the_row_the_task_list_wrote(monkeypatch):
    live = connectors.LiveConnectors()
    ctx = connectors.ToolContext('ws', 'owner', 'c1', client=object())
    monkeypatch.setattr(connectors, '_create_task', lambda ctx, title, description, due, claim: {'task_id': 't-1', 'title': 'x'})
    assert asyncio.run(live.act('create_task', {'title': 'x'}, 'approval:a1', ctx)).outcome == 'done'
    monkeypatch.setattr(connectors, '_create_task', lambda ctx, title, description, due, claim: {})
    got = asyncio.run(live.act('create_task', {'title': 'x'}, 'approval:a1', ctx))
    assert got.outcome == 'unknown', 'no task row came back: never done'
    monkeypatch.setattr(connectors, '_create_task', lambda ctx, title, description, due, claim: {'title': 'x'})
    assert asyncio.run(live.act('create_task', {'title': 'x'}, 'approval:a1', ctx)).outcome == 'unknown'
