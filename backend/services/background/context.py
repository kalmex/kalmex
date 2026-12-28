"""Which background job the running code belongs to (set by the job worker for each job it runs).

    from services.background.context import current_job, current_worker
    job = current_job()        # the job row (dict) or None outside a job (an API request, start-up)

The quiet-hours outbox, the outside-action record and the usage ledger read it: a message is held only
when a background job sends it, an outside action is fenced by the job's lease, and every charge made
inside a job is tagged with the job (the build that caused it).
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar

_job: ContextVar[dict | None] = ContextVar('kalmex_background_job', default=None)
_worker: ContextVar[str | None] = ContextVar('kalmex_background_worker', default=None)


@contextmanager
def job_run(job: dict, worker_id: str):
    t1, t2 = _job.set(job), _worker.set(worker_id)
    try:
        yield job
    finally:
        _worker.reset(t2)
        _job.reset(t1)


def current_job() -> dict | None:
    return _job.get()


def current_worker() -> str | None:
    return _worker.get()
