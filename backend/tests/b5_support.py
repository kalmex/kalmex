"""Shared record, pricing and frame fixtures."""
from __future__ import annotations


import asyncio
import importlib
import json
import time
import uuid

from pathlib import Path

import pytest

from services.brain.record import RecordRefused

from tests.memory_record import MemoryRecord


BACKEND = Path(__file__).resolve().parents[1]

ROOT = BACKEND.parent

BROKEN_TEXT = 'cut off'                             # a reply no rule accepts: text cut by a refusal stop (max_tokens

def feature(module: str, *attrs: str):
    """The B5 code a test needs; a clear failure (not an error) while it is missing."""
    try:
        mod = importlib.import_module(module)
    except ImportError as exc:
        pytest.fail(f'feature missing: {module} ({exc})')
    for a in attrs:
        if not hasattr(mod, a):
            pytest.fail(f'feature missing: {module}.{a}')
    return mod

def need(obj, name: str):
    """A seam on an existing object (MemoryRecord, the role, the snapshot store) that a piece adds; a clear failure
    (not an error) while it is missing."""
    if not hasattr(obj, name):
        pytest.fail(f'feature missing: {type(obj).__name__}.{name}')
    return getattr(obj, name)

def en(key: str, **values) -> str:
    data = json.loads((BACKEND / 'services' / 'brain' / 'data' / 'en.json').read_text(encoding='utf-8'))
    for part in key.split('.'):
        data = data.get(part, {}) if isinstance(data, dict) else {}
    if not isinstance(data, str):
        pytest.fail(f'feature missing: en.json key {key}')
    return data.format(**values) if values else data

class Ledger:
    """The usage ledger as the role sees it (the paid-call protocol of CONTRACT 18.13, applied to every paid call of
    the conversation: DESIGN I15). `delay`: seconds each call takes (a timed fake for I1). `plant`: one fault on one
    method: {'method': 'reserve' | 'settle', 'mode': 'fails' | 'lost'}."""

    def __init__(self, refuse: bool = False, delay: float = 0.0, plant: dict | None = None):
        self.rows: dict[str, dict] = {}
        self.refuse, self.delay, self.plant = refuse, delay, plant
        self.log: list[tuple] = []

    def _fault(self, method):
        if self.plant and self.plant['method'] == method and not self.plant.get('fired'):
            self.plant['fired'] = True
            return self.plant['mode']
        return None

    def reserve(self, call_id, *, tag, feature, usd, model=None):
        time.sleep(self.delay)
        self.log.append(('reserve', call_id, time.monotonic()))
        if self.refuse:
            raise RecordRefused('state', 'month_budget')
        fault = self._fault('reserve')
        if fault == 'fails':
            raise RecordRefused('retry', 'planted transient')
        self.rows.setdefault(call_id, {'tag': tag, 'feature': feature, 'reserved': usd, 'status': 'reserved',
                                       'model': model})
        if fault == 'lost':
            raise RecordRefused('retry', 'planted: reserved, answer lost')
        return dict(self.rows[call_id])

    def top_up(self, call_id, *, tag, feature, usd, model=None):
        row = self.rows[call_id]
        self.reserve(call_id, tag=tag, feature=feature, usd=usd, model=model)
        row['reserved'] = max(row['reserved'], usd)

    def settle(self, call_id, *, usd, basis='measured', units=None, request_ref=''):
        self.log.append(('settle', call_id, time.monotonic()))
        fault = self._fault('settle')
        if fault == 'fails':
            raise RecordRefused('retry', 'planted transient')
        r = self.rows[call_id]
        if r['status'] == 'reserved':
            r.update(status='settled', usd=usd, basis=basis, units=units)

    def release(self, call_id):
        self.log.append(('release', call_id, time.monotonic()))
        r = self.rows.get(call_id)
        if r and r['status'] == 'reserved':
            r.update(status='released', usd=0.0)

ROWS = [  # the ability list of a fake business with every status
    {'key': 'web_search', 'label': 'Search the web', 'status': 'yes', 'tools': ['web_search'], 'time_class': 'quick'},
    {'key': 'draft_message', 'label': 'Draft a message', 'status': 'yes', 'tools': ['draft_message'], 'time_class': 'quick'},
    {'key': 'send_email', 'label': 'Send an e-mail', 'status': 'needs_connection', 'tools': ['send_email'], 'time_class': 'quick'},
    {'key': 'schedule_post', 'label': 'Post on social media', 'status': 'switched_off', 'tools': ['schedule_post'], 'time_class': 'quick'},
    {'key': 'make_video', 'label': 'Make a video', 'status': 'not_in_plan', 'tools': ['create_video'], 'time_class': 'long'},
    {'key': 'make_picture', 'label': 'Make a picture', 'status': 'planned', 'tools': ['create_image'], 'time_class': 'quick'},
    {'key': 'move_money', 'label': 'Move money', 'status': 'never', 'tools': [], 'time_class': 'instant'},
    {'key': 'stop_work', 'label': 'Stop work', 'status': 'yes', 'tools': [], 'time_class': 'instant'},
]

def run(coro, seconds=60):
    try:
        return asyncio.run(asyncio.wait_for(coro, seconds))
    except asyncio.TimeoutError:
        pytest.fail(f'the request did not end within {seconds} s')

def contiguous(frames) -> bool:
    """Offsets of one attempt start at 0 and each frame starts where the last ended (M8, I3)."""
    by: dict = {}
    for f in frames:
        if 'text' in f:
            by.setdefault((f['part'], f.get('attempt', 0)), []).append(f)
    for got in by.values():
        at = 0
        for f in got:
            if f['at'] != at:
                return False
            at += len(f['text'])
    return True

SAY = 'Hello there. This is a short answer of two sentences.'

def _running(record: MemoryRecord, title: str, state='running', clean=False) -> str:
    rid = str(uuid.uuid4())
    record.begin(rid, f'do {title}')
    # CONTRACT 18.49 O3 (the one authorized setup change): the i7 tests write their items on a clean turn
    got = record.outcome(rid, {'outcome': 'delegate', 'basis': 'knowledge', 'ack': 'On it.',
                               'work': {'kind': 'long', 'title': title, 'brief': title},
                               **({'routing': {'tainted': False}} if clean else {})})
    record.work_update(got['work_item_id'], {'state': 'planning'})
    if state == 'running':
        record.work_update(got['work_item_id'], {'state': 'running'})
    return got['work_item_id']

STOPPING = 'Stopping it now.'

FAST = {'begin': 0.2, 'first_token': 0.3, 'whole': 1.0, 'instant': 0.2, 'commit': 0.5, 'beat': 0.1}
