"""The AI's slip of the year: "add a task: call Dana tomorrow at 10" came as 2020-12-27 on 26 Dec 2026 (Gemini 3.8 Flash)."""
import asyncio
from datetime import datetime
from types import SimpleNamespace

import pytest

from services.mind import tools

NOW = datetime(2026, 12, 26, 17, 40)


def ctx(question='add a task: call Dana tomorrow at 10', earlier=()):
    return SimpleNamespace(now=NOW, question=question, said_here=[('r', m) for m in earlier])


@pytest.mark.parametrize('value', ['2020-12-27 10:00', '2020-12-27', '2025-12-27', '2025-12-27T10:00'])
def test_a_year_nobody_named_is_sent_back_with_the_day_it_is(value):
    wrong = tools._wrong_year(ctx(), value)
    assert value[:10] in wrong['error'] and '2026-12-26, Saturday' in wrong['error'] and 'right year' in wrong['try']


@pytest.mark.parametrize('value', ['2026-12-27 10:00', '2027-01-03', '2026-12-20 09:00', '2026-03-01', None, '', 'tomorrow'])
def test_a_day_that_can_be_meant_passes(value):
    assert tools._wrong_year(ctx(), value) is None


def test_a_year_the_person_wrote_stays():
    assert tools._wrong_year(ctx('add to my calendar: 27 Dec 2020, 10:00, the first meeting'), '2020-12-27 10:00') is None
    assert tools._wrong_year(ctx('yes, that one', earlier=['the visit of 3 May 2024']), '2024-05-03') is None


def test_no_card_is_made_from_it(monkeypatch):
    async def never(*_, **__):
        raise AssertionError('a card with a wrong year')
    monkeypatch.setattr(tools.actions, 'ask', never)
    assert 'long gone' in asyncio.run(tools.save_task({'title': 'Call Dana', 'due': '2020-12-27 10:00'}, ctx()))['error']
    assert 'long gone' in asyncio.run(tools.add_calendar_block({'title': 'x', 'start': '2020-12-27 10:00', 'end': '2020-12-27 11:00'}, ctx()))['error']


def test_the_ai_reads_the_year_with_every_message():
    from services.mind import context
    said = context._person('call Dana tomorrow', '2026-12-26T15:40:00+00:00', SimpleNamespace(timezone='Asia/Jerusalem'), [])
    assert '2026' in str(said) and '17:40' in str(said) and 'Saturday' in str(said)
