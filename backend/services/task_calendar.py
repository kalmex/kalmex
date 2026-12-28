"""A task in a person's own calendar: one entry for each person who put it there, by their own press.

    read(ctx, task, days)          which hours of these days are taken, and where the person's entry of the task stands
    add(ctx, task_id, seen)        the switch goes on: exactly what stood on the screen, once
    out(ctx, task_id)              the switch goes off
    follow(ctx, task)              the task got another day, hour or name: the person's entry goes with it now
    follower()                     the same for everybody else's entry, whoever changed or deleted the task and by whatever way

**Whose.** `ctx` is the person whose calendar it is. An entry goes only into an account this person connected themselves, and
only they are told of it. Somebody else's change of a task is brought into their calendar by the follower, which runs as
them, never as the one who changed it.

**Which.** kalmex_task_entries (written by the server only) names the entry, the account and what Kalmex wrote last. The
entry itself carries a mark with the task's id. Without the row or without the mark nothing is changed or taken out: an
entry Kalmex did not make, or one from before the marks, is only opened. An entry with guests or one that repeats is the
person's too: a change would reach other people or other days.

**What is said** is what Google holds now: `at` and `name` come from the entry as it was just read, or are left out.

**Once.** The id is ours and is written down before Google is asked, by one of several presses. An answer that was lost is
looked up. What nobody knows is said as such and settled by the next look, or by the follower. Whatever was asked of Google
has its line in the Action log of the person whose calendar it is: opened before, closed after, so a stop in between shows.

A `state`: off, on, theirs (only opened), asked (still being done), left (in an account that is not connected any more: it
stays in Google), connect (no calendar), none (this person has no calendar here), held (Kalmex is paused), not_allowed, not_done, unknown.
"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote, urlsplit

from services import locale_format as lf
from services import supabase_client as db
from services import tasks
from services.agent import autonomy, kinds, receipts
from services.agent.connectors import ToolFailed
from services.connectors import calendar, google_tools, store
from services.connectors.base import ConnectionNeedsReconnect, ConnectorError, NotConnected
from services.refusals import Refused

logger = logging.getLogger(__name__)
TABLE = 'kalmex_task_entries'
MARK = calendar.TASK
ASKED = 90                  # seconds a press may be on its way to Google before a look may settle it
WAIT = 6                    # seconds a second press waits for the end of the first
EVERY = 30                  # seconds between two looks of the follower
# Whether a colleague's change of a task goes into the calendar of the owner who switched it on, written by the server as that owner.
# Off until the product's owner says yes (asked on 26 Dec 2026): until then such an entry stays and its window says so
OTHERS = False
SOON = 5                    # seconds after a change of somebody else until it is due (kalmex_private.task_entries_due)
HOUR = timedelta(hours=1)
LINES = {'add': ('add_calendar_block', 'Added to the calendar'), 'move': ('move_calendar_block', 'Moved in the calendar'),
         'out': ('remove_calendar_block', 'Taken out of the calendar')}
GONE = (ConnectorError, ToolFailed)


async def context(workspace_id, person_id, client):
    """The business and its clock, for one person's calendar."""
    from services import business_context
    from services.agent import tool_context
    known = await asyncio.to_thread(business_context.read, client, str(workspace_id))
    return tool_context.build(str(workspace_id), person_id, '', client=client, business=known, timezone=known.zone, now=known.now())


def said(task) -> dict:
    """What a task says, in the shape of `wrote` (kalmex_private.task_said)."""
    return {'title': task['title'].strip(' \t\n\r\f\v')[:200], 'day': task['due_date'], 'time': str(task['due_time'] or '')[:5] or None}


def _behind(task, entry) -> bool:
    """Whether the entry does not say what its task says (kalmex_private.task_entry_behind)."""
    return _follows(said(task), entry['wrote']) != entry['wrote']


def _follows(now: dict, wrote: dict) -> dict:
    """What the entry says once it followed: a task without a day leaves it where it stands, and its name still follows."""
    return now if now['day'] else {**wrote, 'title': now['title']}


