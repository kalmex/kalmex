"""Real chat requests, with a scripted model and two searches held until the next message has an answer."""
import asyncio
import threading
import time
from dataclasses import replace

import pytest

from db.tests.test_mind_db import chat, make_world, say, sql, state

INTRO = 'I will compare both shops.'


@pytest.fixture(scope='module')
def world(app_stack, request):
    return make_world(app_stack, request)


@pytest.fixture
def searching(world, monkeypatch):
    from services import ai
    from services.ai import client
    from services.mind import tools
    started, release = threading.Event(), threading.Event()
    queries = set()

    async def stream(request, **kw):
        async for event in world['ai'](request, **kw):
            if event.type == 'done' and any(c.name == 'web_search' for c in event.response.tool_calls):
                yield ai.StreamEvent('text', text=INTRO)
                response = replace(event.response, text=INTRO, message=ai.Message.assistant(INTRO, *event.response.tool_calls))
                event = replace(event, response=response)
            yield event

    async def search(args, ctx):
        queries.add(args['query'])
        if len(queries) == 2:
            started.set()
        while not release.is_set():
            await asyncio.sleep(.01)
        return {'results': []}

    monkeypatch.setattr(client, 'stream_events', stream)
    monkeypatch.setitem(tools.TOOLS, 'web_search', (tools.TOOLS['web_search'][0], search))
    cid = chat(world)
    try:
        rid = say(world, cid, 'Compare the two tool shops', [('web_search', {'query': q}) for q in ('east', 'west')], wait=False)
        assert started.wait(10), 'both searches must start before either one returns'
        from services.mind import talk
        assert talk._WRITING[rid].shown == INTRO
        yield cid, rid, release
    finally:
        release.set()


def context_of(request):
    from services import ai
    return ' '.join(p.text for p in request.messages[-1].parts if isinstance(p, ai.Text) and p.context)


def test_answer_while_searching_then_include_the_later_detail_once(world, searching):
    cid, rid, release = searching
    later = 'I need delivery to the studio.'
    second = say(world, cid, later, 'I understand.')
    rows = state(world, cid)['requests']
    assert rows[second]['answer']['text'] == 'I understand.'
    assert rows[rid]['state'] == 'received'
    assert 'Compare the two tool shops' in context_of(world['ai'].asked[-1])
    world['ai'].lines.append('Neither shop lists delivery.')
    release.set()
    for _ in range(100):
        row = state(world, cid)['requests'][rid]
        if row['state'] != 'received':
            break
        time.sleep(.05)
    assert context_of(world['ai'].asked[-1]).count(later) == 1
    assert row['answer']['text'] == 'Neither shop lists delivery.', 'what was only announced goes when the answer is there'


def test_typed_stop_is_scoped_and_keeps_the_words(world, searching):
    cid, rid, _ = searching
    number = sql(world, 'select seq from public.kalmex_requests where id = %s', rid)[0][0]
    call = [('stop_answer', {'id': str(number)})]
    say(world, chat(world), 'Interrupt that answer', call, 'Nothing running here.')
    assert 'Compare the two tool shops' not in context_of(world['ai'].asked[-2])
    assert world['ai'].asked[-1].messages[-1].parts[0].is_error
    assert state(world, cid)['requests'][rid]['state'] == 'received'
    say(world, cid, 'Enough', call, 'Stopped.')
    answer = state(world, cid)['requests'][rid]['answer']
    assert answer['text'] == INTRO and {'key': 'stopped'} in answer['notes']


def test_stop_during_findings_replays_each_part_once(world, searching):
    from services import ai
    from services.ai.sealed import open_for_test
    from services.mind import talk
    cid, rid, release = searching
    number = sql(world, 'select seq from public.kalmex_requests where id = %s', rid)[0][0]
    world['ai'].lines.append('First shop charges more.')
    world['ai'].wait = 10
    try:
        release.set()
        for _ in range(200):
            if talk._WRITING[rid].shown == 'First':
                break
            time.sleep(.02)
        assert talk._WRITING[rid].shown == 'First'
    finally:
        world['ai'].wait = 0
    say(world, cid, 'Leave it', [('stop_answer', {'id': str(number)})], 'Stopped.')
    assert state(world, cid)['requests'][rid]['answer']['text'] == 'First'
    say(world, cid, 'What did we check?', 'Two shops.')
    replay = [open_for_test(p.text) for m in world['ai'].asked[-1].messages if m.role == 'assistant'
              for p in m.parts if isinstance(p, ai.Text)]
    assert replay[:2] == [INTRO, 'First']
