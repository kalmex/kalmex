"""Which background job the running code belongs to (set by the job worker for each job it runs).

    from services.background.context import current_job
    job = current_job()        # the job row (dict) or None outside a job (an API request, start-up)

The log and the usage ledger read it: every charge made inside a job is tagged with the job that caused it.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar

_job: ContextVar[dict | None] = ContextVar('kalmex_background_job', default=None)


@contextmanager
def job_run(job: dict):
    token = _job.set(job)
    try:
        yield job
    finally:
        _job.reset(token)


def current_job() -> dict | None:
    return _job.get()
