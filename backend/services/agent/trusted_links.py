"""The one ledger of the links a page read may open (MERGE-BRAIN-WAVE fix round 3, BRAIN-TRUST).

A link is opened only when the ledger of the turn or the job holds it. Every entry keeps where it came from:

  person   a link in a message the person wrote, taken from its stored row       add_person_message(PersonMessage)
  page     an exact HTTPS anchor or sitemap entry from a read          add_page_link(url, page, label)

A page can offer whole addresses from its own site. The model cannot insert private data into an offered address:
the ledger compares the entire address and gives the reader only that address. Page prose, a model response, and
tool arguments never supply an entry. The reader checks the address again before any request.

A released turn keeps the entries it showed from the person or search, plus structured anchors from pages it
actually read. A later turn takes these entries from stored answers of the same chat, never from reply text.
Only a checkpoint of the same work can restore which page anchors that work has newly read; a later turn
cannot renew an anchor by quoting it. Redirect destinations remain local to the work that read them.

How an address is compared. Every address, one that goes into the ledger and one that asks to be
opened, is read once by the same `address_of` into an `Address`: scheme, host, port, path, query. Two addresses are
the same only when all five are equal. The host is compared whole: never as a part, a start or an end of another
host. The ledger keeps no words and compares no text.

  scheme   http or https, in small letters; an address typed without one is https
  host     small letters, the dots at its end dropped, in its IDNA form (the form the page reader resolves), so a
           look-alike letter of another alphabet is another host; `www.` is kept, so www.example.com and example.com
           are two hosts unless both were given
  port     the port of the scheme when none is written, so :443 on https is the same address and :8443 is not
  path     '/' when empty; the escapes of letters that need none are written out, the case is kept
  query    the same escapes written out, the case is kept; the fragment is dropped (it is never sent)
  refused  a user name or a password (@), a backslash, a percent sign in the host, a space or a control character,
           another scheme, a host that has no IDNA form, and (fix round 5) an invisible character anywhere in it,
           written out or as an escape (a direction mark, a zero-width character, any other format character:
           Unicode category Cf; refused, never dropped), a step of the path that is `.` or `..`, and an address
           whose text does not read back as the same five parts

The one text of an address (fix round 5). `Address.text` writes the five parts as one string, and `address_of` gives
an Address only when that string reads back as the same Address. The gate hands the page reader that string and
nothing else (never the string the model wrote), so the ledger and the reader cannot read two hosts out of one
string. The reader refuses any other form and asserts that it requests the same five parts (services/page_reader.py).

A link is cut out of a text (a message, a request) as a whole word, and what a word is and what is taken off it is
decided in one place (services/agent/words.py, BRAIN-LINKS). An invisible mark (Unicode Cf: a direction mark a Hebrew
keyboard puts after a link) at the two ends of that word is not part of the link and is taken off with the closing
punctuation; one inside the word is never taken off and the word is never split there, so "kalmex<mark>shop.co.il"
is refused whole and never read as shop.co.il. A direction control (an embedding, an override or an isolate) is
never taken off: a word that holds one, or that stands where an override is open, is refused whole, because the
person may see another address than the one written. A link written in full starts where its word starts and its
word holds one scheme, so no link is read out of the middle of a word. `address_of` itself takes nothing off.

An address typed without http is found as a whole word of the message. What is glued to it and is not part of
it is taken off before it is read, and nothing else is: punctuation at its start and its end (a dash, a colon, a
comma, a quote), and one Hebrew prefix word with its hyphen ("ב-example.com", "ל-", "מ-", "ה-", "ו-", "ש-", "כ-",
also two or three of these letters together, as in "וב-"). No other letter is ever taken off: "a-example.com" and
"א-example.com" are hosts of their own. What is left is read by `address_of` and compared whole, so
"ב-evilexample.com" is evilexample.com and never example.com.

A site alone (example.com) opens only that address, not every page under it: a search may return the first page of
a site, and a page must not get any other address of that site opened through it.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import urlsplit

from services.agent import words

PERSON, SEARCH, PAGE = 'person', 'search', 'page'
SOURCES = (PERSON, SEARCH)
KEPT = 200                  # entries kept with a job or a checkpoint


@dataclass(frozen=True)
class PersonMessage:
    """The words of one stored message of the person (a row of the chat's turns, or the message of this turn)."""
    text: str
    ref: str = ''


def search_links(data) -> list[str]:
    """The links a search returned: the address of each result and nothing else of it. The query is text the model
    wrote and a snippet is text of a page, so a link written there was not returned by the search. A page that was
    read (in the shape of a result, provider 'page') returned nothing: its text is a page's."""
    if not isinstance(data, dict) or data.get('provider') == 'page' or not isinstance(data.get('results'), list):
        return []
    return [row['url'] for row in data['results'] if isinstance(row, dict) and isinstance(row.get('url'), str)
            and row['url']]


@dataclass(frozen=True)
class Address:
    """One address as the ledger holds and compares it. Equal only when every part is equal."""
    scheme: str
    host: str
    port: int
    path: str
    query: str

    def text(self) -> str:
        """The one way this address is written: the string the page reader is handed. It reads back as this
        Address (`address_of` gives no Address whose text does not)."""
        port = '' if self.port == _DEFAULT_PORTS[self.scheme] else f':{self.port}'
        return f'{self.scheme}://{self.host}{port}{self.path}' + (f'?{self.query}' if self.query else '')


_DEFAULT_PORTS = {'http': 80, 'https': 443}
_SCHEME = re.compile(r'^[a-zA-Z][a-zA-Z0-9+.-]*://')
_LABEL = re.compile(r'^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$')
_LAST_LABEL = re.compile(r'^(?:[a-z]{2,63}|xn--[a-z0-9-]{1,59})$')


def _unseen(c: str) -> bool:
    """A character nobody sees in an address: a space, a control character or a format character (a direction mark,
    a zero-width character, a soft hyphen, a tag: Unicode category Cf)."""
    return c.isspace() or unicodedata.category(c) in ('Cc', 'Cf')


def address_of(text) -> Address | None:
    """The one reading of an address, for an entry of the ledger and for a link that asks to be opened. None when it
    is not an address the ledger can hold (the module's text lists what is refused). An Address is given only when
    its own text reads back as the same Address, so one string stands for it everywhere."""
    address = _read(text)
    if address is None or _read(address.text()) != address:
        return None
    return address


def _read(text) -> Address | None:
    from services.agent.checks import _ESCAPES, _decode_unreserved
    from services.page_reader import MAX_URL
    if not isinstance(text, str):
        return None
    u = text.strip()
    if not u or len(u) > MAX_URL or '\\' in u or any(_unseen(c) for c in u):
        return None                                         # an invisible character is refused, never dropped
    if not _SCHEME.match(u):
        u = 'https://' + u
    try:
        parts = urlsplit(u)
        host, port = parts.hostname or '', parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    if scheme not in _DEFAULT_PORTS or '@' in parts.netloc or '%' in host:
        return None
    if ':' in host:                                         # an IPv6 address, written in brackets
        host = f'[{host.lower()}]'
    else:
        try:
            host = host.lower().rstrip('.').encode('idna').decode('ascii').lower()
        except UnicodeError:
            return None
    if not host:
        return None
    decode = lambda s: _ESCAPES.sub(lambda m: _decode_unreserved(m.group(0)), s)  # noqa: E731
    path, query = decode(parts.path) or '/', decode(parts.query)
    if any(_unseen(c) for c in path + query) or any(step in ('.', '..') for step in path.split('/')):
        return None                                         # the same written as an escape; a step a client folds
    return Address(scheme, host, _DEFAULT_PORTS[scheme] if port is None else port, path, query)


def _typed_without_scheme(text: str) -> list[Address]:
    """The addresses written in a text without http (example.com/menu): each a whole word of the text whose host is
    a name with a dot and an ending of letters. Read once, here; the words themselves are not kept."""
    out = []
    for word in words.typed(text):                          # one written in full is read by `_given_in`
        address = address_of(word)
        if address is None or address in out:
            continue
        labels = address.host.split('.')
        if len(labels) >= 2 and all(_LABEL.match(part) for part in labels) and _LAST_LABEL.match(labels[-1]):
            out.append(address)
    return out


def _links_in(text: str) -> list[str]:
    """Every place a text writes a link in full, also inside a word: what is asked about (is it held?). This scan
    is wider than the way in (`_given_in`), so a link that was never given whole is found here and refused."""
    from services.agent.checks import URL
    out = []
    for u in URL.findall(text or ''):
        u = words.cut(u, words.LINK_CLOSING)
        if u not in out:
            out.append(u)
    return out


def _given_in(text: str) -> list[str]:
    """The links a message gives in full: the way into the ledger. Each is a whole word of the message
    (services/agent/words.py): it starts where its word starts, its word holds one scheme and no direction control."""
    return words.links(text)


class TrustedLinks:
    def __init__(self):
        self._entries: dict[Address, dict] = {}     # the address -> {'url', 'source', 'ref'}
        # the addresses the person wrote without http (example.com/menu), each read into an Address when the message
        # was added. The person's for this turn.
        self._typed: dict[Address, str] = {}
        self._read_anchors: dict[Address, dict] = {}

    # ------------------------------------------------------------------ adding
    def add_person_message(self, message: PersonMessage) -> list[str]:
        if not isinstance(message, PersonMessage):
            raise TypeError("only a stored message of the person adds the person's links")
        return self._add_said(message.text, PERSON, message.ref)

    def add_page_link(self, url: str, page: str, *, label: str | None = None) -> None:
        if not self.allows(page):
            return
        if label is None:                        # a checked redirect, only within this work
            self._add(url, PAGE, page)
            return
        entry = self._anchor(url, page, label)
        if entry is not None:
            address = address_of(url)
            self._entries.setdefault(address, entry)
            self._read_anchors[address] = entry

    @staticmethod
    def _anchor(url, page, label) -> dict | None:
        from services.page_reader import MAX_LINK_LABEL

        target, parent = address_of(url), address_of(page)
        if (target is None or parent is None or target.scheme != 'https' or not isinstance(label, str)
                or (target.scheme, target.host, target.port) != (parent.scheme, parent.host, parent.port)):
            return None
        return {'url': target.text(), 'source': PAGE, 'ref': parent.text(), 'label': label[:MAX_LINK_LABEL]}

    # ------------------------------------------------------------------ asking
    def allows(self, url: str) -> bool:
        return self.source_of(url) is not None

    def opens(self, url) -> str | None:
        """The one string a page read is handed for this link: the text of the address that was compared, when the
        ledger holds it; None when it does not. The link as it was written is never handed on."""
        want = address_of(url)
        return want.text() if want is not None and self.source_of(want.text()) is not None else None

    def source_of(self, url: str) -> str | None:
        """Where the ledger has this address from (one of its sources), or None when it does not hold it."""
        want = address_of(url)
        if want is None:
            return None
        entry = self._entries.get(want)
        return entry['source'] if entry else self._typed.get(want)

    def refused_in(self, text: str) -> list[str]:
        """The links written in a text that the ledger does not hold."""
        return [u for u in _links_in(text) if not self.allows(u)]

    # ------------------------------------------------------------------ kept as data
    def dump(self, *, include_typed=False) -> list[dict]:
        typed = [{'url': address.text(), 'source': source, 'ref': ''}
                 for address, source in self._typed.items() if include_typed and address not in self._entries]
        entries = [
            {**self._read_anchors[address], 'read_here': True}
            if address in self._read_anchors and entry['source'] == PAGE else dict(entry)
            for address, entry in self._entries.items()
        ]
        return (typed + entries)[-KEPT:]

    @classmethod
    def load(cls, rows, *, same_work=False) -> 'TrustedLinks':
        return cls().merge(rows, same_work=same_work)

    def merge(self, rows, *, same_work=False) -> 'TrustedLinks':
        if isinstance(rows, list):
            for row in rows[-KEPT:]:
                if not isinstance(row, dict) or not isinstance(row.get('url'), str):
                    continue
                url, source, ref = row['url'], row.get('source'), str(row.get('ref') or '')
                if source in SOURCES or (same_work and source == PAGE and 'label' not in row):
                    self._add(url, source, ref)
                elif source == PAGE:
                    anchor = self._anchor(url, ref, row.get('label'))
                    if anchor is not None:
                        address = address_of(url)
                        self._entries.setdefault(address, anchor)
                        if same_work and row.get('read_here') is True:
                            self._read_anchors[address] = anchor
        return self

    # ------------------------------------------------------------------ inside
    def _add_said(self, text, source: str, ref: str) -> list[str]:
        if not isinstance(text, str) or not text:
            return []
        for address in _typed_without_scheme(text):
            self._typed.setdefault(address, source)
        return [u for u in _given_in(text) if self._add(u, source, ref)]

    def _add(self, url: str, source: str, ref: str) -> bool:
        address = address_of(url)
        if address is None:
            return False
        self._entries.setdefault(address, {'url': url, 'source': source, 'ref': ref})
        return True
