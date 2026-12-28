"""Retained prompt, tool catalog and reply-check wording."""
from __future__ import annotations
import pytest
from services import web_search
from services.agent import checks


HOURS = [{'query': 'q', 'checked_at': '2026-11-09T20:32:24+00:00',
          'results': [{'url': 'https://he.wikipedia.org/wiki/%D7%A9%D7%95%D7%A7_%D7%94%D7%9B%D7%A8%D7%9E%D7%9C',
                       'title': 'Carmel', 'snippet': 'The market is open Sunday to Thursday from 8am to 4pm.'}]}]


LINK = 'https://he.wikipedia.org/wiki/שוק_הכרמל'


def problems(answer, results=HOURS, question='מה שעות הפתיחה?'):
    return web_search.answer_problems(answer, results, question)


def test_a_hebrew_reply_on_a_24_hour_clock_restates_a_source_on_am_and_pm():
    assert problems(f'השוק פתוח בימים א-ה בין 8:00 ל-16:00 ([מקור]({LINK})).') == []


def test_a_reply_may_write_a_returned_encoded_link_in_plain_letters():
    assert problems(f'השוק פתוח מ-8:00 ({LINK}).') == []
    assert checks.contacts(f'See {LINK}', [HOURS[0]['results'][0]['url']]) == []


def test_a_date_the_source_gives_with_its_year_may_be_written_without_it():
    results = [{'query': 'q', 'checked_at': '2026-11-09T10:00:00+00:00',
                'results': [{'url': 'https://a.example/x', 'title': 'x',
                             'snippet': 'On 28 August 2026 wheat settled 3.1% higher.'}]}]
    assert problems('On 28 August wheat settled 3.1% higher (https://a.example/x).', results) == []
    assert problems('ב-28 באוגוסט החיטה עלתה 3.1% (https://a.example/x).', results) == []


def test_planted_a_time_the_source_never_gave_is_still_caught():
    assert problems(f'השוק פתוח עד 17:00 ({LINK}).') == ['unsupported search figure: 17:00']
    assert problems(f'השוק פתוח עד 5pm ({LINK}).') == ['unsupported search figure: 17:00']


def test_planted_a_hebrew_prefix_does_not_hide_a_time_or_a_figure():
    assert problems(f'נפתח ב17:30 ({LINK}).') == ['unsupported search figure: 17:30']
    assert 'unsupported search figure: 40' in problems(f'יש ב40 דוכנים ({LINK}).')


def test_planted_another_link_and_a_date_the_source_never_gave_are_still_caught():
    assert problems('Open from 8am (https://he.wikipedia.org/wiki/other).')[0].startswith('unsupported search link')
    assert problems(f'On 3 March it opened at 8am ({LINK}).') == ['unsupported search figure: 3']


DAY_HOURS = [{'query': 'q', 'checked_at': '2026-11-09T20:32:24+00:00',
              'results': [{'url': 'https://a.example/market', 'title': 'x', 'snippet': 'Open 9:00 to 17:00 every day.'}]}]


def test_planted_a_24_hour_source_never_supports_the_afternoon_reading_of_its_morning_hour():
    assert problems('Opens at 21:00 (https://a.example/market).', DAY_HOURS) == ['unsupported search figure: 21:00']
    assert problems('Opens at 9:00 and closes at 17:00 (https://a.example/market).', DAY_HOURS) == []


@pytest.mark.parametrize('cited', [
    'http://he.wikipedia.org/wiki/%D7%A9%D7%95%D7%A7_%D7%94%D7%9B%D7%A8%D7%9E%D7%9C',      # another scheme
    'https://he.wikipedia.org:8443/wiki/%D7%A9%D7%95%D7%A7_%D7%94%D7%9B%D7%A8%D7%9E%D7%9C',  # another port
    'https://he.wikipedia.org/WIKI/%D7%A9%D7%95%D7%A7_%D7%94%D7%9B%D7%A8%D7%9E%D7%9C',      # another path case
    'https://he.wikipedia.org/wiki/%D7%A9%D7%95%D7%A7_%D7%94%D7%9B%D7%A8%D7%9E%D7%9C#x',    # a fragment
    'https://he.wikipedia.org/wiki%2F%D7%A9%D7%95%D7%A7_%D7%94%D7%9B%D7%A8%D7%9E%D7%9C',    # an escaped slash
])
def test_planted_a_link_that_leads_elsewhere_is_not_the_returned_link(cited):
    assert problems(f'Open from 8am ({cited}).')[0].startswith('unsupported search link')


def test_planted_a_query_in_another_case_is_another_link():
    results = [{'query': 'q', 'checked_at': '', 'results': [{'url': 'https://a.example/p?id=Ab', 'title': 'x',
                                                             'snippet': 'Open from 8am.'}]}]
    assert problems('Open from 8am (https://a.example/p?id=AB).', results)[0].startswith('unsupported search link')
    assert problems('Open from 8am (https://www.a.example/p?id=Ab).', results) == []


def _no_row(at):
    """A business with no Region row at the instant `at` (S18 - BUSINESS-READ-S1-FIX: the old context block reads the
    step's one business snapshot)."""
    from services import business_context, workspace_settings
    return business_context.build('ws', workspace_settings.DEFAULT, saved=False, raw={}, name=None, at=at)
