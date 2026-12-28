"""The usage ledger's client: reserve before a paid call, settle after it.

    from services.usage import ledger
    entry = ledger.reserve(provider='anthropic', model='claude-haiku-5-5', estimate=0.012, input_estimate=0.002)
    ...the call...
    ledger.settle(entry, cost=0.0031, basis='measured', units={...})

Most code never calls this: services/usage/meter.py does it for every HTTP call to a paid provider. Call it
yourself only for usage that is not one HTTP call (a voice session over a WebSocket: `record`).

The business is the running code's (a person's request, or a job); the tags (feature, specialist, build,
optional) come from services/usage/tags.py. A paid call made while no business runs (start-up checks,
platform work) is reserved as estimated system spend before sending and settled after the reply. Inside a person's request the server-only ledger functions are
reached through the request's own ledger client (services/supabase_client.py, LedgerRequest), inside a job
through the job's bound client: either way only for that business. Optional work refused at the cap
raises SpendingCapReached; the job worker then pauses the job and tells the owner once a month.
"""
from __future__ import annotations

import logging
import math
import os
import uuid
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_CEILING

logger = logging.getLogger(__name__)
TTL_SECONDS = 600


class CapReached(RuntimeError):
    """The reservation would cross a spending limit."""


class BusinessCapReached(CapReached):
    """The workspace ledger refused the reservation."""


class SpendingCapReached(RuntimeError):
    """Optional work refused: it would take the business past its monthly spending cap."""

    def __init__(self, summary: dict):
        self.summary = summary or {}
        super().__init__('This business reached its monthly spending cap; optional work is paused until the cap '
                         'is raised or the month turns.')


def caller_sees_figures() -> bool:
    """Whether the running code may SHOW the business's money figures: an owner's or an admin's request, or the
    server's own work (a job). A member's request may not (the ledger's rule, 20261114100000)."""
    from services.supabase_client import in_request
    from services.tenancy import current_workspace
    if not in_request():
        return True
    ctx = current_workspace()
    return ctx is not None and ctx.role in ('owner', 'admin')


def default_cap() -> float:
    """The server's default month cap (KALMEX_MONTHLY_AI_BUDGET_USD): unset is 150; otherwise a finite number with
    0 < value <= 100000, else ValueError (CONTRACT 18.48 L2: never a silent fallback or floor)."""
    from services.usage import prices
    cap = prices.defaults()['month_cap_usd']       # the default and the trip's own bound (kalmex_front_begin)
    text = os.getenv('KALMEX_MONTHLY_AI_BUDGET_USD')
    if text is None or not text.strip():
        return float(cap['default'])
    value = float(text)                # a word raises ValueError
    if not math.isfinite(value) or not 0 < value <= float(cap['most']):
        raise ValueError('KALMEX_MONTHLY_AI_BUDGET_USD must be a finite amount above 0 and at most 100000')
    return value


def check_settings() -> None:
    """Called when the backend and the worker start: a bad month cap stops the process before any request."""
    default_cap()


def _usd(value) -> str:
    return str(Decimal(str(max(0.0, float(value or 0)))).quantize(Decimal('0.00000001'), rounding=ROUND_CEILING))


@dataclass
class Entry:
    id: str
    workspace_id: str
    provider: str
    model: str
    estimate: float
    input_estimate: float
    tags: dict
    settled: bool = False
    result: dict = field(default_factory=dict)


def _rpc(name: str, params: dict):
    """A ledger function. Every one of them names the call's own id (reserve: replay; settle: 'already'), so the one rule for
    a slow database (services/db_retry.py) may ask it again after a lost answer, and the database answers the first result."""
    from services import db_retry
    from services.supabase_client import get_supabase
    with db_retry.repeatable():
        return get_supabase().rpc(name, params).execute().data


def _system_rpc(params: dict):
    """System spend: the server's own key in the reviewed scope job:system_usage (no business is named)."""
    from services import db_retry
    from services.supabase_client import service_scope, get_supabase
    with service_scope('job:system_usage'), db_retry.repeatable():
        return get_supabase().rpc('record_kalmex_system_usage', params).execute().data


def reserve(*, provider: str, model: str = '', estimate: float, input_estimate: float = 0.0, attempt: int = 1,
            entry_id: str | None = None, tags: dict | None = None, ttl: int = TTL_SECONDS) -> Entry:
    """Persist an estimate before sending a paid call."""
    return _reserve(provider, model, estimate, input_estimate, attempt, entry_id, tags, ttl, already_used=False)


