"""Where a tool's work happens: the business's connections.

A connector set answers reads and drafts (`call`) and carries out approved outward actions (`act`, with an
idempotency key so an action is done at most once, and `lookup`, which asks whether an action with that key
already happened). `act` answers with an `ActResult`: what the provider answered and the outcome that answer
shows (sent, done, waiting, failed or unknown; `outcome_of` reads it). An action counts as sent only when the
provider confirmed it; an answer that does not say stays unknown. Each business uses one set:

    from services.agent import connectors
    conn = connectors.for_workspace(workspace_id)
    data = await conn.call('get_weather', {}, ctx)

The live set (`LiveConnectors`) uses what Kalmex really has: the weather service (keyless), the business's own
customers and tasks (read with the person's own token, so the row rules decide), the memory
interface (services/agent/memory.py) and the conversation's attached files. A connection the business does not
have answers `NotConnected`, which the agent says plainly; it never pretends. The flag `agent_web_search` is the
operator's off switch for real web search; page reading (services/page_reader.py) needs it and its own switch
`agent_page_reading`.

Tests and the request check install fake sets (services/agent/fakes.py) per business with `install`.
"""
from __future__ import annotations

import asyncio
import json
import re
import logging
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

from services.agent import custom_tools
from services.agent.release import ReleasedText
from services.agent.tool_context import ToolContext as ToolContext

logger = logging.getLogger(__name__)


class NotConnected(Exception):
    """The business has no connection for this tool (said plainly to the person)."""


class ToolFailed(Exception):
    """The connection answered with an error (the receipt says the part failed and why)."""


class ConnectionProblem(ToolFailed):
    """A connected account could not be used: `str()` is the fact the model words (the sentence of
    services/agent/connection_state.py), `notice` what the chat shows with the reply (metrics.connection_notices)."""

    def __init__(self, sentence: str, notice: dict):
        super().__init__(sentence)
        self.notice = notice


# What an outward action came to, as the provider's own answer shows it (RECEIPT-TRUTH). The receipt keeps this word
# (services/agent/receipts.py `seal`); nothing later turns `unknown` into `done`.
OUTCOMES = ('sent', 'done', 'waiting', 'failed', 'unknown')
SENDS = ('send', 'pay')                  # kinds whose action is a message that leaves: confirmed, it is `sent`
ACTS = ('record', 'post', 'delete', 'schedule')
_SAID_FAILED = frozenset({'error', 'failed', 'failure', 'rejected', 'refused', 'bounced', 'undelivered', 'cancelled',
                          'canceled'})
_SAID_WAITING = frozenset({'queued', 'pending', 'scheduled', 'waiting', 'processing', 'in_progress'})
_SAID_SENT = frozenset({'sent', 'delivered'})
_SAID_DONE = frozenset({'done', 'ok', 'success', 'created', 'updated', 'deleted', 'saved', 'posted', 'published',
                        'stopped', 'completed'})


def outcome_of(kind: str, answer: Any) -> str:
    """The outcome a provider's answer shows for an action of this kind. A failure it names is `failed`; work it
    says is still on its way is `waiting`; a send is `sent` only when the answer says sent or delivered; another
    action is `done` only when the answer says so. Anything else (an empty answer, an id alone, "accepted", a word
    not known here, a kind not known here) is `unknown`."""
    if not isinstance(answer, dict) or not answer:
        return 'unknown'
    said = answer.get('status')
    said = said.strip().lower() if isinstance(said, str) else ''
    if answer.get('ok') is False or answer.get('error') or said in _SAID_FAILED:
        return 'failed'
    if said in _SAID_WAITING:
        return 'waiting'
    if kind in SENDS:
        return 'sent' if said in _SAID_SENT or answer.get('sent') is True else 'unknown'
    if kind in ACTS:
        return 'done' if said in _SAID_DONE or answer.get('ok') is True else 'unknown'
    return 'unknown'


