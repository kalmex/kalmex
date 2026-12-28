"""
error_ring.py - Kalmex's nervous system (Trust Architecture Phase 4, 2026-07-19).

Before this, Kalmex had ZERO view of its own runtime: "any errors today?" was answerable only by
The owner opening Railway logs. A logging handler now keeps the last N ERROR records in an in-process
ring, plus the deployed version and CI's test verdict for it - exposed to the brain via
inspect_system(area='self').

Deliberately in-memory: the ring resets on deploy, which is HONEST - "errors since this deploy
(HH:MM)" is exactly the question being asked. Never a behavior guard (that's the fired_ledger's
job) - this is observability only.
"""
from __future__ import annotations

import logging
import os
import time
from collections import deque
from datetime import datetime, timezone
from voice_worker.log_security import redact

_RING: deque = deque(maxlen=50)
_STARTED = time.time()


class _RingHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        try:
            if record.levelno < logging.ERROR:
                return
            if record.name.startswith("services.error_ring"):
                return
            entry = {
                "at": datetime.now(timezone.utc).isoformat()[:19],
                "logger": record.name,
                "msg": redact(record.getMessage())[:300],
                # Feature 1.2: the workspace the failing code worked for (None: platform-level), so a
                # business is only ever shown its own errors.
                "workspace": _workspace(),
            }
            # The message line alone said "the reasoning loop crashed" without WHAT crashed -
            # diagnosing the follower-question failure needed the exception's own name.
            if record.exc_info and record.exc_info[0] is not None:
                entry["error"] = redact(record.exc_info[0].__name__ + ": "
                                        + str(record.exc_info[1]))[:200]
            _RING.append(entry)
        except Exception:
            pass  # observability must never break the thing it observes


def install() -> None:
    """Attach once to the root logger (idempotent). Called from main.py lifespan."""
    root = logging.getLogger()
    if not any(isinstance(h, _RingHandler) for h in root.handlers):
        root.addHandler(_RingHandler())


def _workspace():
    try:
        from services.tenancy import current_workspace_id
        return current_workspace_id()
    except Exception:
        return None


def _visible() -> list[dict]:
    """Inside a workspace (a person's request, a job for one business): only that workspace's errors.
    Outside any workspace (admin health check): all of them."""
    ws = _workspace()
    rows = list(_RING)
    return rows if ws is None else [r for r in rows if r.get("workspace") == ws]


def recent_errors(n: int = 10) -> list[dict]:
    return _visible()[-n:]


def error_count() -> int:
    return len(_visible())


def guard_results() -> dict:
    """The test verdict for the running code. Tests never run inside production:
    CI runs every test before a change can reach main, and the deploy stamps that verdict into
    the environment - KALMEX_CI_STATUS ("passed" or "failed") and KALMEX_CI_RUN_URL (the CI run
    to read). Without a stamp the verdict is unknown and says so; it is never invented, and the
    server never starts a test run of its own to find out."""
    status = (os.getenv("KALMEX_CI_STATUS") or "").strip().lower()
    out = {"source": "ci", "run_url": (os.getenv("KALMEX_CI_RUN_URL") or "").strip()}
    if status in ("passed", "success"):
        out["state"] = "ok"
    elif status in ("failed", "failure"):
        out["state"] = "FAILING"
    else:
        out["state"] = "not stamped"
    return out


def version() -> dict:
    """Deployed identity - Railway stamps the commit SHA into the env."""
    sha = (os.getenv("RAILWAY_GIT_COMMIT_SHA") or os.getenv("GIT_SHA") or "")[:12]
    return {"sha": sha or "unknown",
            "started_at": datetime.fromtimestamp(_STARTED, tz=timezone.utc).isoformat()[:19],
            "uptime_min": round((time.time() - _STARTED) / 60)}
