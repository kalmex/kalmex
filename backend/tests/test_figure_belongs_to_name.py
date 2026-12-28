"""Named figures at the chat and work release boundaries (scripted rows and replies)."""
import asyncio

from datetime import datetime, timezone

import pytest

from services.agent import figures
from services.agent.evidence import ladder
from services.business_context import BusinessContext
from tests import figure_ids


def business(name):
    return BusinessContext(workspace_id='test', at=datetime(2026, 12, 13, tzinfo=timezone.utc), name=name)


RIGHT = [
    ('own', 'Haiku costs {{c1}}.'),
    ('short', 'Opus costs {{c5}}.'),
    ('no_name', 'The cheaper one costs {{c1}}.'),
    ('previous', 'I would choose Haiku. It costs {{c1}}.'),
    ('heading', '### Haiku\nThe rate is {{c1}}.'),
    ('list', '- Haiku: {{c1}}\n- Fable: {{c2}}'),
    ('table', '| Model | Price |\n| --- | --- |\n| Haiku | {{c1}} |\n| Fable | {{c2}} |'),
    ('comparison', 'Haiku, at {{c1}}, is cheaper than Sonnet at {{c3}}.'),
    ('versions', 'Sonnet is {{c3}} and Sonnet 5.5 (EU) is {{c4}}.'),
    ('contained', 'Sonnet 5.5 (EU) costs {{c4}}.'),
    ('numeric', 'GPT 6.1 costs {{c6}}.'),
    ('ordinary', 'One costs {{c9}} and Today costs {{c8}}.'),
    ('ordinary_lowercase', 'Today one option costs {{c1}}.'),
    ('ordinary_lowercase_adverb', 'Today, Haiku costs {{c1}}.'),
    ('ordered_pair', 'Haiku and Fable: {{c1}} and {{c2}}.'),
    ('ordered_comparison', 'Haiku costs less than Fable: {{c1}} and {{c2}}.'),
    ('unclear', 'Haiku and Fable: {{c1}}.'),
    ('total', 'Haiku and Fable cost {{c1+c2}} in total.'),
    ('other_list', '7-Eleven sells Haiku at {{c1}}.'),
    ('supplier', '7-Eleven quotes {{c7}}.'),
    ('service', 'Assembly costs {{c10}}.'),
    ('service_total', 'Assembly and Repair cost {{c12}} in total.'),
    ('own_brand', 'Big 5K is our registered name.'),
    ('own_brand_subject', 'Big 5K charges {{c1}}.'),
    ('own_brand_two', 'Club 30 is open.'),
]

WRONG = [
    ('model_swap', 'Haiku costs {{c2}}.'),
    ('two_swapped', 'Haiku costs {{c2}} and Fable costs {{c1}}.'),
    ('list_swap', '- Haiku: {{c2}}'),
    ('table_swap', '| Model | Price |\n| --- | --- |\n| Haiku | {{c2}} |'),
    ('full_name_swap', 'Claude Haiku 5.5 is {{c2}}.'),
    ('prefix_swap', 'Sonnet 5.5 (EU) costs {{c3}}.'),
    ('prefix_reverse', 'Sonnet costs {{c4}}.'),
    ('alias_swap', 'Opus costs {{c1}}.'),
    ('ordered_swap', 'Haiku and Fable: {{c2}} and {{c1}}.'),
    ('digit_model_swap', 'GPT 6.1 costs {{c1}}.'),
    ('common_word_swap', 'One costs {{c8}}.'),
    ('service_swap', 'Repair costs {{c10}}.'),
    ('brand_as_price', 'It costs Big 5K.'),
    ('brand_as_budget', 'The budget is Club 30.'),
    ('brand_as_count', 'There are Club 30 employees.'),
]


def scope(name):
    table = figure_ids.table()
    models = [('Claude Haiku 5.5', '1.10'), ('Claude Fable 5.5', '10.10'),
              ('Sonnet', '2.10'), ('Sonnet 5.5 (EU)', '2.20'), ('Claude Opus 5.5', '3.10'),
              ('GPT 6.1', '4.10')]
    figures.mark_look({'item': 'prices.outside', 'op': 'list', 'rows': [
        {'name': label, 'model': f'model-{index}', 'what': 'ai_model', 'output_usd': float(price)}
        for index, (label, price) in enumerate(models, 1)
    ] + [{'name': label, 'what': 'service', 'price_usd': price}
         for label, price in [('7-Eleven', 3.20), ('Today', 4.20), ('One', 5.20)]]}, table)
    figures.mark_look({'item': 'business.profile', 'op': 'one', 'row': {'services': [
        {'name': 'Assembly', 'price': 'USD 300'}, {'name': 'Repair', 'price': 'USD 400'},
    ]}}, table)
    figures.mark_money(table, 'c', 700, 'USD', {'source': 'calculate'})
    return ladder.Scope(table=table, sources=(business(name).block(),), currency='USD', business=True)


@pytest.mark.parametrize('key,reply,stands', [(*case, stands) for cases, stands in ((RIGHT, True), (WRONG, False))
                                                     for case in cases],
                         ids=[key for key, _ in RIGHT + WRONG])
def test_named_figures(key, reply, stands):
    ctx = scope('Club 30' if 'Club' in reply else 'Big 5K')
    got = ladder.check_reply(figure_ids.refs(reply, ctx.table), ctx)
    assert (not got.missing) is stands, (key, got)


def test_name_and_figure_in_separate_stream_pieces():
    from services.agent.fields import checked_release

    async def stream():
        ctx = scope('Big 5K')
        shown = []

        async def emit(unit):
            shown.append(unit)

        release = checked_release(emit, ctx, ctx.table)
        await release.piece('Haiku costs ')
        assert shown == []
        await release.piece(figure_ids.refs('{{c2}}.', ctx.table))
        await release.close()
        assert '$10.10' not in release.accepted_text()
        assert release.missing[0][0] == 'wrong_row'

    asyncio.run(stream())


def test_paired_prices_without_a_colon_and_supplier_names():
    ctx = scope('Big 5K')
    prices = figures.mark_look({'item': 'prices.outside', 'op': 'list', 'rows': [
        {'name': 'Standard', 'provider': 'Airline', 'what': 'ticket', 'price_usd': 22},
        {'name': 'Standard', 'provider': 'Coach', 'what': 'fare', 'price_usd': 15},
    ]}, ctx.table)
    airline, coach = (row['price_usd'] for row in prices['rows'])
    assert not ladder.check_reply(f'Airline Standard and Coach Standard cost {airline} and {coach}.', ctx).missing
    assert len(ladder.check_reply(f'Airline Standard and Coach Standard cost {coach} and {airline}.', ctx).missing) == 2
    assert ladder.check_reply(f'Airline Standard costs {coach}.', ctx).missing[0][0] == 'wrong_row'
    assert not ladder.check_reply(f'Standard costs {coach}.', ctx).missing


def test_equal_prices_keep_separate_references():
    ctx = scope('Big 5K')
    got = figures.mark_look({'item': 'prices.outside', 'op': 'list', 'rows': [
        {'name': 'Fast Task', 'what': 'ai_model', 'input_usd': 2},
        {'name': 'Deep Task', 'what': 'ai_model', 'input_usd': 2},
    ]}, ctx.table)
    fast, deep = (row['input_usd'] for row in got['rows'])
    assert not ladder.check_reply(f'Fast Task costs {fast}.', ctx).missing
    assert ladder.check_reply(f'Fast Task costs {deep}.', ctx).missing[0][0] == 'wrong_row'
