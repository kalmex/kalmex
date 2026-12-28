"""Read connected Gmail accounts and save replies from the checked draft door."""

import asyncio
import base64
import hashlib
import html
import json
import logging
import re
import time
import unicodedata
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from services.mail_people import getaddresses
from pathlib import Path
from urllib.parse import urljoin

import httpx

from services import apart
from services.agent.connectors import ToolFailed
from services.connectors import google_tools as tools, store, use
from services.connectors.base import ConnectorError, NotConnected
from services.connectors.google import REFUSAL_DETAIL, endpoints
from services.provider_http import tls

logger = logging.getLogger(__name__)
_MARK = 'X-Kalmex-Draft'
PICTURES = json.loads(Path(__file__).with_name('mail_pictures.json').read_text(encoding='utf-8'))
_TRACKING = re.compile(r'(?<![a-z0-9])(?:' + '|'.join(re.escape(w) for w in PICTURES['skip_in_address']) + r')(?![a-z0-9])')
HTML = 1_000_000                     # characters of a mail's HTML its text is looked for in
_URL = re.compile(r'https?://\S+|www\.\S+')


class MailList(list):
    """A list with counts of messages Gmail listed but could not return."""

    def __init__(self, items=(), *, asked=0, failed=0, answers=()):
        super().__init__(items)
        self.asked, self.failed, self.answers = asked, failed, tuple(answers)


def kept(text) -> str:
    """A sender's text as a database keeps it: without NUL, and without half of a sign."""
    text = str(text or '').replace('\0', '')
    try:
        text.encode('utf-8')
        return text
    except UnicodeEncodeError:
        return text.encode('utf-16', 'surrogatepass').decode('utf-16', 'replace')


def _headers(message):
    return {h['name'].lower(): kept(h['value']) for h in message.get('payload', {}).get('headers') or ()}


DEEP = 40                            # parts inside parts of one mail


def _attachments(payload, depth=0):
    for part in (payload.get('parts') or ()) if depth < DEEP else ():
        name = part.get('filename')
        if name:
            yield {'name': name, 'type': part.get('mimeType'), 'size': (part.get('body') or {}).get('size')}
        yield from _attachments(part, depth + 1)


def _view(message, row):
    headers = _headers(message)
    mid = message['id']
    return {
        'id': tools.qualify(row['id'], mid),
        'thread_id': tools.qualify(row['id'], message.get('threadId') or mid),
        'mailbox': store.called(row),
        'label_ids': message.get('labelIds') or [],
        'from': headers.get('from', ''),
        'to': headers.get('to', ''),
        'cc': headers.get('cc', ''),
        'date': headers.get('date', ''),
        'internal_ms': message.get('internalDate', ''),
        'subject': headers.get('subject', '(no subject)'),
        'rfc_message_id': headers.get('message-id', ''),
        'references': headers.get('references', ''),
        'snippet': kept(message.get('snippet', '')),
        'body': _plain_text(message.get('payload', {})),
        'attachments': list(_attachments(message.get('payload') or {})),
    }


async def _search_box(client, ctx, row, query, limit, slots, whole=True):
    api = endpoints().gmail
    box = await tools.GoogleRequest(ctx, row, 'mail').open()
    ids, page = [], None
    while len(ids) < limit:
        params = {'q': query, 'maxResults': min(100, limit - len(ids))}
        if page:
            params['pageToken'] = page
        response = await box.checked(client, 'GET', f'{api}/messages', 'the list of messages', params=params)
        body = response.json()
        ids.extend(item['id'] for item in body.get('messages') or ())
        page = body.get('nextPageToken')
        if not page:
            break

    async def fetch(mid):
        async with slots:
            try:
                return await box.request(client, 'GET', f'{api}/messages/{tools.path_id(mid)}',
                                         params={'format': 'full'} if whole else {
                                             'format': 'metadata', 'metadataHeaders': ['From', 'To', 'Subject', 'Date']})
            except httpx.HTTPError:
                return None

    responses = []
    for offset in range(0, len(ids), 5):
        responses.extend(await _gather(fetch(mid) for mid in ids[offset:offset + 5]))
    seen, failed, codes = [], [], []
    for response in responses:
        if response is None or response.status_code not in (200, 404):
            failed.append(response)
            codes.append(response.status_code if response is not None else 'no answer')
        elif response.status_code == 200:
            try:
                seen.append(await asyncio.to_thread(lambda r=response: _view(r.json(), row)))
            except Exception as exc:  # noqa: BLE001 - a stranger wrote this mail: one that can not be read costs only itself
                logger.warning('a mail could not be taken apart (%s)', type(exc).__name__)
                failed.append(None)
                codes.append('a mail that can not be read')
    if failed and not seen:
        await box.fail(failed[-1], f'{len(failed)} of {len(ids)} messages')
    if failed:
        detail = ', '.join(sorted({str(code) for code in codes}))
        use.partial(row, service='mail', read=len(seen), asked=len(ids), detail=f'Gmail answered {detail}')
        logger.warning('Gmail could not read %s of %s messages', len(failed), len(ids))
    return MailList(seen, asked=len(ids), failed=len(failed), answers=codes)


async def _gather(calls):
    results = await asyncio.gather(*calls, return_exceptions=True)
    for result in results:
        if isinstance(result, BaseException):
            raise result
    return results


async def search(ctx, query: str, limit: int, mailbox: str | None = None, *, whole: bool = True) -> MailList:
    """The newest `limit` mails of a Gmail search. `whole=False`: who, what about and when, without their text."""
    rows = await asyncio.to_thread(tools.connections, ctx, 'mail')
    wanted = str(mailbox or '').strip().lower()
    if wanted:
        # by its address, or by the saved name an older account still has
        chosen = [row for row in rows if wanted in (store.called(row).lower(), str(row.get('label') or '').strip().lower())]
        if not chosen:
            names = ', '.join(filter(None, map(store.called, rows))) or 'none'
            raise ToolFailed(f'No connected mailbox is called {str(mailbox).strip()}. Connected: {names}.')
        rows = chosen
    slots = asyncio.Semaphore(5)
    async with httpx.AsyncClient(verify=tls(), timeout=12) as client:
        results = await _gather(_search_box(client, ctx, row, query, limit, slots, whole) for row in rows)
    items = [message for result in results for message in result]
    items.sort(key=lambda message: str(message['internal_ms']).zfill(24), reverse=True)
    return MailList(items[:limit], asked=sum(r.asked for r in results), failed=sum(r.failed for r in results),
                    answers=[code for result in results for code in result.answers])


