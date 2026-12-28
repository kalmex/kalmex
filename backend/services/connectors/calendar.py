"""Read connected calendars and create owner-only blocks."""

import asyncio
import base64
import hashlib
from datetime import date, datetime, time, timedelta, timezone
from services.mail_people import parseaddr
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from services.agent.connectors import ToolFailed
from services.connectors import google_tools as tools, store, use
from services.connectors.base import NotConnected
from services.connectors.google import endpoints
from services.provider_http import tls

UTC = timezone.utc
TASK = 'kalmexTask'         # the private mark in an entry Kalmex put in for a task: the task's id (services/task_calendar.py)
_SHARED = {'freeBusyReader', 'reader', 'writer', 'writerWithoutPrivateAccess', 'owner'}


def _zone(ctx):
    try:
        return ZoneInfo(ctx.timezone or 'UTC')
    except (ValueError, ZoneInfoNotFoundError):
        raise ToolFailed('The business time zone could not be read.') from None


def _parse(value, zone, *, end_of_day=False):
    text = str(value or '').strip()
    try:
        if len(text) == 10:
            day = date.fromisoformat(text)
            return datetime.combine(day + timedelta(days=int(end_of_day)), time(0), zone)
        moment = datetime.fromisoformat(text.replace('Z', '+00:00'))
        if moment.tzinfo is not None:
            return moment
        local = moment.replace(tzinfo=zone)
        if local.astimezone(UTC).astimezone(zone).replace(tzinfo=None) != moment:
            raise ToolFailed('That local time does not occur on this date.')
        if local.utcoffset() != local.replace(fold=1).utcoffset():
            raise ToolFailed('That local time occurs twice. Include its UTC offset.')
        return local
    except (ValueError, OverflowError):
        raise ToolFailed('A date or an ISO date and time is needed.') from None


def _window(start, end, zone, *, read=False):
    lo, hi = _parse(start, zone), _parse(end, zone, end_of_day=read)
    if hi.astimezone(UTC) <= lo.astimezone(UTC):
        raise ToolFailed('The end must be after the start.')
    return lo, hi


def _google_time(value, dt, zone):
    if len(str(value).strip()) == 10:
        return {'date': dt.date().isoformat()}
    local = dt.astimezone(zone)
    if datetime.fromisoformat(str(value).strip().replace('Z', '+00:00')).tzinfo is None:
        local = local.replace(tzinfo=None)
    return {'dateTime': local.isoformat(timespec='seconds'), 'timeZone': str(zone)}


def _read_time(value, zone):
    if value.get('date'):
        return str(value['date'])
    if value.get('dateTime'):
        return _parse(value['dateTime'], value.get('timeZone') and ZoneInfo(value['timeZone']) or zone
                      ).astimezone(zone).isoformat()
    return ''


def event_id(workspace_id, key):
    digest = hashlib.sha256(f'{workspace_id}:{key}'.encode()).digest()
    return base64.b32hexencode(digest).decode('ascii').rstrip('=').lower()


def _url(calendar_id='primary'):
    return f'{endpoints().calendar}/calendars/{tools.path_id(calendar_id)}/events'


async def _list(client, box, zone, lo, hi, calendar_id='primary', *, other=False):
    page, items = None, []
    while True:
        params = {'timeMin': lo.isoformat(), 'timeMax': hi.isoformat(), 'singleEvents': 'true',
                  'orderBy': 'startTime', 'timeZone': str(zone), 'maxResults': 250}
        if page:
            params['pageToken'] = page
        response = await box.checked(client, 'GET', _url(calendar_id), 'reading calendar events', params=params,
                                     accept=(200, 403, 404) if other else (200,))
        if response.status_code != 200:
            if response.status_code == 404 or box.reason(response) == 'provider_refused':
                return None
            await box.fail(response, 'reading the shared calendar')
        data = response.json()
        if other and data.get('accessRole') not in _SHARED:
            return None
        items.extend(event for event in data.get('items') or () if event.get('status') != 'cancelled')
        page = data.get('nextPageToken')
        if not page:
            return items


