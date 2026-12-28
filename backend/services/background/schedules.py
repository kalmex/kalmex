"""Every background schedule of Kalmex, run per business by the dispatcher.

The 25 loops that main.py used to start inside the web server (each a `while True` with its own sleep,
its own window arithmetic in one fixed time zone, and an in-memory "already ran today" guard) are
replaced by the entries of SCHEDULES below. The dispatcher (services/background/dispatcher.py) queues
one job per business, schedule and period; the job worker runs it in that business's own context, with
a database client bound to that business. docs/evidence/s11/LOOPS.md lists every old loop, what it does,
when, which outside action it takes, and the proposal: keep, merge or drop.

A schedule names:
  every      seconds between runs (interval), or
  window     (start hour, end hour) of the business's own clock, once per local day (or on `weekday`)
  needs      the connection settings a business must hold for it to run there (feature 1.3: each
             business's own accounts, services/connections.py), e.g. ('INSTAGRAM_ACCESS_TOKEN',)
  needs_any  it runs where the business holds at least one of these (an AI key of any provider)
  outbound   it sends messages: while the business's quiet hours last it is not queued (it runs once
             when they end), and any message it still sends is held by the outbox
  pending    optional: which businesses have anything to do (one cheap read for all), so a drain runs
             only where there is work
  enabled    False for the loops proposed for dropping (kept registered, off until the owner decides)
  quiet_exempt  its messages go out even during quiet hours (personal reminders: the person chose the time)

"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Awaitable, Callable

from services.background import clock

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Schedule:
    key: str
    run: Callable[[str], Awaitable]
    what: str
    every: int | None = None
    window: tuple[int, int] | None = None
    weekday: int | None = None           # Monday 0 ... Sunday 6, for weekly windows
    needs: tuple[str, ...] = ()          # connection settings it needs (services/connections.py)
    needs_any: tuple[str, ...] = ()      # ... or at least one of these
    outbound: bool = False
    enabled: bool = True
    decision: str = 'keep'               # keep | merge | drop (LOOPS.md)
    replaces: tuple[str, ...] = ()        # the old main.py loop keys this schedule replaces
    pending: Callable[[list[str]], Awaitable[set]] | None = None
    period_fn: Callable[[str, datetime], str | None] | None = None
    essential: bool = False              # never pauses at the spending cap
    quiet_exempt: bool = False           # its messages go out even in quiet hours (the person chose the time)
    max_attempts: int = 3
    beat: str | None = None              # the heartbeat key shown on the loops health page
    extra: dict = field(default_factory=dict)

    def period(self, workspace_id: str, now: datetime) -> str | None:
        """The period this schedule is due for now, in this business, or None (not due)."""
        if self.period_fn is not None:
            return self.period_fn(workspace_id, now)
        if self.every:
            return f'e{self.every}:{int(now.timestamp()) // self.every}'
        if self.window:
            local = clock.local_now(workspace_id, now)
            if self.weekday is not None and local.weekday() != self.weekday:
                return None
            if self.window[0] <= local.hour < self.window[1]:
                return local.date().isoformat()
        return None


# ------------------------------------------------------------------ helpers shared by the ticks

def connected_names(workspace_id: str | None = None) -> set[str]:
    """The connection settings a business holds (names only: no key is decrypted). For the screens and the
    loops health page; the dispatcher asks the database once per tick (services/connections.workspaces_with)."""
    from services.connections import listing
    try:
        return {item['name'] for item in listing(workspace_id) if item.get('set')}
    except Exception as exc:  # noqa: BLE001 - unknown: show every schedule
        logger.debug('connection listing unavailable: %s', type(exc).__name__)
        return set()


def runs_here(schedule: 'Schedule', names: set[str]) -> bool:
    return all(n in names for n in schedule.needs) and (
        not schedule.needs_any or any(n in names for n in schedule.needs_any))


async def chat_memory(uid: str):
    """The stored-file clean-up queue of this business's deleted chats."""
    from services.chat_memory import tick_workspace
    return await tick_workspace(uid)


async def chat_erase(uid: str):
    from services.chat_memory import erase_due
    return await erase_due(uid)


async def outbox_release(uid: str):
    """Messages held during this business's quiet hours, sent once they end."""
    from services.background.outbox import release_due
    return await release_due(uid)


# ------------------------------------------------------------------ demand: where there is work


async def _with_chat_memory_work(ids: list[str]) -> set:
    from services.chat_memory import workspaces_with_work
    return await workspaces_with_work(ids)


async def _with_due_chats(ids: list[str]) -> set:
    from services.chat_memory import workspaces_with_due_chats
    return await workspaces_with_due_chats(ids)


async def _with_held_messages(ids: list[str]) -> set:
    from services.background.outbox import workspaces_with_due
    due = await workspaces_with_due()
    return {w for w in ids if w in due}


