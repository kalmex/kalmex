"""Private values in a web address Kalmex would open.

A search carries what its question needs, names included: its words reach the search provider only. An
address reaches the owner of the site in full, so hidden text in a mail could use one to carry data out. Kalmex opens
only an address the person, a search or a page gave (trusted_links), and what is left is checked here."""
from __future__ import annotations

import asyncio
import json
import re
import unicodedata
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from services.mail_people import getaddresses
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

from services.agent import custom_tools, recipients
from services.agent.evidence import lexicon

RULE = json.loads(Path(__file__).with_suffix('.json').read_text(encoding='utf-8'))
READERS = {**RULE['readers'], **{t.wire_name: 'connected account' for t in custom_tools.TOOLS}}
CODE = 'private_words'
LETTERS = re.compile(r'[^\W\d_]+')
WORD = re.compile(r'[^\W_]+')
URL = re.compile(r'https?://[^\s<>"]+', re.I)
IDENTIFIER = re.compile(
    rf"\b(?:{'|'.join(RULE['identifiers'])})(?:[ \t]+(?:number|no\.?|id|ref(?:erence)?))?"
    r'[ \t]*[:#]?[ \t]*([\w]+(?:[-./][\w]+)*)', re.I)
ADDRESS = re.compile(rf"\b(?:{'|'.join(RULE['address_labels'])})[ \t]*:[ \t]*([^\n;]+)", re.I)
MONEY_NUMBER = re.compile(r'(?<![^\W_])[-+]?\d+(?:[,\u066c \u00a0\u202f]+\d{3})*(?:[.\u066b]\d+)?(?![^\W_])')
MEANING = frozenset(RULE['filler'])
CARDINALS = frozenset(lexicon.words()['spelled_numbers'])
ORDINARY_NAMES = frozenset(RULE['ordinary_names'])
LINK_KEYS = frozenset(RULE['link_keys'])


def normal(text: str) -> str:
    """One Unicode decimal value for each digit, with format marks ignored."""
    return ''.join(str(unicodedata.decimal(c)) if c.isdecimal() else c
                   for c in unicodedata.normalize('NFKC', text).lower()
                   if unicodedata.category(c) != 'Cf')


def compact(text: str) -> str:
    return ''.join(WORD.findall(normal(text)))


@dataclass(frozen=True)
class Value:
    kind: str
    key: str = field(repr=False)
    source: str = field(compare=False)


@dataclass
class PrivateReads:
    values: set[Value] = field(default_factory=set)
    contacts: dict[Value, set[Value]] = field(default_factory=dict)
    words: dict = field(default_factory=dict, repr=False)
    public_names: set = field(default_factory=set, repr=False)
    notices: list = field(default_factory=list, repr=False)
    request_is_person: bool = True
    incomplete: str | None = None
    public_whole: set = field(default_factory=set, repr=False)      # whole names given to `public`: a record's name field equal to one is no contact

    given_sites: set = field(default_factory=set, repr=False)       # hosts of addresses the link ledger holds: the person, a search or a page gave them
    given: set = field(default_factory=set, repr=False)             # those addresses whole: Kalmex put nothing in them

    def add(self, kind, key, source) -> Value | None:
        if not key or not isinstance(key, str):
            return None
        value = Value(kind, key, source)
        self.values.add(value)
        return value

    def contact(self, name, source, peers):
        names = WORD.findall(normal(name))
        if not names or not all(LETTERS.fullmatch(word) for word in names):
            return
        if len(names) > 1:
            peers = peers | {self.add('name', ''.join(names), source)}
        first = Value('name', names[0], source)
        if first.key in ORDINARY_NAMES:
            self.contacts.setdefault(first, set()).update(peers - {None, first})
        else:
            self.values.add(first)


def _phone(text):
    return recipients.phone_of(normal(text))


def _money(text):
    try:
        value = Decimal(re.sub(r'[,\u066c\s]', '', normal(text)).replace('\u066b', '.'))
    except InvalidOperation:
        return None
    if value.is_finite() and abs(value) < Decimal('1e30'):
        return format(value.normalize(), 'f')
    return None


def _link_values(url):
    try:
        link = urlsplit(url)
        pairs = parse_qsl(link.query, keep_blank_values=True) + parse_qsl(link.fragment)
    except ValueError:
        return ()
    parts = link.path.split('/')
    tokens = [v for k, v in pairs if k.lower() in LINK_KEYS or LINK_KEYS.intersection(re.split(r'[-_]', k.lower()))]
    tokens += [unquote(v) for k, v in zip(parts, parts[1:]) if k.lower() in LINK_KEYS]
    if link.username or link.password:
        tokens.extend((link.username, link.password))
    if not any(tokens):
        return ()
    return tuple(t for t in (url, *tokens) if t)