def _busy(entry) -> bool:
    until = entry and entry['asked_until']
    return bool(until) and datetime.fromisoformat(until) > datetime.now(timezone.utc)


# ------------------------------------------------------------------ what is there

async def _task(ctx, task_id) -> dict | None:
    try:
        task = await asyncio.to_thread(tasks.read, ctx.client, ctx.workspace_id, task_id)
    except Refused:
        return None
    return None if task['status'] == 'dismissed' else task


async def _entry(ctx, task_id) -> dict | None:
    rows = await asyncio.to_thread(lambda: ctx.client.table(TABLE).select('*').eq('user_id', ctx.workspace_id).eq('task_id', str(task_id))
                                   .eq('person_id', str(ctx.person_id)).limit(1).execute().data)
    return rows[0] if rows else None


async def _calendars(ctx) -> tuple[str | None, list[dict]]:
    """(why there is none, the calendars this person connected themselves, the first connected first)."""
    reason = await asyncio.to_thread(google_tools.allowed, ctx, 'calendar')
    if reason and reason != 'not_connected':
        return 'none', []
    try:
        rows = [] if reason else await asyncio.to_thread(google_tools.connections, ctx, 'calendar')
    except NotConnected:
        rows = []
    own = [row for row in rows if str(row.get('created_by') or '') == str(ctx.person_id)]
    return None if own else 'connect', own


def _in(entry, rows) -> dict | None:
    """The account an entry is in: the same one, also when it was disconnected and connected again."""
    return next((r for r in rows if str(r['id']) == entry['connection_id']), None) or next(
        (r for r in rows if str(r['account_id']) == entry['account_id']), None)


async def _held(ctx) -> str | None:
    """Why nothing may be written to a calendar now."""
    settings, paused = await autonomy.ability_settings(ctx.workspace_id, ctx.client)
    return 'held' if paused else 'not_allowed' if kinds.effective_modes(settings['modes'])['record'] == kinds.OFF else None


def _theirs(event, task_id) -> bool:
    mark = ((event.get('extendedProperties') or {}).get('private') or {}).get(MARK)
    return mark != str(task_id) or bool(event.get('attendees') or event.get('recurrence') or event.get('recurringEventId'))


def _changed(ctx, event, wrote) -> bool:
    """Whether the person made something of their own of it: another name or time, a note, a place, a file, a call."""
    return (event.get('summary') != wrote['title'] or calendar.stands(ctx, event) != (wrote['day'], wrote['time'])
            or calendar.lasts(ctx, event) != (HOUR if wrote['time'] else timedelta(days=1))
            or any(event.get(k) for k in ('description', 'location', 'attachments', 'conferenceData')))


def _link(event, row) -> str | None:
    link, box = str(event.get('htmlLink') or ''), store.called(row)
    if urlsplit(link).scheme != 'https' or urlsplit(link).hostname not in ('www.google.com', 'calendar.google.com'):
        return None
    # of several signed in accounts, the one it is in
    return link + (('&' if '?' in link else '?') + 'authuser=' + quote(box) if '@' in box else '')


def _state(ctx, event, row, task_id, task=None, entry=None) -> dict:
    """What Google holds, as it was read just now."""
    day, hour = calendar.stands(ctx, event)
    out = {'state': 'theirs' if _theirs(event, task_id) else 'on', 'at': {'day': day, 'time': hour}, 'link': _link(event, row),
           'account': store.called(row)}
    if task and entry and event.get('summary') == entry['wrote']['title'] != said(task)['title']:
        out['name'] = entry['wrote']['title']               # the new name did not get there; a name of the person's own is no news
    return out


# ------------------------------------------------------------------ writing it down (the server's own functions)

