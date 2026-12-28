"""The dispatcher: one per worker process, queues every due schedule for every business.

Every TICK_SECONDS it reads the candidate businesses (one worker snapshot), asks each schedule whether it is due in each
business on that business's own clock (services/background/schedules.py), and queues the due ones in
one database call (enqueue_kalmex_scheduled_jobs). The database keeps one job per business, schedule
and period, so two worker processes, a restart, or a tick that runs twice never queue a period twice;
and an older period still waiting is superseded, so a schedule that was due ten times while the worker
was down runs once when it is back.

Schedules that send messages (`outbound`) are not queued while the business's quiet hours last; the
first period after they end is.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime

from services.background import clock
from services.background.schedules import SCHEDULES, Schedule, kind_of

logger = logging.getLogger(__name__)
TICK_SECONDS = 20

# Only the schedules of built features are queued (services/background/retired.py). Every other entry of
# SCHEDULES is a routine of the imported older product (briefs, digests, posting, mailbox reading, reminders ...):
# it is never queued here, and on the first tick whatever is left of it is cancelled.
from services.background.retired import (KEPT_SCHEDULES, REMOVED_SCHEDULES, OPEN_STATES, RETIRED_CHILD_KINDS,  # noqa: E402
                                         AGENT_CYCLE_PREFIX, job_retired)

HELD_PAGE = 1000


def kept(schedule: Schedule) -> bool:
    return schedule.enabled and schedule.key in KEPT_SCHEDULES


class Dispatcher:
    def __init__(self, schedules: list[Schedule] | None = None, now=clock.utcnow):
        # an explicit list (tests, one schedule run by hand) is taken as given; the registry only its kept part
        self.schedules = ([s for s in schedules if s.enabled] if schedules is not None
                          else [s for s in SCHEDULES if kept(s)])
        self.retire_pending = schedules is None
        self.now = now
        self._queued: dict[tuple[str, str], str] = {}     # (business, schedule) -> last period queued here

    async def retire(self) -> dict:
        """Once per process: every job of a retired routine that has not ended (waiting, working, or waiting for
        an answer; the schedule's own jobs and their child work) is cancelled, and every message such a job held
        for the end of quiet hours is dropped. The worker refuses them too (services/background/worker.py)."""
        from datetime import datetime, timezone
        from services.supabase_client import get_supabase
        retired = sorted(REMOVED_SCHEDULES | ({s.key for s in SCHEDULES} - KEPT_SCHEDULES))

        def run():
            db = get_supabase()
            stamp = {'status': 'cancelled', 'updated_at': datetime.now(timezone.utc).isoformat()}
            jobs = (db.table('kalmex_jobs').update(stamp).in_('schedule_key', retired)
                    .in_('status', list(OPEN_STATES)).execute().data or [])
            jobs += (db.table('kalmex_jobs').update(stamp).in_('kind', sorted(RETIRED_CHILD_KINDS))
                     .in_('status', list(OPEN_STATES)).execute().data or [])
            jobs += (db.table('kalmex_jobs').update(stamp).like('kind', AGENT_CYCLE_PREFIX + '%')
                     .in_('status', list(OPEN_STATES)).execute().data or [])
            dropped, last = [], None
            while True:                      # every held message, a page at a time
                q = db.table('kalmex_outbox').select('id,job_id').eq('status', 'held').not_.is_('job_id', 'null')
                if last is not None:
                    q = q.gt('id', last)
                held = q.order('id').limit(HELD_PAGE).execute().data or []
                if not held:
                    break
                last = held[-1]['id']
                ids = sorted({str(r['job_id']) for r in held})
                gone = set()
                for start in range(0, len(ids), 200):
                    rows = (db.table('kalmex_jobs').select('id,kind,schedule_key').in_('id', ids[start:start + 200])
                            .execute().data or [])
                    gone |= {str(r['id']) for r in rows if job_retired(r)}
                dropped += [r['id'] for r in held if str(r['job_id']) in gone]
                if len(held) < HELD_PAGE:
                    break
            for start in range(0, len(dropped), 200):
                db.table('kalmex_outbox').update({'status': 'cancelled'}).in_('id', dropped[start:start + 200]) \
                    .eq('status', 'held').execute()
            return {'jobs_cancelled': len(jobs), 'messages_dropped': len(dropped)}
        got = await asyncio.to_thread(run)
        if got['jobs_cancelled'] or got['messages_dropped']:
            logger.info('retired schedules: %s', got)
        return got

    async def workspaces(self):
        from services.tenancy import active_workspaces
        return await active_workspaces()

    def due(self, workspaces, now: datetime, demand: dict[str, set] | None = None,
            holders: dict[str, set] | None = None) -> list[dict]:
        items = []
        for s in self.schedules:
            for w in workspaces:
                ws = w.workspace_id
                if s.needs and holders is not None and not all(ws in holders.get(n, ()) for n in s.needs):
                    continue                 # the business does not hold the connection it works on
                if s.needs_any and holders is not None and not any(ws in holders.get(n, ()) for n in s.needs_any):
                    continue
                if demand is not None and s.key in demand and ws not in demand[s.key]:
                    continue
                period = s.period(ws, now)
                if period is None:
                    continue
                if s.outbound and clock.in_quiet_hours(ws, now):
                    continue
                if self._queued.get((ws, s.key)) == period:
                    continue
                items.append({'user_id': ws, 'schedule': s.key, 'period': period, 'kind': kind_of(s),
                              'request': s.what, 'essential': s.essential, 'max_attempts': s.max_attempts,
                              'context': {'schedule': s.key, 'period': period, 'what': s.what,
                                          **({'quiet_exempt': True} if s.quiet_exempt else {})}})
        return items

    async def demand(self, workspaces) -> dict[str, set]:
        out = {}
        ids = [w.workspace_id for w in workspaces]
        for s in self.schedules:
            if s.pending is None or not ids:
                continue
            try:
                out[s.key] = set(await s.pending(ids))
            except Exception as exc:  # noqa: BLE001 - retry the probe next tick
                out[s.key] = set()
                logger.warning('demand of %s unavailable: %s', s.key, type(exc).__name__)
        return out

    def names(self):
        return sorted({n for s in self.schedules for n in (*s.needs, *s.needs_any)})

    async def holders(self) -> dict[str, set]:
        """Which businesses hold each connection setting a schedule needs (one read per setting a tick)."""
        from services.connections import workspaces_with
        names = self.names()
        out = {}
        for name in names:
            try:
                out[name] = set(await asyncio.to_thread(workspaces_with, name))
            except Exception as exc:  # noqa: BLE001 - unknown: nobody runs it this tick
                logger.warning('holders of %s unavailable: %s', name, type(exc).__name__)
                out[name] = set()
        return out

    async def tick(self, now: datetime | None = None, *, inputs=None) -> dict:
        now = now or self.now()
        if self.retire_pending:
            try:
                await self.retire()
                self.retire_pending = False
            except Exception as exc:  # noqa: BLE001 - tried again on the next tick
                logger.warning('retiring old schedules failed: %s', type(exc).__name__)
        from services.tenancy import WorkspaceContext
        workspaces = (await self.workspaces() if inputs is None else
                      [WorkspaceContext(ws) for ws in inputs['members']])
        if not workspaces:
            return {'queued': 0, 'superseded': 0, 'checked': 0}
        from services.workspace_settings import load_many
        try:                                 # each business's zone decides what is due: read together, not one by one
            # Only windowed schedules use the local clock. Fixed intervals use UTC.
            if inputs is None or any(s.outbound or s.period_fn or (s.window and not s.needs_any)
                                     for s in self.schedules):
                zones = [w.workspace_id for w in workspaces]
            else:
                zones = [ws for _, ws in inputs['holders']]
            if zones:
                await asyncio.to_thread(load_many, zones)
        except Exception as exc:  # noqa: BLE001 - each is then read on its own, as before
            if inputs is not None:
                raise   # no fan-out across businesses during an outage
            logger.warning('settings of the businesses unavailable: %s', type(exc).__name__)
        if inputs is None:  # one-off ticks, including custom schedules with their own probes
            demand, holders = await self.demand(workspaces), await self.holders()
        else:
            demand = {k: set(ids) for k, ids in inputs['demand'].items()}
            holders = {name: set() for name in self.names()}
            for name, ws in inputs['holders']:
                holders[name].add(ws)
            for schedule in self.schedules:
                if schedule.pending and schedule.key not in demand:
                    demand[schedule.key] = await schedule.pending(inputs['members'])
        items = self.due(workspaces, now, demand, holders)
        if not items:
            return {'queued': 0, 'superseded': 0, 'checked': len(workspaces)}
        from services.supabase_client import get_supabase
        result = {'queued': 0, 'superseded': 0}
        for start in range(0, len(items), 1000):
            batch = items[start:start + 1000]
            got = await asyncio.to_thread(lambda b=batch: get_supabase().rpc(
                'enqueue_kalmex_scheduled_jobs', {'p_items': b}).execute().data) or {}
            result['queued'] += int(got.get('queued') or 0)
            result['superseded'] += int(got.get('superseded') or 0)
            for item in batch:
                self._queued[(item['user_id'], item['schedule'])] = item['period']
        if result['queued']:
            from services.work_wakeup import jobs
            jobs.notify()
        return {**result, 'checked': len(workspaces)}
