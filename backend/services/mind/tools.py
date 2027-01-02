"""The tools of the loop: each a name, a description, its arguments and `async def run(args, ctx) -> dict`.

A tool that reads runs at once and gives plain data; one that changes, sends or deletes asks through actions.py and
gives back what became of it (it has no other way: door.py). When a tool can not: {"error": "...", "try": "..."}. What came from outside (mails,
calendar entries, pages, files, search results) is told to `ctx.from_outside`, so a card can show where a detail came
from. Tools a developer adds (services/agent/custom_tools.py) stand beside these.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid
from datetime import date

from services import db_retry
from services.agent import connectors, custom_tools, kinds
from services.ai.types import Tool
from services.connectors import arrived
from services.mind import accounts, actions, dashes, facts, inbox, mail, near, openable, pages, places, sources, task_fields, words
from services.stated_facts.store import fact_text
from services.words_shown import shown_in

logger = logging.getLogger(__name__)
SECONDS = 60.0              # one tool call at most
LONGER = {'create_picture': 330.0}      # a picture takes up to two minutes, and the other company may have to make it
TEXT = 12_000               # characters of a file or a page an answer reads at once

S, I, B = {'type': 'string'}, {'type': 'integer'}, {'type': 'boolean'}


def _s(text: str) -> dict:
    return {'type': 'string', 'description': text}


def _list(item=S, text: str = '') -> dict:
    return {'type': 'array', 'items': item, **({'description': text} if text else {})}


TOOLS: dict[str, tuple[Tool, object]] = {}
# The switch of What Kalmex may do over each tool (services/agent/kinds.py), said where the tool is declared: no tool is without one.
KIND: dict[str, str] = {}
ASKS = 'asks'               # its card and the kind of its action decide (actions.MODE), or the person's own words
FREE = 'free'               # no switch: a sum, Kalmex's own windows and record, what the person put into this chat


def tool(name: str, description: str, props: dict | None = None, required: tuple = (), *, kind: str):
    if kind not in (*kinds.KINDS, ASKS, FREE):
        raise ValueError(f'{name}: {kind!r} is no kind of action')

    def keep(run):
        KIND[name] = kind
        TOOLS[name] = (Tool(name, description, {'type': 'object', 'properties': props or {}, 'required': list(required),
                                                'additionalProperties': False}), run)
        return run
    return keep


# ------------------------------------------------------------------ mail and calendar

def _mail(ctx, got: dict) -> dict:
    """A mail result: who wrote is noted as outside. An address in a mail is only told there: opening it asks (pages.run)."""
    for m in (*(got.get('messages') or ([got] if got.get('body') is not None else [])), *(got.get('also_in_the_inbox') or ())):
        ctx.from_outside(arrived.named(mail.writer(m.get('sender')), m), json.dumps(m, ensure_ascii=False))
    if 'not connected' in str(got.get('error') or '').lower() or 'connect' in str(got.get('error') or '').lower():
        ctx.button('connections')
    return got


@tool('search_mail', 'Look up personal or business facts in correspondence across all connected mailboxes. '
      'Newest first, with sender, subject, time, unread and text. read_mail gives the rest where `cut` stands.',
      {'query': _s('Gmail search. Start with one distinctive term. Multiple terms must all match. Empty for the newest in the inbox.'), 'unread_only': B,
       'mailbox': _s('only this address'), 'limit': I,
       'show': {'type': 'boolean', 'description': 'true: they want to see mails, also by a short follow-up like "list them" or "and now?". The mails '
                'then stand under your answer as rows, each a link; never write such a list yourself'}}, kind='read')
async def search_mail(args, ctx):
    wanted = bool(args.pop('show', False))
    got, exact = await asyncio.gather(mail.search_mail(args, ctx), inbox.numbers(ctx))
    mail.listed(ctx, got)
    got = _mail(ctx, got)
    if (wanted or inbox.asks_list(ctx.question)) and not ctx.job_id and inbox.show(ctx, got.get('messages')):
        got = {'shown': words('mail.shown'), **got}
    if exact and not got.get('error'):
        got = {**exact, **got}
    return got


@tool('read_mail', 'One mail in full: its whole text, receivers, attachments.', {'id': _s('the id search_mail gave')}, ('id',), kind='read')
async def read_mail(args, ctx):
    got = await mail.read_mail(args, ctx)
    mail.listed(ctx, got)
    return _mail(ctx, got)


_DRAFT = {'draft_id': _s('a mail of this chat, sent or not: to change it, or to write the same once more to or from somebody else. Every part you leave out stays as it is'), 'mail_id': _s('id of the mail it answers'),
          'from': _s('the sending mailbox, only when the person named one'),
          'to': _list(text='mail addresses, or a name just as the person said it: Kalmex finds the address. Leave it out when nobody was named or it is for several customers: the person picks on the draft'), 'subject': S, 'text': _s('of a mail that is there: only when the person asked for other words'),
          'text_asked': _s('when you change the text of a mail and something else of it: the words of the person that ask for other text'),
          'files': _list(text='ids of files, pictures or documents of this chat, added to those the mail has'), 'remove_files': _list(text='names of files to take off it'),
          'another': {'type': 'boolean', 'description': 'true when the mail that is there is to stay and this is one more like it, as "the same for Dana"'}}


@tool('write_draft', 'Write a mail the person can read, change, save, print or send: a new one, an answer to a mail, or an offer or letter to customers. '
      'Asked to write one, always make it here and not in your answer; never ask for an address: the person picks it on the draft. Where the name of a customer who was not named belongs, '
      'write [Client name], in the subject too: the person picks the customer there. A fact the letter needs and nobody gave you, such as an amount, a date or an '
      'invoice number, stands there the same way, named by what it is: [amount]. Never make one up. What the mail is to say is never left open: when they did not tell, '
      'ask that first, in one short question. Sign it with the name of the business, unless they told you who signs. With draft_id: give only what the person asked to be different; the rest stays word for word.', _DRAFT, kind='draft')
async def write_draft(args, ctx):
    args = await mail.whole(args, ctx)
    got = await (mail.change_draft if args.get('draft_id') else mail.write_draft)(args, ctx)
    if 'error' in got:
        return _mail(ctx, got)
    if args.get('draft_id'):
        await actions.draft_changed(ctx, got['draft_id'])
    ctx.draft({k: got[k] for k in ('draft_id', 'from', 'to', 'new_to', 'subject', 'text') if k in got} | {
        'files': [f['name'] for f in got['files']]})
    got = {**got, **getattr(ctx, 'told', {}), 'note': 'The draft stands on a card beside the chat, where the person reads, changes, saves or sends it. Say in one sentence what it is, never its text again.'
           + ('' if got['from'] else ' No Gmail is connected: it can be copied or saved as a file now, and sent once Gmail is connected in Connections.')}
    # What a draft took over can not be told apart later, when what was read stands only in a summary: with anything from outside in
    # the chat, or as the answer to a mail, it is a source of its own. Whoever it is from is named before it (sources.came_from).
    return got if ctx.outside or got.get('mail_id') else sources.Own(got)


@tool('save_draft', "Save a mail in Gmail's drafts, an answer inside its thread. Give the draft_id, or the whole mail.", _DRAFT, kind=ASKS)
async def save_draft(args, ctx):
    return await _door(mail.save_draft, args, ctx)


@tool('send_draft', 'Send a mail. Give the draft_id, or the whole mail. The person can switch the sending mailbox on the card.',
      _DRAFT, kind=ASKS)
async def send_draft(args, ctx):
    return await _door(mail.send_draft, args, ctx)


async def _door(ask, args: dict, ctx) -> dict:
    args = await mail.whole(args, ctx)
    if args.get('draft_id') and len(args) > 1:            # last changes and the wish to send came together
        changed = await mail.change_draft({k: v for k, v in args.items() if k != 'mail_id'}, ctx)
        if 'error' in changed:
            return changed
        args = {'draft_id': args['draft_id']}
    got = _mail(ctx, await ask(args, ctx))
    if 'error' in got and not args.get('draft_id') and args.get('subject') and str(args.get('text') or '').strip():
        # it can not go out yet (nobody to send it to, no mailbox, an address to look at first): what was written stays, as its draft
        draft = await write_draft(args, ctx)
        if 'error' in draft:
            return got
        draft['not_sent'] = got['error']
        return draft
    ctx.undraft(args.get('draft_id'))                     # its card shows the same mail
    return got


@tool('get_calendar', 'Calendar entries between two days or times, earliest first.',
      {'start': _s('YYYY-MM-DD or YYYY-MM-DD HH:MM'), 'end': S}, ('start', 'end'), kind='read')
async def get_calendar(args, ctx):
    from services.connectors import calendar
    async with connectors.google_problem(ctx, 'calendar', 'Kalmex cannot read a calendar yet.'):
        got = await calendar.events(ctx, args['start'], args['end'])
    for e in got['events']:
        ctx.from_outside(sources.entry(e.get('summary')), json.dumps(e, ensure_ascii=False))
    return got


LONG_AGO = 300              # days: a slip of the year is a year or more


def _wrong_year(ctx, value) -> dict | None:
    """A day long gone whose year the person did not name is a slip of the AI: "tomorrow at 10" came as 2020-12-27 (Gemini 3.8
    Flash). It is told what day it is and calls again; a year the person wrote stays as they wrote it."""
    try:
        day = date.fromisoformat(str(value or '')[:10])
    except ValueError:                                      # said by who reads the whole value
        return None
    today = ctx.now.date()
    if (today - day).days <= LONG_AGO or str(day.year) in ' '.join([ctx.question or '', *(m for _, m in ctx.said_here)]):
        return None
    return {'error': f'{day.isoformat()} is long gone: today is {today.isoformat()}, {today:%A}.', 'try': 'the same call with the right year'}


@tool('add_calendar_block', "Block time in the person's own calendar.",
      {'title': S, 'start': _s('YYYY-MM-DD HH:MM'), 'end': _s('YYYY-MM-DD HH:MM'),
       'other_titles': _list(text='when the person gave no title: two or three others that fit'),
       'calendar': _s('its address, only when the person named one')}, ('title', 'start', 'end'), kind=ASKS)
async def add_calendar_block(args, ctx):
    from services.connectors import google_tools, store
    if wrong := _wrong_year(ctx, args['start']) or _wrong_year(ctx, args['end']):
        return wrong
    async with connectors.google_problem(ctx, 'calendar', connectors.NO_CALENDAR):
        rows = await asyncio.to_thread(google_tools.connections, ctx, 'calendar')
    names = [store.called(r) for r in rows]
    named = [n for n in names if n.lower() == str(args.get('calendar') or '').strip().lower()]
    if args.get('calendar') and not named:
        return {'error': f"No calendar {args['calendar']} is connected.", 'connected': names}
    last = await asyncio.to_thread(accounts.last_used, ctx.client, ctx.workspace_id, ctx.person_id, 'calendar') if len(names) > 1 else ''
    first = named[0] if named else last if last in names else store.called(google_tools.write_to(rows, 'calendar'))
    titles = list(dict.fromkeys(str(t).strip()[:200] for t in (args['title'], *(args.get('other_titles') or ())) if str(t).strip()))
    return await actions.ask(ctx, 'add_calendar_block', {
        'title': args['title'], 'start': args['start'].replace(' ', 'T'), 'end': args['end'].replace(' ', 'T'), 'calendar': first},
        choices={**({'calendar': [first, *(n for n in names if n != first)]} if len(names) > 1 else {}),
                 **({'title': titles} if len(titles) > 1 else {})}, free=('title',),
        # of several, one the person neither named nor used last is seen on a card before it is used
        card=len(names) > 1 and first != last and not _said_calendar(ctx, first))


def _said_calendar(ctx, name: str) -> bool:
    """Whether the person's own words hold this calendar's address, or its name before the @."""
    said = ' '.join(m for _, m in ctx.said_here).casefold()
    return any(len(part) > 2 and re.search(rf'(?<![\w.@-]){re.escape(part)}(?![\w@-])', said) for part in (name.casefold(), name.casefold().partition('@')[0]))


# ------------------------------------------------------------------ tasks and customers

def _tasks(ctx, revision=False) -> list[dict]:
    rows = (ctx.client.table('tasks').select('id,title,due_date,due_time,status,description').eq('user_id', ctx.workspace_id)
            .order('created_at', desc=True).limit(100).execute().data or [])
    return [{'id': r['id'], 'title': r['title'], 'due': ' '.join(x for x in (r['due_date'], r['due_time']) if x) or None,
             'done': r['status'] == 'done', 'note': r['description'] or None,
             **({'revision': actions.content_hash('task', r)} if revision else {})}
            for r in rows if r['status'] != 'dismissed']


@tool('get_tasks', 'All tasks with their due days.', kind='read')
async def get_tasks(args, ctx):
    rows = await asyncio.to_thread(_tasks, ctx)
    if rows:
        ctx.from_outside('tasks', json.dumps(rows, ensure_ascii=False))
    return await task_fields.read(ctx, {'tasks': rows})


def _on_its_day(got: dict, due) -> dict:
    """What a due day does and does not do, unless a part added to Kalmex tells the person when it comes (task_fields.py)."""
    if not due or 'reminder' in task_fields.FIELDS or got.get('state') not in ('waiting', 'done'):
        return got
    return sources.also(got, {'on_its_day': 'Once it is saved it stands in Tasks on that day. Kalmex sends no notice when it is due: a task is no reminder.'})


@tool('save_task', 'Add a task, or change the one with this id: its title, its due day, its note, done, or remove it.',
      {'id': _s('only to change a task'), 'title': S, 'due': _s('YYYY-MM-DD or YYYY-MM-DD HH:MM'), 'note': S,
       'state': {'type': 'string', 'enum': ['done', 'removed']}}, kind=ASKS)
async def save_task(args, ctx):
    if wrong := _wrong_year(ctx, args.get('due')):
        return wrong
    if not args.get('id'):
        if not args.get('title'):
            return {'error': 'A task needs a title.'}
        if args.get('state'):
            return {'error': 'Only a task that is saved can be done or removed: give its id.', 'try': 'get_tasks, or close_card for a card that still waits'}
        task = {k: args.get(k) for k in ('title', 'due', 'note')}
        added = await task_fields.checked(ctx, args, task)
        return _on_its_day(await actions.ask(ctx, 'create_task', task | added, shown=task_fields.lines(added), free=('title',)), task['due'])
    old = next((t for t in await asyncio.to_thread(_tasks, ctx, True) if t['id'] == args['id']), None)
    if old is None:
        return {'error': 'No task has this id.', 'try': 'get_tasks'}
    state = {'done': 'done', 'removed': 'dismissed'}.get(args.get('state'))
    change = {k: args[k] for k in ('title', 'due', 'note') if args.get(k)} | ({'done': state} if state else {})
    added = await task_fields.checked(ctx, args, old | change)
    change |= added
    if not change:
        return {'error': 'Nothing to change was given.', 'task': old}
    got = await actions.ask(ctx, 'update_task', {'id': old['id'], 'revision': old['revision'], **change},
                            shown={'task': old['title'], **({'status': words(f'task.{state}')} if state else {}), **task_fields.lines(added)})
    return _on_its_day(got, change.get('due'))


@tool('find_customers', "The business's customers: by name, company, phone or mail, with their newest mails when one fits; empty for the newest "
      'and the count.',
      {'query': S}, kind='read')
async def find_customers(args, ctx):
    from services import customers
    query = str(args.get('query') or '').strip()

    async def find(said):
        found = await asyncio.to_thread(customers.find, ctx.client, ctx.workspace_id, said)
        return {**found, 'matches': [{**r, 'notes': str(r.get('notes') or '')[:600]} for r in found['matches']]}
    got = await find(query)
    rows = list(got['matches'])
    if query and not rows:
        known = await asyncio.to_thread(customers.names, ctx.client, ctx.workspace_id, 1000)
        for name in near.names(query, known):
            rows += (await find(name))['matches']
        if rows:
            got = {**got, 'found_nothing_for': query, 'near': (rows := list({r['id']: r for r in rows}.values()))}
    if query and len(rows) == 1:
        who = rows[0].get('email') or rows[0]['name']
        mails = _mail(ctx, await mail.search_mail({'query': f'{{from:"{who}" to:"{who}"}}', 'limit': 6, 'exact': True}, ctx))
        mail.listed(ctx, mails)
        if mails.get('messages'):
            got['newest_mails'] = mails['messages']
    return got


@tool('save_customer', 'Add a customer, or change the one with this id. On an invoice or a mail stand two sides: the name, company, phone, mail and '
      'address of this business or of the person you talk to never go on the card of the other side. A part you do not have is left out.',
      {'id': S, 'name': S, 'company': S, 'phone': S, 'email': S, 'address': S, 'notes': S}, ('name',), kind=ASKS)
async def save_customer(args, ctx):
    from services import customers
    if not args.get('id'):
        given, mine = _not_ours(ctx, _no_fillers(ctx, args))
        good, wrong = await asyncio.to_thread(customers.checked, ctx.client, ctx.workspace_id, given)
        given = {k: v for k, v in given.items() if k not in wrong}
        asked = await actions.ask(ctx, 'save_customer', given, free=tuple(k for k in customers.FIELDS if given.get(k)))
        told = [*([f"{', '.join(mine)}: this business's own, not the customer's"] if mine else []), *(f'{k}: {v}' for k, v in wrong.items())]
        return sources.also(asked, {'left_out': '; '.join(told) + '. Say it in a few words.'}) if told else asked
    try:
        held = await asyncio.to_thread(customers.get, ctx.client, ctx.workspace_id, args['id'])
    except customers.Missing:
        return {'error': 'No customer has this id.', 'try': 'find_customers'}
    given = [k for k in customers.FIELDS if args.get(k)]
    try:                                                    # only what changes, as it is kept (a phone number may be written in many ways)
        new = [k for k in given if not await asyncio.to_thread(customers.holds, ctx.client, ctx.workspace_id, held, {k: str(args[k])})]
    except customers.Invalid:
        new = given
    if not new:
        return sources.Own({'error': 'The customer is saved like this already.', 'customer': held})      # the business's own record
    old = [f"{words(f'field.{k}')}: {held[k]}" for k in new if held.get(k)]
    return await actions.ask(ctx, 'save_customer', {'id': held['id'], 'name': args['name'], 'version': held['updated_at'], **{k: args[k] for k in new}}, title=words('act.change_customer'),
                             shown={'instead': '\n'.join(old)} if old else None)


_FILLERS = frozenset({'unknown', 'n/a', 'na', 'none', 'null', 'nil', 'tbd', 'tba', 'to be determined', 'not available', 'not provided', 'not known', 'not given',
                      'not specified', 'undefined', 'empty', '-', '--', '?', '0', '00', '000', 'x', 'no email', 'no phone'})


def _no_fillers(ctx, args: dict) -> dict:
    """Without the words a model writes where it has nothing ("unknown", "0"): an empty part is no part. What the person said stays
    ("the company is TBD")."""
    said = ' '.join([ctx.question or '', *(m for _, m in ctx.said_here)]).casefold()
    return {k: v for k, v in args.items() if k in ('id', 'name') or not isinstance(v, str) or (w := v.strip().casefold()) not in _FILLERS
            or re.search(rf'(?<!\w){re.escape(w)}(?!\w)', said)}


_OURS = re.compile(r"\b(?:my|mine|own|our|ours)\b", re.I)


def _same(value) -> str:
    text = str(value or '').casefold()
    digits = re.sub(r'\D', '', text)
    return digits[-9:] if len(digits) >= 7 and not re.search(r'[a-z]{3}', text) else re.sub(r'[\W_]+', '', text)


def _not_ours(ctx, args: dict) -> tuple[dict, list]:
    """(the parts, the ones left out): what the settings or a saved fact name as this business's own is no customer's. From an
    invoice of theirs a model put the seller's company, phone, mail and address on the buyer's card."""
    known = [str(v) for v in (getattr(ctx.business, k, None) for k in ('name', 'legal_name', 'phone', 'website')) if v]
    said = [' '.join(str(f.get(k) or '') for k in ('about', 'value', 'quote')) for f in ctx.facts if isinstance(f, dict)]
    own = [_same(v) for v in known]
    facts_own = [text for text in said if _OURS.search(text)]
    mine = []
    for key in ('company', 'phone', 'email', 'address'):
        value = _same(args.get(key))
        if len(value) >= 5 and (value in own or any(value in re.sub(r'[\W_]+', '', text.casefold()) for text in facts_own)):
            mine.append(key)
    return {k: v for k, v in args.items() if k not in mine}, mine


# ------------------------------------------------------------------ what Kalmex keeps

ASIDE = 60        # how much beside a fact is still only how the person says it ("please remember that the alarm code of the shop is 2290")


@tool('remember', 'Keep a lasting fact or answer preference across chats. A fact learned from records can be offered on a card.',
      {'about': _s('the specific property being saved'), 'value': _s('the durable value of that property, complete on its own'),
       'change': {'type': 'string', 'enum': ['new', 'correction', 'temporary', 'offer'], 'description':
                  'new: a lasting fact. correction: the person gives a new lasting value that makes the previous value obsolete. '
                  'temporary: a passing state, useful in this chat. offer: propose a fact found in records for approval.'},
       'kind': {'type': 'string', 'enum': list(facts.KINDS), 'description':
                'business; me: the person; answer_length and answer_style: how they want your answers; '
                'writing_style: how texts for other people are written'},
       'quote': _s("the person's exact statement in full, or their question for an offer"),
       'replaces': _s('id of the fact superseded by a correction')}, ('about', 'value', 'kind', 'quote'), kind=ASKS)
async def remember(args, ctx):
    if args.get('kind') not in facts.KINDS:
        return {'error': 'Unknown fact kind.', 'try': list(facts.KINDS)}
    change = args.get('change')
    if change == 'temporary':
        return {'saved': False, 'note': 'Available in this chat. Saved facts are unchanged.'}
    turn, quote = ctx.said(args['quote'])
    about, value = args['about'], args['value']
    if change == 'offer' and not sources.came_from(ctx, {'value': value}):
        return {'saved': False, 'error': 'No source found for this value.',
                'try': 'Look up the fact in the relevant records and offer the exact value you find.'}
    # The database can replace by subject even without an id. A matching label identifies
    # what would be lost, but says nothing about whether the person corrected it.
    old = facts.resolve([args.get('replaces')], ctx.facts) or facts.same(ctx.facts, ctx.person_id, args['kind'], about)
    ordinary = bool(old and facts.kind_of(old[0]) in ('business', 'me'))
    review = change == 'offer' or (ordinary and old[0]['value'] != value and change != 'correction')
    ask = review or bool(getattr(ctx, 'job_id', None) or quote != args['quote'].strip())
    own = sources.own_sentences(dict(ctx.said_here).get(turn, ''), quote) if args['quote'].strip() else ''
    if not ask and sources.foreign(ctx):
        ask = not sources.speaks_of(own, f'{about} {value}') or bool(sources.came_from(ctx, {'value': value}))
    if ctx.outside and not ask:
        # Somebody else's words are in the chat, so what is kept is the person's own sentence, whole: a word less can turn it round. A
        # card asks when that sentence is not what they want kept: a yes to what Kalmex proposed says nothing of it, of several wishes
        # it is a part, and "save the number of the mail" means what stands in the mail.
        short = min(len(quote), len(value))
        ask = len(own) - short > max(short, ASIDE)
        # It takes the place of a fact only when it says something of that fact, and nothing was read for this very message. How to
        # answer this person may change at once: the next answer shows it.
        if old and not facts.kind_of(old[0]).startswith('answer'):
            ask = ask or ctx.read_now or own.endswith('?') or not sources.speaks_of(own, old[0]['label'])
        if not ask and not (ordinary and old[0]['value'] == value):
            about, value = old[0]['label'] if old else sources.own_name(ctx, about, own), own       # the quote stays: the store looks for it
    content = {'about': about, 'value': value, 'kind': args['kind'], 'turn': turn, 'quote': quote, 'replaces': str(old[0]['id']) if old else None}
    if ask:
        return await actions.ask(ctx, 'remember', content, card=review, shown={
            'fact': f"{args['about']}: {args['value']}", **({'instead': old[0]['value']} if old else {})})

    async def keep(client):                                 # the card first: a yes to the old one may not bring the old value back
        return await actions.closed_by_word(ctx, client), await facts.save(client, ctx.workspace_id, ctx.person_id, turn, content)
    closed, got = await actions.by_words(ctx, keep)
    if got['note']:
        ctx.saved(got['note'])
    ctx.facts = await asyncio.to_thread(facts.read, ctx.client, ctx.workspace_id, ctx.person_id, ctx.now.date())
    return {'saved': True, 'id': got['id'], 'about': about, 'value': value, 'in_force': got['in_force'], **closed,
            'note': 'The person sees what was saved, with an Undo.' if got['in_force'] else
            'It waits until the owner or an admin confirms it.'}


@tool('forget', 'Forget saved facts by their ids, or everything that is saved.', {'ids': _list(), 'everything': B}, kind=ASKS)
async def forget(args, ctx):
    if getattr(ctx, 'thinks_with', '') == 'local':
        from services.ai import local_models
        if local_models.only_asks(ctx.question):          # "do I have a customer called Levi?" brought a card to forget everything
            return {'error': 'They asked a question. Nothing is to be forgotten.', 'try': 'Answer the question.'}
    named = list(ctx.facts) if args.get('everything') else facts.resolve(args.get('ids'), ctx.facts)
    if not named:
        return {'error': 'Nothing like this is saved.', 'saved_now': len(ctx.facts)}
    return await actions.ask(ctx, 'forget', {'ids': sorted(str(r['id']) for r in named)},
                             shown={'facts': '\n'.join(fact_text(r['label'], r['value']) for r in named)})


# ------------------------------------------------------------------ figures, weather, the web, files

@tool('calculate', 'Exact arithmetic with + - * / ** ( ), 15%, sum, min, max, avg, round(x, 2), split_share(total, parts, '
      'n) and dates: days_between(a, b), add_days(date, n), add_months(date, n), weekday(date).',
      {'expression': S}, ('expression',), kind=FREE)
async def calculate(args, ctx):
    from services.agent import calculator
    try:
        got = calculator.calculate(args['expression'], today=ctx.now.date())
    except calculator.CalcError as exc:
        return {'error': str(exc)}
    return {k: v for k, v in got.items() if k in ('result', 'note', 'weekday')}


@tool('get_weather', "Today and the next three days for a place; empty for the business's own city.",
      {'city': S, 'country': _s('two letters, when the person says which')}, kind='read')
async def get_weather(args, ctx):
    from services.agent.weather import workspace_forecast
    got = await workspace_forecast(ctx.workspace_id, ctx=ctx, city=str(args.get('city') or '').strip(), country=args.get('country'))
    for source in got.get('sources') or ():
        ctx.link(source['url'], source['title'], free=openable.read(ctx, source['url']))
    return got


@tool('web_search', 'Search a whole question, including all sides of a comparison and the details needed. For something like a picture of this '
      'chat, look at the picture and search by what it shows. '
      'For a page the person gave, use browse_page first.',
      {'query': _s("The person's question in their own words and language, completed from the chat where it points back. Add no names, "
                   'criteria or sites they did not ask for: the search finds those itself.'),
       'answers': {'type': 'boolean', 'description': 'true: the search looks as often as it needs and writes the whole answer to the person '
                   'itself, faster; choose it whenever the message asks only for something from the web. false: you get cited extracts to '
                   'work with (unread addresses there are leads for browse_page only), for a message that also needs their mails, '
                   'calendar, tasks, files or another tool'}}, ('query', 'answers'), kind='read')
async def web_search(args, ctx):
    from services import web_search
    from services.web_search import SearchUnavailable
    if getattr(ctx, 'search_room', None) is not None and ctx.search_room < await asyncio.to_thread(web_search.dearest):
        return sources.Own({'error': 'The remaining budget is for finishing the job.',
                            'try': 'Use the sources already found, save the result and explain gaps.'})
    from services.mind import can
    if await asyncio.to_thread(can.google_alone, ctx.workspace_id):
        ctx.button('models', ('openai', 'anthropic'))
        return sources.Own({'error': words('search.google'), 'try': 'Say exactly this: it is Google that forbids it, not something Kalmex or you can not do. Add nothing about pictures. Nothing was searched.'})
    try:
        got = await web_search.search(ctx, str(args['query']))
    except SearchUnavailable as exc:
        ctx.not_searched(exc.why)
        raise
    ctx.not_searched(None)
    rows = [{k: r[k] for k in ('title', 'url', 'snippet', 'date', 'published_at', 'read') if r.get(k) not in (None, '')}
            for r in got.get('results') or ()]
    for r in rows:
        ctx.from_outside(r['url'], json.dumps(r, ensure_ascii=False))
        if r.get('read') is False:
            openable.read(ctx, r['url'])                    # a lead: it may be opened, but no answer stands on it
        else:
            ctx.link(r['url'], r.get('title'), free=openable.read(ctx, r['url']))
    return {'results': rows, 'searched': got.get('searched'), **({'note': got['message']} if got.get('message') else {})}


@tool('browse_page', 'Read a specific public page, a profile by its public handle, or details missing from search extracts. No '
      'signed-in access: check that before asking for a handle; for private content a screenshot or pasted text works. '
      'If unavailable, the question can be searched separately.',
      {'url': S, 'question': _s('self-contained question including the subject')}, ('url',), kind='read')
async def browse_page(args, ctx):
    got = await pages.run(args, ctx)
    if got.get('text'):
        ctx.from_outside(got.get('source') or args['url'], ' '.join([got.get('title') or '', got['text'], got.get('led_to') or '', *(
            f"{x.get('name') or ''} {x['url']}" for x in got.get('links') or ())]))
        ctx.link(got.get('source'), got.get('title'), free=openable.read(ctx, got.get('source'), by_name=bool(got.get('by_name'))))
    return type(got)({k: v for k, v in got.items() if (v or k == 'full_read') and k not in ('outside', 'source_rule')})


@tool('open_page', "Open a page of Kalmex itself, or a known browser destination, or close a window of Kalmex (close). For a shared file or folder ask for its link if missing. "
      'For mail use mail_id, for a site its front page, for a web page its url. For something made here use action_id, for a document file_id.',
      {'page': _s('a page or window of Kalmex the person wants to see or be taken to, however they describe it ("the page with my '
                  'customers"). It comes before a website of the same name, unless they say website. When none fits, say so in one line. '
                  f'The pages, with words people use for them: {places.for_ai()}'),
       'also_fits': _s('a second page their words could mean as well ("the reports", "the money page"); the person is then asked which one'),
       'close': _s('the window of Kalmex to close on their screen, by its page name, or "any" for the one that is open. A window is closed only by this'),
       'everything': {'type': 'boolean', 'description': 'true: they ask what you can open, or which pages, windows or sections there are. '
                      'The whole list then stands under your answer, each a link; name none of them yourself'},
       'url': S, 'confirmed': {'type': 'boolean', 'description': 'The person just confirmed this exact url on the previous answer button.'},
       'mail_id': _s('the full id from search_mail or read_mail'), 'action_id': _s('the action_id its tool gave'), 'file_id': S}, kind=FREE)
async def open_page(args, ctx):
    from services.mind import opens
    if args.get('everything'):
        return sources.Own({'say': opens.everything(ctx), 'note': 'The list stands under your answer. Say only this sentence.'})
    if args.get('close'):
        page = places.titled(args['close']) or {}
        if page.get('place', '').startswith('/'):
            return sources.Own({'error': f"{page['title']} is a page of its own and not a window over this chat, so there is nothing to close."})
        return sources.Own({'closes': page.get('title') or 'the open window', 'say': opens.closed(ctx, page)})
    if args.get('page'):
        first, other = places.titled(args['page']), places.titled(args.get('also_fits'))
        two = first and other and first is not other
        return sources.Own(await ask_choices({'questions': [{'question': words('open.which'), 'options': [first['title'], other['title']]}]}, ctx)
                           if two else opens.own(ctx, args['page']))
    if args.get('mail_id'):
        return opens.received(ctx, args['mail_id'])
    if args.get('action_id'):
        return await opens.made(ctx, args['action_id'])
    if args.get('file_id'):
        return await opens.document(ctx, str(args['file_id']))
    url = args.get('url')
    if not url:
        return {'error': 'Give the page, url, mail_id, action_id or file_id.'}
    confirmed = args.get('confirmed') is True
    named = None if confirmed or opens.shown(ctx, url) else openable.named(ctx, url) or await openable.saved(ctx, url)
    return sources.Own(await opens.page(ctx, url, named=named, confirmed=confirmed))


def _table(row: dict, start: int) -> dict:
    """A table with every number column already added up over all its rows."""
    from services import chat_text
    columns, totals = chat_text.columns(row), {}
    for handle, (_, _, names, rows, i) in columns.items():
        got = {op: chat_text.aggregate(f'{op}({handle})', columns) for op in ('sum', 'avg', 'min', 'max')}
        if 'result' in got['sum']:
            totals[names[i]] = {**{op: g['result'] for op, g in got.items()}, 'numbers': got['sum']['rows_used'],
                            **({'not_numbers_in_rows': skipped} if (skipped := {
                                k: v['rows'] for k, v in got['sum']['rows_skipped'].items()}) else {})}
    shown, size = [], 0
    for r in rows[start:]:
        size += sum(map(len, r)) + len(r)
        if size > TEXT:
            break
        shown.append(r)
    return {'name': row['name'], 'columns': names, 'rows': len(rows), 'number_columns': totals, 'from_row': start + 1,
            'content': shown, **({'more_from': start + len(shown)} if start + len(shown) < len(rows) else {})}


@tool('read_file', 'A file attached to this chat: text, table (with the totals of its number columns), PDF or picture.',
      {'id': S, 'start': _s('where to go on in a long file: the more_from it gave')}, ('id',), kind=FREE)
async def read_file(args, ctx):
    from services import chat_pictures, chat_text
    known = {f['name']: f['id'] for f in ctx.files}
    fid = args['id'] if args['id'] in known.values() else next((known[n] for n in near.names(args['id'], list(known), 1)), args['id'])
    row = await asyncio.to_thread(chat_pictures.one, ctx.client, ctx.workspace_id, ctx.conversation_id, fid)
    if row is None:
        return {'error': 'No file of this chat has this id.', 'files': ctx.files}
    start = int(args.get('start') or 0)
    if row['mime'] == chat_text.CSV:
        out = await asyncio.to_thread(_table, row, start)
    else:
        text = await chat_pictures.picture_text(ctx, row)
        out = {'name': row['name'], 'content': text[start:start + TEXT],
               **({'more_from': start + TEXT} if len(text) > start + TEXT else {})}
    out = _piece(out, start)
    ctx.from_outside(words('source.file', name=row['name']), json.dumps(out, ensure_ascii=False))
    return out


def _piece(out: dict, start: int) -> dict:
    """As much of a file as one result holds, and `more_from` at the first letter or row that is not in it."""
    from services.mind.context import RESULT
    whole, n = out['content'], len(out['content'])
    while n > 1 and len(json.dumps(out, ensure_ascii=False)) > RESULT:
        n = n * 9 // 10
        out = {**out, 'content': whole[:n], 'more_from': start + n}
    return out


@tool('create_document', 'Save a finished document under your answer, where the person opens it and saves it as a PDF or a JPG picture. '
      'In chat write lists and summaries of material already here directly. A mail, offer or letter to somebody is a draft (write_draft). Start reports and studies of a market with job first. '
      'The background worker saves the finished report here.',
      {'title': S, 'text': _s('the whole document, in Markdown')}, ('title', 'text'), kind='draft')
async def create_document(args, ctx):
    did = str(uuid.uuid5(uuid.NAMESPACE_URL, f"kalmex:document:{ctx.request_id}:{args['title']}"))
    with db_retry.repeatable():             # its id says which document it is: saved once
        got = await asyncio.to_thread(lambda: ctx.client.rpc('kalmex_mind_document', {
            'p_user': ctx.workspace_id, 'p_request': ctx.request_id, 'p_id': did, 'p_title': args['title'],
            'p_body': args['text']}).execute().data)
    return {'saved': True, 'file_id': got['result_id'], 'title': args['title'], 'note': 'The person sees it under your answer and in History.'}


@tool('create_picture', 'Make one picture and show it in your answer: a photo, a drawing, a plan or sketch, a logo idea, a poster. When the '
      'person asks for one, make it at once and choose yourself what they left open. Call it with no words before it.',
      {'description': _s('the whole picture for somebody who does not know this chat: what it shows, layout, style, colours, light, and every '
                         'word that stands in it, exactly, in quotes. With start_from: what changes, and that all the rest stays as it is'),
       'title': _s('two to five words, the name of its file'),
       'shape': {'type': 'string', 'enum': ['square', 'wide', 'tall'], 'description': 'left out with start_from: it keeps its shape'},
       'transparent': {'type': 'boolean', 'description': 'true only when the person asks for no background'},
       'start_from': _list(text='ids of pictures of this chat it changes or uses: attached here, or made here before'),
       'quote': _s("the person's exact words that ask for it, also from an earlier message")}, ('description', 'title', 'quote'), kind='draft')
async def create_picture(args, ctx):
    from services.mind import pictures
    return await pictures.create(args, ctx)


# ------------------------------------------------------------------ the day, jobs, help, questions

@tool('stop_answer', 'Interrupt one answer still being written in this chat at the person\'s request. '
      'Keeps the words already shown. For a background job use job instead.',
      {'id': _s('id from the answers still being written')}, ('id',), kind=FREE)
async def stop_answer(args, ctx):
    from services.mind import talk
    rid = ctx.running.get(str(args['id']))
    if ctx.job_id or not rid or rid == ctx.request_id:
        return {'error': 'No such running answer here.'}
    state = await talk.stop(rid, ctx.conversation_id)
    return {'error': 'That answer is no longer running here.'} if state == 'not_here' else {'state': state}


@tool('today', 'What waits for the person now: tasks due, cards waiting for a yes, jobs. Also the start for "what is new?".',
      {'whats_new': {'type': 'boolean', 'description': 'true: they ask what is new or what happened'}}, kind='read')
async def today(args, ctx):
    from services.mind import jobs
    day = ctx.now.date().isoformat()
    tasks, waiting, running, elsewhere = await asyncio.gather(
        asyncio.to_thread(_tasks, ctx), asyncio.to_thread(_waiting, ctx), asyncio.to_thread(jobs.of_person, ctx), _elsewhere(ctx, bool(news := asks_news(ctx.question) or ('day' if args.get('whats_new') else ''))))
    if tasks:
        ctx.from_outside('tasks', json.dumps(tasks, ensure_ascii=False))
    return {**(await asyncio.to_thread(_news, ctx, news) if news else {}), **elsewhere, 'due_today': [t for t in tasks if not t['done'] and (t['due'] or '')[:10] == day],
            'overdue': [t for t in tasks if not t['done'] and t['due'] and t['due'][:10] < day],
            'waiting_for_your_yes': waiting, 'jobs': running}


async def _elsewhere(ctx, news: bool = False) -> dict:
    """What this list does not hold, said as it is: without it a model calls an inbox nobody connected empty."""
    from services.brain import abilities
    try:
        state = {r['key']: r['status'] for r in await abilities.build(ctx.workspace_id, ctx.person_id)}
    except Exception as exc:  # noqa: BLE001 - the day is told all the same
        logger.warning('today: what is connected was not read (%s)', type(exc).__name__)
        state = {}
    return {name: words('today.not_connected', what=what) if state.get(key) == 'needs_connection' else words('today.look_too' if news else 'today.not_looked', tool=tool)
            for name, key, what, tool in (('mails', 'read_email', 'mailbox', 'search_mail'), ('calendar', 'calendar_read', 'calendar', 'get_calendar'))}


def asks_news(message: str) -> str:
    """'itself': about Kalmex's own update; 'day': what is new in general; '': neither. A small model leaves `whats_new` out as
    often as not, and people type fast ("waht is new after the updat?"), so it is read from the words that stand there."""
    said = set(re.findall(r'[a-z]+', (message or '').casefold().replace('\u2019', '').replace("'", '')))
    update = 'kalmex' in said or any(w.startswith(('updat', 'upgrad', 'version', 'releas')) for w in said)
    if update and said & {'new', 'news', 'changed', 'changes', 'change', 'after', 'since', 'different'}:
        return 'itself'
    return 'day' if 'new' in said and said & {'what', 'waht', 'wat', 'whats', 'anything', 'something', 'is'} else ''


def _news(ctx, asked: str = 'day') -> dict:
    """What is new in Kalmex. Asked about the update itself: always. Asked what is new in general: once for each person, and only in
    the two weeks after it came; any other day that question is about their business."""
    from datetime import date
    from services import preferences
    from services.mind import can
    newest = can.NEWS[0]
    day = int(newest['on'].replace('-', ''))
    told = {'new_in_kalmex': newest['new'], 'how': words('today.news')}
    if asked != 'itself' and not 0 <= (ctx.now.date() - date.fromisoformat(newest['on'])).days <= 14:
        return {}
    try:
        if asked != 'itself' and ((preferences.layout(ctx.person_id, 'news_told') or {}).get('day') or 0) >= day:
            return {}
        preferences.save(ctx.person_id, {'news_told': {'day': day}})
    except Exception as exc:  # noqa: BLE001 - not known whether it was told: the business comes first
        logger.warning('today: whether the news were told was not read (%s)', type(exc).__name__)
        return told if asked == 'itself' else {}
    return told


def news_text(ctx) -> str:
    """The answer to a question about the update itself: the newest news, as they stand in news.json."""
    from services.mind import can
    lines = _news(ctx, 'itself')['new_in_kalmex']
    return words('news.title', day=f"{int(can.NEWS[0]['on'][8:])} {_MONTH[int(can.NEWS[0]['on'][5:7]) - 1]}") + '\n\n' + '\n'.join(f'- {line}' for line in lines)


_MONTH = ('January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December')


def _waiting(ctx) -> list[dict]:
    rows = (ctx.client.table('kalmex_chat_approvals').select(actions.COLUMNS).eq('user_id', ctx.workspace_id)
            .eq('author_id', ctx.person_id).eq('status', 'pending').order('created_at', desc=True).limit(20)
            .execute().data or [])
    rows = [r for r in actions.in_order(rows) if actions.state_of(r) == 'waiting']
    ctx.of_cards(rows)
    return [{'what': r['title'], 'in_this_chat': str(r['conversation_id']) == ctx.conversation_id, 'details': shown_in(
        ctx.client, ctx.workspace_id, r['turn_id'], [f['value'][:120] for f in actions.view(r)['fields']][:3])} for r in rows]


@tool('action_log', 'What Kalmex did, saved and forgot, with the end of each: the same list as the Action log window.',
      {'period': {'type': 'string', 'enum': ['today', 'yesterday', 'last_7_days', 'this_month', 'last_month']}}, kind=FREE)
async def action_log(args, ctx):
    from services import locale_format as lf
    from services.registry import reads
    from types import SimpleNamespace
    from services.mind import jobs
    got, running = await asyncio.gather(
        asyncio.to_thread(lambda: reads.actions_done(ctx.client, ctx.workspace_id, 'list', person=ctx.person_id, limit=40,
                                                     period=args.get('period') or 'today', for_model=True)),
        asyncio.to_thread(jobs.of_person, ctx))
    zone = SimpleNamespace(timezone=ctx.timezone, language='en')
    if keys := got.get('keys'):
        ctx.notes = [n for n in ctx.notes if n.get('key') != 'actions.shown'] + [
            {'key': 'actions.shown', 'rows': keys[:100], 'more': max(0, got['count'] - len(keys))}]
    return {'count': got.get('count', 0), 'jobs': running, 'actions': [
        {'at': lf.fmt_datetime(r['at'], zone), 'what': r.get('title'), 'end': r['state'],
         **({'did': [a.get('title') for a in r['actions']]} if r.get('actions') else {})}
        for r in got.get('rows') or () if r.get('readable')]}


@tool('job', 'Always start a background job immediately for a report or a study of a market, before any research. Also use for other '
      'work of many minutes. A question a few searches can answer, also a quick comparison of two or three things, is answered in chat; '
      'so are letters, lists and summaries of this chat. '
      'Give title, goal and short steps together. Leave discovery open to new candidates. '
      'Acknowledge the returned status and purpose in one sentence, then leave the work to the job. '
      'For existing work use the original job to see findings, stop, resume with go_on or change instructions.',
      {'action': {'type': 'string', 'enum': ['start', 'status', 'stop', 'go_on', 'change']},
       'id': _s('job name or id, omit for the newest of this chat'), 'title': _s('needed to start: its name in the words of the person, a few of them'),
       'change': _s('new instructions for the same job'),
       'limit_usd': {'type': 'number', 'description': 'Only when the person gave a spending limit in USD'},
       'research': {'type': 'boolean', 'description': 'true for a report, comparison or study from the public web that needs nothing out of '
                    "the person's own mails, files, customers or tasks. It needs no steps"},
       'goal': _s('needed to start: the whole goal, clear without this chat'),
       'known': _s('to start: what this chat already said and found that matters for it'),
       'steps': _list(text='needed to start other work: what it does, step by step, each a short sentence')}, ('action',), kind=ASKS)
async def job(args, ctx):
    from services.mind import jobs
    if ctx.job_id:
        return {'error': 'A job cannot control other jobs.'}
    if args['action'] != 'start':
        return await jobs.wish(ctx, args.get('id') or args.get('title'), args['action'],
                               args.get('change') or args.get('goal'), args.get('limit_usd'))
    missing = [k for k in ('title', 'goal', *(() if args.get('research') else ('steps',))) if not args.get(k)]
    if missing:
        return {'error': 'Missing: ' + ', '.join(missing)}
    return await jobs.propose(ctx, args)


@tool('kalmex_help', 'What Kalmex can do here for this person, what is new in Kalmex, what is connected or can be, and its windows. Read it whenever '
      'they ask what you can do, what is new, which features there are, or how or where something in Kalmex is done.',
      {'overview': {'type': 'boolean', 'description': 'true: they ask what you can do in general'}}, ('overview',), kind=FREE)
async def kalmex_help(args, ctx):
    from services.brain import abilities
    from services.mind import can
    rows = await abilities.build(ctx.workspace_id, ctx.person_id)
    got = {**await can.here(rows, ctx), 'accounts': dict(getattr(rows, 'accounts', None) or {}),
           'windows': [page['title'] for page in places.PLACES], 'new_in_kalmex': can.NEWS[:2]}
    if not args.get('overview'):
        return got
    if not ctx.form:
        await ask_choices({'questions': [{'question': words('can.try'), 'options': got['to_try_now'][:3]}]}, ctx)
    return {**got, 'how': 'Five or six short lines in the words of a business owner: first what helps this person and their business most, the '
                          'report among it, and at the end what sets Kalmex apart. What can be connected is told as that, and what you can '
                          'not do is left out. Three things to try stand as buttons under your answer already; ask_choices with three that '
                          'fit this person better takes their place.'}


@tool('cost', "What the AI has cost, by the usage ledger: this chat, today, this month, and the month's limit. A button to the Usage window stands under your answer.", kind=FREE)
async def cost(args, ctx):
    from services.registry import reads

    def read(**what):
        got = reads.costs_charges(ctx.client, ctx.workspace_id, own_request=ctx.request_id, **what)
        if got['recorded']:
            return actions.money_text(got['value_usd']), got
        return words('cost.open' if got['why'] == 'open' and got['open'] else 'cost.none'), got
    # one after the other: a call that is counted in between can not make the day more than the month
    (chat, _), (day, today), (month, of), cap = await asyncio.to_thread(lambda: (
        read(op='chat', chat=ctx.conversation_id), read(op='total', period='today'), read(op='total', period='this_month'),
        reads.costs_cap(ctx.client, ctx.workspace_id)))
    ctx.opens(place='usage')
    whole = 'business' in (today.get('scope'), of.get('scope'))
    return {'this_chat': chat, 'today': day, 'this_month': month, 'today_and_month_are_of': words('cost.business' if whole else 'cost.person'),
            **({'month_limit': f"{actions.money_text(cap['row']['budget_usd'])} for {words('cost.business')}"} if cap['recorded'] else {}),
            'note': 'Say these figures as they are. What this very answer costs is added when it is finished.'}


@tool('close_card', 'Close a card that waits for a yes, when the person does not want it after all.',
      {'action_id': S}, ('action_id',), kind=FREE)
async def close_card(args, ctx):
    return await actions.put_away(ctx, args['action_id'])


# the card of an action -> the tool that asks for it, and the parts it can not be without
CARDS = {'save_customer': ('save_customer', ('name',)), 'create_task': ('save_task', ('title',)), 'add_calendar_block': ('add_calendar_block', ('title', 'start', 'end'))}


@tool('change_card', 'Correct a card that waits for a yes: give a part another value, or take a part off it. Use it at once when the person '
      'says that something on a card is wrong, is theirs, or is to change. They need not say yes to the wrong one first.',
      {'action_id': _s('the waiting card; left out when only one waits'),
       'set': _list({'type': 'object', 'properties': {'part': _s('its name on the card, as company, phone, title, due'), 'value': S},
                     'required': ['part', 'value'], 'additionalProperties': False}),
       'remove': _list(text='names of the parts that do not belong on it')}, kind=ASKS)
async def change_card(args, ctx):
    cards = actions.in_order(list(ctx.actions.values()))
    waiting = [r for r in cards if actions.state_of(r) == 'waiting']
    if not waiting:                                         # a yes that failed for something wrong on the card: a right one takes its place
        waiting = [r for r in cards if actions.state_of(r) == 'failed'][-1:]
    row = next((r for r in waiting if str(r['id']) == str(args.get('action_id'))), waiting[0] if len(waiting) == 1 else None)
    if row is None and not waiting:
        return sources.Own({'error': 'No card waits in this chat.'})
    if row is None:                                         # a card's title can hold somebody else's words
        return {'error': 'Several cards wait: say which.', 'cards': [{'action_id': str(r['id']), 'what': r['title']} for r in waiting]}
    card, content = row['payload']['tool'], dict(row['payload']['content'])
    if card in ('send_draft', 'save_draft'):
        return sources.Own({'error': 'A mail is changed in its draft.', 'try': f"write_draft with draft_id {content.get('draft_id')}, then its card again."})
    if card not in CARDS:
        return sources.Own({'error': 'This card can not be changed in parts.', 'try': 'Ask for it again with its own tool and instead_of, or close_card.'})
    name, needed = CARDS[card]
    parts = [k for k in TOOLS[name][0].parameters['properties'] if k not in ('id', 'instead_of', 'state')]
    new = {k: v for k, v in content.items() if k in TOOLS[name][0].parameters['properties']}
    wanted = {str(s.get('part') or '').strip().lower(): s.get('value') for s in args.get('set') or () if isinstance(s, dict)}
    gone = [str(k).strip().lower() for k in args.get('remove') or ()]
    if strange := [k for k in (*wanted, *gone) if k not in parts]:
        return sources.Own({'error': f"No such part: {', '.join(strange)}.", 'parts': parts})
    if kept := [k for k in gone if k in needed and k not in wanted]:
        return sources.Own({'error': f"The card can not be without: {', '.join(kept)}.", 'try': 'Another value, or close_card.'})
    new = {k: v for k, v in {**new, **wanted}.items() if k not in gone or k in wanted}
    if new == {k: content.get(k) for k in new} and not any(k in content for k in gone):
        return {'error': 'The card says this already.', 'card': {k: v for k, v in content.items() if k in parts}}        # its words can be somebody else's
    actions.INSTEAD.set(str(row['id']))
    got = await TOOLS[name][1](new, ctx)
    if 'error' in got:
        return got
    waits = {'note': 'The corrected card stands beside the chat in place of the old one and waits for their yes.'} if got.get('state') == 'waiting' else {}
    return sources.also(got, {'changed': [*wanted, *(f'{k} removed' for k in gone)], **waits})          # always allowed: it is carried out already


@tool('ask_choices', 'Show the person short questions with likely answers to tap, under your answer. Every option is a real answer '
      'this person could give or a thing they could choose now, never a sample or a test. With no such answers, ask in words.',
      {'questions': _list({'type': 'object', 'properties': {'question': S, 'options': _list()},
                           'required': ['question', 'options'], 'additionalProperties': False})}, ('questions',), kind=FREE)
async def ask_choices(args, ctx):
    fields = [{'key': f'q{n}', 'kind': 'choice', 'label': q['question'][:200], 'free': True,
               'options': [str(o)[:200] for o in q.get('options') or () if str(o).strip()]}
              for n, q in enumerate(args['questions'], 1) if str(q.get('question') or '').strip()]
    if not fields:
        return {'error': 'A question needs its words.'}
    ctx.form = {'form_id': ctx.request_id, 'title': '', 'fields': fields}
    return {'shown': True, 'note': 'The person sees the questions under your answer; they need not stand in it again.'}


# ------------------------------------------------------------------ all of them

for _name in ('save_draft', 'send_draft', 'add_calendar_block', 'save_task', 'save_customer', 'remember', 'forget', 'job'):
    TOOLS[_name][0].parameters['properties']['instead_of'] = _s('action_id of the waiting card this one corrects')


def offered() -> tuple[Tool, ...]:
    """Kalmex's own tools, always the same and in the same order (the shared, cached part), then a developer's."""
    return tuple(t for t, _ in TOOLS.values()) + tuple(
        Tool(t.wire_name, t.description, custom_tools.closed(t.input_schema)) for t in custom_tools.TOOLS)


# The only tools whose result is nobody else's: figures, the weather, Kalmex's own words about what was just done, and what the AI
# itself passed in. A task's words can come from a mail, but the person wrote each task or gave it a yes on its card; get_tasks
# notes them as a source all the same. Any other tool, also a new one and a developer's own, counts as read by whatever it gave (run).
OWN_WORDS = frozenset({'get_tasks', 'save_task', 'add_calendar_block', 'remember', 'forget', 'calculate', 'create_document', 'kalmex_help',
                       'cost', 'ask_choices', 'get_weather', 'stop_answer'})
# The fields of a tool's result that are the business's own records: a customer is there because a person typed it or gave a yes on
# its card. A card may take them over; all else such a tool gives, also a new field, is a source like any other (of_others).
BUSINESS_OWN = {'find_customers': ('total', 'shown', 'matches', 'kind_counts', 'near')}


def of_others(name: str, got):
    """What of this result a card is compared with: all of it but the business's own records. A developer's tool may give a list
    or a text."""
    own = BUSINESS_OWN.get(name)
    return {k: v for k, v in got.items() if k not in own} if own and isinstance(got, dict) else got


def beside(ctx, name: str, got) -> None:
    """The business's own records in this result: nobody's from outside, but an address in them was not given by the person (pages.py)."""
    if isinstance(got, dict) and (own := {k: got[k] for k in BUSINESS_OWN.get(name, ()) if k in got}):
        ctx.aside.append((words('source.customer'), json.dumps(own, ensure_ascii=False, default=str)))


async def run(name: str, args: dict, ctx) -> dict:
    """One call. What it gave counts as read for this message, and all of it is a source that a later card is compared with:
    here, for every tool, and not by a tool's own care. What a tool noted under a better name stays under that name."""
    before = len(ctx.outside)
    got = await _run(name, args, ctx)
    if name in OWN_WORDS:
        return got
    if name in BUSINESS_OWN:
        beside(ctx, name, got)
    noted = [text for _, text in ctx.outside[before:]]
    gave = not isinstance(got, sources.Own) and not sources.nothing(got)
    if noted or gave:                                       # an empty list or a fixed sentence of Kalmex is nothing read
        ctx.read_now = True
    if gave and (left := sources.left_out(of_others(name, got), noted)):
        ctx.from_outside(sources.tool(name), json.dumps(left, ensure_ascii=False))
    return got


