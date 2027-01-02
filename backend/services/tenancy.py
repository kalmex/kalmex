"""Which workspace the running code works for, in requests and in background jobs.

An API request's workspace is set by the auth gate (services/auth.py), a background job's by the job worker
(services/background/worker.py).

Each workspace has its own settings (services/workspace_settings.py: time zone, currency, language,
report recipients) and its own connections (services/connections.py: accounts, addresses, and keys
encrypted in the vault). No business can reach another business's
accounts, because every connection is read for the workspace the code works for.
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Optional

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class WorkspaceContext:
    workspace_id: str
    # Tests only (tests/workspace_helpers.py): read connections
    # from the process environment instead of the workspace's settings and vault. Production code
    # never sets it.
    environment_connections: bool = False
    role: Optional[str] = None
    person_id: Optional[str] = None
    country: Optional[str] = None


_ctx: ContextVar[Optional[WorkspaceContext]] = ContextVar('kalmex_workspace', default=None)


@contextmanager
def workspace_context(workspace_id: Optional[str], role: Optional[str] = None, person_id: Optional[str] = None,
                      environment_connections: bool = False, *, country: Optional[str] = None):
    token = _ctx.set(WorkspaceContext(str(workspace_id), bool(environment_connections), role, person_id, country)
                     if workspace_id else None)
    try:
        yield _ctx.get()
    finally:
        _ctx.reset(token)


def current_workspace() -> Optional[WorkspaceContext]:
    return _ctx.get()


# ------------------------------------------------------------------ every run carries its author

def member_role(client, workspace_id: str, person_id: str) -> str | None:
    """The person's role in the business now (None: not a member). A person's own token cannot read workspace_members:
    the hosted database grants the signed-in role no SELECT on it. With a person's token the role
    comes from the team list, the guarded function every member may call. A server's client (a background job's) has
    no signed-in person, so the team list refuses it; the membership is then read with the server's own client
    (get_supabase() outside a request: the job's bound client, or the trusted scope's), never with the client handed
    in, and never while serving a person's request."""
    try:
        rows = client.rpc('kalmex_workspace_members', {'p_workspace': str(workspace_id)}).execute().data or []
    except Exception:  # noqa: BLE001 - no signed-in person: a server's client
        rows = None
    if rows is not None:
        return next((str(r['role']) for r in rows if str(r.get('user_id')) == str(person_id) and r.get('role')), None)
    from services import supabase_client
    if supabase_client.in_request():
        return None
    rows = (supabase_client.get_supabase().table('workspace_members').select('role').eq('workspace_id', workspace_id)
            .eq('user_id', person_id).limit(1).execute().data or [])
    return (rows[0].get('role') if rows else None) or None


def author_role_now(workspace_id: str, author_id: Optional[str], client=None) -> Optional[str]:
    """The role a run's author holds in the business now (owner, admin, member): the one reader of it, for work
    in jobs and repeated requests. No author: None. Not readable, or no longer a member: 'member',
    the least, which grants nothing."""
    if not author_id:
        return None
    try:
        if callable(client) and not hasattr(client, 'table'):
            client = client()               # a reader of the client, called here so a missing one reads as unknown
        if client is None:
            try:                            # in a person's request the reader answers from the request's own principal
                from services.supabase_client import get_supabase
                client = get_supabase()
            except Exception:  # noqa: BLE001 - no server client here: the membership read below then fails to member
                client = None
        from services.auth import principal
        who = principal()
        if who is not None and str(who.workspace_id) == str(workspace_id) and str(who.person_id) == str(author_id):
            return who.role or 'member'
        return member_role(client, str(workspace_id), str(author_id)) or 'member'
    except Exception as exc:  # noqa: BLE001 - unknown: the least, who grants nothing
        logger.warning("the role of a run's author was not read (%s)", type(exc).__name__)
        return 'member'


@asynccontextmanager
async def run_as_author(workspace_id: str, author_id: Optional[str], client=None):
    """Run the block for this workspace as its author: the author's person and the role read now. Every run outside
    a person's own request enters it (a piece of work, a background job, a repeated request), so the one door to
    the private accounts (services/private_account_access.py) judges the run by who it is for. No author: the
    context holds no person and no role, and every private account refuses it."""
    import asyncio
    role = await asyncio.to_thread(author_role_now, workspace_id, author_id, client) if author_id else None
    current = _ctx.get()
    environment = bool(current and current.environment_connections and current.workspace_id == str(workspace_id))
    with workspace_context(workspace_id, role, str(author_id) if author_id else None,
                           environment_connections=environment,
                           country=current.country if (current and current.workspace_id == str(workspace_id)
                                                       and current.person_id == author_id) else None) as ctx:
        yield ctx


def current_workspace_id() -> Optional[str]:
    ctx = _ctx.get()
    return ctx.workspace_id if ctx else None


# ------------------------------------------------------------------ the job worker's view (service key)

def _service_db():
    from services.supabase_client import service_client
    return service_client()


async def active_workspaces() -> list[WorkspaceContext]:
    """Every workspace with at least one member (job worker only)."""
    import asyncio

    def read():
        members = _service_db().table('workspace_members').select('workspace_id').execute().data or []
        return [WorkspaceContext(ws) for ws in sorted({str(m['workspace_id']) for m in members})]
    return await asyncio.to_thread(read)
