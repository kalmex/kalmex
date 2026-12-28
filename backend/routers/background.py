"""The background work of the active business: its work, its schedules, its quiet hours and the messages
held during them. Every route is a workspace route: the person's own token is the database credential, so the row
rules show only the active business's rows.

    GET  /background/jobs                         the business's work as the caller may see it: work.items, the
                                                  registry's one read of work
    POST /background/actions/result-visit        record one displayed result without visiting the log
    POST /background/actions/visit               open the log and record this person's visit
    GET  /background/actions?outcome=&limit=&offset=&since=&rows=&fold=   what Kalmex did, as the caller may read it: actions.done,
                                                  the registry's one read of it
    GET  /background/schedules                    every schedule, with this business's last run
    GET  /background/settings                     quiet hours and the business's time zone
    PUT  /background/settings                     owners and admins: quiet hours on or off, start, end
    GET  /background/outbox?limit=&offset=        messages held during quiet hours, and their fate
"""
from __future__ import annotations
from services.refusals import Refused

import asyncio
import logging
from uuid import UUID
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from services.auth import current_user, principal, require_role
from services.supabase_client import get_supabase

router = APIRouter(prefix='/background', tags=['background'])


def _page(limit: int, offset: int) -> tuple[int, int]:
    return max(1, min(int(limit), 100)), max(0, int(offset))


@router.get('/jobs')
async def jobs(user_id: str = Depends(current_user)):
    """The signed-in person sees their own jobs and active count."""
    from services.registry import reads
    who = principal()
    person = who.person_id if who else None
    client = get_supabase()
    from postgrest.exceptions import APIError
    try:
        return await asyncio.to_thread(reads.work_items, client, user_id, 'screen', person=person)
    except APIError as exc:
        if exc.code in ('PGRST301', 'PGRST302', 'PGRST303', '401'):
            raise Refused(401, 'session_ended') from exc
        if exc.code in ('42501', '403'):
            raise Refused(403, 'not_a_member') from exc
        raise


@router.get('/open-items')
async def open_items(user_id: str = Depends(current_user)):
    from services.registry import reads
    return await asyncio.to_thread(reads.open_items, get_supabase(), user_id, 'screen')


def _last_visit(client, person, workspace, now, results):
    # A person can edit their own preferences directly. Only accept a plausible timestamp.
    try:
        rows = (client.table('person_preferences').select('action_visits')
                .eq('person_id', str(person)).limit(1).execute().data or [])
        visits = rows[0].get('action_visits') if rows else None
        marks = visits.get(f'{workspace}:results') if isinstance(visits, dict) else None
        if isinstance(marks, dict):
            results.update(marks)
        stamp = visits.get(str(workspace)) if isinstance(visits, dict) else None
        if type(stamp) in (int, float) and 0 < stamp <= now.timestamp():
            return datetime.fromtimestamp(stamp, timezone.utc).isoformat()
    except Exception as exc:  # noqa: BLE001 - unreadable is different from a first visit
        logging.getLogger(__name__).warning('Action visit unavailable (%s)', type(exc).__name__)
        return None
    return (now - timedelta(days=7)).isoformat()


@router.post('/actions/result-visit')
async def visit_result(work: UUID, user_id: str = Depends(current_user)):
    # A separate route also prevents older servers from marking the entire log read.
    await asyncio.to_thread(get_supabase().rpc('kalmex_result_visit', {
        'p_user': user_id, 'p_work': str(work),
    }).execute)
    return {}


@router.post('/actions/visit')
async def visit_actions(outcome: str | None = None, limit: int = 30, user_id: str = Depends(current_user)):
    """Only a successful opening read marks a visit. Do not skip work finished during a slow read."""
    started = datetime.now(timezone.utc).isoformat()
    page = await actions(outcome, limit, 0, started, None, True, user_id)
    try:
        await asyncio.to_thread(get_supabase().rpc('kalmex_action_visit', {
            'p_user': user_id, 'p_at': started,
        }).execute)
    except Exception as exc:  # noqa: BLE001 - the log itself is still readable
        logging.getLogger(__name__).warning('Action visit not saved (%s)', type(exc).__name__)
        page['visit_saved'] = False
    return page


def _keys(text: str, most: int) -> list[str]:
    try:
        keys = [str(UUID(k)) for k in text.split(',') if k]
    except ValueError:
        raise Refused(422, 'request_invalid') from None
    if len(keys) > most:
        raise Refused(422, 'request_invalid')
    return keys


