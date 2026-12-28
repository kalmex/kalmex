"""Saved parallel work that survives deploys and process restarts."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import uuid

from services.supabase_client import get_supabase


WAITING = "waiting"
WORKING = "working"
WAITING_FOR_INFORMATION = "waiting_for_information"
WAITING_FOR_APPROVAL = "waiting_for_approval"
COMPLETED = "completed"
FAILED = "failed"
CANCELLED = "cancelled"
ACTIVE = {WAITING, WORKING, WAITING_FOR_INFORMATION, WAITING_FOR_APPROVAL}
FINAL = {COMPLETED, FAILED, CANCELLED}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


async def create(
    user_id: str,
    *,
    kind: str,
    request: str,
    context: dict | None = None,
    essential: bool = False,
    dedupe_key: str = "", author_id: str | None = None,
) -> dict:
    if not user_id or not kind or not request.strip():
        raise ValueError("A saved job needs user, kind, and request")
    job_id = (str(uuid.uuid5(uuid.NAMESPACE_URL, user_id + ':' + kind + ':' + dedupe_key))
              if dedupe_key else str(uuid.uuid4()))
    from services.vault import seal_job_checkpoint
    context = seal_job_checkpoint(user_id, kind, job_id, context)
    row = {
        "id": job_id,
        "user_id": user_id,
        "kind": kind,
        "request": request.strip(),
        "context": {"notify_on_finish": kind != "learning_event", **context},
        "status": WAITING,
        "progress": {},
        "result": {},
        "questions": [],
        "action_receipts": [],
        "failure_reason": "",
        "essential": bool(essential),
        **({"author_id": str(author_id)} if author_id else {}),
        "created_at": _now(),
        "updated_at": _now(),
    }
    from services.background.retired import kind_retired
    if kind_retired(kind):
        # child work of a retired routine of the imported product: never saved, never run
        return {**row, "status": "cancelled", "failure_reason": "retired routine (S111): not created"}
    try:
        result = (await asyncio.to_thread(get_supabase().table("kalmex_jobs").insert(row).execute))
    except Exception:
        if dedupe_key:
            existing = await get(row['id'], user_id)
            if existing:
                return existing
        raise
    if not result.data:
        raise LookupError("The work was not confirmed as saved")
    from services.work_wakeup import jobs
    jobs.notify()
    return result.data[0]


async def get(job_id: str, user_id: str) -> dict | None:
    result = (await asyncio.to_thread(get_supabase().table("kalmex_jobs").select("*").eq("id", job_id).eq(
        "user_id", user_id
    ).limit(1).execute))
    return (result.data or [None])[0]


async def list_jobs(user_id: str, *, active_only: bool = False, limit: int = 50) -> list[dict]:
    # scheduled runs of the job worker are platform work, shown on the jobs screen apart
    query = get_supabase().table("kalmex_jobs").select("*").eq("user_id", user_id).is_("schedule_key", "null")
    if active_only:
        query = query.in_("status", sorted(ACTIVE))
    result = (await asyncio.to_thread(query.order("created_at", desc=True).limit(max(1, min(limit, 200))).execute))
    return result.data or []


async def claim_next(worker_id: str, kinds: list[str] | None = None) -> dict | None:
    """Atomically claim one waiting job through the database function in the SQL file."""
    result = (await asyncio.to_thread(get_supabase().rpc(
        "claim_kalmex_job", {"p_worker_id": worker_id, "p_kinds": kinds or []}
    ).execute))
    return (result.data or [None])[0]


async def requeue_stale(*, stale_seconds: int = 600, max_attempts: int = 3) -> int:
    """Return abandoned work to the queue, or close it after repeated crashes."""
    result = (await asyncio.to_thread(get_supabase().rpc("requeue_stale_kalmex_jobs", {
        "p_stale_seconds": max(60, int(stale_seconds)),
        "p_max_attempts": max(1, int(max_attempts)),
    }).execute))
    value = result.data
    return int(value or 0)


async def set_progress(job_id: str, worker_id: str, progress: dict) -> dict:
    row = {
        "progress": progress or {}, "heartbeat_at": _now(), "updated_at": _now(),
    }
    result = (await asyncio.to_thread(get_supabase().table("kalmex_jobs").update(row).eq("id", job_id).eq(
        "worker_id", worker_id
    ).eq("status", WORKING).neq("kind", "specialist_assignment").execute))
    if not result.data:
        raise LookupError("The job is not owned by this worker")
    return result.data[0]


async def heartbeat(job_id: str, worker_id: str) -> None:
    """Renew the worker lease without overwriting another step's saved recovery cursor."""
    result = (await asyncio.to_thread(get_supabase().table('kalmex_jobs').update({
        'heartbeat_at': _now(), 'updated_at': _now(),
    }).eq('id', job_id).eq('worker_id', worker_id).eq('status', WORKING).neq('kind', 'specialist_assignment').execute))
    if not result.data:
        raise LookupError('The job is not owned by this worker')