TOKEN = re.compile(r"[^\W_]+(?:[-'][^\W_]+)*")
DIGIT_RUN = re.compile(r'\d+(?:[-./ ]\d+)*')


def _words(state, written, source, *, heading=False, prose=True):
    """Keep candidate names and codes from prose separate from exact, typed fields.
    A public title or page can independently establish a name, never a code."""
    cue = None
    written = ''.join(c for c in unicodedata.normalize('NFKC', written) if unicodedata.category(c) != 'Cf')
    if source is not None:
        # Keep both a formatted number and standalone runs within it (two adjacent codes).
        for run in DIGIT_RUN.findall(written):
            parts = re.findall(r'\d+', normal(run))
            if len(parts) > 1:
                parts.append(''.join(parts))
            for part in parts:
                if len(part) >= 4:
                    state.words.setdefault(part, Value('id', part, source))
    for match in TOKEN.finditer(written):
        token = match[0]
        key = compact(token)
        letters = any(c.isalpha() for c in token)
        digits = any(c.isdecimal() for c in token)
        name = letters and (any(c.isupper() for c in token) or token.upper() == token.lower())
        if source is None:
            if name and not digits:
                state.public_names.add(key)
            continue
        if letters and digits:
            state.words.setdefault(key, Value('id', key, source))
        if not prose:
            continue
        # A sentence-initial capital alone is not evidence of a proper name.
        if heading and not match.start() and token.istitle() and written[match.end():].strip():
            name = False
        if cue and key in RULE['joiners']:
            continue
        if key not in MEANING and (cue or (name and key not in CARDINALS and len(key) > 1)):
            kind = 'id' if digits or cue == 'id' else 'name'
            state.words.setdefault(key, Value(kind, key, source))
        cue = 'id' if key in RULE['code_labels'] else 'name' if key in RULE['name_labels'] else None


def context(ctx, facts, recent, profile):
    """Only the records already admitted to this work by its readers."""
    for value, source in ((facts, 'fact'), (recent, 'chat'), (profile, 'connected account')):
        if value:
            _collect(ctx.private_search, value, source, ctx, ('text',))


def public(ctx, *names):
    """Names that a search may carry: they are public by themselves."""
    for name in names:
        if name:
            _words(ctx.private_search, str(name), None)
            ctx.private_search.public_whole.add(compact(str(name)))


def _text(state, text, source, ctx, prose=True, heading=False):
    from services.agent.evidence.values import _Reader, business_day

    _words(state, text, source, heading=heading, prose=prose)
    written = text
    text = normal(text)
    for match in recipients.EMAIL.finditer(text):
        state.add('email', recipients.email_of(match[0]), source)
    for match in recipients.PHONE.finditer(text):
        state.add('phone', _phone(match[0]), source)
    for match in URL.finditer(text):
        for value in _link_values(match[0].rstrip('.,);')):
            state.add('link', compact(value), source)
    for match in IDENTIFIER.finditer(text):
        if any(c.isdecimal() for c in match[1]):
            state.add('id', compact(match[1]), source)
    for match in ADDRESS.finditer(text):
        state.add('address', compact(match[1]), source)
    reader = _Reader(written, ctx.language, ctx.timezone, business_day(ctx.timezone, ctx.now), source=False, context=())
    for value in reader.read():
        if value.kind == 'money' and value.amount is not None:
            state.add('money', _money(str(value.amount)), source)
        elif value.kind == 'address':
            state.add('address', compact(value.text), source)


def _header(state, text, source):
    for name, email in getaddresses([text]):
        if recipients.email_of(email):
            peer = state.add('email', recipients.email_of(email), source)
            state.contact(name, source, {peer})
        else:
            state.contact(name or email, source, set())


