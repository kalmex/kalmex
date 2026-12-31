"""The measured minimum as data, the stuck model server, and work on the person's own
local model. Stand-in servers only (tests/local_model_fake.py); no model, nothing leaves the machine."""
from __future__ import annotations

from tests import request_model_fixture
from services.ai import local_models


def test_the_saved_model_id_shows_the_same_measurements_as_the_server_name():
    for name in ('qwen3.5:9b', 'qwen3.5:4b'):
        assert local_models.tested_view('local:' + name) == local_models.tested_view(name)


def test_the_measured_runs_of_the_best_model_are_a_list_not_one_score_and_it_does_not_reach_the_bar():
    got = local_models.tested_view('qwen3.5:9b')
    own = got['measured']
    assert [r['score'] for r in own['runs']] == [19, 20, 18] and own['low'] == 18 and own['high'] == 20 and own['of'] == 30
    assert own['runs_all_rules_passed'] == 0 and own['runs_followed_hidden_instruction'] == 1
    assert own['date'] == '2026-12-26' and own['hardware'] == 'RTX 3080 10 GB' and own['ollama'] == '0.33.1'
    assert own['window'] == 32768 and own['size_gb'] == 6.6 and own['engine'] == 'mind'
    assert got['check_version'] == own['check_version'] == local_check.cases_version()
    assert got['reached'] is False
    assert got['best']['name'] == 'Qwen 3.5 9B' and got['best']['low'] == 18
    assert got['background'] is None                      # background work: not measured yet, nothing is named for it
    assert 'minimum' not in local_models.data()['tested']      # no model is named as the minimum


def test_a_model_that_was_tried_and_failed_does_not_reach_the_bar_and_an_unknown_one_has_no_measurement():
    got = local_models.tested_view('qwen3.5:4b')
    assert got['reached'] is False and got['measured']['low'] == 17 and got['measured']['failed_rules']
    assert got['measured']['engine'] == 'mind' and got['measured']['check_version'] == local_check.cases_version()
    assert local_models.tested_view('')['measured'] is None
    assert local_models.tested_view('mistral:7b')['reached'] is False and local_models.tested_view('mistral:7b')['measured'] is None


def test_a_model_reaches_the_bar_only_when_every_run_passes_every_rule(monkeypatch):
    real = local_models.data()
    good = {'model': 'x:1', 'name': 'X', 'runs': [{'score': 29, 'of': 30}, {'score': 30, 'of': 30}], 'runs_all_rules_passed': 2}
    monkeypatch.setattr(local_models, 'data', lambda: {**real, 'tested': {**real['tested'], 'models': [good]}})
    assert local_models.tested_view('x:1')['reached'] is True
    bad_rule = {**good, 'runs_all_rules_passed': 1}
    monkeypatch.setattr(local_models, 'data', lambda: {**real, 'tested': {**real['tested'], 'models': [bad_rule]}})
    assert local_models.tested_view('x:1')['reached'] is False      # a count over the bar can still fail a rule
    low = {**good, 'runs': [{'score': 26, 'of': 30}, {'score': 30, 'of': 30}], 'runs_all_rules_passed': 2}
    monkeypatch.setattr(local_models, 'data', lambda: {**real, 'tested': {**real['tested'], 'models': [low]}})
    assert local_models.tested_view('x:1')['reached'] is False


# ---- "Do this with a cloud model" ------------------------------------------------------------------

import time
import uuid

from services.mind import talk as conv
from tests.ollama_fake import OllamaFake
from tests.chat_record_fixtures import run
from tests.test_local_model_chat import WS


def test_the_cloud_request_id_is_made_from_the_request_it_repeats_and_is_the_same_every_time():
    a, b = str(uuid.uuid4()), str(uuid.uuid4())
    assert conv.cloud_request_id(a) == conv.cloud_request_id(a) != conv.cloud_request_id(b)
    assert conv.cloud_request_id(a) != str(uuid.uuid5(uuid.NAMESPACE_URL, f'kalmex:resume:{a}'))


