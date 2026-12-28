"""Cache lifetime on the shared provider adapter."""
from __future__ import annotations


REFERENCE = 'claude-opus-5-5'


def test_the_stable_prefix_is_cached_for_an_hour_and_the_conversation_for_five_minutes():
    from services.ai.anthropic_adapter import AnthropicAdapter
    from services.ai.types import Message, Request, Tool
    adapter = AnthropicAdapter.__new__(AnthropicAdapter)
    adapter.config = {'api_version': 'x'}
    adapter._key = 'test-only'
    adapter.base_url = 'https://provider.invalid'
    req = Request(model=REFERENCE, messages=[Message.user('Hi')], system='rules', tools=[Tool('t', 'd', {'type': 'object'})],
                  cache=True, stable_cache_ttl='long')
    from services.ai.catalog import model_info
    _, _, body = adapter.build(req, model_info(REFERENCE), stream=False)
    assert body['system'][-1]['cache_control'] == {'type': 'ephemeral', 'ttl': '1h'}
    assert body['cache_control'] == {'type': 'ephemeral'}, 'the growing conversation keeps the short lifetime'