async def unread(ctx) -> list[dict]:
    """How many conversations each mailbox's inbox holds, and in how many of them something is unread: Gmail's own numbers, the ones its
    screen shows."""
    rows = await asyncio.to_thread(tools.connections, ctx, 'mail')

    async def of(client, row):
        box = await tools.GoogleRequest(ctx, row, 'mail').open()
        got = await box.checked(client, 'GET', f'{endpoints().gmail}/labels/INBOX', 'the number of unread messages')
        got = got.json()
        return {'mailbox': store.called(row), 'unread': int(got.get('threadsUnread') or 0), 'all': int(got.get('threadsTotal') or 0)}
    async with httpx.AsyncClient(verify=tls(), timeout=12) as client:
        return await _gather(of(client, row) for row in rows)


# ------------------------------------------------------------------ the mails nobody answered (the Command deck)
#
# What Gmail counts (its quota page, read 26 Dec 2026; a person has 6,000 units a minute): a list 5, a conversation's
# headers 40 (with its text 120). A look at a full mailbox: three lists and 50 conversations, 2,015 units, until all are
# read. After that three lists, 15 units, and 40 for each conversation where a mail came or went since.

DAYS = 'newer_than:14d'
# Gmail's own sorting. A mailbox without its tabs has none of these labels: nothing is left out then, and the headers decide
NO_TABS = '-category:promotions -category:social -category:forums -category:updates'
LOOK = 50                            # conversations one look reads
LISTED = 20                          # pages of 500 mails of one list
HEAD = ('From', 'Subject', 'Message-ID', 'Reply-To', 'Return-Path', 'Auto-Submitted', 'Precedence', 'List-Unsubscribe',
        'List-Id', 'X-Auto-Response-Suppress', 'Feedback-ID')


# an address that says itself that nobody reads it: noreply@, no-reply+4711@, do-not-reply.billing@
_NO_REPLY = re.compile(r'(?:no|do[-_.]?not)[-_.]?reply(?![a-z])', re.I)


def _nobody(header: str) -> bool:
    """Whether every address of this header says that nobody reads it."""
    names = [address.strip().rpartition('@')[0] for _, address in getaddresses([header]) if '@' in address]
    return bool(names) and all(_NO_REPLY.match(name) for name in names)


def automatic(headers: dict, own: str = '') -> bool:
    """A mail a program sent, by what its own headers say (RFC 3834, RFC 2919, RFC 2369), never by the words in it. `own`: the
    mailbox's address. A list of its own domain is how a business shares an address like info@ (Google Groups)."""
    said = headers.get('auto-submitted', '').partition(';')[0].strip().lower()
    shared = '@' in own and headers.get('list-id', '').strip().lower().endswith(f".{own.rpartition('@')[2].lower()}>")
    return bool((said and said != 'no') or headers.get('precedence', '').strip().lower() in ('bulk', 'junk')
                or not shared and (headers.get('list-unsubscribe') or headers.get('list-id')
                                   or headers.get('precedence', '').strip().lower() == 'list')
                or headers.get('return-path', '').strip() == '<>'                        # nobody takes an answer there
                or 'all' in headers.get('x-auto-response-suppress', '').lower()
                or _nobody(headers.get('reply-to') or headers.get('from', ''))
                # a sending service's own mark. One that names whom to answer carries somebody's words: a form of a website
                or (headers.get('feedback-id') and not headers.get('reply-to')))