def _plain(value: str) -> str:
    """A read time on the business's clock as a plain local date and time, no offset or zone name (a date stays a date)."""
    return value[:16].replace('T', ' ') if 'T' in value else value


def _view(event, row, zone):
    start = event.get('start') or {}
    return {'id': tools.qualify(row['id'], event['id']), 'summary': event.get('summary') or '',
            'start': _plain(_read_time(start, zone)), 'end': _plain(_read_time(event.get('end') or {}, zone)),
            'all_day': bool(start.get('date')), 'location': event.get('location') or '',
            'attendees': [a['email'] for a in event.get('attendees') or () if a.get('email')],
            'calendar': store.called(row)}


async def events(ctx, start, end):
    rows = await asyncio.to_thread(tools.connections, ctx, 'calendar')
    zone = _zone(ctx)
    lo, hi = _window(start, end, zone, read=True)
    result = []
    async with httpx.AsyncClient(verify=tls(), timeout=12) as client:
        for row in rows:
            box = await tools.GoogleRequest(ctx, row, 'calendar').open()
            result.extend(_view(event, row, zone) for event in await _list(client, box, zone, lo, hi))
    return {'events': sorted(result, key=lambda event: event['start'])}


async def entries(ctx, row, lo, hi) -> list[dict]:
    """The entries of one account's calendar between two moments, for the Command deck: hours as moments, whole days as dates.
    What the person declined and where they work that day is nothing to do. `task`: the task Kalmex put it in for."""
    zone = _zone(ctx)
    box = await tools.GoogleRequest(ctx, row, 'calendar', background=True).open()
    async with httpx.AsyncClient(verify=tls(), timeout=12) as client:
        items = await _list(client, box, zone, lo, hi)
    out = []
    for event in items:
        start, end = event.get('start') or {}, event.get('end') or {}
        if not _read_time(start, zone) or not _read_time(end, zone) or event.get('eventType') == 'workingLocation' or any(
                a.get('self') and a.get('responseStatus') == 'declined' for a in event.get('attendees') or ()):
            continue
        link = str(event.get('htmlLink') or '')
        out.append({'id': tools.qualify(row['id'], event['id']), 'uid': str(event.get('iCalUID') or event['id']),
                    'title': ' '.join(str(event.get('summary') or '').split())[:200], 'all_day': bool(start.get('date')),
                    'start': _read_time(start, zone), 'end': _read_time(end, zone),
                    'link': link if link.startswith('https://') else None,
                    'task': ((event.get('extendedProperties') or {}).get('private') or {}).get(TASK)})
    return out


def _busy(items, zone, lo, hi):
    bounds = []
    for event in items:
        if event.get('transparency') == 'transparent':
            continue
        start = _read_time(event.get('start') or {}, zone)
        end = _read_time(event.get('end') or {}, zone)
        start = max(lo.astimezone(UTC), _parse(start, zone).astimezone(UTC))
        end = min(hi.astimezone(UTC), _parse(end, zone).astimezone(UTC))
        if start < end:
            bounds.append((start, end))
    merged = []
    for start, end in sorted(bounds):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return [{'start': start.astimezone(zone).isoformat(), 'end': end.astimezone(zone).isoformat()}
            for start, end in merged]


async def free_busy(ctx, person, start, end):
    rows = await asyncio.to_thread(tools.connections, ctx, 'calendar')
    zone = _zone(ctx)
    lo, hi = _window(start, end, zone, read=True)
    owner, other, shared = [], [], False
    _, email = parseaddr(str(person or ''))
    async with httpx.AsyncClient(verify=tls(), timeout=12) as client:
        for row in rows:
            box = await tools.GoogleRequest(ctx, row, 'calendar').open()
            owner.extend(await _list(client, box, zone, lo, hi))
            if email and '@' in email and not shared:
                items = await _list(client, box, zone, lo, hi, email, other=True)
                if items is not None:
                    other, shared = items, True
    result = {'owner_busy': _busy(owner, zone, lo, hi)}     # times carry their offset; no zone name for the model
    if person:
        result.update(person=email, shared=shared)
    if shared:
        result['other_busy'] = _busy(other, zone, lo, hi)
    return result


