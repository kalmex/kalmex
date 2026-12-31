"""The worker's own marks on the job it runs: it is still working on it, and it is done."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from services.supabase_client import get_supabase


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


async def _write(job_id: str, worker_id: str, row: dict) -> None:
    """Only onto a job this worker still holds."""
    result = (await asyncio.to_thread(get_supabase().table("kalmex_jobs").update({**row, "updated_at": _now()}).eq(
        "id", job_id).eq("worker_id", worker_id).eq("status", "working").execute))
    if not result.data:
        raise LookupError("The job is not owned by this worker")


async def heartbeat(job_id: str, worker_id: str) -> None:
    """Renew the worker's lease."""
    await _write(job_id, worker_id, {"heartbeat_at": _now()})


async def complete(job_id: str, worker_id: str, result: dict) -> None:
    await _write(job_id, worker_id, {"status": "completed", "result": result, "finished_at": _now()})
