"""S18 - FIGURES-F1-OPTB-FIX3D: the fixes of CHECK-OPTB-FIX3C, by cause."""
from __future__ import annotations

from tests.work_items import WORK_MODELS  # noqa: E402,F401


import pytest

from tests import figure_ids


# ------------------------------------------------------------------ High 1: one table of tools and their kinds


# ------------------------------------------------------------------ High 3: a word before the currency's name

QUALIFIED = ['The bill was 52 Israeli shekels.', 'The bill was 52 new shekels.', 'The bill was 52 new Israeli shekels.',
             'The fee was 15 Caribbean dollars.', 'The fee was 70 Emirati dirhams.', 'The fee was 45 Aussie dollars.',
             'The fee was 45 Kiwi dollars.', 'It came to 30 Swiss francs.', 'It came to 12 Polish zlotys.']


@pytest.mark.parametrize('reply', QUALIFIED)
def test_a_currency_name_with_a_word_before_it_is_read_with_its_amount(reply):
    got = figure_ids.after_read(reply, figure_ids.table())
    assert [c for c, _ in got.missing] == ['not_given_money'] and got.text.endswith(' [not in your records].'), got


@pytest.mark.parametrize('sentence', ['Five pounds of flour make 4 loaves.',
                                      'We sold 3 big boxes.', 'Mark 3 items as done.', 'The 3 old marks are gone.',
                                      'We won 3 of 4 tenders.'])
def test_ordinary_words_before_a_noun_still_stand(sentence):
    got = figure_ids.after_read(sentence, figure_ids.table(), 'counts: 2, 3, 4')
    assert not got.missing, got


# ------------------------------------------------------------------ Medium 1: reading a picture

# ------------------------------------------------------------------ Medium 3: a tool name the model made up


# ------------------------------------------------------------------ High 2: closed values pass only what they verify

@pytest.mark.parametrize('tool,leaf,value,ok', [
    ('calculate', 'expression', '1500 / 3', True),
    ('calculate', 'expression', 'add_percent(1250 * 3, 18)', True),
    ('calculate', 'expression', 'EUR 891.42 + 3*4', False),
    ('calculate', 'expression', 'the supplier asked for it', False),
    ('remember', 'subject', 'pricing.hourly_rate', True),
    ('remember', 'subject', 'EUR891.42', False),
    ('remember', 'subject', 'eur_891', False),
    ('remember', 'subject', 'eur_89', False),               # a code's form, refused by the money reader (CHECK-3D Low)
    ('read_email', 'id', 'em-101', True),
    ('read_email', 'id', 'EUR891.42', False),
    ('read_email', 'id', 'EUR891', False),                  # an id's form, unproven: refused by the money reader
    ('browse_page', 'url', 'https://kalmexshop.co.il/orders/8812?token=abc123', True),
    ('browse_page', 'url', 'https://x.example/EUR891.42', False),
    ('browse_page', 'url', 'see the page about the offer', False),
    ('look', 'filter.*', 'claude-sonnet-5-5', True),
    ('look', 'filter.*', 'USD891', False),
])
def test_closed_checkers_pass_only_what_they_verify(tool, leaf, value, ok):
    from services.ai.arguments import kinds
    from services.ai.sealed import ModelText
    kind = kinds()[tool][leaf]
    from services.ai import arguments as a
    # no proof: only the form is checked; a look filter's form is its item's own declaration (fix 2, M2)
    ctx, name = ({'args': {'item': 'costs.charges'}}, 'model') if tool == 'look' else ({}, '')
    got = a._candidate(kind, ModelText(value), tool, leaf, ctx, name=name)
    assert (got == value) if ok else got is None, (tool, leaf, value)
