"""S18 - B5, piece P5, fix round 1 (checks/verify-b5-p5 S4, S5, S7, S8 and R1's Python paths): offline, no model, no
provider, no network; every database is a fake.
"""
from __future__ import annotations

from tests.work_items import WORK_MODELS  # noqa: E402,F401

import asyncio
import json
import math
import threading
import time
from types import SimpleNamespace

import httpx
import pytest

from services.brain import paid_call


def _run(coro):
    return asyncio.run(coro)


# ------------------------------------------------------------------ R1: the Python paths send only their own ids


def _side_call(paid):
    """What the meter hands the work hook: its call (here the fields the hook reads)."""
    return SimpleNamespace(paid=paid, provider='anthropic', model='claude-opus-5-5', estimates=lambda: (0.2, 0.05),
                           web_search=lambda: False)


# ------------------------------------------------------------------ S7: every limit a caller can pass

@pytest.mark.parametrize('seconds', [None, 1000, math.inf, math.nan, 0, -1, -math.inf, 'x'])
def test_s7_a_limit_that_is_not_a_finite_positive_number_falls_back_to_landed_seconds(monkeypatch, seconds):
    """landed(seconds=...) with no limit, a longer one, infinity, NaN, zero, a negative or a non-number: the wait is
    LANDED_SECONDS, never longer and never none (P5-DESIGN R4, the limit table)."""
    monkeypatch.setattr(paid_call, 'LANDED_SECONDS', 0.3)
    go_on = threading.Event()

    async def go():
        t0 = time.monotonic()
        try:
            await paid_call.landed(asyncio.to_thread(go_on.wait, 6.0), seconds=seconds)
            out = 'returned'
        except paid_call.WriteNotLanded:
            out = 'limit'
        finally:
            go_on.set()
        return out, time.monotonic() - t0
    out, took = _run(go())
    assert out == 'limit' and 0.25 <= took < 2.0, (seconds, out, took)


def test_s7_a_shorter_finite_limit_is_kept():
    async def go():
        go_on = threading.Event()
        t0 = time.monotonic()
        try:
            await paid_call.landed(asyncio.to_thread(go_on.wait, 6.0), seconds=0.2)
        except paid_call.WriteNotLanded:
            pass
        finally:
            go_on.set()
        return time.monotonic() - t0
    assert _run(go()) < 1.5


# ------------------------------------------------------------------ S4: a read ends at its limit, a paid write inside


def test_s4_outside_a_read_a_paid_write_keeps_landed_seconds(monkeypatch):
    """The read's bound is scoped to the read: after it, a write waits LANDED_SECONDS again."""
    monkeypatch.setattr(paid_call, 'LANDED_SECONDS', 0.4)

    async def go():
        with paid_call.within(0.05):
            pass
        go_on = threading.Event()
        t0 = time.monotonic()
        try:
            await paid_call.landed(asyncio.to_thread(go_on.wait, 6.0))
        except paid_call.WriteNotLanded:
            pass
        finally:
            go_on.set()
        return time.monotonic() - t0
    assert 0.35 <= _run(go()) < 2.0


# ------------------------------------------------------------------ S5: the earlier engine's claim, looked up in time


# ------------------------------------------------------------------ S8: every tool-use wire

def test_s8_a_document_dict_in_any_tool_use_argument_is_text():
    """Probe a96 on `mcp_tool_use` (and any later `*_tool_use` block): its `input` is text the model wrote, never read
    as a part, so a 300-page document dict there reserves the body's bound, not the whole window."""
    from services.brain.spend import unseen_parts
    doc = {'type': 'document', 'name': 'tenders.pdf', 'pages': 300, 'source': {'type': 'file', 'file_id': 'f'}}
    for kind in ('tool_use', 'server_tool_use', 'mcp_tool_use', 'future_tool_use'):
        body = {'messages': [{'role': 'assistant', 'content': [{'type': kind, 'id': 't', 'name': 'n', 'input': {
            'file': doc}}]}]}
        _stripped, parts = unseen_parts(body)
        assert parts == {'pictures': 0, 'pages': 0, 'whole': False}, (kind, parts)
    real = {'messages': [{'role': 'user', 'content': [{'type': 'mcp_tool_result', 'tool_use_id': 't', 'content': [doc]}]}]}
    assert unseen_parts(real)[1]['whole'] is True, 'a document in a tool result is a real part'
