"""The word checks: each reads a text and says what is in it. None changes, holds or drops a word of it.

  contacts     the e-mail addresses, links and phone numbers of a reply that nothing the reply was written from holds
  names        an internal name (a tool, a table, a helper), for the reply's record
  unrecorded   a reply that says Kalmex did something no record of the turn or the chat holds
  page_notes   the address of an opened page a reply names, and the plain line for one it did not open

services/agent/evidence/ladder.py runs them on a reply and writes Kalmex's own line under it.
"""
from __future__ import annotations

import functools
import json
import re
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from services.agent.tools import BY_NAME

EMAIL = re.compile(r'(?<![\w.+-])[\w.+-]{1,254}@[\w-]{1,253}(?:\.[\w-]{1,63}){1,8}')
URL = re.compile(r'https?://[^\s<>()\[\]"\'`]+')
PHONE = re.compile(r'(?<![\w.])\+?\d[\d \-]{7,30}\d(?![\w.])')
NUMBER = re.compile(r'\d[\d,]*(?:\.\d+)?')


def _clean_url(u: str) -> str:
    return u.rstrip('.,;:!?)')


_BIDI_MARKS = re.compile('[\u200e\u200f\u202a-\u202e\u2066-\u2069]')
_ESCAPES = re.compile(r'(?:%[0-9A-Fa-f]{2})+')
_UNRESERVED = frozenset('ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~')


def _decode_unreserved(run: str) -> str:
    """A run of %XX escapes with the letters that need no escaping written out (unreserved ASCII and whole UTF-8
    characters, such as a Hebrew path); an escaped reserved character (%2F, %3F, %23 ...) stays escaped."""
    data = bytes(int(run[i + 1:i + 3], 16) for i in range(0, len(run), 3))
    out, i = [], 0
    while i < len(data):
        b = data[i]
        if b < 0x80:
            out.append(chr(b) if chr(b) in _UNRESERVED else f'%{b:02X}')
            i += 1
            continue
        size = 2 if b >> 5 == 0b110 else 3 if b >> 4 == 0b1110 else 4 if b >> 3 == 0b11110 else 0
        try:
            out.append(data[i:i + size].decode('utf-8') if size else '')
        except UnicodeDecodeError:
            size = 0
        if not size:
            out.append(f'%{b:02X}')
            size = 1
        i += size
    return ''.join(out)


def link_key(url: str) -> str:
    """One link however it is escaped: percent-encoded or in plain letters (Hebrew paths are returned encoded and read
    decoded), with or without a leading www and invisible direction marks. Everything else that can change where it
    leads stays distinct: the scheme, the port, the case of the path and the query, the fragment, an escaped reserved
    character."""
    u = _clean_url(_BIDI_MARKS.sub('', url or ''))
    try:
        parts = urlsplit(u)
        host = (parts.hostname or '').lower()
        port = parts.port
    except ValueError:
        return u
    host = host[4:] if host.startswith('www.') else host
    decode = lambda s: _ESCAPES.sub(lambda m: _decode_unreserved(m.group(0)), s)  # noqa: E731
    return (f'{parts.scheme.lower()}://{host}{f":{port}" if port is not None else ""}{decode(parts.path)}'
            + (f'?{decode(parts.query)}' if parts.query else '') + (f'#{decode(parts.fragment)}' if parts.fragment else ''))


# Dates and clock times are not figures an amount is worked out from (today's date and time are in every turn's
# context; summing their parts could "explain" any invented amount).
CLOCK = re.compile(r'\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?'
                   r'|\b\d{1,2}:\d{2}(?::\d{2})?\b|\b\d{1,2}[./]\d{1,2}[./]\d{2,4}\b')


@functools.lru_cache(maxsize=512)        # a record is read once per turn, not once per sentence checked against it
def _numbers(text: str) -> list[float]:
    out = []
    for m in NUMBER.findall(CLOCK.sub(' ', text or '')):
        try:
            out.append(float(m.replace(',', '')))
        except ValueError:
            pass
    return out


