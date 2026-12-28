"""Free, bounded diagnostics for the authenticated business.

Only enumerated outcomes cross the API boundary. Provider bodies, exceptions and
credentials never do. Sources can be replaced by fakes without a network call.
"""
from __future__ import annotations

import asyncio
import math
import os
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from functools import partial
from threading import BoundedSemaphore
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from services import private_account_access

TIMEOUT = 3.0
PASS, FAIL, UNKNOWN = 'pass', 'fail', 'unknown'
CORE = ('ai_keys', 'brain', 'jobs', 'connections', 'spending', 'database',
        'worker', 'backup', 'update')
HOSTED = ('connections', 'worker', 'backup')
OPTIONAL = ('provider_balance', 'credits', 'payment')
FIXES = {'ai_keys': 'keys', 'brain': 'models', 'jobs': 'models', 'connections': 'connections',
         'spending': 'usage', 'database': 'service',
         'worker': 'background', 'backup': 'service', 'update': 'update',
         'service': 'service', 'provider_balance': 'keys',
         'credits': 'usage', 'payment': 'businesses'}


# An outage can occupy at most eight workers across all requests. A check that finds them all busy waits for a free one
# within its own time limit: one business with several connected accounts asks for more than eight reads at once.
# Keep request credentials in their original context, including vault scopes.
POOL_SIZE = 8
_POOL = ThreadPoolExecutor(max_workers=POOL_SIZE, thread_name_prefix='workspace-check')
_SLOTS = BoundedSemaphore(POOL_SIZE)

async def blocking(call, *args, **kwargs):
    async with asyncio.timeout(TIMEOUT):
        while not _SLOTS.acquire(blocking=False):
            await asyncio.sleep(.01)
    try:
        future = _POOL.submit(copy_context().run, partial(call, *args, **kwargs))
    except BaseException:
        _SLOTS.release()
        raise
    future.add_done_callback(lambda _: _SLOTS.release())
    return await asyncio.wrap_future(future)


@dataclass(frozen=True)
class Result:
    state: str
    code: str = ''
    providers: tuple = ()
    days: int | None = None
    balance: float | None = None
    reasons: tuple = ()


