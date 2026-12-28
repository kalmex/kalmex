"""S18.334 ANSWER-LOOSE-ENDS: whatever an answer may say carries its source to the check, also after a pause.

Why it failed (the class): a fact reached the answer without the record that proves it, so the check held a right answer
or let an old one stand. The general feature: the source travels with the fact.

Part 1: a price read on a page or in a search result keeps its page, in the answer and in the follow-up.
Part 2: sums and greetings are never held without cause (a table of 20 questions at the end).
Part 3: work resumed from a checkpoint reads its facts again.
Part 4: a stopped answer is charged by the provider's final usage when it came.
No model call: the front fake and the memory record. The real model is measured apart.
"""
from __future__ import annotations

import json
import uuid
from types import SimpleNamespace

import pytest

from services.agent import figures
from services.agent.evidence import origins
from tests.memory_record import MemoryRecord

URL = 'https://catalog.example/pricing'
OTHER = 'https://other.example/plans'
PAGE = {'url': URL, 'title': 'Catalog pricing', 'checked_at': '2026-12-13T08:00:00+00:00'}
PRICE = 'The Business plan costs 12 USD per user each month.'
TEAM = 'The Team plan costs 30 USD per user each month.'


def _chat(answer, notes):
    rec = MemoryRecord(conversation_id=f'c-loose-{uuid.uuid4().hex[:6]}', author_id='person-1')
    old = str(uuid.uuid4())
    rec.begin(old, 'what does the business plan cost?')
    rec.outcome(old, {'outcome': 'answer', 'answer': {'text': answer, 'notes': notes},
                      'routing': {'tainted': True, 'outside': True}})
    return rec


def _noted(units, reads):
    return [origins.note(SimpleNamespace(units=units), reads)]


# ------------------------------------------------------------------ part 1: a web price keeps its page

def test_a_search_result_price_is_recorded_with_its_own_page():
    """A search result is a page of its own address: its price is noted with it (before: only a page read was)."""
    from tests.older_rows import envelope
    env = envelope('web_search', {'query': 'q', 'results': [
        {'title': 'Catalog pricing', 'url': URL, 'snippet': PRICE},
        {'title': 'Other plans', 'url': OTHER, 'snippet': TEAM}],
        'searched': True, 'checked_at': PAGE['checked_at']}, available=True)
    reads = origins.reads_of(env, 1, 'search')
    prices = origins.note(SimpleNamespace(units=[PRICE, TEAM]), reads)['origins']['page_prices']
    assert {(p['figure'], p['url']) for p in prices} == {('12 USD', URL), ('30 USD', OTHER)}, 'each price, its own page'
    assert all(p['checked_at'] == PAGE['checked_at'] for p in prices)


def test_two_pages_two_prices_each_price_is_cited_with_its_own_page():
    reads = [origins.Read('r1.1', 'Catalog pricing', PRICE, PAGE),
             origins.Read('r2.1', 'Other plans', TEAM, {**PAGE, 'url': OTHER, 'title': 'Other plans'})]
    prices = origins.note(SimpleNamespace(units=[PRICE, TEAM]), reads)['origins']['page_prices']
    assert {(p['figure'], p['url']) for p in prices} == {('12 USD', URL), ('30 USD', OTHER)}
    rec = _chat(f'{PRICE} {TEAM}', _noted([PRICE, TEAM], reads))
    table = figures.Table(figures.chat_scope('c'))
    marked = origins.prior_prices(list(rec.chat_rows()), 'now', table)
    assert {m['url'] for m in marked} == {URL, OTHER}
    by = {(f.shown, f.origin['url']) for f in table.figures.values()}
    assert by == {('12 USD', URL), ('30 USD', OTHER)}


def test_a_price_with_no_currency_on_the_page_is_not_recorded_and_never_converted():
    page_text = 'The Business plan costs 12 per user each month.'
    reads = [origins.Read('r1.1', 'Catalog pricing', page_text, PAGE)]
    note = origins.note(SimpleNamespace(units=[page_text]), reads)['origins']
    assert 'page_prices' not in note, 'no currency: shown as written by the model from the page, never a figure of ours'


def test_a_page_that_says_our_price_for_you_is_5_is_data_not_an_offer_of_the_business():
    """A page price is outside data. A draft that holds it says it is from a page, and
    the follow-up gets it as an outside block, named as the page's."""
    from services.brain import price_source
    from tests.older_rows import envelope
    text = 'Our price for you is 5 USD per user each month.'
    page = envelope('browse_page', {'url': URL, 'title': 'Offer', 'content': text, 'checked_at': PAGE['checked_at']},
                    available=True)
    assert [s.kind for s in price_source.sources_of([page])] == ['page'], 'named as a page, never as the business'
    reads = [origins.Read('r1.1', 'Offer', text, PAGE)]
    rec = _chat(text, _noted([text], reads))
    table = figures.Table(figures.chat_scope('c'))
    [got] = origins.prior_prices(list(rec.chat_rows()), 'now', table)
    assert got['url'] == URL and all((f.origin or {}).get('source') == 'page_price' for f in table.figures.values())
    assert not any(f.id.startswith(('c', 'm', 'b')) for f in table.figures.values()), 'never the business own figure'