def _kinds(name: str, args: dict, own) -> set:
    """The switches this call stands under. A mail that answers another one reads that one, and a mail given with its words is written first."""
    if own is not None:
        return {'read'} if own.does == custom_tools.READS else set()         # one that acts: actions.ask
    needs = {KIND.get(name)}
    if name in ('write_draft', 'save_draft', 'send_draft'):
        needs |= {'read'} if args.get('mail_id') else set()
        needs |= {'draft'} if args.get('subject') or args.get('text') else set()
    return needs


async def _run(name: str, args: dict, ctx) -> dict:
    """The call itself, its failure told in plain words with what to try."""
    own = next((t for t in custom_tools.TOOLS if t.wire_name == name), None)
    declared = own.input_schema if own else TOOLS[name][0].parameters if name in TOOLS else {}
    args = {k: v for k, v in args.items() if k in declared.get('properties', ())}      # what a tool does not declare never reaches it
    args = dashes.texts(name, args)
    if any(kinds.off(ctx, kind) for kind in _kinds(name, args, own)):
        return actions.off()
    try:
        async with asyncio.timeout(LONGER.get(name, SECONDS)):
            if own is not None:
                if problem := custom_tools.not_ready(own, args):        # said before any card: a yes to it could do nothing
                    return problem
                if own.does != custom_tools.READS:
                    return await actions.ask(ctx, name, args, title=own.label)
                got = await custom_tools.read(own, args, ctx)
                ctx.from_outside(own.label, json.dumps(got, ensure_ascii=False, default=str))
                return got
            if name not in TOOLS:
                return sources.Own(error=f'There is no tool {name}.')
            actions.INSTEAD.set(str(args.pop('instead_of', None) or ''))         # of this call alone: each runs in its own task
            if name == 'web_search':
                args.setdefault('answers', False)           # a model that leaves the choice out gets the extracts
            missing = [k for k in TOOLS[name][0].parameters['required'] if args.get(k) in (None, '')]
            if missing:
                return sources.Own(error='Missing: ' + ', '.join(missing))
            return await TOOLS[name][1](args, ctx)
    except connectors.ConnectionProblem as exc:
        ctx.button('connections')
        return sources.Own(error=str(exc))
    except connectors.NotConnected as exc:
        if 'key' in str(exc):
            ctx.button('models', ('openai', 'anthropic') if name == 'web_search' else ())
        else:
            ctx.button('connections')
        return sources.Own({'error': str(exc) or 'This is not connected.', 'try': 'The person connects it in Connections.'})
    except TimeoutError:
        return sources.Own({'error': 'No answer in time.', 'try': 'Once more, or another way.'})
    except connectors.ToolFailed as exc:
        return {'error': str(exc)}                          # can hold words of the other side
    except Exception as exc:  # noqa: BLE001 - one broken tool never breaks the answer
        logger.warning('tool %s failed (%s)', name, type(exc).__name__, exc_info=True)
        return sources.Own({'error': 'This did not work just now.', 'try': 'Another way.'})
