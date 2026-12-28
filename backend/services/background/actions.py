"""Outside actions, exactly once.

Anything a job does that leaves Kalmex - a message, a post, a payment, a call to a paid provider - goes
through `outside_action`. The action is recorded under its key (unique per business) BEFORE it starts,
in the same database as the job, and its receipt is recorded after. If the worker is killed in between,
the job runs again and finds the record:

    from services.background.actions import outside_action
    receipt = await outside_action(f'reminder:{task_id}:{slot}', 'telegram', send, lookup=None)

  - `call(key)` does the action; the key doubles as the provider's idempotency key where it has one;
  - `lookup(key)` (optional) asks the provider whether an action with that key already happened and
    returns its receipt or None. With a lookup, an interrupted action is reconciled and never repeated;
    without one it is marked uncertain and a person decides (ActionUncertain): the safe side of "maybe
    sent" is never "send again";
  - a call that raises ProviderRefused is recorded as failed (nothing happened) and may be tried again by
    the job's next attempt; any other error leaves the record started, so the next attempt reconciles.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Awaitable, Callable

from services.background.context import current_job, current_worker

logger = logging.getLogger(__name__)


class ActionUncertain(RuntimeError):
    """An earlier attempt of this action may have happened and cannot be checked: not repeated."""


class ProviderRefused(RuntimeError):
    """The provider refused the action outright (nothing happened); it may be tried again."""


class LeaseLost(RuntimeError):
    """This worker no longer owns the job (another worker took it over)."""


def _rpc(name: str, params: dict):
    from services.supabase_client import get_supabase
    return get_supabase().rpc(name, params).execute().data


async def outside_action(key: str, provider: str, call: Callable[[str], Awaitable[dict]], *,
                         lookup: Callable[[str], Awaitable[dict | None]] | None = None) -> dict:
    job, worker = current_job(), current_worker()
    if job is None or not worker:
        raise RuntimeError('an outside action runs inside a background job')
    begun = await asyncio.to_thread(_rpc, 'begin_kalmex_job_action', {
        'p_job': job['id'], 'p_worker': worker, 'p_key': key, 'p_provider': provider})
    outcome = (begun or {}).get('outcome')
    if outcome == 'not_owned':
        raise LeaseLost('this worker no longer owns the job')
    if outcome == 'done':
        return begun.get('receipt') or {}
    if outcome == 'uncertain':
        raise ActionUncertain(f'{provider} action {key} may have happened earlier and could not be confirmed')
    if outcome == 'resume':
        if lookup is None:
            await _finish(job, worker, key, 'uncertain', {}, 'interrupted before its result was recorded')
            raise ActionUncertain(f'{provider} action {key} was interrupted; it is not repeated without a check')
        found = await lookup(key)
        if found is not None:
            await _finish(job, worker, key, 'done', {**found, 'reconciled': True}, '')
            logger.info('outside action %s found at %s after an interruption: not repeated', key, provider)
            return found
    try:
        receipt = await call(key)
    except ProviderRefused as exc:
        await _finish(job, worker, key, 'failed', {}, str(exc)[:300])
        raise
    await _finish(job, worker, key, 'done', receipt or {}, '')
    return receipt or {}


async def _finish(job, worker, key, status, receipt, error):
    ok = await asyncio.to_thread(_rpc, 'finish_kalmex_job_action', {
        'p_job': job['id'], 'p_worker': worker, 'p_key': key, 'p_status': status,
        'p_receipt': receipt, 'p_error': error})
    if ok is not True:
        raise LeaseLost('the action result could not be recorded: the job moved to another worker')
