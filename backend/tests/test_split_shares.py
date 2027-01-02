"""The shares of a split are worked out by the calculator: they add up to the total, and it says how the last cent went."""
from __future__ import annotations

from decimal import Decimal

import pytest

from services.agent import calculator


@pytest.mark.parametrize('total,n', [('100', 3), ('900', 3), ('0.01', 3), ('10', 7), ('1', 1), ('1234.57', 12), ('5', 2)])
def test_the_shares_add_up_to_the_total_exactly(total, n):
    shares = calculator.split_shares(Decimal(total), Decimal(n))
    assert len(shares) == n and sum(shares) == Decimal(total)
    assert max(shares) - min(shares) <= Decimal('0.01')


def test_100_between_3_adds_up_to_100_00_and_says_how_the_last_cent_went():
    got = [calculator.calculate(f'split_share(100, 3, {i})') for i in (1, 2, 3)]
    assert [g['result'] for g in got] == ['33.34', '33.33', '33.33']
    assert sum(Decimal(g['result']) for g in got) == Decimal('100.00')
    note = got[0]['note']
    assert '33.34' in note and 'first share' in note and '100.00' in note


def test_900_between_3_bakeries_is_even_and_needs_no_note():
    got = [calculator.calculate(f'split_share(900, 3, {i})') for i in (1, 2, 3)]
    assert [g['result'] for g in got] == ['300'] * 3 and not any('note' in g for g in got)


@pytest.mark.parametrize('expression', ['split_share(100, 0, 1)', 'split_share(100, 3, 4)', 'split_share(100, 3, 0)',
                                        'split_share(100, 2.5, 1)', 'split_share(-5, 3, 1)',
                                        'split_share(10.005, 3, 1)', 'split_share(100, 3)'])
def test_a_split_that_cannot_be_made_is_refused(expression):
    with pytest.raises(calculator.CalcError):
        calculator.calculate(expression)


def test_the_chats_own_tool_gives_the_share_and_how_the_last_cent_went():
    import asyncio
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from services.mind import tools
    ctx = SimpleNamespace(now=datetime(2026, 12, 30, tzinfo=timezone.utc))
    got = asyncio.run(tools.calculate({'expression': 'split_share(100, 3, 1)'}, ctx))
    assert got['result'] == '33.34' and 'first share' in got['note']
    assert 'error' in asyncio.run(tools.calculate({'expression': 'split_share(100, 0, 1)'}, ctx))
