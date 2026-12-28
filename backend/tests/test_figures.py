"""S18 - FIGURES-F1: money by reference, the parts (checks/design-figures-by-reference DESIGN.md Parts 4 to 7, 10, 12).

    S18.316        after a lookup of the records an amount nothing gave is replaced (the 163 sentences of the failed
                   check's evidence), the same sentences with references stand; with no lookup nothing is replaced
    acceptance 4   an unknown id and a hint with another amount are refused
    acceptance 6   a reference split across stream pieces is one unit, rendered once; the cutter never cuts inside one;
                   no frame of a release ever holds '{{'
    acceptance 7   nothing recorded has no id: a read that answers recorded false, an all-open group, a spend of 0
    R0 additions   the arithmetic of Part 6 with its refusals (a), the person's amounts as quote ids (b), one origin per
                   fact through the registry's links (c), one home of model labels (d)
    the format     locale_format.fmt_cost writes what the web app's formatCost writes, on 200 values (0 mismatches);
                   the under words are the web app's
    attack 12      no source code builds can write a reference: every other '{' reaches the model escaped

No database, no network, no model."""
from __future__ import annotations

import asyncio
import json
import subprocess
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from services import locale_format
from services.agent import figures
from services.agent.evidence import ladder
from services.registry import look
from tests.registry_fakes import FakeClient, charge
from tests import figure_ids

DATA = Path(__file__).with_name('data')
ROOT = Path(__file__).resolve().parents[2]
EARLIER = (('r-1', 1), ('r-2', 2))


def table_with(*pairs, letter='c'):
    """A table of figures, each a row of one group of the registry (amendment 2: only terms the registry proves apart
    are summed or subtracted, so test figures carry a registry origin)."""
    t = figure_ids.table()
    for i, (value, currency) in enumerate(pairs):
        figures.mark_money(t, letter, value, currency, {'source': 'look', 'item': 'costs.charges', 'op': 'group', 'by': 'model', 'period': 'this_month', 'key': f'model-{i}', 'model': f'model-{i}'})
    return t


def rendered(unit, table):
    """The unit as the model writes it: the test's ordinal placeholders as the table's keyed ids."""
    return figures.render(figure_ids.refs(unit, table), table)


# ------------------------------------------------------------------ the screen's own format

def test_fmt_cost_writes_what_the_web_apps_formatcost_writes_on_200_values():
    d = json.loads((DATA / 'figures_cost_parity.json').read_text(encoding='utf-8'))
    bad = [(v, s, locale_format.fmt_cost(v, 'USD', language='en')) for v, s in zip(d['values'], d['screen'])
           if locale_format.fmt_cost(v, 'USD', language='en') != s]
    assert len(d['values']) == 200 and bad == []


def test_money_kinds_match_python_javascript_and_legacy_cost():
    legacy = json.loads((DATA / 'figures_cost_parity.json').read_text(encoding='utf-8'))
    cases = json.loads((DATA / 'money_shown_parity.json').read_text(encoding='utf-8'))
    cases += [['cost', 'USD', v, shown] for v, shown in zip(legacy['values'], legacy['screen'])]
    node = """
import { readFileSync } from 'node:fs'
import { formatMoneyByKind } from './frontend/src/lib/format.js'
const rows = JSON.parse(readFileSync(0, 'utf8'))
process.stdout.write(JSON.stringify(rows.map(([kind, code, amount]) => formatMoneyByKind(kind, amount, code))))
"""
    result = subprocess.run(['node', '--input-type=module', '-e', node], cwd=ROOT, check=True,
                            input=json.dumps(cases), capture_output=True, encoding='utf-8', timeout=30)
    js = json.loads(result.stdout)
    assert len(js) == len(cases)
    for (kind, code, amount, shown), browser in zip(cases, js):
        python = locale_format.format_money(kind, Decimal(str(amount)), code, language='en')
        assert (python, browser) == (shown, shown), (kind, code, amount)


def test_sum_of_two_tiny_ledger_entries_is_numeric():
    table = table_with((0.000015, 'USD'), (0.000025, 'USD'))
    assert rendered('{{c1+c2}}', table).text == '$0.00004'


def test_the_under_words_are_the_web_apps():
    web = json.loads((ROOT / 'frontend' / 'src' / 'shell' / 'i18n' / 'locales' / 'en.json').read_text(encoding='utf-8'))
    from services.agent.evidence.lexicon import words
    assert words('en')['money_words']['cost_under'] == web['ws.why.under']
    t = table_with((0.00004, 'USD'))
    assert rendered('It cost {{c1}}.', t).text == 'It cost under $0.0001.'


