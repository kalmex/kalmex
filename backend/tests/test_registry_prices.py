"""S18 - FIGURES-PRICE-SOURCE: what an AI model or an outside service costs in general, read by the conversation
through the one lookup (`look prices.outside list`) from Kalmex's own dated price tables: AI models through the
catalogue (services/ai/catalog.py, the same prices the Models window shows), every other service and tool through
services/usage/prices.py. Every price a reference with its date and page; the example request worked by code.
Stand-ins only (the automatic code checks of rule 43); the feature is proven on the real AI
"""
from __future__ import annotations

import json
import re
from datetime import date

import pytest

from services.ai import catalog, model_view
from services.ai.types import Usage
from services.registry import guard, look, reads
from services.usage import prices
from tests import figure_ids
from tests.registry_fakes import FakeClient, Raising


def _ref_words(reference) -> str:
    """The words inside a reference ({{n_xxxxx:15 December 2026}} -> 15 December 2026): a count, a date or a percentage
    a record gives reaches the model as a reference like money does (S18.357 point 2)."""
    got = re.fullmatch(r'\{\{[a-z]_\w+:(.*)\}\}', str(reference))
    assert got, reference
    return got.group(1)


def _day(iso: str) -> str:
    """A stored day as a person writes it (figures.record_ref): the month's name, the same in every date order."""
    day = date.fromisoformat(iso[:10])
    return f'{day.day} {day:%B} {day.year}'

WS = 'ws-prices'
SLIP = {'item': 'prices.outside', 'op': 'list'}
MONEY_FIELDS = ('input_usd', 'output_usd', 'example_usd', 'price_usd')


def read(filter=None, client=None):
    return reads.prices_outside(client or FakeClient(), WS, 'list', filter=filter)


def looked(slip=SLIP, table=None, client=None):
    got = look.run(slip, look.Context(client=client or FakeClient(), workspace_id=WS, figures=table))
    return json.loads(got.content), got


def day(monkeypatch, on: date):
    monkeypatch.setattr(reads, '_price_day', lambda client, ws: on)


# ------------------------------------------------------------------ every row equals its home (weak point b)

@pytest.mark.parametrize('on', [date(2026, 11, 30), date(2026, 12, 1), date(2026, 12, 31), date(2027, 1, 1)])
def test_every_model_row_is_the_catalogues_price_and_the_models_windows(monkeypatch, on):
    """Around both price changes of the catalogue (2026-12-01, 2027-01-01): the price in force on the business's day,
    the same the Models window shows for that day, and the example worked by the catalogue's own cost."""
    day(monkeypatch, on)
    cat = catalog.default()
    example = prices.example_request()
    rows = [r for s in ('current', 'legacy', 'preview') for r in read({'status': s}).get('rows', [])]
    assert {r['model'] for r in rows} == {m for m in cat.models if cat.prices_on(m, on) and cat.entry(m)['status'] != 'retired'}
    for r in rows:
        price = cat.prices_on(r['model'], on)
        window = model_view._row(cat, r['model'], [], on)['prices']
        assert (r['input_usd'], r['output_usd']) == (price['input'], price['output']) == \
            (window['input'], window['output']), r['model']
        assert r['example_usd'] == catalog.cost(r['model'], Usage(**example), on=on), r['model']
        assert r['class'] == cat.class_of(r['model'], on)
        entry = cat.entry(r['model'])
        assert r['checked_on'] == entry['verified'] and r['name'] == entry['label']
        assert r['source'] == prices.table()['sources'][entry['provider']]


def test_a_price_change_dated_on_the_business_day_is_in_force(monkeypatch):
    changed = next(m for m in catalog.default().models if (catalog.entry(m) or {}).get('price_changes'))
    starts = date.fromisoformat(catalog.entry(changed)['price_changes'][0]['from'])
    day(monkeypatch, starts)
    on = read({'what': 'ai_model', 'status': catalog.entry(changed)['status']})
    row = next(r for r in on['rows'] if r['model'] == changed)
    assert row['output_usd'] == catalog.entry(changed)['price_changes'][0]['output']


