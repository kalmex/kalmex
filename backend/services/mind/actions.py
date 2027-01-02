"""The door: everything the loop changes, sends or deletes. One row, one card, carried out once.

    ask(ctx, tool, content, choices=None) -> {'action_id', 'state', ...}    from a tool of the loop
    decide(client, ws, person, action_id, approve, always)                  the person's yes or no
    change(client, ws, action_id, key, value)                               a field with choices, before the yes
    undo(client, ws, action_id)                                             the person's press in the Action log
    resume(client, ws, chat, person)                                        a yes whose server stopped half way

The row is a chat approval (services/chat_approvals.py) of kind `mind.act`: the database lets exactly one call turn it
from waiting to approved and hands that call the one claim to run it. Its payload is exactly what will happen (tool,
content), the fields the person may still change (choices) and who or which page a detail came from (outside). The
action's key is made from the row's id, so a provider that is asked again does it once. Nothing the AI says matters here:
an action runs on the author's decision, or on the author's standing "always allow" for tasks, calendar and saved
facts when nothing from outside is in front of the AI.
"""
from __future__ import annotations

import asyncio
import contextvars
import json
import logging
import uuid
from datetime import date, datetime, timedelta, timezone
from functools import partial
from types import SimpleNamespace
from urllib.parse import quote, urlsplit

from services import chat_approvals, locale_format as lf
from services.agent import autonomy, connectors, custom_tools, kinds, receipts
from services.agent.gate import content_hash
from services.mail_people import getaddresses
from services.mind import WORDS, door, facts, sources, task_fields, words
from services.mind.research import PUBLIC
from services.stated_facts import keep
from services.stated_facts.store import fact_text

logger = logging.getLogger(__name__)
KIND = 'mind.act'
EXPIRES = 3 * 24 * 3600
STANDING = ('create_task', 'update_task', 'add_calendar_block', 'remember')     # what "always allow" covers
# the kind of action each tool is in What Kalmex may do (off, ask first, automatic); None: always asked
MODE = {'send_draft': 'send', 'save_draft': 'send', 'add_calendar_block': 'record', 'create_task': 'record',
        'update_task': 'record', 'save_customer': 'record', 'forget': 'delete'}
CARD_NOTE = 'The card with a yes and a no stands beside the chat, on a phone in a sheet, not under your answer. It itself shows what becomes of it.'
AWAY = ('send_draft', 'save_draft', 'add_calendar_block')       # carried out at Google, not in Kalmex's own database
TWICE = ('send_draft', 'add_calendar_block')         # carried out a second time it stands there twice
ASKED = ('remember', 'start_job', 'job_limit', 'job_act', 'open_link')     # no switch of their own there: asked on a card, and never off
COLUMNS = ('id,conversation_id,turn_id,author_id,kind,title,payload,status,expires_at,created_at,decided_at,finished_at,'
           'result,error')
INSTEAD = contextvars.ContextVar('mind_instead', default='')      # the waiting card this very tool call corrects
PLACE = contextvars.ContextVar('mind_place', default=None)        # which call of the answer this is: the place of its card, whenever it is written
TOO_LATE = 3600             # a yes older than this is not carried out after a restart


class Refused(Exception):
    def __init__(self, status: int, code: str):
        super().__init__(code)
        self.status, self.code = status, code


# ------------------------------------------------------------------ the card

def _this_year(zone: str) -> int:
    return datetime.now(lf.zone(SimpleNamespace(timezone=zone, language='en'))).year


def _when(value, zone: str) -> str:
    settings = SimpleNamespace(timezone=zone, language='en')
    text = str(value or '').strip().replace(' ', 'T', 1)
    try:
        if len(text) <= 10:
            day = date.fromisoformat(text)
            return lf.fmt_date(day, settings, style='weekday') + (f' {day.year}' if day.year != _this_year(zone) else '')
        at = datetime.fromisoformat(text.replace('Z', '+00:00'))
        at = lf.to_local(at, settings) if at.tzinfo else at.replace(tzinfo=lf.zone(settings))
        return f'{_when(at.date().isoformat(), zone)}, {at:%H:%M}'
    except (ValueError, OverflowError):
        return str(value or '')


def _kalmex(tool: str) -> bool:
    """One of Kalmex's own, not a tool a developer added."""
    return tool in MODE or tool in ASKED


def _fields(content: dict, choices: dict, shown: dict, zone: str, tool: str = 'start_job', free=()) -> list[dict]:
    """Every part of the action the person decides about, as text; ids stay out unless `shown` gives their words. A list of
    sentences also comes as `items`; `long`: a text the screen may fold. A part of Kalmex's own that has no words here
    never reaches a card (tests/test_mind_words.py). A developer's own tool shows all of its arguments, each as it is."""
    if not _kalmex(tool):
        return [{'key': k, 'label': plain_name(k), 'value': plain_text(v), 'choices': None} for k, v in content.items()]
    out = []

    def add(key, value):
        if key == 'files':
            value = [f['name'] for f in value]
        if value not in (None, '', [], {}):
            out.append({'key': key, 'label': words(f'field.{key}') if key in _LABELS else plain_name(key), 'value': plain_text(value),
                        'choices': choices.get(key), **({'items': [plain_text(v) for v in value]} if key in _LISTS and isinstance(value, list) else {}),
                        **({'long': True} if key in _LONG else {}), **({'free': True} if key in free else {})})
    both = {**content, **shown}                          # the database keeps no order of keys
    if tool == 'remember' and 'about' in content and 'value' in content:
        both['fact'] = fact_text(content['about'], both.pop('value'))
    for key in sorted(both, key=lambda k: _ORDER.index(k) if k in _ORDER else len(_ORDER)):
        value = both[key]
        if key == 'start':
            end = _when(content.get('end'), zone)
            start = _when(value, zone)
            same = str(content.get('end') or '')[:10] == str(value)[:10] and len(str(value)) > 10
            if last := _last_day(value, content.get('end')):
                add('when', start if last == str(value).strip() else f'{start} - {_when(last, zone)}')
            else:
                add('when', f'{start} - {str(content.get("end"))[11:16]}' if same else f'{start} - {end}')
        elif key == 'kind':
            add(key, words(f'kind.{value}'))
        elif key == 'due':
            add(key, _when(value, zone))
        elif key == 'limit_usd':
            add('cost', words('cost.more', spent=money_text(content['so_far_usd']), limit=money_text(value)) if tool == 'job_limit' else words('cost.job', about=money_text(content.get('estimate_usd') or value), limit=money_text(value)))
        elif key == 'mailbox' and key in shown:              # only where a host set mail.ACCOUNTS
            from services.mind import mail
            add('through', mail.ACCOUNTS.line(value, content.get('from')) if mail.ACCOUNTS else '')
        elif key not in _HIDDEN or key in shown:
            add(key, value)
    return out


