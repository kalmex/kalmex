"""The worker marks only a job it still holds (services/durable_jobs.py)."""
import asyncio
import types

import pytest

from services import durable_jobs


class Jobs:
    """kalmex_jobs as the marks use it: update, eq, execute."""

    def __init__(self, rows):
        self.rows, self.row, self.filters = rows, {}, {}

    def table(self, name):
        assert name == 'kalmex_jobs'
        return Jobs(self.rows)

    def update(self, row):
        self.row = row
        return self

    def eq(self, key, value):
        self.filters[key] = value
        return self

    def execute(self):
        held = [r for r in self.rows if all(r.get(k) == v for k, v in self.filters.items())]
        for r in held:
            r.update(self.row)
        return types.SimpleNamespace(data=held)


def test_a_job_is_kept_and_completed_by_the_worker_that_holds_it(monkeypatch):
    job = {'id': 'j1', 'worker_id': 'worker-a', 'status': 'working'}
    monkeypatch.setattr(durable_jobs, 'get_supabase', lambda: Jobs([job]))
    asyncio.run(durable_jobs.heartbeat('j1', 'worker-a'))
    assert job['status'] == 'working' and job['heartbeat_at']
    for mark in (lambda: durable_jobs.heartbeat('j1', 'worker-b'), lambda: durable_jobs.complete('j1', 'worker-b', {})):
        with pytest.raises(LookupError):
            asyncio.run(mark())
    assert 'result' not in job
    asyncio.run(durable_jobs.complete('j1', 'worker-a', {'answer': 'found'}))
    assert (job['status'], job['result']) == ('completed', {'answer': 'found'}) and job['finished_at']
    with pytest.raises(LookupError):
        asyncio.run(durable_jobs.complete('j1', 'worker-a', {}))