@router.get('/actions')
async def actions(outcome: str | None = None, limit: int = 30, offset: int = 0, since: str | None = None,
                  rows: str | None = None, fold: bool = True, user_id: str = Depends(current_user)):
    """What Kalmex did for the business, newest first, as the Action log window and the home screen's lines show it:
    the registry's one read of it (services/registry/reads.py actions_done, op `screen`) with the person's own client,
    so a member reads the actions of the chats they may read and an owner or admin the business's (blind where they may
    not read the chat: time, outcome and cost only). Pages of `limit` (30 at most 100); `outcome` is one of
    done, waiting, failed, not_confirmed; `since` (an ISO time) is the moment the person last looked, for the home
    lines. `counts` hold every outcome whatever the filter. A page holds whole lines: rows of one kind and end on one day
    are one line that names them. `rows` (keys, comma between, at most 100) reads these rows as they are now, for the same
    person: an opened line and the row after a press (`fold=false`), the list under an answer."""
    from services.registry import reads
    from services.registry.action_doors import KEYS_MAX
    keys = _keys(rows, KEYS_MAX) if rows is not None else None
    if outcome is not None and outcome not in (*reads.ACTION_GROUPS, 'attention'):
        raise Refused(422, 'request_invalid')
    client = get_supabase()
    who = principal()
    results = {}
    if since is None and who and keys is None:
        since = await asyncio.to_thread(_last_visit, client, who.person_id, user_id, datetime.now(timezone.utc), results)
    return await asyncio.to_thread(reads.actions_done, client, user_id, 'screen', who=who,
                                   filter={'outcome': outcome} if outcome else None, limit=limit, offset=offset,
                                   keys=keys, folded=fold,
                                   since=since, result_visits=results)


@router.get('/schedules')
async def schedules(user_id: str = Depends(current_user)):
    from services.background.schedules import SCHEDULES, connected_names, runs_here
    names = await asyncio.to_thread(connected_names, user_id)
    last = await asyncio.to_thread(lambda: get_supabase().table('kalmex_jobs')
                                   .select('schedule_key,status,finished_at,failure_reason,created_at')
                                   .eq('user_id', user_id).not_.is_('schedule_key', 'null')
                                   .order('created_at', desc=True).limit(500).execute().data or [])
    latest = {}
    for r in last:
        latest.setdefault(r['schedule_key'], r)
    out = []
    for s in SCHEDULES:
        if not runs_here(s, names):
            continue
        cadence = (f'every {s.every // 60} min' if s.every and s.every < 3600 else
                   f'every {s.every // 3600} h' if s.every else
                   (f'{"Sundays " if s.weekday == 6 else ""}{s.window[0]:02d}:00 to {s.window[1]:02d}:00'
                    if s.window else 'twice a day'))
        out.append({'key': s.key, 'what': s.what, 'cadence': cadence, 'every': s.every,
                    'window': list(s.window) if s.window else None, 'weekday': s.weekday, 'outbound': s.outbound,
                    'enabled': s.enabled, 'decision': s.decision, 'last': latest.get(s.key)})
    return {'schedules': out}


def _settings(user_id: str) -> dict:
    from services.background import clock
    rows = (get_supabase().table('kalmex_job_settings').select('quiet_enabled,quiet_start,quiet_end')
            .eq('user_id', user_id).limit(1).execute().data or [])
    hours = clock.hours_from_row(rows[0] if rows else None)
    now = clock.utcnow()
    quiet = clock.in_quiet_hours(user_id, now, hours)
    # the business's own zone and S08's formatting helper
    from services import locale_format as lf
    from services.workspace_settings import load
    settings = load(user_id)
    return {'quiet_enabled': hours.enabled, 'quiet_start': f'{hours.start:%H:%M}', 'quiet_end': f'{hours.end:%H:%M}',
            'timezone': clock.workspace_timezone(user_id), 'zone_label': lf.zone_label(settings),
            'local_time': lf.fmt_time(now, settings),
            'quiet_now': quiet, 'quiet_until': clock.quiet_hours_end(user_id, now, hours).isoformat() if quiet else None,
            'default': not rows}


@router.get('/settings')
async def settings(user_id: str = Depends(current_user)):
    return await asyncio.to_thread(_settings, user_id)


class QuietHoursBody(BaseModel):
    model_config = ConfigDict(extra='forbid')
    quiet_enabled: bool
    quiet_start: str = Field(pattern=r'^([01][0-9]|2[0-3]):[0-5][0-9]$')
    quiet_end: str = Field(pattern=r'^([01][0-9]|2[0-3]):[0-5][0-9]$')


@router.put('/settings', dependencies=[Depends(require_role('admin'))])
async def save_settings(body: QuietHoursBody, user_id: str = Depends(current_user)):
    await asyncio.to_thread(lambda: get_supabase().rpc('kalmex_set_quiet_hours', {
        'p_user': user_id, 'p_enabled': body.quiet_enabled, 'p_start': body.quiet_start,
        'p_end': body.quiet_end}).execute())
    return await asyncio.to_thread(_settings, user_id)


@router.get('/outbox')
async def outbox(limit: int = 50, offset: int = 0, user_id: str = Depends(current_user)):
    limit, offset = _page(limit, offset)
    rows = await asyncio.to_thread(lambda: get_supabase().table('kalmex_outbox')
                                   .select('id,channel,status,reason,release_at,sent_at,error,created_at,payload')
                                   .eq('user_id', user_id).order('created_at', desc=True)
                                   .range(offset, offset + limit).execute().data or [])
    out = []
    for r in rows[:limit]:
        payload = r.pop('payload', None) or {}
        r['preview'] = str(payload.get('text') or payload.get('body') or payload.get('label') or '')[:140]
        out.append(r)
    return {'messages': out, 'next_offset': offset + limit if len(rows) > limit else None}