def _last_day(start, end) -> str | None:
    """The last day of a block of whole days: its end is the day after, as calendars write it. None: it has hours."""
    try:
        if len(str(start).strip()) == len(str(end).strip()) == 10:
            return (date.fromisoformat(str(end).strip()) - timedelta(days=1)).isoformat()
    except ValueError:
        pass
    return None


_HIDDEN = ('draft_id', 'revision', 'version', 'mail_id', 'thread_id', 'mailbox', 'end', 'id', 'ids', 'reply_to', 'replaces', 'quote', 'turn', 'about', 'done',
           'estimate_usd', 'so_far_usd', 'job', 'do', 'instead_of')
_ORDER = ('earlier', 'from', 'mailbox', 'to', 'new_to', 'cc', 'subject', 'text', 'files', 'task', 'title', 'instructions', 'name', 'company', 'phone', 'email', 'address', 'who', 'start', 'calendar',
          'due', 'status', 'note', 'notes', 'fact', 'instead', 'kind', 'facts', 'steps', 'limit_usd', 'goal', 'known')
_LISTS, _LONG = ('steps',), ('goal', 'known', 'instructions')
_LABELS = ('earlier', 'instructions', 'who', 'from', 'through', 'to', 'new_to', 'cc', 'subject', 'text', 'files', 'title', 'when', 'due', 'note', 'name', 'company', 'phone', 'email',
           'address', 'notes', 'task', 'status', 'fact', 'facts', 'goal', 'steps', 'instead', 'cost', 'kind', 'known', 'calendar')


def plain_name(key: str) -> str:
    """The name of a part a developer's own tool declared."""
    return key.replace('_', ' ').strip().capitalize()


def plain_text(value) -> str:
    """A value as a person reads it: no brackets, no quotes, no True."""
    if isinstance(value, bool):
        return words('yes' if value else 'no')
    if isinstance(value, dict):
        return ', '.join(f'{plain_name(str(k))}: {plain_text(v)}' for k, v in value.items() if v not in (None, '', [], {}))
    if isinstance(value, (list, tuple)):
        return ', '.join(plain_text(v) for v in value)
    return str(value)


def money_text(usd) -> str:
    usd = float(usd)
    return words('money.under') if 0 < usd < 0.01 else f'${usd:,.2f}'


def state_of(row: dict) -> str:
    code = chat_approvals.error_code(row.get('error'))
    state = chat_approvals.card_state(row.get('status'), row.get('expires_at'), row.get('decided_at'))
    if state == 'failed' and code not in ('not_confirmed', 'action_timeout') and (
            chat_approvals.card_state('pending', row.get('expires_at'), None) == 'expired'):
        return 'expired'
    return {'pending': 'waiting', 'approved': 'running', 'unknown': 'unsure'}.get(state) or (
        'unsure' if state == 'failed' and code in ('not_confirmed', 'action_timeout') else state)


def _did(tool: str, content: dict, shown: dict, fields: list, receipt: dict, time: str) -> str:
    """What happened, in one line: what, where and when. The rest stands in the card's details."""
    if not _kalmex(tool):
        return words('done.other', time=time)
    said = {f['key']: f['value'] for f in fields}
    key, n = f'done.{tool}', receipt.get('forgotten')
    if receipt.get('saved') == 'already_there':
        key += '.there'
    elif tool == 'save_customer' and content.get('id'):
        key += '.changed'
    elif tool == 'update_task' and content.get('done'):
        key += '.' + content['done']
    elif tool == 'create_task' and said.get('due'):
        key += '.due'
    elif tool == 'remember' and receipt.get('in_force') is False:
        key += '.waits'
    elif tool == 'forget' and n == 1:
        key += '.one'
    elif receipt.get('limit_reached'):
        key += '.limit'
    changed = ', '.join(f"{f['label']}: {f['value']}" for f in fields if f['key'] not in ('task', 'instead', 'status')
                        and (f['key'] != 'name' or str(shown.get('instead') or '').startswith(words('field.name') + ': ')))
    line = words(key, time=time, who=content.get('from') or '', to=content.get('to') or '', due=said.get('due') or '',
                 when=said.get('when') or '', calendar=receipt.get('calendar') or 'yours', n=n, changed=changed[:300])
    went = f"task.entry.{receipt.get('entry')}"
    return f'{line} {words(went)}' if receipt.get('entry') else line


def _place(tool: str, receipt: dict) -> str | None:
    """The address of the very thing an action left behind: the mail or the draft in Gmail, the entry in the calendar."""
    if tool == 'add_calendar_block':
        link, box = str(receipt.get('link') or ''), receipt.get('calendar') or ''
        at = urlsplit(link)
        if at.scheme != 'https' or at.hostname not in ('www.google.com', 'calendar.google.com'):
            return None
        return link + (('&' if '?' in link else '?') + 'authuser=' + quote(box) if '@' in box else '')
    if tool in ('send_draft', 'save_draft'):
        from services.mind import mail
        return mail.url(receipt, draft=tool == 'save_draft')
    return None


def view(row: dict) -> dict:
    """The whole card, as the stream and the two addresses give it."""
    payload = row.get('payload') or {}
    tool, content, zone = payload.get('tool') or '', payload.get('content') or {}, payload.get('zone') or 'UTC'
    state, replaced = state_of(row), (row.get('result') or {}).get('replaced_by')
    fields = _fields(content, payload.get('choices') or {}, payload.get('shown') or {}, zone, tool, payload.get('free') or ())
    result = None
    if state == 'done':
        got = row.get('result') or {}
        at = lf.to_local(lf.stored_instant(row.get('finished_at'), SimpleNamespace(timezone=zone, language='en')),
                         SimpleNamespace(timezone=zone, language='en'))
        receipt = got.get('receipt') or {}
        text = _did(tool, content, payload.get('shown') or {}, fields, receipt, f'{at:%H:%M}' if at else '')
        if back := lf.to_local(lf.stored_instant(got.get('undone_at'), SimpleNamespace(timezone=zone, language='en')),
                               SimpleNamespace(timezone=zone, language='en')):
            text = words('undone', time=f'{back:%H:%M}')
        result = {'text': text, 'link': _place(tool, receipt) if not back else None}
        if tool in ('create_task', 'update_task') and not back and content.get('done') != 'dismissed' and receipt.get('task_id'):
            result['task_id'] = str(receipt['task_id'])
    elif state in ('unsure', 'expired', 'rejected'):
        message = ('retry_expired' if state == 'expired' and row.get('status') == 'failed' else 'replaced.said' if replaced == 'said' else 'replaced' if replaced else state)
        result = {'text': words(message), 'link': None}
        state = 'rejected' if state == 'expired' else state
    elif state == 'failed':
        result = {'text': str(row.get('error') or ''), 'link': None}
    title, outside = row.get('title') or '', payload.get('outside') or []
    return {'action_id': str(row['id']), 'tool': tool, 'title': title, 'fields': fields,
            'seen': content_hash(tool, {'title': title, 'fields': fields, 'outside': outside}),      # a yes names the card it saw
            'outside': outside, 'from_here': [x for x in outside if x in (sources.label('source.answer'), sources.label('source.draft'))],
            'always': tool in STANDING and not payload.get('outside')
            and not payload.get('read_outside') and not payload.get('job_id'), 'state': state, 'result': result,
            'undo': undoable(row), 'undone': bool((row.get('result') or {}).get('undone_at')),
            'by_itself': bool(payload.get('by_itself')), **({'replaced': True} if replaced else {}),
            **({'place': payload['place']} if 'place' in payload else {}),
            **({'draft': str(content['draft_id'])} if tool in ('send_draft', 'save_draft') and content.get('draft_id') else {})}


