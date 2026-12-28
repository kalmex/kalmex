"""The step counter (S18 - BUSINESS-READ-S1-FIX3, the orchestrator's ruling: a runtime proof beside the text guard BR4).

A step (a chat turn, a work run, a resumed run, an old turn with its voice hand-off or fast lane, an old job, an
approved card, the facts window) runs inside `counting()`. The counter sees, while the step runs:

  snapshots      every call of business_context.read, recent or unavailable (the step's snapshot makers); a maker
                 called by another maker (a failed read answering unavailable) is the same snapshot
  instants       the `at` of every BusinessContext made (read, recent, replace): one step, one instant
  region roads   the Region read outside a snapshot: registry.reads.settings_region, workspace_settings load, current,
                 fresh or _read, clock.workspace_timezone
  clock reads    every datetime.now, utcnow, today and date.today in the step's modules, by the module's own name for the
                 class (STAMPS lists the record stamps that are no business clock: a stored UTC instant, an age)
  consumers      every ToolContext and truth Scope made: its `now` must be the snapshot's instant

`Counted.problems()` lists what breaks the rule: more than one snapshot or instant, a Region road outside the
snapshot, a clock read outside the snapshot and the stamps, a consumer on another instant. A test asserts it is empty.
"""
from __future__ import annotations

import contextvars
import sys
import threading
from contextlib import contextmanager
from datetime import date as _date, datetime as _datetime
from types import ModuleType

# the modules a step's code lives in (the counter replaces their own `datetime` and `date` names)
WATCHED = ('services.brain', 'services.agent', 'services.stated_facts', 'services.business_context',
           'services.locale_format', 'routers.facts', 'routers.brain_v2')
# clock reads that are record stamps, not the business's clock (module: functions), each with why
STAMPS = {
    'services.brain.events': ('_now',),                     # an event's stored instant (UTC)
    'services.brain.record': ('_now', 'expire', 'take_lease', 'lease', 'renew'),   # stored instants, lease windows
    'services.agent.autonomy': ('*',),                      # the pause window's look-back (UTC)
    'services.agent.background': ('*',),                    # a job's stored instants
    'services.agent.store': ('_now',),                      # the memory store's stored instants
    'services.agent.weather': ('*',),                       # weather: BUSINESS-READ-S2 (BR1 open list)
}
SNAPSHOT_MAKERS = ('read', 'unavailable')
MARK = 424242             # the microsecond of every snapshot instant made while a step is counted
# Region reads that are no step's: the auth gate warms the formatting helper's settings cache before every request's
# route runs (services/workspace_settings.py `warm`); no model, tool or check of a step reads it (BR1)
ROAD_EXEMPT = {('services.workspace_settings', 'warm'), ('services.workspace_settings', 'load')}
# `warm` loads the settings through asyncio.to_thread, so the load's direct caller is the pool thread, never `warm`
# (db/tests/test_facts.py failed whenever the 30 s cache had run out before the listing). The context travels into
# the thread, so a flag set while `warm` runs names the one road that is no step's.
_IN_WARM = contextvars.ContextVar('step_counter_in_warm', default=False)


class Counted:
    def __init__(self):
        self.lock = threading.Lock()
        self.snapshots: list = []
        self.instants: list = []
        self.region_roads: list = []
        self.clock_reads: list = []
        self.consumers: list = []
        self.depth = threading.local()

    def inside(self) -> bool:
        return getattr(self.depth, 'n', 0) > 0

    def problems(self) -> list[str]:
        out = []
        if len(self.snapshots) > 1:
            out.append(f'{len(self.snapshots)} snapshots in one step: {self.snapshots}')
        distinct = sorted({str(a) for a in self.instants})
        if len(distinct) > 1:
            out.append(f'{len(distinct)} instants in one step: {distinct}')
        out += [f'a Region road outside the snapshot: {r}' for r in self.region_roads]
        out += [f'a clock read outside the snapshot: {r}' for r in self.clock_reads]
        for what, now, at in self.consumers:
            if now is not None and (at is None or now != at):
                out.append(f'{what} on {now}, the snapshot is at {at}')
        return out


def _caller(skip: int = 2) -> tuple[str, str, int]:
    f = sys._getframe(skip)
    return f.f_globals.get('__name__', '?'), f.f_code.co_name, f.f_lineno


def _stamp(module: str, fn: str) -> bool:
    allowed = STAMPS.get(module)
    return bool(allowed) and ('*' in allowed or fn in allowed)


class _Instance(type):
    """Counting classes stay the same type for isinstance and issubclass."""

    def __instancecheck__(cls, obj):
        return isinstance(obj, cls.__real__)

    def __subclasscheck__(cls, sub):
        return issubclass(sub, cls.__real__)