@pytest.mark.parametrize('utc,zone,model', [
    # Gemini 4 Argon's price change of 2026-12-01: in Tokyo it is already the 1st while UTC is still on the 30th
    ((2026, 11, 30, 20, 0), 'Asia/Tokyo', 'gemini-4-argon'),
    # a change far from the machine's own date, so the server's day can never stand in for the business's day
    ((2099, 5, 31, 20, 0), 'Asia/Tokyo', 'claude-haiku-5-5'),
])
def test_the_price_in_force_is_the_one_of_the_businesss_own_day(monkeypatch, utc, zone, model):
    """Plant C2: the read's day is today on the business's calendar (its Region), never UTC's or the server's."""
    from datetime import datetime, timedelta, timezone
    from services import business_context, workspace_settings
    at = datetime(*utc, tzinfo=timezone.utc)
    doc = json.loads(json.dumps(catalog.data()))
    entry = doc['models'][model]
    if not entry.get('price_changes'):
        entry['price_changes'] = [{'from': '2099-06-01', 'input': 7.0, 'output': 70.0, 'cache_read': 0.7}]
    cat = catalog.Catalogue(doc, *(catalog._catalogue_file(n) for n in catalog.FILES))
    monkeypatch.setattr(catalog, 'default', lambda: cat)
    monkeypatch.setattr(business_context, '_utcnow', lambda: at)
    workspace_settings.pin(WS, timezone=zone)
    try:
        business_day = (at + timedelta(hours=9)).date()
        assert business_day != at.date() and reads._price_day(FakeClient(), WS) == business_day
        status = entry['status']
        row = next(r for r in read({'what': 'ai_model', 'status': status})['rows'] if r['model'] == model)
        assert row['output_usd'] == entry['price_changes'][0]['output'] == cat.prices_on(model, business_day)['output']
        assert row['output_usd'] != cat.prices_on(model, at.date())['output'], 'not the price of the UTC day'
    finally:
        workspace_settings.unpin(WS)


def _leaves(node, path=()):
    if isinstance(node, dict):
        for k, v in node.items():
            yield from _leaves(v, path + (k,))
    elif isinstance(node, (int, float)) and not isinstance(node, bool):
        yield path, node


def test_every_service_row_is_its_prices_json_leaf():
    table = prices.table()
    rows = [r for r in read({'what': 'service'})['rows'] if 'price_usd' in r]
    want = {(p, '.'.join(path)): v for p, spec in table['providers'].items() for path, v in _leaves(spec)
            if any('per_' in k for k in path) and not set(path) & set(table['not_prices'])}
    want |= {(t, '.'.join(path)): v for t, spec in table['tools'].items() for path, v in _leaves(spec)
             if any('per_' in k for k in path)}
    for r in rows:
        home = r['name'] if r['name'] in table['tools'] else r['provider']
        read_on = table['providers'][home]['images_checked_on'] if r['unit'].startswith('images_') else table['checked_on']
        assert want[(home, r['unit'])] == r['price_usd'] and r['checked_on'] == read_on, r
        assert r['source'] == table['sources'][r['provider']]
    assert len(rows) == len(want) == len({(r['name'] if r['name'] in table['tools'] else r['provider'], r['unit'])
                                          for r in rows}), 'one row per price leaf, no more, no less'


def test_kalmex_own_fallback_and_estimate_are_never_prices():
    rows = read()['rows']
    units = ' '.join(str(r.get('unit')) for r in rows)
    assert 'fallback_per_million' not in units and 'image_estimate_usd' not in units
    assert set(prices.not_prices()) == {'fallback_per_million', 'image_estimate_usd'}
    perplexity = [r for r in rows if r['provider'] == 'perplexity']
    assert perplexity == [{'what': 'response_cost', 'name': 'perplexity', 'provider': 'perplexity', 'priced': False,
                           'unit': 'request', 'checked_on': prices.table()['checked_on'],
                           'source': prices.table()['sources']['perplexity']}], 'no rate published: no amount'


def test_the_example_size_is_the_tables_own():
    assert prices.example_request() == {'input_tokens': 1000, 'output_tokens': 300}
    assert {k: read()['example'][k] for k in ('input_tokens', 'output_tokens')} == prices.example_request()


# ------------------------------------------------------------------ order, filters, cap

def test_cheapest_model_first_then_services_and_only_current_models_by_default():
    rows = read()['rows']
    models = [r for r in rows if r['what'] == 'ai_model']
    assert rows[:len(models)] == models, 'AI models first'
    assert [r['output_usd'] for r in models] == sorted(r['output_usd'] for r in models)
    assert {r['status'] for r in models} == {'current'}, 'a legacy or preview model only when asked'
    assert models[0]['class'] == 'light'


def test_a_filter_on_a_models_own_property_lists_models_only():
    legacy = read({'status': 'legacy'})['rows']
    assert legacy and {r['status'] for r in legacy} == {'legacy'} and {r['what'] for r in legacy} == {'ai_model'}
    light = read({'class': 'light'})['rows']
    assert light and {r['class'] for r in light} == {'light'} and {r['what'] for r in light} == {'ai_model'}
    services = read({'what': 'service'})['rows']
    assert services and 'ai_model' not in {r['what'] for r in services}
    google = read({'provider': 'google'})['rows']
    assert {r['provider'] for r in google} == {'google'} and {'ai_model'} < {r['what'] for r in google}


