"""The pictures of the chat: one road from the composer to the model.

A picture the person attaches is stored once, in the one store of a chat's attached files (the table
`kalmex_conversation_sources` and the bucket `kalmex-work-private`, path `sources/<business>/<sha256>`), tied to the
business and the chat, and named by the request it was sent with (`request_ids`). The server takes only ids of this
business and this chat; a request names its pictures, a picture never names its request on its own say.

    add(client, business, chat, name, data)     store one upload (the real format read from the bytes)
    bind(client, business, chat, request, ids)  the pictures a message names become the message's
    pictures_of(client, business, chat, ids)    {request id: [rows, oldest first]} for the requests of a prompt
    fetch(client, business, row)                the stored bytes, checked against their digest
    discard(client, business, chat, id)         an upload that was never sent: the x of the composer
    keep_made(client, business, chat, request, name, data, mime)    a picture the answer to `request` made (`made_in`): stored as
                                                the company gave it, shown in that answer, and read by whoever may read the chat

The model sees the picture itself; what the picture PRINTS is read twice, independently,
and only the text both reads agree on may be quoted (services/agent/source_text.picture). `PictureGate` is the one place
that holds a figure in an answer back when the reads do not agree.
"""
from __future__ import annotations

import asyncio
import contextlib
import io
import json
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from services import chat_pdf, chat_text, source_validation
from services.storage_bucket import BUCKET

MAX_PICTURES = 5                 # in one message, and in one request of the model
NAME_CHARS = 120
_WORDS = json.loads((Path(__file__).parent / 'brain' / 'data' / 'en.json').read_text(encoding='utf-8'))['chat']['pictures']
TABLE = 'kalmex_conversation_sources'
UNSTORED = 'queued'              # the status of a row whose file is not stored yet


def words(key: str, **values) -> str:
    return _WORDS[key].format(**values) if values else _WORDS[key]