def brief(row: dict) -> dict:
    """The same action for the AI: what became of it, short. Why one failed can be in the words of the other side."""
    card = view(row)
    out = (dict if card['state'] == 'failed' else sources.Own)(action_id=card['action_id'], state=card['state'])
    if card['result']:
        out['result'] = card['result']['text']
    if card['state'] == 'waiting':
        out['note'] = CARD_NOTE
    return out


def in_order(rows: list[dict]) -> list[dict]:
    """The cards of each message in the order they stand beside the chat, the messages in the order they come here. A card without
    a place, of a job or an earlier version, comes after those with one, by the time it was written."""
    turns = {t: n for n, t in enumerate(dict.fromkeys(str(r.get('turn_id')) for r in rows))}

    def at(row):
        place = (row.get('payload') or {}).get('place')
        return turns[str(row.get('turn_id'))], place is None, place or 0, str(row.get('created_at'))
    return sorted(rows, key=at)


def rows_of(client, workspace_id: str, conversation_id: str) -> list[dict]:
    return (client.table('kalmex_chat_approvals').select(COLUMNS).eq('user_id', str(workspace_id))
            .eq('conversation_id', str(conversation_id)).eq('kind', KIND).order('created_at', desc=True).limit(200)
            .execute().data or [])


def one(client, workspace_id: str, action_id: str) -> dict | None:
    rows = (client.table('kalmex_chat_approvals').select(COLUMNS).eq('user_id', str(workspace_id)).eq('kind', KIND)
            .eq('id', str(action_id)).limit(1).execute().data or [])
    return rows[0] if rows else None


def card_of(client, workspace_id: str, row: dict) -> dict:
    """The whole card; one that started a job also says how the job stands now (blocking)."""
    card = view(row)
    if card['tool'] == 'start_job' and card['state'] == 'done':
        from services.mind import jobs
        if job := jobs.on_card(client, workspace_id, card['action_id']):
            card['job'] = job
    return card


def say(client, workspace_id: str, row: dict, type_: str = 'action.changed', again: bool = False) -> None:
    """The card as it stands now, on the chat's stream; said once for each state it had. `again`: also when it stood like
    this before, as after a value was changed there and back."""
    card = card_of(client, workspace_id, row)
    if card['state'] == 'running':                      # its end is said in a moment
        return
    event = uuid.uuid4() if again else uuid.uuid5(uuid.NAMESPACE_URL, f"{type_}:{row.get('decided_at')}:{json.dumps(card, sort_keys=True, default=str)}")
    client.rpc('kalmex_mind_action_event', {'p_user': str(workspace_id), 'p_action': card['action_id'], 'p_type': type_,
                                            'p_data': card, 'p_event_id': str(event)}).execute()
    from services.brain import stream
    stream.wake(str(row['conversation_id']))


async def _say(client, workspace_id, row, type_='action.changed', again=False) -> None:
    try:
        await asyncio.to_thread(say, client, workspace_id, row, type_, again)
    except Exception as exc:  # noqa: BLE001 - the row stands; the next read of the chat shows it
        logger.warning('action %s: its card was not said (%s)', row.get('id'), type(exc).__name__)


# ------------------------------------------------------------------ asking

async def ask(ctx, tool: str, content: dict, choices: dict | None = None, *, shown: dict | None = None,
              title: str | None = None, free: tuple = (), card: bool = False) -> dict:
    """Put an action before the person. The same action asked twice while the first still waits is the same card. Until the
    yes the person may change a part of it on the card: to one of its `choices`, or to words of their own (`free`: the parts
    Kalmex had to choose itself). `card`: asked also where "always allow" would do it at once. A card that corrects a waiting one (INSTEAD) takes its place."""
    if tool not in ('save_draft', 'send_draft'):              # a mail is compared with its draft to the letter
        content = {k: v for k, v in content.items() if v not in (None, '', [], {})}
    name = content_hash(tool, content)
    if name in ctx.asked:
        return await ctx.asked[name]
    ctx.asked[name] = asyncio.get_running_loop().create_future()
    try:
        got = await _ask(ctx, tool, content, choices or {}, shown or {}, title, free, card)
    except BaseException as exc:
        ctx.asked.pop(name).set_result({'error': type(exc).__name__})
        raise
    ctx.asked[name].set_result(got)
    return got


async def by_words(ctx, do):
    """What needs no card: a fact the person said in their own words, a job stopped, or moved while nothing from outside is in the
    chat. Whoever calls this knows first that it is so. `do` is given the client that writes."""
    return await do(door.writing(ctx.client))


def off() -> dict:
    """What the AI is told of a kind of action that is switched off."""
    return sources.Own({'error': words('off'), 'try': 'An owner or admin can switch it on in What Kalmex may do.'})


def _mode(tool, stored):
    if tool in ASKED:
        return kinds.effective_modes(stored)['record']
    return kinds.effective_modes(stored).get(MODE.get(tool, 'post'))


async def closed_by_word(ctx, client) -> dict:
    """The waiting card this very call corrects, closed: what it is about needs no card of its own."""
    before = ctx.actions.get(INSTEAD.get())
    return await _close(ctx, client, before) if before else {}


async def draft_changed(ctx, draft_id: str, but: str = '') -> None:
    """A mail was written anew: a card that still waits with its old words is closed,
    so nobody says yes to those (the old
    draft is closed and the new one opened). `but`: the tool that is about to ask with the new ones, which takes the place of its own card."""
    for row in list(getattr(ctx, 'actions', {}).values()):
        payload = row.get('payload') or {}
        if state_of(row) == 'waiting' and payload.get('tool') != but and (payload.get('content') or {}).get('draft_id') == draft_id:
            await by_words(ctx, lambda client, row=row: _close(ctx, client, row))          # nothing is done by it: an old question is taken back