# ------------------------------------------------------------------ a filter says what it left out (fix 1, M2)
# "GPT 6 Sol is not listed" (check 1, real AI): the default read lists current models only and said nothing of the
# rest, so a legacy model the table holds was said to be missing. The rule: the result counts per status the models
# every other filter keeps and the status leaves out, and the words say to look again with that status first.

def _left_out(flt):
    cat = catalog.default()
    status = (flt or {}).get('status') or 'current'
    got: dict = {}
    for m in cat.models:
        e = cat.entry(m)
        if (cat.prices_on(m, reads._price_day(FakeClient(), WS)) and e['status'] != status
                and (flt or {}).get('provider') in (None, e['provider'])
                and (flt or {}).get('class') in (None, cat.class_of(m, reads._price_day(FakeClient(), WS)))
                and (flt or {}).get('what') in (None, 'ai_model')):
            got[e['status']] = got.get(e['status'], 0) + 1
    return got


@pytest.mark.parametrize('flt', [None, {'provider': 'openai'}, {'what': 'ai_model', 'provider': 'openai'},
                                 {'what': 'ai_model', 'class': 'light'}, {'status': 'legacy'}, {'status': 'preview'},
                                 {'what': 'service'}])
def test_a_read_counts_the_models_its_status_left_out(flt):
    got = read(flt)
    want = _left_out(flt)
    assert got.get('other_status', {}) == want, (flt, got.get('other_status'))
    assert (flt or {}).get('what') == 'service' or want, 'every model read leaves some status out today'


def test_the_default_read_of_openai_names_the_legacy_models_and_a_second_look_lists_gpt_6_sol():
    """The check's case N1: "GPT 6 Sol" is legacy. The default read says legacy models were left out; the look with
    that status lists it with its price and date."""
    first, _ = looked({**SLIP, 'filter': {'what': 'ai_model', 'provider': 'openai'}})
    assert 'GPT 6 Sol' not in {r['name'] for r in first['rows']}
    assert first['other_status'] == {'legacy': sum(1 for m in catalog.default().models
                                                   if catalog.entry(m)['provider'] == 'openai'
                                                   and catalog.entry(m)['status'] == 'legacy')}
    again, _ = looked({**SLIP, 'filter': {'what': 'ai_model', 'provider': 'openai', 'status': 'legacy'}},
                      table=figure_ids.table())
    sol = next(r for r in again['rows'] if r['name'] == 'GPT 6 Sol')
    assert _ref_words(sol['checked_on']) == _day(catalog.entry('gpt-6-sol')['verified']) and sol['output_usd'].startswith('{{c')


def test_the_left_out_counts_reach_the_model_as_counts():
    table = figure_ids.table()
    out, _ = looked({**SLIP, 'filter': {'what': 'ai_model', 'class': 'light'}}, table=table)
    assert out['other_status'] and all(_ref_words(v).isdigit() for v in out['other_status'].values())     # counts, as references
    assert not [u for u in table.undeclared if 'other_status' in u], table.undeclared


def test_an_empty_read_still_says_what_its_status_left_out(monkeypatch):
    """A provider with only legacy models today: the default read finds no row and still names the legacy ones."""
    doc = json.loads(json.dumps(catalog.data()))
    for m, e in doc['models'].items():
        if e.get('provider') == 'openai':
            e['status'] = 'legacy'
    cat = catalog.Catalogue(doc, *(catalog._catalogue_file(n) for n in catalog.FILES))
    monkeypatch.setattr(catalog, 'default', lambda: cat)
    got = read({'what': 'ai_model', 'provider': 'openai'})
    openai = sum(1 for e in doc['models'].values() if e.get('provider') == 'openai' and e.get('prices'))
    assert got['recorded'] is False and got['other_status'] == {'legacy': openai} and openai


def test_the_words_say_look_again_with_the_left_out_status_before_not_listed():
    words = look.description()
    assert 'other_status' in words
    assert 'Before you say a model is not listed, look it up by its name' in words


# ------------------------------------------------------------------ a named lookup finds every status (fix 1b, M2)
# The real model (fix 1 run) was told what a list left out and still answered "I think you mean GPT 6.1 Sol" for the
# legacy GPT 6 Sol. The rule no longer depends on the model looking again: a lookup that names an item finds it
# whatever its status, with its status and date; the status filter applies only to a list with no name.