class Refused(Exception):
    """A picture that cannot be taken, with the code of the plain line the person reads (en.json chat.pictures)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def clean_name(name: str) -> str:
    base = re.split(r'[\\/]', str(name or ''))[-1]
    base = ''.join(ch for ch in base if ch.isprintable() and ch not in '<>&"')
    return (base.strip() or 'picture')[:NAME_CHARS]


def _folder(business: str) -> str:
    return 'sources/' + str(business) + '/'


def _rows(client, business, chat, *, ids=None, request_ids=None):
    query = (client.table(TABLE).select('*').eq('user_id', str(business)).eq('conversation_id', str(chat))
             .is_('deleted_at', 'null').in_('mime', ['image/jpeg', 'image/png', 'image/webp', chat_pdf.MIME, *chat_text.TYPES]))
    if ids is not None:
        query = query.in_('id', [str(i) for i in ids])
    if request_ids is not None:
        query = query.overlaps('request_ids', [str(i) for i in request_ids])
    return query.order('created_at').execute().data or []


def _is_pdf(name: str, data: bytes) -> bool:
    return name.lower().endswith('.pdf') or data.startswith(b'%PDF-') and b'%%EOF' in data[-1024:]


async def upload(client, business: str, chat: str, name: str, data: bytes, *, confirmed=False) -> dict:
    """`add` for a request: a PDF is read and a picture opened first, each on the few threads that are for that only."""
    read = picture = None
    if len(data) <= source_validation.CHAT_MAX_BYTES:
        if _is_pdf(name, data):
            read = await chat_pdf.inspect(data, confirmed)
        elif not _is_text(name):
            picture = await source_validation.in_turn(_picture, data)
    return await asyncio.to_thread(add, client, business, chat, name, data, confirmed=confirmed, read=read, picture=picture)


def _is_text(name: str) -> bool:
    return Path(name).suffix.lower()[1:] in chat_text.EXTENSIONS


def _picture(data: bytes) -> tuple[bytes, str]:
    try:
        return source_validation.chat_picture(data)
    except ValueError as exc:
        raise Refused('too_large' if str(exc) == 'too_large' else 'type') from None


def add(client, business: str, chat: str, name: str, data: bytes, *, confirmed=False, read=None, picture=None) -> dict:
    """Return the stored attachment view or a page-count question with no stored bytes. `read`, `picture`: what was read
    from a PDF, or made of a picture, already."""
    pages = []
    if len(data) > source_validation.CHAT_MAX_BYTES:
        raise Refused('too_large')
    if _is_pdf(name, data):
        result = read or chat_pdf.inspect_pdf(data, confirmed)
        if result.get('error'):
            raise Refused(result['error'])
        if result.get('confirm'):
            return result
        body, mime, pages = data, chat_pdf.MIME, result['pages']
    elif _is_text(name):
        try:
            mime, pages = chat_text.inspect_text(name, data)
        except ValueError as exc:
            raise Refused(str(exc)) from None
        body = data
    else:
        body, mime = picture or _picture(data)
    sha = source_validation.digest(body)
    same = (client.table(TABLE).select('*').eq('user_id', str(business)).eq('conversation_id', str(chat))
            .eq('sha256', sha).is_('deleted_at', 'null').limit(1))
    found, mine = same.execute().data or [], None
    # The row comes first: the storage rules let a person write and read a file only when a chat of their own holds it.
    # Until the file is there the row says so, and the same upload tried again finishes it.
    if not found:
        mine = {'id': str(uuid.uuid4()), 'user_id': str(business), 'conversation_id': str(chat), 'name': clean_name(name),
                'sha256': sha, 'mime': mime, 'status': UNSTORED, 'pages': pages, 'error': ''}
        try:
            client.table(TABLE).insert(mine).execute()
        except Exception:  # noqa: BLE001 - refused; or the same file came twice at once, and the other call's row is the one
            found, mine = same.execute().data or [], None
            if not found:
                raise Refused('failed') from None
    if found and found[0].get('status') != UNSTORED:
        return _view(found[0])
    row = mine or found[0]
    try:
        _store(client, business, row, body)
        client.table(TABLE).update({'status': 'ready'}).eq('id', row['id']).eq('user_id', str(business)).execute()
    except Exception:  # noqa: BLE001 - the store refused (rights, storage): one plain line, nothing half-stored is named
        if mine:                                                # a row of another call can still be finished by it
            with contextlib.suppress(Exception):
                discard(client, business, chat, row['id'])
        raise Refused('failed') from None
    return _view(row)


def _store(client, business: str, row: dict, body: bytes) -> None:
    try:
        client.storage.from_(BUCKET).upload(_folder(business) + row['sha256'], body,
                                            {'content-type': row['mime'], 'upsert': 'true'})
    except Exception:  # noqa: BLE001 - a file another person's chat holds too is not written again: it is there already
        fetch(client, business, row)


def keep_made(client, business: str, chat: str, request: str, name: str, data: bytes, mime: str) -> dict:
    """A picture Kalmex made for this chat, its bytes untouched. The row comes first, as in `add`: the storage rules ask for it.
    The same bytes are one picture of a chat, so one that is there already is given back."""
    if len(data) > source_validation.CHAT_MAX_BYTES:
        raise Refused('too_large')
    sha = source_validation.digest(data)
    row = {'id': str(uuid.uuid4()), 'user_id': str(business), 'conversation_id': str(chat), 'name': clean_name(name), 'sha256': sha,
           'mime': mime, 'status': UNSTORED, 'pages': [], 'error': '', 'made_in': str(request)}
    held = (client.table(TABLE).select('*').eq('user_id', str(business)).eq('conversation_id', str(chat)).eq('sha256', sha)
            .is_('deleted_at', 'null').limit(1)).execute().data or []
    if held:
        return _view(held[0])
    try:
        client.table(TABLE).insert(row).execute()
        _store(client, business, row, data)
        client.table(TABLE).update({'status': 'ready'}).eq('id', row['id']).eq('user_id', str(business)).execute()
    except Exception:  # noqa: BLE001 - one plain line; a row without its file is never shown as a picture
        with contextlib.suppress(Exception):
            _put_away(client, business, chat, row)
        raise Refused('failed') from None
    return _view(row)


def made_by(client, business: str, chat: str, request: str) -> list[dict]:
    """The pictures the answer to this request made already: one that is written again after a restart takes them over."""
    return [_view(r) for r in _rows(client, business, chat) if str(r.get('made_in')) == str(request) and r.get('status') != UNSTORED]


def _view(row: dict) -> dict:
    view = {'id': str(row['id']), 'name': row.get('name'), 'mime': row.get('mime'), **({'made_in': str(row['made_in'])} if row.get('made_in') else {})}
    pages = row.get('pages')
    if row.get('mime') in chat_text.TYPES and pages:
        view['size'] = pages[0]['size']
    if row.get('mime') == chat_pdf.MIME and pages:
        view.update(page_count=len(pages), thumbnail=pages[0].get('thumbnail'))
    return view


def bind(client, business: str, chat: str, request: str, ids, *, origin_ref: str | None = None) -> list[dict]:
    """The pictures message `request` names become its pictures (the chat's own, unfinished uploads and earlier pictures
    alike). An id that is not a picture of this business and this chat is refused: Refused('failed') and nothing is
    bound. A retry names the pictures of the request it repeats."""
    wanted = list(dict.fromkeys(str(i) for i in (ids or ())))
    if origin_ref and not wanted:
        wanted = [str(r['id']) for r in _rows(client, business, chat, request_ids=[origin_ref])]
    if len(wanted) > MAX_PICTURES:
        raise Refused('too_many')
    if not wanted:
        return []
    rows = _rows(client, business, chat, ids=wanted)
    if len(rows) != len(wanted):
        raise Refused('failed')
    for row in rows:
        have = [str(x) for x in (row.get('request_ids') or ())]
        if str(request) not in have:
            client.table(TABLE).update({'request_ids': [*have, str(request)]}).eq('id', row['id']) \
                .eq('user_id', str(business)).eq('conversation_id', str(chat)).execute()
    return [_view(r) for r in rows]


def pictures_of(client, business: str, chat: str, request_ids, *, bound_csv=None) -> dict[str, list[dict]]:
    """{request id: its pictures, in the order they were stored}. The chat's picture rows are read whole (a chat holds a
    few), so no list of ids is ever put into an address."""
    wanted = {str(r) for r in request_ids}
    out: dict[str, list[dict]] = {}
    if not wanted:
        return out
    for row in _rows(client, business, chat):
        if bound_csv is not None and row['mime'] == chat_text.CSV and row.get('request_ids'):
            bound_csv.append(row)
        for rid in row.get('request_ids') or ():
            if str(rid) in wanted:
                out.setdefault(str(rid), []).append(row)
    return out


def fetch(client, business: str, row: dict) -> bytes:
    """The stored bytes of a picture of the chat, only if they are still the bytes that were stored (their digest)."""
    data = client.storage.from_(BUCKET).download(_folder(business) + str(row['sha256']))
    if source_validation.digest(data) != row['sha256']:
        raise ValueError('the stored picture changed')
    return data


def tokens(data: bytes) -> int:
    """About what a picture costs the model that reads it: one token for each 28 by 28 pixels, the dearest way a provider
    counts a picture of this size. A stored one is at most 1,568 pixels long, so at most 3,136."""
    from PIL import Image
    with Image.open(io.BytesIO(data)) as picture:
        width, height = picture.size
    return -(-width // 28) * -(-height // 28)


def listing(client, business: str, chat: str) -> list[dict]:
    """The chat's pictures, oldest first, each with the messages it was sent with: what the screen draws beside a message."""
    return [{**_view(r), 'request_ids': [str(x) for x in r.get('request_ids') or ()]} for r in _rows(client, business, chat)]


