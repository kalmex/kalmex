"""The job worker: its own process (backend/worker.py), never inside the web server.

    python worker.py                      # from backend/: claims, runs, dispatches, recovers
    python worker.py --no-dispatch --no-platform --plugin some.module   (tests)

One loop claims jobs from the one queue (public.kalmex_jobs) fairly across businesses
(claim_kalmex_job_fair: the business with the fewest running jobs first, at most PER_WORKSPACE at once,
CONCURRENCY in all), and runs each one:

  - in its business's own context (services.tenancy.workspace_context), with a database client bound to
    that business (services.supabase_client.bound_job): the job reads and changes nothing of another;
  - with its lease renewed every LEASE/3 seconds; a job whose worker is killed is taken back by any
    worker once the lease is LEASE*STALE_FACTOR seconds old (requeue_stale_kalmex_jobs) and runs again;
    outside actions it already took are found, never repeated (services/background/actions.py);
  - a failure is retried after a growing pause until the job's own max_attempts, then the job is
    'failed' with the reason; a worker told to stop (SIGTERM, SIGINT, a deploy) gives its running jobs
    back without counting the attempt.

The same process runs the dispatcher (services/background/dispatcher.py) and the platform services that
are not per business (housekeeping and the sign-in alerts), each restarted if it ever stops.
"""
from __future__ import annotations

import asyncio
import contextvars
import logging
import os
import socket
import time
import uuid
from typing import Awaitable, Callable

from services import durable_jobs
from services.work_wakeup import jobs
from services.background.backoff import Backoff

logger = logging.getLogger('kalmex.worker')

Handler = Callable[[dict], Awaitable]
# this process's worker id: every kind is claimed with it and the self-managed kinds check their lease by it
WORKER_ID = f'{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}'
HANDLERS: dict[str, tuple[Handler, bool]] = {}      # kind -> (handler, self_managed)


def register(kind: str, handler: Handler, *, self_managed: bool = False):
    HANDLERS[kind] = (handler, self_managed)


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


def register_builtin():
    """Every kind Kalmex runs: the kept schedules and the agent runtime's kinds. The retired routines of the
    imported product are neither registered nor claimed (services/background/retired.py)."""
    from services.background import schedules
    from services.background.retired import kind_retired
    for s in schedules.SCHEDULES:
        if s.enabled and not kind_retired(schedules.kind_of(s)):
            register(schedules.kind_of(s), schedules.run_scheduled)
    # the agent runtime: long work handed off by a turn, and requests repeated on a schedule
    from services.agent import background as agent_background, handlers as _agent_handlers  # noqa: F401
    register(agent_background.KIND, agent_background.run_job, self_managed=True)
    register(agent_background.RUN_KIND, agent_background.run_job, self_managed=True)


# ------------------------------------------------------------------ the saved-work primitives for Kalmex code
# The one door from Kalmex code into the saved work (services/durable_jobs.py) and the claiming worker's id: the
# agent runtime queues, reports on and finishes its own jobs through these four, so it imports no older
# module itself. A self-managed handler runs inside job_run, so the job's own worker id is the one that claimed it.

def worker_id() -> str:
    from services.background.context import current_worker
    return current_worker() or WORKER_ID


async def queue_job(workspace_id: str, *, kind: str, request: str, context: dict | None = None,
                    dedupe_key: str = '', author_id: str | None = None) -> dict:
    """`author_id`: the person the job runs for, written in the job's own column. A
    person's insert gets the signed-in person whatever is sent (supabase/review/20261206200100_job_author_stamped.sql);
    the server's own jobs name the author of the record they come from (a schedule row). None: a job no person made."""
    return await durable_jobs.create(workspace_id, kind=kind, request=request, context=context, dedupe_key=dedupe_key,
                                     author_id=author_id)


async def job_progress(job_id: str, progress: dict) -> dict:
    """Raises LookupError when this worker no longer holds the job (it was taken over or cancelled)."""
    return await durable_jobs.set_progress(job_id, worker_id(), progress)


async def finish_job(job_id: str, result: dict) -> dict:
    return await durable_jobs.complete(job_id, worker_id(), result)

class PermanentFailure(RuntimeError):
    """A job failure that another attempt cannot fix (the job is failed at once with this reason)."""


def failure_text(exc: BaseException) -> str:
    from voice_worker.log_security import redact
    text = str(exc).strip()
    return redact(f'{type(exc).__name__}: {text}' if text else type(exc).__name__)[:500]


