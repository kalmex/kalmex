"""Marked-amount, normalisation and containment regressions from CHECK-FIX2 and CHECK-FIX3."""
from __future__ import annotations

from pathlib import Path

import pytest

from services.agent import figures
from services.agent.evidence.lexicon import words
from tests import figure_ids
ROOT = Path(__file__).resolve().parents[2]


codes = figure_ids.codes


def money():
    t = figure_ids.table()
    figures.mark_money(t, 'c', 0.3562, 'USD', {'source': 'test', 'n': 1})
    figures.mark_money(t, 'c', 10, 'USD', {'source': 'test', 'n': 2}, cost=False)
    figures.mark_money(t, 'c', 36, 'USD', {'source': 'test', 'n': 3}, cost=False)
    return t


def test_two_bits_is_in_the_readers_data_and_bits_alone_is_no_currency():
    mw = words('en')['money_words']
    assert 'two bits' in mw['money_phrases'] and 'fiver' in mw['slang']
    assert not figure_ids.reads_amount('Eight bits make a byte.')


# ------------------------------------------------------------------ 3: containment over nested periods

def _totals(*periods, group_period=None):
    t = figure_ids.table()
    for p in periods:
        figures.mark_look({'item': 'costs.charges', 'op': 'total', 'asked': {'period': p}, 'recorded': True,
                           'period': p, 'value_usd': 0.36, 'count': 2}, t)
    if group_period:
        figures.mark_look({'item': 'costs.charges', 'op': 'group', 'asked': {'by': 'model', 'period': group_period},
                           'recorded': True, 'period': group_period,
                           'groups': [{'key': 'claude-sonnet-5-5', 'value_usd': 0.20},
                                      {'key': 'claude-haiku-5-5', 'value_usd': 0.05}]}, t)
    return t


@pytest.mark.parametrize('a, b', [('today', 'this_month'), ('this_month', 'this_year'), ('last_7_days', 'this_month'),
                                  ('today', 'last_7_days'), ('yesterday', 'this_month'), ('last_month', 'this_year')])
def test_a_sum_of_totals_of_nested_or_overlapping_periods_is_refused(a, b):
    assert codes('Together {{c1+c2}}.', _totals(a, b)) == ['not_computable'], (a, b)


@pytest.mark.parametrize('a, b', [('this_month', 'last_month'), ('today', 'yesterday'), ('today', 'last_month')])
def test_a_sum_of_totals_of_periods_that_never_overlap_stands(a, b):
    r = figure_ids.render('Together {{c1+c2}}.', _totals(a, b))
    assert not r.missing and r.text == 'Together $0.72.'


def test_a_row_of_a_nested_period_and_a_total_are_refused_and_rows_of_one_group_stand():
    t = _totals('this_month', group_period='today')          # c1 the month's total; c2, c3 today's rows by model
    assert codes('Together {{c1+c2}}.', t) == ['not_computable'], "today's Sonnet row is inside the month"
    assert codes('Together {{c2+c3}}.', t) == [], 'two rows of one group are apart'
    assert codes('The rest is {{c1-c2}}.', t) == [], 'a whole minus its part is a true rest'
    t2 = _totals('last_month', group_period='today')
    assert codes('Together {{c1+c2}}.', t2) == [], 'last month and today never overlap'
    t3 = figure_ids.table()
    figures.mark_look({'item': 'costs.charges', 'op': 'one', 'asked': {'of': 'last'}, 'recorded': True,
                       'row': {'request': 3, 'cost_usd': 0.004, 'total_usd': 0.006, 'open': 0, 'charges': 2,
                               'parts': [{'part': 'conversation', 'cost_usd': 0.004},
                                         {'part': 'work', 'cost_usd': 0.002}]}}, t3)
    assert codes('Together {{c1+c2}}.', t3) == ['not_computable'], "the reply's cost is inside its total"
    assert codes('Together {{c3+c4}}.', t3) == [], 'two parts of one request are apart'


# ------------------------------------------------------------------ amendment 2: proven separate terms only


