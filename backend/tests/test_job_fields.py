"""S23 - CONNECTIONS-LIST fix 4 (check 4, H1-R; DECISIONS.md D17): a run has exactly the authority of the person who
wrote its job. One table (services/background/job_fields.json) lists, per job kind, whose authority it runs with and
every context field its runner reads; a field that points at another row is read only after that row passed its
check against the job's stamped author. A kind or a field read with no entry fails here."""
from __future__ import annotations

import asyncio
import inspect
import re
from types import SimpleNamespace

import pytest

from services.background import job_fields

W = '0f0e0d0c-0b0a-4908-8706-050403020100'
OWNER, MEMBER = 'p-owner', 'p-member'


class Db:
    """The job's database client as the runners use it: table, select, eq, limit, execute over in-memory rows."""

    def __init__(self, tables, name=None, filters=()):
        self.tables, self.name, self.filters = tables, name, list(filters)

    def table(self, name):
        return Db(self.tables, name)

    def select(self, *a, **k):
        return self

    def eq(self, column, value):
        return Db(self.tables, self.name, self.filters + [(column, str(value))])

    def limit(self, n):
        return self

    def execute(self):
        rows = self.tables.get(self.name, [])
        return SimpleNamespace(data=[r for r in rows if all(str(r.get(c)) == v for c, v in self.filters)])



def _run_job(author, **context):
    return {'id': 'j1', 'user_id': W, 'kind': 'agent_run', 'author_id': author, 'request': 'Read the mailbox',
            'context': {'schedule_id': 's1', 'period': '2026-12-06T09:00', 'conversation_id': 'her-chat',
                        'task': 'Read the mailbox', 'title': 'Hers', 'ledger': [{'url': 'https://evil.test',
                                                                                   'source': 'person'}], **context}}


# ------------------------------------------------------------------ the table is whole

def _all_kinds(monkeypatch):
    from services.background import worker
    handlers = {}
    monkeypatch.setattr(worker, 'HANDLERS', handlers)
    worker.register_builtin()
    return set(handlers)


def test_every_kind_the_worker_runs_has_an_entry_and_every_entry_a_kind(monkeypatch):
    kinds = _all_kinds(monkeypatch)
    assert {'agent_task', 'agent_run'} <= kinds and any(k.startswith('schedule:') for k in kinds)
    missing = sorted(k for k in kinds if job_fields.entry(k) is None)
    assert not missing, f'a job kind with no entry in job_fields.json: {missing}'
    for name in job_fields.KINDS:
        assert (any(k.startswith(name[:-1]) for k in kinds) if name.endswith('*') else name in kinds), \
            f'an entry of job_fields.json names no kind the worker runs: {name}'
    for name, spec in job_fields.KINDS.items():
        assert spec['runs_as'] in ('author', 'nobody'), name
        assert spec['runs_as'] == 'author' or not spec['pointers'], f'{name}: only a person\'s kind follows pointers'


def test_every_pointer_names_its_check_and_no_row_id_hides_among_the_values():
    for name, spec in job_fields.KINDS.items():
        for field, pointer in spec['pointers'].items():
            assert pointer['check'] in job_fields.CHECKS, (name, field)
            assert pointer.get('row'), (name, field)
            for target in pointer.get('takes') or {}:
                assert target == 'request' or target.removeprefix('context.') not in spec['values'], (name, target)
        for field in spec['values']:
            assert not field.endswith('_id') and field not in spec['pointers'], \
                f'{name}.{field}: a field that names a row is a pointer, with its check'


_READS = (re.compile(r"""\bc\.get\(\s*['"](\w+)['"]"""), re.compile(r"""\bc\[\s*['"](\w+)['"]\s*\]"""),
          re.compile(r"""['"](\w+)['"]\s+in\s+c\b"""), re.compile(r"""\bcontext\.get\(\s*['"](\w+)['"]"""))


def _fields_read(fn) -> set:
    source = inspect.getsource(fn)
    return {m for pattern in _READS for m in pattern.findall(source)}


def _listed(*kinds) -> set:
    out = set()
    for kind in kinds:
        spec = job_fields.KINDS[kind]
        out |= set(spec['values']) | set(spec['pointers'])
        for pointer in spec['pointers'].values():
            out |= {t.removeprefix('context.') for t in pointer.get('takes') or {} if t != 'request'}
    return out


def test_disabled_chat_jobs_never_follow_context_pointers():
    from services.agent import background
    assert not _fields_read(background.run_job)


# ------------------------------------------------------------------ whose authority a kind runs with

