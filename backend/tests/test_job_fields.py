"""A run has exactly the authority of the person who wrote its job. One table (services/background/job_fields.json) lists,
per job kind, whose authority it runs with. A kind the worker runs with no entry there fails here."""
from __future__ import annotations

import pytest

from services.background import job_fields

MEMBER = 'p-member'


def test_every_kind_the_worker_runs_has_an_entry_and_every_entry_a_kind(monkeypatch):
    from services.background import worker
    from services.background.schedules import SCHEDULES
    kinds = {}
    monkeypatch.setattr(worker, 'HANDLERS', kinds)
    worker.register_builtin()
    assert set(kinds) == {f'schedule:{s.key}' for s in SCHEDULES if s.enabled}, 'a schedule of the registry simply runs'
    missing = sorted(k for k in kinds if job_fields.entry(k) is None)
    assert not missing, f'a job kind with no entry in job_fields.json: {missing}'
    for name, spec in job_fields.KINDS.items():
        assert (any(k.startswith(name[:-1]) for k in kinds) if name.endswith('*') else name in kinds), \
            f'an entry of job_fields.json names no kind the worker runs: {name}'
        assert spec['runs_as'] in ('author', 'nobody'), name


def test_the_worker_enters_only_the_author_the_table_names(monkeypatch):
    monkeypatch.setitem(job_fields.KINDS, 'test:report', {'runs_as': 'author'})
    assert job_fields.run_author({'kind': 'test:report', 'author_id': MEMBER}) == MEMBER
    assert job_fields.run_author({'kind': 'test:report', 'context': {'author_id': MEMBER}}) is None, 'never its context'
    assert job_fields.run_author({'kind': 'schedule:outbox_release'}) is None


@pytest.mark.parametrize('job', [{'kind': 'work_item', 'author_id': MEMBER}, {'kind': 'agent_task', 'author_id': MEMBER}, {'kind': 'analysis'},
                                 {'kind': 'schedule:outbox_release', 'author_id': MEMBER}])
def test_a_kind_with_no_entry_or_a_server_routine_a_person_wrote_is_refused(job):
    from services.background.worker import PermanentFailure
    with pytest.raises(PermanentFailure, match='could not be confirmed'):
        job_fields.run_author(job)