def _state(thread: dict, own: str) -> dict:
    """What a conversation looks like now: its newest mail, and whether it waits for an answer."""
    messages = [m for m in thread.get('messages') or () if not {'DRAFT', 'TRASH', 'SPAM'} & set(m.get('labelIds') or ())]
    if not messages:
        return {'open': False}
    messages.sort(key=lambda m: int(m.get('internalDate') or 0))
    last = messages[-1]
    received = next((m for m in reversed(messages) if 'SENT' not in (m.get('labelIds') or ())), None)
    asked = _headers(received).get('message-id', '')[:300] if received else ''       # the same mail in another mailbox here
    if last is not received:
        return {'open': False, 'answered': asked}
    headers = _headers(last)
    if automatic(headers, own):
        return {'open': False}
    name, address = getaddresses([headers.get('from', '')])[0]
    return {'open': True, 'asked': asked, 'mail': last['id'], 'address': address.strip().lower()[:320],
            'from': (' '.join(name.split()) or address)[:120], 'subject': ' '.join(headers.get('subject', '').split())[:200],
            'snippet': ' '.join(html.unescape(kept(last.get('snippet'))).split())[:200], 'at': int(last['internalDate']) // 1000}


async def _listed(client, box, query) -> tuple[dict, bool]:
    """({conversation: its newest mail in this list}, the newest first; whether there are more than it holds)."""
    out, page = {}, None
    for _ in range(LISTED):
        response = await box.checked(client, 'GET', f'{endpoints().gmail}/messages', 'the list of messages', params={
            'q': query, 'maxResults': 500, **({'pageToken': page} if page else {})})
        body = response.json()
        for item in body.get('messages') or ():
            out.setdefault(str(item['threadId']), str(item['id']))
        page = body.get('nextPageToken')
        if not page:
            break
    return out, bool(page)


async def unanswered(ctx, row, known: list, seconds: float) -> dict:
    """The conversations of one inbox in the last 14 days, each with its newest mail: {rows, unread, more, units}. `known`:
    the rows of the look before. Only a conversation that changed since is read again, the longest waiting first. `more`: some
    were not read yet, for there are too many for one look or the `seconds` ran out; what was read by then is kept."""
    until = time.monotonic() + seconds
    box = await tools.GoogleRequest(ctx, row, 'mail', background=True).open()
    slots = asyncio.Semaphore(5)
    async with httpx.AsyncClient(verify=tls(), timeout=12) as client:
        (inbox, cut), (sent, _), (unread, _) = await _gather(_listed(client, box, query) for query in (
            f'in:inbox {DAYS} {NO_TABS}', f'in:sent {DAYS}', f'in:inbox is:unread {DAYS} {NO_TABS}'))
        seen = {thread: f'{mail}:{sent.get(thread, "")}' for thread, mail in inbox.items()}
        rows = {r['thread']: r for r in known if seen.get(r['thread']) == r['seen']}
        todo = [thread for thread in reversed(inbox) if thread not in rows]

        async def look(thread):
            async with slots:
                try:
                    return await box.request(client, 'GET', f'{endpoints().gmail}/threads/{tools.path_id(thread)}',
                                             params={'format': 'metadata', 'metadataHeaders': list(HEAD)})
                except httpx.HTTPError:
                    return None
        reading, failed, ended = {asyncio.create_task(look(thread)): thread for thread in todo[:LOOK]}, [], set()
        try:
            if reading:
                ended, _ = await asyncio.wait(reading, timeout=max(0.0, until - time.monotonic()))
        finally:
            for task in reading:
                task.cancel()                               # one that has ended keeps its answer
            await asyncio.gather(*reading, return_exceptions=True)
        for task, thread in reading.items():
            if task not in ended:
                continue
            response = task.result()                        # access that was lost is raised here
            if response is None or response.status_code not in (200, 404):
                failed.append(response)
                continue
            try:
                state = _state(response.json(), store.called(row)) if response.status_code == 200 else {'open': False}
            except Exception as exc:  # noqa: BLE001 - a stranger wrote this mail: one that can not be read costs only itself
                logger.warning('a conversation could not be taken apart (%s)', type(exc).__name__)
                state = {'open': False}
            rows[thread] = {'thread': thread, 'seen': seen[thread], **state}
    if failed and len(failed) == len(ended):
        await box.fail(failed[-1], f'{len(failed)} conversations')
    return {'rows': [rows[thread] for thread in inbox if thread in rows], 'unread': len(unread),
            'more': cut or len(ended) - len(failed) < len(todo), 'units': 15 + 40 * len(reading)}


async def _read(ctx, qualified_id, client):
    await asyncio.to_thread(tools.require, ctx, 'mail')
    row, mid = await asyncio.to_thread(tools.parse, qualified_id, ctx)
    box = await tools.GoogleRequest(ctx, row, 'mail').open()
    url = f'{endpoints().gmail}/messages/{tools.path_id(mid)}'
    response = await box.checked(client, 'GET', url, 'the message', params={'format': 'full'}, accept=(200, 404))
    return row, response.json() if response.status_code == 200 else {}


async def read(ctx, qualified_id: str) -> dict:
    async with httpx.AsyncClient(verify=tls(), timeout=12) as client:
        row, message = await _read(ctx, qualified_id, client)
    if not message:
        return {}
    view = _view(message, row)
    # S18.376: the pictures the mail holds, listed beside its text. Nothing is fetched here: a search or a list never
    # reaches this function, and a remote picture is fetched only by `read_pictures`, for the one mail asked about
    payload = message.get('payload') or {}
    html = _walk(payload, 'text/html')
    parts = _picture_parts(payload)
    try:
        remote = await apart.run(_remote_pictures, html, set(_content_ids(parts)), size=html)
    except ToolFailed:                    # its text stands; only its pictures from elsewhere stay unnamed
        remote = []
    view['_picture_parts'], view['_remote_pictures'] = parts, remote
    view['pictures'] = [{'kind': p['kind'], 'name': p['name'], 'type': p['type']} for p in parts] + [
        {'kind': 'remote', 'alt': r['alt'], 'address': r['address']} for r in remote]
    if view['pictures'] and _meaningful(view['body']) < PICTURES['empty_chars']:
        view['content_in_pictures'] = PICTURES['content_in_pictures']
    return view


async def reply_context(ctx, qualified_id: str) -> dict:
    async with httpx.AsyncClient(verify=tls(), timeout=12) as client:
        row, message = await _read(ctx, qualified_id, client)
    if not message:
        raise ToolFailed('The e-mail this draft answers could not be found.')
    headers = _headers(message)
    return {'row': row, 'thread_id': message.get('threadId'), 'rfc_message_id': headers.get('message-id'),
            'references': headers.get('references', ''), 'subject': headers.get('subject', ''),
            'from': headers.get('from', ''), 'reply_to': headers.get('reply-to', ''), 'to': headers.get('to', ''),
            'cc': headers.get('cc', ''), 'sent': 'SENT' in (message.get('labelIds') or ())}


def _digest(message):
    values = [str(message['To']), str(message['Subject']), message.get_content().replace('\r\n', '\n')]
    return hashlib.sha256(json.dumps(values, ensure_ascii=False).encode()).hexdigest()


def _owned_draft(raw):
    try:
        data = base64.urlsafe_b64decode(raw + '===')
        message = BytesParser(policy=policy.default).parsebytes(data)
        if (message.defects or message.get_content_type() != 'text/plain' or message.get_filename()
                or message.get('Cc') or message.get('Bcc')
                or any(len(message.get_all(name, ())) != 1 for name in (_MARK, 'To', 'Subject'))):
            return False
        return str(message[_MARK]).strip() == _digest(message)      # Python before 3.12.4 keeps the space of a folded header
    except (ValueError, LookupError, TypeError, UnicodeError, RecursionError):
        return False


def _reply(context, to, text, question):
    message_id = str(context['rfc_message_id'] or '').strip()
    if not context['thread_id'] or not re.fullmatch(r'<[^\s<>]+>', message_id):
        raise ToolFailed('The e-mail has no reply address in its thread.')
    message = EmailMessage(policy=policy.SMTP)
    try:
        original = context['reply_to'] or context['from']
        requested = [address for _, address in getaddresses([to]) if '@' in address]
        if requested and any(address.lower() not in question.lower()
                             and address.lower() not in {a.lower() for _, a in getaddresses([original])}
                             for address in requested):
            raise ToolFailed('A different reply address needs to be given by the person asking.')
        message['To'] = to if requested else original
        if not message['To'].addresses or message['To'].defects:
            raise ValueError()
        subject = context['subject']
        message['Subject'] = subject if subject.lower().startswith('re:') else f'Re: {subject}'
        message['In-Reply-To'] = message_id
        refs = re.findall(r'<[^\s<>]+>', context['references'])
        message['References'] = ' '.join([r for r in refs if r != message_id] + [message_id])
        message.set_content(text)
        message[_MARK] = _digest(message)
    except (ValueError, TypeError, RecursionError):
        raise ToolFailed('The e-mail reply headers could not be prepared.') from None
    return message


async def _drafts_in_thread(box, client, url, thread):
    page = None
    while True:
        params = {'maxResults': 100}
        if page:
            params['pageToken'] = page
        listed = await box.checked(client, 'GET', url, 'the list of drafts', params=params)
        data = listed.json()
        for draft in data.get('drafts') or ():
            if (draft.get('message') or {}).get('threadId') == thread:
                yield tools.path_id(draft['id'])
        page = data.get('nextPageToken')
        if not page:
            return


async def _draft_raw(box, client, url, draft_id):
    response = await box.checked(client, 'GET', f'{url}/{draft_id}', 'a draft in the thread',
                                 params={'format': 'raw'}, accept=(200, 404))
    if response.status_code == 404:
        return None
    return (response.json().get('message') or {}).get('raw') or ''


async def save_reply_draft(ctx, reply_to: str, to: str, text: str) -> dict | None:
    reason = await asyncio.to_thread(tools.allowed, ctx, tools.DRAFTS)
    if reason == 'not_connected':
        return None
    if reason:
        raise ToolFailed(tools.owner_only())
    row, _ = await asyncio.to_thread(tools.parse, reply_to, ctx)
    if tools.DRAFTS not in (row.get('services') or ()):
        return None
    context = await reply_context(ctx, reply_to)
    if tools.DRAFTS not in (context['row'].get('services') or ()):
        raise NotConnected('google', tools.DRAFTS)
    message = _reply(context, to, text, ctx.question or '')
    thread = context['thread_id']
    box = await tools.GoogleRequest(ctx, context['row'], tools.DRAFTS).open()
    body = {'message': {'threadId': thread, 'raw': base64.urlsafe_b64encode(message.as_bytes()).decode('ascii')}}
    url = f'{endpoints().gmail}/drafts'
    beside_edit, unchanged, original_raw = False, None, None
    async with httpx.AsyncClient(verify=tls(), timeout=12) as client:
        async for draft_id in _drafts_in_thread(box, client, url, thread):
            raw = await _draft_raw(box, client, url, draft_id)
            if raw is None:
                continue
            if raw and _owned_draft(raw):
                if unchanged is None:
                    unchanged, original_raw = draft_id, raw
            else:
                beside_edit = True
        if unchanged:
            # A person can edit while the other drafts in the thread are being checked.
            current_raw = await _draft_raw(box, client, url, unchanged)
            if current_raw != original_raw:
                beside_edit = beside_edit or current_raw is not None
                unchanged = None
        # "saved beside" only when the new draft really goes beside one: an update of Kalmex's own draft is no beside
        beside_edit = beside_edit and not unchanged
        dest = f'{url}/{unchanged}' if unchanged else url
        saved = await box.checked(client, 'PUT' if unchanged else 'POST', dest, 'saving the reply draft',
                                  json=body, accept=(200, 201))
    saved_draft = saved.json()
    if not saved_draft.get('id') or (saved_draft.get('message') or {}).get('threadId') != thread:
        raise ToolFailed('Gmail did not confirm the reply draft in the requested thread.')
    return {'mailbox': store.called(row), 'thread_id': tools.qualify(row['id'], thread),
            'beside_edit': beside_edit}



# ------------------------------------------------------------------ sending

SENT_MARK = 'X-Kalmex-Action'
SEND_WAIT = 25                       # seconds Gmail is given to answer a send
SENT_LOOK = {'q': 'in:sent newer_than:2d', 'maxResults': 25}
_CONTROL = re.compile(r'[\x00-\x1f\x7f\u2028\u2029]')


class NoAnswer(Exception):
    """Gmail was asked to send and the answer never came (a lost line, a time-out, a 5xx): not failed, not sent,
    never sent again by itself; `reason` is what the receipt says."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _one_line(value, what: str) -> str:
    """A header value as one plain line: a line break or any control character (header injection) is refused."""
    text = str(value if value is not None else '')
    if _CONTROL.search(text):
        raise ToolFailed(f'The {what} holds a line break or a control character, so nothing was sent.')
    return text.strip()


def _addresses(values, what: str) -> list[str]:
    """Each recipient as one bare, normalised e-mail address (never a name), without repeats."""
    from services.agent import recipients as recipients_mod
    out: list[str] = []
    for value in values or ():
        text = _one_line(value, what)
        if not text:
            continue
        address = recipients_mod.email_of(text)
        if not address or not address.isascii():
            raise ToolFailed(f'"{text}" is not an e-mail address the {what} can use. An e-mail goes to addresses, '
                             'never to a name alone.')
        if address not in out:
            out.append(address)
    return out


def _mailbox_of(ctx, rows: list[dict], name: str = '') -> dict | None:
    """The connected mailbox a new e-mail goes from: the one `name` says, exactly, else the first connected. A name that
    is no connected mailbox is refused with the ones there are: another mailbox never takes its place."""
    if not name:
        return tools.write_to(rows, tools.DRAFTS)
    held = tools.read_from(rows, tools.DRAFTS)
    named = [r for r in held if store.called(r).lower() == name.lower()]
    if held and not named:
        raise ToolFailed(f'{name} is not a mailbox Kalmex can send from. It can send from: '
                         + ', '.join(sorted({store.called(r) for r in held}, key=str.lower)) + '.')
    return tools.write_to(named, tools.DRAFTS)


async def prepare_mail(ctx, args: dict) -> dict:
    """What a send is, as the person will see it on its card, before any card is opened: the mailbox it goes
    from, the addresses it goes to (with none given, the sender of the e-mail it answers) and the subject. Reads the
    e-mail it answers; writes nothing. `trusted`: the addresses of that e-mail's own headers, which the recipient rule
    accepts without the person's words (the same rule the reply draft has)."""
    reason = await asyncio.to_thread(tools.allowed, ctx, tools.DRAFTS)
    if reason == 'owner_only':
        raise ToolFailed(tools.owner_only())
    if reason:
        raise NotConnected('google', tools.DRAFTS)
    to = _addresses(args.get('to') or (), 'recipient')
    cc = _addresses(args.get('cc') or (), 'copy recipient')
    subject = _one_line(args.get('subject'), 'subject')
    sender_box = _one_line(args.get('from'), 'sender')
    reply_to = str(args.get('reply_to') or '').strip()
    trusted: list[str] = []
    default = ''
    if reply_to:
        row, _ = await asyncio.to_thread(tools.parse, reply_to, ctx)
        if tools.DRAFTS not in (row.get('services') or ()):
            raise NotConnected('google', tools.DRAFTS)
        context = await reply_context(ctx, reply_to)
        own = store.called(row).lower()
        if sender_box and sender_box.lower() != own:
            raise ToolFailed(f'The e-mail it answers is in {store.called(row)}, so the reply can go only from there, not '
                             f'from {sender_box}.')
        for field in ('reply_to', 'from'):
            trusted.extend(a.lower() for _, a in getaddresses([str(context.get(field) or '')]) if '@' in a)
        if not to:
            sender = [a.lower() for _, a in getaddresses([context['reply_to'] or context['from']]) if '@' in a]
            to = [a for a in sender if a != own]
            if not to:        # the mail answered is the business's own: it goes to whom that mail went to
                to = [a.lower() for _, a in getaddresses([str(context.get('to') or '')])
                      if '@' in a and a.lower() != own]
                trusted.extend(to)
        original = _one_line(context['subject'], 'subject of the e-mail it answers')
        default = original if original.lower().startswith('re:') else f'Re: {original}'
        subject = subject or default
    else:
        rows = await asyncio.to_thread(store.rows, ctx.workspace_id, 'google')
        row = _mailbox_of(ctx, rows, sender_box)
        if row is None:
            raise NotConnected('google', tools.DRAFTS)
    if not to:
        raise ToolFailed('An e-mail needs at least one address to go to, and none was given.')
    if not subject:
        raise ToolFailed('A new e-mail needs a subject, and none was given.')
    return {'from': store.called(row), 'to': to, 'cc': cc, 'subject': subject, 'default_subject': default,
            'trusted': sorted(set(trusted)), 'reply_to': reply_to}


RIGHT = '\u200f'            # the right-to-left mark: no letter, it only says which side a sign belongs to
_LINK = re.compile(r'https?://[^\s<>"]+[^\s<>".,;:!?)\]]')


def from_right(text) -> bool:
    """Whether a text reads from right to left: its first letter says it."""
    return next((unicodedata.bidirectional(c) in ('R', 'AL') for c in str(text or '') if unicodedata.bidirectional(c) in ('L', 'R', 'AL')), False)


def _sided_subject(subject: str) -> str:
    """A Hebrew or Arabic subject keeps its last sign at its end: without the mark the reader's page puts the question mark before it."""
    ends = subject and unicodedata.bidirectional(subject[-1]) not in ('L', 'R', 'AL', 'EN', 'AN')
    return subject + RIGHT if ends and from_right(subject) else subject


def _sided_html(text: str) -> str:
    """The same words as a page that starts at the right. Plain text can not say its side, so every mail program put them at the left."""
    lines = []
    for line in str(text).replace('\r\n', '\n').rstrip('\n').split('\n'):
        at, out = 0, ''
        for link in _LINK.finditer(line):
            address = html.escape(link.group(0))
            out += html.escape(line[at:link.start()]) + f'<a href="{address}" dir="ltr">{address}</a>'
            at = link.end()
        lines.append(out + html.escape(line[at:]) or '<br>')
    return '<html><body><div dir="rtl" style="text-align: right">' + ''.join(f'<div>{line}</div>' for line in lines) + '</div></body></html>'


def _compose(content: dict, context: dict | None, key: str) -> EmailMessage:
    """The message exactly as the card showed it: its headers and text from the stored content, nothing else. The
    thread headers come from the e-mail it answers, the mark X-Kalmex-Action from the action's own key."""
    message = EmailMessage(policy=policy.SMTP)
    try:
        to = _addresses(re.split(r'\s*,\s*', str(content.get('to') or '')), 'recipient')
        cc = _addresses(re.split(r'\s*,\s*', str(content.get('cc') or '')), 'copy recipient')
        if not to:
            raise ToolFailed('An e-mail needs at least one address to go to.')
        message['From'] = _one_line(content.get('from'), 'sender')
        message['To'] = ', '.join(to)
        if cc:
            message['Cc'] = ', '.join(cc)
        message['Subject'] = _sided_subject(_one_line(content.get('subject'), 'subject'))
        if context:
            message_id = str(context['rfc_message_id'] or '').strip()
            if not re.fullmatch(r'<[^\s<>]+>', message_id):
                raise ToolFailed('The e-mail has no reply address in its thread.')
            message['In-Reply-To'] = message_id
            refs = re.findall(r'<[^\s<>]+>', context['references'])
            message['References'] = ' '.join([r for r in refs if r != message_id] + [message_id])
        message[SENT_MARK] = _one_line(key, 'action key')
        text = str(content.get('text') or '')
        message.set_content(text)
        if from_right(text):                    # the words themselves stay the plain part, by which a draft is known again
            message.add_alternative(_sided_html(text), subtype='html')
    except (ValueError, TypeError, RecursionError):
        raise ToolFailed('The e-mail headers could not be prepared, so nothing was sent.') from None
    return message


def _norm(to, cc, subject, text) -> tuple:
    return (tuple(sorted(a.lower() for a in to)), tuple(sorted(a.lower() for a in cc)), str(subject).replace(RIGHT, '').strip(),
            str(text).replace('\r\n', '\n').rstrip('\n'))


def _parsed(raw: str):
    try:
        message = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(raw + '==='))
        body = message.get_body(('plain',))
        text = body.get_content() if body is not None else ''
        pick = lambda name: [a.addr_spec for h in message.get_all(name, ()) for a in h.addresses]  # noqa: E731
        return message, _norm(pick('To'), pick('Cc'), message['Subject'] or '', text)
    except (ValueError, LookupError, TypeError, UnicodeError, AttributeError, RecursionError):
        return None, None


