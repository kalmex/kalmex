"""The database scope and recorded identity of a tool invocation."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from services.agent.search_privacy import PrivateReads


class ToolContextUnavailable(RuntimeError):
    """The current scope cannot build or execute the tool context."""


@dataclass
class ToolContext:
    workspace_id: str
    person_id: str | None
    conversation_id: str
    turn_id: str | None = None
    job_id: str | None = None
    client: Any = field(default=None, repr=False)
    background: bool = False
    language: str = 'en'
    timezone: str = 'UTC'
    now: datetime | None = None
    attachments: tuple = ()
    research_results: list = field(default_factory=list)
    mapped_sites: set = field(default_factory=set, repr=False)
    page_menus: set = field(default_factory=set, repr=False)
    private_search: PrivateReads = field(default_factory=PrivateReads, repr=False)
    outside_read: bool = False
    # what the outside reads of this run were (S18 - HELD-ACTION-CARD D1): code-built {source, from} entries, the card's line
    outside_seen: list = field(default_factory=list)
    connection_notices: list = field(default_factory=list)
    question: str = ''
    search_person: str = field(default='', repr=False)
    map_words: tuple = field(default=(), repr=False)
    map_proof: dict | None = field(default=None, repr=False)
    selected_city: dict | None = None
    budget: Any = field(default=None, repr=False)       # the turn's spending; every paid call goes through it
    made: list = field(default_factory=list)            # documents made in this turn or job, saved with its reply
    customer_style: tuple = ()                          # the business's style for what is written for other people
    # the business context of the request or the work (services/business_context.py): every fact of the business a
    # tool needs, read once; None only where no tool reads a fact of the business
    business: Any = field(default=None, repr=False)
    source_figures: Any = field(default=None, repr=False)
    source_pointers: dict[str, dict] = field(default_factory=dict, repr=False)
    source_picture_urls: set[str] = field(default_factory=set, repr=False)  # checked picture addresses, for citations

    def require_client(self):
        if self.client is None:
            raise ToolContextUnavailable('An executable tool context needs a database client.')
        return self.client


def build(workspace_id: str, person_id: str | None, conversation_id: str, *, client=None,
          availability_only: bool = False, **details) -> ToolContext:
    """Use the current scope unless the caller already holds its scoped client."""
    if availability_only:
        if client is not None:
            raise ValueError('An availability-only context cannot carry a client.')
    elif client is None:
        from services.supabase_client import get_supabase
        client = get_supabase()
    ctx = ToolContext(workspace_id, person_id, conversation_id, client=client, **details)
    if not availability_only:
        ctx.require_client()
    return ctx


def worker_scope(client) -> bool:
    from services.background.job_client import WorkspaceBoundClient
    return isinstance(client, WorkspaceBoundClient)


def member_role(client, workspace_id, person_id) -> str | None:
    if worker_scope(client):
        query = client.table('workspace_members').select('role').eq('workspace_id', workspace_id)
    else:
        query = client.rpc('kalmex_workspace_members', {'p_workspace': workspace_id}).select('role')
    rows = query.eq('user_id', person_id).limit(1).execute().data or []
    return rows[0].get('role') if rows else None


def can_read_work(client, workspace_id, person_id, conversation_id) -> bool:
    """The database excludes trash and, for a signed-in person, the chats they may not read. The worker's read carries
    the server's rights, so the author-or-shared rule is applied here to the one row."""
    if not person_id or not conversation_id or not member_role(client, workspace_id, person_id):
        return False
    rows = client.rpc('kalmex_chat_read', {'p_user': workspace_id, 'p_chat': str(conversation_id)}) \
        .select('id,author_id,shared_at').execute().data or []
    if not rows or not worker_scope(client):
        return bool(rows)
    from uuid import UUID
    return rows[0].get('shared_at') is not None or str(rows[0].get('author_id')) == str(UUID(str(person_id)))
