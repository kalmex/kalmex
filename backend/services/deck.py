"""The board of the Command deck: five numbers of the day, the day as a line, and the mails nobody answered.

Everything here answers from what Kalmex keeps; Google is asked behind it (services/deck_reads.py). Days, "today" and "late"
go by the business's clock. A number that could not be read is never 0: its state says so, and its figures are null."""
from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from services import deck_reads as reads, workspace_settings
from services.agent import kinds
from services.private_account_access import serves

logger = logging.getLogger(__name__)
LATE = 2                             # a mail that waits more days than this
ROWS = 50                            # mails one list shows
BACK = 7                             # the hour a mail that was put off comes back
MAIL_TOOLS = ('send_draft', 'save_draft')
KINDS = {'send_draft': 'mail', 'save_draft': 'mail', 'add_calendar_block': 'calendar', 'create_task': 'task',
         'update_task': 'task', 'save_customer': 'customer', 'remember': 'fact', 'forget': 'fact', 'start_job': 'job',
         'job_limit': 'job', 'job_act': 'job', 'open_link': 'link'}


def zone_of(ws: str) -> ZoneInfo:
    return ZoneInfo(workspace_settings.load(ws).timezone)


def _iso(at: datetime) -> str:
    return at.astimezone(timezone.utc).isoformat(timespec='seconds')


# ------------------------------------------------------------------ the parts, each its own read

def _clock(text) -> time | None:
    """A task's hour as it was typed; one nobody can read is no hour."""
    try:
        return time.fromisoformat(str(text or '').strip().zfill(5))
    except ValueError:
        return None


def _tasks(client, ws: str, zone: ZoneInfo) -> dict:
    at = reads.now().astimezone(zone)
    today = at.date().isoformat()
    rows = (client.table('tasks').select('id,title,due_time,status').eq('user_id', ws).eq('due_date', today).neq('status', 'dismissed')
            .order('due_time').order('id').limit(500).execute().data or [])
    late = (client.table('tasks').select('id,title', count='exact').eq('user_id', ws).lt('due_date', today)
            .not_.in_('status', ['done', 'dismissed'])          # dismissed: off the list, kept only for Undo
            .order('due_date').order('due_time').order('id').limit(1).execute())
    if late.count is None:
        raise ValueError('missing count')
    open_ = [r for r in rows if r['status'] != 'done']
    after = next((r for r in open_ if (hour := _clock(r['due_time'])) and hour >= at.time()), open_[0] if open_ else None)
    return {'hours': {r['id']: _clock(r['due_time']) for r in rows},
            'number': {'count': len(open_), 'late': late.count,
                       'first_late': {k: late.data[0][k] for k in ('id', 'title')} if late.data else None,
                       'next': {k: after[k] for k in ('id', 'title', 'due_time')} if after else None},
            'day': [{'kind': 'task', 'id': r['id'], 'title': r['title'], 'all_day': _clock(r['due_time']) is None, 'done': r['status'] == 'done',
                     'start': _iso(datetime.combine(at.date(), _clock(r['due_time']) or time(0), zone)),
                     'end': None, 'link': None} for r in rows]}


def _waiting(client, ws: str, person: str) -> dict:
    """The list of the work corner and the chat (the registry's one read of it), counted."""
    from services.registry.reads import open_items
    got = open_items(client, ws)
    kinds = []
    if got['rows']:
        tools = {str(r['id']): r['tool'] for r in client.table('kalmex_chat_approvals').select('id,tool:payload->>tool')
                 .eq('user_id', ws).eq('author_id', person).eq('status', 'pending').execute().data or []}
        kinds = [KINDS.get(tools.get(str(r['id'])), 'mail' if r['email'] else 'other') if r['kind'] == 'approval' else r['kind']
                 for r in got['rows']]
    newest = max(got['rows'], key=lambda r: reads.moment(r['since_at']), default=None)
    return {'count': got['count'], 'kinds': list(dict.fromkeys(kinds)),
            'newest': {k: newest[k] for k in ('chat_id', 'request_id')} if newest else None}


