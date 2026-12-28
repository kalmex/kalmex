"""The one formatting helper (services/locale_format.py, feature 1.3): times and money in the ACTIVE
workspace's settings, never in a hard-coded zone or currency.

A New York / US dollar business and a Jerusalem / shekel business (the existing one, which counts in
dollars) must each get their own clock and money, and a schedule must stay on its wall-clock time on
both sides of a clock change (the US changes on 1 Nov 2026 and 14 Mar 2027).
"""
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

from pathlib import Path

import pytest

from services import locale_format as lf
from services import workspace_settings
from services.workspace_settings import Settings
from tests.workspace_helpers import use_workspace

UTC = timezone.utc
NY = Settings(workspace_id='ny', timezone='America/New_York', currency='USD', language='en')
JLM = Settings(workspace_id='jlm', timezone='Asia/Jerusalem', currency='ILS', report_currency='USD',
               language='he')
JLM_EN = replace(JLM, language='en')


@pytest.fixture
def workspace(monkeypatch):
    """Act as a workspace with these settings for this test only."""
    def use(**values):
        use_workspace(monkeypatch, 'ws-test')
        monkeypatch.setitem(workspace_settings._pinned, 'ws-test',
                            replace(workspace_settings.DEFAULT, workspace_id='ws-test', saved=True, **values))
    return use


def utc(*parts):
    return datetime(*parts, tzinfo=UTC)


# ------------------------------------------------------------------ one instant, two businesses

def test_same_instant_in_new_york_and_jerusalem():
    instant = utc(2026, 10, 24, 12, 0)
    assert lf.fmt_time(instant, NY) == '08:00'
    assert lf.fmt_time(instant, JLM) == '15:00'
    assert lf.utc_offset(instant, NY) == 'UTC-04:00'
    assert lf.utc_offset(instant, JLM) == 'UTC+03:00'
    assert lf.iso_local(instant, NY) == '2026-10-24T08:00:00-04:00'
    assert lf.iso_local(instant, JLM) == '2026-10-24T15:00:00+03:00'
    assert lf.fmt_datetime(instant, NY) == '24 Oct 2026, 08:00'
    assert lf.fmt_datetime(instant, NY, with_zone=True) == '24 Oct 2026, 08:00'
    assert lf.fmt_datetime(instant, JLM_EN, with_zone=True) == '24 Oct 2026, 15:00'
    # late evening in New York is already tomorrow in Jerusalem
    late = utc(2026, 10, 24, 23, 30)
    assert lf.local_day(late, NY) == date(2026, 10, 24)
    assert lf.local_day(late, JLM) == date(2026, 10, 25)
    # both read the same instant back
    assert lf.to_local(instant, NY) == lf.to_local(instant, JLM) == instant


def test_naive_values_are_utc_and_strings_parse():
    assert lf.parse('2026-10-24T12:00:00Z') == utc(2026, 10, 24, 12)
    assert lf.parse('2026-10-24T12:00:00') == utc(2026, 10, 24, 12)
    assert lf.parse(date(2026, 10, 24)) == utc(2026, 10, 24)
    assert lf.parse('') is None and lf.parse('not a date') is None


def test_outside_any_workspace_the_defaults_table_applies():
    assert lf.zone_name() == 'UTC' and lf.zone_label() == 'UTC'
    assert lf.currency() == 'USD' and lf.report_currency() == 'USD'


def test_the_active_workspace_answers(workspace):
    workspace(timezone='America/New_York', currency='USD')
    assert lf.zone_name() == 'America/New_York' and lf.zone_label() == 'New York time'
    assert lf.now().utcoffset() in (timedelta(hours=-4), timedelta(hours=-5))
    assert lf.fmt_money(12.5) == '$12.50'
    workspace(timezone='Asia/Jerusalem', currency='ILS', report_currency='USD')
    assert lf.zone_label(language='en') == 'Jerusalem time'
    assert lf.currency() == 'ILS' and lf.report_currency() == 'USD'
    assert lf.fmt_money(350, compact=True) == '₪350' and lf.fmt_report_money(94.5) == '$94.50'


