"""The last round of an answer ends with words: the AI is told that no tool can be called any more, and none is run (services/mind/loop.py)."""
import asyncio
from types import SimpleNamespace

import pytest

from services import ai
from services.mind import loop


class Company:
    """An AI company: each round takes the next answer, a text or the name of a tool it calls."""

    def __init__(self, *answers):
        self.answers, self.asked, self.calls = list(answers), [], []
        self.choice = SimpleNamespace(local=None, model='m', effort='low')
        self.feature, self.person_id = 'conversation', 'p'

    async def stream(self, request):
        self.asked.append(request)
        said = self.answers.pop(0)
        calls = () if ' ' in said else (ai.ToolCall(f'c{len(self.asked)}', said, {}),)
        text = said if not calls else ''
        yield SimpleNamespace(type='done', response=SimpleNamespace(text=text, tool_calls=calls, finish_reason='tool_calls' if calls else 'stop',
                                                                    message=ai.Message.assistant(text) if text else ai.Message.assistant(*calls)))

    def heard(self, _kind):
        pass


def think(company, rounds=3):
    ran = []

    async def run_tools(_say, calls):
        ran.extend(c.name for c in calls)
        return [(ai.ToolResult(c.id, c.name, '{}', False), {'name': c.name}) for c in calls]
    got = asyncio.run(loop.think(company, SimpleNamespace(request_id='r', form=None, asked=None), (), [ai.Message.user('Who signed it?')], rounds=rounds, offered=(), run_tools=run_tools))
    return got, ran


def told(request):
    return [p.text for p in request.messages[-1].parts if isinstance(p, ai.Text) and p.text == loop.LAST]


def test_the_last_round_is_said_to_be_the_last():
    company = Company('look', 'look', 'Nobody signed it on the pages I read.')
    got, ran = think(company)
    assert got.say.startswith('Nobody') and ran == ['look', 'look']
    assert [bool(told(r)) for r in company.asked] == [False, False, True] and company.asked[-1].tool_choice == 'none'
    assert any(isinstance(p, ai.ToolResult) for p in company.asked[-1].messages[-1].parts)      # beside what the tools gave


def test_an_answer_that_needs_fewer_rounds_never_hears_of_it():
    company = Company('look', 'Dana signed it on 4 May.')
    assert think(company)[0].say.startswith('Dana') and not any(told(r) for r in company.asked)


def test_a_tool_called_in_the_last_round_is_not_run_and_the_words_are_asked_for_once_more():
    company = Company('look', 'look', 'send_mail', 'I found no signature.')
    got, ran = think(company)
    assert got.say == 'I found no signature.' and ran == ['look', 'look'] and len(company.asked) == 4


def test_no_words_even_then_is_an_error_a_person_can_try_again():
    company = Company('look', 'look', 'look', 'look')
    with pytest.raises(loop.Broken) as broken:
        think(company)
    assert broken.value.code == 'failed' and len(company.asked) == 4
