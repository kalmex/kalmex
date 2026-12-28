"""Go/no-go test 1, offline: the same ten request kinds on all three providers return the shared shape.

Anthropic answers are recorded live; OpenAI and Google answers are mocked from their documented shapes.
The live run (tools/measure/ai_provider_check.py) repeats this against the real providers whose keys exist.
"""
from services.ai.sealed import open_for_test
import json

import pytest

from services import ai
from services.ai import conformance
from _ai_fakes import MODELS, Capture, answer, call, prior_tool_call, run

PROVIDERS = tuple(MODELS)


def run_kind(provider, kind_name):
    kind = conformance.BY_NAME[kind_name]
    prior = prior_tool_call(provider) if kind_name == 'tool_result' else None
    request = kind.build(MODELS[provider], prior)
    capture = Capture(lambda r: answer(provider, kind_name))
    resp, events = run(call(request, capture, stream=kind.stream))
    return request, resp, events, capture


@pytest.mark.parametrize('provider', PROVIDERS)
@pytest.mark.parametrize('kind_name', [k.name for k in conformance.KINDS])
def test_each_kind_returns_the_shared_shape(provider, kind_name):
    request, resp, events, _ = run_kind(provider, kind_name)
    assert conformance.check(conformance.BY_NAME[kind_name], resp, request, events) == []
    assert resp.provider == provider


def test_thirty_of_thirty_and_every_tool_call_argument_parses():
    passed, calls = 0, []
    for provider in PROVIDERS:
        for kind in conformance.KINDS:
            request, resp, events, _ = run_kind(provider, kind.name)
            passed += not conformance.check(kind, resp, request, events)
            calls += list(resp.tool_calls) + [e.tool_call for e in events if e.type == 'tool_call']
    assert passed == 30
    assert calls and all(isinstance(c.arguments, dict) and open_for_test(c.arguments.get('city')) == 'Paris' for c in calls)


def body(provider, kind_name):
    _, _, _, capture = run_kind(provider, kind_name)
    assert len(capture.requests) == 1
    return capture.requests[0], capture.bodies[0]


def test_anthropic_requests_follow_the_messages_api():
    request, b = body('anthropic', 'plain')
    assert str(request.url) == 'https://api.anthropic.com/v1/messages'
    assert request.headers['anthropic-version'] == '2026-10-21' and request.headers['x-api-key']
    assert b['thinking'] == {'type': 'adaptive'} and b['output_config'] == {'effort': 'low'}
    assert not {'temperature', 'top_p', 'top_k'} & set(b)          # removed in API version 2026-10-21
    assert body('anthropic', 'stream')[1]['stream'] is True
    b = body('anthropic', 'conversation')[1]
    assert b['system'] == [{'type': 'text', 'text': 'You are a concise assistant.'}]
    assert [m['role'] for m in b['messages']] == ['user', 'assistant', 'user']
    b = body('anthropic', 'tool_call')[1]
    assert b['tools'][0]['name'] == 'get_weather' and b['tools'][0]['strict'] is True and 'tool_choice' not in b
    b = body('anthropic', 'tool_result')[1]
    replayed = b['messages'][1]['content']
    assert replayed[0]['type'] == 'tool_use' and replayed[0]['id'] == prior_tool_call('anthropic').tool_calls[0].id
    assert b['messages'][2]['content'][0] == {'type': 'tool_result', 'tool_use_id': replayed[0]['id'],
                                              'content': conformance.WEATHER_RESULT}
    assert body('anthropic', 'json_output')[1]['output_config']['format']['type'] == 'json_schema'
    image = body('anthropic', 'image_input')[1]['messages'][0]['content'][1]
    assert image['type'] == 'image' and image['source']['media_type'] == 'image/png'
    b = body('anthropic', 'cached_prefix')[1]
    assert b['system'][-1]['cache_control'] == {'type': 'ephemeral'} and b['cache_control'] == {'type': 'ephemeral'}
    assert body('anthropic', 'output_limit')[1]['max_tokens'] == 24


def test_openai_requests_follow_the_responses_api():
    request, b = body('openai', 'plain')
    assert str(request.url) == 'https://api.openai.com/v1/responses'
    assert request.headers['authorization'].startswith('Bearer ')
    assert b['store'] is False and b['reasoning'] == {'effort': 'low'} and b['max_output_tokens'] == 2048
    assert body('openai', 'stream')[1]['stream'] is True
    b = body('openai', 'conversation')[1]
    assert b['input'][0]['role'] == 'developer' and 'instructions' not in b
    assert b['input'][2] == {'role': 'assistant', 'content': [{'type': 'output_text', 'text': 'Noted: your favourite colour is green.'}]}
    b = body('openai', 'tool_call')[1]
    assert b['tools'][0] == {'type': 'function', 'name': 'get_weather', 'description': 'Current weather for a city.',
                             'parameters': dict(conformance.WEATHER.parameters), 'strict': True}
    assert b['include'] == ['reasoning.encrypted_content']
    b = body('openai', 'tool_result')[1]
    kinds = [i.get('type', i.get('role')) for i in b['input']]
    assert kinds == ['developer', 'user', 'reasoning', 'function_call', 'function_call_output']
    assert b['input'][2]['encrypted_content'] and b['input'][4]['call_id'] == b['input'][3]['call_id']
    fmt = body('openai', 'json_output')[1]['text']['format']
    assert fmt['type'] == 'json_schema' and fmt['strict'] is True and fmt['name'] == 'city_facts'
    image = body('openai', 'image_input')[1]['input'][0]['content'][1]
    assert image['type'] == 'input_image' and image['image_url'].startswith('data:image/png;base64,')
    b = body('openai', 'cached_prefix')[1]
    assert b['input'][0]['content'][-1]['prompt_cache_breakpoint'] == {'mode': 'explicit'}
    assert b['prompt_cache_options'] == {'mode': 'implicit'}


