"""The availability builder cannot execute tools and work never runs facts tools."""
import asyncio

import pytest

from services.agent import connectors, tool_context, work_read
from services.agent.tools import BY_NAME
from services.agent.trusted_links import TrustedLinks


def test_builder_requires_an_executable_database_client(monkeypatch):
    from services import supabase_client

    monkeypatch.setattr(supabase_client, 'get_supabase', lambda: None)
    with pytest.raises(tool_context.ToolContextUnavailable):
        tool_context.build('ws', 'person', 'chat')
    context = tool_context.build('ws', 'person', 'chat', availability_only=True)
    with pytest.raises(tool_context.ToolContextUnavailable):
        asyncio.run(work_read.read(BY_NAME['get_tasks'], {}, TrustedLinks(), conn=connectors.LIVE, ctx=context))
    with pytest.raises(tool_context.ToolContextUnavailable):
        asyncio.run(connectors.LIVE.act('create_task', {}, 'key', context))


def test_work_fact_tools_are_not_offered_and_the_provider_is_never_called(monkeypatch):
    from services.agent import memory

    def unavailable_provider():
        pytest.fail('a work tried to read or write facts through a tool')

    monkeypatch.setattr(memory, 'provider', unavailable_provider)
    context = tool_context.build('ws', 'author', 'chat', client=object(), background=True)
    for name in ('recall', 'remember'):
        with pytest.raises(connectors.NotConnected, match='can check it in the chat'):
            asyncio.run(connectors.LIVE.call(name, {'query': 'pricing'}, context))