def _is_mail(message, content, wanted: tuple, files) -> bool:
    """Whether a draft in Gmail is exactly this mail: its people, subject, text and files, and nobody in Bcc."""
    attached = [(part.get_filename(), part.get_content_type(), part.get_payload(decode=True)) for part in message.iter_attachments()]
    return content == wanted and attached == list(files) and not message.get('Bcc')


async def _saved_draft(box, client, saved: str, wanted: tuple, files) -> str | None:
    """The draft Kalmex saved for a new mail, while it still is exactly this mail; one a person changed since is theirs."""
    raw = await _draft_raw(box, client, f'{endpoints().gmail}/drafts', tools.path_id(saved))
    message, content = _parsed(raw) if raw else (None, None)
    return saved if message is not None and _is_mail(message, content, wanted, files) else None


async def _draft_to_send(box, client, thread: str, wanted: tuple, files=()) -> str | None:
    """The Gmail draft of this very mail, when one exists (so sending it leaves no copy behind): the id of a draft in
    the thread whose content is exactly the approved one. None when there is none. A draft of Kalmex's own that a
    person changed in Gmail since (its mark no longer fits its content) while no draft is exactly the approved
    content: ToolFailed, nothing is sent (the person's edit is theirs and the card is no longer the truth)."""
    url = f'{endpoints().gmail}/drafts'
    edited = False
    async for draft_id in _drafts_in_thread(box, client, url, thread):
        raw = await _draft_raw(box, client, url, draft_id)
        if not raw:
            continue
        message, content = _parsed(raw)
        if message is None:
            continue
        if _is_mail(message, content, wanted, files):
            return draft_id
        if message.get(_MARK) is not None and not _owned_draft(raw):
            edited = True
    if edited:
        raise ToolFailed('The draft of this e-mail in Gmail was changed after the card was made, so nothing was sent. '
                         'Ask me to prepare it again and approve the new card.')
    return None