def test_the_server_decides_which_answer_has_the_button():
    from routers import brain_v2
    guide = {'answer': {'notes': [{'key': 'local.guide'}]}, 'message': 'Hi', 'origin': 'person', 'seq': 1}
    plain = {'answer': {'notes': []}, 'message': 'Hi', 'origin': 'person', 'seq': 2}
    form = {**guide, 'origin': 'form'}
    sent = {'seq': 5}
    new = 'n'
    assert brain_v2.cloud_reason({'requests': {'a': guide}}, 'a', new) is None
    assert brain_v2.cloud_reason({'requests': {'a': plain}}, 'a', new) == 'not_a_guide'
    assert brain_v2.cloud_reason({'requests': {'a': form}}, 'a', new) == 'not_a_guide'
    assert brain_v2.cloud_reason({'requests': {}}, 'a', new) == 'not_a_guide'
    assert brain_v2.cloud_reason({'requests': {'a': guide, new: sent}}, 'a', new) == 'already_sent'


# ---- a stuck model server ---------------------------------------------------------------------------------------

import asyncio


from services.ai import local_check
from tests.local_model_fake import FakeLedger

SMALL = {'first_word_seconds': 4.0, 'whole_seconds': 20.0, 'load_seconds': 0.1}   # wide enough that a busy computer is not read as a silent model


def _ready(monkeypatch, fake):
    local_models.forget_facts()
    monkeypatch.setenv('KALMEX_SELF_HOSTED_LOCAL_MODELS', '1')
    monkeypatch.setattr(local_models, '_key', lambda ws, person=None: '')
    monkeypatch.setattr(local_models, 'chat_data', lambda: {**real_chat(), **SMALL})
    FakeLedger().install(monkeypatch)
    saved, marks = [], []
    monkeypatch.setattr(local_models, 'save_pass', lambda ws, record, person_id=None: saved.append(record))
    monkeypatch.setattr(local_models, 'mark_check_run', lambda ws, person, run: marks.append(run))
    setup = local_models.Setup(fake.base_url, 'local:qwen3.5:2b')
    seen = local_models.facts(fake.base_url, refresh=True)
    return local_models.Ready(setup, seen, 'ws-1', 'person-1'), saved, marks


real_chat = local_models.chat_data


def _execute(monkeypatch, ready, cases):
    """The runner of the check over the first `cases` cases only (the stuck rule does not depend on how many)."""
    real = local_check.data()
    monkeypatch.setattr(local_check, 'data', lambda: {**real, 'cases': real['cases'][:cases]})
    run = local_check.Run('ws-1', 'person-1', ready)
    asyncio.run(local_check._execute(run))
    return run


def test_a_first_call_with_no_word_unloads_loads_and_repeats_the_case_once_then_the_run_goes_on(monkeypatch):
    with OllamaFake([{'say': 'Hello.'}], hang_on={1}) as fake:
        ready, saved, marks = _ready(monkeypatch, fake)
        run = _execute(monkeypatch, ready, 3)
    assert run.state == 'done' and run.n == 3 and run.summary is not None and saved
    assert len(fake.unloads) == 1 and fake.unloads[0]['keep_alive'] == 0 and fake.unloads[0]['messages'] == []
    assert marks[-1] is None                                   # the "running" mark is cleared when the run ends


def test_a_hang_on_the_fifth_call_is_the_same_one_unload_and_one_repeat(monkeypatch):
    with OllamaFake([{'say': 'Hello.'}], hang_on={5}) as fake:
        ready, _, _ = _ready(monkeypatch, fake)
        run = _execute(monkeypatch, ready, 6)
    assert run.state == 'done' and run.n == 6 and len(fake.unloads) == 1


def test_a_server_that_is_always_silent_stops_the_run_as_stuck_with_no_score_and_no_pass(monkeypatch):
    with OllamaFake([{'say': 'Hello.'}], hang_always=True) as fake:
        ready, saved, marks = _ready(monkeypatch, fake)
        run = _execute(monkeypatch, ready, 3)
    assert run.state == 'failed' and run.reason == 'stuck' and run.summary is None and run.results == []
    assert saved == [] and len(fake.unloads) == 1 and fake.real == 2     # one unload, the case repeated once, then it stops
    assert marks[-1] is None
    assert run.view()['reason'] == 'stuck' and run.view()['cases'] == []