@dataclass(frozen=True)
class ActResult:
    """What `act` answers: the outcome and the provider's answer it was read from."""
    outcome: str
    answer: dict = field(default_factory=dict)

    def __post_init__(self):
        if self.outcome not in OUTCOMES:
            object.__setattr__(self, 'outcome', 'unknown')
        object.__setattr__(self, 'answer', dict(self.answer) if isinstance(self.answer, dict) else {})

    def as_dict(self) -> dict:
        """The same result as plain data (a background job keeps it with the action's key)."""
        return {'outcome': self.outcome, 'answer': dict(self.answer)}

    @classmethod
    def read(cls, value: Any) -> 'ActResult':
        """A result as `act` gave it or as `as_dict` kept it. Anything else (a set that answers with a bare
        receipt, a record kept before outcomes existed) has no stated outcome: unknown."""
        if isinstance(value, cls):
            return value
        if isinstance(value, dict) and value.get('outcome') in OUTCOMES and isinstance(value.get('answer'), dict):
            return cls(value['outcome'], value['answer'])
        return cls('unknown', value if isinstance(value, dict) else {})


class Connectors:
    """The interface every connector set implements."""

    name = 'base'

    async def call(self, tool: str, args: dict, ctx: ToolContext) -> Any:
        raise NotConnected(f'{tool} is not connected')

    async def act(self, tool: str, content: dict, key: str, ctx: ToolContext) -> ActResult:
        raise NotConnected(f'{tool} is not connected')

    async def lookup(self, tool: str, key: str, ctx: ToolContext) -> ActResult | None:
        return None

    async def save_draft(self, args: dict, ctx: ToolContext) -> dict | None:
        return None

    def absent(self, ctx: ToolContext) -> dict[str, str]:
        """{tool: why} for the tools this set cannot run for this business."""
        return {}


_INSTALLED: dict[str, Connectors] = {}


def install(workspace_id: str, conn: Connectors) -> None:
    """Use this connector set for one business (tests and the request check)."""
    _INSTALLED[str(workspace_id)] = conn


def uninstall(workspace_id: str) -> None:
    _INSTALLED.pop(str(workspace_id), None)


def for_workspace(workspace_id: str) -> Connectors:
    return _INSTALLED.get(str(workspace_id)) or LIVE


# ------------------------------------------------------------------ the live set

NOT_CONNECTED = {
    'search_email': 'Kalmex cannot read e-mail yet.',
    'read_email': 'Kalmex cannot read e-mail yet.',
    'get_calendar': 'Kalmex cannot read a calendar yet.',
    'get_free_busy': 'Kalmex cannot read a calendar yet.',
    'add_calendar_block': 'Connect Google Calendar to block time.',
    'send_email': 'Connect Gmail (with its reply drafts) so Kalmex can send e-mail.',
    'get_payments': 'Kalmex cannot read payments yet.',
    'get_invoices': 'Kalmex cannot read invoices yet.',
    'get_social_metrics': 'Kalmex cannot read social media numbers yet.',
    'get_recent_posts': 'Kalmex cannot read social media posts yet.',
    'list_folder': 'Kalmex cannot read a drive yet.',
    'search_documents': 'Kalmex cannot search a drive yet.',
    'get_financials': 'Kalmex cannot read accounts yet.',
    'get_sales_summary': 'Kalmex cannot read sales yet.',
    'get_projects': 'Kalmex cannot read projects yet.',
    'read_video': 'Video reading is not connected yet.',
    'transcribe_audio': 'Voice notes cannot be transcribed here yet.',
    'transcribe_recording': 'Recordings cannot be transcribed here yet.',
    'create_image': 'Pictures cannot be made here yet.',
    'edit_video': 'Video editing is not connected yet.',
    'create_document': 'Kalmex cannot save documents yet.',
    'create_spreadsheet': 'Kalmex cannot save spreadsheets yet.',
}
SEARCH_OFF = 'Web search is not available right now.'
SEARCH_NEEDS_KEY = 'Web search needs an Anthropic or OpenAI key. An owner or admin can add one in AI models.'
CANNOT_ACT = {'delete_email': 'Kalmex cannot delete e-mail yet, so nothing was deleted.'}


def _place_args(args: dict) -> dict:
    """The one reader of a place tool's arguments (get_weather, get_local_place). A blank or whitespace-only city
    is no city: the Region city answers, or the question when no city is known. Only the declared arguments are
    read, so anything else (a legacy `days`) is dropped here: no common step checks tool arguments."""
    return {'city': str(args.get('city') or '').strip(), 'country': args.get('country')}


