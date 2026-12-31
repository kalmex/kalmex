"""The short test of a local model: one that thought until its limit and brought no word is asked once more, never judged by it."""
import asyncio
from types import SimpleNamespace

import pytest

from routers import ai_models
from services.ai import local_guide, local_models

RIGHT = "17\nPlease come and meet us at 10:30."


@pytest.mark.parametrize('replies, asked, explains', [(['', RIGHT], 2, True), ([RIGHT], 1, True), (['', ''], 2, False), (['Screen 17.\nNo.'], 1, False)])
def test_a_silent_reply_is_asked_once_more(monkeypatch, replies, asked, explains):
    seen = SimpleNamespace(reachable=True, locked=False, lists=lambda m: True, digest=lambda m: 'd', runtime='ollama', thinks=lambda m: True)
    setup = SimpleNamespace(model='local:qwen3.5:9b', address='http://127.0.0.1:11434/v1', allowed=True)
    left, kept = list(replies), []

    async def test(*_, **__):
        return {'reply': left.pop(0), 'seconds': 1.0}
    for name, value in {'setup_of': lambda ws: setup, 'requesting_person': lambda: 'p', 'self_hosted': lambda: True, 'facts': lambda *a, **k: seen, 'test': test}.items():
        monkeypatch.setattr(local_models, name, value)
    monkeypatch.setattr(local_guide, 'save_measurement', lambda ready, got: kept.append(got))
    asyncio.run(ai_models.local_test(workspace='w'))
    assert len(replies) - len(left) == asked and kept[0]['explain'] is explains