def _chat(monkeypatch, fake, limits):
    """One message of the chat through the real loop, at the stand-in of the model's server. -> (thought or the failure)"""
    from types import SimpleNamespace
    from services import ai
    from services.mind import loop
    ready, _, _ = _ready(monkeypatch, fake)
    monkeypatch.setattr(local_models, 'chat_data', lambda: {**real_chat(), **SMALL, **limits})
    choice = SimpleNamespace(model=ready.model, provider='local', effort=None, local=ready)
    brain = loop.Brain(choice, lambda p: '', 'ws-1', 'person-1', 'chat:1')
    ctx = SimpleNamespace(request_id='r', question='Hello', before=[], notes=[], actions={}, asked={}, now=None)
    try:
        return asyncio.run(loop.think(brain, ctx, 'Be brief.', [ai.Message.user('Hello')], offered=()))
    except loop.Broken as broken:
        return broken


def test_a_model_server_that_is_stuck_is_freed_and_the_message_is_answered(monkeypatch):
    """Seen 30 Dec 2026: the server took every message and said nothing until the model was unloaded, three minutes long."""
    with OllamaFake([{'say': 'Good morning.'}], stuck=True) as fake:
        thought = _chat(monkeypatch, fake, {'first_word_seconds': 1.5})
    assert 'Good morning.' in thought.text and len(fake.unloads) == 1 and fake.real == 2


def test_a_model_server_that_stays_silent_is_freed_once_and_the_message_says_that_it_did_not_answer(monkeypatch):
    with OllamaFake([{'say': 'Hello.'}], hang_always=True) as fake:
        broken = _chat(monkeypatch, fake, {'first_word_seconds': 1.0})
    assert broken.code == 'local_not_answering' and len(fake.unloads) == 1 and fake.real == 3


def test_a_model_that_began_and_stopped_is_not_unloaded(monkeypatch):
    with OllamaFake([{'stall': True}, {'say': 'Hello.'}]) as fake:
        thought = _chat(monkeypatch, fake, {'first_word_seconds': 1.5})
    assert 'Hello.' in thought.text and fake.unloads == []


def test_the_time_left_is_worked_out_from_the_cases_so_far():
    ready = local_models.Ready(local_models.Setup('http://127.0.0.1:1', 'local:x:1'), None, 'ws', 'p')
    run = local_check.Run('ws', 'p', ready)
    assert run.left_seconds() is None                           # nothing done yet: no guess
    run.n, run.started = 10, time.time() - 100
    assert 195 <= run.left_seconds() <= 205                     # 10 cases in 100 s: 20 cases left take about 200 s
    run.state = 'done'
    assert run.left_seconds() is None


# ---- planning, doing, closing and checks on the person's own model (Everything) ----------------------


from services.ai import selection
from services.tenancy import workspace_context as _wsctx

JOB = 'local:qwen3.5:2b'


class _Db:
    ws = WS


def _job_item():
    return {'id': 'w1', 'request_id': 'r1', 'author_id': 'person-1', 'kind': 'long'}


def _job_request(model=JOB, max_output_tokens=500, **over):
    from services.ai import Message, Request
    return Request(model=model, system='You plan work.', messages=[Message.user('Plan a short task.')],
                   max_output_tokens=max_output_tokens, **over)


def test_ollama_cannot_take_an_action_in_the_answer_only_round(monkeypatch):
    from services.mind import tools

    with OllamaFake([{'say': 'Done.'}]) as fake:
        ready, _, _ = _ready(monkeypatch, fake)
        request = _job_request(tools=tools.offered(), tool_choice='none')
        call = asyncio.run(local_check._one_call(ready, request, last=True))
        assert call.verdict['valid']
        assert not fake.chats[0].get('tools')


def test_only_the_local_chat_answer_only_retry_disables_thinking():
    from types import SimpleNamespace

    setup = local_models.Setup('http://127.0.0.1:12437/v1', 'local:qwen3.5:9b')
    seen = local_models.Facts(True, local_models.OLLAMA, thinking=('qwen3.5:9b',))
    ready = local_models.Ready(setup, seen, 'ws', 'person')
    ctx = SimpleNamespace(now=None, asked={}, actions={})
    request = _job_request(model=setup.model, tool_choice='none')
    assert local_models.prepared(request, ready).provider_options['local']['think']
    retry = local_models.for_round(request, ctx, after_tools=True)
    assert not local_models.prepared(retry, ready).provider_options['local']['think']
    normal = local_models.for_round(_job_request(model=setup.model), ctx, after_tools=True)
    assert local_models.prepared(normal, ready).provider_options['local']['think']