def test_workspace_zone_tzinfo_follows_the_active_workspace(workspace):
    instant = utc(2026, 11, 2, 14, 0)
    workspace(timezone='America/New_York')
    assert instant.astimezone(lf.WORKSPACE_ZONE).hour == 9
    workspace(timezone='Asia/Jerusalem')
    assert instant.astimezone(lf.WORKSPACE_ZONE).hour == 16


# ------------------------------------------------------------------ clock changes

def test_at_local_across_the_autumn_change():
    assert lf.at_local(date(2026, 10, 31), '09:00', NY) == utc(2026, 10, 31, 13, 0)   # EDT
    assert lf.at_local(date(2026, 11, 1), '09:00', NY) == utc(2026, 11, 1, 14, 0)     # EST from 02:00
    assert lf.at_local('2026-11-02', '09:00', NY) == utc(2026, 11, 2, 14, 0)
    # 01:30 happens twice on 1 Nov: the first one (still EDT)
    assert lf.at_local(date(2026, 11, 1), '01:30', NY) == utc(2026, 11, 1, 5, 30)
    # Jerusalem changes a week earlier (25 Oct 2026)
    assert lf.at_local(date(2026, 10, 24), '09:00', JLM) == utc(2026, 10, 24, 6, 0)
    assert lf.at_local(date(2026, 10, 26), '09:00', JLM) == utc(2026, 10, 26, 7, 0)


def test_at_local_across_the_spring_change():
    assert lf.at_local(date(2027, 3, 13), '09:00', NY) == utc(2027, 3, 13, 14, 0)     # EST
    assert lf.at_local(date(2027, 3, 14), '09:00', NY) == utc(2027, 3, 14, 13, 0)     # EDT
    # 02:30 does not exist on 14 Mar 2027: it moves forward by the gap, to 03:30 EDT
    gap = lf.at_local(date(2027, 3, 14), '02:30', NY)
    assert gap == utc(2027, 3, 14, 7, 30)
    assert lf.fmt_time(gap, NY) == '03:30'
    assert lf.at_local(date(2027, 3, 14), '01:59', NY) == utc(2027, 3, 14, 6, 59)


def test_wall_clock_round_trip():
    for instant in (utc(2026, 10, 30, 13, 0), utc(2026, 11, 2, 14, 0), utc(2027, 3, 14, 7, 30),
                    utc(2026, 7, 1, 23, 59, 30)):
        for settings in (NY, JLM):
            digits = lf.wall_clock(instant, settings)
            assert digits.tzinfo is None
            assert lf.from_wall_clock(digits, settings) == instant
    assert lf.wall_clock(utc(2026, 8, 24, 9, 0), JLM) == datetime(2026, 8, 24, 12, 0)
    assert lf.wall_clock(utc(2026, 11, 2, 14, 0), NY) == datetime(2026, 11, 2, 9, 0)
    assert lf.from_wall_clock(datetime(2026, 11, 2, 9, 0), NY) == utc(2026, 11, 2, 14, 0)
    # the repeated autumn hour reads as its first occurrence
    assert lf.from_wall_clock(datetime(2026, 11, 1, 1, 30), NY) == utc(2026, 11, 1, 5, 30)
    # an aware value is already an instant
    assert lf.from_wall_clock(utc(2026, 11, 2, 14, 0), NY) == utc(2026, 11, 2, 14, 0)


# ------------------------------------------------------------------ money

@pytest.mark.parametrize('code,en,he', [
    ('USD', '$1,234.50', '1,234.50 $'),
    ('ILS', '₪1,234.50', '1,234.50 ₪'),
    ('EUR', '€1,234.50', '1,234.50 €'),
    ('CHF', 'CHF 1,234.50', '1,234.50 CHF'),
])
def test_fmt_money_in_english_and_hebrew(code, en, he):
    assert lf.fmt_money(1234.5, code, NY, language='en') == en
    assert lf.fmt_money(1234.5, code, NY, language='he') == he


def test_fmt_money_yen_has_no_decimals_and_signs():
    assert lf.fmt_money(1234, 'JPY', NY, language='en') == '¥1,234'
    assert lf.fmt_money(1234, 'JPY', NY, language='he') == '1,234 ¥'
    assert lf.decimals('JPY') == 0 and lf.decimals('USD') == 2
    assert lf.fmt_money(-5, 'USD', NY) == '-$5.00'
    assert lf.fmt_money(350, 'ILS', NY, compact=True) == '₪350'
    assert lf.fmt_money(350.25, 'ILS', NY, compact=True) == '₪350.25'
    assert lf.fmt_money(None, 'USD', NY) == ''


