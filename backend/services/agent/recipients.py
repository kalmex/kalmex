"""Who an outward action of the agent may go to: exact matching, never a search inside text.

A recipient is compared WHOLE against the addresses, phone numbers and values parsed out of records:

- an e-mail address is the full address (an optional display name and angle brackets dropped, case and outer
  spaces ignored, Unicode NFKC); "name@example.co" is not "name@example.com", "last@example.com" is not
  "first.last@example.com"; an address with characters outside ASCII (a look-alike letter) never matches an
  ASCII one and is never trusted for an automatic send; an address written after a Hebrew prefix and a hyphen
  ("ל-name@example.com", "ל־name@example.com") is the address without the prefix;
- a phone number is its digits (a local 0 prefix and the country code read as one number);
- anything else (a name, a handle) must equal one whole value of a record, or appear as whole words in a record
  or the owner's own message (case and spaces ignored); a name is never an address.

`known(texts)` collects these from tool results and messages; `matches(recipient, known)` is the only test. This
is the wide reading: it decides whether a recipient is seen at all (a card or a refusal), never an automatic send.

The plain reading (S18 - B6-P2, folded RECIPIENT-WORDS and RECIPIENT-WORDS-FIX; DESIGN 5.3) decides what counts as
the person's own words for an automatic send, and later for the source `person` of an envelope. The rule is an
allowlist over the raw text (no NFKC, no JSON decoding of a person's message), never a list of bad characters:

- a recipient word holds only the characters of its kind: an address ASCII letters, digits and `. _ % + - @`; a
  number ASCII digits with single plain spaces or `-` between groups and an optional leading `+`; a name letters of
  one script (each one its own compatibility form) with `-` only between letters;
- it stands whole between plain spaces, tabs, line ends and the visible breaks `,` `;` `:` and the Hebrew quotes
  (`'`, `"` and the backtick are never breaks), after at most opening brackets and one Hebrew prefix with its hyphen,
  before at most closing sentence punctuation;
- a line that holds a direction mark or control (LRM, RLM, ALM, LRE to RLO, LRI to PDI) gives nothing: the person
  may see its characters in another order; for the same reason a number of groups split by spaces, or an address
  that starts with a digit, counts only after left-to-right text (or none, in a left-to-right message): after
  right-to-left text the bidi algorithm draws its parts in another order;
- a word glued to a line break (no space on the other side) gives nothing: an address or a number split over lines;
- a hidden character inside a number breaks it whole, never into a shorter number.

`plain_reading(texts)` reads it; `checked(recipient, reading)` returns the exact address, number or name it
checked (None when it is not plainly there), so the address checked is the address used. `source(recipient, texts)` names the
source of DESIGN 4.3: `person` (plain), `person_unplain` (written whole but not plainly: marks, quotes, folds,
direction), or None. `envelope_addresses(value)` is the one reader of an envelope's address field (DESIGN 4.4, O6):
canonical ASCII addresses, the domain in lower case and the local part kept, a display name with no address in it.
"""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field

from services.agent import words

# a whole address: nothing that can belong to an address right before it or right after it
EMAIL = re.compile(r'(?<![\w.+\-@])[\w.+\-]{1,254}@[\w\-]{1,253}(?:\.[\w\-]{1,63}){1,8}(?![\w\-]|\.[\w\-])', re.UNICODE)
PHONE = re.compile(r'(?<![\w+])\+?\d[\d \-().]{6,30}\d(?!\w)')
DISPLAY = re.compile(r'^\s*(?:"?[^"<>]*"?\s*)?<\s*([^<>\s]+)\s*>\s*$')
COUNTRY = '972'          # the business's own country prefix for local numbers (the fixtures and the first market)


def _nfkc(text: str) -> str:
    return unicodedata.normalize('NFKC', str(text or '')).strip()


def email_of(value: str) -> str | None:
    """The address of a recipient, normalised; None when it is not an e-mail address."""
    s = _nfkc(value)
    if s.lower().startswith('mailto:'):
        s = s[7:]
    m = DISPLAY.match(s)
    if m:
        s = m.group(1)
    s = s.strip().strip('.,;').lower()
    if s.count('@') != 1 or ' ' in s:
        return None
    local, domain = s.split('@')
    if not local or '.' not in domain or domain.startswith('.') or domain.endswith('.'):
        return None
    return s


