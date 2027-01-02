"""The database scope and recorded identity of a tool invocation."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


class ToolContextUnavailable(RuntimeError):
    """The current scope cannot build or execute the tool context."""


@dataclass
class ToolContext:
    workspace_id: str
    person_id: str | None
    conversation_id: str
    turn_id: str | None = None
    job_id: str | None = None               # the background job it runs in
    question: str = ''                      # the person's message, '' behind a card
    client: Any = field(default=None, repr=False)
    language: str = 'en'
    timezone: str = 'UTC'
    now: datetime | None = None
    # the business context of the request or the work (services/business_context.py): every fact of the business a
    # tool needs, read once; None only where no tool reads a fact of the business
    business: Any = field(default=None, repr=False)

    def require_client(self):
        if self.client is None:
            raise ToolContextUnavailable('An executable tool context needs a database client.')
        return self.client


def build(workspace_id: str, person_id: str | None, conversation_id: str, *, client=None, **details) -> ToolContext:
    """Use the current scope unless the caller already holds its scoped client."""
    if client is None:
        from services.supabase_client import get_supabase
        client = get_supabase()
    ctx = ToolContext(workspace_id, person_id, conversation_id, client=client, **details)
    ctx.require_client()
    return ctx