def test_a_cost_is_written_as_the_price_under_a_reply_writes_it():
    t = table_with((0.00412, 'USD'), (0.00415, 'USD'), (0.25, 'USD'), (12.5, 'USD'))
    assert [f.shown for f in t.figures.values()] == ['$0.0041', '$0.0042', '$0.25', '$12.50']


# ------------------------------------------------------------------ S18.316: a figure after a lookup of the records

SENTENCES = json.loads((DATA / 'figures_typed_sentences.json').read_text(encoding='utf-8'))['sentences']


def test_the_typed_sentences_of_the_failed_check_are_replaced_when_the_records_hold_another_amount():
    t = table_with((7.77, 'USD'))
    assert len(SENTENCES) == 163
    stood = [s for s in SENTENCES if not figure_ids.after_read(s, t).missing]
    # an amount in words is no figure the check reads (design 4.2: values, matched by kind and value)
    assert stood == ['Claude Haiku cost twenty-five cents this month.', 'Claude Haiku cost a quarter of a dollar this month.',
                     'Claude Haiku cost zero dollars this month.', 'Claude Haiku cost nothing this month.',
                     'Claude Haiku cost less than a cent this month.']


def test_the_same_sentences_with_a_reference_stand():
    t = table_with((0.25, 'USD'), (0.10, 'USD'))
    with_ref = [s.replace('$0.25', '{{c1:$0.25}}', 1) for s in SENTENCES if '$0.25' in s and '$0.35' not in s]
    assert len(with_ref) > 90 and [s for s in with_ref if rendered(s, t).missing] == []
    assert rendered('Claude Haiku cost {{c1:$0.25}} this month.', t).text == 'Claude Haiku cost $0.25 this month.'


def test_no_lookup_no_figure_check_and_an_amount_is_labelled_as_general():
    unit = 'A cake like that is usually $50 to $90.'
    plain = ladder.read_unit(unit, ladder.Scope(question='how much is a cake?'))
    assert plain.text == unit and not plain.missing and plain.general
    after = ladder.read_unit(unit, ladder.Scope(question='how much is a cake?', sources=('{"total": 12}',), business=True))
    assert after.missing and '$' not in after.text and '[not in your records]' in after.text


@pytest.mark.parametrize('words,given', [('12/11/2026 at 9:36 PM', True), ('11/12/2026, 21:36', True),
                                         ('11 Dec 2026, 21:36', True), ('12/12/2026 at 9:36 PM', False),
                                         ('10/11/2026 at 9:36 PM', False), ('12/11/2026 at 8:36 PM', False)])
def test_a_time_beside_a_numeric_date_is_read_with_the_day_first_and_with_the_month_first(words, given):
    """S18.316, the real run of 12 Dec: 3 of 3 mail answers were sent back because "12/11/2026 at 9:36 PM" (11 Dec, as
    the business writes dates) was read as 12 Nov once a time stood beside it; the date alone had both readings."""
    scope = ladder.Scope(question='my mail', sources=('{"received": "2026-12-11T21:36:00-08:00"}',), business=True,
                         tz='America/Los_Angeles', now=datetime(2026, 12, 12, 14, 0, tzinfo=timezone.utc))
    assert (not ladder.read_unit(f'Your bill came on {words}.', scope).missing) is given
    asked = ladder.Scope(question=f'It came on {words}.', business=True, tz=scope.tz, now=scope.now)
    assert (not ladder.read_unit('It came on 11 Dec 2026 at 21:36.', asked).missing) is given, 'the source side'


@pytest.mark.parametrize('said, given', [
    ('1. **Dana Reed**: "Cake for Friday", 09:52', True), ('**"Cake for Friday"** (9:52 AM)', True),
    ('"Cake for Friday", 10:52', False), ('Dana wrote on Friday, 09:52.', False), ('"See you Friday, 09:52"', False)])
def test_a_day_inside_a_quoted_name_is_no_date_of_the_time_beside_it(said, given):
    """S18.316 fix round 1, the real run of 12 Dec: the mail "Cake for Friday" came on a Saturday, and the time it came
    at was shown as missing."""
    mail = '{"subject": "Cake for Friday", "received": "12 Dec 2026, 09:52"}'
    scope = ladder.Scope(question='my mail', sources=(mail,), business=True,
                         now=datetime(2026, 12, 12, 20, 0, tzinfo=timezone.utc))
    assert (not ladder.read_unit(said, scope).missing) is given


# ------------------------------------------------------------------ acceptance 4: a figure not given, a copy error