def _reserve(provider, model, estimate, input_estimate, attempt, entry_id, tags, ttl, *, already_used):
    from services.auth import principal
    from services.security_errors import UsageUnavailable
    from services.tenancy import current_workspace
    from services.usage.tags import resolve

    workspace = current_workspace()
    ws = workspace.workspace_id if workspace else ''
    tags = {**resolve(), **(tags or {})}
    estimate = max(float(estimate or 0), float(input_estimate or 0))
    entry = Entry(entry_id or str(uuid.uuid4()), ws, provider, model or '', estimate, float(input_estimate or 0), tags)
    who = principal()
    person = who.person_id if who is not None else workspace.person_id if workspace else None
    # Device-local inference keeps its ledger row and has no platform spend to gate.
    paid_preflight = not already_used and (provider != 'local' or estimate != 0.0)
    try:
        if ws:
            params = {
                'p_user': ws, 'p_id': entry.id, 'p_provider': provider, 'p_model': entry.model,
                'p_feature': tags['feature'], 'p_specialist': tags['specialist'], 'p_build': tags['build'],
                'p_optional': not already_used and (tags['optional'] or (paid_preflight and person is not None)),
                'p_estimate': _usd(estimate), 'p_input_estimate': _usd(input_estimate),
                'p_default_cap': str(default_cap()), 'p_ttl_seconds': int(ttl), 'p_attempt': int(attempt),
            }
            if paid_preflight:
                params.update(p_voice_person=person, p_include_audio_models=True)
            got = _rpc('reserve_kalmex_usage', params)
        elif already_used:
            return entry
        else:
            got = _system_rpc(_system_payload(entry, cost=estimate, basis='estimated', p_reserve=True))
    except Exception as exc:
        logger.warning('usage reservation could not be read (%s)', type(exc).__name__)
        raise UsageUnavailable() from None
    outcome = got.get('outcome') if isinstance(got, dict) else None
    if outcome == 'paused':
        raise SpendingCapReached(got)
    if outcome != 'reserved' and not (outcome == 'replay' and ws and entry_id is not None):
        raise UsageUnavailable()
    return entry


def _system_payload(entry, *, cost, basis, units=None, reason='', **extra):
    return {'p_id': entry.id, 'p_provider': entry.provider, 'p_model': entry.model,
            'p_feature': str(entry.tags.get('feature') or '')[:200], 'p_cost': _usd(cost),
            'p_basis': basis, 'p_units': units or {}, 'p_reason': (reason or '')[:300], **extra}


def _actor():
    from services.auth import principal
    from services.tenancy import current_workspace
    who = principal() or current_workspace()
    return who.person_id if who else None


def raise_hold(entry: Entry, tag: str, target: float) -> None:
    from services.security_errors import UsageUnavailable
    got = _rpc('reserve_kalmex_usage', {
        'p_user': entry.workspace_id, 'p_id': entry.id, 'p_build': tag, 'p_model': entry.model,
        'p_raise_to': _usd(target), 'p_default_cap': str(default_cap()), 'p_person': _actor()}) or {}
    if got.get('outcome') == 'paused':
        raise SpendingCapReached(got)
    if got.get('outcome') != 'reserved':
        raise UsageUnavailable()


def settle(entry: Entry | None, *, cost: float, basis: str, units: dict | None = None, receipt: dict | None = None,
           request_ref: str = '', reason: str = '', already_used: bool = False) -> dict:
    """A measured receipt can replace one estimate. Retries return the stored charge."""
    if entry is None:
        return {'outcome': 'unmetered'}
    if not entry.workspace_id:
        extra = {} if already_used else {'p_reserve': False}
        got = _system_rpc(_system_payload(entry, cost=cost, basis=basis, units=units, reason=reason, **extra)) or {}
        entry.settled = got.get('outcome') in ('recorded', 'settled', 'already')
        entry.result = got
        return got
    got = _rpc('settle_kalmex_usage', {
        'p_user': entry.workspace_id, 'p_id': entry.id, 'p_cost': _usd(cost), 'p_basis': basis,
        'p_units': units or {}, 'p_receipt': receipt or {}, 'p_request_ref': (request_ref or '')[:200],
        'p_reason': (reason or '')[:300], 'p_person': _actor()}) or {}
    entry.settled = got.get('outcome') in ('settled', 'already')
    entry.result = got
    return got


def record(*, provider: str, model: str, cost: float, basis: str, units: dict | None = None, reason: str = '',
           tags: dict | None = None) -> dict:
    """Usage that was not one HTTP call (a voice session): reserved and settled at once, never paused
    (it already happened)."""
    entry = _reserve(provider, model, cost, cost, 1, None, tags, TTL_SECONDS, already_used=True)
    return settle(entry, cost=cost, basis=basis, units=units, reason=reason, already_used=True)


