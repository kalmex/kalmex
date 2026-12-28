"""When the chosen model's provider pauses.

    kind_of(exc) -> str          the error kind of a failed model call (services/ai/errors.py; a wait that ran out is
                                 `timeout`, anything else unknown is `other`)
    is_pause(kind) -> bool       the provider or the way to it is down or busy for a while (catalogue/rules.json
                                 `pauses.kinds`): the request hands over (selection.handover)
    stop_code(kind) -> str|None  the business's own key, account or a retired model (`pauses.stop_kinds`): never handed
                                 over, the request fails at once with the plain line of this code
    mark(model)                  a model that paused is skipped for `skip_seconds` in this server process
    skipped() -> frozenset       the models skipped now (the resolver reads it for the kinds of `handover_kinds`)

The skip mark is one in-memory time per model, in this process only: two requests that race it both mark (the later
time wins, never an earlier one), and a request that resolved just before the mark tries the model, meets the pause
itself and hands over. When the mark runs out, the next request tries the chosen model again: the setting itself never
changes. The rules are data (catalogue/rules.json, read through services/ai/catalog.py, guard GM2).
"""
from __future__ import annotations

import asyncio
import threading
import time
from typing import Any, Mapping

from services.ai import catalog, errors

clock = time.monotonic                # tests move it
_lock = threading.Lock()
_until: dict[str, float] = {}


def rules() -> Mapping[str, Any]:
    return catalog.default().rules['pauses']


def kind_of(exc: BaseException) -> str:
    if isinstance(exc, errors.ProviderError):
        return exc.kind
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
        return 'timeout'
    return 'other'


def is_pause(kind: str | None) -> bool:
    return kind in rules()['kinds']


def stop_code(kind: str | None) -> str | None:
    return (rules().get('stop_kinds') or {}).get(kind or '')


def handover_kinds() -> tuple:
    return tuple(rules().get('handover_kinds') or ())


def mark(model: str | None, now: float | None = None) -> None:
    """`model` paused: skip it for skip_seconds from now (a mark already later stays)."""
    if not model:
        return
    now = clock() if now is None else now
    until = now + float(rules()['skip_seconds'])
    with _lock:
        if _until.get(model, float('-inf')) < until:
            _until[model] = until


def skipped(now: float | None = None) -> frozenset:
    """The models skipped now; a mark that ran out is gone."""
    now = clock() if now is None else now
    with _lock:
        for model in [m for m, until in _until.items() if until <= now]:
            del _until[model]
        return frozenset(_until)


def clear() -> None:
    with _lock:
        _until.clear()