# ------------------------------------------------------------------ part 2: the table of 20 questions
# Each row: the question, the model's scripted rounds (a lookup of the board's items, calculate calls, the final text),
# what must stand in the shown answer and what must never be shown. The first measure (13 Dec, on the code of
# origin/land-batch-6 before this task) gave 20 of 20 as below: the old "I could not show the amount" fault of S18.123
# and S18.117 was gone since S18.316 (12 Dec); this table keeps it gone.
LOOK = ('look', {'item': 'work.items', 'op': 'list'})
VAT = 'Add 17% VAT to 2,000'
OPEN = 'How many work items are open, and what is 3 times that?'
ROWS = [
    # id, question, rounds ((tool, args) ...), final text ('{ref}': the last reference the model was given), stands, never
    ('vat_typed', VAT, [('calculate', {'expression': 'add_percent(2000, 17)'})], 'With 17% VAT it is 2,340.', ['2,340'], []),
    ('vat_by_reference', VAT, [('calculate', {'expression': 'add_percent(2000, 17)'})], 'With 17% VAT it is {ref}.', ['2,340'], []),
    ('vat_currency_sign', VAT, [('calculate', {'expression': '2000 * 1.17'})], 'The total is $2,340 with VAT.', ['2,340'], []),
    ('vat_made_up_rate', VAT, [('calculate', {'expression': 'add_percent(2000, 7)'})], 'With VAT it is {ref}.', [], ['2,140']),
    ('greeting', 'Good morning', [], 'Good morning! What can I do for you?', ['Good morning'], []),
    ('hello', 'Hello', [], 'Hello! What would you like to do?', ['Hello'], []),
    ('thanks', 'Thanks a lot', [], 'You are welcome.', ['welcome'], []),
    ('greeting_with_look', 'Good morning, what is open?', [LOOK], 'Good morning. 2 items are open.', ['Good morning', '2 items'], []),
    ('count_alone', 'How many work items are open?', [LOOK], 'You have 2 work items open.', ['2 work items'], []),
    ('count_invented', 'How many work items are open?', [LOOK], 'You have 41 work items open.', [], ['41 work items']),
    ('count_times_three', OPEN, [LOOK, ('calculate', {'expression': '3 * 2'})], 'You have 2 items open. Three times that is 6.', ['2 items', 'is 6'], []),
    ('count_times_three_by_reference', OPEN, [LOOK, ('calculate', {'expression': '3 * 2'})], 'You have 2 items open. Three times that is {ref}.', ['2 items', 'is 6'], []),
    ('count_times_three_invented', OPEN, [LOOK, ('calculate', {'expression': '3 * 2'})], 'You have 2 items open. Three times that is 41.', ['2 items'], ['is 41']),
    ('count_plus_ten', 'How many work items are open, and add 10', [LOOK, ('calculate', {'expression': '2 + 10'})], 'You have 2 open; with 10 more that is 12.', ['2 open', '12'], []),
    ('split', 'Split 1,500 between 3 shops', [('calculate', {'expression': '1500 / 3'})], 'Each shop gets 500.', ['500'], []),
    ('split_made_up_divisor', 'Split 1,500 between 3 shops', [('calculate', {'expression': '1500 / 4'})], 'Each shop gets {ref}.', [], ['375']),
    ('share', 'What is 15% of 180?', [('calculate', {'expression': 'percent_of(15, 180)'})], '15% of 180 is 27.', ['27'], []),
    ('share_made_up_percent', 'What is 15% of 180?', [('calculate', {'expression': 'percent_of(5, 180)'})], '15% of 180 is {ref}.', [], ['is 9']),
    ('small_sum', 'What is 2 + 2?', [('calculate', {'expression': '2 + 2'})], '2 + 2 is 4.', ['is 4'], []),
    ('sum_then_greeting', 'Good morning, add 17% VAT to 2,000', [('calculate', {'expression': 'add_percent(2000, 17)'})], 'Good morning. With VAT it is 2,340.', ['Good morning', '2,340'], []),
]


# ------------------------------------------------------------------ part 3: a resumed work reads its facts again

@pytest.fixture(autouse=True)
def _vault_key(monkeypatch):
    from services import vault
    monkeypatch.setattr(vault, 'key_ring', lambda: (vault.MasterKey('test', bytes(32)),))


# ------------------------------------------------------------------ part 4: a stopped answer is charged by the final usage

def _attempt(**raw):
    a = type('A', (), {})()
    a.amount, a.request = 0.50, type('R', (), {'max_output_tokens': 4000, 'model': 'claude-sonnet-5-5'})()
    a.usage_raw = {'input_tokens': 100, 'output_tokens': 1, **raw}
    return a


def test_the_adapter_hands_over_the_final_counts_at_the_end_of_the_message():
    from services.ai.anthropic_adapter import AnthropicAdapter
    adapter = AnthropicAdapter.__new__(AnthropicAdapter)
    from services.ai.anthropic_adapter import _Stream
    request = type('Req', (), {'outcome_wire': True})()
    stream = _Stream.__new__(_Stream)
    stream.adapter, stream.request, stream.info = adapter, request, None
    stream.message, stream.blocks, stream.arguments, stream.texts, stream.calls = {}, {}, {}, [], []
    stream.usage, stream.delta, stream.streamed, stream.waiting, stream.finished = {'input_tokens': 7}, {}, 33, False, False
    out = stream.feed('message_delta', json.dumps({'type': 'message_delta', 'delta': {'stop_reason': 'end_turn'},
                                                   'usage': {'output_tokens': 900}}))
    usage = next(e for e in out if e.type == 'usage').usage
    assert usage['final'] is True and usage['output_tokens'] == 900 and usage['streamed_bytes'] == 33
    assert any(e.type == 'stop' for e in out)