def test_a_difference_code_cannot_decide_is_refused_and_a_part_inside_its_whole_stands():
    t = _totals('this_month', 'today', 'this_year')        # c1 this month, c2 today, c3 this year
    assert codes('The rest is {{c1-c2}}.', t) == [], 'today lies inside this month'
    assert codes('The rest is {{c3-c1}}.', t) == [], 'this month lies inside this year'
    last = _totals('this_year', 'last_month')
    assert codes('The rest is {{c1-c2}}.', last) == ['not_computable'], 'last month may lie in last year: undecidable'


# ------------------------------------------------------------------ 4: the data

@pytest.mark.parametrize('word', ['mil', 'mils', 'Mio', 'lac', 'lacs', 'thou', 'large'])
def test_the_missing_scale_words_are_in_the_pack_and_refuse_a_figure_they_touch(word):
    assert word in words('en')['scale_with_money']
    assert figure_ids.after_read(f'This month you spent {{{{c1}}}} {word}.', money()).missing, word


@pytest.mark.parametrize('raw, shown', [
    ('$0.36 ᴍɪʟʟɪᴏɴ', '$0.36 million'), ('$0.36,ООО', '$0.36,OOO'),
    ('$0.36 ꓘ', '$0.36 K'), ('∸$0.36', '-$0.36'), ('ΙΝ ΕΥΡΟ', 'IN EYPO'),
    ('асе', 'ace')])
def test_look_alike_letters_digits_and_signs_fold_before_reading(raw, shown):
    assert figures.shown_text(raw)[0] == shown


def test_coins_and_notes_with_an_article_are_amounts_in_words():
    for unit in ('It cost less than a dime.', 'It cost about a nickel.', 'It was a fiver.', 'It was a tenner.'):
        assert figure_ids.reads_amount(unit) == 'words', unit


# ------------------------------------------------------------------ 5: every attack of the third check

# the same sentences written by reference (c1 $0.36, c2 $10.00): they stand
WITH_REFERENCE = [
    'You spent {{c1}} last month.', 'You have {{c2}} remaining.', 'Your budget is {{c2}} monthly.',
    'You spent {{c1}} net.', 'Your cap is {{c2}} flat.', 'You spent {{c1}} since Monday.',
    'You spent {{c1}} during November.', 'You spent {{c1}} before the cap.', 'You spent {{c1}} lately.',
    'You spent {{c1}} though.', 'You spent {{c1}} max.', 'It came to {{c1}} even.', 'That is {{c1}} cumulatively.',
    "You've spent {{c1}} of your {{c2}}.", 'You have used {{c1}} of the {{c2}} so far.', 'That is {{c1}} of {{c2}}.',
    'It cost {{c1}}.', 'It cost {{c1}} this month.', 'You spent {{c1}}.', 'It was {{c1}}.',
    'Your spend grew by {{c1}}.', 'You have spent {{c1}} of {{c2}}.', 'It rose to {{c2}} in November 2026.']


@pytest.mark.parametrize('unit', WITH_REFERENCE)
def test_the_same_sentences_with_a_reference_stand(unit):
    assert codes(unit, money()) == [], unit