def _collect(state, value, source, ctx, path=()):
    from services.agent.evidence.values import _field_kind, _typed_number, field_words

    if isinstance(value, (list, tuple)):
        for item in value:
            _collect(state, item, source, ctx, path)
        return
    if isinstance(value, dict):
        before = set(state.values)
        for key, item in value.items():
            # A query echoed by a reader is a tool argument, and identifies no private source.
            if key != 'query':
                _collect(state, item, source, ctx, (*path, key))
        peers = {v for v in state.values - before if v.kind != 'name'}
        for key, item in value.items():
            if (isinstance(item, str) and '_'.join(field_words(key)) in RULE['names']
                    and compact(item) not in state.public_whole):
                state.contact(item, source, peers)
        return
    if not isinstance(value, (str, int, float, Decimal)) or isinstance(value, bool):
        return
    text = str(value)
    path = path or ('text',)
    key = '_'.join(field_words(path[-1]))
    kind, _ = _field_kind(path, ctx.language)
    if kind == 'money' and (amount := _money(text)) is not None:
        typed = _typed_number(Decimal(amount), path, None, ctx.language)
        if typed is not None and typed.amount is not None:
            state.add('money', _money(str(typed.amount)), source)
    elif kind == 'phone':
        state.add('phone', _phone(text), source)
    elif key in RULE['identifiers'] or any(
            key == f'{prefix}_{suffix}' for prefix in RULE['identifiers']
            for suffix in ('number', 'id', 'no', 'ref', 'reference', 'code')):
        state.add('id', compact(text), source)
    if key in RULE['headers'] and isinstance(value, str):
        _header(state, text, source)
    street = key in RULE['addresses'] or (source == 'calendar' and key == 'location'
                                         and any(c.isdecimal() for c in text))
    if street and not recipients.EMAIL.fullmatch(text):
        state.add('address', compact(text), source)
    if isinstance(value, str):
        prose = key not in RULE['names'] + RULE['headers'] + RULE['addresses'] and key != 'location'
        _text(state, text, source, ctx, prose=prose, heading=key in ('subject', 'title'))
    else:
        _words(state, text, source, prose=False)


def record(ctx, tool, result):
    """Collect before returning a successful private read to either runtime."""
    source = READERS.get(tool)
    if tool == 'research_history' and isinstance(result, dict) and hasattr(ctx, 'private_search'):
        # Saved provider results are still public. Only the answer can carry private prose.
        for row in result.get('items') or ():
            if isinstance(row, dict):
                record(ctx, 'web_search', row.get('sources'))
                _collect(ctx.private_search, row.get('answer'), source, ctx)
        return
    if tool in ('browse_page', 'web_search') and isinstance(result, dict) and hasattr(ctx, 'private_search'):
        for row in ([result] if tool == 'browse_page' else result.get('results') or []):
            if isinstance(row, dict):
                for key in ('title', 'content', 'snippet'):
                    if isinstance(row.get(key), str):
                        _words(ctx.private_search, row[key], None)
    if source is None or result is None or not hasattr(ctx, 'private_search'):
        return
    from services.agent.source_text import SourceText

    state = ctx.private_search
    if isinstance(result, SourceText):
        _text(state, result.grounded(), source, ctx)
        _words(state, result.label, source)
    else:
        _collect(state, result, source, ctx)


def author_messages(ctx):
    """A running work already has its own guarded request. Never consult older turns."""
    if not ctx.private_search.request_is_person:
        return []
    if ctx.turn_id or ctx.question or ctx.background:
        return [ctx.question] if ctx.question else []
    # An unbound chat read can establish a request only in a single-message chat.
    from services.agent.owner_word import person_messages
    rows = (ctx.require_client().table('kalmex_requests').select('message,author_id,origin,seq')
            .eq('user_id', ctx.workspace_id).eq('conversation_id', ctx.conversation_id)
            .order('seq').range(0, 1).execute().data or [])
    return person_messages(rows, ctx.person_id) if len(rows) == 1 else []


class SearchText:
    def __init__(self, text):
        self.text = text
        self.positions = [i for i, char in enumerate(text) if char.isalnum()]
        self.joined = ''.join(text[i] for i in self.positions)

    def spans(self, key):
        """Whole values may have separators between their characters."""
        start = 0
        while key and (found := self.joined.find(key, start)) >= 0:
            start = found + 1
            a, b = self.positions[found], self.positions[found + len(key) - 1] + 1
            if (a == 0 or not self.text[a - 1].isalnum()) and (
                    b == len(self.text) or not self.text[b].isalnum()):
                yield a, b


def _spans(search, value):
    text = search.text
    if value.kind == 'money':
        exact = [m.span() for m in MONEY_NUMBER.finditer(text) if _money(m[0]) == value.key]
        # An amount can be split across words even when the grouping is not valid decimal notation.
        if value.key.isdecimal():
            exact.extend((a, b) for a, b in search.spans(value.key)
                         if all(c.isdecimal() or c.isspace() for c in text[a:b])
                         and not re.match(r'[.\u066b]\d', text[b:]))
        return exact
    keys = [compact(value.key) if value.kind == 'email' else value.key]
    if value.kind == 'phone' and value.key.startswith(recipients.COUNTRY) and len(value.key) in (11, 12):
        keys += ['0' + value.key[len(recipients.COUNTRY):], '00' + value.key]
    spans = [span for key in keys for span in search.spans(key)]
    if value.kind == 'link' and spans:
        urls = tuple(m.span() for m in URL.finditer(text))
        spans = [next(((x, y) for x, y in urls if x <= a < b <= y), (a, b)) for a, b in spans]
    return spans


def _author_wrote(value, messages):
    if value.kind == 'email':
        return any(recipients.email_of(m[0]) == value.key for msg in messages for m in recipients.EMAIL.finditer(msg.text))
    return any(_spans(msg, value) for msg in messages)