def _status_of(status):
    cat = catalog.default()
    return [m for m in cat.models if cat.entry(m)['status'] == status and cat.prices_on(m, date.today())]


@pytest.mark.parametrize('status', ['current', 'legacy', 'preview'])
@pytest.mark.parametrize('asked', [None, 'current', 'legacy', 'preview'])
def test_a_named_lookup_finds_a_model_of_every_status(status, asked):
    """For every model of every status, by its label and by its id, with or without a status in the filter: found,
    with its status and its own checked date."""
    assert _status_of(status), status
    for model in _status_of(status):
        entry = catalog.entry(model)
        for name in (entry['label'], model):
            got = read({'words': name, **({'status': asked} if asked else {})})
            row = next((r for r in got.get('rows', []) if r.get('model') == model), None)
            assert row is not None, (name, asked)
            assert row['status'] == status and row['checked_on'] == entry['verified'], (name, row)
            assert got['rows'][0]['model'] == model, ('the exact name first', name, got['rows'][0])
            assert 'other_status' not in got, 'a named lookup leaves no status out'


def test_a_name_that_matches_more_than_one_model_gives_each_with_its_status():
    got = read({'words': 'GPT 6 Sol'})
    found = [(r['name'], r['status']) for r in got['rows']]
    assert found == [('GPT 6 Sol', 'legacy'), ('GPT 6.1 Sol', 'current'), ('GPT 6.2 Sol', 'current')], found
    assert 'GPT 5.6 Sol' not in {r['name'] for r in got['rows']}


def test_a_named_lookup_through_the_slip_reaches_the_model_with_its_status_and_date():
    table = figure_ids.table()
    out, got = looked({**SLIP, 'filter': {'words': 'GPT 6 Sol'}}, table=table)
    assert not got.is_error, out
    sol = out['rows'][0]
    assert sol['name'] == 'GPT 6 Sol' and sol['status'] == 'legacy'
    assert _ref_words(sol['checked_on']) == _day(catalog.entry('gpt-6-sol')['verified']) and sol['output_usd'].startswith('{{c')


def test_a_named_service_is_found_and_a_name_nothing_answers_is_none():
    eleven = read({'words': 'ElevenLabs'})['rows']
    assert eleven and {r['provider'] for r in eleven} == {'elevenlabs'}
    assert read({'words': 'Canva Pro'})['recorded'] is False


def test_the_words_say_to_name_the_item_and_give_every_match():
    words = look.description()
    assert 'filter words with its name: found whatever its status' in words
    assert 'more than one: give each with its status, never pick one' in words    # check 3 L2


def test_the_provider_list_of_the_slip_is_every_provider_with_a_row():
    allowed = look.items()['prices.outside']['filter']['provider']
    seen = {r['provider'] for s in ('current', 'legacy', 'preview') for r in read({'status': s})['rows']}
    seen |= {r['provider'] for r in read({'what': 'service'})['rows']}
    assert sorted(allowed) == sorted(seen)


@pytest.mark.parametrize('flt,field', [({'what': 'tool'}, 'filter.what'), ({'class': 'medium'}, 'filter.class'),
                                       ({'provider': 'canva'}, 'filter.provider'), ({'status': 'retired'}, 'filter.status'),
                                       ({'model': 'x'}, 'filter')])
def test_a_filter_outside_the_closed_lists_is_refused_before_anything_is_read(flt, field):
    got = look.run({**SLIP, 'filter': flt}, look.Context(client=Raising(), workspace_id=WS))
    assert got.is_error and json.loads(got.content)['refused'] == field


@pytest.mark.parametrize('slip', [{'item': 'prices.outside', 'op': 'one'}, {'item': 'prices.outside', 'op': 'total'},
                                  {'item': 'prices.outside', 'op': 'list', 'period': 'this_month'}])
def test_only_list_is_asked(slip):
    assert look.check(slip) is not None


def test_the_row_cap_is_the_registrys(monkeypatch):
    monkeypatch.setitem(look.items()['prices.outside'], 'limits', {'rows': 5, 'back_days': 0})
    got = read()
    assert len(got['rows']) == 5 and got['cut'] is True and got['count'] > 5


# ------------------------------------------------------------------ the figures reach the model as references