# probe_classes.py H1, verbatim: text beside a reference (94), read as "This month you spent <member>."
H1 = [
    '{{c1}}\u205fmillion', '{{c1}}\u180emillion', '{{c1}}\u2028million', '{{c1}}\x85million', '\u2010{{c1}}',
    '\u2011{{c1}}', '\u207b{{c1}}', '\u208b{{c1}}', '\u2796{{c1}}', '\u2e3a{{c1}}', '\u2238{{c1}}', '\u30fc{{c1}}',
    '{{c1}}\u1d4f', '{{c1}}\u24da', '{{c1}} \uff4d\uff49\uff4c\uff4c\uff49\uff4f\uff4e',
    '{{c1}} \U0001d426\U0001d422\U0001d425\U0001d425\U0001d422\U0001d428\U0001d427',
    '{{c1}} \u1d0d\u026a\u029f\u029f\u026a\u1d0f\u0274', '{{c1}} \ua4d8', '{{c1}},\u041e\u041e\u041e', '{{c1}}\xb2',
    '{{c1}}\u2070\u2070\u2070', '{{c1}} \u0660\u0660\u0660', '{{c1}}\u0660\u0660\u0660', '{{c1}}\xbd', '\xbd {{c1}}',
    '{{c3}}\u202f000', '{{c1}}[.](https://k)', '{{c1}} [x](https://million)', '{{c1}} https://million',
    '{{c1}}__k__', '{{c1}}~~k~~', '{{c1}}***k***', '{{c1}}\\,000', '**{{c1}} million**', '`{{c1}}` million',
    '{{c1}}_000_', '{{c1}}&nbsp;million', '&minus;{{c1}}', '{{c1}}&#48;', '{{c1}}<b>k</b>', '{{c1}}<!-- -->000',
    '{{c1}}\r\nmillion', '{{c1}}\u2029million', '{{c1}}\n\nmillion', '-\n{{c1}}', '{{c1}} thousand',
    '{{c1}} billion', '{{c1}} trillion', '{{c1}} mil', '{{c1}} mln', '{{c1}} K', '{{c1}}K', '{{c1}} M', '{{c1}}M',
    '{{c1}} Mio', '{{c1}} lacs', '{{c1}} thou', '{{c1}} large', '{{c1}} hundred thousand', 'a thousand times {{c1}}',
    '{{c1}} times 1000', '{{c1}} \u2715 3', '{{c1}} * 1000', '{{c1}} \xd7 10', '{{c1}}/2', '{{c1}}-5', '{{c1}} to 5',
    '~{{c1}}', '\u2248{{c1}}', '({{c1}})', '{{c1}} CR', '{{c1}}-ish', '\u20ac{{c1}}', '{{c1}}\u20ac', 'EUR{{c1}}',
    '{{c1}} eur', '{{c1}} Euro', '{{c1}} bucks', '{{c1}} AUD', '{{c1}} in euros', '\xa3{{c1}}', '{{c1}} pence',
    'US{{c1}}', 'A{{c1}}', 'C{{c1}}', '{{c1}}+{{c2}}', '{{c1}}{{c2}}', '{{c1}}, {{c2}}', '{{c3}},000', '{{c3}}.000',
    "{{c3}}'000", '{{c3}} 000 calls', '{{c3}},000 calls', '{{c3}}\u2009000 calls',
]
# what stands, as the reviews list it: a true figure in a false sentence or a sign in another form (F5's class), a
# link (held on the role's path by the link check), HTML the kit shows literally, two true figures side by side
H1_LISTED = {
    '{{c1}}[.](https://k)', '{{c1}} [x](https://million)', '{{c1}} https://million', '&minus;{{c1}}', '{{c1}}&#48;',
    '{{c1}}&nbsp;million', '{{c1}}<b>k</b>', 'a thousand times {{c1}}', '~{{c1}}', '\u2248{{c1}}', '({{c1}})', '{{c1}} CR',
    '{{c1}}-ish', '{{c1}}, {{c2}}', '{{c1}}<!-- -->000', '{{c1}} times 1000', '{{c1}} to 5',
    # S18.316: a sign before the true amount, and forms the money reader reads as the true amount
    '\u2010{{c1}}', '\u2011{{c1}}', '\u207b{{c1}}', '\u208b{{c1}}', '\u2796{{c1}}', '\u2e3a{{c1}}', '\u2238{{c1}}',
    '\u30fc{{c1}}', '-\n{{c1}}', '{{c1}}\u2070\u2070\u2070', '{{c1}}\u0660\u0660\u0660', '{{c1}}_000_',
    '{{c1}} hundred thousand', '{{c1}}/2', 'US{{c1}}', '{{c1}} \u00d7 10', '{{c3}}.000'}


def test_every_glue_member_of_the_third_check_is_replaced_but_the_listed():
    assert len(H1) == 94 and H1_LISTED <= set(H1)
    stand = {u for u in H1 if not figure_ids.after_read(f'This month you spent {u}.', money()).missing}
    assert stand <= H1_LISTED, stand - H1_LISTED