async def _deliver(box, client, raw: str, thread: str | None, draft_id: str | None):
    """THE one call that makes Gmail send (users.messages.send, or users.drafts.send for the draft of this mail). Every
    send of Kalmex passes here, so a test replaces this one function and nothing in a test can reach Google."""
    import os
    from services.connectors.google import REAL
    if endpoints() is REAL and os.getenv('PYTEST_CURRENT_TEST'):
        raise RuntimeError('a test must never send through the real Google')
    api = endpoints().gmail
    body = {'raw': raw, **({'threadId': thread} if thread else {})}
    if draft_id:
        try:
            updated = await box.request(client, 'PUT', f'{api}/drafts/{tools.path_id(draft_id)}',
                                        json={'message': body})
        except httpx.HTTPError:
            raise ToolFailed('Gmail did not confirm the draft update, so nothing was sent.') from None
        if updated.status_code not in (200, 201):
            raise ToolFailed('Gmail refused the draft update, so nothing was sent.')
        return await box.request(client, 'POST', f'{api}/drafts/send', json={'id': draft_id}, retry_auth=False)
    return await box.request(client, 'POST', f'{api}/messages/send', json=body, retry_auth=False)


def _answer(row, message: dict, content: dict, found: bool = False) -> dict:
    thread = message.get('threadId') or ''
    millis = str(message.get('internalDate') or '')
    if not millis.isdigit():
        import time
        millis = str(int(time.time() * 1000))
    return {'status': 'sent', 'sent': True, 'id': tools.qualify(row['id'], str(message.get('id') or '')),
            'thread_id': tools.qualify(row['id'], thread) if thread else '', 'mailbox': store.called(row),
            'to': str(content.get('to') or ''), 'cc': str(content.get('cc') or ''), 'internal_ms': millis,
            **({'found_in_sent': True} if found else {})}


