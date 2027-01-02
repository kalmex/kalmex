"""A business's own clock for background work.

    from services.background import clock
    clock.local_now(ws)                 # the business's local time

The time zone is read through ONE function, `workspace_timezone`: the business's own setting
(`services/workspace_settings`: `current().timezone` inside the business's own job or request, `load(ws)`
for the dispatcher, which looks at every business), whose default for a business that set none is UTC.
Times shown to people are formatted with services/locale_format.py. Tests set a zone the
way the product does (the workspace settings row).
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

logger = logging.getLogger(__name__)


def default_timezone() -> str:
    """The zone of a business that set none: the default (services/locale_defaults.py), UTC."""
    from services.workspace_settings import DEFAULT
    return DEFAULT.timezone


def workspace_timezone(workspace_id: str | None) -> str:
    """THE one place background work learns a business's time zone (see the module notes)."""
    ws = str(workspace_id or '')
    try:
        from services import workspace_settings
        from services.tenancy import current_workspace_id
        settings = workspace_settings.current() if ws and ws == current_workspace_id() else workspace_settings.load(ws)
        name = settings.timezone if ws else None
        if name:
            ZoneInfo(name)
            return name
    except Exception as exc:  # noqa: BLE001 - a settings blip: keep the last known settings, else UTC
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
