"""Which workspace the running code works for, in requests and in background jobs.

An API request's workspace is set by the auth gate (services/auth.py). A background job sets it
itself, once per workspace it works on:

    from services.tenancy import for_each_workspace

    async def morning_brief_tick():
        await for_each_workspace('morning_brief', run_brief_for)      # run_brief_for(workspace_id)

    await for_each_workspace('telegram_poll', poll, needs=('TELEGRAM_BOT_TOKEN',))   # only the
                                                                                     # businesses with a bot

Each workspace has its own settings (services/workspace_settings.py: time zone, currency, language,
report recipients) and its own connections (services/connections.py: accounts, addresses, and keys
encrypted in the vault). Feature 1.3 replaced the single-business era's environment connections
(`business_env` and the `legacy_connections` flag): no business can reach another business's
accounts, because every connection is read for the workspace the code works for.
"""
from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Awaitable, Callable, Iterable, Optional

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class WorkspaceContext:
    workspace_id: str
    # Tests and offline single-business scripts only (tests/workspace_helpers.py): read connections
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

def author_role_now(workspace_id: str, author_id: Optional[str], client=None) -> Optional[str]:
    """The role a run's author holds in the business now (owner, admin, member): the one reader of it, for work
    in jobs and repeated requests. No author: None. Not readable, or no longer a member: 'member',
    the least, which grants nothing."""
    if not author_id:
        return None
    try:
        from services.stated_facts.provider import _viewer
        if callable(client) and not hasattr(client, 'table'):
            client = client()               # a reader of the client, called here so a missing one reads as unknown
        if client is None:
            try:                            # in a person's request the reader answers from the request's own principal
                from services.supabase_client import get_supabase
                client = get_supabase()
            except Exception:  # noqa: BLE001 - no server client here: the membership read below then fails to member
                client = None
        return str(_viewer(client, str(workspace_id), str(author_id)).role or 'member')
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


def sender_address() -> str:
    """The From address of a business's own e-mails: its connected mailbox when it has one, else the
    platform's sender (KALMEX_SMTP_FROM)."""
    from services.connections import connection
    return connection('GMAIL_FROM') or os.getenv('KALMEX_SMTP_FROM') or 'assistant@example.com'


async def owner_addresses(workspace_id: Optional[str] = None) -> list[str]:
    """Where a business's own reports and digests go: the report recipients an owner or admin chose
    in the workspace settings, else the sign-in addresses of the workspace's owners. Job worker only
    (reads the owners with the service key)."""
    import asyncio
    ws = workspace_id or current_workspace_id()
    if not ws:
        return []
    from services.workspace_settings import load
    settings = await asyncio.to_thread(load, ws)
    if settings.report_recipients:
        return list(settings.report_recipients)
    rows = await asyncio.to_thread(lambda: _service_db().rpc('kalmex_workspace_owner_emails',
                                                               {'p_workspace': ws}).execute().data or [])
    return [r if isinstance(r, str) else next(iter(r.values())) for r in rows if r]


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


async def most_recent_workspace() -> Optional[str]:
    """The workspace any member used most recently (job worker only: warm-ups)."""
    import asyncio

    def read():
        rows = (_service_db().table('workspace_members').select('workspace_id,last_used_at')
                .order('last_used_at', desc=True, nullsfirst=False).limit(1).execute().data or [])
        return str(rows[0]['workspace_id']) if rows else None
    return await asyncio.to_thread(read)


async def for_each_workspace(job: str, fn: Callable[[str], Awaitable], *, needs: Iterable[str] = ()) -> dict:
    """Run fn(workspace_id) once per workspace, each in its own workspace context with its settings
    and keys loaded; one workspace's failure never stops the others. With `needs`, only the
    workspaces that hold every named connection setting. Returns {workspace_id: result or the error
    text}."""
    from services import connections
    needs = tuple(needs or ())
    out: dict = {}
    for ws in await active_workspaces():
        with workspace_context(ws.workspace_id):
            try:
                await connections.warm(ws.workspace_id, keys=True)
                if needs and not connections.has_connection(*needs):
                    continue
                out[ws.workspace_id] = await fn(ws.workspace_id)
            except Exception as exc:  # noqa: BLE001 - one business must not stop the rest
                logger.error('%s failed for one workspace: %s', job, exc)
                out[ws.workspace_id] = f'error: {exc}'
    return out