def _line(ctx, what: str, wrote: dict, outcome: str, entry: dict, why=None) -> dict:
    """`running`: opened before Google is asked. It says no outcome, so left open it is read as not known. Who changed the task
    stands on it, when it was not the person whose calendar it is."""
    tool, action = LINES[what]
    other = what != 'add' and entry.get('changed_by')
    when = lf.fmt_date(date.fromisoformat(wrote['day']), language='en', style='weekday') if wrote['day'] else ''
    return {'kind': 'record', 'status': outcome if outcome == 'running' else receipts.column(outcome), 'action': action,
            'summary': ', '.join(x for x in (wrote['title'], when, wrote['time'], other and f"{'removed' if what == 'out' else 'changed'} by {entry['changed_name']}") if x),
            'detail': {'tool': tool, 'content': wrote, 'event_id': entry['event_id'],
                       'allowed_by': {'by': 'colleague', 'person_id': str(other)} if other else receipts.by_request(person_id=ctx.person_id),
                       **({} if outcome == 'running' else {'outcome': outcome}), **({'reason': type(why).__name__} if why else {})}}


def _write_line(ctx, task_id, key: str, line: dict) -> None:
    """Into the Action log of the person whose calendar it is, in a chat of theirs without messages, which no list of chats
    shows. Written twice it is one line; one that was closed as not known and turns out otherwise gets a second."""
    from services.agent.store import ChatRecords
    cid = str(uuid.uuid5(uuid.NAMESPACE_URL, f'kalmex:task-entry:{task_id}:{ctx.person_id}'))
    ctx.client.table('kalmex_chat_sessions').upsert({'id': cid, 'user_id': str(ctx.workspace_id), 'author_id': str(ctx.person_id)}, ignore_duplicates=True).execute()
    record = ChatRecords(ctx.client, ctx.workspace_id, ctx.person_id, cid).receipt
    if record(key, line).get('status') != line['status']:
        record(key + ':found', line)


async def _call(ctx, fn: str, entry: dict, **params):
    named = {'p_user': str(ctx.workspace_id), 'p_task': str(entry['task_id']), 'p_person': str(ctx.person_id), 'p_event': entry['event_id'], **params}
    return await asyncio.to_thread(lambda: ctx.client.rpc(fn, named).execute().data)


def _key() -> str:
    return f'task-entry:{uuid.uuid4().hex}'


async def _ask(ctx, entry, what: str, wrote: dict) -> str | None:
    """The key of the opened line; None: somebody else is at this entry."""
    key = _key()
    if not await _call(ctx, 'kalmex_task_entry_ask', entry, p_what=what, p_seconds=ASKED, p_line=key):
        return None
    await _opened(ctx, entry, key, _line(ctx, what, wrote, 'running', entry))
    return key


async def _opened(ctx, entry, key, line) -> None:
    try:
        await asyncio.to_thread(_write_line, ctx, entry['task_id'], key, line)
    except Exception as exc:  # noqa: BLE001 - it is written when it is closed; nothing is said as ended without it
        logger.warning('the line of task %s was not opened (%s)', entry['task_id'], type(exc).__name__)


async def _end(ctx, entry, end: str, *, wrote=None, event=None, row=None, key=None, line=None) -> bool:
    """What became of it: first its line in the log, then the entry itself. Both say the same when they are asked again, so an
    answer of the database that was lost is asked for once more; when it stays away, the next look does it."""
    for wait in (0.3, 1, 0):
        try:
            if key and line:
                await asyncio.to_thread(_write_line, ctx, entry['task_id'], key, line)
                key = None
            return bool(await _call(ctx, 'kalmex_task_entry_end', entry, p_end=end, p_wrote=wrote, p_link=(event or {}).get('htmlLink'),
                                    p_connection=row and str(row['id'])))
        except Exception as exc:  # noqa: BLE001 - Google's part is done, whatever the database says
            logger.warning('the entry of task %s was not written down (%s)', entry['task_id'], type(exc).__name__)
            if not wait:
                raise _NotKept() from exc
            await asyncio.sleep(wait)


class _NotKept(Exception):
    """Google did it, and the database does not answer: said as still being done."""


def _failure(exc) -> str:
    return 'connect' if isinstance(exc, (NotConnected, ConnectionNeedsReconnect)) else 'not_done'


async def _settled(ctx, entry, event, row) -> dict | None:
    """An entry whose press got no answer in its time: Google was asked now, and it says what became of it."""
    asked = entry['asked']
    if not asked:
        return entry
    happened = bool(event) == (asked == 'add')
    line = _line(ctx, asked, entry['wrote'], 'done' if happened else 'failed', entry)
    await _end(ctx, entry, 'on' if event else 'gone', event=event, row=row, key=entry['line'], line=line)
    return {**entry, 'asked': None, 'asked_until': None, 'line': None} if event else None