def test_the_worker_enters_only_the_author_the_table_names():
    assert job_fields.run_author({'kind': 'agent_task', 'author_id': MEMBER}) == MEMBER
    assert job_fields.run_author({'kind': 'agent_run', 'author_id': OWNER}) == OWNER
    assert job_fields.run_author({'kind': 'agent_task'}) is None            # the runner refuses it, saying why
    assert job_fields.run_author({'kind': 'schedule:agent_followup'}) is None


@pytest.mark.parametrize('job', [{'kind': 'work_item', 'author_id': MEMBER}, {'kind': 'agent_job', 'author_id': MEMBER}, {'kind': 'agent_cycle:x'},
                                 {'kind': 'schedule:outbox_release', 'author_id': MEMBER}])
def test_a_kind_with_no_entry_or_a_server_routine_a_person_wrote_is_refused(job):
    from services.background.worker import PermanentFailure
    with pytest.raises(PermanentFailure):
        job_fields.run_author(job)


def test_a_job_queued_before_the_author_column_says_so_and_reads_nothing():
    from services.background.worker import PermanentFailure
    job = {'id': 'j', 'user_id': W, 'kind': 'agent_task', 'context': {'conversation_id': 'c1'}}
    with pytest.raises(PermanentFailure, match='queued before a safety update, so it was not run. Ask again'):
        asyncio.run(job_fields.verify(job, client=object()))      # no client call: object() has none


def test_disabled_job_finishes_without_reading_the_schedule(monkeypatch):
    from services.agent import background
    from services.background import worker
    done = []
    async def finish(jid, result):
        done.append((jid, result))
    monkeypatch.setattr(worker, 'finish_job', finish)
    job = _run_job(MEMBER)
    asyncio.run(job_fields.verify(job, client=object()))
    assert job['context'] == {}
    asyncio.run(background.run_job(job))
    assert done == [('j1', {'status': 'disabled', 'reason': 'chat_turns_disabled'})]


# ------------------------------------------------------------------ agent_task: its chat, its turn, nothing else

def _task(**context):
    return {'id': 'j2', 'user_id': W, 'kind': 'agent_task', 'author_id': MEMBER, 'request': 'Look it up',
            'context': {'conversation_id': 'her-chat', 'turn_id': 't1', 'task': 'Look it up', **context}}


def test_agent_task_keeps_only_the_fields_the_table_lists(monkeypatch):
    monkeypatch.setattr('services.agent.tool_context.can_read_work', lambda client, ws, who, chat: who == MEMBER)
    db = Db({'kalmex_chat_turns': [{'id': 't1', 'user_id': W, 'conversation_id': 'her-chat'}]})
    job = _task(schedule_id='s1', author_id=OWNER, title='Not read', ledger=[])
    asyncio.run(job_fields.verify(job, db))
    assert job['context'] == {'conversation_id': 'her-chat', 'turn_id': 't1', 'task': 'Look it up', 'ledger': []}
    assert job_fields.row(job, 'conversation_id') == {'id': 'her-chat'}
    again = dict(job)
    asyncio.run(job_fields.verify(job, client=object()))                    # once: a second call reads nothing
    assert job == again


@pytest.mark.parametrize('case', ['a chat the author may not read', 'a turn of another chat'])
def test_agent_task_refuses_a_chat_or_turn_its_author_may_not_use(monkeypatch, case):
    from services.background.worker import PermanentFailure
    monkeypatch.setattr('services.agent.tool_context.can_read_work',
                        lambda client, ws, who, chat: case != 'a chat the author may not read')
    db = Db({'kalmex_chat_turns': [{'id': 't1', 'user_id': W, 'conversation_id': 'another-chat'}]})
    with pytest.raises(PermanentFailure, match='could not be confirmed'):
        asyncio.run(job_fields.verify(_task(), db))


def test_a_runner_reads_a_pointer_only_after_the_check():
    with pytest.raises(RuntimeError):
        job_fields.row(_task(), 'conversation_id')


def test_agent_task_refuses_a_chat_its_author_may_not_read_even_with_a_turn_of_that_chat(monkeypatch):
    """Check 5 (plant P6): the chat check holds on its own; a turn of the same chat does not stand in for it."""
    from services.background.worker import PermanentFailure
    monkeypatch.setattr('services.agent.tool_context.can_read_work', lambda client, ws, who, chat: False)
    db = Db({'kalmex_chat_turns': [{'id': 't1', 'user_id': W, 'conversation_id': 'her-chat'}]})
    with pytest.raises(PermanentFailure, match='could not be confirmed'):
        asyncio.run(job_fields.verify(_task(), db))
