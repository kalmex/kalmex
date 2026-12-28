"""The same provider facts reach the work record, the log, and the next model call."""
import asyncio
import json
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from services.agent import connectors, saved
from services.agent.tools import BY_NAME
from services.brain import record
from services.connectors import calendar
from services.registry.reads import _action_row


def task(ctx):
    stored = {'id': 't', 'title': 'Order 20 sheets of 3 mm aluminium', 'due_date': '2026-12-28'}
    ctx.client = SimpleNamespace(table=lambda _: SimpleNamespace(
        insert=lambda row: SimpleNamespace(execute=lambda: SimpleNamespace(data=[stored]))))
    return connectors._create_task(ctx, 'Requested title', '', '2026-12-27')


def block(ctx):
    event = {'id': 'e', 'summary': 'Sheet delivery', 'start': {'dateTime': '2026-12-27T23:30:00Z'},
             'end': {'dateTime': '2026-12-28T00:30:00Z'}}
    return calendar._receipt(SimpleNamespace(status_code=201, json=lambda: event),
                             {'id': 'cal'}, 'e', ZoneInfo(ctx.timezone))


def test_missing_fields_and_date_only():
    ctx = SimpleNamespace(timezone='America/New_York', language='en')
    spec = BY_NAME['create_task']
    assert saved.saved_line(spec, {'title': 'Requested'}, {}, ctx).startswith('Requested.')
    assert saved.saved_line(spec, {'title': 'Requested'}, {'task_id': 't'}, ctx).startswith(
        'The stored name was not returned.')
    event = {'summary': 'Fair', 'start': '2026-12-28', 'end': '2026-12-30'}
    assert saved.saved_line(BY_NAME['add_calendar_block'], {}, event, ctx) == (
        'Fair, Monday 28 Dec to Tuesday 29 Dec. It is in your Google Calendar.')
    event.update(start='2026-12-29T04:30:00Z', end='2026-12-29T05:30:00Z')
    assert saved.saved_line(BY_NAME['add_calendar_block'], {}, event, ctx) == (
        'Fair, Monday 28 Dec, 23:30 to Tuesday 29 Dec, 00:30. It is in your Google Calendar.')


def test_record_catalog_has_a_location_for_each_live_write():
    from services.brain.words import words
    records = {s.name for s in BY_NAME.values() if s.kind == 'record'}
    assert records == {'create_task', 'save_customer', 'add_calendar_block'}
    for name in records:
        assert words('work.where.' + name)
    assert words('work.saved.open') and words('work.saved.person_required')