# ------------------------------------------------------------------ going with the task

def _change(ctx, event, task, wrote) -> dict:
    """What of the entry is to change: only what changed in the task since Kalmex wrote last, never a name the person gave it in
    Google. As long as they made it, it stays."""
    now, out = said(task), {}
    if now['title'] != wrote['title'] and event.get('summary') == wrote['title']:
        out['summary'] = now['title']
    if now['day'] and (now['day'], now['time']) != (wrote['day'], wrote['time']) and calendar.stands(ctx, event) != (now['day'], now['time']):
        length = calendar.lasts(ctx, event) if (event.get('start') or {}).get('dateTime') else HOUR
        out.update(calendar.moved(ctx, *_times(ctx, now, length)))
    return out


def _times(ctx, now: dict, length=HOUR) -> tuple[str, str]:
    if now['time']:
        return calendar.hours_of(ctx, now['day'], now['time'], length)
    return now['day'], (date.fromisoformat(now['day']) + timedelta(days=1)).isoformat()


async def follow(ctx, task: dict, was: dict | None = None) -> dict | None:
    """The person's own entry of a task that changed goes with it now. None: they have none. (`was` is not needed: what is
    still to be done is known from what was written last.) Everybody else's is the follower's."""
    wake()
    return await _follow(ctx, task['id'])


async def _follow(ctx, task_id) -> dict | None:
    entry = await _entry(ctx, task_id)
    if entry is None:
        return None
    why, rows = await _calendars(ctx)
    row = _in(entry, rows)
    if not row:
        return {'state': 'none'} if why == 'none' else {'state': 'left', 'link': entry['link'], 'connect': not rows}
    if _busy(entry):
        return {'state': 'asked'}
    held = await _held(ctx)
    event = key = None
    try:
        for _ in range(6):                                  # of several quick changes the last one is what stays
            event = await calendar.entry(ctx, row, entry['event_id'])
            entry = await _settled(ctx, entry, event, row)
            if entry is None:
                return {'state': 'off'}
            if event is None:                               # taken out in Google: the switch goes off by itself
                await _end(ctx, entry, 'gone')
                return {'state': 'off'}
            task = None if entry['task_gone'] else await _task(ctx, task_id)
            if task is None:
                return {'state': held} if held else await _take(ctx, entry, event, row, last=True)
            state = _state(ctx, event, row, task_id, task, entry)
            if not _behind(task, entry) or state['state'] == 'theirs':
                return state
            if held:
                return {**state, 'state': held}
            now, change = _follows(said(task), entry['wrote']), _change(ctx, event, task, entry['wrote'])
            if change:
                key = await _ask(ctx, entry, 'move', now)
                if not key:
                    return {'state': 'asked'}
                after = await calendar.write(ctx, row, entry['event_id'], change)
                if after and _change(ctx, after, task, entry['wrote']):
                    event = after
                    raise ToolFailed('Google did not take the change.')
                await _end(ctx, entry, 'on' if after else 'gone', wrote=now, event=after, row=row, key=key,
                           line=_line(ctx, 'move', now, 'done' if after else 'failed', entry))
                if not after:
                    return {'state': 'off'}
            else:                                           # it stands there already; an open line of a change that got no answer is closed
                await _end(ctx, entry, 'on', wrote=now, event=event, row=row, key=entry['line'],
                           line=entry['line'] and _line(ctx, 'move', now, 'done', entry))
            entry, key = {**entry, 'wrote': now, 'line': None}, None
        return {'state': 'asked'}
    except _NotKept:
        return {'state': 'asked'}
    except calendar.NoAnswer:
        await _quiet(_end(ctx, entry, 'unsure', key=key, line=_line(ctx, 'move', now, 'unknown', entry)))
        return {'state': 'unknown'}
    except GONE as exc:
        if key:
            await _quiet(_end(ctx, entry, 'later', key=key, line=_line(ctx, 'move', now, 'failed', entry, exc)))
        return {**(_state(ctx, event, row, task_id, task, entry) if event and task else {}), 'state': _failure(exc)}