def _cost(client, ws: str) -> dict:
    """The Usage window's own figures. The day first: a call counted in between can not make it more than the month."""
    from services.registry.reads import costs_charges
    from services.usage import ledger
    # a period without a settled charge has cost nothing: the window says 0 too
    day, month = (float(costs_charges(client, ws, 'total', period=p).get('value_usd', 0)) for p in ('today', 'this_month'))
    cap = ledger.summary(ws, client=client).get('cap_usd')
    return {'today_usd': day, 'month_usd': month, 'limit_usd': float(cap) if cap is not None else None}


def _later(client, ws: str, person: str) -> set:
    rows = (client.table('kalmex_deck_later').select('connection_id,thread').eq('user_id', ws).eq('person_id', person)
            .gt('until', reads.now().isoformat()).execute().data or [])
    return {(str(r['connection_id']), r['thread']) for r in rows}


def _sent(client, ws: str, person: str) -> dict:
    """Conversations this person answered through Kalmex: {(account, conversation): when}. Gmail is read again only later."""
    rows = (client.table('kalmex_mail_drafts').select('used_at,mail:body->>mail_id,thread:body->>thread_id').eq('user_id', ws)
            .eq('author_id', person).not_.is_('sent', 'null').gte('used_at', (reads.now() - timedelta(days=15)).isoformat())
            .order('used_at').execute().data or [])
    return {(str(r['mail']).partition(':')[0], r['thread']): reads.moment(r['used_at']) for r in rows if r['mail']}


# ------------------------------------------------------------------ what the accounts hold

def _held(accounts: list, kept: dict, service: str, zone: ZoneInfo) -> list[tuple]:
    """[(account, its state, its row)] of every account that has this service."""
    return [(a, reads.state(a, service, row, zone), row) for a in accounts if service in (a.get('services') or ())
            for row in [kept.get((str(a['id']), service))]]


def _more(held: list) -> bool:
    return any(row['more'] for _, state, row in held if state == 'ok')


def _said(held: list, found: int) -> dict:
    """The state of a number made of several accounts. One that is missing is named; with nothing found in the others the
    number is as unknown as the missing one: it would say 0. The same while conversations are left that were not read yet."""
    missing = [{'account': reads.called(a), 'state': s} for a, s, _ in held if s != 'ok']
    states = {m['state'] for m in missing}
    whole = next((s for s in ('reading', 'unknown', 'connect') if s in states), 'connect' if not held else 'ok')
    if len(missing) < len(held) and found:
        whole = 'ok'
    if whole == 'ok' and not found and _more(held):
        whole = 'reading'
    ages = [reads.moment(row['read_at']) for _, s, row in held if s == 'ok']
    return {'state': whole, 'incomplete': missing if whole == 'ok' else [], 'as_of': _iso(min(ages)) if ages else None}


def _entries(held: list, zone: ZoneInfo, tasks: dict) -> list[dict]:
    """Today's entries of every calendar, one that stands in two of them once. `tasks`: today's tasks with their hour. The
    entry Kalmex put in for one of them (the mark in the entry itself says so) is left out while it stands at the task's
    hour: the task stands there, and in its own number. Moved in Google, it is an entry of its own hour."""
    first = reads.day(zone)
    last = reads.day(zone, first + timedelta(hours=36))
    out, seen = [], set()

    def times(e):
        if e['all_day']:
            return tuple(datetime.combine(date.fromisoformat(e[k]), time(0), zone) for k in ('start', 'end'))
        return tuple(reads.moment(e[k]) for k in ('start', 'end'))

    def of_a_task(e):
        if e.get('task') not in tasks:
            return False
        hour = tasks[e['task']]
        return e['all_day'] == (hour is None) and times(e)[0] == datetime.combine(first.date(), hour or time(0), zone)
    good = [e for _, state, row in held if state == 'ok' for e in row['rows']]
    hidden = {e['uid'] for e in good if of_a_task(e)}
    for e in good:
        start, end = times(e)
        if start >= last or max(end, start + timedelta(seconds=1)) <= first or (e['uid'], start) in seen or e['uid'] in hidden:
            continue
        seen.add((e['uid'], start))
        out.append({'kind': 'event', 'id': e['id'], 'title': e['title'], 'start': _iso(start), 'end': _iso(end),
                    'all_day': e['all_day'], 'done': False, 'link': e['link']})
    return out


