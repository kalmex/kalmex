"""S18 - B5, piece P5, rebuilt from the design review: the paid-call walk of CONTRACT 18.13 item 5 on the new steps
(18.35 amends it: work reserve and ledger reserve are one step, the open). Review 5.1 item 7: for every step (make id,
open, send, provider answer, ledger settle, close, mark) crossed with every mode (fails, cancelled before, cancelled
during, answer lost, engine dies after, two writers, zombie, hangs), both callers (a side call through the transport
meter and the work hook; a model call through metered.call): 18.10 holds, spent = receipt = ledger, nothing stays open,
a never-sent call costs nothing, a sent call with an unknown answer costs its reservation, and healthy work continues
wherever the provider was not asked. B4's walk machinery (its injector, provider fakes and callers) is imported, never
copied; the work's client is B4's walk client with the open and the close (`OpenWalkDb`). No real model, provider or
network.
"""
from __future__ import annotations

import time

import pytest

from db.tests.test_b4_fix1_db import lapse, row
from db.tests.test_b4_fix2_db import running_with, work_ledger
from db.tests.test_b4_fix4_db import money, over, set_budget
from db.tests.test_b4_fix5_db import Inject, answer, ledger_open, rows_of
from db.tests.test_b4_planner_db import take  # noqa: F401
from db.tests.test_b5_p5_carried_db import _measure, own_truth
from db.tests.test_request_record import db, team  # noqa: F401

STEPS = ('make id', 'open', 'send', 'provider answer', 'ledger settle', 'close', 'mark')
MODES = ('fails', 'cancelled before', 'cancelled during', 'answer lost', 'engine dies after', 'two', 'zombie', 'hangs')
_ = None
# (step, mode) -> (seam, when, action); None: not a state of this step (a step with no write has no second writer,
# the provider's own limits bound its wait, a mark is the close's own answer)
PLAN = {
    ('make id', 'fails'): ('id', 'pre', 'raise'), ('make id', 'cancelled before'): ('start', None, 'cancel'),
    ('make id', 'cancelled during'): _, ('make id', 'answer lost'): _, ('make id', 'engine dies after'): ('id', 'post', 'kill'),
    ('make id', 'two'): _, ('make id', 'zombie'): _, ('make id', 'hangs'): _,
    ('open', 'fails'): ('open', 'pre', 'raise'), ('open', 'cancelled before'): ('id', 'post', 'cancel'),
    ('open', 'cancelled during'): ('open', 'pre', 'cancel'), ('open', 'answer lost'): ('open', 'post', 'raise'),
    ('open', 'engine dies after'): ('open', 'post', 'kill'), ('open', 'two'): ('open', 'post', 'two'),
    ('open', 'zombie'): ('open', 'post', 'takeover'), ('open', 'hangs'): ('open', 'pre', 'hang'),
    ('send', 'fails'): ('send', 'pre', 'connect'), ('send', 'cancelled before'): ('open', 'post', 'cancel'),
    ('send', 'cancelled during'): ('send', 'pre', 'cancel'), ('send', 'answer lost'): ('send', 'post', 'readtimeout'),
    ('send', 'engine dies after'): ('send', 'post', 'kill'), ('send', 'two'): _,
    ('send', 'zombie'): ('send', 'pre', 'takeover'), ('send', 'hangs'): _,
    ('provider answer', 'fails'): ('ans', 'start', 'nousage'), ('provider answer', 'cancelled before'): ('send', 'post', 'cancel'),
    ('provider answer', 'cancelled during'): ('ans', 'mid', 'cancel'), ('provider answer', 'answer lost'): ('ans', 'mid', 'cut'),
    ('provider answer', 'engine dies after'): ('lset', 'pre', 'kill'), ('provider answer', 'two'): _,
    ('provider answer', 'zombie'): ('ans', 'mid', 'takeover'), ('provider answer', 'hangs'): _,
    ('ledger settle', 'fails'): ('lset', 'pre', 'raise'), ('ledger settle', 'cancelled before'): ('ans', 'end', 'cancel_soft'),
    ('ledger settle', 'cancelled during'): ('lset', 'pre', 'cancel'), ('ledger settle', 'answer lost'): ('lset', 'post', 'raise'),
    ('ledger settle', 'engine dies after'): ('lset', 'post', 'kill'), ('ledger settle', 'two'): ('lset', 'post', 'two'),
    ('ledger settle', 'zombie'): ('lset', 'pre', 'takeover'), ('ledger settle', 'hangs'): ('lset', 'pre', 'hang'),
    ('close', 'fails'): ('close', 'pre', 'raise'), ('close', 'cancelled before'): ('lset', 'post', 'cancel'),
    ('close', 'cancelled during'): ('close', 'pre', 'cancel'), ('close', 'answer lost'): ('close', 'post', 'raise'),
    ('close', 'engine dies after'): ('close', 'post', 'kill'), ('close', 'two'): ('close', 'post', 'two'),
    ('close', 'zombie'): ('close', 'pre', 'takeover'), ('close', 'hangs'): ('close', 'pre', 'hang'),
    ('mark', 'fails'): ('close', 'post', 'unmark'), ('mark', 'cancelled before'): ('lset', 'post', 'cancel'),
    ('mark', 'cancelled during'): ('close', 'pre', 'cancel'), ('mark', 'answer lost'): ('close', 'post', 'raise'),
    ('mark', 'engine dies after'): ('close', 'post', 'kill'), ('mark', 'two'): _, ('mark', 'zombie'): _, ('mark', 'hangs'): _,
}
CELLS = [(caller, step, mode) for caller in ('tool', 'doing') for step in STEPS for mode in MODES
         if PLAN[(step, mode)] is not None]
# charged at its reservation although it may not have been sent, by design: the open wrote the call's row and no
# process is left to say whether it went out; and a model call whose adapter failed counts as asked
CHARGED_UNSENT = {('tool', 'open', 'engine dies after'), ('doing', 'open', 'engine dies after')}
# a dead engine's call whose row was already closed: the take counts the row (R2)
AT_THE_ROW = {('tool', 'ledger settle', 'engine dies after'), ('doing', 'ledger settle', 'engine dies after')}


def test_the_new_walk_counts_every_cell():
    assert len(PLAN) == len(STEPS) * len(MODES) == 56 and len(CELLS) == 2 * 44


class CellInject(Inject):
    """B4's injector plus the modes of the new walk: `two` (the same write asked again by a second writer right after
    the first), `takeover` (the lease runs out and a new engine takes the item while this one lives on: a zombie),
    `hang` (the write waits past landed's own limit, then lands)."""

    def __init__(self, c, t, wid, *a, **k):
        super().__init__(*a, **k)
        self.c, self.t, self.wid = c, t, wid
        self.db = None
        self.new_lease = None
        self.second = None

    def _special(self, seam, when):
        if not (self.match(seam, when) and self.action in ('two', 'takeover', 'hang')):
            return False
        self.fired = True
        if self.action == 'hang':
            time.sleep(1.2)
        elif self.action == 'takeover':
            lapse(self.c, self.wid)
            self.new_lease = take(self.c, self.t['ws'], 'work', self.wid, 'worker')['token']
        else:
            self.second = self.db.again(seam)
        return True

    def at(self, seam, when):
        self.alive()
        if self._special(seam, when):
            return None
        return super().at(seam, when)

    async def at_async(self, seam, when):
        self.alive()
        if self._special(seam, when):
            return None
        return await super().at_async(seam, when)
