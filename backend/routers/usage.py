"""Usage and spending of the active business. Workspace routes: the person's own token is
the database credential, so the row rules show only the active business's ledger.

    GET  /usage                       this month: spent, reserved, cap, paused jobs, by feature and provider
    GET  /usage/ledger?limit&offset   every charge, newest first (feature, specialist or build, basis)
    GET  /usage/receipts/{ledger_id}  one charge by its stable ledger reference
    POST /usage/estimate              what a heavy job is expected to cost, before it is queued
    PUT  /usage/cap                   owners and admins: the monthly cap (raising it resumes paused work)

A charge's tag (`build`) names what it paid for: a chat turn, an action's receipt or a background job. The ledger's
read rule gives a person only the charges of what they can read themselves, and the work of the business
(20261114100000_usage_ledger_read_by_cause.sql): a member's private chat is nobody else's, its charges neither, also
straight from the data API. Every route here also shows a tag only to a caller who can read that turn, receipt or
job (services/usage/ledger.py `shown`, the rights check `cost_by_tag` uses). Owners and admins read the business's
totals (GET /usage, and the AI cost and calls of today through kalmex_usage_totals). A member's GET /usage is summed
from the rows they can read (`readable_summary`); of the business's budget they learn only whether the cap is
reached (`cap_reached`), so no figure of theirs moves when a colleague's private work is charged.
"""
from __future__ import annotations
from services.refusals import Refused

import asyncio
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends
from postgrest.exceptions import APIError
from pydantic import BaseModel, ConfigDict, Field

from services.auth import Principal, current_principal, current_user, require_role
from services.supabase_client import RequestAccess, get_supabase

router = APIRouter(prefix='/usage', tags=['usage'])
LEDGER_FIELDS = ('id,provider,model,feature,specialist,build,optional,status,basis,estimate_usd,cost_usd,units,'
                 'attempt,reason,reserved_at,settled_at,request_ref')


@router.get('')
async def usage(user_id: str = Depends(current_user)):
    from services.locale_defaults import PROVIDER_CURRENCY      # providers bill in their own currency
    from services.registry.reads import costs_charges           # the registry's one read of the ledger (costs.charges)
    got = await asyncio.to_thread(costs_charges, get_supabase(), user_id, 'summary')
    if not isinstance(got, dict):
        return got
    return {**got, 'cost_currency': PROVIDER_CURRENCY}


Period = Literal['today', 'yesterday', 'last_7_days', 'this_month', 'last_month', 'this_year', 'custom']


def _period_args(period: Period, start: date | None, end: date | None) -> dict:
    return {'p_period': period, 'p_start': start.isoformat() if start else None,
            'p_end': end.isoformat() if end else None}


def _period_rpc(client, name: str, params: dict):
    try:
        return client.rpc(name, params).execute().data
    except APIError as exc:
        if exc.code == '22023':
            raise Refused(422, None, exc.message) from exc      # the database's own code (usage_range_year), else request_invalid
        if exc.code == '42501':
            if name == 'kalmex_usage_account_total':
                details = {
                    'confirm your two-step sign-in first': 'usage_total_second_step',
                    'set up two-step sign-in to see the total': 'usage_total_second_step_setup',
                }
                if exc.message in details:
                    raise Refused(403, details[exc.message], exc.message) from exc
            raise Refused(403, 'role_required', 'Workspace access denied') from exc
        raise


def _refusals(read, *args, **kw):
    """A registry read (services/registry/reads.py) with the database's refusals told as this router always told
    them: a period the calendar refuses is 422 with its reason, another business 403."""
    try:
        return read(*args, **kw)
    except APIError as exc:
        if exc.code == '22023':
            raise Refused(422, None, exc.message) from exc      # the database's own code (usage_range_year), else request_invalid
        if exc.code == '42501':
            raise Refused(403, 'role_required', 'Workspace access denied') from exc
        raise


@router.get('/period')
async def usage_period(period: Period = 'this_month', start: date | None = None, end: date | None = None,
                       user_id: str = Depends(current_user)):
    from services.registry.reads import costs_charges

    def read():
        got = _refusals(costs_charges, get_supabase(), user_id, 'period', period=period,
                        start=start.isoformat() if start else None, end=end.isoformat() if end else None)
        return {**got, 'cost_currency': 'USD'}

    return await asyncio.to_thread(read)


@router.get('/all')
async def all_usage(period: Period = 'this_month', start: date | None = None, end: date | None = None,
                    caller: Principal = Depends(current_principal)):
    client = RequestAccess(caller.access_token, route='GET /usage/all').client()
    result = await asyncio.to_thread(_period_rpc, client, 'kalmex_usage_account_total',
                                     _period_args(period, start, end))
    return {**result, 'cost_currency': 'USD'}


@router.get('/ledger')
async def ledger_rows(limit: int = 30, offset: int = 0, user_id: str = Depends(current_user),
                      period: Period | None = None, start: date | None = None, end: date | None = None):
    from services.registry.reads import costs_charges
    limit, offset = max(1, min(int(limit), 100)), max(0, int(offset))
    client = get_supabase()

    def read():
        return _refusals(costs_charges, client, user_id, 'rows', period=period,
                         start=start.isoformat() if start else None, end=end.isoformat() if end else None,
                         offset=offset, limit=limit)
    rows, more = await asyncio.to_thread(read)
    return {'charges': rows, 'next_offset': offset + limit if more else None}


def _receipt(ref: str, rows: list) -> dict:
    total = round(sum(float(r['cost_usd'] or 0) for r in rows), 6)
    return {'ref': ref, 'ledger_table': 'kalmex_usage_ledger', 'charges': rows, 'total_usd': total,
            'basis': 'measured' if all(r['basis'] == 'measured' for r in rows) else 'estimated',
            'open': sum(1 for r in rows if r['status'] == 'reserved')}


@router.get('/receipts/{ledger_id}')
async def receipt(ledger_id: str, user_id: str = Depends(current_user)):
    """One charge by its stable ledger reference (the row id)."""
    from services.usage.ledger import shown
    client = get_supabase()
    rows = await asyncio.to_thread(lambda: shown(client, user_id, client.table('kalmex_usage_ledger')
                                                 .select(LEDGER_FIELDS).eq('user_id', user_id).eq('id', ledger_id)
                                                 .limit(1).execute().data or []))
    if not rows:     # a charge of the ledger, not a chat item: its own not found
        raise Refused(404, 'not_found', 'Not found in this business')
    return _receipt(ledger_id, rows)


class EstimateBody(BaseModel):
    model_config = ConfigDict(extra='forbid')
    kind: str = Field(default='analysis', max_length=80)
    request: str = Field(default='', max_length=20000)


@router.post('/estimate')
async def estimate(body: EstimateBody, user_id: str = Depends(current_user)):
    from services.usage.estimate import estimate_job
    return estimate_job(body.kind, body.request)


class CapBody(BaseModel):
    model_config = ConfigDict(extra='forbid')
    monthly_cap_usd: float = Field(gt=0, le=100000)


@router.put('/cap', dependencies=[Depends(require_role('admin'))])
async def save_cap(body: CapBody, user_id: str = Depends(current_user)):
    got = await asyncio.to_thread(lambda: get_supabase().rpc('kalmex_save_spend_cap', {
        'p_user': user_id, 'p_cap': body.monthly_cap_usd}).execute().data)
    result = dict(got or {})
    if result.pop('changed', True):
        from services.work_wakeup import jobs
        jobs.notify()
    from services.usage.ledger import summary
    return {**result, 'usage': await asyncio.to_thread(summary, user_id)}