COST_PAGE = 1000
# what a tag names, and the table whose row rules say who may read it: a tag's cost is read only by a person who
# can read the turn, the receipt or the job itself (`mind`: a job the person started from their chat)
_CAUSES = {'turn': 'kalmex_chat_turns', 'receipt': 'kalmex_agent_receipts', 'job': 'kalmex_jobs',
           'mind': 'kalmex_mind_jobs'}


READ_PAGE = 100     # ids asked of one table at once


def readable_tags(client, workspace_id: str, tags) -> set:
    """The tags of these whose cause the caller can read, with the caller's own client (the row rules decide: a
    member cannot read the owner's private chat, so not the cost of its turns or receipts either). The one rights
    check of a tag's cost: `cost_by_tag` asks it for its tag, and every route that shows ledger rows asks it for
    the tags of the rows it is about to show (`shown`). A tag that names no turn, receipt or job is nobody's to
    read here."""
    from postgrest.exceptions import APIError
    by_table: dict[str, dict[str, str]] = {}
    for tag in {str(t) for t in tags or () if t}:
        cause, _, ref = tag.partition(':')
        table = _CAUSES.get(cause)
        if table and ref:
            by_table.setdefault(table, {})[ref] = tag
    out: set = set()

    def ask(table, refs):
        q = client.table(table).select('id').eq('user_id', str(workspace_id))
        q = q.eq('id', refs[0]).limit(1) if len(refs) == 1 else q.in_('id', refs)
        return {str(r['id']) for r in q.execute().data or []}
    for table, refs in by_table.items():
        ids = sorted(refs)
        for start in range(0, len(ids), READ_PAGE):
            part = ids[start:start + READ_PAGE]
            try:
                found = ask(table, part)
            except APIError:
                # one of them is not an id of that table: each is asked by itself
                found = set()
                for ref in part:
                    try:
                        found |= ask(table, [ref])
                    except APIError:
                        pass
            out |= {refs[ref] for ref in part if ref in found}
    return out


def _may_read(client, workspace_id: str, tag: str) -> bool:
    """Whether the caller can read what the tag names (`readable_tags`, for this one tag)."""
    return str(tag) in readable_tags(client, workspace_id, [tag])


def shown(client, workspace_id: str, rows: list) -> list:
    """Ledger rows as a route may show them to this caller: the tag (`build`) of a row is kept only where the
    caller can read what it names. The ledger's own read rule already gives nobody a row whose turn, receipt or job
    they cannot read (the policy workspace_rows_read, for every reader, also straight from the data
    API); this second check keeps the routes right on a database where that rule is not applied yet."""
    ok = readable_tags(client, workspace_id, {r.get('build') for r in rows})
    return [r if not r.get('build') or r['build'] in ok else {**r, 'build': ''} for r in rows]


def cost_by_tag(client, workspace_id: str, tag: str) -> dict:
    """What one cause cost, summed from this one ledger by its tag (the `build` column): `turn:<turn id>` for the
    paid calls of a chat turn, `receipt:<receipt id>` for what an outward action itself spent, `job:<job id>` for
    background work. Read with the caller's own client, and only where that caller can read the turn, the receipt
    or the job itself (`_may_read`); the ledger's own row rules still hold under it. Every charge under the tag is
    read, page by page: a long job's total is never cut short. `recorded` is false when the ledger holds no charge
    under the tag for this reader: nothing is known, which is not a cost of zero. `open` counts charges reserved
    and not settled yet (their cost is not in the total). `models`: the distinct part, provider and model of the
    rows in call order; `parts`: per part (`specialist`: the conversation's calls and the calls of the work it
    started share one tag, S18 - SYSTEM-DATA-LOOKUPS-DESIGN 2.3). Each model and part keeps its settled and open
    charges apart: `cost_usd` is the sum of its settled charges and is there only when
    it has one; `open` counts the rest. One with only open charges has no cost: never a 0."""
    tag = str(tag)[:200]
    rows: list[dict] = []
    if _may_read(client, workspace_id, tag):
        while True:
            page = (client.table('kalmex_usage_ledger')
                    .select('id,cost_usd,status,basis,provider,model,specialist,reserved_at')
                    .eq('user_id', str(workspace_id)).eq('build', tag).order('id')
                    .range(len(rows), len(rows) + COST_PAGE - 1).execute().data or [])
            rows += page
            if not page:                # an empty page ends it (a server that returns shorter pages loses nothing)
                break
    settled = [r for r in rows if r.get('cost_usd') is not None]
    models: dict[tuple, list] = {}
    parts: dict[str, list] = {}
    for r in sorted(rows, key=lambda r: (_when(r.get('reserved_at')), str(r.get('id')))):
        part = str(r.get('specialist') or '')
        for sums in (models.setdefault((part, str(r.get('provider') or ''), str(r.get('model') or '')),
                                       [Decimal(0), 0, 0]), parts.setdefault(part, [Decimal(0), 0, 0])):
            if r.get('cost_usd') is None:           # reserved: not settled yet, so no amount (never a 0)
                sums[2] += 1
            else:
                sums[0] += Decimal(str(r['cost_usd']))
                sums[1] += 1

    def sums(v: list) -> dict:
        return {**({'cost_usd': float(v[0])} if v[1] else {}), 'charges': v[1] + v[2], 'open': v[2]}
    return {'tag': tag, 'recorded': bool(rows), 'charges': len(rows),
            'total_usd': float(sum(Decimal(str(r['cost_usd'])) for r in settled)),
            'basis': 'measured' if rows and all(r.get('basis') == 'measured' for r in rows) else 'estimated',
            'open': len(rows) - len(settled),
            'models': [{'part': k[0], 'provider': k[1], 'model': k[2], **sums(v)} for k, v in models.items()],
            'parts': [{'part': k, **sums(v)} for k, v in parts.items()]}