async def _close(ctx, client, before) -> dict:
    closed = await asyncio.to_thread(lambda: client.rpc('kalmex_mind_card_closed', {
        'p_user': ctx.workspace_id, 'p_action': str(before['id'])}).execute().data)
    before = ctx.actions[str(before['id'])] = await asyncio.to_thread(one, client, ctx.workspace_id, before['id'])
    await _say(client, ctx.workspace_id, before)
    return {'earlier_card': 'replaced' if closed else state_of(before)}


async def put_away(ctx, action_id: str) -> dict:
    """The waiting card the person does not want after all, closed as their No on it would. Any other says how it stands."""
    row = ctx.actions.get(str(action_id))
    if row is None:
        return sources.Own(error='No card of this chat has this id.')
    if state_of(row) == 'waiting':
        await by_words(ctx, lambda client: decide(client, ctx.workspace_id, str(row['id']), False, seen=''))
        row = ctx.actions[str(row['id'])] = await asyncio.to_thread(one, ctx.client, ctx.workspace_id, row['id'])
    return brief(row)


def _before(ctx, tool: str, content: dict) -> dict | None:
    """The card this one is asked instead of: the one the AI named, or the waiting card of the same mail draft."""
    if named := INSTEAD.get():
        return ctx.actions.get(named)
    if content.get('draft_id'):
        return next((r for r in ctx.actions.values() if state_of(r) == 'waiting' and r['payload'].get('tool') == tool
                     and r['payload']['content'].get('draft_id') == content['draft_id']), None)
    return None


def unsure(ctx, action_id) -> bool:
    """Whether nobody knows what became of this action of the chat."""
    return bool(row := ctx.actions.get(str(action_id))) and state_of(row) == 'unsure'


def _elsewhere(ctx, tool: str) -> dict[str, dict]:
    """The person's own actions of this kind in their other chats, tried in the days in which Google can still be asked for them."""
    since = datetime.now(timezone.utc) - timedelta(days=2)
    rows = (ctx.client.table('kalmex_chat_approvals').select(COLUMNS).eq('user_id', str(ctx.workspace_id)).eq('author_id', str(ctx.person_id))
            .eq('kind', KIND).eq('payload->>tool', tool).in_('status', ['approved', 'failed']).neq('conversation_id', str(ctx.conversation_id))
            .gte('decided_at', since.isoformat()).order('decided_at', desc=True).limit(50).execute().data or [])
    return {str(r['id']): r for r in rows}


def _meets(tool: str, content: dict) -> set:
    """Whom a mail goes to; the start of an entry and its name. Two that share one of them can be the same one in other words."""
    if tool == 'send_draft':
        return {address.lower() for _, address in getaddresses([content[k] for k in ('to', 'cc') if content.get(k)]) if address}
    return {('start', str(content.get('start')).replace('T', ' ')[:16]), ('title', str(content.get('title') or '').strip().casefold())}


async def _tried(ctx, tool: str, content: dict) -> dict | str | None:
    """This one, or one to the same people or of the same hour or name, had a yes before, in any chat of the person, and nobody confirmed its end:
    it is looked for before another one is asked for, by the key of its action. What the AI is told when this very one is there; the line for the card when one in other
    words is there, or when nobody can say; None when it surely is not, or nothing was tried."""
    def same(what):                                         # a mail sent once more is a draft of its own, and can go out through another mailbox
        return {k: v for k, v in what.items() if k not in ('draft_id', 'revision', 'from')}
    lines = []
    for aid, row in {**ctx.actions, **await asyncio.to_thread(_elsewhere, ctx, tool)}.items():
        if row['payload'].get('tool') != tool or state_of(row) != 'unsure':
            continue
        first = row['payload'].get('content') or {}
        if not (this := same(first) == same(content)) and not _meets(tool, first) & _meets(tool, content):
            continue
        since = (datetime.now(timezone.utc) - datetime.fromisoformat(str(row.get('finished_at') or row['created_at']))).total_seconds()
        found, nothing = await _already(ctx.client, ctx.workspace_id, ctx.person_id, row, False, since)
        if found and this:
            return sources.Own(**({'action_id': aid} if aid in ctx.actions else {}), state='done', result=words(f'tried.{tool}'))
        if found:
            lines.append(words(f'beside.{tool}', what=first.get('subject') or first.get('title'),
                               when=next((f['value'] for f in view(row)['fields'] if f['key'] == 'when'), '')))
        elif not nothing:
            lines.append(words(f'again.{tool}'))
    return ' '.join(dict.fromkeys(lines)) or None


async def _ask(ctx, tool, content, choices, shown, title, free, card) -> dict:
    client = door.writing(ctx.client)
    for row in ctx.actions.values():
        payload = row.get('payload') or {}
        if payload.get('tool') == tool and payload.get('content') == content and (
                state_of(row) == 'waiting' or (getattr(ctx, 'job_id', None) and payload.get('job_id') == ctx.job_id)):
            return brief(row)
    mode = _mode(tool, (await asyncio.to_thread(autonomy.settings, client, ctx.workspace_id))['modes'])
    if mode == kinds.OFF and tool not in ASKED:
        return off()
    if tool in TWICE and (tried := await _tried(ctx, tool, content)):
        if isinstance(tried, dict):
            return tried
        shown, card = {**shown, 'earlier': tried}, True     # never by itself: the person decides, and reads why
    outside = sources.came_from(ctx, content)
    own = sources.persons_own(ctx, content, shown)
    before = _before(ctx, tool, content)
    if before and before['payload'].get('tool') == tool:      # what was corrected is another part: this one keeps its choices
        choices = {**{k: listed for k, listed in (before['payload'].get('choices') or {}).items() if content.get(k) in listed}, **choices}
    payload = {'tool': tool, 'content': content, 'choices': choices, 'shown': shown, **({'free': list(free)} if free else {}),
               **({'replaces': str(before['id'])} if before else {}), 'outside': outside,
               'read_outside': not own, 'zone': ctx.timezone, 'request_id': ctx.request_id,
               **({'job_id': ctx.job_id} if getattr(ctx, 'job_id', None) else {}),
               **({'title': title} if title else {}), **({'place': place} if (place := PLACE.get()) is not None else {})}
    direct_job = (tool == 'start_job' and ctx.person_request and ctx.question.strip() and not ctx.job_started
                  and not ctx.read_now and not set(outside) - {sources.label('source.answer')} and not before
                  and 0 < content.get('limit_usd', 0) <= 1
                  and (content.get('steps') != [PUBLIC] and not (ctx.outside or ctx.aside) or content['goal'] == ctx.question and not content.get('known')
                       and content.get('steps') in (None, [], [PUBLIC])
                       and sources.asks_for(ctx.question, content['title'])))
    at_once = (direct_job or tool in STANDING and mode == kinds.AUTO and own) and not card and not getattr(ctx, 'job_id', None)
    if at_once:
        payload['by_itself'] = True
        if direct_job:
            ctx.job_started = True
    made = await chat_approvals.propose(
        client, ctx.workspace_id, ctx.conversation_id, kind=KIND, title=title or words(f'act.{tool}'),
        summary='', payload=payload, turn_id=ctx.request_id, expires_in=EXPIRES)
    row = await asyncio.to_thread(one, client, ctx.workspace_id, made['id'])
    ctx.actions[str(row['id'])] = row
    if not (at_once and direct_job):
        await _say(client, ctx.workspace_id, row, 'action.opened')
    if before:
        before = ctx.actions[str(before['id'])] = await asyncio.to_thread(one, client, ctx.workspace_id, before['id'])
        await _say(client, ctx.workspace_id, before)
    if at_once:
        # a Stop ends the answer, not a thing that is being done: it is carried out to its end, and its card says so
        await asyncio.shield(_kept(decide(client, ctx.workspace_id, str(row['id']), True, seen=view(row)['seen'])))
        row = ctx.actions[str(row['id'])] = await asyncio.to_thread(one, client, ctx.workspace_id, row['id'])
    return sources.also(brief(row), {'earlier_card': 'replaced' if view(before).get('replaced') else state_of(before)} if before else {})


