"""Whose authority a job runs with.

A run has exactly the authority of the person who wrote its job, and nothing in the job can borrow anyone else's. The
table is data (job_fields.json): per job kind, `runs_as`. The worker asks run_author before a job runs: a kind with no
entry, or a routine of the server that a person wrote, is refused.
"""
from __future__ import annotations

import json
from pathlib import Path

KINDS: dict = json.loads(Path(__file__).with_name('job_fields.json').read_text(encoding='utf-8'))['kinds']


def entry(kind: str) -> dict | None:
    """The table's entry of a kind (`schedule:*` stands for every schedule), or None."""
    kind = str(kind or '')
    if kind in KINDS:
        return KINDS[kind]
    for name, spec in KINDS.items():
        if name.endswith('*') and kind.startswith(name[:-1]):
            return spec
    return None


def run_author(job: dict) -> str | None:
    """The author the worker enters for this job: the stamped column for a person's kind, none otherwise."""
    spec = entry(job.get('kind'))
    if spec and spec['runs_as'] == 'author':
        return str(job.get('author_id') or '') or None
    if spec is None or job.get('author_id'):
        # a routine of the server that a person's token wrote would run with the server's reach
        from services.background.worker import PermanentFailure
        raise PermanentFailure('This work stopped because access to the business or chat could not be confirmed.')
    return None
