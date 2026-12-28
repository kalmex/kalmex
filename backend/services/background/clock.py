"""A business's own clock for background work: its time zone and its quiet hours.

    from services.background import clock
    clock.local_now(ws)                 # the business's local time
    clock.in_quiet_hours(ws, at)        # inside 21:00 to 08:00 (default) of the business's own clock?
    clock.quiet_hours_end(ws, at)       # when the current quiet hours end (UTC)

The time zone is read through ONE function, `workspace_timezone`: the business's own setting of feature
1.3 (`services/workspace_settings`: `current().timezone` inside the business's own job or request, `load(ws)`
for the dispatcher, which looks at every business), whose default for a business that set none is UTC.
Times shown to people are formatted with S08's helper (services/locale_format.py). Tests set a zone the
way the product does (the workspace settings row), or pin one with `pin_timezone` (S08's settings pin).

Quiet hours are a per-business setting (public.kalmex_job_settings, default on, 21:00 to 08:00; pending
the owner's approval). During them a background job sends no outbound message: messages are held in
the outbox (services/background/outbox.py) and schedules that send are deferred, and both go out once
the quiet hours end.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass
from datetime import datetime, time as dtime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

logger = logging.getLogger(__name__)

DEFAULT_QUIET = (True, dtime(21, 0), dtime(8, 0))
CACHE_SECONDS = 60.0
_pinned_zones: dict[str, str] = {}
_pinned_quiet: dict[str, tuple] = {}
_quiet_cache: dict = {'at': 0.0, 'rows': {}}
_lock = threading.Lock()


def default_timezone() -> str:
    """The zone of a business that set none: S08's default (services/locale_defaults.py), UTC."""
    from services.workspace_settings import DEFAULT
    return DEFAULT.timezone


def workspace_timezone(workspace_id: str | None) -> str:
    """THE one place background work learns a business's time zone (see the module notes)."""
    ws = str(workspace_id or '')
    if ws in _pinned_zones:
        return _pinned_zones[ws]
    try:
        from services import workspace_settings
        from services.tenancy import current_workspace_id
        settings = workspace_settings.current() if ws and ws == current_workspace_id() else workspace_settings.load(ws)
        name = settings.timezone if ws else None
        if name:
            ZoneInfo(name)
            return name
    except Exception as exc:  # noqa: BLE001 - a settings blip: S08 keeps the last known settings, else UTC
        logger.debug('workspace time zone unavailable: %s', type(exc).__name__)
    return default_timezone()


def zone(workspace_id: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(workspace_timezone(workspace_id))
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo('UTC')


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def local_now(workspace_id: str | None, at: datetime | None = None) -> datetime:
    return (at or utcnow()).astimezone(zone(workspace_id))


# ------------------------------------------------------------------ quiet hours

@dataclass(frozen=True)
class QuietHours:
    enabled: bool
    start: dtime
    end: dtime

    def label(self) -> str:
        return f'{self.start:%H:%M} to {self.end:%H:%M}' if self.enabled else 'off'


def hours_from_row(row: dict | None) -> QuietHours:
    if not row:
        return QuietHours(*DEFAULT_QUIET)
    return QuietHours(bool(row['quiet_enabled']), _parse_time(row['quiet_start']), _parse_time(row['quiet_end']))


def _parse_time(value) -> dtime:
    if isinstance(value, dtime):
        return value
    h, m = str(value)[:5].split(':')
    return dtime(int(h), int(m))


def _settings_rows() -> dict:
    """Every business's quiet-hours row (one read a minute, job worker only)."""
    now = time.monotonic()
    with _lock:
        if now - _quiet_cache['at'] < CACHE_SECONDS:
            return _quiet_cache['rows']
    rows = {}
    try:
        from services.supabase_client import get_supabase, bound_workspace
        client = get_supabase()
        query = client.table('kalmex_job_settings').select('user_id,quiet_enabled,quiet_start,quiet_end')
        for r in (query.limit(10000).execute().data or []):
            rows[str(r['user_id'])] = (bool(r['quiet_enabled']), _parse_time(r['quiet_start']), _parse_time(r['quiet_end']))
        from services.supabase_client import in_request
        if bound_workspace() is not None or in_request():   # sees only its own row: do not cache that
            return rows
    except Exception as exc:  # noqa: BLE001 - unreadable settings: the default quiet hours hold
        logger.debug('quiet hours unavailable, using the default: %s', type(exc).__name__)
        return {}
    with _lock:
        _quiet_cache.update(at=now, rows=rows)
    return rows


def quiet_hours(workspace_id: str | None) -> QuietHours:
    ws = str(workspace_id or '')
    if ws in _pinned_quiet:
        return QuietHours(*_pinned_quiet[ws])
    row = _settings_rows().get(ws)
    return QuietHours(*(row or DEFAULT_QUIET))


def forget_quiet_hours():
    with _lock:
        _quiet_cache.update(at=0.0, rows={})


def in_quiet_hours(workspace_id: str | None, at: datetime | None = None, hours: QuietHours | None = None) -> bool:
    q = hours or quiet_hours(workspace_id)
    if not q.enabled or q.start == q.end:
        return False
    t = local_now(workspace_id, at).time().replace(second=0, microsecond=0)
    if q.start < q.end:
        return q.start <= t < q.end
    return t >= q.start or t < q.end


def quiet_hours_end(workspace_id: str | None, at: datetime | None = None,
                    hours: QuietHours | None = None) -> datetime:
    """The moment (UTC) the quiet hours around `at` end; `at` itself when it is not in quiet hours."""
    at = at or utcnow()
    q = hours or quiet_hours(workspace_id)
    if not in_quiet_hours(workspace_id, at, q):
        return at
    z = zone(workspace_id)
    local = at.astimezone(z)
    for days in (0, 1):
        day = (local + timedelta(days=days)).date()
        candidate = datetime.combine(day, q.end, tzinfo=z)
        # a wall time that does not exist (spring forward) is normalised by the round trip through UTC
        candidate = candidate.astimezone(timezone.utc)
        if candidate > at:
            return candidate
    return at + timedelta(hours=12)


# ------------------------------------------------------------------ tests and the S08 merge

def pin_timezone(workspace_id: str, name: str | None):
    """Tests: fix one business's zone in this process (S08's settings pin, so its formatting agrees)."""
    from services import workspace_settings
    ZoneInfo(name) if name else None
    if name:
        _pinned_zones[str(workspace_id)] = name
        workspace_settings.pin(str(workspace_id), timezone=name)
    else:
        _pinned_zones.pop(str(workspace_id), None)
        workspace_settings.unpin(str(workspace_id))


def pin_quiet_hours(workspace_id: str, enabled: bool | None = None, start: str = '21:00', end: str = '08:00'):
    if enabled is None:
        _pinned_quiet.pop(str(workspace_id), None)
    else:
        _pinned_quiet[str(workspace_id)] = (bool(enabled), _parse_time(start), _parse_time(end))