async def _calendar(ctx, name=''):
    """The calendar the card names, or the one rule for a block that names none."""
    rows = await asyncio.to_thread(tools.connections, ctx, 'calendar')
    if name:
        row = next((r for r in rows if store.called(r) == name), None)
        if row is None:
            raise ToolFailed(f'The calendar of {name} is not connected any more, so nothing was added.')
        return row
    # Keep the write target fixed when a failure changes a connection's health (the one rule: tools.write_to).
    return tools.write_to(rows, 'calendar')


async def _get(client, box, eid):
    return await box.checked(client, 'GET', f'{_url()}/{eid}', 'finding a calendar block', accept=(200, 404))


def _receipt(response, row, eid, zone):
    if response.status_code == 404:
        return None
    result = response.json()
    if result.get('id') != eid or result.get('status') == 'cancelled':
        raise ToolFailed('Google did not confirm the calendar block.')
    return {'status': 'created', 'event_id': tools.qualify(row['id'], eid), 'calendar': store.called(row),
            'summary': result.get('summary'), 'start': _plain(_read_time(result.get('start') or {}, zone)),
            'end': _plain(_read_time(result.get('end') or {}, zone)),
            **({'link': str(result['htmlLink'])} if str(result.get('htmlLink') or '').startswith('https://') else {})}


class NoAnswer(Exception):
    """Google was asked for a block and nobody knows whether it is there: not added and not refused (actions._run: unsure)."""


async def _arrived(client, box, row, eid, zone) -> dict:
    """The answer to a new block was lost. Its id is ours, so one look tells whether it is there."""
    try:
        response = await box.request(client, 'GET', f'{_url()}/{eid}')
    except httpx.HTTPError:
        response = None
    if response is not None and response.status_code == 200 and (found := _receipt(response, row, eid, zone)):
        return found
    if response is not None and response.status_code in (404, 410):
        raise ToolFailed('Google did not answer, and the block is not in the calendar.')
    raise NoAnswer('Google did not say whether the block was added.')


async def add_event(ctx, content, key):
    if not key:
        raise ToolFailed('A calendar block needs an action key.')
    row = await _calendar(ctx, str(content.get('calendar') or ''))
    return await insert(ctx, row, event_id(ctx.workspace_id, key), content)


async def insert(ctx, row, eid, content):
    """A new block under an id of ours: asked twice with the same id it is there once. `free`: a day it stands on is not
    told as busy to others. `mark`: names only Kalmex reads in the entry, by which it knows its own again."""
    zone = _zone(ctx)
    start, end = content.get('start'), content.get('end')
    lo, hi = _window(start, end, zone)
    if (len(str(start).strip()) == 10) != (len(str(end).strip()) == 10):
        raise ToolFailed('Use two dates for an all-day block, or include a time at both ends.')
    body = {'id': eid, 'summary': str(content['title']), 'start': _google_time(start, lo, zone),
            'end': _google_time(end, hi, zone), **({'transparency': 'transparent'} if content.get('free') else {}),
            **({'extendedProperties': {'private': content['mark']}} if content.get('mark') else {})}
    box = await tools.GoogleRequest(ctx, row, 'calendar').open()
    async with httpx.AsyncClient(verify=tls(), timeout=12) as client:
        what = 'creating the calendar block'
        try:
            response = await box.request(client, 'POST', _url(), json=body, params={'sendUpdates': 'none'})
        except (httpx.ConnectError, httpx.ConnectTimeout):
            await box.fail(None, what)                      # nothing was handed over
        except httpx.HTTPError:
            return await _arrived(client, box, row, eid, zone)
        if response.status_code >= 500:
            return await _arrived(client, box, row, eid, zone)
        if response.status_code not in (200, 201, 409):
            await box.fail(response, what)
        await asyncio.to_thread(use.worked, box.ws, box.row)
        if response.status_code == 409:
            response = await _get(client, box, eid)
    result = _receipt(response, row, eid, zone)
    if result is None:
        raise ToolFailed('Google did not confirm the calendar block.')
    return result


