"""The one read of what the AI cost (services/registry/reads.py costs_charges), on a stand-in of the ledger: the price under a reply,
the Usage window's figures and the chat's own `cost` tool come from it.

A figure is the sum of the settled charges, and `count` is their number; a charge that is not settled yet is `open` beside it and never
a 0; nothing recorded is said as that; a person who may not read a reply gets the same answer as for one that cost nothing. Who may read
which row is proven on a real database in db/tests/test_registry_costs_rights.py.
"""
from __future__ import annotations

import asyncio
import json
from decimal import Decimal
from types import SimpleNamespace

import pytest

from services.mind import WORDS, tools
from services.registry import reads
from tests.registry_fakes import FakeClient, charge

OPEN = charge('r-2', None, status='reserved', model='claude-opus-5-5', part='work', feature='work.do', n=1)
FIVE = [charge(f'r-{i}', 0.01, n=i) for i in range(5)]
ASKED = charge('r-now', None, status='reserved', n=9)       # the charge reserved for the question being answered


def one(client, request='r-2'):
    return reads.costs_charges(client, 'ws-1', 'one', request=request)


def total(client, own=None):
    return reads.costs_charges(client, 'ws-1', 'total', period='this_month', own_request=own)


def of_chat(client, own=None):
    return reads.costs_charges(client, 'ws-1', 'chat', chat='chat-1', own_request=own)


# ------------------------------------------------------------------ settled charges

def test_a_reply_costs_the_sum_of_its_ledger_rows_and_names_both_models():
    rows = [charge('r-2', 0.00312), charge('r-2', 0.001, model='claude-haiku-5-5', n=1), charge('r-1', 0.5)]
    got = one(FakeClient(rows, readable={'r-1', 'r-2'}))
    row = got['row']
    assert got['recorded'] is True and row['charges'] == 2 and row['open'] == 0
    assert Decimal(str(row['cost_usd'])) == Decimal('0.00312') + Decimal('0.001')
    assert row['cost_usd'] == row['total_usd'] and row['basis'] == 'measured'
    assert [(m['model'], m['label']) for m in row['models']] == [('claude-sonnet-5-5', 'Claude Sonnet 5.5'), ('claude-haiku-5-5', 'Claude Haiku 5.5')]
    assert one(FakeClient(rows, readable={'r-1', 'r-2'}), 'r-1')['row']['cost_usd'] == 0.5


def test_a_reply_that_started_work_splits_its_own_part_from_the_works():
    rows = [charge('r-2', 0.004), charge('r-2', 0.25, model='claude-opus-5-5', part='work', n=1)]
    row = one(FakeClient(rows, readable={'r-2'}))['row']
    assert row['cost_usd'] == 0.004, "the reply's cost is its own part"
    assert Decimal(str(row['total_usd'])) == Decimal('0.254')
    assert {p['part']: p['cost_usd'] for p in row['parts']} == {'conversation': 0.004, 'work': 0.25}
    assert [(m['part'], m['model']) for m in row['models']] == [('conversation', 'claude-sonnet-5-5'), ('work', 'claude-opus-5-5')]
    mark = reads.charge(FakeClient(rows, readable={'r-2'}), 'ws-1', 'r-2')
    assert (mark['cost_usd'], mark['total_usd'], mark['models']) == (row['cost_usd'], row['total_usd'], row['models'])


def test_a_period_is_the_usage_windows_own_figure_and_a_chat_the_sum_of_its_messages():
    rows = [charge('r-1', 0.25), charge('r-2', 0.5, part='work', feature='think', n=1), charge('r-2', 0.125, model='claude-haiku-5-5', n=2),
            charge('r-9', 7)]
    client = FakeClient(rows, readable={'r-1', 'r-2'})
    got = total(client)
    assert (got['value_usd'], got['count'], got['scope']) == (7.875, 4, 'business')
    assert ('rpc', 'kalmex_usage_figures_v2') in client.calls, "the Usage window's own function"
    assert of_chat(client) == {'recorded': True, 'scope': 'readable', 'value_usd': 0.875, 'count': 3}
    member = total(FakeClient(rows, readable={'r-1', 'r-2'}, business=False))
    assert (member['value_usd'], member['count'], member['scope']) == (0.875, 3, 'readable')


# ------------------------------------------------------------------ nothing recorded

def test_nothing_recorded_is_never_a_figure():
    client = FakeClient([], readable={'r-1', 'r-2'})
    for got in (one(client), one(client, None), total(client), of_chat(client)):
        assert got == {'recorded': False, 'why': 'none'}
    assert reads.charge(client, 'ws-1', 'r-2') is None


def test_a_reply_a_person_may_not_read_answers_like_one_that_cost_nothing():
    rows = [charge('r-2', 0.004)]
    assert one(FakeClient(rows, readable=set())) == one(FakeClient([], readable={'r-2'})) == {'recorded': False, 'why': 'none'}
    assert reads.charge(FakeClient(rows, readable=set()), 'ws-1', 'r-2') is None


# ------------------------------------------------------------------ settled and open

@pytest.mark.parametrize('business', [True, False], ids=['owner', 'member'])
def test_only_open_charges_are_said_as_open_and_never_as_0(business):
    client = FakeClient([OPEN], readable={'r-2'}, business=business)
    for got in (one(client), total(client), of_chat(client), reads.charge(client, 'ws-1', 'r-2')):
        assert got == {'recorded': False, 'why': 'open', 'open': 1}


