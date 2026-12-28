"""Shared source parser checks."""
from __future__ import annotations

import re
from datetime import datetime, timezone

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
    language file's (truth/data/en.json). values.py names no zone, currency or unit word of its own."""
    import ast
    from pathlib import Path
    from services.agent.evidence import ladder, lexicon, sentences, zones
    keys = set(values.words('en')) | {'noon_re', 'midnight_re', 'percent_re'}         # the data file's own keys
    for module in (values, ladder, lexicon, sentences, zones):          # fix round 2: every module of the check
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
    # fix round 3: a phone number is a value of its own kind, compared as its digits; never a quantity
    assert [(v.kind, v.token) for v in found] == [('phone', '97235551234')]


def test_a_compound_duration_is_read_as_one_value():
    value, = values.values_in('The trip took 2 hours 45 minutes.', 'en', BIZ, NOW)
    assert value.kind == 'quantity' and value.text == '2 hours 45 minutes'