# ------------------------------------------------------------------ one entry, in the account it was put into

def _there(response) -> dict | None:
    event = response.json() if response.status_code == 200 else {}
    return event if event and event.get('status') != 'cancelled' else None


async def entry(ctx, row: dict, eid: str) -> dict | None:
    """The entry as it stands at Google now. None: it is not there any more."""
    box = await tools.GoogleRequest(ctx, row, 'calendar').open()
    async with httpx.AsyncClient(verify=tls(), timeout=12) as client:
        return _there(await box.checked(client, 'GET', f'{_url()}/{tools.path_id(eid)}', 'finding a calendar entry', accept=(200, 404, 410)))


async def write(ctx, row: dict, eid: str, change: dict | None = None) -> dict | None:
    """Change the named parts of an entry or, without a change, take it out. -> the entry as it stands after it, None when
    it is gone. A lost answer is looked up once, so the caller compares; NoAnswer when nobody knows. Nobody is written to."""
    box = await tools.GoogleRequest(ctx, row, 'calendar').open()
    url, what = f'{_url()}/{tools.path_id(eid)}', 'changing a calendar entry' if change else 'taking out a calendar entry'
    async with httpx.AsyncClient(verify=tls(), timeout=12) as client:
        try:
            response = await box.request(client, 'PATCH' if change else 'DELETE', url, params={'sendUpdates': 'none'},
                                         **({'json': change} if change else {}))
        except (httpx.ConnectError, httpx.ConnectTimeout):
            await box.fail(None, what)                      # nothing was handed over
        except httpx.HTTPError:
            response = None
        if response is None or response.status_code >= 500:
            try:
                response = await box.request(client, 'GET', url)
            except httpx.HTTPError:
                response = None
            if response is None or response.status_code not in (200, 404, 410):
                raise NoAnswer('Google did not say whether the entry was changed.')
            return _there(response)
        if response.status_code not in (200, 204, 404, 410):
            await box.fail(response, what)
        await asyncio.to_thread(use.worked, box.ws, box.row)
        return _there(response)


def stands(ctx, event: dict) -> tuple[str, str | None]:
    """The day and the hour an entry begins, on the business's clock; no hour: whole days."""
    day, _, hour = _plain(_read_time(event.get('start') or {}, _zone(ctx))).partition(' ')
    return day, hour or None


def lasts(ctx, event: dict) -> timedelta:
    """How long an entry is; one of whole days: in days."""
    zone = _zone(ctx)
    start, end = (_parse(_read_time(event.get(k) or {}, zone), zone) for k in ('start', 'end'))
    return end.astimezone(UTC) - start.astimezone(UTC) if len(_read_time(event['start'], zone)) > 10 else end.replace(tzinfo=None) - start.replace(tzinfo=None)


def hours_of(ctx, day: str, hour: str, length: timedelta) -> tuple[str, str]:
    """Begin and end of an entry with an hour, each with its offset, so it is as long as it says also in the night the clocks
    change. Of an hour that comes twice the first one is meant."""
    zone = _zone(ctx)
    try:
        start = datetime.fromisoformat(f'{day}T{hour}').replace(tzinfo=zone)
    except ValueError:
        raise ToolFailed('A date and an hour are needed.') from None
    if start.astimezone(UTC).astimezone(zone).replace(tzinfo=None) != start.replace(tzinfo=None):
        raise ToolFailed('That local time does not occur on this date.')
    return start.isoformat(), (start.astimezone(UTC) + length).astimezone(zone).isoformat()