async def wait_for_information(job_id: str, worker_id: str, questions: list[str]) -> dict:
    return await _finish_step(job_id, worker_id, WAITING_FOR_INFORMATION, questions=questions)


async def wait_for_approval(job_id: str, worker_id: str, result: dict) -> dict:
    return await _finish_step(job_id, worker_id, WAITING_FOR_APPROVAL, result=result)


async def complete(job_id: str, worker_id: str, result: dict, receipts: list[dict] | None = None) -> dict:
    return await _finish_step(
        job_id, worker_id, COMPLETED, result=result, action_receipts=receipts or []
    )


async def fail(job_id: str, worker_id: str, reason: str) -> dict:
    return await _finish_step(job_id, worker_id, FAILED, failure_reason=reason or "unknown failure")


async def _finish_step(job_id: str, worker_id: str, status: str, **fields) -> dict:
    if status not in FINAL | {WAITING_FOR_INFORMATION, WAITING_FOR_APPROVAL}:
        raise ValueError(f"Invalid job status {status}")
    row = {"status": status, "updated_at": _now(), **fields}
    if status in FINAL:
        row["finished_at"] = _now()
    result = (await asyncio.to_thread(get_supabase().table("kalmex_jobs").update(row).eq("id", job_id).eq(
        "worker_id", worker_id
    ).eq("status", WORKING).neq("kind", "specialist_assignment").execute))
    if not result.data:
        raise LookupError("The job is not owned by this worker")
    return result.data[0]


async def cancel(job_id: str, user_id: str) -> dict:
    result = (await asyncio.to_thread(get_supabase().table("kalmex_jobs").update({
        "status": CANCELLED, "finished_at": _now(), "updated_at": _now(),
    }).eq("id", job_id).eq("user_id", user_id).in_("status", sorted(ACTIVE)).execute))
    if not result.data:
        raise LookupError("No active job matched")
    return result.data[0]


async def record_partial(job_id: str, worker_id: str, result: dict, progress: dict | None = None) -> dict | None:
    """What a job did BEFORE the owner stopped it (2026-09-03). The row is already cancelled by
    then, so the normal finish path (which needs WORKING) cannot write; this one may - but only
    onto a cancelled row still stamped with this worker, so a stale worker cannot overwrite."""
    row = {"result": result or {}, "updated_at": _now()}
    if progress is not None:
        row["progress"] = progress
    res = (await asyncio.to_thread(get_supabase().table("kalmex_jobs").update(row).eq("id", job_id).eq(
        "worker_id", worker_id
    ).eq("status", CANCELLED).neq("kind", "specialist_assignment").execute))
    return (res.data or [None])[0]


async def delete(job_id: str, user_id: str) -> dict:
    """The owner removes finished/failed/cancelled work he is done looking at. Active work cannot be
    deleted - stop it first, so nothing is ever running with no row to report into."""
    res = (await asyncio.to_thread(get_supabase().table("kalmex_jobs").delete().eq("id", job_id).eq(
        "user_id", user_id
    ).in_("status", sorted(FINAL)).neq("kind", "specialist_assignment").execute))
    if not res.data:
        shared = await get(job_id, user_id)
        if shared and shared.get("kind") == "specialist_assignment" and shared.get("status") in FINAL:
            raise LookupError("Use Mark as reviewed for this work. Its saved pictures may be used by later revisions.")
        raise LookupError("Only finished, failed or cancelled work can be deleted - stop it first")
    return res.data[0]

