"""A task a card adds: its row is the person's, holds the day and the hour as they were said, and is there once however often the action is
carried out (services/mind/actions.py `_create_task`)."""
import asyncio
from types import SimpleNamespace

from postgrest.exceptions import APIError

from services.mind import actions


class Tasks:
    """The table of tasks: a second row of the same id is refused, as the database refuses it."""

    def __init__(self):
        self.rows, self.tried = {}, 0

    def table(self, name):
        assert name == 'tasks'
        return _Query(self)


class _Query:
    def __init__(self, tasks):
        self.tasks, self.row, self.id = tasks, None, None

    def insert(self, row):
        self.row = row
        return self

    def select(self, *_):
        return self

    def eq(self, column, value):
        if column == 'id':
            self.id = value
        return self

    def __getattr__(self, _):
        return lambda *a, **k: self

    def execute(self):
        if self.row is not None:
            self.tasks.tried += 1
            if self.row['id'] in self.tasks.rows:
                raise APIError({'code': '23505', 'message': 'duplicate key value', 'hint': None, 'details': None})
            self.tasks.rows[self.row['id']] = {'due_date': None, 'due_time': None, **self.row}
        return SimpleNamespace(data=[row for key, row in self.tasks.rows.items() if self.id in (None, key)])


def made(tasks, key='approval:a-1', **content):
    ctx = SimpleNamespace(client=tasks, workspace_id='ws', person_id='member', timezone='America/New_York', business=None)
    return asyncio.run(actions._create_task(ctx, content, key))


def test_the_row_is_the_persons_with_the_day_and_the_hour_as_they_were_said():
    tasks = Tasks()
    got = made(tasks, title='Call Dana', due='2026-12-24T10:00', note='About the door')
    row, = tasks.rows.values()
    assert got['task_id'] == row['id'] and got['due_day'] == '2026-12-24'
    assert (row['user_id'], row['created_by'], row['title'], row['due_date'], row['due_time'], row['description']) == (
        'ws', 'member', 'Call Dana', '2026-12-24', '10:00', 'About the door')
    made(tasks, 'approval:a-2', title='Call Dana', due='2026-12-24')
    assert [r['due_time'] for r in tasks.rows.values()] == ['10:00', None], 'a day alone has no hour'


def test_carried_out_twice_it_is_one_task():
    tasks = Tasks()
    first, second = made(tasks, title='Call Dana'), made(tasks, title='Call Dana')
    assert first == second and len(tasks.rows) == 1 and tasks.tried == 2
