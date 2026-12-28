"""Per-business and per-person shared counters with a bounded 30-second local outage fallback."""
from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import dataclass

logger = logging.getLogger(__name__)

# requests per minute: the whole business, and one person in it
PLANS = {
    'core':     {'business': 600,  'person': 300},    # self-hosted Core 0 and the default
    'starter':  {'business': 300,  'person': 150},
    'growth':   {'business': 1200, 'person': 400},
    'scale':    {'business': 3000, 'person': 600},
}
WINDOW_SECONDS = 60
OFF_FLAG = 'rate_limits_off'


@dataclass(frozen=True)
class Verdict:
    limited: bool
    scope: str = ''            # 'business' | 'person'
    retry_after: int = 0
    counts: dict | None = None


def enabled() -> bool:
    return os.getenv('KALMEX_RATE_LIMITS', '1') != '0'


def plan_of(workspace_id: str) -> str:
    """The business's plan (billing will store it per business; until then one setting)."""
    name = (os.getenv('KALMEX_RATE_PLAN') or 'core').strip().lower()
    return name if name in PLANS else 'core'


def limits(workspace_id: str) -> dict:
    out = dict(PLANS[plan_of(workspace_id)])
    for scope in ('business', 'person'):
        raw = os.getenv(f'KALMEX_RATE_{scope.upper()}_RPM')
        if raw and raw.isdigit() and int(raw) > 0:
            out[scope] = int(raw)
    return out


def _switched_off(workspace_id: str) -> bool:
    """The kill switch, read only for a request about to be refused (so an ordinary request never makes
    the flags refresh); in a thread, because the flags' very first read may wait for its copy."""
    from services.feature_flags import flag_on
    return flag_on(OFF_FLAG, workspace_id)


def _hit(access_token: str, workspace_id: str) -> dict:
    from services.supabase_client import RequestAccess
    client = RequestAccess(access_token, workspace_id, 'rate-limit').client()
    return client.rpc('kalmex_rate_hit', {'p_user': workspace_id, 'p_window_seconds': WINDOW_SECONDS}).execute().data or {}


async def check(who) -> Verdict:
    """Count one request of this person in this business and say whether it is over a limit."""
    if not enabled() or not getattr(who, 'workspace_id', None):
        return Verdict(False)
    from services.security_rates import business_fallback, recovered
    try:
        counts = await asyncio.to_thread(_hit, who.access_token, who.workspace_id)
        if any(type(counts.get(key)) is not int or counts[key] < 1
               for key in ('business', 'person', 'resets_in')):
            raise ValueError('Invalid workspace counter result')
    except Exception as exc:
        logger.warning('rate counter unavailable (%s)', type(exc).__name__)
        blocked = business_fallback(who, limits(who.workspace_id))
        return Verdict(blocked, 'counter', 60 if blocked else 0)
    recovered(who.workspace_id)
    lim = limits(who.workspace_id)
    retry = int(counts.get('resets_in') or WINDOW_SECONDS)
    scope = ('business' if int(counts.get('business') or 0) > lim['business']
             else 'person' if int(counts.get('person') or 0) > lim['person'] else '')
    if not scope:
        return Verdict(False, '', 0, counts)
    try:
        if await asyncio.to_thread(_switched_off, who.workspace_id):
            return Verdict(False, '', 0, counts)
    except Exception:  # noqa: BLE001 - flag_on never raises; if it ever did, the limits hold
        pass
    return Verdict(True, scope, retry, counts)