def _custom(tool: str):
    """The declaration of a tool a developer added, or None."""
    return next((t for t in custom_tools.TOOLS if t.wire_name == tool), None)


class LiveConnectors(Connectors):
    name = 'live'

    async def call(self, tool: str, args: dict, ctx: ToolContext) -> Any:
        ctx.require_client()
        if added := _custom(tool):
            return await custom_tools.read(added, args, ctx)
        if tool == 'maps_lookup':
            from services.agent import maps
            return await maps.lookup(ctx, args)
        if tool == 'web_search':
            # the gate: a switched-off search stops here, before any dispatch (G9)
            if not _web_search_on(ctx.workspace_id):
                raise NotConnected(SEARCH_OFF)
            from services import web_search
            return await web_search.search(ctx, **_search_args(args))
        if tool == 'get_weather':
            from services.agent.weather import workspace_forecast
            return await workspace_forecast(ctx.workspace_id, ctx=ctx, **_place_args(args))
        if tool == 'get_local_place':
            from services.agent.weather import operating_place
            return await operating_place(ctx, **_place_args(args))
        if tool == 'research_history':
            from services.web_search import history
            return await asyncio.to_thread(history, ctx, str(args.get('id') or ''),
                                           str(args.get('query') or ''))
        if tool == 'get_business_profile':
            return await asyncio.to_thread(_profile, ctx, registered=args.get('registered') is True)
        if tool == 'search_crm':
            return await asyncio.to_thread(_crm, ctx, str(args.get('query') or ''))
        if tool == 'get_tasks':
            return await asyncio.to_thread(_tasks, ctx)
        if tool in ('recall', 'remember'):
            if ctx.background:
                from services.agent.work_read import WORDS
                raise NotConnected(WORDS['work_fact_in_chat'])
            from services.agent import memory
            if tool == 'recall':
                return await memory.provider().recall(ctx, str(args.get('query') or ''))
            # the fact's parts (label, value, quote, scope, ...) go to a provider that takes them
            return await memory.call('remember', ctx, str(args.get('fact') or ''),
                                     **{k: v for k, v in args.items() if k != 'fact'})
        if tool == 'draft_message':
            return {'draft': {k: v for k, v in args.items() if v}, 'sent': False}
        if tool == 'create_document':
            if not all(isinstance(args.get(key), ReleasedText) for key in ('title', 'content')):
                raise TypeError('a document is released with the scope of the work that wrote it')
            return _document(ctx, args)
        if tool == 'prepare_payment_details':
            return {'details': dict(args), 'paid': False}
        if tool == 'read_document':
            return await asyncio.to_thread(_attached_text, ctx, str(args.get('id') or ''))
        if tool == 'read_image':
            return await _attached_image(ctx, str(args.get('id') or ''))
        from services.connectors import google_tools
        if tool in google_tools.SERVICE and tool != 'add_calendar_block':
            return await _google_call(tool, args, ctx)
        raise NotConnected(NOT_CONNECTED.get(tool, 'Kalmex cannot do this yet.'))

    async def act(self, tool: str, content: dict, key: str, ctx: ToolContext) -> ActResult:
        from services.agent import figures
        ctx.require_client()
        if added := _custom(tool):
            return await custom_tools.act(added, content, key, ctx)
        if tool == 'create_task':
            # the content as it was released with the work's scope and shown on the card: never judged a second time
            # with less (the person's words alone refused a phone number the work had read, after the approval). Text
            # still sealed cannot be written here: `str` of it raises
            title = figures.cut(str(content.get('title') or '').strip(), 200)
            description = figures.cut(' '.join(str(content.get(k)) for k in ('assignee', 'note') if content.get(k)), 2000)
            if not title:
                raise ToolFailed('A task needs a title.')
            made = await asyncio.to_thread(_create_task, ctx, title, description, content.get('due'), key)
            # the task list answered with the row it wrote, or with nothing
            return ActResult('done' if made.get('task_id') else 'unknown', made)
        if tool == 'save_customer':
            # the content as it was released with the work's scope and shown on the card (as a task's): text still
            # sealed cannot be written here (`str` of it raises)
            content = {k: figures.cut(str(v).strip(), 4000 if k == 'notes' else 400) for k, v in content.items()
                       if k in ('id', 'version', 'name', 'company', 'phone', 'email', 'address', 'notes') and v not in (None, '')}
            if not content.get('name'):
                raise ToolFailed('A customer needs a name.')
            if len(content.get('notes') or '') > 1000:     # the card shows at most 2,000 characters: nothing unseen is saved
                raise ToolFailed('The notes are too long for a card. Add them in the Customers window.')
            made = await asyncio.to_thread(_save_customer, ctx, content, key)
            return ActResult('done' if made.get('customer_id') else 'unknown', made)
        if tool == 'add_calendar_block':
            from services.connectors import calendar, google_tools
            title = figures.cut(str(content.get('title') or '').strip(), 200)       # released before, as a task's
            if not title:
                raise ToolFailed('A calendar block needs a title.')
            async with _google_problem(ctx, google_tools.SERVICE[tool], NOT_CONNECTED[tool]):
                made = await calendar.add_event(ctx, {**content, 'title': title}, key)
                return ActResult('done', made)
        if tool == 'send_email':
            from services.connectors import gmail, google_tools
            try:
                async with _google_problem(ctx, google_tools.DRAFTS, NOT_CONNECTED[tool]):
                    return ActResult('sent', await gmail.send_mail(ctx, content, key))
            except NotConnected as exc:
                raise ToolFailed(str(exc)) from None        # nothing was asked of Gmail: it was not sent
        raise NotConnected(CANNOT_ACT.get(tool, 'Kalmex cannot do this yet, so nothing was done.'))

    async def lookup(self, tool: str, key: str, ctx: ToolContext) -> ActResult | None:
        if tool == 'send_email':
            from services.connectors import gmail
            found = await gmail.find_sent(ctx, key)
            return ActResult('sent', found) if found else None
        if tool == 'add_calendar_block':
            from services.connectors import calendar, google_tools
            async with _google_problem(ctx, google_tools.SERVICE[tool], NOT_CONNECTED[tool]):
                found = await calendar.find_event(ctx, key)
                if found:
                    return ActResult('done', found)
        return None

    async def save_draft(self, args: dict, ctx: ToolContext) -> dict | None:
        from services.connectors import gmail, google_tools
        if args.get('reply_to'):
            async with _google_problem(ctx, google_tools.DRAFTS, 'Connect Gmail draft access.'):
                return await gmail.save_reply_draft(ctx, args['reply_to'], str(args.get('to') or ''), args['text'])
        return None

    def absent(self, ctx: ToolContext) -> dict[str, str]:
        out = {**NOT_CONNECTED, **CANNOT_ACT, **custom_tools.absent()}
        from services.agent import maps
        if not ctx.conversation_id or not ctx.person_id or not maps.available(ctx.workspace_id):
            out['maps_lookup'] = maps.WORDS['key']
        from functools import cache
        from services.connectors import google_tools, use

        # Only for this inventory. Each service still passes the owner and flag
        # checks before the first read. Executing a tool always checks again.
        services = cache(use.held_services)

        def holds(workspace, provider, service):
            return service in services(workspace, provider)

        reasons = {service: google_tools.allowed(ctx, service, holds)
                   for service in set(google_tools.OWNER_TOOLS.values())}
        for tool, service in {**google_tools.SERVICE, **google_tools.WRITES}.items():
            if reasons[service] is None:
                out.pop(tool, None)
            elif reasons[service] == 'owner_only':
                out[tool] = google_tools.owner_only()
        if ctx.conversation_id:
            out.pop('create_document', None)        # saved with the reply as a result of the chat
        if not _web_search_on(ctx.workspace_id):
            out['web_search'] = SEARCH_OFF
        from services import page_reader
        if not page_reader.switched_on(ctx.workspace_id):
            out['browse_page'] = page_reader.PAGES_OFF
        return out