def test_every_price_reaches_the_model_only_as_a_reference():
    table = figure_ids.table()
    out, got = looked(table=table)
    plain = read()
    for row, raw in zip(out['rows'], plain['rows']):
        for k in MONEY_FIELDS:
            if k in raw:
                assert isinstance(row[k], str) and row[k].startswith('{{c'), (k, row)
                fig = table.get(row[k][2:].split(':')[0])
                assert fig.kind == 'money' and fig.currency == 'USD' and float(fig.value) == raw[k]
                assert fig.origin['item'] == 'prices.outside'
    body = re.sub(r'\{\{[^{}]*\}\}', '', got.content)
    assert not re.search(r'\$\s?\d', body), 'no amount outside a reference'
    assert got.record['figures'] == {'count': plain['count'], 'cut': False, 'rows': len(plain['rows'])}


def test_tiny_amounts_are_shown_as_they_are():
    from decimal import Decimal
    from services.agent import figures
    table = figure_ids.table()
    out, _ = looked({**SLIP, 'filter': {'what': 'ai_model', 'class': 'light'}}, table=table)
    cheapest = out['rows'][0]
    assert cheapest['example_usd'].endswith(':$0.00025}}'), cheapest
    under = figures.show_cost(Decimal('0.00004'))
    assert under != '$0.00' and '0.0000' not in under


def test_every_row_says_its_date_and_page():
    for r in read()['rows'] + read({'status': 'legacy'})['rows']:
        assert re.fullmatch(r'\d{4}-\d{2}-\d{2}', str(r['checked_on'])), r
        assert r['source'], r


# ------------------------------------------------------------------ failures: no partial table, never 0

def test_a_model_without_prices_is_skipped_and_counted_never_zero(monkeypatch):
    doc = json.loads(json.dumps(catalog.data()))
    doc['models']['claude-haiku-5-5'] = {k: v for k, v in doc['models']['claude-haiku-5-5'].items()
                                         if k not in ('prices', 'price_changes', 'long_context')}
    cat = catalog.Catalogue(doc, *(catalog._catalogue_file(n) for n in catalog.FILES))
    monkeypatch.setattr(catalog, 'default', lambda: cat)
    got = read()
    assert 'claude-haiku-5-5' not in {r.get('model') for r in got['rows']}
    assert got['unpriced'] == 1
    assert all(r.get('input_usd') != 0 for r in got['rows'] if r['what'] == 'ai_model')


@pytest.mark.parametrize('broken', [{}, {'providers': {}, 'tools': {}}, {'checked_on': '2026-10-25'}])
def test_an_unreadable_table_is_unavailable_never_a_part_of_it(monkeypatch, broken):
    monkeypatch.setattr(prices, 'table', lambda: broken)
    out, got = looked()
    assert out['recorded'] is False and out['why'] == 'unavailable' and 'rows' not in out


def test_a_broken_catalogue_entry_is_unavailable(monkeypatch):
    doc = json.loads(json.dumps(catalog.data()))
    doc['models']['claude-haiku-5-5']['prices'] = {'input': 0.1}
    cat = catalog.Catalogue(doc, *(catalog._catalogue_file(n) for n in catalog.FILES))
    monkeypatch.setattr(catalog, 'default', lambda: cat)
    out, _ = looked()
    assert out['recorded'] is False and out['why'] == 'unavailable'


def test_a_business_without_a_region_reads_on_utc_and_any_business_reads_the_same_table():
    from datetime import datetime, timezone
    assert reads._price_day(Raising(), WS) == datetime.now(timezone.utc).date()
    a, _ = looked(client=Raising())
    b, _ = looked(client=FakeClient())
    for got in (a, b):
        got.pop('as_of')
    assert a == b and WS not in json.dumps(a), 'the same table for every business, no business field in it'


def test_background_work_does_not_read_prices():
    got = look.run(SLIP, look.Context(client=FakeClient(), workspace_id=WS, reader='work'))
    assert json.loads(got.content) == {**json.loads(got.content), 'recorded': False, 'why': 'none'}


# ------------------------------------------------------------------ the registry: one honest item

@pytest.mark.needs_source('tools/guards/old-code.json')
def test_the_item_is_held_by_a_release_and_reads_no_table():
    item = look.items()['prices.outside']
    assert item['held'] == 'release' and item['tables'] == [] and item['writer']['live'] == []
    assert not guard.read_tables('prices_outside', guard.READS.read_text(encoding='utf-8'))
    reg = look.registry()
    assert not [p for p in guard.g2(reg) + guard.g4(reg) + guard.g5(reg) + guard.g18(reg) if 'prices.outside' in p]


def test_the_words_steer_a_general_price_to_prices_and_never_to_costs():
    words = look.description()
    assert '- prices.outside:' in words and '\nprices: ' in words
    assert ('A question about what an AI model, a service or a tool costs in general reads prices.outside, never '
            'costs.') in words
    assert 'Not what a model costs in general (that is prices).' in words
    assert 'Say the date (checked_on) with every price you give' in words