def one(client, business: str, chat: str, picture: str) -> dict | None:
    rows = _rows(client, business, chat, ids=[picture])
    return rows[0] if rows else None


def discard(client, business: str, chat: str, picture: str) -> bool:
    """An upload that no message has taken: gone for the person (the store keeps its own deleted-file copy). A picture
    that belongs to a message is never discarded here."""
    row = one(client, business, chat, picture)
    if row is None or row.get('request_ids') or row.get('made_in'):
        return False
    return _put_away(client, business, chat, row)


def _put_away(client, business: str, chat: str, row: dict) -> bool:
    picture = row['id']
    # The row keeps its place in the one-row-per-picture rule (unique on business, chat, sha256), and a member cannot see a
    # deleted row to restore it. So the row first takes a name of its own in the sha column, then goes through the
    # recovery action (the table's own rule: a person's client never writes deleted_at itself); the same picture added
    # again is then a new row.
    scope = lambda q: q.eq('id', str(picture)).eq('user_id', str(business)).eq('conversation_id', str(chat))  # noqa: E731
    try:
        scope(client.table(TABLE).update({'sha256': f'removed:{picture}'})).execute()
        client.rpc('kalmex_recover_document', {'p_user': str(business), 'p_document': str(picture), 'p_restore': False}).execute()
    except Exception:  # noqa: BLE001 - refused or failed: the upload stays, nothing is half-deleted
        try:
            scope(client.table(TABLE).update({'sha256': row['sha256']})).execute()
        except Exception:  # noqa: BLE001
            pass
        return False
    return True


# ------------------------------------------------------------------ the reads, and the figures they allow

_FIGURE = re.compile(r'\d[\d.,]*\d|\d')
_REF = re.compile(r'\{\{[^{}]*\}\}')
_BARE = re.compile(r'[^\d]')
_DECIMAL = re.compile(r'\d[.,]\d{1,2}$')
_DATE = re.compile(r'(?<![\d.])\d{1,2}\.\d{1,2}\.\d{4}(?![\d])')      # 20.12.2026: a date, no amount
LONG_FIGURE = 5            # a figure of this many digits is an amount-like one (a phone, an invoice number)


