"""The one reading of a word of a text and of what is glued to it (BRAIN-LINKS).

A link and a recipient are cut out of a text (a message of the person, a request, a record) as whole words. What a
word is, what is taken off it and when it is refused whole is decided here and nowhere else, so the ledger of links
(services/agent/trusted_links.py) and the recipients (services/agent/recipients.py) cannot read one text in two ways.

  word        a run of characters between spaces, brackets and quotes (`WORD`)
  taken off   at the two ends only, never inside: the invisible marks (Unicode Cf other than the direction controls:
              a direction mark a Hebrew keyboard puts after a link, a zero-width character, a soft hyphen, a tag),
              the punctuation a sentence glues there, and one Hebrew prefix with its hyphen at the start ("ב-", "ל־",
              "וב-"), with the marks right after it
  refused     a word that holds a direction control (an embedding, an override or an isolate, U+202A to U+202E and
              U+2066 to U+2069) anywhere, at its ends or inside, and a word that stands where an override is still
              open on its line: the person may see its letters in another order than the one that would be opened
  a link      written in full, it starts where its word starts (after what is taken off) and its word holds one
              scheme: a link is never read out of the middle of a word, and "https://a.com/?u=https://b.com/" gives
              no link (not the whole, not the second)

Nothing here reads an address: `trusted_links.address_of` does, and it takes nothing off.
"""
from __future__ import annotations

import re
import unicodedata

WORD = re.compile(r'[^\s<>()\[\]"\'`]+')                  # the run of characters a link is found in (as checks.URL)

_EMBEDDINGS = '\u202a\u202b'                                # closed by U+202C
OVERRIDES = '\u202d\u202e'                                  # closed by U+202C: the letters are shown in another order
_ISOLATES = '\u2066\u2067\u2068'                            # closed by U+2069
_POP, _POP_ISOLATE = '\u202c', '\u2069'
DIRECTION = frozenset(_EMBEDDINGS + OVERRIDES + _ISOLATES + _POP + _POP_ISOLATE)
_LINE_END = re.compile('[\n\r\x1c-\x1e\x85\u2029]')         # where every open direction control ends

# the Hebrew prefix letters that are written before a foreign word with a hyphen (in, to, from, the, and, that, as):
# one to three of them, then a hyphen or the Hebrew hyphen. Only these letters; any other letter is part of the word
HEBREW_PREFIX = re.compile('^[\u05d1\u05dc\u05de\u05d4\u05d5\u05e9\u05db]{1,3}[-\u05be]')
_KEPT_AT_START = '@%'       # a mail address or a handle, an escape: never taken off, so such a word stays refused
_FULL = re.compile(r'^https?://')
LINK_CLOSING, TYPED_CLOSING = '.,;:!?)', '.,;:!?)*'


def mark(c: str) -> bool:
    """An invisible character that is not part of a word when it stands at an end of it. A direction control is
    never one: it changes what the person sees, so its word is refused."""
    return unicodedata.category(c) == 'Cf' and c not in DIRECTION


def marks_off_the_ends(word: str) -> str:
    """A word without the run of invisible marks at its two ends. Only at the ends: a mark inside the word stays, so
    the word is refused whole when it is read and is never split into another address."""
    first, last = 0, len(word)
    while first < last and mark(word[first]):
        first += 1
    while last > first and mark(word[last - 1]):
        last -= 1
    return word[first:last]


def cut(word: str, closing: str) -> str:
    """A word without what a sentence glues to its end (the closing punctuation) and without the invisible marks at
    its two ends, in whatever order they were written."""
    while True:
        shorter = marks_off_the_ends(word).rstrip(closing)
        if shorter == word:
            return shorter
        word = shorter


def after_prefix(word: str) -> str:
    """A word without one Hebrew prefix with its hyphen at its start, and without the marks right after it. The
    word itself when it starts with none."""
    prefix = HEBREW_PREFIX.match(word)
    return marks_off_the_ends(word[prefix.end():]) if prefix else word


def unglued(word: str, closing: str = TYPED_CLOSING) -> str:
    """A word of a text without what is glued to an address in it: the marks and the punctuation at its start and
    its end, and one Hebrew prefix with its hyphen. Letters and digits are never taken off, except those prefix
    letters. A direction control is no mark and no punctuation: it stays, and what holds it is no address."""
    word = cut(word, closing)
    start = 0
    while start < len(word) and (mark(word[start]) or (unicodedata.category(word[start])[0] in 'PS'
                                                       and word[start] not in _KEPT_AT_START)):
        start += 1
    return after_prefix(word[start:])


def words(text: str) -> list[str]:
    """The words of a text that may be read for an address: every word, but one that holds a direction control and
    one that stands where an override is still open on its line."""
    out, opened, end = [], [], 0
    for found in WORD.finditer(text or ''):
        if _LINE_END.search(text, end, found.start()):
            opened = []
        end = found.end()
        word = found.group()
        controls = [c for c in word if c in DIRECTION]
        if not controls and not any(c in OVERRIDES for c in opened):
            out.append(word)
        for c in controls:
            if c == _POP:
                if opened and opened[-1] not in _ISOLATES:
                    opened.pop()
            elif c == _POP_ISOLATE:
                if any(o in _ISOLATES for o in opened):
                    while opened.pop() not in _ISOLATES:
                        pass
            else:
                opened.append(c)
    return out


def typed(text: str) -> list[str]:
    """The words of a text that may be an address typed without http, each without what is glued to it."""
    return [core for core in (unglued(w) for w in words(text) if '://' not in w) if core]


def links(text: str) -> list[str]:
    """The links a text gives in full: each starts where its word starts and its word holds no second scheme."""
    out = []
    for word in words(text):
        core = unglued(word, LINK_CLOSING)
        if _FULL.match(core) and core.count('://') == 1 and core not in out:
            out.append(core)
    return out