def test_one_rounding_rule_with_the_web_app_halves_away_from_zero():
    """The server and the web app round shown amounts the same way (S08 verification, test 1: JPY
    1,234.5 was 1,234 here and 1,235 in the web app); both read the cases from one file."""
    import json
    cases = json.loads((Path(__file__).resolve().parents[2] / 'frontend' / 'src' / 'lib' / 'roundingCases.json')
                       .read_text(encoding='utf-8'))['cases']
    assert len(cases) >= 10
    for code, amount, shown in cases:
        assert lf.fmt_money(amount, code, NY, language='en') == shown, (code, amount)
    assert str(lf.round_money(2.5, 0)) == '3' and str(lf.round_money(-0.5, 0)) == '-1'


def test_money_defaults_to_the_workspace_currency():
    assert lf.fmt_money(20, settings=NY) == '$20.00'
    assert lf.fmt_money(20, settings=JLM) == '20.00 ₪'                    # a Hebrew workspace
    assert lf.fmt_money(20, settings=JLM_EN) == '₪20.00'
    assert lf.sign(settings=NY) == '$' and lf.sign(settings=JLM) == '₪'
    assert lf.currency(JLM) == 'ILS' and lf.report_currency(JLM) == 'USD'
    assert lf.report_currency(NY) == 'USD'
    assert lf.fmt_report_money(94.5, JLM_EN) == '$94.50'
    assert lf.money_word(1, 'USD', NY) == 'dollar' and lf.money_word(2, 'USD', NY) == 'dollars'
    assert lf.money_word(2, 'ILS', JLM) == 'שקלים'
    assert lf.money_word(3, 'XYZ', NY) == 'XYZ'


@pytest.mark.parametrize('text,code', [
    ('$', 'USD'), ('₪', 'ILS'), ('€', 'EUR'), ('£', 'GBP'), ('¥', 'JPY'),
    ('usd', 'USD'), ('US$', 'USD'), ('dollars', 'USD'), ('NIS', 'ILS'), ('nis', 'ILS'),
    ('shekels', 'ILS'), ('ILS', 'ILS'), ('ש"ח', 'ILS'), ('שקלים', 'ILS'), ('euros', 'EUR'),
    ('yen', 'JPY'), ('  gbp ', 'GBP'),
])
def test_known_code_reads_signs_and_aliases(text, code):
    assert lf.known_code(text) == code


def test_known_code_unknown_and_pattern_lists():
    assert lf.known_code('') is None and lf.known_code('tennis') is None and lf.known_code('XYZ') is None
    signs = lf.currency_signs()
    assert all(s in signs for s in '$₪€£¥')
    words = lf.currency_words()
    assert {'USD', 'ILS', 'NIS', 'shekels', 'dollars'} <= set(words)
    assert len(words[0]) >= len(words[-1])       # longest first, for patterns


# ------------------------------------------------------------------ the model's "now" line

def test_model_stamp_names_no_zone_and_no_country():
    """Owner, 9 Dec: Kalmex never names a time zone. The model is given the local time only, so it has none to repeat."""
    ny = lf.model_stamp(NY)
    jlm = lf.model_stamp(JLM)                    # English month names even in a Hebrew workspace
    for line in (ny, jlm):
        for word in ('New York', 'America/', 'Jerusalem', 'Asia/', 'UTC', 'GMT', 'local time', '+0', '-0'):
            assert word not in line, (word, line)
    assert any(m in jlm for m in ('January', 'February', 'March', 'April', 'May', 'June', 'July',
                                  'August', 'September', 'October', 'November', 'December'))
    assert 'Israel' not in jlm and 'Israel' not in ny
    assert lf.zone_label(Settings()) == 'UTC'


# ------------------------------------------------------------------ schedules

DAILY_9 = {'trigger': {'type': 'cadence', 'schedule': {'freq': 'daily', 'time': '09:00'}},
           'cadence': 'daily (09:00)'}