def _kept_signs(text: str) -> str:
    text = re.sub(r'\\u00([0-7][0-9a-fA-F])', lambda m: chr(int(m[1], 16)), text)
    return re.sub(r'\\[nrt]', '\n', text)


def contacts(reply: str, groups: list, *, link_groups=None, opened_pages=()) -> list[str]:
    """The e-mail addresses, links and phone numbers of the reply that no record holds, each as written, in order."""
    # a read is kept as JSON text: its line break stands there as two signs, and "\\nana@acme.example" is not "nana@acme.example"
    # (nor is the kept sign of "<", a "\u003c", a part of the address after it: "Dana <dana@acme.example>")
    reply = reply or ''
    joined = _kept_signs('\n'.join(groups))
    link_text = joined if link_groups is None else _kept_signs('\n'.join(link_groups))
    links = {link_key(u) for u in [*URL.findall(link_text), *opened_pages]}
    link_text = link_text.lower()
    held = {e.lower() for e in EMAIL.findall(joined)}      # whole addresses: a longer address is never counted as the shorter one inside it
    digits_src = re.sub(r'\D', '', joined)
    found = [(m.start(), m[0]) for m in EMAIL.finditer(reply) if m[0].lower() not in held]
    for m in URL.finditer(reply):
        url = _clean_url(m[0])
        if url.lower() not in link_text and url.lower().rstrip('/') not in link_text and link_key(url) not in links:
            found.append((m.start(), url))
    # a number right before the end of a sentence is one too ("Call 03-555-1243.")
    for m in PHONE.finditer(_SENTENCE_END_DIGIT.sub(lambda m: ' ' * len(m[0]), reply)):
        d = re.sub(r'\D', '', m[0])
        if len(d) >= 9 and d not in digits_src:
            found.append((m.start(), m[0].strip()))
    return list(dict.fromkeys(text for _, text in sorted(found)))


_SENTENCE_END_DIGIT = re.compile(r'(?<=\d)[.!?]+(?=\s|$)')


_INNER_IDENTIFIER = r'[a-z]+(?:[._][a-z]+)+'
# a start boundary and a possessive scheme run: linear on a long word (never read to its end from every position)
_WEB_ADDRESS = r'(?<![a-z\d+.-])(?:[a-z][a-z\d+.-]*+://|www\.)[^\s<>()]+'
_INNER_BOUNDARY = r'(?<![\w./@\\-])({})(?![\w/@\\-]|\.[\w.])'
_INNER_TOKEN = re.compile(_WEB_ADDRESS + '|' + _INNER_BOUNDARY.format(_INNER_IDENTIFIER), re.I)

@lru_cache(maxsize=1)
def internal_names() -> frozenset[str]:
    from services.ai.conformance import WEATHER
    from services.registry import look

    from services.mind import tools
    keys = set(BY_NAME) | {tool.name for tool in tools.offered()}
    keys.add(WEATHER.name)
    keys.update(look.registry()['internal'])
    for key, item in look.items().items():
        keys.add(key)
        keys.update(item.get('tables') or ())
    return frozenset(key.lower() for key in keys if re.fullmatch(_INNER_IDENTIFIER, key, re.I))


@lru_cache(maxsize=8)
def _internal_words(lang: str) -> re.Pattern:
    from services.agent.evidence import lexicon

    phrases = sorted(lexicon.words(lang)['internal_words'], key=len, reverse=True)
    alternatives = '|'.join(map(re.escape, phrases))
    return re.compile(_WEB_ADDRESS + '|' + _INNER_BOUNDARY.format(alternatives or r'(?!)'), re.I)


def names(reply: str, lang: str = 'en') -> list[str]:
    """Internal identifiers and phrases in the reply."""
    keys = internal_names()
    found = {token for match in _INNER_TOKEN.finditer(reply or '')
             if (token := match.group(1)) and token.lower() in keys}
    found.update(match.group(1) for match in _internal_words(lang).finditer(reply or '') if match.group(1))
    return sorted(found)