class Sources:
    """Request-local sources. Every business read carries the explicit workspace.

    Billing has no source yet. Worker health requires the additive S114 RPC.
    Backups read only the operator-configured, published outside-copy manifest.
    """
    optional = frozenset()

    def __init__(self, workspace, *, verify_providers=False, role=None, person_id=None):
        if not workspace:
            raise ValueError('workspace required')
        self.workspace = str(workspace)
        self.role = role                  # the asker's: no role is no owner (private_account_access.hidden_reason)
        self.person_id = person_id
        self.verify_providers = verify_providers
        self._models = None

    def available(self, key):
        if key == 'backup':
            return bool(os.getenv('KALMEX_BACKUP_MANIFEST'))
        if key == 'update':
            return bool(os.getenv('KALMEX_VERSION') and os.getenv('KALMEX_LATEST_APP_VERSION_WEB'))
        return True

    async def plan(self):
        # Entitlements will supply a plan when billing exists. Never trust a client plan.
        return 'core'

    async def hosted_enabled(self):
        from services.feature_flags import flag_on
        return await blocking(flag_on, 'plans', self.workspace)

    async def models(self):
        if self._models is None:
            self._models = asyncio.create_task(self._read_models())
        return await asyncio.shield(self._models)

    async def _read_models(self):
        from services import vault
        from services.ai import model_lists, router
        keys = await blocking(vault.load, self.workspace, force=True, strict=True)

        async def one(provider, name):
            if not (keys.get(name) or '').strip():
                return provider, None
            if not self.verify_providers:
                return provider, 'unchecked'
            if provider not in model_lists.NORMALISE:
                from services.ai import health
                last = (await blocking(health.read, self.workspace)).get(provider)
                return provider, {'ok': 'last_ok', 'rejected': FAIL, 'not_allowed': FAIL,
                                  'no_credit': FAIL}.get(last, UNKNOWN)
            try:
                rows = await asyncio.wait_for(model_lists.fetch(provider, keys[name]), TIMEOUT * .9)
                return provider, rows
            except model_lists.EmptyModelList:
                return provider, []
            except model_lists.ListError as exc:
                return provider, FAIL if exc.status in (401, 403) else UNKNOWN
            except Exception:
                return provider, UNKNOWN
        self.probes = dict(await asyncio.gather(*(one(p, n) for p, n in router.KEY_NAMES.items())))
        return self.probes

    async def ai_keys(self):
        results = await self.models()
        held = {p: v for p, v in results.items() if v is not None}
        if not held:
            # the person's own model answers and does the work: no key is missing
            return Result(PASS, 'not_needed') if await self.own_model_does_all() else Result(FAIL, 'missing')
        if not self.verify_providers:
            return Result(UNKNOWN, 'check_required')
        bad = tuple(p for p, v in held.items() if v != 'last_ok' and (not isinstance(v, list) or not v))
        if any(held[p] != UNKNOWN for p in bad):
            return Result(FAIL, providers=bad)
        if any(v == UNKNOWN for v in held.values()):
            return Result(UNKNOWN, providers=bad)
        return Result(FAIL if bad else PASS, providers=bad)

    async def own_model_does_all(self):
        try:
            picks = await asyncio.gather(*(blocking(self.choice, kind) for kind in ('conversation', 'jobs')))
        except Exception:
            return False
        return all(pick is not None and pick.local for pick in picks)

    def choice(self, kind):
        from services.ai import local_models, selection
        from services.supabase_client import get_supabase
        local = None
        if self.person_id and local_models.self_hosted():
            choose = {'jobs': local_models.job_choice, 'conversation': local_models.chat_choice}[kind]
            local = partial(choose, self.workspace, self.person_id)
        return selection.resolve(kind, client=get_supabase(), workspace=self.workspace, local=local)

    async def model(self, kind):
        choice = await blocking(self.choice, kind)
        if not choice.model:
            return Result(FAIL, 'missing')
        if choice.local:
            return Result(PASS)
        probes = await self.models()
        probe = probes.get(choice.provider)
        if probe is None:
            return Result(FAIL, 'missing')
        # a list of models comes from an empty account as well: what the last real answer said of the keys is written down
        from services.ai import health
        held, said = [p for p, v in probes.items() if v is not None], await blocking(health.read, self.workspace)
        if all(said.get(p) == 'no_credit' or probes[p] == FAIL for p in held):           # empty or refused, each of them
            return Result(FAIL, providers=tuple(held))
        if not self.verify_providers:
            return Result(UNKNOWN, 'check_required')
        if probe in (UNKNOWN, 'last_ok'):
            return Result(UNKNOWN)
        valid = isinstance(probe, list) and any(r.get('model') == choice.model and
                                               r.get('status') != 'retired' for r in probe)
        return Result(PASS if valid else FAIL)

    async def brain(self):
        return await self.model('conversation')

    async def jobs(self):
        return await self.model('jobs')

    async def connections(self):
        from services.connectors import store, health
        rows = await blocking(store.rows, self.workspace)
        result = await self._connections(rows, store, health)
        if private_account_access.hidden_reason(self.role):
            # the asker may not see which accounts are connected (it may not be one of theirs): the line only says an
            # owner must look; never a provider, a reason or which account (S18.315 M1). The accounts the asker may not
            # read are judged by the server's own yes or no on their stored states
            if result.state == FAIL or await blocking(store.owner_look, self.workspace):
                return Result(FAIL, 'owner_look')
        return result

    async def _connections(self, rows, store, health):
        if rows and not self.verify_providers:
            # every service by its own state (base.service_state): one service that needs reconnecting is a failure
            bad = tuple(row.get('provider') for row in rows
                        if any(v['status'] != 'connected' for v in store.service_states(row).values())
                        or (not store.service_states(row) and row.get('status') != 'connected'))
            if bad:
                return Result(FAIL, providers=bad)
            return Result(UNKNOWN, 'check_required')

        async def one(row):
            result = await blocking(health.check, self.workspace, row, prove=False)
            return row.get('provider'), result

        results = await asyncio.gather(*(one(r) for r in rows))
        failures = [(provider, result.get('probe_reason'))
                    for provider, result in results if result.get('probe_ok') is not True]
        if failures:
            providers, reasons = zip(*failures)
            return Result(FAIL, providers=providers, reasons=reasons)
        return Result(PASS)

    async def spending(self):
        from services.usage import ledger
        data = await blocking(ledger.summary, self.workspace)
        reached = data.get('cap_reached')
        return Result(FAIL if reached is True else PASS if reached is False else UNKNOWN)

    async def database(self):
        from services.supabase_client import get_supabase
        def read():
            row = get_supabase().rpc('kalmex_whoami', {'p_workspace': self.workspace}).execute().data
            return isinstance(row, dict) and row.get('ok') is True and row.get('workspace_id') == self.workspace
        return Result(PASS if await blocking(read) else FAIL)

    async def worker(self):
        from services.supabase_client import get_supabase
        def read():
            return get_supabase().rpc('kalmex_check_worker', {'p_user': self.workspace}).execute().data
        value = await blocking(read)
        return Result(PASS if value is True else FAIL if value is False else UNKNOWN)

    async def backup(self):
        path = os.getenv('KALMEX_BACKUP_MANIFEST', '')
        if not path:
            return Result(UNKNOWN, 'source_missing')
        def read():
            from services.backup_integrity import verify
            from services.backup_schedule import max_age_seconds
            target = Path(path)
            if any('.partial-' in part for part in (*target.parts, *target.resolve().parts)):
                return Result(FAIL, 'backup_invalid')
            if target.name != 'manifest.json':
                return Result(FAIL, 'backup_invalid')
            try:
                data = verify(target.parent)
                at = datetime.fromisoformat(data['captured_at'])
            except (ValueError, FileNotFoundError, KeyError, TypeError):
                return Result(FAIL, 'backup_invalid')
            if at.tzinfo is None:
                return Result(UNKNOWN)
            age = (datetime.now(timezone.utc) - at).total_seconds()
            if age < 0:
                return Result(UNKNOWN)
            limit = max_age_seconds()
            if limit is None:
                return Result(UNKNOWN, 'source_missing')
            return Result(PASS if age <= limit else FAIL)
        return await blocking(read)

    async def update(self):
        from services.app_version import check, policy
        def read():
            if not policy('web').get('latest'):
                return Result(UNKNOWN, 'source_missing')
            value = check('web', os.getenv('KALMEX_VERSION', ''))['status']
            return Result(PASS if value == 'ok' else FAIL if value.startswith('update_') else UNKNOWN)
        return await blocking(read)

    async def close(self):
        if self._models and not self._models.done():
            self._models.cancel()
            await asyncio.gather(self._models, return_exceptions=True)


