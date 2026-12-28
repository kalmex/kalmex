import asyncio
from pathlib import Path
from types import SimpleNamespace

import psycopg


def test_a_kept_picture_reading_is_the_same_persons_only(app_stack, monkeypatch):
    from services import ai, page_reader
    from services.agent.connectors import ToolContext
    from services.background.job_client import WorkspaceBoundClient
    from services.tenancy import workspace_context

    author, workspace = app_stack.owner_with_workspace('Page source fixture')
    other = app_stack.sign_up()
    stack = app_stack.stack
    with psycopg.connect(stack.dsn(), autocommit=True) as db:
        db.execute("insert into workspace_members(workspace_id,user_id,role) values (%s,%s,'member')",
                   (workspace, other.user_id))
    client = WorkspaceBoundClient(workspace, stack.url, stack.service_key)
    own = ToolContext(workspace, author.user_id, 'chat', client=client)
    peer = ToolContext(workspace, other.user_id, 'chat', client=client)
    page = 'https://example.com/menu'
    images = Path(__file__).resolve().parents[2] / 'backend/tests/fixtures/pages'

    asked = []

    async def vision(*args, **kwargs):
        asked.append(1)
        return SimpleNamespace(text=ai.Message.assistant('{"fields":[{"name":"Taco","value":"$7.50"}],"tables":[],"text":[]}').parts[0].text, cost_usd=0,
                               response=SimpleNamespace(finish_reason='stop'))

    def read(ctx):
        before = len(asked)
        got = asyncio.run(page_reader.picture_source(ctx, page, 'https://example.com/menu-tacos.png', 'image/png',
                                                     (images / 'menu-tacos.png').read_bytes()))
        return got.text, len(asked) - before

    monkeypatch.setattr('services.ai.router.run', vision)
    with workspace_context(workspace, person_id=author.user_id):
        first, calls = read(own)
        assert calls and read(own) == (first, 0), 'the same person: read once, kept'
        assert read(peer)[1], 'what is kept for one person is never handed to another'


