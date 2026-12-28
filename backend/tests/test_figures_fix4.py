"""Quoted arithmetic and marked amounts retained from CHECK-FIX3B and CHECK-FIX4."""
from __future__ import annotations


import pytest

from services.agent import figures
from tests import figure_ids

MONTH = {'item': 'costs.charges', 'op': 'total', 'period': 'this_month'}


codes = figure_ids.codes


def seed(w, usd=0.3562, model='claude-sonnet-5-5', key='seed'):
    w.ledger.rows[key] = {'tag': 'work:x', 'feature': 'conversation', 'status': 'settled', 'usd': usd,
                          'model': model, 'basis': 'measured'}


def look_month(t, usd=0.3562, count=11):
    return figures.mark_look({'item': 'costs.charges', 'op': 'total', 'asked': {'period': 'this_month'},
                              'recorded': True, 'period': 'this_month', 'value_usd': usd, 'count': count}, t)


# ------------------------------------------------------------------ 4: sums with quoted amounts

@pytest.mark.parametrize('message', ['My budget is $500, of which $300 is for ads. What is the total?',
                                     'Send $200 to Avi. Yes, $200 to Avi. How much is that?',
                                     'I spent $5 elsewhere this month. What did I spend in all?'])
def test_check_fix3b_m1_a_sum_with_the_persons_amount_is_refused_and_a_difference_stands(message):
    t = figure_ids.table()
    figures.mark_words(message, t)
    look_month(t)
    for unit in ('Together that is {{u1+u2}}.', 'In all {{u1+c1}}.', 'In all {{c1+u1}}.'):
        if 'u2' in unit and 'u2' not in t:
            continue
        assert codes(unit, t) == ['not_computable'], (message, unit)
    r = figure_ids.render('Left {{u1-c1}}.', t)
    assert not r.missing and r.text.startswith('Left $'), r


def test_a_sum_with_the_business_blocks_amount_is_refused():
    b = figure_ids.table()
    figures.mark_words('Our usual order is $250, and our monthly order total is $1,000.', b, letter='m',
                       origin={'source': 'business'})
    look_month(b)
    for unit in ('Together {{m1+m2}}.', 'With this month {{m1+c1}}.'):
        assert codes(unit, b) == ['not_computable'], unit
    assert codes('The rest is {{m2-m1}}.', b) == []
    assert figures.data()['no_sum'] == ['u', 'm', 's']
