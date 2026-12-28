"""Real task rows. Their entry in a calendar: test_task_calendar.py."""
import json

import pytest

from db.tests.chat_record_helpers import api, db
from db.tests.test_mind_db import make_world


@pytest.fixture(scope='module')
def world(app_stack, request):
    w = make_world(app_stack, request)
    w['other'], w['other_ws'] = app_stack.owner_with_workspace()
    return w


pytestmark = pytest.mark.isolation


@pytest.fixture
def task(world):
    with db(world) as c:
        return c.execute("insert into tasks(user_id,title,due_date) values (%s,'Order sheets','2026-12-28') "
                         "returning id::text", (world['ws'],)).fetchone()['id']


def test_create_and_rename(world):
    body = {'title': '  Order stock  ', 'due_date': '2026-12-29', 'due_time': '11:00'}
    for extra in ({'title': ' '}, {'user_id': world['other_ws']}, {'due_date': None}):
        assert api(world, 'POST', '/tasks', json={**body, **extra}).status_code == 422
    row = api(world, 'POST', '/tasks', json=body).json()['task']
    assert row['title'] == 'Order stock' and row['due_time'] == '11:00'
    url = '/tasks/' + row['id']
    rename = {'title': 'Order paper'}
    assert api(world, 'PATCH', url, json=rename, person=world['other'], ws=world['other_ws']).status_code in (403, 404)
    assert api(world, 'PATCH', url, json=rename).json()['task'] == {**row, **rename}


def test_task_changes_and_isolation(world, task):
    w = world
    url = '/tasks/' + task
    assert task in [r['id'] for r in api(w, 'GET', '/tasks').json()['tasks']]
    other = dict(person=w['other'], ws=w['other_ws'])
    assert task not in [r['id'] for r in api(w, 'GET', '/tasks', **other).json()['tasks']]
    change = {'due_date': '2027-01-02', 'due_time': '14:30'}
    done = {'status': 'done'}
    for method, body in [('PATCH', change), ('PATCH', done), ('DELETE', {'confirm': True})]:
        assert api(w, method, url, json=body, **other).status_code in (403, 404)
        assert api(w, method, url, json=body, person=w['other']).status_code in (403, 404)
    assert api(w, 'GET', url, **other).status_code in (403, 404)
    with db(w) as c, c.transaction():
        c.execute('set local role authenticated')
        c.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(w['other'].claims),))
        c.execute("select set_config('request.headers', %s, true)", (json.dumps({'x-kalmex-workspace': w['other_ws']}),))
        assert c.execute('select id from tasks where id=%s', (task,)).fetchall() == []
        for statement in ("update tasks set status='done'", "update tasks set due_date=null", "delete from tasks"):
            assert c.execute(statement + ' where id=%s', (task,)).rowcount == 0
    for body in ({'calendar_event_id': 'bad'}, {'due_date': '2026-02-30'}, {'due_date': None, 'due_time': '09:15'}):
        assert api(w, 'PATCH', url, json=body).status_code == 422
    assert api(w, 'DELETE', url, json={'confirm': False}).status_code == 422
    assert api(w, 'DELETE', url).status_code == 422
    assert api(w, 'PATCH', url, json=change).json()['task']['due_time'] == '14:30'
    assert api(w, 'PATCH', url, json=done).json()['task']['status'] == 'done'
    assert api(w, 'PATCH', url, json={'status': 'proposed'}).json()['task']['status'] == 'proposed'      # open again
    assert api(w, 'PATCH', url, json={'status': 'dismissed'}).status_code == 422
    assert api(w, 'PATCH', url, json=done).status_code == 200
    with db(w) as c:
        assert c.execute('select status,due_date::text,due_time from tasks where id=%s', (task,)).fetchone() == {
            **change, **done}
    assert api(w, 'PATCH', url, json={'due_date': None}).json()['task']['due_time'] is None
    assert api(w, 'DELETE', url, json={'confirm': True}).status_code == 200
    assert task not in [r['id'] for r in api(w, 'GET', '/tasks').json()['tasks']]


def test_all_saved_tasks_are_reachable(world):
    with db(world) as c:
        c.execute("insert into tasks(user_id,title) select %s, n::text from generate_series(1,205) n", (world['ws'],))
        expected = {r['id'] for r in c.execute('select id::text from tasks where user_id=%s', (world['ws'],))}
    first = api(world, 'GET', '/tasks').json()
    last = api(world, 'GET', '/tasks?after=' + first['next']).json()
    assert last['next'] is None
    assert len(first['tasks']) == 200
    assert [row['id'] for row in first['tasks'] + last['tasks']] == sorted(expected)
