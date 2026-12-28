"""The unit a reply is held in: a whole sentence or a whole list item (CONTRACT 6.3, B2 part A fix round 2).

    from services.agent.evidence import sentences
    spans = sentences.units(text, 'en')              # [(start, end), ...]: joined they give back the text exactly
    cut = sentences.cut(buffer, 'en', final=False)  # the stream's cut: where the first whole unit ends, or None

A unit ends at . ! ? (with any closing quotes or brackets) followed by white space, or at a line end. It does not end
after an abbreviation of the language ("approx.", "e.g.", a title before a name, a month before a day), after an
initial ("J. Smith"), after a list item's number at a line start ("1."), inside a decimal or a time ("3.5", "8.30"),
or before a word that cannot start a sentence (a lower-case word: `"Open?" she asked.`). After a word that may end a
sentence or not ("p.m.", "etc."), the unit ends only when the next word starts a new sentence: an upper-case word that
is not a zone, a weekday, a month or a word of the business's clock ("11 p.m. ET", "11 a.m. Sunday your time" stay
one unit). The white space between two units belongs to the later one, so the units joined give back the text and
the released text never ends in white space.

The stream waits for the first letter of the next unit before it closes a unit (one word after a word that may or may
not end a sentence), so a unit is never cut early. Every word that depends on a language is data
(`data/<lang>.json`, "sentences"); the marks themselves (. ! ? quotes, brackets, list bullets) are punctuation.
"""
from __future__ import annotations

import functools
import re

from services.agent.evidence import zones as zones_mod
from services.agent.evidence.lexicon import words

MAX_UNIT = 600              # a run of words with no end at all is cut at white space, so it never waits for ever
_ENDS = re.compile(r'[.!?\u061f\u2026]+["\'\u201d\u2019\u00bb)\]]*(?=\s)|\n')
_ITEM = re.compile(r'(?m)^[ \t]*(?:[-*\u2022\u2013\u25cf]|\d{1,2}[.)])[ \t]+')


@functools.lru_cache(maxsize=8)
def _rules(lang: str) -> dict:
    w = words(lang)
    s = w.get('sentences') or {}
    low = lambda items: frozenset(str(i).lower() for i in items)        # noqa: E731
    months = [n for names in w.get('months', ()) for n in names]
    weekdays = [n for names in w.get('weekdays', ()) for n in names]
    follow = set(low(months) | low(weekdays))
    follow |= {str(k).split()[0].lower() for k in (w.get('business_clock') or ())}
    follow |= low(s.get('continue_words', ()))
    am_pm = (*w.get('am', ()), *w.get('pm', ()))
    return {
        'lang': lang,
        'never': low(s.get('never_end', ())),
        'before_number': low(s.get('before_number', ())) | {m.lower() + '.' for m in months if len(m) <= 4},
        'numeric_suffixes': frozenset(s.get('numeric_suffixes', ())),
        'titles': frozenset(s.get('titles', ())),
        'may': low(s.get('may_end', ())) | {str(x).lower().rstrip('.') + '.' for x in am_pm},
        'follow': frozenset(follow),
        'follow_exact': frozenset(str(k).split()[0] for k in (w.get('zones') or {})),    # "ET", "Eastern": as written
    }


def _token_before(buffer: str, end: int) -> str:
    """The word that the marks ending at `end` close (with its own dots): "p.m.", "approx.", "J.", "3."."""
    i = end
    while i > 0 and buffer[i - 1] in '"\'\u201d\u2019\u00bb)]':
        i -= 1
    j = i
    while j > 0 and not buffer[j - 1].isspace() and buffer[j - 1] not in '("\'\u201c\u2018\u00ab[':
        j -= 1
    return buffer[j:i]


def _at_line_start(buffer: str, token_at: int) -> bool:
    k = token_at
    while k > 0 and buffer[k - 1] in ' \t':
        k -= 1
    return k == 0 or buffer[k - 1] == '\n'


def _next_word(buffer: str, at: int) -> tuple[str, bool, bool]:
    """(the next word, whether it is complete, whether a line ends before it) after position `at`."""
    m = re.compile(r'\s*').match(buffer, at)
    gap = m.group(0)
    k = m.end()
    w = re.compile(r'["\'\u201c\u2018\u00ab(\[]*[^\s.,;:!?"\'\u201d\u2019\u00bb)\]]*').match(buffer, k)
    word = w.group(0)
    complete = w.end() < len(buffer)
    return word, complete, '\n' in gap