# ------------------------------------------------------------------ the two addresses

async def decide(client, workspace_id: str, action_id: str, approve: bool, *, seen: str, always: bool = False) -> dict:
    """The author's yes or no, once; a yes is carried out here. A second press gets the card as it stands; a yes on a
    failed action tries it again. `seen`: the mark of the card the yes was given on; when the card says something else by
    now, nothing is done and the screen gets it as it stands."""
    row = await asyncio.to_thread(one, client, workspace_id, action_id)
    if row is None:
        raise Refused(404, 'not_found')
    if approve and seen != view(row)['seen']:
        await _say(client, workspace_id, row, again=True)
        raise Refused(409, 'card_changed')
    if always and approve:
        from services.auth import principal
        who = principal()
        if who is None or who.role not in ('owner', 'admin'):
            raise Refused(403, 'needs_role')
        if not view(row)['always']:
            raise Refused(422, 'not_allowed')
    try:
        if not approve or row['status'] != 'failed':
            await chat_approvals.decide(client, workspace_id, str(row['conversation_id']), str(action_id), approve=approve,
                                        still=lambda now: view(now)['seen'] == seen, changed=words('card_changed'))
        else:
            await _again(client, workspace_id, row)
    except chat_approvals.ApprovalError as exc:
        if exc.code not in ('already_decided', 'expired'):
            raise Refused(exc.status, exc.code) from None
        if exc.code == 'expired':
            await _say(client, workspace_id, await asyncio.to_thread(one, client, workspace_id, action_id))
            raise Refused(409, 'expired') from None
    row = await asyncio.to_thread(one, client, workspace_id, action_id)
    kept = {}
    if always and approve and row['status'] in ('approved', 'done'):
        kept = {'always_saved': await asyncio.to_thread(autonomy.set_always, client, workspace_id, 'record')}
    await _say(client, workspace_id, row)
    return {**await asyncio.to_thread(card_of, client, workspace_id, row), **kept}


async def _again(client, workspace_id: str, row: dict) -> bool:
    """A failed action tried once more on the author's press, with the content that stands on its card. One that may have
    happened ('unsure') is never tried again."""
    from services.auth import principal
    if state_of(row) != 'failed':
        return False
    taken = await asyncio.to_thread(lambda: client.rpc('kalmex_mind_action_again', {
        'p_user': str(workspace_id), 'p_action': str(row['id']), 'p_error': row['error']}).execute().data)
    if not taken:                                           # another press took it
        return False
    who = principal()
    await chat_approvals.execute(client, str(workspace_id), taken, taken['claim'], who.person_id if who else None)
    return True


async def change(client, workspace_id: str, action_id: str, key: str, value: str) -> dict:
    """Another of the listed values for one field; the database holds the rule (author, still waiting, listed)."""
    from postgrest.exceptions import APIError
    try:
        await asyncio.to_thread(lambda: client.rpc('kalmex_mind_action_change', {
            'p_user': str(workspace_id), 'p_action': str(action_id), 'p_key': key, 'p_value': value}).execute())
    except APIError as exc:
        status, code = {'decided': (409, 'decided'), 'not_a_choice': (422, 'not_a_choice')}.get(
            str(exc.hint or ''), (404, 'not_found') if exc.code == '42501' else (503, 'try_again'))
        raise Refused(status, code) from None
    row = await asyncio.to_thread(one, client, workspace_id, action_id)
    await _say(client, workspace_id, row, again=True)
    return view(row)


# ------------------------------------------------------------------ carrying out

async def context_of(client, workspace_id, person_id, conversation_id, request_id=None):
    """The business and its clock for an action that runs outside the loop's own turn."""
    from services import business_context
    from services.agent import tool_context
    known = await asyncio.to_thread(business_context.read, client, str(workspace_id))
    return tool_context.build(str(workspace_id), person_id, str(conversation_id), client=client, turn_id=request_id,
                              business=known, timezone=known.zone, now=known.now())


def _task_id(key: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f'kalmex:task:{key}'))


def _due(content: dict, zone: str) -> dict:
    due = str(content.get('due') or '').strip().replace(' ', 'T', 1)
    if not due:
        return {}
    return {'due_date': date.fromisoformat(due[:10]).isoformat(), 'due_time': due[11:16] or None}


async def _create_task(ctx, content, key):
    from postgrest.exceptions import APIError
    kept = await task_fields.checked(ctx, content, content)                    # the yes may come long after the card
    content = {k: v for k, v in content.items() if k not in task_fields.FIELDS} | kept
    row = {'id': _task_id(key), 'user_id': ctx.workspace_id, 'title': str(content['title'])[:200], 'status': 'proposed',
           'created_by': ctx.person_id, 'description': str(content.get('note') or '')[:2000],
           **_due(content, ctx.timezone)}
    try:
        await asyncio.to_thread(lambda: ctx.client.table('tasks').insert(row).execute())
    except APIError as exc:
        if exc.code != '23505':         # this very action wrote it before the server stopped
            raise
    await task_fields.write(ctx, row['id'], content, True)
    now = await asyncio.to_thread(_task, ctx, row['id'])
    return {'task_id': row['id'], 'title': row['title'], 'due_day': row.get('due_date'), 'added': content_hash('task', now)}


