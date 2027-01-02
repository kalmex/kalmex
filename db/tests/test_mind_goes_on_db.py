"""A long answer that its length limit cut, through the real routes on the real database: what is stored is one text, and when it can not go
on (the time, the company, the money) the words that were written and paid are the answer, with one sentence of why they end."""
from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest

from db.tests.test_mind_db import a_new_minute as a_new_minute, chat, say, sql, state  # noqa: PLC0414
from db.tests.test_mind_db import world as world  # noqa: PLC0414 - module-scoped fixture

ONE, TWO = 'The first part ends in the mid', 'dle of a word and here is the rest.'


@pytest.fixture
def company(world, monkeypatch):
    """Each call of a chat takes the next of `lines`, each of a job the next of `background`: a text, (text,) for one the limit cut,
    [tool calls], an error, or the seconds it is silent."""
    from services import ai
    from services.ai import client
    lines, background, asked = [], [], []

    async def stream(request, *, progress=None, **_):
        asked.append(request)
        if progress is not None:
            progress.sent = True
        line = (lines if any(t.name == 'job' for t in request.tools) else background).pop(0)
        if isinstance(line, Exception):
            raise line
        if isinstance(line, (int, float)):
            await asyncio.sleep(line)
            raise ai.ProviderTimeoutError('silent')
        cut, text = isinstance(line, tuple), line[0] if isinstance(line, tuple) else line if isinstance(line, str) else ''
        calls = tuple(ai.ToolCall(f'c{n}', name, args) for n, (name, args) in enumerate(line)) if isinstance(line, list) else ()
        for piece in (text[:5], text[5:]) if text else ():
            yield ai.StreamEvent('text', text=piece)
        yield ai.StreamEvent('done', response=ai.Response(
            provider='anthropic', model=request.model, model_version='x', id='r', text=text, tool_calls=calls, json=None,
            finish_reason='length' if cut else 'tool_calls' if calls else 'stop', usage=ai.Usage(input_tokens=1000, output_tokens=100, raw={
                'input_tokens': 1000, 'output_tokens': 100}), cost_usd=0.01, message=ai.Message.assistant(*([text] if text else []), *calls)))
    monkeypatch.setattr(client, 'stream_events', stream)
    return SimpleNamespace(lines=lines, background=background, asked=asked)


def answer(w, cid, rid):
    return state(w, cid)['requests'][rid]['answer']['text']


def test_the_answer_is_one_text_also_for_the_next_message(world, company):
    w, cid = world, chat(world)
    w['api'].post('/tasks', headers=w['h'], json={'title': 'Order the tiles'})
    company.lines += [[('get_tasks', {})], (ONE,), TWO, 'Thanks to you.']
    rid = say(w, cid, 'Tell me all of it')
    assert answer(w, cid, rid) == ONE + TWO
    say(w, cid, 'Thank you')
    from services.ai.sealed import open_text
    told = [open_text(p.text) for m in company.asked[-1].messages if m.role == 'assistant' for p in m.parts if hasattr(p, 'text')]
    assert ONE + TWO in told and ONE not in told


@pytest.mark.parametrize('how', ['the company', 'the time'])
def test_what_was_written_is_the_answer_when_it_can_not_go_on(world, company, monkeypatch, how):
    from services import ai
    from services.mind import loop, talk, words
    w, cid = world, chat(world)
    if how == 'the time':
        monkeypatch.setattr(talk, 'WHOLE', 3.0)
        company.lines += [(ONE,), 30]
    else:
        monkeypatch.setattr(loop, 'PATIENCE', 0.0)
        company.lines += [(ONE,), *[ai.InvalidResponseError('broken')] * 3]
    rid = say(w, cid, 'Tell me all of it')
    assert answer(w, cid, rid) == f"{ONE}\n\n{words('answer.cut')}"


def test_near_the_months_limit_an_answer_gets_less_room_and_is_not_refused(world, company, monkeypatch):
    from services.mind import loop, money
    w, cid = world, chat(world)
    monkeypatch.setattr(money, 'bound', lambda model, size, tokens, *_: tokens / 100_000)           # 16 cents, or 8
    (spent,), = sql(w, "select coalesce(sum(case when status = 'reserved' then estimate_usd else cost_usd end), 0) "
                       "from public.kalmex_usage_ledger where user_id = %s", w['ws'])

    def left(usd):
        sql(w, 'insert into public.kalmex_spend_caps (user_id, monthly_cap_usd) values (%s, %s) on conflict (user_id) do update '
               'set monthly_cap_usd = excluded.monthly_cap_usd', w['ws'], float(spent) + usd)
    try:
        left(0.1)
        company.lines += ['Here it is.']
        assert answer(w, cid, say(w, cid, 'Tell me')) == 'Here it is.' and company.asked[-1].max_output_tokens == loop.LESS_TOKENS
        asked = len(company.asked)
        left(0.05)
        assert 'budget' in answer(w, cid, say(w, cid, 'And now?')) and len(company.asked) == asked
    finally:
        sql(w, 'delete from public.kalmex_spend_caps where user_id = %s', w['ws'])


@pytest.mark.parametrize('limit, room', [(1, 16_000), (0.3, 8_000)])
def test_a_job_near_its_limit_gets_less_room_and_its_searches_keep_theirs(world, company, monkeypatch, limit, room):
    from services.mind import money, tools
    w, cid, rooms = world, chat(world), []
    monkeypatch.setattr(money, 'bound', lambda model, size, tokens, *_: tokens / 40_000)            # 40 cents, or 20

    async def search(args, ctx):
        rooms.append(ctx.search_room)
        return {'results': []}
    monkeypatch.setitem(tools.TOOLS, 'web_search', (tools.TOOLS['web_search'][0], search))
    company.lines += [[('job', {'action': 'start', 'title': f'Ovens {limit}', 'goal': 'Compare ovens', 'steps': ['Read'], 'limit_usd': limit})], 'Working.']
    company.background += [[('web_search', {'query': 'ovens'})], 'No oven was found.']
    rid = say(w, cid, 'Compare ovens in the background')
    for _ in range(150):
        rows = sql(w, 'select state, result from public.kalmex_mind_jobs where request_id = %s', rid)
        if rows and rows[0][0] != 'running':
            break
        time.sleep(0.1)
    assert rows == [('done', 'No oven was found.')] and [r.max_output_tokens for r in company.asked[-2:]] == [room] * 2
    assert rooms == [pytest.approx(limit - 0.01 - 2 * 0.2)], 'kept back for two more rounds: what they need, not what they may take'


def test_a_job_that_reaches_its_limit_while_it_goes_on_hands_over_what_there_is(world, company):
    from services.mind import money, words
    w, cid = world, chat(world)
    company.lines += [[('job', {'action': 'start', 'title': 'Long list', 'goal': 'Write a long list', 'steps': ['Write']})], 'Working.']
    company.background += [(ONE,), money.JobLimit(), money.JobLimit()]      # with the whole room, and with less
    rid = say(w, cid, 'Write a long list in the background')
    for _ in range(150):
        rows = sql(w, 'select state, result from public.kalmex_mind_jobs where request_id = %s', rid)
        if rows and rows[0][0] != 'running':
            break
        time.sleep(0.1)
    assert rows == [('done', f"{ONE}\n\n{words('answer.cut')}")]