def _message_id(message) -> bool:
    mid = message.get('id') if isinstance(message, dict) else None
    return isinstance(mid, str) and bool(re.fullmatch(r'[a-zA-Z0-9_-]+', mid))


async def _save_message(box, client, raw, thread, row):
    message = {'raw': raw}
    if thread:
        message['threadId'] = thread
    try:
        response = await box.request(client, 'POST', f'{endpoints().gmail}/drafts',
                                     json={'message': message}, retry_auth=False)
        if 400 <= response.status_code < 500:
            raise ToolFailed('Gmail refused the draft.')
        if response.is_success:
            result = response.json()
            if (isinstance(result, dict) and result.get('id')
                    and (not thread or (result.get('message') or {}).get('threadId') == thread)):
                message = str((result.get('message') or {}).get('id') or '')
                return {'status': 'saved', 'id': tools.qualify(row['id'], result['id']), 'mailbox': store.called(row),
                        **({'message_id': tools.qualify(row['id'], message)} if message else {})}
    except (httpx.HTTPError, ValueError):
        pass
    raise NoAnswer('Gmail did not confirm the save. Check Drafts before trying again.')


async def send_mail(ctx, content: dict, key: str, *, files=(), reply=None, save=False, saved='', approved=None) -> dict:
    """Send exactly the stored content of an approved card, once (the engine's claim goes round this call). The answer
    is read as what it is: 2xx sent; 4xx not sent (ToolFailed, 429 included: it may be asked again); 5xx or no answer
    is not known (NoAnswer): Sent is searched once for the action's mark, found means sent. Nothing here sends a
    second time."""
    reply_to = str(content.get('reply_to') or '').strip()
    wanted = await prepare_mail(ctx, {'to': re.split(r'\s*,\s*', str(content.get('to') or '')),
                                     'cc': re.split(r'\s*,\s*', str(content.get('cc') or '')),
                                     'subject': content.get('subject'), 'reply_to': reply_to,
                                     'from': content.get('from')})
    if wanted['from'] != str(content.get('from') or ''):
        raise ToolFailed('The mailbox this was approved to go from is not the one connected now, so nothing was sent. '
                         'Ask me to prepare it again.')
    context = await reply_context(ctx, reply_to) if reply_to else None
    row = context['row'] if context else (await asyncio.to_thread(
        _mailbox_of, ctx, await asyncio.to_thread(store.rows, ctx.workspace_id, 'google'), wanted['from']))
    # The final read can differ from the one used to prepare the headers.
    if not row or store.called(row) != wanted['from']:
        raise ToolFailed('The approved mailbox changed, so nothing was sent.')
    if approved and not approved(row):                  # another account has this address by now (mind/mail.ACCOUNTS)
        raise ToolFailed(f"The mailbox this was approved to go from is not the one connected now, so nothing was {'saved' if save else 'sent'}. "
                         'Ask me to prepare it again.')
    # The card may choose another account. RFC reply headers travel with the
    # message, but a Gmail thread id is only meaningful in its own account.
    if reply:
        context = reply if reply['row']['id'] == row['id'] else None
    message = _compose(content, reply or context, key)
    for name, mime, data in files:
        main, sub = mime.split('/', 1)
        message.add_attachment(data, maintype=main, subtype=sub, filename=name)
    raw = base64.urlsafe_b64encode(message.as_bytes()).decode('ascii')
    thread = context['thread_id'] if context else None
    box = await tools.GoogleRequest(ctx, row, tools.DRAFTS).open()
    async with httpx.AsyncClient(verify=tls(), timeout=SEND_WAIT) as client:
        if save:
            return await _save_message(box, client, raw, thread, row)
        draft_id = None
        expected = _norm(wanted['to'], wanted['cc'], content.get('subject') or '', content.get('text') or '')
        if thread:
            draft_id = await _draft_to_send(box, client, thread, expected, files)
        elif saved and saved.partition(':')[0] == str(row['id']):
            draft_id = await _saved_draft(box, client, saved.partition(':')[2], expected, files)
        try:
            response = await _deliver(box, client, raw, thread, draft_id)
        except httpx.HTTPError as exc:
            response, lost = None, type(exc).__name__
    if response is not None and 200 <= response.status_code < 300:
        try:
            sent = response.json()
        except ValueError:
            sent = {}
        if _message_id(sent):
            return _answer(row, sent, content)
        lost = 'Gmail answered without saying what it sent'
    elif response is not None and response.status_code < 500:
        reason = box.reason(response)
        if response.status_code == 429:
            raise ToolFailed('Gmail is limiting how much this mailbox may send right now, so nothing was sent. '
                             'It can be asked again in a few minutes.')
        raise ToolFailed(f'Gmail refused to send it ({REFUSAL_DETAIL.get(reason, "it answered " + str(response.status_code))}), '
                         'so nothing was sent.')
    else:
        lost = lost if response is None else f'Gmail answered {response.status_code}'
    found = await _found_in_sent(ctx, key, [row])
    if found:
        return found
    raise NoAnswer(f'{lost}. The message was not found in Sent or the search was unavailable')