async def _quiet(work) -> None:
    try:
        await work
    except _NotKept:
        pass


# ------------------------------------------------------------------ putting it in

async def add(ctx, task_id, seen: dict, account: str | None = None) -> dict:
    """`seen`: what stood on the screen. `account`: which of the person's own calendars, when they have several."""
    why, rows = await _calendars(ctx)
    if why:
        return {'state': why}
    until = time.monotonic() + WAIT
    while True:
        task = await _task(ctx, task_id)
        if task is None:
            raise Refused(404, 'not_found')
        now = said(task)
        if now != said(seen) or not task['due_date']:
            raise Refused(409, 'task_changed')
        entry = await _entry(ctx, task_id)
        if not _busy(entry):
            if entry and _in(entry, rows):                  # it is there, or its last press was never answered
                got, gone = await _follow(ctx, task_id), entry['task_gone']
                entry = await _entry(ctx, task_id)
                # the entry of a deleted task of the same id goes first; kept in Google, it is nobody's here any more
                if got and got['state'] != 'off' and (entry or not gone):
                    return got
            if held := await _held(ctx):
                return {'state': held}
            row = next((r for r in rows if store.called(r) == account), None) or await _usual(ctx, rows)
            new = {'task_id': task_id, 'event_id': uuid.uuid4().hex}
            key = _key()
            if await _call(ctx, 'kalmex_task_entry_add', new, p_connection=str(row['id']), p_instead=entry and entry['event_id'], p_said=now,
                           p_seconds=ASKED, p_line=key):
                await _opened(ctx, new, key, _line(ctx, 'add', now, 'running', new))
                return await _put(ctx, task_id, new, row, now, key)
        if time.monotonic() > until:                        # another press is at it, and Google is slow
            return {'state': 'asked'}
        await asyncio.sleep(0.4)


async def _put(ctx, task_id, new, row, now, key) -> dict:
    eid = new['event_id']
    try:
        start, end = _times(ctx, now)
        made = await calendar.insert(ctx, row, eid, {'title': now['title'], 'start': start, 'end': end, 'free': not now['time'],
                                                     'mark': {MARK: str(task_id)}})
        kept = await _end(ctx, new, 'on', event={'htmlLink': made.get('link')}, row=row, key=key, line=_line(ctx, 'add', now, 'done', new))
    except _NotKept:
        return {'state': 'asked'}
    except calendar.NoAnswer:
        await _quiet(_end(ctx, new, 'unsure', key=key, line=_line(ctx, 'add', now, 'unknown', new)))
        return {'state': 'unknown'}
    except GONE as exc:
        await _quiet(_end(ctx, new, 'gone', key=key, line=_line(ctx, 'add', now, 'failed', new, exc)))
        return {'state': _failure(exc)}
    if not kept:                                            # this press took too long, and another entry is the task's by now
        try:
            await calendar.write(ctx, row, eid)
            await _quiet(_end(ctx, new, 'gone', key=_key(), line=_line(ctx, 'out', now, 'done', new)))
        except (calendar.NoAnswer, *GONE) as exc:
            await _quiet(_end(ctx, new, 'gone', key=_key(), line=_line(ctx, 'out', now, 'unknown', new, exc)))
        return await _follow(ctx, task_id) or {'state': 'off'}
    task = await _task(ctx, task_id)
    if task is None or said(task) != now:                   # changed or deleted while it was on its way
        return await _follow(ctx, task_id) or {'state': 'off'}
    day, _, hour = made['start'].partition(' ')
    return {'state': 'on', 'at': {'day': day, 'time': hour or None}, 'link': _link({'htmlLink': made.get('link')}, row), 'account': store.called(row)}


async def _usual(ctx, rows) -> dict:
    """The calendar this person used last, else the first they connected."""
    if len(rows) > 1:
        last = await asyncio.to_thread(lambda: ctx.client.table(TABLE).select('account_id,connection_id').eq('user_id', ctx.workspace_id)
                                       .eq('person_id', str(ctx.person_id)).order('created_at', desc=True).limit(1).execute().data)
        if last and (row := _in(last[0], rows)):
            return row
    return min(rows, key=lambda r: (str(r.get('created_at') or ''), str(r['id'])))


