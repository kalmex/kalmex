"""Whose authority a job runs with, and the only way a runner reads its job's fields.

A run has exactly the authority of the person who wrote its job, and nothing in the job can borrow anyone else's
(DECISIONS.md D17). The table is data (job_fields.json): per job kind, `runs_as`, every context field that points at
another row with the check that row must pass against the job's stamped author, and the plain fields.

  run_author(job)   the worker: which author the run enters (a kind with no entry, or a routine of the server that a
                    person wrote, is refused before it runs)
  verify(job)       a runner, before it reads anything of the job: the stamped author is there, every pointer passed its
                    check, and the job's context holds
                    only the fields the table lists (in place: the worker's job is the same dict)
  row(job, field)   the checked row a pointer named (None: the row is gone)
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

TABLE = json.loads(Path(__file__).with_name('job_fields.json').read_text(encoding='utf-8'))
KINDS: dict = TABLE['kinds']
_DONE = '_fields_checked'          # set on the job by verify (a job row never has such a column)
_ROWS = '_checked_rows'


def entry(kind: str) -> dict | None:
    """The table's entry of a kind (`schedule:*` stands for every kept schedule), or None."""
    kind = str(kind or '')
    if kind in KINDS:
        return KINDS[kind]
    for name, spec in KINDS.items():
        if name.endswith('*') and kind.startswith(name[:-1]):
            return spec
    return None


def _refused(words_key: str):
    from services.agent.work_read import WORDS
    from services.background.worker import PermanentFailure
    return PermanentFailure(WORDS[words_key])


def run_author(job: dict) -> str | None:
    """The author the worker enters for this job: the stamped column for a person's kind, none otherwise."""
    spec = entry(job.get('kind'))
    if spec is None:
        raise _refused('work_access_lost')
    if spec['runs_as'] == 'author':
        return str(job.get('author_id') or '') or None
    if spec['runs_as'] == 'nobody' and job.get('author_id'):
        # a routine of the server that a person's token wrote: it would run with the server's reach
        raise _refused('work_access_lost')
    return None


def author(job: dict) -> str:
    """The stamped author of a person's job (the database writes it from who wrote the row). A job without one was
    queued before the column existed: it is not run, and says so."""
    value = str(job.get('author_id') or '')
    if not value:
        raise _refused('work_queued_before_author')
    return value


def row(job: dict, field: str) -> dict | None:
    if not job.get(_DONE):
        raise RuntimeError('a runner reads a pointer only after job_fields.verify')
    return (job.get(_ROWS) or {}).get(field)


# ------------------------------------------------------------------ the checks a pointed-at row must pass

def _chat_the_author_reads(client, job, value, who, verified):
    from services.agent.tool_context import can_read_work
    try:
        allowed = can_read_work(client, str(job['user_id']), who, str(value))
    except Exception:  # noqa: BLE001 - not confirmed is refused
        allowed = False
    if not allowed:
        raise _refused('work_access_lost')
    return {'id': str(value)}


def _turn_of_the_chat(client, job, value, who, verified):
    chat = verified.get('conversation_id')
    try:
        found = bool(chat) and bool(client.table('kalmex_chat_turns').select('id').eq('user_id', str(job['user_id']))
                                    .eq('conversation_id', str(chat)).eq('id', str(value)).limit(1).execute().data)
    except Exception:  # noqa: BLE001
        found = False
    if not found:
        raise _refused('work_access_lost')
    return {'id': str(value)}


CHECKS = {'chat_the_author_reads': _chat_the_author_reads, 'turn_of_the_chat': _turn_of_the_chat}


def _person_kind(job: dict) -> tuple[dict, str]:
    spec = entry(job.get('kind'))
    if spec is None or spec['runs_as'] != 'author':
        raise _refused('work_access_lost')
    return spec, author(job)


def _check(job: dict, client) -> None:
    spec, who = _person_kind(job)
    raw = job.get('context') or {}
    clean = {name: raw[name] for name in spec['values'] if name in raw}
    rows = {}
    for field, pointer in spec['pointers'].items():
        if raw.get(field) in (None, ''):
            continue
        found = CHECKS[pointer['check']](client, job, raw[field], who, clean)
        clean[field] = raw[field]
        rows[field] = found
    job['context'], job[_ROWS], job[_DONE] = clean, rows, True


async def verify(job: dict, client=None) -> dict:
    """Check the job against the table, in place, once. `client`: the job's database client (the worker's bound one
    by default)."""
    if job.get(_DONE):
        return job
    _person_kind(job)                   # no stamped author: refused before any read
    if client is None:
        from services.supabase_client import get_supabase
        client = get_supabase()
    await asyncio.to_thread(_check, job, client)
    return job
