"""S18.322 WORK-CHANGE-REACHES: a change the person gives to running work really reaches it.

Why it failed: the work engine read the person's notes once, when it built its first message. A note sent later was
saved, the chat said "Done. I passed that on to the work.", and none of the next model calls held it (run of 12 Dec:
0 of 6). The class: a fact about running work that is read once at the start and changes while the work runs.

The general feature: before every paid call the engine looks at what changed for this work since its last call (notes
today), gives each change to the model exactly once, and the person is told only what is true.

The engine, its loop, its checkpoint writer (sealed, the real vault codec), its answer and its truth scope are the
real ones. The model's rounds are written here and every request the engine makes is kept (the real model and the real
database are run in db/tests/test_work_change_reaches_db.py and by the orchestrator).
"""
from __future__ import annotations

import asyncio
import json

import pytest

from services.ai import ToolCall, ToolResult
from services.brain.words import words

NOTE = 'Make it for 20 people instead.'
OTHER = 'Only the ones in Israel.'


@pytest.fixture(autouse=True)
def vault_key(monkeypatch):
    from services import vault
    monkeypatch.setattr(vault, 'key_ring', lambda: (vault.MasterKey('test', bytes(32)),))


def plain(value):
    from services.ai.sealed import ModelText, open_for_test
    return open_for_test(value) if isinstance(value, ModelText) else value


class Crash(BaseException):
    """The worker process died (not an error the engine could catch and handle)."""


async def _noop(*_a, **_k):
    return None


def held(request, text) -> int:
    """How many times the person's words are in the messages of a request (in the opening or as a change)."""
    return json.dumps([[plain(getattr(p, 'text', None) or getattr(p, 'content', '')) for p in m.parts]
                       for m in request.messages], ensure_ascii=False).count(text)


def adjacent(request) -> bool:
    """Every tool call of the model is answered by the very next message, its results first: nothing between."""
    messages = list(request.messages)
    for i, m in enumerate(messages):
        calls = [p for p in m.parts if isinstance(p, ToolCall)]
        if not calls:
            continue
        if i + 1 >= len(messages) or messages[i + 1].role != 'user':
            return False
        results = [p for p in messages[i + 1].parts if isinstance(p, ToolResult)]
        if [r.call_id for r in results] != [c.id for c in calls] or not all(
                isinstance(p, ToolResult) for p in messages[i + 1].parts[:len(results)]):
            return False
    return True


def run(e):
    return asyncio.run(e._run())


def answer_text(db) -> str:
    return str(db.answers[-1]['text'])


def three_tool_rounds(final='The open day plan is ready.'):
    return [('', [('read_one', {})]), ('', [('read_two', {})]), ('', [('read_three', {})]), (final, [])]


# ------------------------------------------------------------------ 1. a note reaches every later call, once


# ------------------------------------------------------------------ 2. who may change a work


# ------------------------------------------------------------------ 3. a note with the final answer


# ------------------------------------------------------------------ 4. stop, pause, crash


# ------------------------------------------------------------------ 5. what the card and the chat say


def test_the_chat_says_it_will_pass_it_on_and_never_that_it_did():
    line = words('chat.control.steered')
    assert line == "I'll pass it on."
    assert 'Done' not in line and 'passed' not in line


# ------------------------------------------------------------------ 6. what the note can and cannot do


# ------------------------------------------------------------------ 7. an approved action is asked again after a change


# ------------------------------------------------------------------ 8. money