# ------------------------------------------------------------------ taking it out

async def out(ctx, task_id) -> dict | None:
    """None: this person has no entry of the task."""
    until = time.monotonic() + WAIT
    while _busy(entry := await _entry(ctx, task_id)):
        if time.monotonic() > until:
            return {'state': 'asked'}
        await asyncio.sleep(0.4)
    if entry is None or entry['task_gone']:
        return None
    why, rows = await _calendars(ctx)
    row = _in(entry, rows)
    if not row:
        return {'state': 'none'} if why == 'none' else {'state': 'left', 'link': entry['link'], 'connect': not rows}
    if held := await _held(ctx):
        return {'state': held}
    try:
        event = await calendar.entry(ctx, row, entry['event_id'])
        entry = await _settled(ctx, entry, event, row)
        if entry is None:
            return {'state': 'off'}
        if event is None:
            await _end(ctx, entry, 'gone')
            return {'state': 'off'}
        return await _take(ctx, entry, event, row)
    except _NotKept:
        return {'state': 'asked'}
    except GONE as exc:
        return {'state': _failure(exc)}


async def _take(ctx, entry, event, row, last=False) -> dict:
    """`last`: its task is gone. An entry the person made their own stays, and then nobody follows it any more."""
    task_id, eid, wrote = entry['task_id'], entry['event_id'], entry['wrote']
    if _theirs(event, task_id) or _changed(ctx, event, wrote):
        if last:
            await _end(ctx, entry, 'gone')
        return {**_state(ctx, event, row, task_id), 'kept': True}
    key = await _ask(ctx, entry, 'out', wrote)
    if not key:
        return {'state': 'asked'}
    try:
        if await calendar.write(ctx, row, eid):
            raise ToolFailed('Google did not take the entry out.')
    except calendar.NoAnswer:
        await _quiet(_end(ctx, entry, 'unsure', key=key, line=_line(ctx, 'out', wrote, 'unknown', entry)))
        return {'state': 'unknown'}
    except GONE as exc:
        await _quiet(_end(ctx, entry, 'later', key=key, line=_line(ctx, 'out', wrote, 'failed', entry, exc)))
        return {'state': _failure(exc)}
    try:
        await _end(ctx, entry, 'gone', key=key, line=_line(ctx, 'out', wrote, 'done', entry))
    except _NotKept:
        return {'state': 'asked'}
    return {'state': 'off'}


# ------------------------------------------------------------------ reading

async def read(ctx, task: dict | None, days: list[date]) -> dict:
    """Read behind the open window. What could not be read is left out, and the window is the same without it."""
    why, rows = await _calendars(ctx)
    entry = await _entry(ctx, task['id']) if task and why != 'none' else None
    if entry and entry['task_gone']:                        # of a deleted task with the same id: on its way out, not this one's
        entry = None
    if why:
        return {**({'state': 'left', 'link': entry['link'], 'connect': True} if entry else {'state': why}), 'taken': {}}
    row = _in(entry, rows) if entry else None
    state, taken = await asyncio.gather(_stands(ctx, task, entry, row, rows), calendar.taken_hours(ctx, rows, days, but=entry['event_id'] if entry else ''),
                                        return_exceptions=True)
    for got in (state, taken):
        if isinstance(got, BaseException):
            if not isinstance(got, (*GONE, _NotKept)):
                raise got
            logger.info('a calendar was not read (%s)', type(got).__name__)
    out = {'state': 'unknown'} if isinstance(state, Exception) else state
    if len(rows) > 1:
        out = {'account': store.called(await _usual(ctx, rows)), **out, 'accounts': [store.called(r) for r in rows]}
    return {**out, 'taken': {} if isinstance(taken, Exception) else taken}


