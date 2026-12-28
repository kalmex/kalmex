"""Task rows under the caller's workspace policy, shared by the screen and chat."""
from services.refusals import Refused

COLUMNS = 'id,title,due_date,due_time,status,calendar_event_id'


def scoped(query, workspace, task_id):
    return query.eq('user_id', workspace).eq('id', str(task_id))


def shaped(row) -> dict:
    return {field: row.get(field) for field in COLUMNS.split(',')}


def one(query):
    rows = query.execute().data
    if not rows:
        raise Refused(404, 'not_found')
    return shaped(rows[0])


def read(client, workspace, task_id) -> dict:
    return one(scoped(client.table('tasks').select(COLUMNS), workspace, task_id))