_FRACTION = re.compile(r'\d[.,](\d{1,2})\D*$')


def norm(token: str) -> str:
    """One figure as a digit string, separators and signs dropped; a decimal fraction loses its trailing zeros, so the
    same amount written `9.70` and `9.7` is one figure (a calculator result is written without them)."""
    digits = _BARE.sub('', token)
    fraction = _FRACTION.search(token.strip())
    if fraction and len(digits) >= len(fraction.group(1)):
        digits = digits[:len(digits) - len(fraction.group(1))] + fraction.group(1).rstrip('0')
    return digits


def digits_in(text: str) -> set[str]:
    """Every number of a text as a digit string (separators and signs dropped), of any length: `12,50` is `1250`.
    Figures written by references ({{...}}) are not read: they are the checked ones."""
    return {norm(t) for t in _FIGURE.findall(_REF.sub(' ', str(text or '')))}


# an internal id holds digits that nobody gave: the 45 of d7efe7e7-45c8-... is no 4.50
_ID = re.compile(r'\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b', re.IGNORECASE)


def stands_in(figures: set[str], texts) -> set[str]:
    """The figures that stand in one of the texts: as a number of it, or, for a long one (a phone written with spaces or
    hyphens), as the digits of it."""
    texts = [_ID.sub(' ', str(t)) for t in texts]
    numbers = digits_in(' '.join(texts))
    runs = [_BARE.sub('', _REF.sub(' ', t)) for t in texts]
    return {f for f in figures if f in numbers or (len(f) >= LONG_FIGURE and any(f in r for r in runs))}


def amounts_in(text: str) -> set[str]:
    """The amount-like figures of a text as digit strings: money (the truth check's values reader), a decimal number, or
    a number of five digits or more (a phone, an invoice). A count, a time, a date, a percent or a short whole number
    is not one: it is never held back."""
    text = _DATE.sub(' ', _REF.sub(' ', str(text or '')))
    found = set()
    try:
        from services.agent.evidence import values
        for v in values.values_in(text, 'en'):
            if v.kind == 'money' and v.amount is not None:
                found.add(norm(v.text))
    except Exception:  # noqa: BLE001 - the reader failed: the two plain rules below still stand
        pass
    for token in _FIGURE.findall(text):
        if _DECIMAL.search(token) or len(_BARE.sub('', token)) >= LONG_FIGURE:
            found.add(norm(token))
    found.discard('')
    return found


def figures_in(text: str) -> set[str]:
    """Kept for callers that ask for the figures of a text: the numbers of at least two digits."""
    return {d for d in digits_in(text) if len(d) >= 2}


class PictureGate:
    """Holds back an amount-like figure of an answer that nothing of this turn gives.

    A figure is held back only when ALL of these are true: (a) it is amount-like (`amounts_in`); (b) it stands nowhere
    else the turn was given (`given()`: the person's words, the business and context blocks, the history, every outside
    text and tool result so far; and the agreed text of the pictures); (c) the message itself carries a picture, or it
    carries none and an earlier picture's reads hold an unclear line or could not be made. The reads are waited for
    (bounded, in the release's worker thread) only when (a) and the cheap part of (b) already say the figure is unknown.
    The sentence is then replaced by one line: it could not be read clearly (said once).
    """

    WAIT = 45.0

    def __init__(self, loop, read_all, given, has_current: bool):
        self._loop, self._read_all = loop, read_all      # read_all(): coroutine -> the agreed texts of the turn's pictures
        self._given, self._current = given, has_current  # given(): the texts this turn was given, read at each check
        self._agreed: list[str] | None = None
        self._trouble = False
        self._said = False
        self.unclear = 0

    def _read(self) -> list[str]:
        if self._agreed is None:
            from services.agent.source_transcription import RULE
            try:
                texts = asyncio.run_coroutine_threadsafe(self._read_all(), self._loop).result(self.WAIT)
                self._agreed = list(texts)
                self._trouble = any(RULE['unclear'] in str(t) for t in texts)
            except Exception:  # noqa: BLE001 - the reads did not finish: nothing is agreed
                self._agreed, self._trouble = [], True
        return self._agreed

    def says(self, unit: str) -> str | None:
        """None: the sentence stands. Else the text that stands in its place ('' once the line was said)."""
        asked = amounts_in(unit)
        if not asked:
            return None
        asked -= stands_in(asked, self._given())
        if not asked:
            return None
        asked -= stands_in(asked, self._read())
        if not asked:
            return None
        if not self._current and not self._trouble:
            return None
        self.unclear += 1
        if self._said:
            return ''
        self._said = True
        # the sentence's own space or line break stays around the line that takes its place (a unit ends with it)
        lead, trail = unit[:len(unit) - len(unit.lstrip())], unit[len(unit.rstrip()):]
        return lead + words('unclear') + trail