def _mails(held: list, later: set, sent: dict, email: str | None, zone: ZoneInfo) -> list[dict]:
    """Every conversation that waits for an answer, the longest first: the one list behind the number and the rows."""
    ours = {reads.called(a).lower() for a, _, _ in held} | {str(email or '').lower()} - {''}
    good = [(a, row) for a, state, row in held if state == 'ok']
    seen = {r['answered'] for _, row in good for r in row['rows'] if r.get('answered')}       # answered from another mailbox here
    today, out = reads.now().astimezone(zone).date(), []
    for account, row in good:
        cid = str(account['id'])
        for r in row['rows']:
            if not r['open'] or r['address'] in ours or (cid, r['thread']) in later or (r['asked'] and r['asked'] in seen):
                continue
            at = datetime.fromtimestamp(r['at'], timezone.utc)
            if (cid, r['thread']) in sent and sent[cid, r['thread']] >= at:
                continue
            seen.add(r['asked'])
            days = (today - at.astimezone(zone).date()).days
            out.append({'id': f"{cid}:{r['mail']}", 'thread': f"{cid}:{r['thread']}", 'account': reads.called(account),
                        'from': r['from'], 'subject': r['subject'], 'snippet': r['snippet'], 'received_at': _iso(at),
                        'days': days, 'late': days > LATE})
    return sorted(out, key=lambda m: (m['received_at'], m['id']))


def _drafts(client, ws: str, person: str) -> dict:
    """The replies that were asked for from the deck, the newest of each conversation: {conversation: {mail, state, chat_id,
    request_id}}. writing: the answer is still being written. waiting: its card, or the draft under it, waits for the person.
    None: it ended without one, or the person said no, so the next press asks again."""
    asked = {}
    for r in (client.table('kalmex_requests').select('id,conversation_id,state,mail:routing->mail').eq('user_id', ws)
              .eq('author_id', person).gte('created_at', (reads.now() - timedelta(days=15)).isoformat())
              .not_.is_('routing->mail', 'null').order('created_at', desc=True).limit(100).execute().data or []):
        asked.setdefault(r['mail']['thread'], {'mail': r['mail']['id'], 'chat_id': r['conversation_id'], 'request_id': r['id'],
                                               'state': 'writing' if r['state'] == 'received' else None})
    ended = [a['chat_id'] for a in asked.values() if a['state'] is None]
    if ended:
        cards = (client.table('kalmex_chat_approvals').select('conversation_id,status,expires_at,tool:payload->>tool,'
                 'draft:payload->content->>draft_id').eq('user_id', ws).in_('conversation_id', ended).execute().data or [])
        written = (client.table('kalmex_mail_drafts').select('id,conversation_id').eq('user_id', ws).in_('conversation_id', ended)
                   .is_('sent', 'null').is_('saved', 'null').execute().data or [])
        on_card = {c['draft'] for c in cards}
        waits = {c['conversation_id'] for c in cards if c['tool'] in MAIL_TOOLS and c['status'] == 'pending'
                 and reads.moment(c['expires_at']) > reads.now()} | {d['conversation_id'] for d in written if d['id'] not in on_card}
        for a in asked.values():
            if a['state'] is None and a['chat_id'] in waits:
                a['state'] = 'waiting'
    return asked


# ------------------------------------------------------------------ the two answers

async def _part(key: str, work, *args) -> dict | None:
    try:
        return await asyncio.to_thread(work, *args)
    except Exception as exc:  # noqa: BLE001 - one number that can not be read says so, and the others stand
        logger.warning('the deck could not read %s (%s)', key, type(exc).__name__)
        return None


def _accounts(client, ws: str) -> tuple:
    return reads.accounts(ws), reads.kept(client, ws)


EMPTY = {'mails': ('count', 'late', 'unread', 'more'), 'calendar': ('count', 'next'), 'tasks': ('count', 'late', 'first_late', 'next'),
         'waiting': ('count', 'kinds', 'newest'), 'ai_cost': ('today_usd', 'month_usd', 'limit_usd')}
NOT_READ = {'state': 'unknown', 'incomplete': [], 'as_of': None}


def _number(key: str, values: dict | None, **said) -> dict:
    said = said or {'state': 'unknown' if values is None else 'ok'}
    return {'key': key, **said, **{k: values[k] if values and said['state'] == 'ok' else None for k in EMPTY[key]}}


