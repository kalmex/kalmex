"""A tool that is given a long text: writing it takes longer than a connection may be silent. Each company sends it in its own way, and the
call must arrive whole; a connection that is really dead is still given up as soon as before."""
import asyncio
import json
import time

import httpx
import pytest

from services import ai
from services.ai import catalog
from services.usage.ended import Progress, ended_cost
from _ai_fakes import KEY, MODELS, run

LIMIT, WRITING = 0.3, 1.0           # seconds: the silence allowed, and how long the text takes
TEXT = 'The whole guide. ' * 40
GUIDE = ai.Tool('write', 'Writes it.', {'type': 'object', 'properties': {'text': {'type': 'string'}}, 'required': ['text']})


def sse(data):
    return (f"event: {data['type']}\n" if 'type' in data else '') + 'data: ' + json.dumps(data) + '\n\n'


async def anthropic(body, words, dies):
    """Holds each argument back until it is whole, unless the tool asks for it as it is written (eager_input_streaming)."""
    yield sse({'type': 'message_start', 'message': {'id': 'm', 'model': 'x', 'usage': {'input_tokens': 5, 'output_tokens': 1}}})
    if words:
        yield sse({'type': 'content_block_start', 'index': 0, 'content_block': {'type': 'text', 'text': ''}})
        yield sse({'type': 'content_block_delta', 'index': 0, 'delta': {'type': 'text_delta', 'text': words}})
        if dies:
            await asyncio.sleep(60)
        yield sse({'type': 'content_block_stop', 'index': 0})
    yield sse({'type': 'content_block_start', 'index': 1, 'content_block': {'type': 'tool_use', 'id': 'c', 'name': 'write', 'input': {}}})
    raw, eager = json.dumps({'text': TEXT}), body['tools'][0].get('eager_input_streaming')
    for at in range(0, len(raw), len(raw) // 9):
        await asyncio.sleep(WRITING / 10)
        if eager:
            yield sse({'type': 'content_block_delta', 'index': 1, 'delta': {'type': 'input_json_delta', 'partial_json': raw[at:at + len(raw) // 9]}})
    if not eager:
        yield sse({'type': 'content_block_delta', 'index': 1, 'delta': {'type': 'input_json_delta', 'partial_json': raw}})
    yield sse({'type': 'content_block_stop', 'index': 1})
    yield sse({'type': 'message_delta', 'delta': {'stop_reason': 'tool_use'}, 'usage': {'output_tokens': 300}})
    yield sse({'type': 'message_stop'})


async def openai(body, words, dies):
    """Sends the arguments as they are written."""
    call = {'type': 'function_call', 'id': 'f', 'call_id': 'c', 'name': 'write', 'arguments': json.dumps({'text': TEXT}), 'status': 'completed'}
    yield sse({'type': 'response.created', 'response': {'id': 'r', 'status': 'in_progress'}})
    if words:
        yield sse({'type': 'response.output_item.added', 'item': {'type': 'message'}})
        yield sse({'type': 'response.output_text.delta', 'delta': words})
        if dies:
            await asyncio.sleep(60)
    yield sse({'type': 'response.output_item.added', 'item': {**call, 'arguments': ''}})
    for _ in range(10):
        await asyncio.sleep(WRITING / 10)
        yield sse({'type': 'response.function_call_arguments.delta', 'delta': 'The whole'})
    yield sse({'type': 'response.output_item.done', 'item': call})
    yield sse({'type': 'response.completed', 'response': {'id': 'r', 'status': 'completed', 'output': [call], 'usage': {}}})


async def google(body, words, dies):
    """Sends a call only when it is whole, and nothing while it writes it."""
    if words:
        yield sse({'responseId': 'r', 'candidates': [{'content': {'parts': [{'text': words}]}}]})
    await asyncio.sleep(60 if dies else WRITING)
    yield sse({'responseId': 'r', 'candidates': [{'content': {'parts': [{'functionCall': {'name': 'write', 'args': {'text': TEXT}}}]}, 'finishReason': 'STOP'}]})


def ask(company, words='', *, dies=False, progress=None, **more):
    """(the answer or the error, the seconds it took)."""
    async def go():
        def handler(request):
            async def stream():
                async for part in globals()[company](json.loads(request.content), words, dies):
                    yield part.encode()
            return httpx.Response(200, content=stream(), headers={'content-type': 'text/event-stream'})
        request = ai.Request(model=MODELS[company], messages=(ai.Message.user('Write the guide.'),), tools=(GUIDE,), max_output_tokens=2000,
                             idle_timeout=LIMIT, thinking_timeout=LIMIT, timeout=20, **more)
        began = time.monotonic()
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            try:
                got = await ai.complete(request, http=http, key=KEY, stream=True, retry=ai.NO_RETRIES, progress=progress)
            except ai.ProviderError as exc:
                got = exc
        return got, time.monotonic() - began
    return run(go())


@pytest.mark.parametrize('words', ['', 'I write it now.'], ids=['the call alone', 'after a sentence'])
@pytest.mark.parametrize('company', MODELS)
def test_a_long_text_for_a_tool_arrives_however_long_it_takes_to_write(company, words):
    from services.ai.sealed import open_tree
    got, took = ask(company, words)
    assert not isinstance(got, Exception), got
    assert [open_tree(dict(c.arguments)) for c in got.tool_calls] == [{'text': TEXT}] and took > 2 * LIMIT


@pytest.mark.parametrize('company', MODELS)
def test_words_that_stop_in_the_middle_are_a_dead_connection_as_soon_as_before(company):
    got, took = ask(company, 'The first half of a sen', dies=True)
    assert isinstance(got, ai.StreamInterruptedError) and got.cause == 'timeout' and took < 3 * LIMIT


@pytest.mark.parametrize('company, begins', [
    ('anthropic', [{'type': 'content_block_start', 'index': 0, 'content_block': {'type': 'server_tool_use', 'name': 'web_search', 'input': {}}},
                   {'type': 'content_block_stop', 'index': 0}]),
    ('openai', [{'type': 'response.output_item.added', 'item': {'type': 'web_search_call'}}])])
def test_while_the_company_looks_something_up_itself_its_silence_is_work(company, begins):
    from services.ai.client import _silence, prepare
    request = ai.Request(model=MODELS[company], messages=(ai.Message.user('Who?'),), idle_timeout=25.0, thinking_timeout=120.0)
    adapter, info = prepare(request, key=KEY)
    state = adapter.stream_state(request, info)
    for event in begins:
        state.feed('', json.dumps(event))
    assert _silence(request, state) == 120.0


def test_where_no_tool_may_be_called_nobody_waits_for_one():
    got, took = ask('google', 'A finished sentence.', dies=True, tool_choice='none')
    assert isinstance(got, ai.StreamInterruptedError) and took < 3 * LIMIT


@pytest.mark.parametrize('room, seconds', [(3000, 90.0), (16_000, 180.0), (32_000, 180.0)])
def test_nobody_waits_longer_than_three_minutes_for_a_call_that_may_be_under_way(room, seconds):
    from services.ai.client import _silence, prepare
    request = ai.Request(model=MODELS['google'], messages=(ai.Message.user('Write it.'),), tools=(GUIDE,), max_output_tokens=room, thinking_timeout=60.0)
    adapter, info = prepare(request, key=KEY)
    assert _silence(request, adapter.stream_state(request, info)) == seconds


def test_the_time_for_an_unseen_call_is_what_writing_it_takes():
    assert catalog.writing_seconds('claude-opus-5-5', 8000) == pytest.approx(1.5 * 8000 / 71)
    assert catalog.attempt_seconds('claude-opus-5-5', 8000, 60) == pytest.approx(60 + 1.5 * 8000 / 71)


def test_a_call_that_was_given_up_costs_what_it_may_have_written_unseen():
    """The company charges what it wrote, sent or not. Nobody knows how much, so it is an estimate and says so."""
    progress = Progress(MODELS['anthropic'])
    got, _ = ask('anthropic', 'The first half of a sen', dies=True, progress=progress)
    assert isinstance(got, ai.ProviderError) and LIMIT * 0.9 < progress.silent < 3 * LIMIT, 'measured, not taken from the limit'
    progress.silent = 25.0
    cost, basis, units = ended_cost(MODELS['anthropic'], 1.0, progress=progress, failure=got, output_limit=8000)
    unseen = 25 * catalog.tokens_per_second(MODELS['anthropic'])
    assert basis == 'estimated' and unseen <= units['output_tokens'] <= unseen + 20 and cost > 0
    assert ended_cost(MODELS['anthropic'], 1.0, progress=progress, failure=got, output_limit=500)[2]['output_tokens'] == 500
    progress.answered = False                               # it never began: nothing says that it wrote
    assert ended_cost(MODELS['anthropic'], 1.0, progress=progress, failure=got, output_limit=8000)[2]['output_tokens'] < 20