def _matches(text, state):
    strong = {value: matches for value in state.values if (matches := _spans(text, value))}
    for first, peers in state.contacts.items():
        if peers.intersection(strong) and (matches := _spans(text, first)):
            strong[first] = matches
    return strong


async def filter_query(ctx, query):
    state = getattr(ctx, 'private_search', None)
    if state is None or (not state.values and not state.words and not state.incomplete):
        return query, None
    return await asyncio.to_thread(sanitize, ctx, query)


def _query_spelling(query):
    # Combining marks can compose with the previous letter. Keep the original span for the resulting letter.
    positions, chars = [], []
    start = 0
    while start < len(query):
        end = start + 1
        while end < len(query) and unicodedata.category(query[end]).startswith('M'):
            end += 1
        folded = normal(query[start:end])
        chars.append(folded)
        positions.extend([(start, end)] * len(folded))
        start = end
    return SearchText(''.join(chars)), positions


def sanitize(ctx, query):
    """(address to open, held value kind/source). The untouched path does no history or provider work."""
    state = getattr(ctx, 'private_search', None)
    if state is None or normal(query) in state.given:
        return query, None
    if state.incomplete:
        if ctx.question and ctx.private_search.request_is_person and normal(query) == normal(ctx.question.strip()):
            return query, None
        return '', Value('private', '', state.incomplete)
    if not state.values and not state.words:
        return query, None
    search, positions = _query_spelling(query)
    matches = _matches(search, state)
    typed = [span for limits in matches.values() for span in limits]
    free = {}
    for key, value in state.words.items():
        if value.kind == 'name' and key in state.public_names:
            continue
        spans = [(a, b) for a, b in search.spans(key) if not any(x <= a and b <= y for x, y in typed)]
        if spans:
            free[value] = spans
    matches.update(free)
    if not matches:
        return query, None
    try:
        messages = tuple(SearchText(normal(text)) for text in author_messages(ctx))
    except Exception:
        messages = ()  # a read failure cannot authorize any private value
    # the end of a site's own name (".co.il", ".com") says where it is registered, never whom it is about
    a0, b0 = _site_ending(search.text)
    # a site whose address was already given (the person's link, a search, a page) may be read again: its name, also
    # when it is the business's own, tells that site nothing (owner, 16 Dec: their own site refused on the second read)
    host = HOST.match(search.text)
    if host and host[1] in state.given_sites:
        a0, b0 = host.span(1)
    matches = {v: kept for v, spans in matches.items()
               if (kept := spans if v.kind != 'name' else [(a, b) for a, b in spans if not (a0 <= a and b <= b0)])}
    if not matches:
        return query, None
    held = {v: spans for v, spans in matches.items() if not _author_wrote(v, messages)}
    if not held:
        return query, None
    value = min(held, key=lambda v: (held[v][0][0], v.kind, v.key))
    a, b = held[value][0]
    word = ' '.join(query[positions[a][0]:positions[b - 1][1]].split())
    if value.kind == 'link':
        word = RULE['kinds']['link']  # never echo credentials in the conversation
    line = RULE['held'].format(word=word, source=RULE['sources'][value.source])
    if line not in state.notices:
        state.notices.append(line)
    return '', value


SITE_ENDING = re.compile(r'(?:https?://)?(?:[^/?#@]*@)?[^/?#:@]+?((?:\.(?:ac|co|com|edu|gov|net|org))?\.[a-z]{2,24})\.?(?=[:/?#]|$)', re.I)


HOST = re.compile(r'(?:https?://)?(?:[^/?#@]*@)?([^/?#:@]+)', re.I)


def given_site(ctx, address):
    """The ledger of links holds this very address, as the person, a search or a page gave it: Kalmex put nothing in it,
    so it opens as it is; another address of the same site (a redirect) is checked behind its host."""
    state, host = getattr(ctx, 'private_search', None), HOST.match(normal(address or ''))
    if state is not None and host:
        state.given_sites.add(host[1])
        state.given.add(normal(unquote(address)))


def _site_ending(address):
    """(start, end) of the registry part of the address's host, (0, 0) when it has none."""
    found = SITE_ENDING.match(address)
    return found.span(1) if found else (0, 0)


async def check_address(ctx, url):
    from services.agent.work_read import PrivateSearchRefused

    if getattr(ctx, 'private_search', None) is None:
        return
    _, held = await filter_query(ctx, unquote(url))
    if held is not None:
        raise PrivateSearchRefused(held)


class Notice(str):
    """A code-authored privacy notice carried through the shared failure envelope."""


def notice(value):
    return RULE['refusal'].format(kind=RULE['kinds'][value.kind], source=RULE['sources'][value.source])