async def line(key, sources):
    try:
        result = await asyncio.wait_for(getattr(sources, key)(), TIMEOUT)
        if not isinstance(result, Result) or result.state not in (PASS, FAIL, UNKNOWN):
            result = Result(UNKNOWN)
    except Exception:
        result = Result(UNKNOWN)
    row = {'key': key, 'state': result.state, 'fix': FIXES[key]}
    # Allowlisted names only: never a provider response, connection label or account name.
    providers = sorted({p for p in (result.providers or ()) if isinstance(p, str)} & {'anthropic', 'openai', 'google', 'microsoft', 'apple'})
    if result.state != PASS and providers:
        row['providers'] = providers
    if key == 'connections' and result.state == FAIL and result.reasons:
        from services.connectors.health import CHECK_REASONS
        reasons = sorted({reason for reason in result.reasons if isinstance(reason, str)} & CHECK_REASONS)
        if reasons:
            row['reasons'] = reasons
    if result.code in ('missing', 'source_missing', 'check_required', 'backup_invalid', 'owner_look', 'not_needed'):
        row['code'] = result.code
    if key in ('credits', 'provider_balance'):
        if type(result.days) is int and 0 <= result.days <= 100000:
            row['days'] = result.days
        if type(result.balance) in (int, float) and math.isfinite(result.balance) and result.balance >= 0:
            row['balance'] = result.balance
    return row


async def run(workspace, *, sources=None, verify_providers=False, check=None, role=None, person_id=None):
    sources = sources or Sources(workspace, verify_providers=verify_providers, role=role, person_id=person_id)
    try:
        async with asyncio.timeout(4.0):
            plan = await asyncio.wait_for(sources.plan(), TIMEOUT)
            hosted = plan in ('lite', 'pro') and await asyncio.wait_for(sources.hosted_enabled(), TIMEOUT)
            keys = [key for key in (HOSTED if hosted else CORE) if sources.available(key)]
            for key in OPTIONAL:
                if key not in sources.optional:
                    continue
                if (key == 'provider_balance' and not hosted) or (hosted and key in ('credits', 'payment')):
                    keys.append(key)
            if check is not None:
                keys = [key for key in keys if key == check]
            rows = list(await asyncio.gather(*(line(key, sources) for key in keys)))
            return {'results': rows, 'verdict': 'clear' if rows and all(r['state'] == PASS for r in rows) else 'fault'}
    except Exception:
        return {'results': [{'key': 'service', 'state': UNKNOWN, 'fix': 'service'}], 'verdict': 'fault'}
    finally:
        await sources.close()
