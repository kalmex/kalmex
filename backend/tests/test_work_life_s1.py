"""S18 - WORK-HANDOFF-S1: one work life, the engine's part (codex WORK-HANDOFF-S1.md design points 2 to 4; acceptance
1 and 2; plants P2 and P4). The engine on fakes: a scripted paid call, a database that records every answer the
engine tries to write, the real lease and ticker. No model, no database, no outside service.

  P2  the call returned after the stop flag was seen (the cut lost the race): no result write is ATTEMPTED, the
      stopped answer is written (the engine's look at the flags after the call and before the answer)
  P4  Stop in this process cuts the paid call in flight at once: the run ends stopped within 1 s of the cut
      the ticker's beat carries a stop from another process and cuts the call within one beat
      work.signal_stop from another thread (the stop route's) reaches the engine registered in this process
      the stopped answer is "Stopped." and what was finished, from the words files: no closing round, no model words
      a stop flag set after the engine's last look: the database's refusal (55000 hint stopped) ends it stopped
"""
from __future__ import annotations

from tests.work_items import WORK_MODELS  # noqa: E402,F401

import asyncio
import threading
import time
from types import SimpleNamespace

import pytest


def response(words='', calls=()):
    # the client's own answer type: its words arrive sealed, as from a provider (a plain string here let
    # `str(response.text)` pass every test and stop every real work)
    from services.ai import Message, Response, Text, ToolCall, Usage
    calls = tuple(ToolCall(f'c{i}', n, {'commitments': [], **a} if n in ('draft_message', 'send_email') else dict(a))
                  for i, (n, a) in enumerate(calls))
    return Response('anthropic', 'm', 'm', 'id', words, calls, None, 'tool_calls' if calls else 'stop',
                    Usage(output_tokens=10), Message('assistant', ((Text(words),) if words else ()) + calls))


async def passes(text):
    """The work's truth check, releasing the words as they are (the attempt to write them is what is watched)."""
    from services.agent.release import ReleasedText
    from services.ai.sealed import open_for_test
    from services.agent.evidence.ladder import Step
    return ReleasedText(open_for_test(text)), [], Step()


def test_the_beat_is_five_seconds_so_another_process_stops_within_five():
    from services.brain import estimate
    assert float(estimate.data()['beat_seconds']) <= 5 < float(estimate.data()['lease_seconds'])