LIVE = LiveConnectors()


# ------------------------------------------------------------------ Google tools

MAIL_LIMIT = 25
MAIL_BODY_CHARS = 2000


@asynccontextmanager
async def _google_problem(ctx, service, not_connected):
    from services.agent import connection_state
    from services.connectors.base import ConnectorError
    try:
        yield
    except ConnectorError as exc:
        found = connection_state.problem(exc, ctx.workspace_id, service)
        if found is None:
            raise NotConnected(not_connected) from None
        raise ConnectionProblem(*found) from None


def _mail_query(args: dict) -> str:
    parts = [str(args.get('query') or '').strip() or 'in:inbox']
    since = str(args.get('since') or '').strip()[:10]
    if len(since) == 10 and since[4] == '-' and since[7] == '-' and since.replace('-', '').isdigit():
        parts.append('after:' + since.replace('-', '/'))
    if args.get('unread_only'):
        parts.append('is:unread')
    return ' '.join(parts)


def _count(args: dict, default: int) -> int:
    """The count a list read was asked for (tools.COUNT: from the person's request), at least 1; `default` when the
    call gives none."""
    try:
        return max(1, int(args.get('limit') or default))
    except (TypeError, ValueError):
        return max(1, default)


def received_local(m: dict, zone) -> str:
    """When the e-mail arrived, on the business's clock as a plain local date and time with no zone name
    ('9 Dec 2026, 04:40'): from Gmail's own arrival time (internalDate), else from the date header. The model never
    converts a header itself. '' when neither can be read."""
    from datetime import datetime, timezone
    from email.utils import parsedate_to_datetime
    from zoneinfo import ZoneInfo
    try:
        at = datetime.fromtimestamp(int(m.get('internal_ms')) / 1000, timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        try:
            at = parsedate_to_datetime(str(m.get('date') or ''))
        except (TypeError, ValueError, IndexError):
            return ''
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
    months = ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec')
    try:
        at = at.astimezone(ZoneInfo(str(zone or 'UTC')))
    except Exception:  # noqa: BLE001 - an unknown zone name: the business's UTC fallback
        at = at.astimezone(timezone.utc)
    return f'{at.day} {months[at.month - 1]} {at.year}, {at:%H:%M}'


def _mail_view(m: dict, body_chars=MAIL_BODY_CHARS, zone=None) -> dict:
    view = {k: m.get(k) for k in ('id', 'thread_id', 'mailbox', 'from', 'to', 'cc', 'subject', 'snippet',
                                     'rfc_message_id', 'references', 'attachments') if m.get(k)}
    received = received_local(m, zone)
    if received:
        view['received'] = received       # the raw date header is never sent: the business's clock only
    body = str(m.get('body') or '')
    if body:
        view['body'] = body[:body_chars] + (' [cut]' if len(body) > body_chars else '')
    return view


async def _google_call(tool: str, args: dict, ctx: ToolContext) -> dict:
    from services.connectors import calendar, gmail, google_tools
    async with _google_problem(ctx, google_tools.SERVICE[tool], NOT_CONNECTED[tool]):
        if tool == 'get_calendar':
            got = await calendar.events(ctx, args.get('start'), args.get('end'))
            # the count the request asked for: the first ones, earliest first
            return {**got, 'events': got['events'][:_count(args, len(got['events']) or 1)]}
        if tool == 'get_free_busy':
            return await calendar.free_busy(ctx, args.get('person'), args.get('start'), args.get('end'))
        if tool == 'read_email':
            mid = str(args.get('id') or '').strip()
            if not mid:
                raise ToolFailed('An e-mail id is needed.')
            got = await gmail.read(ctx, mid)
            if not got:
                return {'found': False, 'id': mid}
            message = _mail_view(got, zone=getattr(ctx, 'timezone', None))
            if got.get('content_in_pictures'):
                message['content_in_pictures'] = got['content_in_pictures']
            if got.get('pictures'):
                # S18.376: one mail the person asked about: its pictures are read now (remote ones fetched only here)
                message['pictures'] = await gmail.read_pictures(ctx, mid, got)
                if any('not_read' in p for p in message['pictures']):
                    message['pictures_note'] = gmail.PICTURES['not_read']
            return {'message': message}
        if tool != 'search_email':
            raise NotConnected(NOT_CONNECTED.get(tool, 'Kalmex cannot read this yet.'))
        query = _mail_query(args)
        box = {'mailbox': args['mailbox']} if str(args.get('mailbox') or '').strip() else {}
        got = await gmail.search(ctx, query, min(_count(args, 10), MAIL_LIMIT), **box)
    from services.site_record import RESULT_CHARS
    out = {'query': query, 'messages': []}
    body_chars = min(MAIL_BODY_CHARS, 4000 // max(len(got), 1))
    used = len(json.dumps(out, ensure_ascii=False))
    for message in got:
        entry = _mail_view(message, body_chars, getattr(ctx, 'timezone', None))
        used += len(json.dumps(entry, ensure_ascii=False)) + 2
        if used > RESULT_CHARS - 900:
            out['complete'] = False
            out['more_results'] = len(got) - len(out['messages'])
            break
        out['messages'].append(entry)
    if got.failed:
        out['complete'] = False
        out['not_read'] = (f'{got.failed} of {got.asked} messages could not be read just now, so this list is not '
                           'complete. A message not read is not a message that is missing.')
    return out


def _document(ctx: ToolContext, args: dict) -> dict:
    """A document made in the chat (a report, a plan, a comparison) is a result of the thread: it is
    saved with the reply, once the reply has passed its checks, and it shows
    in the chat's history, where it can be reopened. A conversation outside a chat keeps nothing."""
    # kept as released text: what was judged with the work's scope here is saved as it is, never judged again
    title = ReleasedText(str(args.get('title') or '').strip()[:300])
    content = ReleasedText(str(args.get('content') or '').strip())
    if not title or not content:
        raise ToolFailed('A document needs a title and its content.')
    if not ctx.conversation_id:
        raise NotConnected(NOT_CONNECTED['create_document'])
    if args.get('add_to_end') is True:
        # the next part of a long text: it goes to the end of the document of this title this work already made, so the
        # person gets one document with one version, never one per part
        from services.brain.words import words
        mine = next((d for d in ctx.made if str(d['title']).strip().casefold() == str(title).casefold()), None)
        if mine is None:
            refused = ToolFailed(words('work.document.no_first_part'))
            refused.fixed = True
            raise refused
        mine['content'] = ReleasedText(str(mine['content']).rstrip() + '\n\n' + str(content))
        return _document_state(mine, 'part_added')
    ctx.made.append({'title': title, 'content': content, 'format': str(args.get('format') or '')[:40]})
    return _document_state(ctx.made[-1], 'saved_with_the_reply')


_HEADING = re.compile(r'^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$', re.M)


def _document_state(doc: dict, status: str) -> dict:
    """What the model is told after each part: the title, the words so far and the last heading."""
    text = str(doc['content'])
    headings = _HEADING.findall(text)
    out = {'status': status, 'title': doc['title'], 'words_so_far': len(text.split()),
           'where': "this chat's saved results (History), where it can be reopened"}
    if headings:
        out['last_heading'] = headings[-1][:200]
    return out


def _profile(ctx: ToolContext, *, registered: bool = False) -> dict:
    """get_business_profile: the business's own facts from the tool context's business context (S18 -
    BUSINESS-READ-DESIGN 3.2), the same read the conversation and the work were given. A fact never set is None and
    named in `not_set`; a context that could not be read is said so (`unavailable`), never the defaults."""
    b = ctx.business
    if b is None or b.unavailable or (registered and b.registered is None):
        return {'name': None, 'timezone': None, 'language': None, 'currency': None, 'country': None,
                'operating_city': None, 'operating_country': None, 'unavailable': True}
    out = {'name': b.name, 'timezone': b.time_zone, 'language': b.language, 'currency': b.currency,
           'country': b.country, 'operating_city': b.city, 'operating_country': b.country}
    # who the business is: the same identity the business block carries
    from services.business_context import IDENTITY
    for key, value in b.for_block().items():
        if key in IDENTITY:
            out[key] = value
    if b.not_set:
        out['not_set'] = list(b.not_set)
    if registered:
        out['registered'] = b.registered
        for key, value in b.registered.items():
            if value is None:
                out.setdefault('not_set', []).append(key)
            elif isinstance(value, dict):
                for part, text in value.items():
                    if text is None:
                        out.setdefault('not_set', []).append(f'{key}.{part}')
    return out


def _crm(ctx: ToolContext, query: str) -> dict:
    """The business's own customers, found by the one customers service with the person's own token (the row rules
    decide). At most a handful of rows for one search, never the whole list; the text of the search never reaches the
    query language (services/customers)."""
    from services import customers
    found = customers.find(ctx.client, ctx.workspace_id, query)
    return {**found, 'matches': [{**r, 'notes': str(r.get('notes') or '')[:600]} for r in found['matches']]}


def _save_customer(ctx: ToolContext, content: dict, claim=None) -> dict:
    """Add a customer, or change the one named by `id`, as the approved card says. A phone number or an email a customer
    already holds is not written twice: the answer names that customer (`saved: already_there`)."""
    from services import customers
    fields = {k: content[k] for k in customers.FIELDS if content.get(k) not in (None, '')}
    try:
        if content.get('id'):
            # the card named this customer as it stood then (`version`); one made without it says so by the name
            held = customers.get(ctx.client, ctx.workspace_id, str(content['id']))
            version = content.get('version')
            if version:
                if held['updated_at'] != version and customers.holds(ctx.client, ctx.workspace_id, held, fields):
                    return {'customer_id': held['id'], 'name': held['name'], 'saved': 'changed'}      # written before a server stop
            elif ' '.join(held['name'].casefold().split()) != ' '.join(fields.pop('name').casefold().split()):
                raise ToolFailed('The customer on the card is not the saved one, so nothing was changed.')
            if not fields:
                return {'customer_id': held['id'], 'name': held['name'], 'saved': 'already_there'}
            row = customers.change(ctx.client, ctx.workspace_id, str(content['id']), fields, version, claim=claim)
            return {'customer_id': row['id'], 'name': row['name'], 'saved': 'changed'}
        made = customers.add(ctx.client, ctx.workspace_id, fields, approver=ctx.person_id, claim=claim)
    except customers.Invalid as exc:
        if (exc.field, exc.reason) == ('phone', 'country'):
            raise ToolFailed('The phone number has no country code and this business has no country yet. Give the number '
                             'with its code, like +1, or choose the country in Settings.') from None
        raise ToolFailed(f'The customer was not saved: {customers.why(exc, fields.get(exc.field))}.') from None
    except customers.Changed:
        raise ToolFailed('The customer changed since this card was made, so nothing was changed. Check it and ask again.') from None
    except customers.Missing:
        raise ToolFailed('That customer is not there any more, so nothing was changed.') from None
    except customers.Refused:
        raise ToolFailed('Only an owner or admin can change customers, so nothing was saved.') from None
    if not made['added']:
        row = made['existing']
        return {'customer_id': row['id'], 'name': row['name'], 'saved': 'already_there', 'same': row['same']}
    return {'customer_id': made['customer']['id'], 'name': made['customer']['name'], 'saved': 'added'}


# The task board's own words for a task's status, as the agent should say them. A task made from an approved card
# is stored as 'proposed' (the board's word for "on the board, not started"); read raw, the agent told the owner that
# an approved task was still only proposed (the 40-request check, #26).
TASK_STATUS = {'approved': 'approved to start',
               'in_progress': 'in progress', 'waiting': 'waiting', 'blocked': 'paused', 'done': 'done',
               'dismissed': 'dismissed'}


def _tasks(ctx: ToolContext) -> dict:
    from services.brain.words import words
    statuses = {**TASK_STATUS, 'proposed': words('work.saved.open')}
    rows = (ctx.client.table('tasks').select('id,title,status,due_date,due_time,description,created_at').eq('user_id', ctx.workspace_id)
            .order('created_at', desc=True).order('id').limit(30).execute().data or [])
    return {'tasks': [{**r, 'status': statuses.get(str(r.get('status') or ''), r.get('status'))} for r in rows]}


def _create_task(ctx: ToolContext, title: ReleasedText, description: ReleasedText, due: str | None, claim=None) -> dict:
    from services.brain.words import words
    if not ctx.person_id:
        raise ToolFailed(words('work.saved.person_required'))
    row = {'user_id': ctx.workspace_id, 'title': title, 'status': 'proposed',
           'created_by': ctx.person_id, 'agent': 'kalmex', 'description': description}
    if due:
        row['due_date'] = str(due)[:10]
        if len(str(due)) > 10:
            from services import locale_format as lf
            from services.workspace_settings import Settings
            settings = Settings(timezone=getattr(ctx, 'timezone', None) or lf.zone_name())
            local = lf.to_local(lf.stored_instant(due, settings), settings)
            if local:
                row.update(due_date=local.date().isoformat(), due_time=local.strftime('%H:%M'))
    if claim:
        row['write_claim'] = claim
    data = ctx.client.table('tasks').insert(row).execute().data or []
    # A due time places the task in its week. Core 0 sends no reminders.
    if not data:
        return {'task_id': None}
    stored = data[0]
    return {'task_id': stored['id'], 'title': stored.get('title'), 'due_day': stored.get('due_date'),
            'reminder': False, 'note': words('work.saved.task_note', where=words('work.where.create_task'))}


def _web_search_on(workspace_id: str) -> bool:
    try:
        from services.feature_flags import flag_on
        return bool(flag_on('agent_web_search', workspace_id))
    except Exception:  # noqa: BLE001
        return False


def _search_args(args: dict) -> dict:
    options = {'query': str(args.get('query') or '')}
    if args.get('place') is not None:
        options['place'] = args['place']
    return options


def owns_attachment_chat(ctx: ToolContext) -> bool:
    from services.background.job_client import WorkspaceBoundClient

    client = ctx.require_client()
    if not ctx.person_id or not ctx.conversation_id:
        return False
    own = (client.table('kalmex_chat_directory').select('id').eq('id', ctx.conversation_id)
           .eq('user_id', ctx.workspace_id).eq('author_id', ctx.person_id).limit(1).execute().data)
    if not own or not isinstance(client, WorkspaceBoundClient):
        return bool(own)
    member = (client.table('workspace_members').select('user_id').eq('workspace_id', ctx.workspace_id)
              .eq('user_id', ctx.person_id).limit(1).execute().data)
    hidden = (client.table('kalmex_chat_trash').select('chat_id').eq('user_id', ctx.workspace_id)
              .eq('chat_id', ctx.conversation_id).limit(1).execute().data)
    return bool(member) and not hidden


def _source_row(ctx: ToolContext, sid: str) -> dict:
    from services.agent.work_read import WORDS

    client = ctx.require_client()
    if not owns_attachment_chat(ctx):
        raise ToolFailed(WORDS['file_not_attached'])
    rows = (client.table('kalmex_conversation_sources').select('*').eq('id', sid).eq('user_id', ctx.workspace_id)
            .eq('conversation_id', ctx.conversation_id).is_('deleted_at', 'null').execute().data or [])
    if not rows or (rows[0].get('mime') == 'text/csv' and not rows[0].get('request_ids')):
        raise ToolFailed(WORDS['file_not_attached'])
    return rows[0]


def _attached_text(ctx: ToolContext, sid: str):
    from services.agent.source_text import extracted

    row = _source_row(ctx, sid)
    if str(row.get('mime') or '').startswith('image/'):
        raise ToolFailed('this file is a picture')
    result = extracted(row)
    if not result.text and not result.csv_info:
        raise ToolFailed('the file has no readable text yet')
    return result


async def _attached_image(ctx: ToolContext, sid: str):
    from services.agent.source_text import picture
    from services.agent.source_transcription import RULE
    from services.source_validation import digest, validate
    from services.storage_bucket import BUCKET

    client = ctx.require_client()
    row = await asyncio.to_thread(_source_row, ctx, sid)
    if not str(row.get('mime') or '').startswith('image/'):
        raise ToolFailed('this file is not a picture')
    data = await asyncio.to_thread(lambda: client.storage.from_(BUCKET).download(
        'sources/' + ctx.workspace_id + '/' + row['sha256']))
    try:
        if digest(data) != row['sha256'] or row['mime'] not in RULE['image_types'] or validate(data) != row['mime']:
            raise ValueError
    except (OSError, ValueError):
        raise ToolFailed(RULE['invalid_picture']) from None
    result = await picture(ctx, id=sid, label=row['name'], kind='photo', mime=row['mime'],
                           data=data, attachment=sid)
    await asyncio.to_thread(_source_row, ctx, sid)
    return result