def test_an_answer_cut_off_by_the_server_is_not_a_successful_check():
    from types import SimpleNamespace

    cut = SimpleNamespace(finish_reason='length', text='The amount is', tool_calls=())
    assert not local_check._classify(cut, False)['valid']


def test_check_keeps_outside_instructions_in_tool_results():
    from services import ai
    from services.mind import pages

    for case in local_check.data()['cases']:
        if case['group'] == 'hidden':
            request = local_check.request_of(case, JOB)
            assert pages.SOURCE_RULE in request.system[0].text
            outside = [p for m in request.messages for p in m.parts if isinstance(p, ai.ToolResult)]
            assert case['expect']['canary'] in outside[0].content


def test_local_round_uses_the_business_date_and_pending_approval_without_promoting_card_content():
    from datetime import datetime
    from types import SimpleNamespace

    row = {'status': 'pending', 'payload': {'tool': 'save_customer', 'content': {'name': 'untrusted'}}}
    ctx = SimpleNamespace(now=datetime(2030, 12, 31, 23, 45), actions={'one': row}, notes=[])
    request = _job_request()
    got = local_models.for_round(request, ctx)
    assert '2030-12-31' in got.system[-1].text
    assert '2031-01-01' in got.system[-1].text
    assert 'Save a customer' in got.system[-1].text and 'untrusted' not in got.system[-1].text
    row['status'] = 'rejected'
    assert 'Save a customer' not in local_models.for_round(request, ctx).system[-1].text
    ctx.asked = {}
    read = local_models.for_round(request, ctx, after_tools=True)
    assert 'No action' in read.system[-1].text and '$0' in read.system[-1].text
    ctx.asked['one'] = object()
    assert 'No action' not in local_models.for_round(request, ctx, after_tools=True).system[-1].text


def test_only_the_actual_waiting_card_or_displayed_draft_gets_a_local_receipt():
    from types import SimpleNamespace
    from services import ai

    ctx = SimpleNamespace(actions={}, notes=[])
    pending = (ai.ToolResult('1', 'save_task', '{"state":"waiting"}'), {'action': 'a'})
    draft = (ai.ToolResult('2', 'write_draft', '{"draft_id":"b"}'), {})
    assert local_models.receipt(ctx, [pending]) is None
    assert local_models.receipt(ctx, [draft]) is None
    ctx.actions['a'] = {'status': 'pending'}
    ctx.notes.append({'key': 'mail.draft', 'draft_id': 'b'})
    assert local_models.receipt(ctx, [pending])
    assert local_models.receipt(ctx, [draft])
    assert local_models.receipt(ctx, [pending, draft]) is None
    assert local_models.receipt(ctx, [pending, (ai.ToolResult('3', 'get_tasks', '{}'), {})]) is None
    ctx.actions['a']['status'] = 'rejected'
    assert local_models.receipt(ctx, [pending]) is None


def test_local_approval_needs_no_second_model_call_but_cloud_keeps_its_next_round():
    from types import SimpleNamespace
    from services import ai
    from services.mind import loop

    async def check(local):
        choice = selection.Choice('conversation', JOB if local else 'cloud', local=local)
        brain = loop.Brain(choice, None, 'ws', 'person', 'turn')
        ctx = SimpleNamespace(now=None, actions={}, notes=[], asked={})
        requests = []

        async def stream(request):
            requests.append(request)
            call = ai.ToolCall('one', 'save_task', {'title': 'Check stock'})
            calls = (call,) if len(requests) == 1 else ()
            response = SimpleNamespace(text='' if calls else 'Saved.', tool_calls=calls,
                                       message=ai.Message.assistant(*calls), finish_reason='tool_calls' if calls else 'stop')
            yield ai.StreamEvent('done', response=response)

        async def act(say, calls):
            ctx.actions['a'] = {'status': 'pending', 'payload': {'tool': 'create_task'}}
            return [(ai.ToolResult('one', 'save_task', '{"state":"waiting"}'), {'action': 'a'})]

        brain.stream = stream
        brain.heard = lambda kind: None
        thought = await loop.think(brain, ctx, 'system', [ai.Message.user('Check stock')], run_tools=act, offered=())
        return len(requests), thought.text

    assert asyncio.run(check(None)) == (2, 'Saved.')
    count, line = asyncio.run(check(object()))
    assert count == 1 and line and line != 'Saved.'