@pytest.mark.parametrize('business', [True, False], ids=['owner', 'member'])
def test_settled_beside_open_is_the_settled_sum_and_the_open_ones_are_counted(business):
    client = FakeClient([charge('r-1', 0.003), OPEN], readable={'r-1', 'r-2'}, business=business)
    for got in (total(client), of_chat(client)):
        assert (got['recorded'], got['value_usd'], got['count'], got['open']) == (True, 0.003, 1, 1), got


def test_the_open_part_of_a_reply_has_no_cost():
    # its own part settled, the work it started open
    row = one(FakeClient([charge('r-2', 0.004), OPEN], readable={'r-2'}))['row']
    assert (row['cost_usd'], row['total_usd'], row['open'], row['charges'], row['basis']) == (0.004, 0.004, 1, 2, 'estimated')
    assert row['parts'] == [{'part': 'conversation', 'cost_usd': 0.004, 'open': 0}, {'part': 'work', 'open': 1}]
    assert row['models'][1] == {'part': 'work', 'provider': 'anthropic', 'model': 'claude-opus-5-5', 'label': 'Claude Opus 5.5', 'open': 1}
    # its own part open, the work settled: the reply has no cost yet, the settled total stands
    own_open = [charge('r-2', None, status='reserved'), charge('r-2', 0.25, model='claude-opus-5-5', part='work', n=1)]
    row = one(FakeClient(own_open, readable={'r-2'}))['row']
    assert 'cost_usd' not in row and (row['total_usd'], row['open']) == (0.25, 1)
    mark = reads.charge(FakeClient(own_open, readable={'r-2'}), 'ws-1', 'r-2')
    assert mark['recorded'] is True and 'cost_usd' not in mark and mark['open'] == 1


# ------------------------------------------------------------------ the question that is being answered

@pytest.mark.parametrize('business', [True, False], ids=['owner', 'member'])
def test_the_answered_question_is_neither_counted_nor_called_open(business):
    client = FakeClient(FIVE + [ASKED], readable={'r-now', *(f'r-{i}' for i in range(5))}, business=business)
    for got in (total(client, 'r-now'), of_chat(client, 'r-now')):
        assert (got['count'], got['value_usd']) == (5, 0.05) and 'open' not in got, got
    assert total(client)['open'] == of_chat(client)['open'] == 1, 'without the request every open charge is named'


@pytest.mark.parametrize('business', [True, False], ids=['owner', 'member'])
def test_another_open_charge_is_still_named_also_under_the_same_feature(business):
    for other in (charge('r-w', None, status='reserved', part='work', feature='work.do', n=3), charge('r-w', None, status='reserved', n=4)):
        client = FakeClient(FIVE + [ASKED, other], readable={'r-now', 'r-w', *(f'r-{i}' for i in range(5))}, business=business)
        for got in (total(client, 'r-now'), of_chat(client, 'r-now')):
            assert (got['count'], got['open'], got['value_usd']) == (5, 1, 0.05), got


def test_with_nothing_but_the_question_itself_there_is_no_cost_yet():
    client = FakeClient([ASKED], readable={'r-now'})
    for got in (total(client, 'r-now'), of_chat(client, 'r-now')):
        assert got == {'recorded': False, 'why': 'open', 'open': 0}


# ------------------------------------------------------------------ the month's limit, and what the chat says

def test_the_limit_of_the_month_with_what_was_spent_of_it():
    rows = [charge('r-1', 0.4), charge('r-2', None, status='reserved', n=1)]
    got = reads.costs_cap(FakeClient(rows, readable={'r-1', 'r-2'}), 'ws-1')
    assert got == {'recorded': True, 'row': {'budget_usd': 150.0, 'cap_is_default': True, 'reached': False, 'month': '2026-11-01', 'spent_usd': 0.4}}
    assert 'spent_usd' not in reads.costs_cap(FakeClient([OPEN], readable={'r-2'}), 'ws-1')['row']


def said(client):
    opened = []
    ctx = SimpleNamespace(client=client, workspace_id='ws-1', request_id='r-now', conversation_id='chat-1', opens=lambda **what: opened.append(what))
    got = asyncio.run(tools.cost({}, ctx))
    assert opened == [{'place': 'usage'}]
    return got


def test_the_chat_says_the_figures_of_the_ledger_and_whose_they_are():
    rows = [charge('r-1', 0.25), charge('r-9', 7), ASKED]
    got = said(FakeClient(rows, readable={'r-1', 'r-now'}))
    assert (got['this_chat'], got['today'], got['this_month']) == ('$0.25', '$7.25', '$7.25')
    assert got['today_and_month_are_of'] == WORDS['cost.business'] and got['month_limit'].startswith('$150.00')
    got = said(FakeClient(rows, readable={'r-1', 'r-now'}, business=False))
    assert (got['this_chat'], got['this_month'], got['today_and_month_are_of']) == ('$0.25', '$0.25', WORDS['cost.person'])


def test_the_chat_never_says_0_for_what_has_no_cost():
    got = said(FakeClient([OPEN], readable={'r-2', 'r-now'}))
    assert got['this_chat'] == got['this_month'] == WORDS['cost.open']
    got = said(FakeClient([], readable={'r-now'}))
    assert got['this_chat'] == got['this_month'] == WORDS['cost.none'] and '$0' not in json.dumps(got)
