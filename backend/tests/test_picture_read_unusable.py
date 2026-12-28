"""A picture that was read and paid, and whose answer can not be used, is told apart from one that nobody could read; and a page of small print gets the
room its words need."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from services.agent.connectors import ToolContext, ToolFailed
from services.agent.source_transcription import RULE, Unusable, read_twice
from services.ai import router
from services.ai.errors import ServerError
from services.ai.sealed import ModelText

PAGE = json.dumps({'fields': [], 'tables': [], 'text': ['Clause 12']})


def company(monkeypatch, *replies):
    """Each call takes the next reply: words, None for an answer that ended at its length, or an error."""
    asked = []

    async def answer(*_a, **given):
        asked.append(given)
        value = replies[min(len(asked), len(replies)) - 1]
        if isinstance(value, Exception):
            raise value
        return SimpleNamespace(text=ModelText(value or '{"text": ["cut'), cost_usd=0.01, response=SimpleNamespace(finish_reason='stop' if value else 'length'))
    monkeypatch.setattr(router, 'run', answer)
    return asked


def read(**more):
    return asyncio.run(read_twice(ToolContext('w', 'p', 'c'), object(), **more))


@pytest.mark.parametrize('replies, calls', [((None, None), 2), (('prose', 'prose'), 2), ((PAGE, None, None), 3), ((PAGE, 'prose', 'prose'), 3)])
def test_paid_answers_nobody_can_use_are_told_as_that(monkeypatch, replies, calls):
    asked = company(monkeypatch, *replies)
    with pytest.raises(Unusable) as told:
        read()
    assert len(asked) == calls and str(told.value) == RULE['unusable'] != RULE['unavailable'] and isinstance(told.value, ToolFailed)


def test_no_answer_at_all_stays_no_answer(monkeypatch):
    company(monkeypatch, ServerError('down'))
    with pytest.raises(ToolFailed) as told:
        read()
    assert not isinstance(told.value, Unusable) and str(told.value) == RULE['unavailable']


def test_the_room_of_an_answer_is_the_callers(monkeypatch):
    asked = company(monkeypatch, PAGE)
    assert read(room=6000).text and {a['max_output_tokens'] for a in asked} == {6000}
    asked.clear()
    assert read().text and {a['max_output_tokens'] for a in asked} == {2300}


OTHER = json.dumps({'fields': [], 'tables': [], 'text': ['Clause 13']})


def kept():
    got = []

    async def keep(raw):
        got.append(json.loads(json.dumps(raw)))
    return got, keep


def test_every_paid_answer_is_handed_out_before_the_next_call_can_fail(monkeypatch):
    company(monkeypatch, PAGE, OTHER, ServerError('down'))
    got, keep = kept()
    assert RULE['unclear'] in read(keep=keep).text and sorted(got) == sorted([PAGE, OTHER])
    company(monkeypatch, PAGE, ServerError('down'))             # one paid, its sibling refused
    got, keep = kept()
    with pytest.raises(ToolFailed):
        read(keep=keep)
    assert got == [PAGE]
    company(monkeypatch, None, 'prose')                         # cut off: nothing to keep but that it came
    got, keep = kept()
    with pytest.raises(Unusable):
        read(keep=keep)
    assert sorted(got) == ['', 'prose']


@pytest.mark.parametrize('earlier, calls', [((), 2), ((PAGE,), 1), ((PAGE, PAGE), 0), ((PAGE, OTHER), 1), ((PAGE, OTHER, PAGE), 0)])
def test_an_answer_paid_before_takes_the_place_of_a_call(monkeypatch, earlier, calls):
    asked = company(monkeypatch, PAGE)
    got, keep = kept()
    assert read(earlier=earlier, keep=keep).text == 'Clause 12' and len(asked) == calls == len(got)


def test_two_paid_answers_nobody_can_use_ask_nobody(monkeypatch):
    asked = company(monkeypatch, PAGE)
    with pytest.raises(Unusable):
        read(earlier=('', 'prose'))
    assert not asked


def test_the_caller_can_stop_at_two(monkeypatch):
    asked = company(monkeypatch, PAGE)
    assert RULE['unclear'] in read(earlier=(PAGE, OTHER), most=2).text and not asked


@pytest.mark.parametrize('empty', ['turn', 'month'])
def test_an_empty_purse_at_the_third_answer_leaves_the_pair(monkeypatch, empty):
    from services.usage.ledger import CapReached, SpendingCapReached
    end = CapReached.__new__(CapReached) if empty == 'turn' else SpendingCapReached.__new__(SpendingCapReached)
    company(monkeypatch, PAGE, OTHER, end)
    assert RULE['unclear'] in read().text
    company(monkeypatch, PAGE, None, end)                       # one usable answer is no pair
    with pytest.raises(type(end)):
        read()