async def _stands(ctx, task, entry, row, rows) -> dict:
    if entry is None:
        return await _earlier(ctx, task, rows) if task and ':' in str(task['calendar_event_id'] or '') else {'state': 'off'}
    if row is None:
        return {'state': 'left', 'link': entry['link']}
    if _busy(entry):
        return {'state': 'asked'}
    event = await calendar.entry(ctx, row, entry['event_id'])
    entry = await _settled(ctx, entry, event, row)
    if event is None or entry is None:
        if entry:
            await _end(ctx, entry, 'gone')
        return {'state': 'off'}
    return {**_state(ctx, event, row, task['id'], task, entry), **({'behind': True} if _behind(task, entry) else {})}


async def _earlier(ctx, task, rows) -> dict:
    """An entry from before the marks, named in the task itself: it is opened, never changed."""
    connection, _, eid = str(task['calendar_event_id']).rpartition(':')
    row = next((r for r in rows if str(r['id']) == connection.rpartition(':')[2]), None)
    event = await calendar.entry(ctx, row, eid) if row and eid.isalnum() else None
    return {**_state(ctx, event, row, task['id']), 'state': 'theirs'} if event else {'state': 'off'}


def shown(client, workspace_id, person_id, rows: list[dict]) -> list[dict]:
    """Tasks as a screen gets them: never where an entry is, only whether this person has one and whether it stands as the task
    does (`calendar`: on, behind, asked, or earlier for one from before the marks)."""
    marked = [r['id'] for r in rows if r['calendar_event_id']]
    mine = {}
    for i in range(0, len(marked), 100):
        got = client.table(TABLE).select('task_id,wrote,asked,asked_until,task_gone').eq('user_id', str(workspace_id)).eq('person_id', str(person_id)) \
            .in_('task_id', marked[i:i + 100]).execute().data or []
        mine.update({e['task_id']: e for e in got if not e['task_gone']})

    def one(row):
        out, entry = {k: v for k, v in row.items() if k != 'calendar_event_id'}, mine.get(row['id'])
        if entry:
            out['calendar'] = 'asked' if _busy(entry) else 'behind' if entry['asked'] or _behind(row, entry) else 'on'
        elif ':' in str(row['calendar_event_id'] or ''):
            out['calendar'] = 'earlier'
        return out
    return [one(r) for r in rows]


# ------------------------------------------------------------------ the follower: everybody's entries, as the person whose they are

_awake: asyncio.Event | None = None


def wake() -> None:
    """A task changed here: look as soon as it is due, not in half a minute."""
    if _awake is not None:
        _awake.set()


def _due() -> list[dict]:
    with db.service_scope('job:task_entries'):
        return db.get_supabase().rpc('kalmex_task_entries_due', {'p_limit': 20, 'p_others': OTHERS}).execute().data or []


async def _follow_as(row: dict) -> None:
    from services.tenancy import run_as_author
    try:
        with db.bound_job(row['user_id'], 'job:task_entry'):
            async with run_as_author(row['user_id'], row['person_id']):
                await _follow(await context(row['user_id'], row['person_id'], db.get_supabase()), row['task_id'])
    except Exception as exc:  # noqa: BLE001 - one entry stops no other; it is due again later
        logger.warning('the entry of task %s was not followed (%s)', row['task_id'], type(exc).__name__)


async def follow_due() -> list[dict]:
    """-> the entries that were due."""
    rows = await asyncio.to_thread(_due)
    # each a task of its own, so one's business and person are never another's; a press only wakes the follower, it runs in
    # the context the server started it in and holds nothing of whoever pressed
    await asyncio.gather(*(_follow_as(r) for r in rows))
    return rows


async def follower() -> None:
    """One for each server process. An entry is taken by one of them, for a while."""
    global _awake
    _awake = asyncio.Event()
    while True:
        more = []
        try:
            more = await follow_due()
        except Exception as exc:  # noqa: BLE001 - it looks again when the database is back
            logger.warning('the entries of tasks were not looked at (%s)', type(exc).__name__)
        if not more:
            try:
                await asyncio.wait_for(_awake.wait(), EVERY)
                await asyncio.sleep(SOON + 0.2)             # several changes of one task are one write
            except asyncio.TimeoutError:
                pass
            _awake.clear()