def _change_of(content: dict, zone: str) -> dict:
    change = _due(content, zone)
    if content.get('title'):
        change['title'] = str(content['title'])[:200]
    if content.get('note'):
        change['description'] = str(content['note'])[:2000]
    if content.get('done') in ('done', 'dismissed'):
        change['status'] = content['done']
    return change


def _holds(task: dict, change: dict) -> bool:
    """Whether the task already stands as the card would leave it: written, and then the server stopped."""
    return all((task[k] or None) == (v or None) for k, v in change.items())


async def _update_task(ctx, content, key):
    change, before = _change_of(content, ctx.timezone), await asyncio.to_thread(_task, ctx, content['id'])
    added = task_fields.of(content)
    alone = added and not change                            # the task itself stays as it is
    if 'revision' in content and content['revision'] != content_hash('task', before):
        if not alone and _holds(before, change):
            await task_fields.write(ctx, before['id'], added, False)
            return {'task_id': before['id'], 'title': before['title']}
        raise connectors.ToolFailed(words('task_changed'))
    if added:
        due = ' '.join(x for x in (before['due_date'], before['due_time']) if x)
        added = await task_fields.checked(ctx, added, {'title': before['title'], 'due': due, 'note': before['description'], **content})
    expected = {k: v for k, v in before.items() if k != 'id'}
    after = before if alone else await asyncio.to_thread(_write_task, ctx, content['id'], change, expected)
    if not after:
        raise connectors.ToolFailed(words('task_changed'))
    await task_fields.write(ctx, after['id'], added, False)
    made = {'task_id': after['id'], 'title': after['title'], **await _entry_along(ctx, after, before)}
    # an added field has no way back, so a change that carries one offers none
    return made if added else {**made, 'before': {k: before[k] for k in change}, 'after': {k: after[k] for k in change}}


async def _entry_along(ctx, task: dict, was: dict) -> dict:
    """The task's entry in the calendar goes with its day, its hour and its name (task_calendar.follow), as when the person changes them
    in the task's own window. The task is saved by now, so whatever Google says, only what became of the entry is told: {} when there
    is nothing to say of one."""
    said = lambda t: (t['title'], t['due_date'], str(t['due_time'] or '')[:5] or None)  # noqa: E731
    if not task.get('calendar_event_id') or said(task) == said(was):
        return {}
    from services import task_calendar, tasks
    try:
        got = await task_calendar.follow(ctx, tasks.shaped(task), was) or {'state': 'off'}
    except Exception as exc:  # noqa: BLE001 - the change of the task stands; nobody knows about its entry
        logger.warning('task %s: its calendar entry did not follow (%s)', task['id'], type(exc).__name__)
        got = {'state': 'unknown'}
    if got['state'] in ('off', 'unknown', 'asked'):         # off: taken out in Google by the person, nothing to say; asked: Google is slow
        return {} if got['state'] == 'off' else {'entry': 'unknown'}
    if got['state'] == 'on' and got.get('at') in (None, {'day': task['due_date'], 'time': said(task)[2]}):
        return {'entry': 'moved'} if said(task)[1:] != said(was)[1:] else {}
    return {'entry': 'stayed'}


def _write_task(ctx, task_id, change, expected):
    from services import tasks
    query = tasks.scoped(ctx.client.table('tasks').update(change), ctx.workspace_id, task_id)
    for key, value in expected.items():
        query = query.is_(key, 'null') if value is None else query.eq(key, value)
    rows = query.execute().data
    return rows[0] if rows else None


def _task(ctx, task_id) -> dict:
    from services import tasks
    rows = tasks.scoped(ctx.client.table('tasks').select('id,title,description,status,due_date,due_time'), ctx.workspace_id,
                        task_id).execute().data
    if not rows:
        raise connectors.ToolFailed(words('no_task'))
    return rows[0]


async def _mail(tool, ctx, content, key):
    from services.mind import mail
    return await mail.execute(ctx, tool, content, key.partition(':')[2])


async def _connector(tool, ctx, content, key):
    return await connectors.act(tool, content, key, ctx)


async def _remember(ctx, content, key):
    got = await facts.save(ctx.client, ctx.workspace_id, ctx.person_id, content['turn'], content)
    made = {'fact_id': got['id'], 'in_force': got['in_force']}
    # only a fact this very message added can be taken back; one that stood there already is not this action's
    full = (got.get('note') or {}).get('id')
    if full and await asyncio.to_thread(keep.saved_in, ctx.client, ctx.workspace_id, ctx.person_id, full, content['turn']):
        made['added'] = {'fact': full, 'turn': str(content['turn'])}
    return made


async def _forget(ctx, content, key):
    rows = await asyncio.to_thread(facts.read, ctx.client, ctx.workspace_id, ctx.person_id, date.min)
    ids = [i for i in content['ids'] if any(str(r['id']) == i for r in rows)]       # one already forgotten is done
    if gone := [i for i in content['ids'] if i not in ids]:
        if await facts.changed(ctx.client, ctx.workspace_id, ctx.person_id, gone):
            raise connectors.ToolFailed(words('fact_changed'))      # the card showed other words than those in force
    if ids:
        await facts.forget(ctx.client, ctx.workspace_id, ctx.person_id, ids, ctx.turn_id)
    return {'forgotten': len(content['ids']), 'facts': content['ids']}


async def _start_job(ctx, content, key):
    from services.mind import jobs
    return await jobs.start(ctx, content, key)


async def _open_link(ctx, content, key):
    from services.mind import pages
    return await pages.allow(ctx, content, key)


async def _job_act(ctx, content, key):
    from services.mind import jobs
    return await jobs.allowed(ctx, content)


async def _job_limit(ctx, content, key):
    from services.mind import jobs
    return await jobs.raise_limit(ctx, content['job'], key.partition(':')[2])


async def _task_back(ctx, made: dict) -> bool:
    """The changed parts of a task as they were, when they still stand as this action left them."""
    now = await asyncio.to_thread(_task, ctx, made['task_id'])
    if all(now[k] == v for k, v in made['after'].items()):
        if back := await asyncio.to_thread(_write_task, ctx, made['task_id'], made['before'], made['after']):
            await _entry_along(ctx, back, now)
            return True
        now = await asyncio.to_thread(_task, ctx, made['task_id'])
    return all(now[k] == v for k, v in made['before'].items())


async def _block_out(ctx, made: dict) -> bool:
    from services.connectors import calendar
    return await calendar.remove_event(ctx, made)


async def _task_out(ctx, made: dict) -> bool:
    """A task this action added leaves the list, when it still stands as it was added."""
    now = await asyncio.to_thread(_task, ctx, made['task_id'])
    if now['status'] == 'dismissed':
        return True
    return content_hash('task', now) == made['added'] and bool(await asyncio.to_thread(
        _write_task, ctx, made['task_id'], {'status': 'dismissed'}, {k: v for k, v in now.items() if k != 'id'}))


