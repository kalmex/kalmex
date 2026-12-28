"""Owner feedback item 48 (S10b): when the AI provider refuses requests for now (a rate or spending limit), the
adapters name it a pause, and the history
says one plain sentence that the provider paused requests, never "This reply did not finish".

S111: the hand-over tests of the imported product's chat path (services/main_brain_provider.py) went with it.
"""
from __future__ import annotations

import asyncio
import json

from services.conversation_errors import failure_details


USAGE_LIMIT = {'type': 'error', 'error': {'type': 'invalid_request_error', 'message':
               'You have reached your specified API usage limits. You will regain access on 2026-11-01 at 00:00 UTC.'},
               'request_id': 'req_fake'}


def test_the_adapters_classify_the_usage_limit_by_its_words():
    from services.ai.anthropic_adapter import AnthropicAdapter
    from services.ai.errors import QuotaExceededError
    from services.ai.openai_adapter import OpenAIAdapter
    from services.conversation_errors import typed_pause
    err = AnthropicAdapter.__new__(AnthropicAdapter)
    err.provider = 'anthropic'
    err.secrets = lambda: ()
    got = err.classify(400, {}, USAGE_LIMIT)
    assert isinstance(got, QuotaExceededError) and got.retry_after is not None
    assert failure_details(got)['failure_code'] == 'provider_paused'
    assert typed_pause(got).resume_at == '2026-11-01T00:00:00+00:00'
    o = OpenAIAdapter.__new__(OpenAIAdapter)
    o.provider = 'openai'
    o.secrets = lambda: ()
    spent = o.classify(400, {}, {'error': {'type': 'invalid_request_error', 'code': 'billing_hard_limit_reached',
                                           'message': 'Billing hard limit has been reached'}})
    assert isinstance(spent, QuotaExceededError)
    assert not isinstance(o.classify(400, {}, {'error': {'type': 'invalid_request_error', 'message': 'bad field'}}),
                          QuotaExceededError)


def test_the_history_shows_the_sentence_not_did_not_finish():
    from services.chat_history import messages_of
    turn = {'id': 't1', 'author_id': 'me', 'message': 'hi', 'reply': 'The AI provider has paused requests for a while; '
            'Kalmex can answer again in about 2 minutes.', 'status': 'failed', 'metrics': {'failure_code': 'provider_paused'},
            'created_at': '2026-10-30T10:00:00Z'}
    out = messages_of(turn, 'me', True)
    assert out[1]['failure_code'] == 'provider_paused' and 'paused requests' in out[1]['content']
