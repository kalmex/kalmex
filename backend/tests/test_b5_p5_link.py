"""S18 - B5, piece P5, rebuilt from the design review: the Python half of "the call
is born whole". Offline: no model, no provider, no network; every database is a fake.

  acceptance 2 (Python half): the server's client sends only the call id to the open and the close, never a ledger id,
               a reservation id or a tag, and always opens whole
  the month: the open's 53400 `month_budget` is the existing month refusal, nothing written, nothing sent
  metered.call and the meter: no separate ledger write; the meter settles the open's own row
  N5: a nested `within` never lengthens the outer read
  C3: a think or quick item's opens carry the engine's routing; a long item's do not
"""
from __future__ import annotations

from tests.work_items import WORK_MODELS  # noqa: E402,F401

import asyncio
import json
import time
from types import SimpleNamespace

import httpx
import pytest

from services.brain import paid_call


class _Rpc:
    """WorkDb.rpc recorded: every database function the server's client asks, with its named arguments."""

    def __init__(self, raise_on=None):
        self.calls, self.raise_on = [], raise_on

    def __call__(self, db, fn, **params):
        self.calls.append((fn, dict(params)))
        if self.raise_on and fn == self.raise_on[0]:
            raise self.raise_on[1]
        if fn == 'kalmex_work_reserve_v2':
            return {'reservation_id': 'res-1', 'amount_usd': 0.1, 'h_now': 0, 'estimate_usd': 0.1,
                    'input_estimate_usd': 0.05, 'ledger': {'outcome': 'reserved', 'cap': 150, 'spent': 1}}
        return {'cost_usd': 0.05}


def test_n5_a_nested_within_never_lengthens_the_outer_read(monkeypatch):
    """N5 (check 2): `within(5)` inside a read with nothing left gave LANDED_SECONDS again. Now the inner end is the
    smaller of its own and the outer one: a write inside waits only what remains of the outer read."""
    monkeypatch.setattr(paid_call, 'LANDED_SECONDS', 5.0)
    with paid_call.within(0.2):
        time.sleep(0.25)
        with paid_call.within(5):
            assert paid_call._limit(None) == 0.0
        with paid_call.within(0.05):
            assert paid_call._limit(None) == 0.0
    with paid_call.within(1.0):
        with paid_call.within(0.3):
            assert 0.0 < paid_call._limit(None) <= 0.3
        assert 0.3 < paid_call._limit(None) <= 1.0
    assert paid_call._limit(None) == 5.0