async def _fact_out(ctx, made: dict) -> bool:
    """A fact this action saved is taken out, or the value it replaced is back."""
    fact = await asyncio.to_thread(keep.saved_in, ctx.client, ctx.workspace_id, ctx.person_id, made['added']['fact'], made['added']['turn'])
    got = await keep.undo(ctx.client, ctx.workspace_id, ctx.person_id, fact) if fact else {}
    if got.get('reason') == 'failed':
        raise connectors.ToolFailed('The fact store did not answer.')
    return bool(got.get('undone'))


async def _facts_back(ctx, made: dict) -> bool:
    """Forgotten facts are in force again: all of them, or none when one was deleted for good or has a new value since."""
    try:
        return await facts.restore(ctx.client, ctx.workspace_id, ctx.person_id, made['facts'])
    except Exception as exc:  # noqa: BLE001 - the type only: an error text could hold a stored text
        raise connectors.ToolFailed(f'The facts could not be brought back ({type(exc).__name__}).') from None


BACK = {'create_task': ('added', _task_out), 'remember': ('added', _fact_out), 'forget': ('facts', _facts_back),
        'update_task': ('after', _task_back), 'add_calendar_block': ('event_id', _block_out)}


def undoable(row: dict) -> bool:
    """Whether the person may take this action back: it was done, its receipt says how it was before, and not yet."""
    tool, result = (row.get('payload') or {}).get('tool'), row.get('result') or {}
    return tool in BACK and row.get('status') == 'done' and bool((result.get('receipt') or {}).get(BACK[tool][0])) \
        and not result.get('undone_at')


async def undo(client, workspace_id: str, action_id: str) -> dict:
    """The author's press on Undo: the thing as it was before, once. What somebody changed since is left alone."""
    from services.auth import principal
    from services.connectors.base import ConnectorError
    who, row = principal(), await asyncio.to_thread(one, client, workspace_id, action_id)
    if row is None or who is None or str(row['author_id']) != str(who.person_id):
        raise Refused(404, 'not_found')
    if (row.get('result') or {}).get('undone_at'):
        return view(row)
    if not undoable(row):
        raise Refused(409, 'not_undoable')
    ctx = await context_of(client, workspace_id, who.person_id, row['conversation_id'], row['turn_id'])
    try:
        if not await BACK[row['payload']['tool']][1](ctx, row['result']['receipt']):
            raise Refused(409, 'changed_since')
    except (connectors.ToolFailed, connectors.NotConnected, ConnectorError) as exc:
        logger.warning('action %s was not undone (%s)', action_id, exc)
        raise Refused(502, 'undo_failed') from None
    row = await asyncio.to_thread(lambda: client.rpc('kalmex_mind_action_undone', {
        'p_user': str(workspace_id), 'p_action': str(action_id)}).execute().data)
    await _say(client, workspace_id, row)
    return view(row)


OWN = {'create_task': _create_task, 'update_task': _update_task, 'remember': _remember, 'forget': _forget,
       'start_job': _start_job, 'job_limit': _job_limit, 'job_act': _job_act, 'open_link': _open_link,
       'save_draft': partial(_mail, 'save_draft'), 'send_draft': partial(_mail, 'send_draft')}
HERE = ('create_task', 'update_task', 'remember', 'forget', 'start_job', 'job_limit', 'job_act', 'open_link')     # in Kalmex's own database: failed is failed


async def draft_state(client, workspace_id: str, person_id: str, conversation_id: str, action_id: str) -> str | None:
    """'gone' or 'sent' when the person deleted or sent this saved draft in Gmail itself (mail.became)."""
    rows = await asyncio.to_thread(lambda: client.table('kalmex_chat_approvals').select('*').eq('user_id', workspace_id)
                                   .eq('id', action_id).limit(1).execute().data or [])
    payload = (rows[0].get('payload') or {}) if rows else {}
    if payload.get('tool') != 'save_draft' or view(rows[0])['state'] != 'done':
        return None
    from services.mind import mail
    ctx = await context_of(client, workspace_id, person_id, conversation_id, payload.get('request_id'))
    try:
        since = int(datetime.fromisoformat(str(rows[0]['decided_at'] or rows[0]['created_at'])).timestamp())
        return await mail.became(ctx, payload.get('content') or {}, action_id, since)
    except connectors.ToolFailed:
        return None