def _counting_classes(counted: Counted):
    def note(kind):
        module, fn, line = _caller(3)
        if counted.inside() or _stamp(module, fn):
            return
        with counted.lock:
            counted.clock_reads.append(f'{kind} in {module}.{fn}:{line}')

    class CountingDatetime(_datetime, metaclass=_Instance):
        __real__ = _datetime

        @classmethod
        def now(cls, tz=None):
            note('datetime.now')
            return _datetime.now(tz)

        @classmethod
        def utcnow(cls):
            note('datetime.utcnow')
            return _datetime.utcnow()

        @classmethod
        def today(cls):
            note('datetime.today')
            return _datetime.today()

    class CountingDate(_date, metaclass=_Instance):
        __real__ = _date

        @classmethod
        def today(cls):
            note('date.today')
            return _date.today()
    return CountingDatetime, CountingDate


@contextmanager
def counting(monkeypatch=None):
    """Count one step's clock and Region reads and its consumers' instants (see the module notes). Its patches are its
    own and undone when the step ends (`monkeypatch` is accepted for the callers' symmetry and not used)."""
    import pytest
    with pytest.MonkeyPatch.context() as own:
        with _counting(own) as counted:
            yield counted


@contextmanager
def _counting(monkeypatch):
    from services import business_context, workspace_settings
    from services.agent import connectors
    from services.background import clock
    from services.agent.evidence import ladder
    from services.registry import reads
    counted = Counted()

    def maker(name, real):
        def wrapped(*a, **kw):
            outer = not counted.inside()
            counted.depth.n = getattr(counted.depth, 'n', 0) + 1
            try:
                got = real(*a, **kw)
            finally:
                counted.depth.n -= 1
            if outer:
                with counted.lock:
                    counted.snapshots.append(f'{name} from {".".join(map(str, _caller(2)[:2]))}')
            return got
        return wrapped
    for name in SNAPSHOT_MAKERS:
        monkeypatch.setattr(business_context, name, maker(name, getattr(business_context, name)))

    def road(name, real):
        def wrapped(*a, **kw):
            where = _caller(2)[:2]
            if not counted.inside() and tuple(where) not in ROAD_EXEMPT and not _IN_WARM.get():
                with counted.lock:
                    counted.region_roads.append(f'{name} from {".".join(map(str, where))}')
            return real(*a, **kw)
        return wrapped
    monkeypatch.setattr(reads, 'settings_region', road('settings_region', reads.settings_region))
    for name in ('load', 'current', 'fresh', '_read'):
        monkeypatch.setattr(workspace_settings, name, road(f'workspace_settings.{name}', getattr(workspace_settings, name)))
    monkeypatch.setattr(clock, 'workspace_timezone', road('clock.workspace_timezone', clock.workspace_timezone))
    real_warm = workspace_settings.warm

    async def warm(*a, **kw):
        token = _IN_WARM.set(True)
        try:
            return await real_warm(*a, **kw)
        finally:
            _IN_WARM.reset(token)
    monkeypatch.setattr(workspace_settings, 'warm', warm)

    real_utcnow = business_context._utcnow

    def utcnow():
        module, fn, line = _caller(2)
        if not counted.inside():
            with counted.lock:
                counted.clock_reads.append(f'business_context._utcnow in {module}.{fn}:{line}')
        # the snapshot's instant carries a marked microsecond: a clock read of its own, even in the same tick of a
        # coarse system clock, never equals it
        return real_utcnow().replace(microsecond=MARK)
    monkeypatch.setattr(business_context, '_utcnow', utcnow)

    real_init = business_context.BusinessContext.__init__

    def context_init(self, *a, **kw):
        real_init(self, *a, **kw)
        with counted.lock:
            counted.instants.append(self.at)
    monkeypatch.setattr(business_context.BusinessContext, '__init__', context_init)

    real_tool = connectors.ToolContext.__init__

    def tool_init(self, *a, **kw):
        real_tool(self, *a, **kw)
        if self.business is not None:
            counted.consumers.append(('ToolContext', self.now, self.business.now()))
    monkeypatch.setattr(connectors.ToolContext, '__init__', tool_init)

    real_scope = ladder.Scope.__init__

    def scope_init(self, *a, **kw):
        real_scope(self, *a, **kw)
        if self.now is not None:
            snapshot = counted.instants[-1] if counted.instants else None
            counted.consumers.append(('truth Scope', self.now, snapshot))
    monkeypatch.setattr(ladder.Scope, '__init__', scope_init)

    cdt, cd = _counting_classes(counted)
    for name, module in list(sys.modules.items()):
        if not isinstance(module, ModuleType) or not name.startswith(WATCHED):
            continue
        if getattr(module, 'datetime', None) is _datetime:
            monkeypatch.setattr(module, 'datetime', cdt)
        if getattr(module, 'date', None) is _date:
            monkeypatch.setattr(module, 'date', cd)
    yield counted


def same_instant(a, b) -> bool:
    return a is not None and b is not None and a == b