def _cited_pages(text, scope) -> tuple[list, list]:
    """(address as named, its url) of every opened page the text names by its site alone, and the sites it names that a
    search found and nobody opened. A bare host can cite an opened page. A full link needs its exact destination."""
    from services.agent import words as tokens
    from services.agent.trusted_links import address_of
    if '.' not in text:
        return [], []
    opened = {address_of(url): url for url in scope.opened_pages}
    known = dict(opened)
    for read in scope.reads:
        if read.page:
            for key in ('url', 'final_url'):
                if url := read.page.get(key):
                    known.setdefault(address_of(url), url)
    if not known:
        return [], []
    hosts = {a.host.removeprefix('www.') for a in opened if a}
    cited, links, closed = set(), [], []
    for token in tokens.words(text):
        site = tokens.unglued(token)
        if '.' not in site:
            continue
        bare = not any(c in site for c in '/:?#')
        address = address_of(site)
        if bare and address:
            host = address.host.removeprefix('www.')
            address = next((a for a in known if a and a.host.removeprefix('www.') == host), None)
        if not address or address not in known or address in cited:
            continue
        cited.add(address)
        if address in opened:
            if bare:
                links.append(opened[address])
        elif not (bare and address.host.removeprefix('www.') in hosts):
            closed.append(address.text())
    return links, closed


def page_notes(text, scope, before) -> list[tuple[int, str]]:
    """What code adds to a unit that cites an opened page by its site alone, as (where, words): its address."""
    from services.brain.words import words
    links = [url for url in _cited_pages(text, scope)[0] if url not in text and url not in before]
    end = len(text.rstrip().rstrip('.!?'))
    return [(end, words('chat.page_opened', claim='', url=', '.join(links)))] if links else []


def unopened_sites(text, scope) -> list[str]:
    """The sites a whole reply names that a search found and nobody opened, each once."""
    from services.brain.words import words
    return [site for site in dict.fromkeys(_cited_pages(text, scope)[1])
            if words('chat.page_unopened', site=site) not in text]


# ------------------------------------------------------------------ what a reply says Kalmex did

def _phrase(text: str) -> str:
    """One phrase of the claim words as a pattern: a space is any white space, (a|b) one of the choices, [a] may be
    left out; matched whole."""
    out = [{'[': '(?:', ']': ')?', '(': '(?:', ')': ')', '|': '|', ' ': r'\s+'}.get(ch) or re.escape(ch) for ch in text]
    return r'\b' + ''.join(out) + r'\b'


def _alt(phrases) -> str:
    return '(?:' + '|'.join(_phrase(p) for p in phrases) + ')'


def _claim_words() -> dict:
    return json.loads(Path(__file__).with_name('claim_words.json').read_text(encoding='utf-8'))


@lru_cache(maxsize=1)
def receipts() -> dict:
    """{the words key of a receipt line code writes: the kinds of act it is the receipt of}."""
    return {key: tuple(kinds) for key, kinds in _claim_words()['receipts'].items() if key != 'about'}


@lru_cache(maxsize=4)
def _acts(lang: str) -> tuple:
    """(acts, the words before that make one no report, the same for a state, a reply that is nothing but "Done."), built
    from the claim words. An act is
    (kinds, the person's own sentence patterns, the state patterns, the whole-unit pattern, is it about memory)."""
    data = _claim_words().get(lang)
    if not data:
        return (), None, None, None
    between = rf'\s+(?:{_alt(data["adverbs"])}\s+){{0,2}}'
    first, will = _alt(data['first']) + between, _alt(data['will']) + r'\s+'
    end = r'(?=\s*(?:$|[.,;:!)]|' + _alt(data['noun_end']) + '))'
    adjectives = rf'(?:(?!{_alt(data["not_inside"])})[\w\'-]+\s+){{0,2}}'
    world = rf'(?!\s+(?:\S+\s+){{0,3}}?{_alt(data["not_after"])})'
    acts = []
    for act in data['acts']:
        own = [first + _alt(act['said'])]
        if act.get('made'):
            own.append(first + _alt(act['made']) + r'\s+' + _alt(data['determiners']) + r'\s+' + adjectives
                       + _alt(act['things']) + end)
        if act.get('will'):
            own.append(will + _alt(act['will']))
        if act.get('anywhere'):
            own.append(_alt(act['anywhere']))
        state = []
        if act.get('owned'):
            for who, said in (('your|the', act['state']), ('your', act['state_your'])):
                if said:
                    state.append(rf'\b(?:{who})\s+{adjectives}{_alt(act["owned"])}(?:\s+(?:to|with|for)\s+(?:\S+\s+){{0,2}}?\S+)?'
                                 rf'\s+(?:{_alt(data["adverbs"])}\s+)?{_alt(said)}{world}')
        acts.append((frozenset(act['kinds']), re.compile('|'.join(own), re.I),
                     re.compile('|'.join(state), re.I) if state else None,
                     re.compile(rf'(?:{_alt(data["openers"])}\s*[,.:-]\s*)?' + _alt(act['alone']) + r'(?:\s+to\s+[A-Z]\S*(?:\s+[A-Z]\S*)?)?[.!]*') if act.get('alone') else None,
                     act.get('memory') is True))
    before = lambda words: re.compile(r"(?:\w+n't\b|" + _alt(words) + ')', re.I)  # noqa: E731
    return (tuple(acts), before(data['not_before']), before([*data['not_before'], *data['not_before_state']]),
            re.compile(_alt(data['whole']), re.I))