# ------------------------------------------------------------------ end to end on the fake model (plumbing only)


PRICE_Q = 'How much does one short request to a small AI model cost in US dollars?'


# ------------------------------------------------------------------ a name is a name, never an amount (widened scope 1)
# "GPT 6.1 Sol" was read as 6.1 Peruvian soles, so every sentence that named it was held (real AI run 2). The names are
# read by code from their homes (the catalogue, the price table), never a list of words.

def _ref(table, amount='2'):
    from services.agent import figures
    return figures.mark_money(table, 'c', amount, 'USD', {'source': 'test'})


def _shown(unit, table, question=''):
    """The unit as the person reads it after a lookup of business data that gave the table's figures only."""
    return figure_ids.after_read(unit, table, question=question).text


def test_every_name_of_the_catalogue_and_the_price_table_stands_beside_its_price():
    for name in sorted(reads.price_names()):
        table = figure_ids.table()
        assert _shown(f'{name} costs {_ref(table)} per million input tokens.', table) == (
            f'{name} costs $2.00 per million input tokens.')


@pytest.mark.parametrize('unit,shown', [
    ('GPT 6.1 Sol costs 2 dollars.', 'GPT 6.1 Sol costs [not in your records].'),
    ('GPT 6.1 Sol costs 2 USD more.', 'GPT 6.1 Sol costs [not in your records] more.'),
    ('GPT 6.1 Sol costs {ref} and 6 Sol more.', 'GPT 6.1 Sol costs $2.00 and [not in your records] more.'),
    ('GPT 6 Soles cost {ref}.', 'GPT [not in your records] cost $2.00.'),
])
def test_a_name_never_hides_an_amount_typed_beside_it(unit, shown):
    """The name is free as a whole token only: an amount beside it, or in a longer word, is read as ever."""
    table = figure_ids.table()
    assert _shown(unit.format(ref=_ref(table, '5' if 'costs 2' in unit else '2')), table) == shown


@pytest.mark.parametrize('unit', ['gpt 6.1 sol costs {ref}.', 'GPT 6.1 SOL costs {ref}.'])
def test_a_name_is_matched_in_any_case(unit):
    table = figure_ids.table()
    assert _shown(unit.format(ref=_ref(table)), table) == unit.format(ref='$2.00')


def test_the_names_are_read_from_the_catalogue_by_code(monkeypatch):
    from services.agent import figures
    monkeypatch.setattr(reads, 'price_names', lambda: frozenset({'Zed 9 Euro'}))
    figures._names.cache_clear()
    try:
        assert figures.names_in('Zed 9 Euro is listed.') and not figures.names_in('GPT 6.1 Sol is listed.')
    finally:
        figures._names.cache_clear()


def _known(name=None, sells=()):
    from datetime import datetime, timezone
    from services import business_context
    return business_context.BusinessContext(workspace_id=WS, at=datetime(2026, 12, 6, tzinfo=timezone.utc),
                                            name=name, sells=tuple(sells))


# ------------------------------------------------------------------ the general answer has its figure (widened scope 2)
# "It costs a fraction of a cent": the model said what a request costs in general in its own words, because no figure
# said it. Code gives the example's cost on the cheapest and the dearest model listed, so the answer has a reference.

def test_the_example_gives_its_cost_from_the_cheapest_to_the_dearest_model_listed():
    for flt in ({'what': 'ai_model', 'class': 'light'}, {'what': 'ai_model'}, None, {'provider': 'openai'}):
        got = read(flt)
        costs = [r['example_usd'] for r in got['rows'] if r['what'] == 'ai_model']
        assert got['example']['from_usd'] == min(costs) and got['example']['to_usd'] == max(costs), flt
    services = read({'what': 'service'})
    assert 'from_usd' not in services['example'] and 'to_usd' not in services['example']


def test_the_examples_range_reaches_the_model_as_references():
    table = figure_ids.table()
    out, _ = looked({**SLIP, 'filter': {'what': 'ai_model', 'class': 'light'}}, table=table)
    assert out['example']['from_usd'].endswith(':$0.00025}}') and out['example']['to_usd'].endswith(':$0.005}}')
    assert _ref_words(out['example']['input_tokens']) == '1000'


def test_the_words_give_the_range_and_the_currency_of_a_worked_size():
    words = look.description()
    assert 'from_usd' in words and 'to_usd' in words
    assert "calculate example_usd times it, with the price's currency" in words


