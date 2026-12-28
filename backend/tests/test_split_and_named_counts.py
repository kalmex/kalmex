"""S18.339 part 7: the shares of a split are worked out by the calculator (they add up to the total and say
how the last cent went), and a count keeps the name of the row it counts, by the same `row_owner` that holds a price
under its name. No model is called."""
from __future__ import annotations

import copy
from decimal import Decimal

import pytest

from services.agent import calculator
from services.agent import figures
from services.agent.evidence import ladder
from tests import figure_ids
from tests.test_figure_belongs_to_name import business


# ------------------------------------------------------------------ the split

@pytest.mark.parametrize('total,n', [('100', 3), ('900', 3), ('0.01', 3), ('10', 7), ('1', 1), ('1234.57', 12), ('5', 2)])
def test_the_shares_add_up_to_the_total_exactly(total, n):
    shares = calculator.split_shares(Decimal(total), Decimal(n))
    assert len(shares) == n and sum(shares) == Decimal(total)
    assert max(shares) - min(shares) <= Decimal('0.01')


def test_100_between_3_adds_up_to_100_00_and_says_how_the_last_cent_went():
    got = [calculator.calculate(f'split_share(100, 3, {i})', currency='USD') for i in (1, 2, 3)]
    assert [g['result'] for g in got] == ['33.34', '33.33', '33.33']
    assert sum(Decimal(g['result']) for g in got) == Decimal('100.00')
    note = got[0]['note']
    assert '33.34' in note and 'first share' in note and '100.00' in note


def test_900_between_3_bakeries_is_even_and_needs_no_note():
    got = [calculator.calculate(f'split_share(900, 3, {i})', currency='USD') for i in (1, 2, 3)]
    assert [g['result'] for g in got] == ['300.00'] * 3 and not any('note' in g for g in got)


@pytest.mark.parametrize('expression', ['split_share(100, 0, 1)', 'split_share(100, 3, 4)', 'split_share(100, 3, 0)',
                                        'split_share(100, 2.5, 1)', 'split_share(-5, 3, 1)',
                                        'split_share(10.005, 3, 1)', 'split_share(100, 3)'])
def test_a_split_that_cannot_be_made_is_refused(expression):
    with pytest.raises(calculator.CalcError):
        calculator.calculate(expression, currency='USD')


# ------------------------------------------------------------------ a count keeps the name of what it counts

def _registry_with_counts(monkeypatch):
    reg = copy.deepcopy(figures.registry())
    reg['items']['prices.outside']['kinds']['count'] = 'count'
    reg['items']['prices.outside']['fields']['count'] = 'system'
    monkeypatch.setattr(figures, 'registry', lambda: reg)


def _scope(monkeypatch):
    _registry_with_counts(monkeypatch)
    table = figure_ids.table()
    figures.mark_look({'item': 'prices.outside', 'op': 'list', 'rows': [
        {'name': 'Tenders', 'what': 'service', 'count': 5},
        {'name': 'Quotes', 'what': 'service', 'count': 3}]}, table)
    return ladder.Scope(table=table, sources=(business('Big 5K').block(),), currency='USD', business=True), table


def test_a_count_of_a_named_row_is_a_figure_of_that_row(monkeypatch):
    _, table = _scope(monkeypatch)
    counts = [f for f in table.figures.values() if f.kind == 'count']
    assert sorted(f.shown for f in counts) == ['3', '5']
    assert all(f.origin.get('row_owner') for f in counts)


@pytest.mark.parametrize('reply,stands', [
    ('We have {{c1}} tenders and {{c2}} quotes.', True),
    ('{{c1}} tenders, {{c2}} quotes.', True),
    ('Tenders: {{c1}}. Quotes: {{c2}}.', True),
    ('We have {{c2}} tenders and {{c1}} quotes.', False),
    ('{{c2}} tenders, {{c1}} quotes.', False),
    ('Tenders: {{c2}}. Quotes: {{c1}}.', False),
    ('There are {{c1}} quotes.', False),
])
def test_two_counts_with_their_names_swapped_are_held_and_the_right_ones_stand(monkeypatch, reply, stands):
    ctx, table = _scope(monkeypatch)
    # c1 is the 5 of Tenders, c2 the 3 of Quotes (the table's own order)
    got = ladder.check_reply(figure_ids.refs(reply, table), ctx)
    assert (not got.missing) is stands, (reply, got)