async def _found_in_sent(ctx, key: str, rows: list[dict]) -> dict | None:
    """The mail this action sent, found in Sent by its mark (X-Kalmex-Action), or None: searched once, never a send."""
    api = endpoints().gmail
    try:
        if await asyncio.to_thread(tools.allowed, ctx, 'mail'):
            return None
        async with httpx.AsyncClient(verify=tls(), timeout=12) as client:
            for row in rows:
                if 'mail' not in (row.get('services') or ()):
                    continue
                box = await tools.GoogleRequest(ctx, row, 'mail').open()
                listed = await box.request(client, 'GET', f'{api}/messages', params=SENT_LOOK)
                if listed.status_code != 200:
                    continue
                ids = [m['id'] for m in listed.json().get('messages') or () if m.get('id')]
                for offset in range(0, len(ids), 5):
                    got = await asyncio.gather(*(box.request(client, 'GET', f'{api}/messages/{tools.path_id(mid)}',
                                                              params={'format': 'metadata',
                                                                      # Gmail gives the named headers alone, and the receipt names the receiver
                                                                      'metadataHeaders': [SENT_MARK, 'To', 'Cc']})
                                                 for mid in ids[offset:offset + 5]), return_exceptions=True)
                    for response in got:
                        if isinstance(response, BaseException) or response.status_code != 200:
                            continue
                        message = response.json()
                        if _message_id(message) and _headers(message).get(SENT_MARK.lower()) == key:
                            headers = _headers(message)
                            return _answer(row, message, {'to': headers.get('to', ''), 'cc': headers.get('cc', '')},
                                           found=True)
    except Exception as exc:  # noqa: BLE001 - not confirmed is the honest answer when Sent cannot be read
        logger.warning('Sent could not be searched (%s)', type(exc).__name__)
    return None


async def find_sent(ctx, key: str) -> dict | None:
    """Where an earlier engine's send is looked up (connectors.lookup): Sent of every mailbox that can send."""
    rows = [r for r in await asyncio.to_thread(store.rows, ctx.workspace_id, 'google')
            if tools.DRAFTS in (r.get('services') or ())]
    return await _found_in_sent(ctx, key, rows)


async def draft_now(ctx, saved: dict, key: str, to: str, subject: str, since: int) -> str | None:
    """What became of a draft Kalmex saved in Gmail: 'there', 'sent' or 'gone'; None when Gmail does not say. A draft that was sent
    leaves the drafts just like one that was deleted, so Sent is asked before "gone": by the action's mark, then by receiver and subject
    among the mails sent since the draft was saved (`since`, seconds): an older mail of the same subject is another one."""
    try:
        row, draft = await asyncio.to_thread(tools.parse, str(saved.get('id') or ''), ctx)
        api = endpoints().gmail
        async with httpx.AsyncClient(verify=tls(), timeout=12) as client:
            box = await tools.GoogleRequest(ctx, row, 'mail').open()
            got = await box.request(client, 'GET', f'{api}/drafts/{tools.path_id(draft)}', params={'format': 'minimal'})
            if got.status_code == 200:
                return 'there'
            if got.status_code != 404:
                return None
            if await _found_in_sent(ctx, key, [row]):
                return 'sent'
            words = ' '.join(re.findall(r'\w+', subject))[:120]
            listed = await box.request(client, 'GET', f'{api}/messages', params={
                'q': f'in:sent after:{since} to:({to.split(",")[0].strip()}) subject:({words})', 'maxResults': 1})
            if listed.status_code != 200:
                return None
            return 'sent' if listed.json().get('messages') else 'gone'
    except (httpx.HTTPError, ConnectorError, ToolFailed, ValueError):
        return None


def _html_to_text(html: str) -> str:
    import html as _html
    # each pattern stops at the next "<": anyone can send a mail that has a million of them, and each is read once only
    t = re.sub(r"(?is)<(script|style)\b[^<>]*>.*?(?:</\1>|\Z)", " ", (html or "")[:HTML])
    t = re.sub(r"(?i)<br\s*/?>", "\n", t)
    t = re.sub(r"(?i)</(p|div|tr|h[1-6]|li)>", "\n", t)
    t = re.sub(r"(?i)</t[dh]>", "  ", t)          # table cells → columns stay on one line
    t = re.sub(r"<[^<>]+>", "", t)
    t = _html.unescape(t)
    t = re.sub(r"[ \t ]+", " ", t)
    t = re.sub(r"\n\s*\n\s*\n+", "\n\n", t)
    return t.strip()


# the encodings mail is written in: a sender names it, and Python knows others that are none (punycode, unicode_escape)
_CHARSET = re.compile(r'(?:iso-?8859|windows-|cp\d|koi8|gb|big5|euc|shift_?jis|iso-?2022|us-ascii|utf-|mac)', re.I)
_WIDE = re.compile(r'(?:gb|big5|euc|shift_?jis|iso-?2022|cp9[345])', re.I)


def _decode(data: str, charset: str = '') -> str:
    """The text of a part. Gmail hands over its bytes: UTF-8 nearly always, else as the part itself says."""
    try:
        raw = base64.urlsafe_b64decode(data + "===")
    except ValueError:
        return ""
    try:
        return kept(raw.decode('utf-8'))
    except UnicodeDecodeError:
        seen = raw.decode('utf-8', 'replace')
    if _WIDE.match(charset):                                    # several bytes a sign: whatever reads without a fault is right
        try:
            return kept(raw.decode(charset))
        except (UnicodeDecodeError, LookupError, ValueError):
            pass
    lost = seen.count('\ufffd')
    whole = sum(sign > '\x7f' for sign in seen) - lost
    # UTF-8 with a broken byte in it: only that byte is lost. A program that says UTF-8 and writes Latin-1 has not one whole sign.
    if whole and (2 * whole >= lost or charset.lower().replace('-', '') == 'utf8'):
        return kept(raw.decode('utf-8', 'ignore'))
    for name in (charset if _CHARSET.match(charset) else '', 'cp1252'):
        try:
            return kept(raw.decode(name))
        except (UnicodeDecodeError, LookupError, ValueError):
            continue
    return kept(raw.decode('utf-8', 'ignore'))


def _walk(p, mime: str, depth: int = 0) -> str:
    if not p or depth > DEEP:
        return ""
    body = p.get("body", {}) or {}
    if p.get("mimeType", "") == mime and body.get("data"):
        kind = next((h.get('value', '') for h in p.get('headers') or () if h.get('name', '').lower() == 'content-type'), '')
        named = re.search(r'charset\s*=\s*"?([\w.:-]{1,40})', kind[:1000], re.I)
        return _decode(body["data"], named[1] if named else '')
    for part in (p.get("parts") or []):
        t = _walk(part, mime, depth + 1)
        if t:
            return t
    return ""


def _meaningful(text: str) -> int:
    """The letters a person would read in a mail's text: what is left after its links, its unsubscribe and
    view-in-browser lines (words in mail_pictures.json) are taken out."""
    count = 0
    for line in str(text or '').splitlines():
        line = _URL.sub(' ', line)
        if any(word in line.lower() for word in PICTURES['skip_lines']):
            continue
        count += len(re.findall(r'[^\W\d_]', line))
    return count