def _modes(client, ws: str) -> dict:
    from services.registry.reads import settings_permissions
    return settings_permissions(client, ws)['row']['modes']


async def _own(client, ws: str, who, zone: ZoneInfo) -> tuple | None:
    """What an owner's accounts hold: (the mailboxes, what is said of them, their mails that wait), (the calendars). The
    number and the list both come from here, so what one of them can not read the other one can not either. None: reading is
    switched off in What Kalmex may do, so nobody looks at them."""
    later, sent, accounts, modes = await asyncio.gather(
        _part('later', _later, client, ws, who.person_id), _part('the sent mails', _sent, client, ws, who.person_id),
        _part('the accounts', _accounts, client, ws), _part('what Kalmex may do', _modes, client, ws))
    if modes and modes['read'] == kinds.OFF:
        return None
    if accounts is None or modes is None:
        return ([], NOT_READ, []), None
    reads.refresh(client, ws, who.person_id, *accounts, zone)
    boxes, calendars = (_held(*accounts, s, zone) for s in ('mail', 'calendar'))
    if later is None or sent is None:
        return ([], NOT_READ, []), calendars
    mails = _mails(boxes, later, sent, who.email, zone)
    return (boxes, _said(boxes, len(mails)), mails), calendars


async def _today(client, ws: str, who) -> dict:
    owner, zone = serves(who.role), await asyncio.to_thread(zone_of, ws)
    tasks, waiting, cost, *own = await asyncio.gather(
        _part('tasks', _tasks, client, ws, zone), _part('waiting', _waiting, client, ws, who.person_id),
        _part('the cost', _cost, client, ws), *([_own(client, ws, who, zone)] if owner else []))
    numbers, line, at = [], tasks['day'] if tasks else [], reads.now()
    if owner and own[0]:
        (boxes, said, mails), calendars = own[0]
        unread = [row['unread'] for _, state, row in boxes if state == 'ok']
        numbers.append(_number('mails', {
            'count': len(mails), 'late': None if _more(boxes) else sum(m['late'] for m in mails), 'more': _more(boxes),
            'unread': sum(unread) if len(unread) == len(boxes) and None not in unread else None}, **said))
        entries = _entries(calendars or [], zone, tasks['hours'] if tasks else {})
        ahead = sorted((e for e in entries if not e['all_day'] and reads.moment(e['start']) >= at), key=lambda e: e['start'])
        numbers.append(_number('calendar', {'count': len(entries), 'next': {k: ahead[0][k] for k in ('title', 'start')} if ahead else None},
                               **(NOT_READ if calendars is None else _said(calendars, len(entries)))))
        line = line + entries
    numbers += [_number('tasks', tasks and tasks['number']), _number('waiting', waiting), _number('ai_cost', cost)]
    return {'as_of': _iso(at), 'timezone': str(zone), 'numbers': numbers,
            'day': sorted(line, key=lambda x: (not x['all_day'], x['start'], x['title']))}


async def _listed(client, ws: str, who) -> dict:
    none = {'state': 'not_yours', 'rows': [], 'more': False, 'incomplete': [], 'as_of': None}
    if not serves(who.role):
        return none
    zone = await asyncio.to_thread(zone_of, ws)
    asked, own = await asyncio.gather(_part('the drafts', _drafts, client, ws, who.person_id), _own(client, ws, who, zone))
    if own is None:
        return none
    (boxes, said, rows), _ = own
    shown = rows[:ROWS] if said['state'] == 'ok' else []

    def draft(r):
        a = (asked or {}).get(r['thread'])
        return {k: a[k] for k in ('state', 'chat_id', 'request_id')} if a and a['state'] and a['mail'] == r['id'] else None
    return {**said, 'rows': [{k: v for k, v in r.items() if k != 'thread'} | {'draft': draft(r)} for r in shown],
            'more': len(rows) > ROWS or _more(boxes)}


# ------------------------------------------------------------------ several decks of one person at once

_RUNS: dict = {}                     # who asks what -> the answer that is being made
_NEXT: dict = {}                     # the one after it, for everybody who asked meanwhile


