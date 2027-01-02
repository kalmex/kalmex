"""What the reader of dates, times, amounts, numbers and identifiers finds in a text (services/agent/evidence/values.py): the scan of a
forget finds a forgotten figure by it, however it is written (services/stated_facts/forget_scan.py)."""
from __future__ import annotations

import re
from datetime import datetime, timezone

import pytest

from services.agent.evidence import values

NOW = datetime(2026, 11, 14, 8, 0, tzinfo=timezone.utc)          # Saturday 14 Nov 2026
BIZ = 'Asia/Jerusalem'                                            # the business clock of the test business (IL preset)


def test_the_lakers_reply_of_13_nov_reads_every_value():
    reply = ('The next Lakers game is on Sunday, 15 November, at 9:00 PM UTC, which is 23:00 on your clock '
             '(source: https://www.nba.com/lakers/schedule).')
    kinds = [(v.kind, v.text) for v in values.values_in(reply, 'en', BIZ, NOW)]
    assert kinds == [('date', 'Sunday, 15 November'), ('time', '9:00 PM'), ('time', '23:00')]


def test_names_of_currencies_and_zones_come_from_data_not_code():
    """The currency names are the defaults table's (services/locale_defaults.py); the zone and unit words are the
    language file's (evidence/data/en.json). values.py names no zone, currency or unit word of its own."""
    import ast
    from pathlib import Path
    from services.agent.evidence import lexicon, sentences, zones
    keys = set(values.words('en')) | {'noon_re', 'midnight_re', 'percent_re'}         # the data file's own keys
    for module in (values, lexicon, sentences, zones):
        tree = ast.parse(Path(module.__file__).read_text(encoding='utf-8'))
        docs = {id(n.body[0].value) for n in ast.walk(tree)
                if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.body
                and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
        strings = ' | '.join(n.value for n in ast.walk(tree) if isinstance(n, ast.Constant)
                             and isinstance(n.value, str) and id(n) not in docs and n.value not in keys
                             and not re.fullmatch(r'[a-z0-9_]+', n.value)).lower()   # codes and keys: no words
        for word in ('america/', 'europe/', 'asia/', 'dollar', 'euro', 'usd', 'kilometer', 'mile', 'november',
                     'sunday', 'p.m', 'noon', 'thousand', 'million', 'percent', 'about', 'tomorrow', 'paris', 'street',
                     'version', 'season', 'approx', 'your time', 'reais', 'nearly', 'morning'):
            assert not re.search(r'(?<![a-z])' + re.escape(word) + r'(?![a-z])', strings), (module.__name__, word)
    data = values.words('en')
    assert data['zones']['ET'] == 'America/New_York' and 'kilometers' in data['units']['km']


def test_the_business_zones_own_abbreviations_come_from_the_zone_data():
    v = values.values_in('8:00 IST', 'en', BIZ, NOW)[0]
    assert v.kind == 'time' and BIZ in (v.zones or (v.zone,))


def test_iso_forms_with_seconds_and_offsets_are_read():
    (d, t) = values.values_in('2026-11-15T21:00:00Z', 'en', BIZ, NOW)
    assert (d.kind, d.year, d.month, d.day) == ('date', 2026, 11, 15)
    assert (t.kind, t.hour, t.minute, t.zone) == ('time', 21, 0, 'UTC')
    (_, t2) = values.values_in('2026-11-15T23:00:00+02:00', 'en', BIZ, NOW)
    assert t2.zone == 'UTC+02:00'


def test_links_emails_phones_and_list_numbers_are_no_figures():
    found = values.values_in('1. See https://example.com/2024/report-17 or mail a7@example.com, call +972 3 555 1234.',
                             'en', BIZ, NOW)
    # A phone number is a value of its own kind, compared as its digits; never a quantity
    assert [(v.kind, v.token) for v in found] == [('phone', '97235551234')]


def test_a_compound_duration_is_read_as_one_value():
    value, = values.values_in('The trip took 2 hours 45 minutes.', 'en', BIZ, NOW)
    assert value.kind == 'quantity' and value.text == '2 hours 45 minutes'


def test_a_time_before_a_colon_is_one_time_never_two_numbers():
    line = '9 Dec, 12:37: Kalmex'
    assert [(v.kind, line[v.at:v.end]) for v in values.values_in(line, 'en', BIZ, NOW)] == [('date', '9 Dec'), ('time', '12:37')]
    # a colon with a digit after it is still part of a longer clock reading, never a second time
    assert [v.kind for v in values.values_in('at 12:37:45 sharp', 'en', BIZ, NOW)] == ['time']


def test_space_grouping_preserves_counts_currency_and_separate_numbers():
    def numeric(text):
        return [(v.kind, v.amount) for v in values.values_in(text) if v.kind in {'number', 'money'}]

    assert numeric('Annual visitors: 35 000.') == [('number', 35000)]
    assert numeric('Annual visitors: 35 001.') == [('number', 35001)]
    assert numeric('The annual budget is USD 35 000.') == [('money', 35000)]
    assert numeric('Attendance: 1 234 567.') == [('number', 1234567)]
    assert numeric('Group sizes: 3 25.') == [('number', 3), ('number', 25)]
    assert numeric('Group sizes: 3  125.') == [('number', 3), ('number', 125)]
    assert numeric('Attendance: 35 and 000.') == [('number', 35), ('number', 0)]


def test_numbers_past_the_limits_are_no_value_and_equal_nothing():
    for amount, read in (('123,456', 1), ('123456789012345678901234567890', 0), ('1,234,567,890,123,456,789,012,345,678', 0)):
        found = [v for v in values.values_in(f'It costs ${amount} for 40 lines.', 'en', BIZ, NOW) if v.kind == 'money']
        assert len(found) == read, amount
    v = values.values_in('It costs $1.', 'en', BIZ, NOW)[0]
    assert not values._same_amount(v, values.Decimal('Infinity'))
    assert values._round(values.Decimal('1' * 24), values.Decimal('1e-24')) == values.Decimal('1' * 24)


@pytest.mark.parametrize('reply', ['Take the 2nd option.', 'The office is on the 3rd floor.',
                                   'She finished in 1st place.', 'This is the 4th time on the 2nd floor.'])
def test_an_ordinal_that_is_no_date_stays_an_ordinal(reply):
    assert not any(v.kind == 'date' for v in values.values_in(reply, 'en', BIZ, NOW))


def test_a_digit_is_classified_before_it_is_compared():
    kinds = [v.kind for v in values.values_in(
        'Order #48213, version 2.4.1, 221 Baker Street, ranked 3rd, the 2025-26 season, open 24/7, a 3/4 share, '
        'in 2026, about 1,500 people.', 'en', BIZ, NOW)]
    assert kinds == ['id', 'version', 'address', 'ordinal', 'season', 'ratio', 'year', 'number'], kinds


def test_zone_words_come_from_data_and_the_zone_database():
    from services.agent.evidence import zones
    assert zones.places('en')['Paris'] == ('Europe/Paris',)
    assert 'Europe/London' in zones.places('en')['UK']
    assert len(zones.places('en')['United States']) > 1                     # several zones: resolved or all tried
    assert set(zones.resolve(zones.abbreviations()['IST'], tz='Asia/Kolkata')) == {'Asia/Kolkata'}
    assert zones.resolve(zones.abbreviations()['CST'], tz='Asia/Shanghai') == ('Asia/Shanghai',)
    assert 'Christmas' not in zones.places('en')                             # a common word is no place


# ------------------------------------------------------------------ the number of a list item or a heading is no value

@pytest.mark.parametrize('line', ['1. Send the reminder.', '2) Send the reminder.', '## 3. Plan', '1. Post the reel on Instagram.', '1: the open invoices'])
def test_the_counter_at_the_start_of_a_line_is_no_value(line):
    assert values.values_in(line, 'en', BIZ, NOW) == [] or not any(v.at < 4 for v in values.values_in(line, 'en', BIZ, NOW))


def test_a_list_marker_needs_its_neighbour_line():
    label = values._grammar('en')['label_re']
    assert values._counters('Zorblat 3: send INV-1044.', label) == []
    assert values._counters('Zorblat 2: send INV-1043.\nZorblat 3: send INV-1044.', label) == [(8, 9), (34, 35)]
    assert values._counters('Overdue 2: INV-1043.\nZorblat 3: send INV-1044.', label) == []


def test_a_number_in_the_middle_of_a_line_is_read():
    text = '1: the step 2 invoices'
    read = values.values_in(text, 'en', BIZ, NOW)
    assert read and all(v.at > text.index(':') for v in read) and any('2' in v.text for v in read)