# ------------------------------------------------------------------ the two reads, started when the upload is done

_READING: dict[str, asyncio.Task] = {}      # source id -> the read this process runs (kept so it is not collected)


def tool_context(client, business: str, chat: str, person: str | None = None):
    from services.auth import principal
    from services.agent import tool_context
    who = principal()
    return tool_context.build(str(business), person or (str(who.person_id) if who else None), str(chat), client=client)


async def ready_source(ctx, row: dict, until: float):
    """The agreed read of one stored picture as a SourceText, only when it is already made (the reads started at the
    upload) or finishes before the monotonic time `until`; None otherwise. It never starts a read of its own: a read
    cut off here would be paid for twice."""
    from services.agent import source_text as st
    pid = str(row['id'])
    key = st._cache_identity('photo', pid, row['sha256'])
    ended = False
    while True:
        cached = await asyncio.to_thread(st._load, ctx, key)
        if cached is not None and cached.get('text') is not None:
            return st.SourceText(pid, row.get('name') or 'picture', 'photo', 'transcribed', cached['text'], key, pid,
                                 picture_checks=cached.get('checks', ()))
        left = until - time.monotonic()
        if ended or left <= 0:
            return None
        task = _READING.get(pid)
        if task is not None and not task.done():
            await asyncio.wait({task}, timeout=left)
            ended = task.done()
        else:
            await asyncio.sleep(min(0.25, left))


async def picture_text(ctx, row: dict) -> str:
    """The text both independent reads of one stored picture agree on (cached per picture: the second ask costs
    nothing). Raises ToolFailed when the reads cannot be made."""
    if row['mime'] in (chat_pdf.MIME, *chat_text.TYPES):
        return '\n'.join(page['text'] for page in row['pages'])
    from services.agent.source_text import picture
    data = await asyncio.to_thread(fetch, ctx.client, ctx.workspace_id, row)
    got = await picture(ctx, id=str(row['id']), label=row.get('name') or 'picture', kind='photo', mime=row['mime'],
                        data=data, attachment=str(row['id']))
    return got.text


def start_reads(business: str, chat: str, picture_id: str) -> None:
    """Beside the answer: the two reads of an uploaded picture start now, so they are done when an answer needs them.
    A failure is only logged; the answer then asks again (and says so when it cannot read)."""
    from services.supabase_client import get_supabase
    client = get_supabase()
    ctx = tool_context(client, business, chat)

    async def go():
        try:
            row = await asyncio.to_thread(one, client, business, chat, picture_id)
            if row is not None:
                await picture_text(ctx, row)
        except Exception:  # noqa: BLE001
            import logging
            logging.getLogger(__name__).info('picture reads did not finish', exc_info=False)
        finally:
            _READING.pop(picture_id, None)
    _READING[picture_id] = asyncio.get_running_loop().create_task(go())


# ------------------------------------------------------------------ what a picture's words may never do (point 6)

_TOKEN = re.compile(r'\w+', re.UNICODE)


def typed_value(message: str, args: dict) -> bool:
    """Does the value of a remember stand in the person's own words of this message? Every word and number of it must
    be one of the message's (never the picture's text, its agreed reads, its file name or the model's words)."""
    typed = {t.casefold() for t in _TOKEN.findall(str(message or ''))}
    value = [t.casefold() for t in _TOKEN.findall(str((args or {}).get('value') or ''))]
    from services.agent import calculator
    from services.agent.evidence import values
    raw = str(args.get('value') or '')
    if not value or not calculator.same_amounts(raw, message):
        return False
    if all(t in typed for t in value):
        return True
    # Only the quantity may be reworded. A name or any other detail must still be typed.
    text = calculator.stated_text(raw)
    quantities = [v for v in values.values_in(text, 'en') if v.kind in calculator.AMOUNT_KINDS]
    if not quantities:
        return False
    for v in reversed(quantities):
        text = text[:v.at] + ' ' + text[v.end:]
    return all(t.casefold() in typed or t.casefold() in words('quantity_suffix').split()
               for t in _TOKEN.findall(text))