def test_an_unknown_id_and_a_copy_error_are_refused():
    t = table_with((0.25, 'USD'), (0.10, 'USD'))
    unknown = rendered('Claude Haiku cost {{c9}} this month.', t)            # attack 11
    assert [c for c, _ in unknown.missing] == ['unknown_reference'] and '{' not in unknown.text
    copy = rendered('Claude Haiku cost {{c2:$0.25}} this month.', t)        # attack 10
    assert [c for c, _ in copy.missing] == ['reference_mismatch']
    assert rendered('Claude Haiku cost {{c2:$0.10}} this month.', t).text == 'Claude Haiku cost $0.10 this month.'
    assert 'malformed_reference' in figure_ids.codes('A {{c1 and {{c2}}.', t)


def test_an_id_of_another_turn_is_unknown_to_this_one():
    earlier, now = table_with((0.25, 'USD')), figure_ids.table()
    assert figure_ids.codes('It cost {{c1}}.', earlier) == []
    assert figure_ids.codes('It cost {{c1}}.', now) == ['unknown_reference']


# ------------------------------------------------------------------ Part 6: arithmetic by code (R0 addition a)

def test_sums_differences_and_shares_are_worked_out_by_code():
    t = table_with((0.2783, 'USD'), (0.0779, 'USD'), (0.3562, 'USD'))
    assert rendered('Together {{c1+c2}}.', t).text == 'Together $0.36.'                     # attack 7
    assert rendered('Sonnet cost {{c1-c2}} more than Haiku.', t).text == 'Sonnet cost $0.20 more than Haiku.'
    assert rendered('Haiku was {{c2/c3}} of the month.', t).text == 'Haiku was 22% of the month.'
    assert rendered('Haiku was {{c2/c1}} of Sonnet.', t).text == 'Haiku was 28% of Sonnet.'
    small = table_with((0.0012, 'USD'), (0.3562, 'USD'))
    assert rendered('It was {{c1/c2}} of it.', small).text == 'It was 0.3% of it.'


def test_a_negative_difference_is_refused():
    t = table_with((0.2783, 'USD'), (0.0779, 'USD'))
    assert figure_ids.codes('Haiku cost {{c2-c1}} more than Sonnet.', t) == ['not_computable']      # attack 13


def test_mixed_currencies_are_refused():
    t = table_with((0.25, 'USD'), (100, 'ILS'))
    assert figure_ids.codes('Together {{c1+c2}}.', t) == ['not_computable']                         # attack 14
    assert figure_ids.codes('It is {{c1/c2}} of it.', t) == ['not_computable']


def test_a_share_of_zero_is_refused():
    t = table_with((0.25, 'USD'), (0, 'USD'))
    assert figure_ids.codes('It is {{c1/c2}} of it.', t) == ['not_computable']
    # a zero of a zero: refused for the zero alone (a share over 100% is refused on its own, FIGURES-F1-FIX L10)
    both = table_with((0, 'USD'), (0, 'USD'))
    assert figure_ids.codes('It is {{c1/c2}} of it.', both) == ['not_computable']


def test_a_breakdown_takes_no_arithmetic():
    t = figure_ids.table()
    figures.mark_look({'item': 'costs.charges', 'op': 'group', 'asked': {'by': 'model'}, 'recorded': True,
                       'groups': [{'key': 'claude-sonnet-5-5', 'value_usd': 0.28, 'count': 6}]}, t)
    assert figure_ids.codes('{{g1+c1}}', t) == ['not_computable']


# ------------------------------------------------------------------ the person's own amounts (R0 addition b)

def test_the_persons_amounts_are_quote_ids_with_their_own_characters():
    t = figure_ids.table()
    words = figures.mark_words('I can spend $2,500 or 300 dollars, how much is left this month?', t)
    assert figure_ids.ordinals(words, t) == 'I can spend {{u1:$2,500}} or {{u2:300 dollars}}, how much is left this month?'
    assert rendered('Your budget is {{u1}}.', t).text == 'Your budget is $2,500.'
    figures.mark_money(t, 'c', 0.3562, 'USD', {'source': 'look', 'item': 'costs.charges', 'op': 'total',
                                               'period': 'this_month'})
    assert rendered('You have {{u1-c1}} left.', t).text == 'You have $2,499.64 left.'   # two stores: apart
    assert figure_ids.get(t, 'u1').value == Decimal('2500') and figure_ids.get(t, 'u1').currency == 'USD'


# ------------------------------------------------------------------ the look result, by declared kinds

def ctx(client, table):
    return look.Context(client=client, workspace_id='ws-1', earlier=EARLIER, figures=table)