async def agent_followup(uid: str):
    """Background work of the agent always ends with a receipt: close the receipts of jobs that ended."""
    from services.agent import background as agent
    return await agent.follow_up(uid)


async def _with_open_agent_work(ids: list[str]) -> set:
    from services.agent import background as agent
    return await agent.with_open_background(ids)


async def ai_model_lists(uid: str):
    """Each AI provider's current models, read with the business's own key (S10, feature 2.2: free list
    calls), stored, and every job type on a retired model moved to a working one with a notice."""
    from services.ai import model_lists
    report = await model_lists.refresh(uid, notify=True)
    return {'providers': {p: bool(v.get('ok')) for p, v in (report.get('providers') or {}).items()},
            'moves': sum(1 for m in report.get('moves') or [] if m.get('moved'))}



async def connection_health(uid: str):
    """Every connected account of the business: a valid token (refreshed when due, one refresh at a time), the
    provider's probe, the state recorded. A grant removed at the provider shows "Needs
    reconnecting" within one period; the chat says so at the next question."""
    from services.connectors.health import connection_health as run
    return await run(uid)


async def _with_connections(ids: list[str]) -> set:
    """Which businesses hold a connection: S23's read, 200 businesses a call (the ids go in the address)."""
    from services.connectors.health import workspaces_with_connections
    out: set = set()
    for start in range(0, len(ids), 200):
        out |= await workspaces_with_connections(ids[start:start + 200])
    return out


# ------------------------------------------------------------------ the registry

async def _with_expired_records(ids: list[str]) -> set:
    # Manual ticks and workers rolling out before the snapshot migration.
    from datetime import timedelta, timezone
    from services.supabase_client import get_supabase

    def read():
        cutoff = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
        db = get_supabase()
        due = set()
        for table in ('loops', 'kalmex_conversation_sources'):
            last = None
            while True:
                query = db.table(table).select('user_id').lte('deleted_at', cutoff)
                if last:
                    query = query.gt('user_id', last)
                rows = query.order('user_id').limit(500).execute().data or []
                if not rows:
                    break
                due.update(str(row['user_id']) for row in rows)
                last = rows[-1]['user_id']
        return due.intersection(ids)

    return await asyncio.to_thread(read)


async def recovery_expiry(uid: str):
    from services.feature_flags import flag_on
    from services.supabase_client import get_supabase
    if not flag_on('soft_delete', uid):
        return {'expired': 0}
    count = await asyncio.to_thread(lambda: get_supabase().rpc('kalmex_recovery_expire', {'p_user': uid}).execute().data)
    return {'expired': count}

SCHEDULES: list[Schedule] = [
    Schedule('recovery_expiry', recovery_expiry, 'expire deleted documents and loops after 30 days',
             every=3600, pending=_with_expired_records, essential=True),
    Schedule('chat_memory', chat_memory, 'stored files of deleted chats cleaned up', every=60,
             pending=_with_chat_memory_work, decision='merge', replaces=('chat_memory',)),
    Schedule('chat_erase', chat_erase, 'erase chats after the trash retention period', every=3600,
             pending=_with_due_chats, essential=True),
    Schedule('ai_model_lists', ai_model_lists, "each AI provider's current models, read with the business's key",
             window=(3, 24), needs_any=('ANTHROPIC_API_KEY', 'OPENAI_API_KEY', 'GOOGLE_API_KEY'), essential=True,
             replaces=()),
    Schedule('connection_health', connection_health, 'check every connected account of the business',
             every=900, pending=_with_connections, essential=True, replaces=()),
    Schedule('outbox_release', outbox_release, 'send messages held during quiet hours', every=60,
             pending=_with_held_messages, essential=True, replaces=()),
    # the agent runtime
    Schedule('agent_followup', agent_followup, 'close the receipts of background work that ended', every=60,
             pending=_with_open_agent_work, essential=True, replaces=()),
]

BY_KEY = {s.key: s for s in SCHEDULES}
KIND_PREFIX = 'schedule:'


def kind_of(schedule: Schedule) -> str:
    return KIND_PREFIX + schedule.key


def for_kind(kind: str) -> Schedule | None:
    return BY_KEY.get(kind[len(KIND_PREFIX):]) if kind.startswith(KIND_PREFIX) else None


async def run_scheduled(job: dict):
    """The job worker's handler for every schedule:<key> job."""
    kind = str(job.get('kind') or '')
    from services.background.retired import kind_retired
    if kind_retired(kind):
        from services.background.worker import PermanentFailure
        raise PermanentFailure(f'retired schedule {kind}: not run')
    schedule = for_kind(kind)
    if schedule is None:
        raise LookupError(f'unknown schedule {kind}')
    return await schedule.run(str(job['user_id']))
