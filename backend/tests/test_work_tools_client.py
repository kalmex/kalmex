"""An action is carried out with a database client or not at all."""
import asyncio

import pytest

from services.agent import connectors, tool_context


def test_builder_requires_an_executable_database_client(monkeypatch):
    from services import supabase_client

    monkeypatch.setattr(supabase_client, 'get_supabase', lambda: None)
    with pytest.raises(tool_context.ToolContextUnavailable):
        tool_context.build('ws', 'person', 'chat')


@pytest.mark.parametrize('tool', ['add_calendar_block', 'save_customer'])
def test_nothing_is_carried_out_without_one(monkeypatch, tool):
    from services.connectors import calendar

    async def reached(*args):
        pytest.fail('the calendar was asked')
    monkeypatch.setattr(calendar, 'add_event', reached)
    monkeypatch.setattr(connectors, '_save_customer', lambda *args: pytest.fail('a customer was written'))
    with pytest.raises(tool_context.ToolContextUnavailable):
        asyncio.run(connectors.act(tool, {'title': 'Block', 'name': 'Dana'}, 'key', tool_context.ToolContext('ws', 'person', 'chat')))
