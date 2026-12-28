"""Release review 21 Dec: Core 0 keeps a task with a due day and never fires it, so a task is never called a reminder.
The tool text and the tool's own result say so; the answer reads it from the result, not from a word list."""
from types import SimpleNamespace

from services.agent import connectors, tools


class _Table:
    def __init__(self, store):
        self.store = store

    def insert(self, row):
        self.store.append(dict(row, id='t-1'))
        return self

    def execute(self):
        return SimpleNamespace(data=self.store[-1:])


def test_a_task_result_says_no_reminder_comes_and_keeps_the_supplied_time():
    store = []
    ctx = SimpleNamespace(workspace_id='ws', person_id='member', client=SimpleNamespace(table=lambda name: _Table(store)))
    made = connectors._create_task(ctx, 'Call Dana', '', '2026-12-24T10:00')
    assert made['task_id'] == 't-1' and made['due_day'] == '2026-12-24' and made['reminder'] is False
    assert store[0]['due_time'] == '10:00'
    ctx.timezone = 'America/New_York'
    connectors._create_task(ctx, 'Call Dana', '', '2026-12-24T01:15:00Z')
    assert (store[1]['due_date'], store[1]['due_time']) == ('2026-12-23', '20:15')
    connectors._create_task(ctx, 'Call Dana', '', '2026-12-24')
    assert 'due_time' not in store[2]
    assert 'no reminders' in made['note']
    assert 'Open Tasks to see it, or ask me for your tasks.' in made['note']
    assert store[0]['created_by'] == 'member' and store[0]['agent'] == 'kalmex'


def test_the_tool_never_offers_a_reminder():
    spec, = [t for t in tools.CATALOG if t.name == "create_task"]
    assert 'or a reminder' not in spec.description and 'sends no reminders' in spec.description
