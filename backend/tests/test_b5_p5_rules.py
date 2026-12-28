"""S18 - B5, piece P5: the rows of docs/evidence/b5/P5-DESIGN.md that need no database (R4 landed's own limit, R5 the
read limit, R6 a dict inside a tool argument, R7 the masker), one test per row the carried tests
(test_b5_p5_carried.py) do not already hold. Offline: no model, no provider, no network; every database is a fake.
"""
from __future__ import annotations

from tests.work_items import WORK_MODELS  # noqa: E402,F401

import asyncio
import threading
from types import SimpleNamespace

import pytest

from services.brain import paid_call


# ------------------------------------------------------------------ R4: landed's own limit, every mode

def _run(coro):
    return asyncio.run(coro)


def test_r4_landed_returns_a_write_that_lands_and_raises_one_that_fails():
    async def ok():
        return await paid_call.landed(asyncio.to_thread(lambda: 'landed'))

    async def bad():
        def fail():
            raise ValueError('the write failed')
        return await paid_call.landed(asyncio.to_thread(fail))
    assert _run(ok()) == 'landed'
    with pytest.raises(ValueError):
        _run(bad())


def test_r4_a_cancel_during_a_write_waits_for_it_then_is_raised(monkeypatch):
    """cancel during, the write lands inside the limit: the write is not cut (it landed), then the cancel."""
    monkeypatch.setattr(paid_call, 'LANDED_SECONDS', 5.0)
    started, release = threading.Event(), threading.Event()
    events = []

    def write():
        started.set()
        assert release.wait(30)
        events.append('landed')

    async def go():
        task = asyncio.create_task(paid_call.landed(asyncio.to_thread(write)))
        try:
            assert await asyncio.to_thread(started.wait, 30)
            task.cancel()
            await asyncio.sleep(0)  # let landed handle cancellation while the write is blocked
            assert not task.done()
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        events.append('cancelled')

    _run(go())
    assert events == ['landed', 'cancelled']


@pytest.fixture
def write_deadlines(monkeypatch):
    # Advance only landed's clock, leaving the event loop and worker threads real.
    now = 0.0
    waits = []
    started = asyncio.Event()
    real_wait = asyncio.wait

    async def wait(tasks, *, timeout):
        nonlocal now
        waits.append(timeout)
        if len(waits) == 1 and not started.is_set():
            started.set()
            await asyncio.sleep(0)
        now += timeout
        return await real_wait(tasks, timeout=0)

    monkeypatch.setattr(paid_call, 'asyncio', SimpleNamespace(
        get_running_loop=lambda: SimpleNamespace(time=lambda: now), ensure_future=asyncio.ensure_future,
        wait=wait, CancelledError=asyncio.CancelledError))
    return started, waits


def test_r4_a_cancel_during_a_write_that_never_lands_ends_at_the_limit(monkeypatch, write_deadlines):
    monkeypatch.setattr(paid_call, 'LANDED_SECONDS', 0.3)
    started, waits = write_deadlines

    async def go():
        write = asyncio.get_running_loop().create_future()
        task = asyncio.create_task(paid_call.landed(write))
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not write.done()
        write.set_result(None)

    _run(go())
    assert waits == [0.3, 0.3]


def test_r4_an_end_step_past_its_limit_is_logged_not_raised(monkeypatch, write_deadlines, caplog):
    monkeypatch.setattr(paid_call, 'LANDED_SECONDS', 0.2)
    _, waits = write_deadlines

    async def go():
        write = asyncio.get_running_loop().create_future()
        assert await paid_call.landed(write, end=True) is None
        assert not write.done()
        write.set_result(None)

    _run(go())
    assert waits == [0.2]
    assert 'end step did not land' in caplog.text


def test_r4_the_limit_is_read_at_each_call_and_a_caller_may_only_shorten_it(monkeypatch, write_deadlines):
    _, waits = write_deadlines

    async def timed(**kw):
        write = asyncio.get_running_loop().create_future()
        with pytest.raises(paid_call.WriteNotLanded):
            await paid_call.landed(write, **kw)
        assert not write.done()
        write.set_result(None)

    monkeypatch.setattr(paid_call, 'LANDED_SECONDS', 0.2)
    _run(timed())
    _run(timed(seconds=30))
    monkeypatch.setattr(paid_call, 'LANDED_SECONDS', 5.0)
    _run(timed(seconds=0.2))
    assert waits == pytest.approx([0.2] * 3)
    assert paid_call.LANDED_SECONDS == 5.0 and issubclass(paid_call.WriteNotLanded, TimeoutError)


class _SettleHangs:
    """A work database whose reserve answers and whose end step (the settle) never answers."""
    ws = 'ws-p5'

    def __init__(self):
        self.go = threading.Event()
        self.calls = []

    def open_call(self, wid, lease, call_id, call):
        self.calls.append(('reserve', call_id))
        return {'reservation_id': 'res-1', 'amount_usd': 0.1, 'h_now': 0, 'estimate_usd': 0.1}

    def close_call(self, wid, lease, call_id, sent, reason=''):
        self.calls.append(('settle', call_id, sent))
        self.go.wait(6.0)
        return {}


# ------------------------------------------------------------------ R5: the read limit


# ------------------------------------------------------------------ R6: a dict inside a tool argument

def test_r6_tool_arguments_are_text_on_every_wire():
    from services.brain.spend import unseen_parts
    doc = {'type': 'document', 'name': 'tenders.pdf', 'pages': 300}
    anthropic = {'messages': [{'role': 'assistant', 'content': [
        {'type': 'tool_use', 'id': 't1', 'name': 'read_document', 'input': {'file': doc}},
        {'type': 'server_tool_use', 'id': 't2', 'name': 'web_search', 'input': {'file': {'type': 'file', 'file_id': 'f'}}}]}]}
    google = {'contents': [{'role': 'model', 'parts': [{'functionCall': {'name': 'read', 'args': {
        'file': doc, 'inline_data': {'mime_type': 'application/pdf', 'data': 'JVBERi0='}}}}]}]}
    for body in (anthropic, google):
        _stripped, parts = unseen_parts(body)
        assert parts == {'pictures': 0, 'pages': 0, 'whole': False}, (body, parts)


def test_r6_real_parts_in_a_message_or_a_tool_result_still_count():
    from services.brain.spend import unseen_parts
    picture = {'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/png', 'data': 'AAAA'}}
    by_reference = {'type': 'document', 'source': {'type': 'file', 'file_id': 'file_1'}}
    body = {'messages': [
        {'role': 'user', 'content': [picture]},
        {'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': 't1', 'content': [by_reference]}]}]}
    _stripped, parts = unseen_parts(body)
    assert parts['pictures'] == 1 and parts['whole'] is True, parts