def _advance(deadline: float, period: float, now: float) -> float:
    """Skip missed slots without shifting one clock away from the other clocks."""
    if deadline == 0:
        return now + period
    missed = max(0, int((now - deadline) // period))
    return deadline + (missed + 1) * period


class Worker:
    def __init__(self, *, worker_id: str | None = None, concurrency: int | None = None,
                 per_workspace: int | None = None, poll: float | None = None, lease: float | None = None,
                 dispatch: bool = True, inline: bool = False, platform: bool = True, retry_base: float | None = None):
        from services.supabase_client import issue_worker_key
        # the key of the worker's own calls (claim, retry, release, requeue, heartbeat): issued here, outside
        # every job, and held by this object only (a job's code never gets one: services/supabase_client.py)
        self.__key = issue_worker_key()
        self.worker_id = worker_id or WORKER_ID
        self.concurrency = max(1, int(concurrency or _env_float('KALMEX_WORKER_CONCURRENCY', 4)))
        self.per_workspace = max(1, int(per_workspace or _env_float('KALMEX_WORKER_PER_WORKSPACE', 2)))
        self.poll = max(0.05, poll or _env_float('KALMEX_WORKER_POLL_SECONDS', 2.0))
        # Only an inline worker shares every local enqueue signal. Hosted
        # PostgREST has no subscription connection we can reuse for LISTEN.
        self.inline = inline
        self.idle_limit = 30.0 if inline else 5.0
        if self.poll < 2:
            self.idle_limit = self.poll
        self.poll = min(self.poll, self.idle_limit)
        self.lease = max(1.0, lease or _env_float('KALMEX_WORKER_LEASE_SECONDS', 60.0))
        self.stale = max(5, int(self.lease * 3))
        self.retry_base = retry_base if retry_base is not None else _env_float('KALMEX_JOB_RETRY_SECONDS', 30.0)
        self.dispatcher = None
        if dispatch:
            from services.background.dispatcher import Dispatcher
            self.dispatcher = Dispatcher()
        self.platform = platform
        self.running: dict[asyncio.Task, dict] = {}
        self.stopping = False
        self.settings_sent = False
        self.stats = {'claimed': 0, 'completed': 0, 'retried': 0, 'failed': 0, 'released': 0}
        from datetime import datetime, timezone
        self.started_at = datetime.now(timezone.utc).isoformat()
        # Process liveness has a 120s window. Running jobs renew independently at lease/3.
        self.beat_every = max(1.0, _env_float('KALMEX_WORKER_HEARTBEAT_SECONDS', 90.0))

    # ---------------------------------------------------------------- database calls (worker's own key)
    async def tick(self, *, beat, maintain, dispatch, claim):
        sha = (os.getenv('GIT_SHA') or os.getenv('RAILWAY_GIT_COMMIT_SHA') or '')[:12]
        return await asyncio.to_thread(self._rpc, 'kalmex_worker_tick', {
            'p_worker': self.worker_id, 'p_kinds': sorted(HANDLERS), 'p_workspace_limit': self.per_workspace,
            'p_claim': claim, 'p_stale_seconds': self.stale if maintain else None,
            'p_release': os.getenv('KALMEX_RELEASE') or sha, 'p_version': sha,
            'p_started_at': self.started_at if beat else None, 'p_jobs_done': self.stats['completed'],
            'p_names': self.dispatcher.names() if dispatch else None})

    def _rpc(self, name: str, params: dict):
        """The worker's own calls (WORKER_FUNCTIONS). Never inside a job's bound context: there every client is
        the job's (it refuses them, and so does the database), and nothing here reopens the plain key."""
        from services.supabase_client import bound_workspace, get_supabase
        if bound_workspace() is not None:
            raise RuntimeError("the job worker's own calls never run inside a job")
        with self.own_calls():
            return get_supabase().rpc(name, params).execute().data

    def own_calls(self):
        """The worker's own database calls: the plain service key in the scope job:worker, with this worker's
        key (never inside a job: supabase_client.worker_calls refuses there)."""
        from services.supabase_client import worker_calls
        return worker_calls(self.__key)

    async def claim(self) -> dict | None:
        rows = await asyncio.to_thread(self._rpc, 'claim_kalmex_job_fair', {
            'p_worker': self.worker_id, 'p_kinds': sorted(HANDLERS), 'p_workspace_limit': self.per_workspace})
        return (rows or [None])[0]

    def _start_job(self, job):
        self.stats['claimed'] += 1
        # No caller's workspace or database credentials pass to the next job.
        task = asyncio.get_running_loop().create_task(self.execute(job), context=contextvars.Context())
        self.running[task] = job

    async def execute(self, job: dict):
        from services.background.retired import job_retired
        if job_retired(job):
            await self.cancel_retired(job)
            return
        from services.background.context import job_run
        from services.supabase_client import bound_job
        from services import connections
        from services.tenancy import run_as_author
        handler, self_managed = HANDLERS[job['kind']]
        ws = str(job['user_id'])
        # every run carries its author: a job a person's request made (long work, a
        # repeated request) runs as that person, with the role read now; a job no person made (the kept schedules)
        # runs with no author, and every private account refuses it. The author is the job's stamped column, written by
        # the database from who wrote the row, never its context, which a person may write (fix 3, H1). Whose authority each kind
        # runs with is the table's (job_fields.json, fix 4): a kind with no entry, or a routine of the server that a
        # person wrote, is refused here before it runs.
        from services.background import job_fields
        try:
            author = job_fields.run_author(job)
        except PermanentFailure as exc:
            with self.own_calls():
                await self._failed(job, exc)
            return
        started = time.monotonic()
        cancelled, failure = None, None
        with bound_job(ws, f"job:{job['kind'].split(':')[0]}"):
            async with run_as_author(ws, author):
                with job_run(job, self.worker_id), self._usage(job):
                    # the business's own settings (its zone, language, currency) and keys, read
                    # with the job's client, so the job's code formats and connects for its own business only
                    await connections.warm(ws, keys=True)
                    work = asyncio.ensure_future(handler(job))
                    renew = asyncio.ensure_future(self._renew(job, work))
                    try:
                        result = await work
                        if job.get('_spending_cap'):
                            await self._pause(job)
                            return
                        if not self_managed:
                            await durable_jobs.complete(job['id'], self.worker_id,
                                                        result if isinstance(result, dict) else {'result': result})
                        self.stats['completed'] += 1
                        logger.info('job %s %s done in %.1fs', job['kind'], job['id'], time.monotonic() - started)
                    except asyncio.CancelledError as exc:
                        work.cancel()
                        cancelled = exc
                    except Exception as exc:  # noqa: BLE001 - the job's own failure, recorded on the job
                        if (job.get('_spending_cap')
                                or type(exc).__name__ == 'SpendingCapReached'):
                            job.setdefault('_spending_cap', getattr(exc, 'summary', {}) or {'cap': 'reached'})
                            await self._pause(job)
                        else:
                            failure = exc
                    finally:
                        renew.cancel()
        # the worker's own calls about the attempt, outside the job's bound context (fix round 2: no helper a
        # job's code could call opens the worker's key; the job ran with its own business's client only)
        with self.own_calls():
            if cancelled is not None:
                if self.stopping:
                    await asyncio.to_thread(self._rpc, 'release_kalmex_job',
                                            {'p_job': job['id'], 'p_worker': self.worker_id})
                    self.stats['released'] += 1
                    logger.info('job %s given back for the next worker', job['id'])
                raise cancelled
            if failure is not None:
                await self._failed(job, failure)

    async def cancel_retired(self, job: dict):
        """A job of a retired routine reached the worker anyway (given back at a deploy, requeued, retried, or
        claimed by an older release's list): it is cancelled, never run."""
        from datetime import datetime, timezone
        from services.supabase_client import get_supabase
        with self.own_calls():
            await asyncio.to_thread(lambda: get_supabase().table('kalmex_jobs').update({
                'status': 'cancelled', 'failure_reason': 'retired routine (S111): not run',
                'updated_at': datetime.now(timezone.utc).isoformat()}).eq('id', job['id']).execute())
        self.stats['retired'] = self.stats.get('retired', 0) + 1
        logger.info('job %s %s cancelled: a retired routine', job.get('kind'), job.get('id'))

    def _usage(self, job):
        from contextlib import nullcontext
        try:
            from services.usage.tags import usage_tag
        except ImportError:
            return nullcontext()
        return usage_tag(feature=job['kind'], build=f"job:{job['id']}")

    async def _pause(self, job: dict):
        """Optional work refused at the spending cap: the job waits paused (status 'waiting' with
        paused_at: the fair claim skips it this month; the attempt does not count) and starts again when an
        owner or admin raises the cap or the month turns; the owner is told once a month."""
        from datetime import datetime, timezone
        from services.supabase_client import get_supabase
        from services.locale_format import format_money
        cap = job.get('_spending_cap') or {}
        reason = ('Paused at the monthly spending cap'
                  + (f" ({format_money('money', float(cap.get('spent', 0)) + float(cap.get('reserved', 0)), 'USD')} "
                     f"of {format_money('money', cap['cap'], 'USD')})"
                     if cap.get('cap') not in (None, 'reached') else ''))
        await asyncio.to_thread(lambda: get_supabase().table('kalmex_jobs').update({
            'status': 'waiting', 'paused_at': datetime.now(timezone.utc).isoformat(), 'paused_reason': reason,
            'worker_id': None, 'heartbeat_at': None,
            'attempt_count': max(0, int(job.get('attempt_count') or 1) - 1),
            'updated_at': datetime.now(timezone.utc).isoformat()})
            .eq('id', job['id']).in_('status', ['working', 'failed']).execute())
        self.stats['paused'] = self.stats.get('paused', 0) + 1
        logger.info('job %s %s paused at the spending cap', job['kind'], job['id'])
        try:
            from services.fired_ledger import first_time
            month = datetime.now(timezone.utc).strftime('%Y-%m')
            ws = str(job['user_id'])
            if await first_time(ws, 'spending_cap', month):
                text = ("Kalmex reached this business's monthly spending cap. Optional background work is paused "
                        'until the cap is raised (Usage and spending) or the month turns.')
                # the notice the owner sees among the things that need them (no Telegram or push message)
                await asyncio.to_thread(lambda: get_supabase().table('activity').insert({
                    'user_id': ws, 'kind': 'spending_cap', 'actor': 'kalmex', 'summary': text,
                    'detail': {'cap': cap}, 'needs_action': True}).execute())
        except Exception as exc:  # noqa: BLE001 - the pause holds even when the notice cannot go out
            logger.warning('spending cap notice failed: %s', type(exc).__name__)

    async def _failed(self, job: dict, exc: Exception):
        from services.background.actions import ActionUncertain, LeaseLost
        if isinstance(exc, LeaseLost):
            logger.warning('job %s moved to another worker; this attempt stops', job['id'])
            return
        reason = failure_text(exc)
        permanent = isinstance(exc, (PermanentFailure, ActionUncertain))
        delay = self.retry_base * (2 ** max(0, int(job.get('attempt_count') or 1) - 1))
        from services.security_errors import UsageUnavailable
        retry = {'p_job': job['id'], 'p_worker': self.worker_id, 'p_reason': reason,
                 'p_delay_seconds': int(round(min(delay, 3600))), 'p_keep_attempt': True,
                 'p_ledger_ceiling': None, 'p_permanent': permanent}
        if isinstance(exc, UsageUnavailable):
            retry.update(p_delay_seconds=60, p_keep_attempt=False, p_ledger_ceiling=1920)
        got = await asyncio.to_thread(self._rpc, 'retry_kalmex_job', retry) or {}
        outcome = got.get('outcome')
        if outcome == 'not_owned':
            return
        self.stats['failed' if outcome == 'failed' else 'retried'] += 1
        logger.warning('job %s %s attempt %s failed (%s): %s', job['kind'], job['id'], job.get('attempt_count'),
                       outcome, reason[:200])

    async def _renew(self, job: dict, work: asyncio.Future):
        while not work.done():
            await asyncio.sleep(self.lease / 3)
            try:
                await durable_jobs.heartbeat(job['id'], self.worker_id)
            except LookupError:
                if not work.done():
                    logger.warning('job %s is no longer this worker\'s (cancelled or taken over)', job['id'])
                    work.cancel()
                return
            except Exception as exc:  # noqa: BLE001 - a missed renewal is retried on the next beat
                logger.debug('lease renewal failed: %s', type(exc).__name__)

    # ---------------------------------------------------------------- the loop
    async def run(self, stop: asyncio.Event):
        if not HANDLERS:
            register_builtin()
        platform = await self.start_platform() if self.platform else []
        from services.background.dispatcher import TICK_SECONDS
        from services.supabase_client import service_scope
        next_maintenance = next_beat = next_claim = 0.0
        next_dispatch = 0.0 if self.dispatcher else float('inf')
        interval = self.poll
        retry = Backoff()
        stop_wait = asyncio.ensure_future(stop.wait())
        wake = None
        observed = jobs.version()
        try:
            while not stop.is_set():
                if observed != jobs.version():
                    next_claim = 0.0
                    interval = self.poll
                    observed = jobs.version()
                now = time.monotonic()
                # Coalesce close deadlines without letting a claim, dispatch or recovery slip.
                due = now + 0.05
                beat, maintain, dispatch = due >= next_beat, due >= next_maintenance, due >= next_dispatch
                # A timer can wake the loop for a heartbeat without forcing an inline claim.
                room = len(self.running) < self.concurrency
                claim = room and (due >= next_claim or maintain or (beat and self.idle_limit <= 5))
                try:
                    result = await self.tick(beat=beat, maintain=maintain, dispatch=dispatch, claim=claim)
                    if beat:
                        if not self.settings_sent:
                            from services.runtime_settings import configured, BACKGROUND
                            try:
                                self.settings_sent = await asyncio.to_thread(
                                    self._rpc, 'kalmex_report_worker_settings',
                                    {'p_worker': self.worker_id, 'p_names': configured(BACKGROUND)})
                            except Exception:
                                # Rolling release: an older database cannot accept the report yet.
                                self.settings_sent = False
                        next_beat = _advance(next_beat, self.beat_every, now)
                    if maintain:
                        next_maintenance = _advance(next_maintenance, min(self.lease, 30.0), now)
                    found = result['job']
                    if found:
                        self._start_job(found)
                    if dispatch:
                        with service_scope('job:dispatcher'):
                            await self.dispatcher.tick(inputs=result['dispatch'])
                        next_dispatch = _advance(next_dispatch, TICK_SECONDS, now)
                    if found or observed != jobs.version():
                        # Drain available slots. Observe before reading to close the read/sleep race.
                        while len(self.running) < self.concurrency and not stop.is_set():
                            observed = jobs.version()
                            job = await self.claim()
                            if not job:
                                break
                            self._start_job(job)
                        interval = self.poll
                        next_claim = time.monotonic() + interval
                    elif claim:
                        # A separate web process cannot signal this event loop. While
                        # a person is present retain the original claim cadence, even
                        # on the first job after a long time looking at an idle page.
                        if not self.inline and result.get('active'):
                            interval = self.poll
                        next_claim = now + interval
                        interval = min(self.idle_limit, interval * 2)
                    retry.reset()
                except Exception as exc:  # noqa: BLE001 - wakes cannot bypass an outage cooldown
                    logger.warning('worker waiting for the database: %s', type(exc).__name__)
                    await asyncio.wait({stop_wait}, timeout=retry.failed(self.poll))
                    next_claim = 0.0
                else:
                    deadline = min(next_beat, next_maintenance, next_dispatch)
                    if len(self.running) < self.concurrency:
                        deadline = min(deadline, next_claim)
                    wake = asyncio.ensure_future(jobs.wait(observed, timeout=max(0, deadline - time.monotonic())))
                    await asyncio.wait({wake, stop_wait, *self.running}, return_when=asyncio.FIRST_COMPLETED)
                    wake.cancel()
                    if jobs.version() != observed or any(t.done() for t in self.running):
                        next_claim = 0.0
                        interval = self.poll
                for task in [t for t in self.running if t.done()]:
                    self.running.pop(task)
                    if not task.cancelled() and task.exception() is not None:
                        logger.error('job runner crashed: %s', type(task.exception()).__name__,
                                     exc_info=task.exception())
        finally:
            self.stopping = True
            stop_wait.cancel()
            if wake is not None:
                wake.cancel()
            for task in list(self.running):
                task.cancel()
            await asyncio.gather(*self.running, return_exceptions=True)
            for task in platform:
                task.cancel()
            await asyncio.gather(*platform, return_exceptions=True)

    # ---------------------------------------------------------------- platform services
    async def start_platform(self) -> list[asyncio.Task]:
        from services.supabase_client import service_scope
        services: list[tuple[str, Callable]] = []
        from services.background.housekeeping import run as housekeeping
        services.append(('housekeeping', housekeeping))
        # feature 1.11: sign-ins that no device claimed (straight to the sign-in service, as with a stolen
        # password) get the new-device e-mail; an account job across people, not one per business
        from services.account_security import run as sign_in_alerts
        services.append(('sign_in_alerts', sign_in_alerts))
        # a message whose server died, shown numbers whose time is over, and open work of an earlier version
        from services.background import chat_upkeep
        services.append((chat_upkeep.KEY, chat_upkeep.run))

        def start(key, fn):
            async def supervised():
                with service_scope(f'job:{key}'):
                    await supervised_loop(key, fn)
            return asyncio.get_running_loop().create_task(supervised(), context=contextvars.Context())
        return [start(k, f) for k, f in services]


async def supervised_loop(name: str, loop: Callable[[], Awaitable]) -> None:
    """Restart a crashed platform task with jitter, within the recovery minute."""
    retry = Backoff()
    while True:
        started = time.monotonic()
        try:
            await loop()
            logger.warning('platform service %s returned; starting it again', name)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - logged, then started again
            logger.error('platform service %s crashed: %s', name, type(exc).__name__, exc_info=True)
        if time.monotonic() - started > 60:
            retry.reset()
        await asyncio.sleep(retry.failed(1))