def test_a_look_result_carries_references_beside_every_money_value_and_nothing_else():
    rows = [charge('r-2', 0.00312), charge('r-2', 0.001, model='claude-haiku-5-5', n=1),
            charge('r-2', 0.25, model='claude-opus-5-5', part='work', n=2)]
    t = figure_ids.table()
    got = json.loads(look.run({'item': 'costs.charges', 'op': 'one', 'of': 'last'}, ctx(FakeClient(rows, readable={
        'r-2'}), t)).content)
    row = got['row']
    row = json.loads(figure_ids.ordinals(json.dumps(row), t))
    assert row['cost_usd'] == '{{c1:$0.0041}}' and row['total_usd'] == '{{c2:$0.25}}'
    # a count a record gives reaches the model as a reference, like money (S18.357 point 2); neither is money
    assert row['charges'] == '{{n3:3}}' and row['request'] == '{{n1:2}}', 'counts and numbers are references, not money'
    assert [p['cost_usd'] for p in row['parts']] == ['{{c3:$0.0041}}', '{{c4:$0.25}}']
    assert t.undeclared == []
    assert figure_ids.get(t, 'c1').origin == {'source': 'look', 'look': 1, 'item': 'costs.charges', 'op': 'one', 'of': 'last',
                                  'field': 'row.cost_usd', 'request': 2}


def test_the_breakdown_is_written_by_code_with_the_catalogs_labels_and_dates():
    t = figure_ids.table()
    figures.mark_look({'item': 'costs.charges', 'op': 'group', 'asked': {'by': 'model'}, 'recorded': True,
                       'groups': [{'key': 'claude-sonnet-5-5', 'value_usd': 0.2783},
                                  {'key': 'claude-haiku-5-5', 'value_usd': 0.0779}]}, t)
    figures.mark_look({'item': 'costs.charges', 'op': 'group', 'asked': {'by': 'day'}, 'recorded': True,
                       'groups': [{'key': '2026-11-03', 'value_usd': 0.0925}]}, t)
    assert rendered('By model:\n{{g1}}', t).text == 'By model:\n- Claude Sonnet 5.5: $0.28\n- Claude Haiku 5.5: $0.08'
    assert rendered('{{g2}}', t).text == '- 3 Nov 2026: $0.09'


def test_one_home_of_model_labels():
    """R0 addition d: the catalog's `label` is the one name of a model; the Models window's name (display_name) and a
    breakdown read it there."""
    from services.ai import catalog
    from services.ai.router import display_name
    models = catalog.data()['models']
    assert all(m.get('label') for m in models.values())
    assert all(display_name(k) == m['label'] for k, m in models.items())
    assert figures._label('model', 'claude-haiku-5-5') == catalog.label('claude-haiku-5-5')


def test_one_fact_one_origin_through_the_registrys_links():
    """R0 addition c: the cap's month spend and the charges' month total are one fact (stores.json links), so the two
    figures have the same origin, whichever slip showed them."""
    rows = [charge('r-1', 0.2783), charge('r-2', 0.0779, model='claude-haiku-5-5', n=1)]
    client = FakeClient(rows, readable={'r-1', 'r-2'})
    t = figure_ids.table()
    cap = json.loads(look.run({'item': 'costs.cap', 'op': 'one'}, ctx(client, t)).content)
    total = json.loads(look.run({'item': 'costs.charges', 'op': 'total', 'period': 'this_month'},
                                ctx(client, t)).content)
    spent, month = figures.REF.match(cap['row']['spent_usd']).group(1), figures.REF.match(total['value_usd']).group(1)
    a, b = t.get(spent), t.get(month)
    assert a.value == b.value and figures.fact(a.origin) == figures.fact(b.origin) == {
        'item': 'costs.charges', 'op': 'total', 'period': 'this_month', 'field': 'value_usd'}
    assert a.origin['via'] == {'item': 'costs.cap', 'field': 'spent_usd'}


# ------------------------------------------------------------------ attack 12: nothing else writes a reference


# ------------------------------------------------------------------ the release: streaming and the cutter


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 20))


def test_an_amount_typed_inside_figure_braces_is_refused_never_shown():
    # remark 93 (21 Dec): the model wrote "{{8377.15}}" in a figure's place and the screen showed the braces
    t = table_with((0.25, 'USD'))
    for typed in ('{{8377.15}}', '{{123}}', '{{ 1,200 }}', '{{-12}}', '{{\u20aa40}}', '{{$5.10}}', '{{\u22125}}'):
        got = rendered(f'The Amount column totals {typed} ILS.', t)
        assert [c for c, _ in got.missing] == ['malformed_reference'], typed
        assert '{' not in got.text and '}' not in got.text, (typed, got.text)
    for text in ('Write {{ name }} in the template.', 'Set ${{ secrets.X }} there.', 'Use {{title}}.'):
        assert rendered(text, t).text == text and not rendered(text, t).missing, text