def test_google_requests_follow_generate_content():
    request, b = body('google', 'plain')
    assert str(request.url) == 'https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash:generateContent'
    assert request.headers['x-goog-api-key'] and 'key=' not in str(request.url)
    assert b['generationConfig'] == {'maxOutputTokens': 2048, 'thinkingConfig': {'thinkingLevel': 'LOW'}}
    request, _ = body('google', 'stream')
    assert str(request.url).endswith(':streamGenerateContent?alt=sse')
    b = body('google', 'conversation')[1]
    assert b['systemInstruction'] == {'parts': [{'text': 'You are a concise assistant.'}]}
    assert [c['role'] for c in b['contents']] == ['user', 'model', 'user']
    b = body('google', 'tool_call')[1]
    assert b['tools'][0]['functionDeclarations'][0]['parametersJsonSchema'] == dict(conformance.WEATHER.parameters)
    b = body('google', 'tool_result')[1]
    assert b['contents'][1]['parts'][0]['thoughtSignature']                 # replayed exactly
    response = b['contents'][2]['parts'][0]['functionResponse']
    assert response['name'] == 'get_weather' and response['response']['result']['temperature'] == 21
    config = body('google', 'json_output')[1]['generationConfig']
    assert config['responseMimeType'] == 'application/json' and config['responseJsonSchema']['required']
    assert body('google', 'image_input')[1]['contents'][0]['parts'][1]['inlineData']['mimeType'] == 'image/png'
    assert body('google', 'output_limit')[1]['generationConfig']['maxOutputTokens'] == 24


@pytest.mark.parametrize('provider', PROVIDERS)
def test_history_from_another_provider_is_rendered_without_its_native_content(provider):
    """A conversation can move between providers: native thinking/signatures stay with their provider."""
    for source in PROVIDERS:
        prior = prior_tool_call(source)
        request = conformance.BY_NAME['tool_result'].build(MODELS[provider], prior)
        capture = Capture(lambda r: answer(provider, 'tool_result'))
        resp, _ = run(call(request, capture))
        sent = capture.bodies[0]
        text = json.dumps(sent)
        call_id = prior.tool_calls[0].id
        if source != provider:
            assert '"caller"' not in text and 'gAAAAA' not in text           # no Claude or OpenAI native parts
            assert not [i for i in sent.get('input', ()) if i.get('type') == 'reasoning']
            assert all(p.get('thoughtSignature') in (None, 'skip_thought_signature_validator')
                       for c in sent.get('contents', ()) for p in c['parts'])
            if provider == 'google':
                assert 'skip_thought_signature_validator' in text and call_id not in text
            else:
                assert call_id in text
        assert '21' in open_for_test(resp.text)


def test_unsupported_features_are_refused_before_any_call():
    capture = Capture(lambda r: pytest.fail('nothing may be sent'))
    request = conformance.BY_NAME['tool_call'].build('claude-opus-5-5', None)
    for change in ({'tool_choice': 'required'}, {'tool_choice': 'get_weather'}):
        with pytest.raises(ai.UnsupportedFeatureError):
            run(call(ai.Request(**{**request.__dict__, **change}), capture))
    with pytest.raises(ai.UnsupportedFeatureError):
        run(call(ai.Request(model='gemini-4-argon', messages=(ai.Message.user('hi'),), effort='xhigh'), capture))
    with pytest.raises(ai.BadRequestError):
        run(call(ai.Request(model='gpt-6-luna', messages=(ai.Message.assistant('hi'),)), capture))
    with pytest.raises(ai.NotConfiguredError):
        run(call(ai.Request(model='mystery-model-1', messages=(ai.Message.user('hi'),)), capture))
    assert capture.requests == []


def test_forced_tool_choice_where_the_provider_supports_it():
    for provider, expected in (('openai', 'required'), ('google', {'functionCallingConfig': {'mode': 'ANY'}})):
        request = conformance.BY_NAME['tool_call'].build(MODELS[provider], None)
        capture = Capture(lambda r, p=provider: answer(p, 'tool_call'))
        run(call(ai.Request(**{**request.__dict__, 'tool_choice': 'required'}), capture))
        sent = capture.bodies[0]
        assert (sent['tool_choice'] if provider == 'openai' else sent['toolConfig']) == expected


def test_a_model_newer_than_the_catalog_still_works_by_its_provider_prefix():
    request = ai.Request(model='claude-future-9', messages=(ai.Message.user('hi'),), max_output_tokens=50)
    capture = Capture(lambda r: answer('anthropic', 'plain'))
    resp, _ = run(call(request, capture))
    assert resp.provider == 'anthropic' and resp.cost_usd is None and 'thinking' not in capture.bodies[0]