# ------------------------------------------------------------------ a worked size is money (widened scope 3)
# "About 0.5 in total" and "About {{k}} USD" (real AI runs 2 and 4): the model called calculate over a price without
# naming the currency, so the result was a plain number and the model added the currency itself (held) or left it
# out. The rule: a result worked from one currency's money figures by plain numbers is money in that currency.


# ------------------------------------------------------------------ an item's arguments are its own (fix 2, M2)
# Check 2: the conversation's argument check refused filter words with a digit (a shape shared by every lookup), so
# every named model ("GPT 6 Sol", "Claude Sonnet 4.6") was refused on the real path. The rule: a filter value is
# checked by the form its own item declares (stores.json filter), and every lookup item has slips run end to end
# through the real argument check (tests/data/look_item_slips.json).

def _slips():
    from pathlib import Path
    return json.loads((Path(__file__).parent / 'data' / 'look_item_slips.json').read_text(encoding='utf-8'))['slips']


def _accepted(slip):
    import asyncio
    from services.ai import arguments
    from services.ai.sealed import ModelText
    sealed = {k: ({kk: ModelText(vv) for kk, vv in v.items()} if isinstance(v, dict)
                  else ModelText(v) if isinstance(v, str) else v) for k, v in slip.items()}
    got = asyncio.run(arguments.accept('look', sealed, question='a question'))
    return json.loads(json.dumps(got, default=str)) if got is not None else None


def test_every_lookup_item_has_a_slip_through_the_real_argument_check():
    slips = _slips()
    assert set(slips) == set(look.askable()), 'every lookup item has its slips, and only lookup items'
    for item, theirs in slips.items():
        declared = set((look.askable()[item].get('filter') or {}))
        assert declared <= {k for s in theirs for k in s.get('filter', {})}, (item, 'every declared filter key')
        for slip in theirs:
            assert look.check(slip) is None, slip
            got = _accepted(slip)
            assert got == slip, (slip, got)


@pytest.mark.parametrize('name', ['GPT 6 Sol', 'Claude Sonnet 4.6', 'Gemini 4 Argon', 'gpt-6.1-sol', 'GPT 6.1 Sol'])
def test_a_model_named_with_its_digits_passes_the_argument_check(name):
    slip = {**SLIP, 'filter': {'words': name}}
    got = _accepted(slip)
    assert got == slip


@pytest.mark.parametrize('item,words,ok', [('results.results', 'tender 2026', False),
                                           ('results.results', 'tender report', True),
                                           ('prices.outside', 'GPT 6 Sol; drop', False),
                                           ('prices.outside', 'a b c d e f g', False)])
def test_each_item_keeps_its_own_form_for_words(item, words, ok):
    """The search words of results and chats keep their own form (no digits); a price name has its own."""
    slip = {'item': item, 'op': 'list', 'filter': {'words': words}}
    got = _accepted(slip)
    assert (got == slip) is ok and (look.check(slip) is None) is ok


def test_a_name_nothing_answers_lists_the_tables_names():
    out, _ = looked({**SLIP, 'filter': {'words': 'GPT 6 Sole'}})
    assert out['recorded'] is False and 'GPT 6 Sol' in out['names'] and 'Claude Sonnet 4.6' in out['names']
    assert not any(isinstance(n, (int, float)) for n in out['names'])
    words = look.description()
    assert "none: names lists the table's names, look again with the one meant" in words


@pytest.mark.parametrize('words', ['-', ' - ', '_', ':'])
def test_a_lone_separator_is_no_name(words):
    """Check 2 L1: a name of no word finds nothing (never every row)."""
    got = read({'words': words})
    assert got.get('rows') is None or got['count'] == read()['count'], 'a lone separator is no name: the plain list'


def test_a_provider_and_a_label_together_name_the_model():
    got = read({'words': 'OpenAI GPT 6 Sol'})
    assert [r['name'] for r in got['rows']][:2] == ['GPT 6 Sol', 'GPT 6.1 Sol'], got['rows'][:2]


# ------------------------------------------------------------------ a price name meets the money reader (check 3 L1)

@pytest.mark.parametrize('words', ['5 dollars', 'five dollars', '10 eur', 'GPT 6.1 Sol 5 dollars'])
def test_price_filter_words_that_hold_money_are_refused(words):
    """A price name's form proves nothing is a catalogue name (no proof), so the money reader reads it."""
    slip = {**SLIP, 'filter': {'words': words}}
    got = _accepted(slip)
    assert got is None, got