def _ends_here(buffer: str, mark_start: int, end: int, rules: dict, final: bool) -> bool | None:
    """Does the unit end after the marks [mark_start, end)? None: not known until more words come."""
    marks = buffer[mark_start:end]
    word, complete, line_break = _next_word(buffer, end)
    if not word.strip('"\'\u201c\u2018\u00ab(['):
        if line_break:
            return True
        return True if final else None
    if line_break:
        return True
    first = word.lstrip('"\'\u201c\u2018\u00ab([')[:1]
    if any(c in marks for c in '!?\u061f'):
        return not first.islower()                    # ? or !: `"Open?" she asked.` goes on
    token = _token_before(buffer, end)
    bare = token.rstrip('"\'\u201d\u2019\u00bb)]')
    low = bare.lower()
    token_at = end - len(token)
    if re.fullmatch(r'\d{1,2}\.', bare) and _at_line_start(buffer, token_at):
        return False                                  # a list item's number
    if re.fullmatch(r'(?:[A-Z]\.){1,3}', bare) and low not in rules['may']:
        return False                                  # an initial
    if low in rules['never']:
        return False
    if low in rules['before_number'] and first.isdigit():
        return False
    if bare in rules['titles'] and first.isupper():
        numeric_suffix = bare in rules['numeric_suffixes'] and buffer[:token_at].rstrip()[-1:].isdigit()
        return numeric_suffix
    if first.islower():
        return False
    if low in rules['may']:
        if first.isdigit():
            return False                              # "11 p.m. 15 November"
        if not first.isupper():
            return True
        if not complete and not final:
            return None
        nxt = word.strip('"\'\u201c\u2018\u00ab([')
        if nxt.lower() in rules['follow'] or nxt in rules['follow_exact'] or zones_mod.continues_a_time(nxt, buffer[end:end + 60], lang=rules['lang']):
            return False                              # "11 p.m. ET", "11 a.m. Sunday your time", "10 p.m. Paris time"
        return True
    return True


def cut(buffer: str, lang: str = 'en', final: bool = False) -> int | None:
    """Where the first whole unit of `buffer` ends, or None while it is still being written (`final`: no more words
    come, so a unit at the end of the text ends there)."""
    rules = _rules(lang or 'en')
    for m in _ENDS.finditer(buffer):
        if m.group(0) == '\n':
            if buffer[:m.start()].strip():
                return m.start()
            continue
        if not buffer[:m.end()].strip():
            continue
        verdict = _ends_here(buffer, m.start(), m.end(), rules, final)
        if verdict is None:
            return None
        if verdict:
            return m.end()
    if len(buffer) > MAX_UNIT:
        at = buffer.rfind(' ', 0, MAX_UNIT)
        if at > 0 and buffer[:at].strip():
            return at
    return None


@functools.lru_cache(maxsize=1024)
def _units(text: str, lang: str) -> tuple:
    out = []
    start = 0
    while start < len(text):
        at = cut(text[start:], lang, final=True)
        if at is None:
            break
        out.append((start, start + at))
        start += at
    if start < len(text):
        if text[start:].strip() or not out:
            out.append((start, len(text)))
        else:
            out[-1] = (out[-1][0], len(text))
    return tuple(out)


def units(text: str, lang: str = 'en') -> list[tuple[int, int]]:
    """The units of a whole text as spans; joined they give back the text exactly."""
    return list(_units(text or '', lang or 'en'))


def split(text: str, lang: str = 'en') -> list[str]:
    """The units of a whole text, each stripped (for tests and the good-reply set)."""
    return [text[a:b].strip() for a, b in units(text, lang) if text[a:b].strip()]


def is_item(unit: str) -> bool:
    """A list item: a line that starts with a bullet or a number."""
    return bool(_ITEM.match(unit.lstrip('\n')))


_MARK = re.compile(r'(?m)^([ \t]*)[*\u2022\u2013\u25cf](?=[ \t]+)')


def one_bullet(unit: str) -> str:
    """The unit with every list bullet written as "-": a reply keeps one bullet style whatever marks the model mixed
    . Numbers and the text of a line are not touched."""
    return _MARK.sub(r'\1-', unit)


def is_lead_in(unit: str) -> bool:
    """A line that opens what follows it (it ends with a colon)."""
    return unit.rstrip().endswith(':')


__all__ = ['cut', 'units', 'split', 'is_item', 'one_bullet', 'is_lead_in', 'MAX_UNIT']