_QUOTED = re.compile(r'"[^"\n]*"|\u201c[^\u201d\n]*\u201d|\u00ab[^\u00bb\n]*\u00bb|`[^`\n]*`')
_MARKS = re.compile(r'[*_~#]+|[\u2705\u2713\u2714\u2611]\ufe0f?')
_RULE = re.compile(r'\s*[-*_]{3,}\s*')


def spoken(text: str, lang: str = 'en') -> list[tuple[str, bool]]:
    """The sentences of a reply that are Kalmex speaking to the person, each with whether it is a list item. Left out,
    by the form of the text alone: quoted words, a quoted block, code, a table, a letter (from the line that greets
    someone on, "Hi Dana," alone on its line) and a text put under a line that opens it ("Here is the post:"), up to a
    dividing line."""
    from services.agent.evidence import sentences
    out, code, shown, opened = [], False, False, False
    for line in str(text or '').split('\n'):
        bare = line.strip()
        if bare.startswith('```'):
            code = not code
            continue
        if code or not bare:
            continue
        if _RULE.fullmatch(bare):
            shown = opened = False
            continue
        item = sentences.is_item(line)
        if opened and not item:
            shown = True                        # a line that opens something, and no list under it: a text it presents
        opened = False
        if shown or bare.startswith(('>', '|')):
            continue
        clean = _MARKS.sub('', bare).strip()
        if clean.endswith(',') and len(clean.split()) <= 5:
            shown = True
            continue
        opened = clean.endswith(':')
        for sentence in sentences.split(_QUOTED.sub(' ', clean), lang):
            if sentence.strip():
                out.append((sentence.strip(), item))
    return out


def unrecorded(reply: str, done, *, question: str = '', reported: bool = False, lang: str = 'en') -> str | None:
    """The first sentence in which Kalmex says it did something that nothing in `done` supports, or None. `done`: the
    kinds and tools of the records of this turn and this chat that say something was done ('*': a record that could be
    any of them). `reported`: the turn read records, so "your meeting has been moved" may be what they say. `question`:
    asked about its memory, Kalmex may speak of an earlier turn."""
    acts, before, before_state, whole = _acts(lang)
    if '*' in done:
        return None
    said = spoken((reply or '').replace('\u2019', "'"), lang)
    if len(said) == 1 and not done and whole is not None and whole.fullmatch(said[0][0].rstrip('.! ')):
        return said[0][0]
    for sentence, item in said:
        if sentence.endswith('?'):
            continue
        for kinds, own, state, alone, memory in acts:
            if kinds & set(done) or (memory and '?' in question):
                continue
            hit = own.search(sentence)
            if hit and not before.search(sentence[:hit.start()]):
                return sentence
            if item or reported:
                continue
            if state is not None and (hit := state.search(sentence)) and not before_state.search(sentence[:hit.start()]):
                return sentence
            if alone is not None and alone.fullmatch(sentence[:1].lower() + sentence[1:]):
                return sentence
    return None