async def _together(key: tuple, make):
    """One answer for all who ask the same at the same time, within one sign-in. Who comes while an answer is being made gets
    the next one, not that one: it may have read a task just before it was ticked off. So nobody is shown an old answer, and
    however many decks are open there is one answer being made and at most one behind it."""
    running = _RUNS.get(key)
    if running is None:
        task = _RUNS[key] = asyncio.create_task(make())
        task.add_done_callback(lambda t: _RUNS.pop(key) if _RUNS.get(key) is t else None)
    elif (task := _NEXT.get(key)) is None:
        async def after():
            await asyncio.wait([running])
            _RUNS[key] = _NEXT.pop(key)
            return await make()
        task = _NEXT[key] = asyncio.create_task(after())
        task.add_done_callback(lambda t: _RUNS.pop(key) if _RUNS.get(key) is t else None)
    return await asyncio.shield(task)                    # one who leaves does not take it from the others


async def today(client, ws: str, who) -> dict:
    return await _together(('today', ws, who.person_id, who.role, who.session_id, who.aal), lambda: _today(client, ws, who))


async def mails(client, ws: str, who) -> dict:
    return await _together(('mails', ws, who.person_id, who.role, who.session_id, who.aal), lambda: _listed(client, ws, who))


# ------------------------------------------------------------------ the two presses on a mail

def one(client, ws: str, mail: str) -> dict | None:
    """The kept row of this mail: {account, thread, subject}. Only an owner's own token reads it."""
    account, _, mid = mail.partition(':')
    rows = client.table(reads.TABLE).select('rows').eq('user_id', ws).eq('connection_id', account).eq('service', 'mail').execute().data
    found = next((r for r in (rows[0]['rows'] if rows else ()) if r.get('mail') == mid), None)
    return {'account': account, 'mail': mid, 'thread': found['thread'], 'subject': found['subject']} if found else None


def later(client, ws: str, person: str, mail: dict) -> datetime:
    """The conversation is out of the list and the number until the next morning."""
    zone = zone_of(ws)
    until = datetime.combine(reads.now().astimezone(zone).date() + timedelta(days=1), time(BACK), zone)
    client.table('kalmex_deck_later').delete().eq('user_id', ws).eq('person_id', person).lt('until', reads.now().isoformat()).execute()
    client.table('kalmex_deck_later').upsert({
        'user_id': ws, 'person_id': person, 'connection_id': mail['account'], 'thread': mail['thread'], 'mail': mail['mail'],
        'until': until.isoformat()}, on_conflict='person_id,connection_id,thread').execute()
    return until


def now_again(client, ws: str, person: str, mail: str) -> None:
    account, _, mid = mail.partition(':')
    client.table('kalmex_deck_later').delete().eq('user_id', ws).eq('person_id', person).eq('connection_id', account).eq('mail', mid).execute()


def _id(*parts) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, 'kalmex:deck:' + ':'.join(parts)))


def place(client, ws: str, person: str, mail: dict) -> tuple[str, str]:
    """(chat, request) of the reply to this mail. Every id is made from what is there already, so two presses at once make the
    same one: the reply that waits or is being written, else the next one in the chat this conversation has."""
    thread, mid = (f"{mail['account']}:{mail[k]}" for k in ('thread', 'mail'))
    last = _drafts(client, ws, person).get(thread)
    if last and last['mail'] == mid and last['state']:
        return last['chat_id'], last['request_id']
    chat = last['chat_id'] if last else _new_chat(client, ws, person, thread, mail['subject'])
    return chat, _id('reply', chat, mid, last['request_id'] if last else '')


def _new_chat(client, ws: str, person: str, thread: str, subject: str) -> str:
    from postgrest.exceptions import APIError

    from services.brain.record import create_chat
    from services.chat_memory import rename_chat
    from services.mind import words
    for n in range(20):                                     # the one before went to the trash or was deleted for good
        chat = _id('chat', person, thread, str(n))
        try:
            create_chat(client, ws, chat)
        except APIError as exc:
            if exc.code not in ('23505', '42501'):              # it is there, or it lies in the trash
                raise
            if not client.table('kalmex_chat_directory').select('id').eq('user_id', ws).eq('id', chat).limit(1).execute().data:
                continue
            return chat
        try:
            rename_chat(ws, chat, words('deck.title', subject=subject), client)
        except Exception as exc:  # noqa: BLE001 - only its name in the list of chats
            logger.warning('the chat of a mail got no name (%s)', type(exc).__name__)
        return chat
    raise RuntimeError('no chat for this mail')