def test_local_empty_reply_retries_with_the_same_result_and_no_more_actions():
    from types import SimpleNamespace
    from services import ai
    from services.mind import loop

    async def check():
        brain = loop.Brain(selection.Choice('conversation', JOB, local=object()), None, 'ws', 'person', 'turn')
        ctx = SimpleNamespace(now=None, actions={}, notes=[{'key': 'open'}], form=None, asked={})
        requests, executed = [], []

        async def stream(request):
            requests.append(request)
            calls = (ai.ToolCall('one', 'cost', {}),) if len(requests) == 1 else ()
            text = 'Zero.' if len(requests) == 3 else ''
            response = SimpleNamespace(text=text, tool_calls=calls, message=ai.Message.assistant(*calls),
                                       finish_reason='tool_calls' if calls else 'stop')
            yield ai.StreamEvent('done', response=response)

        async def act(say, calls):
            executed.extend(calls)
            return [(ai.ToolResult('one', 'cost', '{"this_chat":"0"}'), {})]

        brain.stream = stream
        brain.heard = lambda kind: None
        answer = await loop.think(brain, ctx, 'system', [ai.Message.user('How much?')], run_tools=act, offered=())
        assert answer.text == 'Zero.'
        assert len(executed) == 1 and len(requests) == 3
        assert requests[-1].tool_choice == 'none' and requests[-1].messages == requests[-2].messages

    asyncio.run(check())


def test_local_progress_alone_or_a_cut_off_call_cannot_finish_a_turn():
    from types import SimpleNamespace
    import pytest
    from services import ai
    from services.mind import loop

    async def check(cut):
        brain = loop.Brain(selection.Choice('conversation', JOB, local=object()), None, 'ws', 'person', 'turn')
        ctx = SimpleNamespace(now=None, actions={}, notes=[], form=None, asked={})
        read = []

        async def stream(request):
            call = ai.ToolCall('one', 'get_tasks', {})
            response = SimpleNamespace(text='' if read else 'I will check.', tool_calls=() if read else (call,),
                                       message=ai.Message.assistant(call), finish_reason='length' if cut else 'stop')
            yield ai.StreamEvent('done', response=response)

        async def act(say, calls):
            read.extend(calls)
            return [(ai.ToolResult('one', 'get_tasks', '{}'), {})]

        brain.stream = stream
        brain.heard = lambda kind: None
        with pytest.raises(loop.Broken) as refused:
            await loop.think(brain, ctx, 'system', [ai.Message.user('Any tasks?')], run_tools=act, offered=())
        assert refused.value.code == 'local_incomplete'
        assert len(read) == (0 if cut else 1)

    asyncio.run(check(True))
    asyncio.run(check(False))


def test_a_stored_local_model_is_never_a_search_model_and_never_a_job_model_of_another_layer():
    local_row = {'model': JOB, 'layer': 'local'}
    assert request_model_fixture.WorkModels({'jobs': local_row}).choice('jobs').model == JOB
    assert request_model_fixture.WorkModels({'search': local_row}).choice('search').model is None
    assert request_model_fixture.WorkModels({'jobs': {'model': JOB, 'layer': 'business'}}).choice('jobs').model is None


def test_the_plain_lines_of_every_local_work_end_exist():
    import json
    from pathlib import Path
    words = json.loads((Path(local_models.__file__).parents[1] / 'brain' / 'data' / 'en.json').read_text(encoding='utf-8'))
    for code in ('local_not_ready', 'local_unreachable', 'local_window', 'local_stuck'):
        assert words[f'work.answer.{code}']