def phone_of(value: str) -> str | None:
    s = _nfkc(value)
    if any(c.isalpha() for c in s):
        return None
    digits = re.sub(r'\D', '', s)
    if len(digits) < 7:
        return None
    if digits.startswith('00'):
        digits = digits[2:]
    if digits.startswith('0') and len(digits) in (9, 10):
        digits = COUNTRY + digits[1:]
    return digits


def plain(value: str) -> str:
    return re.sub(r'\s+', ' ', _nfkc(value)).lower()


def _values(obj, out: list[str]):
    if isinstance(obj, dict):
        for v in obj.values():
            _values(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _values(v, out)
    elif isinstance(obj, str):
        out.append(obj)


class Known:
    def __init__(self):
        self.emails: set[str] = set()
        self.phones: set[str] = set()
        self.values: set[str] = set()
        self.texts: list[str] = []


def known(texts) -> Known:
    """Every whole address, phone number and value in these texts (tool results as JSON, or plain messages)."""
    k = Known()
    for text in ([texts] if isinstance(texts, str) else texts or []):
        text = text or ''
        strings: list[str] = []
        try:
            _values(json.loads(text), strings)
        except (ValueError, TypeError):
            strings = [text]
        for s in strings:
            for m in EMAIL.finditer(_nfkc(s)):
                # also without a Hebrew prefix glued to it with a hyphen ("ל-name@example.com"): the one reading of
                # what is glued to a word (services/agent/words.py), as for a link
                for written in (m.group(0), words.after_prefix(m.group(0))):
                    e = email_of(written)
                    if e:
                        k.emails.add(e)
            for m in PHONE.finditer(s):
                p = phone_of(m.group(0))
                if p:
                    k.phones.add(p)
            if len(s) <= 200:
                k.values.add(plain(s))
            k.texts.append(plain(s))
    return k


def matches(recipient: str, k: Known, *, ascii_only: bool = False) -> bool:
    """True when the recipient is exactly one of the known addresses, numbers or values."""
    e = email_of(recipient)
    if e is not None:
        if ascii_only and not e.isascii():
            return False
        return e in k.emails
    p = phone_of(recipient)
    if p is not None:
        return p in k.phones
    name = plain(recipient)
    if not name or '@' in name:
        return False
    if name in k.values:
        return True
    words = re.compile(r'(?<![\w@.])' + re.escape(name) + r'(?![\w@])')
    return any(words.search(t) for t in k.texts)


# ================================================================== the plain reading

BREAKS = frozenset(' \t,;:\u00ab\u00bb\u05f4')          # visible breaks between recipient words
OPENING = '(<['                                         # taken off the start of a word
CLOSING = '.,;:!?)]>'                                   # taken off the end of a word (sentence punctuation)
DIRECTION_MARKS = frozenset('\u200e\u200f\u061c') | words.DIRECTION   # LRM, RLM, ALM and every bidi control
_LINES = re.compile(r'\r\n|\r|\n')
_WORD = re.compile('[^ \t,;:\u00ab\u00bb\u05f4]+')
_NUMBER = re.compile(r'\+?[0-9]+(?:[ \-][0-9]+)*')
# anchored: never a search. An apostrophe is part of an address (o'brien@example.com) only between two runs of its
# other characters: a quote mark glued to either end of an address is a quote, never part of it
_PLAIN_ADDRESS = re.compile(r"\A([A-Za-z0-9._%+\-]+(?:'[A-Za-z0-9._%+\-]+)*)@([A-Za-z0-9.\-]+)\Z")
_ENVELOPE_ADDRESS = re.compile(r"\A([A-Za-z0-9._%+'\-]+)@([A-Za-z0-9.\-]+)\Z")
_LABEL = re.compile(r'\A[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?\Z')
_PREFIX_LETTERS = frozenset('\u05d1\u05dc\u05de\u05d4\u05d5\u05e9\u05db')
MIN_DIGITS, MAX_DIGITS = 7, 15


def _canonical(local: str, domain: str) -> str | None:
    """local@domain with the domain in lower case, or None when it is no address: a local part with a dot at an end
    or two in a row, a domain of fewer than two labels, a label that starts or ends with `-`, a top label that is
    not letters."""
    if not local or local[0] == '.' or local[-1] == '.' or '..' in local or len(local) > 64:
        return None
    labels = domain.split('.')
    if len(labels) < 2 or len(domain) > 253 or not all(_LABEL.fullmatch(x) for x in labels):
        return None
    if not labels[-1].isalpha() or len(labels[-1]) < 2:
        return None
    return f'{local}@{domain.lower()}'


def _strong(text: str) -> str | None:
    """The direction of the first strongly directional character of a text: 'L', 'R' (R or AL), or None."""
    for c in text:
        kind = unicodedata.bidirectional(c)
        if kind == 'L':
            return 'L'
        if kind in ('R', 'AL'):
            return 'R'
    return None


def _plain_address(word: str) -> str | None:
    m = _PLAIN_ADDRESS.fullmatch(word)
    return _canonical(m.group(1), m.group(2)) if m else None


def _script(c: str) -> str | None:
    try:
        return unicodedata.name(c).split(' ')[0]
    except ValueError:
        return None


def _name_word(word: str) -> bool:
    """Letters of one script, each its own compatibility form, with `-` only between letters."""
    if not word or word[0] == '-' or word[-1] == '-' or '--' in word:
        return False
    scripts = set()
    for c in word:
        if c == '-':
            continue
        category = unicodedata.category(c)
        if not category.startswith('L') or category == 'Lm' or unicodedata.normalize('NFKC', c) != c:
            return False
        scripts.add(_script(c))
    return len(scripts) == 1 and None not in scripts


def _after_prefix(word: str) -> str:
    m = words.HEBREW_PREFIX.match(word)
    return word[m.end():] if m and m.end() < len(word) else word


def _bare(word: str) -> str:
    """A word without the opening brackets at its start, the sentence punctuation at its end and one Hebrew prefix
    with its hyphen. Nothing else is taken off: anything else in the word stays and makes it not plain."""
    return _after_prefix(word.lstrip(OPENING).rstrip(CLOSING))


@dataclass
class Plain:
    """What texts say plainly: whole addresses, whole numbers (normalised by `phone_of`) and the name words of each
    line, each with whether it is joined to the word before by one plain space."""
    addresses: set = field(default_factory=set)
    phones: set = field(default_factory=set)
    lines: list = field(default_factory=list)       # per line: [(name word in lower case or None, joined)]

    def add(self, text: str) -> 'Plain':
        lines = _LINES.split(text or '')
        base = _strong(text or '') or 'L'           # the message's direction, as the chat draws it (dir auto)
        for i, line in enumerate(lines):
            if not line or any(c in DIRECTION_MARKS for c in line):
                continue                            # the person may see this line in another order: nothing from it
            glued_before = i > 0 and lines[i - 1] != '' and lines[i - 1][-1] not in BREAKS
            glued_after = i + 1 < len(lines) and lines[i + 1] != '' and lines[i + 1][0] not in BREAKS
            row, end = [], None
            for m in _WORD.finditer(line):
                joined = end is not None and line[end:m.start()] == ' '
                end = m.end()
                if (m.start() == 0 and glued_before) or (m.end() == len(line) and glued_after):
                    row.append((None, joined))      # glued to a line break: maybe split over two lines
                    continue
                word = _bare(m.group())
                if '@' in word:
                    address = _plain_address(word)
                    lead = m.group().lstrip(OPENING)
                    body = lead.rstrip(CLOSING)
                    before = line[:m.start() + len(m.group()) - len(lead) + len(body) - len(word)]
                    if address and (word[0].isalpha() or (_strong(before[::-1]) or base) == 'L'):
                        self.addresses.add(address)     # a digit-led address after right-to-left text may be drawn
                                                        # in another order (the bidi algorithm): not plain
                    row.append((None, joined))
                else:
                    row.append((word.lower() if _name_word(word) else None, joined))
            self.lines.append(row)
            self._numbers(line, glued_before, glued_after, base)
        return self

    def _numbers(self, line: str, glued_before: bool, glued_after: bool, base: str = 'L') -> None:
        """Whole numbers: a run of ASCII digit groups that starts and ends at a visible break (after at most opening
        brackets or one Hebrew prefix with its hyphen, before at most closing punctuation). A run that does not is
        no number, and no part of it is one. Groups split by spaces count only after left-to-right text (or none, in a
        left-to-right message): after right-to-left text the bidi algorithm draws the groups in reverse order."""
        for m in _NUMBER.finditer(line):
            start, end = m.start(), m.end()
            while start > 0 and line[start - 1] in OPENING:
                start -= 1
            if start > 0 and line[start - 1] in '-\u05be':
                k = start - 1
                while k > 0 and line[k - 1] in _PREFIX_LETTERS:
                    k -= 1
                if 1 <= start - 1 - k <= 3:
                    start = k
            before = (start == 0 and not glued_before) or (start > 0 and line[start - 1] in BREAKS)
            while end < len(line) and line[end] in CLOSING:
                end += 1
            after = (end == len(line) and not glued_after) or (end < len(line) and line[end] in BREAKS)
            digits = re.sub('[^0-9]', '', m.group())
            one_order = ' ' not in m.group() or (_strong(line[:m.start()][::-1]) or base) == 'L'
            if before and after and one_order and MIN_DIGITS <= len(digits) <= MAX_DIGITS:
                self.phones.add(phone_of(m.group()))

    def has_name(self, name_words: list[str]) -> bool:
        n = len(name_words)
        for row in self.lines:
            for i in range(len(row) - n + 1):
                if all(row[i + j][0] == name_words[j] for j in range(n)) and all(row[i + j][1] for j in range(1, n)):
                    return True
        return False


def plain_reading(texts) -> Plain:
    """The plain reading of these raw texts (a message of the person, a stated fact, a string of a record row)."""
    out = Plain()
    for text in ([texts] if isinstance(texts, str) else texts or []):
        if isinstance(text, str):
            out.add(text)
    return out


def checked(recipient, reading: Plain) -> str | None:
    """The exact address, number or name this recipient is, when the plain reading holds it whole; else None. An
    address is compared in its canonical form (the domain in lower case, the local part as written)."""
    if not isinstance(recipient, str):
        return None
    r = recipient.strip(' \t')
    if not r:
        return None
    if '@' in r:
        try:
            found = envelope_addresses(r)
        except AddressRefused:
            return None
        if len(found) != 1:
            return None
        return found[0][0] if found[0][0] in reading.addresses else None
    if _NUMBER.fullmatch(r):
        p = phone_of(r)
        return p if p is not None and p in reading.phones else None
    name = r.split(' ')
    if all(_name_word(w) for w in name) and len({_script(c) for c in r if c not in ' -'}) == 1:
        return r if reading.has_name([w.lower() for w in name]) else None
    return None


def _loose(word: str) -> str:
    """A word as it may look: compatibility forms folded, invisible marks and controls dropped, quotes, brackets,
    punctuation and a prefix taken off. Used only to name a recipient `person_unplain` (a choice the person sees with
    its characters escaped), never to allow anything."""
    folded = ''.join(c for c in unicodedata.normalize('NFKC', word) if unicodedata.category(c) not in ('Cf', 'Cc'))
    return _bare(words.after_prefix(folded.lstrip(OPENING + '"\'`').rstrip(CLOSING + '"\'`')))


def _domain_lower(address: str) -> str:
    local, _, domain = address.rpartition('@')
    return f'{local}@{domain.lower()}'


def source(recipient, texts) -> str | None:
    """DESIGN 4.3 for the person's own messages: `person` when written plainly, `person_unplain` when written whole
    but not plainly (quotes, marks, folds, direction), else None (never a part of a longer word)."""
    texts = [texts] if isinstance(texts, str) else [t for t in texts or [] if isinstance(t, str)]
    if checked(recipient, plain_reading(texts)) is not None:
        return 'person'
    if not isinstance(recipient, str) or not recipient.strip():
        return None
    want = recipient.strip()
    if '@' in want:
        try:
            found = envelope_addresses(want)
            want = found[0][0] if len(found) == 1 else want
        except AddressRefused:
            pass
        want = _domain_lower(want)
    for text in texts:
        for w in re.split('[\\s,;:\u00ab\u00bb\u05f4]+', text):
            seen = _loose(w)
            if '@' in want:
                if '@' in seen and _domain_lower(seen) == want:
                    return 'person_unplain'
            elif seen and seen.lower() == want.lower():
                return 'person_unplain'
    if '@' not in want and phone_of(want) is not None:
        loose = ''.join(c for c in unicodedata.normalize('NFKC', '\n'.join(texts)) if unicodedata.category(c) != 'Cf')
        if phone_of(want) in known([loose]).phones:
            return 'person_unplain'
    return None


# ================================================================== the envelope's address field (DESIGN 4.4, O6)

class AddressRefused(ValueError):
    """An address field that cannot stand on an envelope, with its plain code."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _entries(value: str) -> list[str]:
    """The entries of a field, split at the commas outside a quoted name and outside angle brackets."""
    out, cur, quoted, angled = [], '', False, False
    for c in value:
        if c == '"' and not angled:
            quoted = not quoted
        elif c == '<' and not quoted:
            angled = True
        elif c == '>' and not quoted:
            angled = False
        if c == ',' and not quoted and not angled:
            out.append(cur)
            cur = ''
        else:
            cur += c
    out.append(cur)
    return out


def _entry(part: str) -> tuple[str, str]:
    s = part.strip(' \t')
    if s.lower().startswith('mailto:'):
        s = s[7:]
    name, address = '', s
    m = re.fullmatch(r'(.*?)[ \t]*<([^<>]*)>', s, re.S)
    if m:
        name, address = m.group(1).strip(' \t'), m.group(2)
        if len(name) >= 2 and name[0] == name[-1] == '"':
            name = name[1:-1]
        if any(unicodedata.category(c) in ('Cc', 'Cf', 'Zl', 'Zp') for c in name) or any(c in '<>"' for c in name):
            raise AddressRefused('name_not_plain')
        if '@' in name:
            raise AddressRefused('name_holds_address')
    am = _ENVELOPE_ADDRESS.fullmatch(address)
    canonical = _canonical(am.group(1), am.group(2)) if am else None
    if canonical is None:
        raise AddressRefused('address_not_plain')
    return canonical, name


def envelope_addresses(value) -> list[tuple[str, str]]:
    """The (address, display name) entries of one address field of an envelope, each canonical, or AddressRefused
    with its code: `address_not_plain`, `name_holds_address`, `name_not_plain`."""
    if not isinstance(value, str) or not value.strip(' \t'):
        raise AddressRefused('address_not_plain')
    return [_entry(part) for part in _entries(value)]


def values_of(tool, content) -> list[str]:
    """The recipient values of one action's content, as its tool declares them (ToolSpec.recipients): the one reading
    of who an action goes to. `tool`: a ToolSpec or a tool's name."""
    from services.agent.tools import BY_NAME
    spec = BY_NAME.get(str(tool or '')) if isinstance(tool, str) or tool is None else tool
    if spec is None or not spec.recipients or not isinstance(content, dict):
        return []
    out = []
    for key in spec.recipients:
        value = content.get(key)
        for v in (value if isinstance(value, list) else [value]):
            if v not in (None, ''):
                out.append(str(v))
    return out


def canonical(recipient) -> str | None:
    """`mail:<address>` or `tel:<digits>` for a recipient written in the one plain form, else None."""
    if not isinstance(recipient, str) or not recipient:
        return None
    if _PLAIN_ADDRESS.fullmatch(recipient):
        try:
            found = envelope_addresses(recipient)
        except AddressRefused:
            return None
        return f'mail:{found[0][0]}' if len(found) == 1 and not found[0][1] else None
    if _NUMBER.fullmatch(recipient):
        digits = re.sub('[^0-9]', '', recipient)
        if MIN_DIGITS <= len(digits) <= MAX_DIGITS:
            if recipient.startswith('+') and digits.startswith('0'):
                # `+0...` is no country code: it is read as written, never as the local number without the `+`
                # (delta check L-c), so it is known only when the records hold that exact form
                return f'tel:+{digits}'
            number = phone_of(recipient)
            return f'tel:{number}' if number else None
    return None
