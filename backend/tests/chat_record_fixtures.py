"""Shared record, pricing and frame fixtures."""
from __future__ import annotations

import asyncio
import importlib
import time

import pytest

from services.brain.record import RecordRefused
from tests.memory_record import MemoryRecord

def feature(module: str, *attrs: str):
    """The code a test needs; a clear failure (not an error) while it is missing."""
    try:
        mod = importlib.import_module(module)
    except ImportError as exc:
        pytest.fail(f'feature missing: {module} ({exc})')
    for a in attrs:
        if not hasattr(mod, a):
            pytest.fail(f'feature missing: {module}.{a}')
    return mod


def commit(record: MemoryRecord, rid: str, outcome: dict) -> dict:
    """The outcome of a request as its writer commits it: under the lease the begin trip gave."""
    r = record.request(rid)
    lease = record.front_begin(rid, r['message'], r['origin'], r['origin_ref'], holder='test')['lease']
    return record.outcome(rid, outcome, lease)


class Ledger:
    """The usage ledger as the role sees it (the paid-call protocol, applied to every paid call of
    the conversation). `delay`: seconds each call takes (a timed fake). `plant`: one fault on one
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


def run(coro, seconds=60):
    try:
        return asyncio.run(asyncio.wait_for(coro, seconds))
    except asyncio.TimeoutError:
        pytest.fail(f'the request did not end within {seconds} s')