def moved(ctx, start: str, end: str) -> dict:
    """The parts of an entry that say when it is. Google merges a change into what is there, so the other way of saying it
    (a day, a day with an hour) is taken out by name."""
    zone = _zone(ctx)
    lo, hi = _window(start, end, zone)
    whole = len(start) == 10
    empty = {'dateTime': None, 'timeZone': None} if whole else {'date': None}
    return {'start': {**empty, **_google_time(start, lo, zone)}, 'end': {**empty, **_google_time(end, hi, zone)},
            'transparency': 'transparent' if whole else 'opaque'}


async def taken_hours(ctx, rows: list[dict], days: list[date], but: str = '') -> dict[str, list[int]]:
    """{day: the hours of it that are taken} in these calendars, on the business's clock. An hour counts as taken when
    something that is told as busy stands in any part of it. `but`: the id of the one entry that does not count."""
    zone, spans = _zone(ctx), []
    for day in sorted(set(days)):
        if spans and day - spans[-1][1] == timedelta(days=1):
            spans[-1][1] = day
        else:
            spans.append([day, day])

    async def busy(client, box, first, last):
        lo, hi = _window(first.isoformat(), last.isoformat(), zone, read=True)
        items = [e for e in await _list(client, box, zone, lo, hi) if e.get('id') != but]
        return [(_parse(b['start'], zone), _parse(b['end'], zone)) for b in _busy(items, zone, lo, hi)]

    async with httpx.AsyncClient(verify=tls(), timeout=12) as client:
        boxes = [await tools.GoogleRequest(ctx, row, 'calendar').open() for row in rows]
        found = await asyncio.gather(*(busy(client, box, *span) for box in boxes for span in spans))
    blocks = [block for part in found for block in part]

    def taken(day, hour):
        lo = datetime.combine(day, time(hour), zone).astimezone(UTC)
        return any(start < lo + timedelta(hours=1) and end > lo for start, end in blocks)
    return {day.isoformat(): [hour for hour in range(24) if taken(day, hour)] for day in sorted(set(days))}


async def remove_event(ctx, made: dict) -> bool:
    """Take a block Kalmex made out of the calendar again. `made`: the receipt of that action. False when the person
    changed it since: theirs now, so it stays. One that is gone already is taken out."""
    connection_id, _, eid = str(made['event_id']).partition(':')
    rows = await asyncio.to_thread(tools.connections, ctx, 'calendar')
    row = next((r for r in rows if str(r['id']) == connection_id), None)
    if row is None:
        raise NotConnected('google', 'calendar')
    box = await tools.GoogleRequest(ctx, row, 'calendar').open()
    async with httpx.AsyncClient(verify=tls(), timeout=12) as client:
        response = await _get(client, box, eid)
        event = response.json() if response.status_code == 200 else {}
        if not event or event.get('status') == 'cancelled':
            return True
        now = _receipt(response, row, eid, _zone(ctx))
        if any(now[k] != made.get(k) for k in ('summary', 'start', 'end')):
            return False
        await box.checked(client, 'DELETE', f'{_url()}/{eid}', 'removing the calendar block',
                          params={'sendUpdates': 'none'}, accept=(200, 204, 404, 410))
    return True


async def find_event(ctx, key):
    """The block of this action, in whichever calendar it was put. None only when every one of them says it is not there."""
    eid = event_id(ctx.workspace_id, key)
    async with httpx.AsyncClient(verify=tls(), timeout=12) as client:
        for row in await asyncio.to_thread(tools.connections, ctx, 'calendar'):
            box = await tools.GoogleRequest(ctx, row, 'calendar').open()
            if found := _receipt(await _get(client, box, eid), row, eid, _zone(ctx)):
                return found
    return None