def test_every_name_of_the_price_table_in_the_name_form_passes_the_argument_check():
    """The catalogue's and the price table's own names pass the money reader, because it reads them as names."""
    from services.ai import arguments
    names = sorted(n for n in reads.price_names() if arguments._table_name(n) is not None)
    assert 'GPT 6.1 Sol' in names and 'Claude Sonnet 4.6' in names and len(names) > 60
    for name in names:
        slip = {**SLIP, 'filter': {'words': name}}
        got = _accepted(slip)
        assert got == slip, name
    assert arguments._table_name('GPT 6.1 Sol').proof == 'catalog'
    assert arguments._table_name('GPT 6.1 Sol 5 dollars').proof is None


def test_a_listed_filter_value_is_taken_only_as_listed():
    """Plant Q5: a filter key whose item lists its values takes only those values, exactly as listed; the same value
    in another case is refused by the slip check and the argument check alike (the read compares the value as
    written, so a value in another case would pass and find nothing)."""
    tried = 0
    for item, spec in look.askable().items():
        for key, allowed in (spec.get('filter') or {}).items():
            if not isinstance(allowed, list):
                continue
            for value in allowed:
                other = value.upper() if value.upper() != value else value.lower()
                if other == value or other in allowed:
                    continue
                slip = {'item': item, 'op': 'list', 'filter': {key: other}}
                assert look.check(slip) is not None, slip
                assert _accepted(slip) is None, slip
                tried += 1
    assert tried > 10, tried


# ------------------------------------------------------------------ a price name in the forms people write it (check 4 M1)
# "GPT-6.1 Sol" (how GPT names are usually written) and "GPT6.1 Sol" were refused as 6.1 soles. The rule: price filter
# words that are a name of the price tables once case, hyphens and spaces are folded (reads.name_form) are proven
# names; anything else still meets the money reader.

def _written_forms(name: str) -> set[str]:
    """A name as people write it: as listed, in lower case, every space a hyphen, and each one space a hyphen or
    nothing ("GPT-6.1 Sol", "GPT6.1 Sol", "gpt-6.1-sol")."""
    words = name.split(' ')
    forms = {name, name.lower(), '-'.join(words), '-'.join(words).lower()}
    for i in range(1, len(words)):
        for joiner in ('-', ''):
            forms.add(' '.join(words[:i - 1] + [words[i - 1] + joiner + words[i]] + words[i + 1:]))
    return forms


@pytest.mark.parametrize('words', ['GPT-6.1 Sol', 'GPT 6.1 Sol', 'GPT6.1 Sol', 'gpt-6.1-sol', 'GPT-6 Sol', 'GPT6 Sol',
                                   'GPT-5.6 Sol', 'gpt6 sol'])
def test_a_sol_model_in_the_forms_people_write_it_passes_and_finds_its_row(words):
    slip = {**SLIP, 'filter': {'words': words}}
    assert _accepted(slip) == slip
    first = read({'words': words})['rows'][0]
    assert reads.name_form(first['name']) == reads.name_form(words), first['name']


def test_every_price_name_in_every_written_form_passes_and_finds_its_row():
    from services.ai import arguments
    tried = 0
    for name in sorted(reads.price_names()):
        if arguments._table_name(name) is None:
            continue                    # an internal id with ":" or "/" (check 4 L2): not a name people write
        for form in sorted(_written_forms(name)):
            if arguments._table_name(form) is None:
                continue
            slip = {**SLIP, 'filter': {'words': form}}
            assert arguments._table_name(form).proof == 'catalog', form
            assert _accepted(slip) == slip, form
            rows = read({'words': form}).get('rows') or []
            assert rows and any(reads.name_form(n) == reads.name_form(form) for n in reads._row_names(rows[0])), form
            tried += 1
    assert tried > 200, tried


@pytest.mark.parametrize('words', ['GPT-6.1 Sol 5 dollars', '5 Sol', 'GPT-6.1 Sol model', 'six sol', '10 eur'])
def test_any_other_price_words_still_meet_the_money_reader(words):
    from services.ai import arguments
    assert arguments._table_name(words) is None or arguments._table_name(words).proof is None
    slip = {**SLIP, 'filter': {'words': words}}
    assert _accepted(slip) is None, words


@pytest.mark.parametrize('words,proven', [('GPT 61 Sol', False), ('GPT 6 1 Sol', False), ('6.1 Sol', False),
                                          ('6 Sol', False), ('GPT 6.1', False), ('GPT-6.1 Sol', True),
                                          ('eleven v3', True), ('Eleven-V3', True)])
def test_only_a_whole_price_name_in_a_written_form_is_proven(words, proven):
    """Check 5 L2 (plants C2, C3, C11): the folded form joins words (case, spaces, hyphens, underscores), never a dot
    or a digit, and only a whole name is proven; anything else meets the money reader."""
    assert reads.is_price_name(words) is proven, words
