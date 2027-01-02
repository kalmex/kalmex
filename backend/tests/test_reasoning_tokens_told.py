"""The log line of a call says how much of its answer was reasoning, and the catalogue what was measured of a model's."""
import asyncio
import logging

from services.ai import Message, Request, catalog, client


def test_the_ok_log_line_tells_the_reasoning_tokens(caplog):
    request = Request(model='gemini-4-hydrogen', messages=[Message.user('x')])
    adapter, info = client.prepare(request, key='test')
    data = {'responseId': 'g1', 'candidates': [{'content': {'role': 'model', 'parts': [{'text': 'Hi'}]}, 'finishReason': 'MAX_TOKENS'}],
            'usageMetadata': {'promptTokenCount': 100, 'candidatesTokenCount': 4000, 'thoughtsTokenCount': 321}}
    got = adapter.parse(data, request, info)
    with caplog.at_level(logging.INFO, logger='kalmex.ai'):
        async def go():
            return client._finalise(got, request, attempts=1, request_id='x', started=0.0, first_token=None)
        asyncio.run(go())
    assert 'reasoning=321' in caplog.text


def test_the_note_of_gemini_4_carbon_says_only_what_was_measured():
    assert catalog.default().entry('gemini-4-carbon')['kind_effort_about'] == (
        "15 Dec 2026: at high a job's call reached the 4,000 limit with no words")