def _when(value):
    """A ledger time as an instant (the data API trims the zeros of a fraction of a second, so its text does not sort
    as time); an unreadable one sorts first."""
    from datetime import datetime, timezone
    try:
        when = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return when if when.tzinfo else when.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return datetime.min.replace(tzinfo=timezone.utc)


def request_cost(client, workspace_id: str, request_id: str) -> dict:
    """What one request of the chat cost: `cost_by_tag` for its tag `turn:<request id>` (every paid call of it, the
    conversation's and the work's it started), read with the caller's own client."""
    return cost_by_tag(client, workspace_id, f'turn:{request_id}')


def summary(workspace_id: str | None = None, client=None) -> dict:
    """This month's summary as the database gives it to the caller: the business's figures (`scope` business) for
    owners, admins and the server; for a member only the period, the cap and whether it is reached (`scope`
    member): their own figures are `readable_summary`. `client`: the caller's own client (the registry's read,
    services/registry/reads.py); None: the running request's."""
    from services.tenancy import current_workspace_id
    ws = workspace_id or current_workspace_id()
    params = {'p_user': ws, 'p_default_cap': str(default_cap())}
    got = (client.rpc('kalmex_usage_summary', params).execute().data if client is not None
           else _rpc('kalmex_usage_summary', params)) or {}
    return got


def business_figures(got: dict) -> bool:
    """Whether a summary carries the business's own figures (an older database answers without `scope`: it
    carries them for everyone)."""
    return isinstance(got, dict) and got.get('scope', 'business') == 'business'


def readable_summary(client, workspace_id: str, period: str) -> dict:
    """A member's figures of this month, summed from the ledger rows the read rule lets them read (their own chats
    and requests, and the business's shared work), with their own client: never a charge they cannot read, so no
    figure moves when a colleague's private work is charged."""
    rows: list[dict] = []
    while True:
        page = (client.table('kalmex_usage_ledger').select('id,provider,feature,status,basis,cost_usd,estimate_usd')
                .eq('user_id', str(workspace_id)).eq('period', str(period)).order('id')
                .range(len(rows), len(rows) + COST_PAGE - 1).execute().data or [])
        rows += page
        if not page:
            break

    def d(v) -> Decimal:
        return Decimal(str(v or 0))
    spent = sum((d(r['cost_usd']) for r in rows if r.get('status') != 'reserved'), Decimal(0))
    reserved = sum((d(r['estimate_usd']) for r in rows if r.get('status') == 'reserved'), Decimal(0))
    estimated = sum((d(r['cost_usd']) for r in rows if r.get('basis') == 'estimated'), Decimal(0))

    def grouped(key: str, top: int | None = None) -> list[dict]:
        out: dict[str, list] = {}
        for r in rows:
            g = out.setdefault(str(r.get(key) or ''), [Decimal(0), 0])
            g[0] += d(r['cost_usd'])
            g[1] += 1
        ranked = sorted(out.items(), key=lambda kv: (-kv[1][0], kv[0]))[:top]
        return [{key: k, 'cost_usd': float(round(v[0], 6)), 'calls': v[1]} for k, (v) in ranked]
    paused = (client.table('kalmex_jobs').select('id', count='exact').eq('user_id', str(workspace_id))
              .eq('status', 'waiting').gte('paused_at', f'{period}T00:00:00+00:00').limit(1).execute())
    return {'spent_usd': float(round(spent, 6)), 'reserved_usd': float(round(reserved, 6)),
            'estimated_usd': float(round(estimated, 6)), 'calls': len(rows),
            'by_feature': grouped('feature', 20), 'by_provider': grouped('provider'),
            'paused_jobs': int(paused.count or 0)}