def _plain_text(payload: dict) -> str:
    """Best-effort plain-text body from a Gmail message payload. text/plain wins; an HTML-only mail
    falls back to its markup stripped (see _html_to_text - most branded mail has no text part). A plain part that is
    nearly only links gives way to the HTML part when that has more to read."""
    plain = _walk(payload, "text/plain")
    if plain.strip() and _meaningful(plain) >= PICTURES['empty_chars']:
        return plain[:4000]
    page = _html_to_text(_walk(payload, "text/html"))
    if plain.strip() and _meaningful(plain) >= _meaningful(page):
        return plain[:4000]
    return page[:4000]


# ------------------------------------------------------------------ the pictures of one mail

def _content_ids(parts) -> list[str]:
    return [p['cid'] for p in parts if p.get('cid')]


def _picture_parts(payload: dict) -> list[dict]:
    """The pictures the mail carries itself: embedded (named by a Content-ID, drawn in the HTML) and attached ones. Each
    keeps what is needed to fetch it from Gmail; none is fetched here."""
    found = []

    def walk(part):
        mime = str(part.get('mimeType') or '').lower()
        body = part.get('body') or {}
        if mime.startswith('image/') and (body.get('attachmentId') or body.get('data')):
            headers = {h.get('name', '').lower(): h.get('value', '') for h in part.get('headers') or ()}
            cid = headers.get('content-id', '').strip().strip('<>')
            attached = headers.get('content-disposition', '').lower().startswith('attachment') or (part.get('filename') and not cid)
            found.append({'kind': 'attached' if attached else 'embedded', 'name': part.get('filename') or cid or 'picture',
                          'type': mime, 'size': body.get('size'), 'cid': cid, 'attachment_id': body.get('attachmentId'),
                          'data': body.get('data')})
        for child in part.get('parts') or ():
            walk(child)
    walk(payload or {})
    return found


def _remote_pictures(html: str, embedded: set) -> list[dict]:
    """The pictures the HTML part draws from a web address, with their alt text. A tracking point (a side of 2 pixels or
    less, or an address that names one) is never listed, so it is never fetched; a picture drawn from a Content-ID is the
    mail's own and is not remote."""
    if not html:
        return []
    from selectolax.lexbor import LexborHTMLParser
    from services import page_reader
    out, seen = [], set()
    for node in LexborHTMLParser(html).css('img'):
        attrs = node.attributes
        src = (attrs.get('src') or '').strip()
        if not src or src.lower().startswith(('cid:', 'data:')) or src in embedded:
            continue
        sides = [page_reader._dimension(attrs.get(k) or '') for k in ('width', 'height')]
        if any(0 < x < PICTURES['min_side'] for x in sides):
            continue
        if _TRACKING.search(src.lower().split('?')[0]):
            continue
        address = page_reader.picture_address(src)
        if address and address not in seen:
            seen.add(address)
            out.append({'address': address, 'alt': ' '.join((attrs.get('alt') or '').split())[:120]})
        if len(out) == PICTURES['max_listed']:
            break
    return out


async def read_pictures(ctx, qualified_id: str, view: dict) -> list[dict]:
    """Read the pictures of ONE mail the person asked about (embedded and attached ones, then remote ones, at most
    `max_read` not read before): each one's printed text, the text two independent reads agree on. A remote picture is
    fetched by page_reader's fetch, which guards the address, with no cookie and no referrer. [{name or alt, printed_text}]
    or [{.., not_read: reason}]. Never called for a search or a list."""
    from services import page_reader
    from services.agent import source_text
    from services.agent.source_transcription import RULE
    box, holder = None, asyncio.Lock()
    slots = asyncio.Semaphore(3)            # a few reads at the same time, never all of a mail's pictures at once

    async def mailbox():
        nonlocal box
        async with holder:
            if box is None:
                row, mid = await asyncio.to_thread(tools.parse, qualified_id, ctx)
                box = (await tools.GoogleRequest(ctx, row, 'mail').open(), mid)
        return box

    async def own(number, part, client):
        label = part['name']
        try:
            data = base64.urlsafe_b64decode((part.get('data') or '') + '===') if part.get('data') else None
            if data is None:
                opened, mid = await mailbox()
                url = f"{endpoints().gmail}/messages/{tools.path_id(mid)}/attachments/{tools.path_id(part['attachment_id'])}"
                response = await opened.checked(client, 'GET', url, 'the picture', accept=(200, 404))
                data = base64.urlsafe_b64decode((response.json().get('data') or '') + '===') if response.status_code == 200 else b''
            async with slots:
                return await _read_one(ctx, qualified_id, f'{number}:{part["name"]}', label, part['type'], data, source_text)
        except Exception:  # noqa: BLE001 - this picture was not read; the answer says so
            return {'name': label, 'not_read': 'it could not be fetched'}

    async def remote(item):
        label = item['alt'] or item['address']
        try:
            async with slots:
                got = await asyncio.wait_for(page_reader.fetch(
                    item['address'], ctx=ctx, resolver=page_reader._resolver(), language=getattr(ctx, 'language', 'en'),
                    expect=page_reader.opened(item['address']), content_types=RULE['image_types']), page_reader.READ_SECONDS)
                if got['cut']:
                    raise ToolFailed('too large')
                return {**await _read_one(ctx, qualified_id, item['address'], label, got['type'], got['body'], source_text),
                        'address': item['address']}
        except Exception:  # noqa: BLE001 - refused address, a failed fetch or a read that did not finish
            return {'alt': item['alt'], 'address': item['address'], 'not_read': 'it could not be fetched'}

    # ONE budget over all the pictures, the mail's own (embedded, attached) first, then the remote ones: each read is two
    # paid reads, so the rest are only named, and the person is offered them
    entries = [('own', n, p) for n, p in enumerate(view.get('_picture_parts') or (), 1)] + [
        ('remote', 0, i) for i in view.get('_remote_pictures') or ()]
    chosen, rest = entries[:PICTURES['max_read']], entries[PICTURES['max_read']:]
    async with httpx.AsyncClient(verify=tls(), timeout=12) as client:
        done = await asyncio.gather(*(own(n, x, client) if kind == 'own' else remote(x) for kind, n, x in chosen))
    skipped = [{'name': x['name'], 'not_read': 'not read yet'} if kind == 'own'
               else {'alt': x['alt'], 'address': x['address'], 'not_read': 'not read yet'} for kind, _, x in rest]
    return [*done, *skipped]


async def _read_one(ctx, mail: str, key: str, label: str, mime: str, data: bytes, source_text) -> dict:
    got = await source_text.picture(ctx, id=hashlib.sha256(f'{mail}\n{key}'.encode()).hexdigest()[:32], label=label,
                                    kind='mail picture', mime=mime, data=data)
    return {'name': label, 'printed_text': got.text}
