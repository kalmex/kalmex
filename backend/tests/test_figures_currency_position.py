"""Where a currency may stand beside an amount, and model text at the work and artifact stores."""
from __future__ import annotations

from tests.work_items import WORK_MODELS  # noqa: E402,F401


import pytest

from tests import figure_ids


@pytest.mark.parametrize('reply', [
    'The estimate is 7 million in Japanese yen.',
    'The service fee was 7000000 in Japanese yen.',
    'The service fee was 87.53 in mAd.',
    'The service fee was 86.51 in try.',
    'The fee was 840 in Thai baht.',
    'The supplier quoted 814 in British pounds.',
    'The supplier quoted 721 of United States dollars.',
    'The supplier quoted 53.21 in aLl.',
    'The charge was 91.72 in pEn.',
    'The charge was 71.72 in cOp.',
    'The invoice was mAd 97.51 per tray.',
    'The invoice was 825 in\nJapanese\nyen per tray.',
])
def test_a_currency_in_any_position_is_replaced_after_a_lookup(reply):
    got = figure_ids.after_read(reply, figure_ids.table())
    assert got.missing and not any(d.isdigit() for d in got.text), got


@pytest.mark.parametrize('sentence', [
    '7 million in yen', '7 million in Japanese yen', '7000000 in Japanese yen', 'Japanese yen 7000000',
    '7000000 yen', '7 million yen', '7 million of yen', 'The charge was try 52.75.',
    'The charge was 52.75 in try.', 'The charge was TRY 52.75.', 'The quote was 92.45 in all.',
    'The quote was 92.45 in mAd.', 'The price is AUD + 42.50.', 'The price is 42.50 of Swiss francs.',
    'The price is switzerland francs 42.50.',
])
def test_independent_currency_lexicon_probes(sentence):
    assert figure_ids.reads_amount(sentence) == 'digits'


@pytest.mark.parametrize('sentence', [
    'Try again once the delivery arrives.', 'All of them were in stock.', 'She was mad about it.',
    'Put the cup back on the shelf.', 'Keep the pen by the register.', 'Use the mop on the shop floor.',
    'The cop waited at the corner.', 'Rub the surface with a cloth.', 'Write SOS on the sign.',
    'The gel goes in the top drawer.', 'Try 2 options.', 'Pick all 3 options.', 'The top 5 results.',
    'The supplier gives you net 30, so you have 30 days to pay the invoice.',
    'Some suppliers offer an early payment discount, such as "2/10 net 30."',
    'Net 30 applies to this invoice.',
])
def test_ordinary_words_and_payment_terms_stand(sentence):
    assert not figure_ids.reads_amount(sentence)


@pytest.mark.parametrize('sentence', ['The balance is net 30 USD.', 'The balance is net 30 in USD.',
                                     'The balance is net 30 million.', 'The balance is USD net 30.'])
def test_payment_term_with_money_attached_is_held(sentence):
    assert figure_ids.reads_amount(sentence) == 'digits'