async def _run(actx, payload) -> dict:
    """The one execution (chat_approvals.execute holds the claim), under the key of the row. A provider that was asked and
    did not say what happened leaves it unsure; everything else that goes wrong is a plain failure."""
    tool, content = str(payload.get('tool') or ''), dict(payload.get('content') or {})
    settings, paused = await autonomy.ability_settings(actx.workspace_id, actx.client)
    if paused:
        raise RuntimeError(words('paused'))
    if tool not in ASKED and _mode(tool, settings['modes']) == kinds.OFF:
        raise RuntimeError(words('off'))
    key, rid = f'approval:{actx.approval_id}', payload.get('request_id')
    ctx = await context_of(actx.client, actx.workspace_id, actx.person_id, actx.conversation_id, rid)
    actx.progress['asked'] = tool not in HERE
    carry = OWN.get(tool) or partial(_connector, tool)
    log = partial(_log, actx, ctx, payload)
    try:
        got = await carry(ctx, content, key)
    except (connectors.ToolFailed, connectors.NotConnected) as exc:
        await log('failed', str(exc))
        raise RuntimeError(str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - the card says it plainly
        logger.warning('action %s (%s) broke (%s)', actx.approval_id, tool, type(exc).__name__)
        if tool in HERE:
            await log('failed', words('broke'))
            raise RuntimeError(words('broke')) from exc
        await log('unknown', words('unsure'))
        raise RuntimeError(chat_approvals.ACTION_ERRORS['not_confirmed']) from exc
    await log('sent' if tool == 'send_draft' else 'done', got)
    return {'receipt': got, 'outcome': 'done'}


async def _log(actx, ctx, payload, outcome: str, got) -> None:
    """The action's line in the Action log (its message, what it made, who allowed it), read by the log's one reader. A
    saved or forgotten fact writes its own line there."""
    from services.brain.record import DbRecord
    tool, content, rid = payload['tool'], payload['content'], payload.get('request_id')
    if tool in ('remember', 'forget') or not rid:
        return
    status = receipts.column(outcome)
    what = str((payload.get('shown') or {}).get('task') or content.get('title') or content.get('name')
               or content.get('subject') or _title(payload))
    told, detail = {'state': status, 'outcome': outcome}, {}
    if status == 'done':
        if tool == 'create_task':
            told.update(task_id=got['task_id'], due_day=got.get('due_day'))
        if tool == 'send_draft':
            told.update(mail_result=True, mailbox=got['mailbox'], gmail_id=str(got.get('id') or '').partition(':')[2])
        if tool == 'save_draft':
            detail['saved_to'] = 'gmail'
    line = words(f'log.{tool}', what=what, to=content.get('to') or '') if f'log.{tool}' in WORDS else what
    entry = {'kind': {'save_draft': 'draft', 'start_job': 'background', 'job_limit': 'background', 'job_act': 'background'}.get(tool) or MODE.get(tool, 'post'), 'status': status,
             'action': _title(payload), 'summary': line if status == 'done' else f'{line}: {got}'[:240], 'told': told,
             'detail': {'tool': tool, 'outcome': outcome, 'content': {'title': what}, **detail,
                        'allowed_by': receipts.by_approval(actx.approval_id, actx.person_id)}}
    tries = int(payload.get('tries') or 0)
    try:
        record = DbRecord(actx.client, actx.workspace_id, actx.conversation_id)
        await asyncio.to_thread(record.receipt, rid, f'approval:{actx.approval_id}' + (f':{tries}' if tries else ''), entry,
                                approval_id=actx.approval_id)
    except Exception as exc:  # noqa: BLE001 - the card itself still shows the end
        logger.warning('action %s: its line in the log was not written (%s)', actx.approval_id, type(exc).__name__)


def _title(payload: dict) -> str:
    return payload.get('title') or words(f"act.{payload['tool']}")


def _check(payload) -> dict:
    tool = str((payload or {}).get('tool') or '')
    if tool not in OWN and tool not in MODE and not any(t.wire_name == tool and t.does == custom_tools.ACTS for t in custom_tools.TOOLS):
        raise ValueError('not an action')
    return dict(payload)


chat_approvals.register(KIND, _run, title='An action', check=_check)


# ------------------------------------------------------------------ after a restart

_RESUMING: set = set()


def _kept(work) -> asyncio.Task:
    """This work as a task of its own that nobody has to wait for."""
    task = asyncio.create_task(work)
    _RESUMING.add(task)
    task.add_done_callback(_RESUMING.discard)
    return task


def resume_soon(client, workspace_id: str, conversation_id: str, person_id: str | None) -> None:
    """Beside a read of the chat: a yes whose server stopped before it was carried out is carried out now."""
    _kept(resume(client, workspace_id, conversation_id, person_id))


async def resume(client, workspace_id: str, conversation_id: str, person_id: str | None) -> int:
    try:
        rows = await asyncio.to_thread(lambda: client.rpc('kalmex_mind_action_takeover', {
            'p_user': str(workspace_id), 'p_conversation': str(conversation_id)}).execute().data or [])
    except Exception:  # noqa: BLE001 - a reader of a shared chat, or a slow database: the next read asks again
        return 0
    for row in rows:
        payload, claim = row.get('payload') or {}, row['claim']
        late = (datetime.now(timezone.utc) - datetime.fromisoformat(str(row['decided_at']))).total_seconds() > TOO_LATE
        found, nothing = await _already(client, workspace_id, person_id, row, late)
        # a developer's own tool runs once, whatever became of it: nobody knows whether its service takes the key. What goes
        # to Google is carried out only when it is known that it did not go yet: a look that failed says nothing
        tool = str(payload.get('tool') or '')
        if found or late or not _kalmex(tool) or tool in AWAY and not nothing:
            error = None if found else words('too_late') if nothing else chat_approvals.ACTION_ERRORS['not_confirmed']
            await asyncio.to_thread(lambda: client.rpc('kalmex_chat_approval_finish', {
                'p_user': str(workspace_id), 'p_approval': str(row['id']), 'p_claim': claim, 'p_ok': bool(found),
                'p_result': found or {}, 'p_error': error}).execute())
            await _log(chat_approvals.ActionContext(str(workspace_id), person_id, str(conversation_id), str(row['id']), client), None, payload,
                       ('sent' if payload['tool'] == 'send_draft' else 'done') if found else 'failed' if nothing else 'unknown',
                       found['receipt'] if found else error)
        else:
            await chat_approvals.execute(client, str(workspace_id), {**row, 'payload': payload}, claim, person_id)
        await _say(client, workspace_id, await asyncio.to_thread(one, client, workspace_id, row['id']))
    return len(rows)


async def _already(client, workspace_id, person_id, row, late: bool, since: float | None = None) -> tuple[dict | None, bool]:
    """What is known of this very action after a server stop, or `since` seconds after a try nobody confirmed: (its result, whether it is
    known that nothing was done). What goes to Google is looked up each time. A task and a job notice by themselves that they are there already when they are
    carried out once more, so they are looked up only when it is too late for that."""
    payload = row.get('payload') or {}
    tool, content, key, done = payload.get('tool'), payload.get('content') or {}, f"approval:{row['id']}", None
    if tool not in AWAY and not (late and tool in ('create_task', 'update_task', 'start_job')):
        return None, False
    try:
        ctx = await context_of(client, workspace_id, person_id, row['conversation_id'], row.get('turn_id'))
        if tool in ('send_draft', 'save_draft'):
            from services.mind import mail
            done, nothing = await mail.ended(ctx, tool, content, str(row['id']), since)
            if not done:
                return None, nothing
        elif tool == 'create_task':
            made = await asyncio.to_thread(lambda: client.table('tasks').select('id,title,due_date').eq('user_id', str(workspace_id))
                                           .eq('id', _task_id(key)).execute().data)
            done = made and {'task_id': made[0]['id'], 'title': made[0]['title'], 'due_day': made[0]['due_date']}
            if done and task_fields.of(content):
                return None, False                          # the task is there; whether its added field was written is not known
        elif tool == 'update_task':
            task = await asyncio.to_thread(_task, ctx, content['id'])
            if task_fields.of(content):
                return None, False
            if content_hash('task', task) == content.get('revision'):
                return None, True
            if not _holds(task, _change_of(content, ctx.timezone)):
                return None, False
            done = {'task_id': task['id'], 'title': task['title']}
        elif tool == 'start_job':
            from services.mind import jobs
            done = await asyncio.to_thread(jobs.on_card, client, workspace_id, str(row['id'])) and {'job_id': jobs._id(key)}
        else:
            from services.connectors import google_tools, store
            done = await connectors.entry_made(key, ctx)
            if not done and content.get('calendar') not in map(store.called, await asyncio.to_thread(google_tools.connections, ctx, 'calendar')):
                return None, False                          # the calendar it went to can not be asked any more
    except Exception as exc:  # noqa: BLE001 - not known
        logger.warning('action %s could not be looked up (%s)', row.get('id'), type(exc).__name__)
        return None, False
    return ({'outcome': 'done', 'receipt': done}, False) if done else (None, True)
