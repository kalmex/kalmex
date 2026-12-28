"""The task week, and the entry of a task in the person's own calendar (services/task_calendar.py)."""
import asyncio
from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints

from services import task_calendar, tasks
from services.auth import current_user, principal
from services.refusals import Refused
from services.supabase_client import get_supabase

router = APIRouter(prefix='/tasks')


class State(BaseModel):
    """Done, or open again."""
    model_config = ConfigDict(extra='forbid')
    status: Literal['done', 'proposed']


class Schedule(BaseModel):
    model_config = ConfigDict(extra='forbid')
    due_date: date | None
    due_time: str | None = Field(None, pattern=r'^([01][0-9]|2[0-3]):[0-5][0-9]$')


Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class Rename(BaseModel):
    model_config = ConfigDict(extra='forbid')
    title: Title


class Create(Schedule):
    title: Title


class Seen(Schedule):
    """What stood on the screen when the person pressed: the name as it is saved, the day and the hour, and which of their
    calendars, when they have several."""
    due_date: date
    title: str
    account: str | None = Field(None, max_length=320)


def validated(body):
    if isinstance(body, Schedule) and body.due_time and not body.due_date:
        raise Refused(422, 'missing_date')
    return body.model_dump(mode='json')


def _context(user):
    return task_calendar.context(user, principal().person_id, get_supabase())


def _shown(user, *rows):
    return task_calendar.shown(get_supabase(), user, principal().person_id, list(rows))


@router.post('', status_code=201)
def create(body: Create, user=Depends(current_user)):
    row = {**validated(body), 'user_id': user, 'created_by': principal().person_id, 'status': 'proposed'}
    return {'task': _shown(user, tasks.one(get_supabase().table('tasks').insert(row)))[0]}


class Delete(BaseModel):
    model_config = ConfigDict(extra='forbid')
    confirm: StrictBool


@router.get('')
def page(after: UUID | None = None, user=Depends(current_user)):
    query = get_supabase().table('tasks').select(tasks.COLUMNS).eq('user_id', user)
    if after:
        query = query.gt('id', str(after))
    rows = query.order('id').limit(201).execute().data or []
    return {'tasks': _shown(user, *rows[:200]), 'next': rows[199]['id'] if len(rows) > 200 else None}


@router.get('/calendar')
async def calendar(day: Annotated[list[date], Query(min_length=1, max_length=8)], task: UUID | None = None, user=Depends(current_user)):
    """Read behind the open window: which hours of these days are taken, and where the task's own entry stands."""
    row = await asyncio.to_thread(tasks.read, get_supabase(), user, task) if task else None
    return await task_calendar.read(await _context(user), row, day)


@router.get('/{task_id}')
def one(task_id: UUID, user=Depends(current_user)):
    return {'task': _shown(user, tasks.read(get_supabase(), user, task_id))[0]}


@router.patch('/{task_id}')
async def change(task_id: UUID, body: Schedule | State | Rename, user=Depends(current_user)):
    client, values = get_supabase(), validated(body)
    task = await asyncio.to_thread(lambda: tasks.one(tasks.scoped(client.table('tasks').update(values), user, task_id)))
    entry = None
    if task['calendar_event_id'] and not isinstance(body, State):
        entry = await task_calendar.follow(await _context(user), task)
    return {'task': (await asyncio.to_thread(_shown, user, task))[0], **({'calendar': entry} if entry else {})}


@router.delete('/{task_id}')
async def delete(task_id: UUID, body: Delete, user=Depends(current_user)):
    """The person's own entry goes now; the entry of everybody else, and one that did not get through, by the follower."""
    if not body.confirm:
        raise Refused(422, 'confirmation_required')
    client = get_supabase()
    task = await asyncio.to_thread(tasks.read, client, user, task_id)
    entry = await task_calendar.out(await _context(user), str(task_id)) if task['calendar_event_id'] else None
    task = await asyncio.to_thread(lambda: tasks.one(tasks.scoped(client.table('tasks').delete(), user, task_id)))
    task_calendar.wake()
    return {'task': task_calendar.shown(client, user, principal().person_id, [{**task, 'calendar_event_id': None}])[0], **({'calendar': entry} if entry else {})}


@router.post('/{task_id}/calendar')
async def put_in(task_id: UUID, body: Seen, user=Depends(current_user)):
    values = validated(body)
    return await task_calendar.add(await _context(user), str(task_id), values, values.pop('account'))


@router.delete('/{task_id}/calendar')
async def take_out(task_id: UUID, user=Depends(current_user)):
    return await task_calendar.out(await _context(user), str(task_id)) or {'state': 'off'}
