"""What a draft for someone else states that the person did not give.

    found = commitments.review(text, owner, tz=zone, now=now, reads=sources, offers=rows, known=texts)
    line = commitments.not_yours(found.unfounded)     # "Check before you send: 10% off is not from you."

A draft goes out in the person's name, so the person must see what in it is not theirs. Nothing here changes, holds or
refuses a draft: it stands as it was written, and one line under it (and on the approval card of a send) names what to
look at. The send itself still waits for the person's approval.

What the person gave (`given`): everything they typed in this chat, pasted parts included, the business profile, the
saved facts in force and the business's records a person wrote. A date, a time, a period, an amount or a percentage of
the draft is theirs when the same value stands anywhere in those words, whatever sentence is around it. An offer
("free delivery") has no value to compare: the model that wrote the draft names each one (`SCHEMA`) with the person's
words it came from, and code looks those words up. A value the person did not give that stands in a mail, a page or a
file this request read has its own line with the source (price_source.card_lines).

In doubt nothing is said: a missed line costs a look at the draft, a wrong one tells people that their own words are
not theirs.
"""
from __future__ import annotations

import functools
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

DATA = Path(__file__).resolve().parent / 'data'
DURATIONS = ('duration', 'business_duration', 'calendar_duration')
SHOWN_MAX = 6              # this many things are named in the line; more are counted

SCHEMA = {
    'type': 'array',
    'description': 'Every offer or promise the draft makes to its reader, in any language: a discount, free work, a refund, a '
                   'guarantee, credit, a replacement, a day or period nobody fixed. Use [] for none.',
    'items': {'type': 'object', 'additionalProperties': False, 'required': ['quote', 'said'], 'properties': {
        'quote': {'type': 'string', 'description': "The fewest words of the draft that name it, copied exactly, such as "
                                                   "'free delivery' or '10% off'."},
        'said': {'type': 'string', 'description': "The person's own words that gave it, copied exactly. Empty when the "
                                                  'person did not give it.'}}},
}


@dataclass(frozen=True)
class Stated:
    """One thing a draft states, as it is written there."""
    text: str
    start: int
    end: int
    value: object = None        # its typed value (truth/values.py); None: an offer, a contact, an unreadable amount


@dataclass
class Review:
    unfounded: list = field(default_factory=list)       # of Stated: nothing the person gave and no source read holds it
    story: object = None                                # price_source.Story: values with a source, sums worked out


@functools.lru_cache(maxsize=8)
def _data(lang: str) -> dict:
    path = DATA / f'commitments_{lang}.json'
    if not path.is_file():
        path = DATA / 'commitments_en.json'
    return json.loads(path.read_text(encoding='utf-8'))


@functools.lru_cache(maxsize=1)
def _sentences() -> dict:
    return json.loads((DATA / 'en.json').read_text(encoding='utf-8'))['chat']['draft']


def line(key: str, **values) -> str:
    """A sentence of the chat's words file under chat.draft (services/brain/data/en.json), filled."""
    return _sentences()[key].format(**values)


# ------------------------------------------------------------------ reading values

def _digit_view(text: str, lang: str) -> str:
    """The text with every amount written in words read as digits, in the same places (the same length, so a finding
    still points at the words it was read from): "fifteen percent" reads as 15 percent, "half off" as 50%, and a hyphen
    between a number and a word as a space ("a 15-percent discount")."""
    from services.agent.evidence import values
    view = str(text or '')
    fractions = _data(lang).get('fraction_percent') or {}
    if fractions:                     # before the spelled numbers: "two thirds" is one fraction, not "two"
        rx = re.compile(r'(?<!\w)(' + '|'.join(re.escape(k) for k in sorted(fractions, key=len, reverse=True)) + r')(?!\w)',
                        re.I)
        chars = list(view)
        for m in rx.finditer(view):
            shown = f"{fractions[m.group(1).lower()]}%"
            if len(shown) <= m.end() - m.start():
                chars[m.start():m.end()] = list(' ' * (m.end() - m.start() - len(shown)) + shown)
        view = ''.join(chars)
    out = list(view)
    for a, b, value in values.spelled_runs(view, lang):
        digits = format(value.normalize(), 'f')
        if len(digits) <= b - a:
            out[a:b] = list(' ' * (b - a - len(digits)) + digits)
    return re.sub(r'(?<=\d)-(?=[^\W\d_])', ' ', ''.join(out))


def _period(v) -> bool:
    from services.agent.evidence import values
    return bool(v.unit) and values.UNITS.get(v.unit, ('',))[0] in DURATIONS


def _days(v, today: date) -> list:
    """The calendar days a date value names, in order (a range: every day of it); none when only a weekday is known."""
    from services.agent.evidence import values
    out = []
    for y, m, d in (v.days or ((v.year, v.month, v.day),)):
        if m and d:
            try:
                out.append(date(y or values._nearest_year(m, d, today), m, d))
            except ValueError:
                pass
    return out


_STAMP = re.compile(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?')


def _stamps(text: str, tz: str) -> str:
    """The moments a record holds, in the business's own clock ("22 December 2026 at 10:00")."""
    from services.agent.evidence import zones
    out = []
    for found in _STAMP.findall(text):
        try:
            moment = datetime.fromisoformat(found.replace('Z', '+00:00'))
        except ValueError:
            continue
        if moment.tzinfo is not None:
            moment = moment.astimezone(zones.zone(tz))
        out.append(f'{moment.day} {moment.strftime("%B")} {moment.year} at {moment.hour:02d}:{moment.minute:02d}')
    return '\n'.join(out)


def given_texts(owner) -> list[str]:
    """What the person gave, from the ledger of the owner's word (services/agent/owner_word.py): the only reading of it.
    A saved fact counts while it is in force."""
    return [str(e['text']) for e in owner.entries() if e.get('source') != 'stated' or e.get('in_force') is True]


class Given:
    """The given words, and the values read in them."""

    def __init__(self, texts, lang: str, tz: str, now):
        from services.agent.evidence import values
        self.today = values._today(tz, now)
        self.words = '\n'.join(texts)
        self.words += '\n' + _stamps(self.words, tz)
        self.folded = _fold(self.words)
        self.tokens = set(_tokens(self.words))
        self.values = [v for part in self.words.split('\n') if part.strip()
                       for v in values.values_in(_digit_view(part, lang), lang, tz, now)]
        self.days = {d for v in self.values for d in _days(_day_of(v), self.today)}
        self.weekdays = {v.weekday for v in self.values if v.kind == 'date' and v.weekday is not None}

    def has(self, v) -> bool:
        """Did the person give this value? The value itself, or its very words."""
        if _whole(_fold(v.text), self.folded):
            return True
        if v.kind == 'date':
            return self._date(v)
        if v.kind == 'time':
            return self._time(v)
        if v.kind == 'quantity':
            from services.agent.evidence import values
            unit = values.UNITS.get(v.unit)
            return any(o.kind == 'quantity' and o.amount is not None and (other := values.UNITS.get(o.unit)) and unit
                       and unit[0] == other[0] and v.amount * unit[1] == o.amount * other[1] for o in self.values)
        # an amount: the same number of the same kind, or the bare number for an amount of money ("write that it is 140")
        return any(o.amount is not None and o.amount == v.amount and (
            (o.kind == v.kind and o.currency == v.currency) or (v.kind == 'money' and o.kind == 'number'))
            for o in self.values)

    def _date(self, v) -> bool:
        days = _days(v, self.today)
        if not days:
            return v.weekday in self.weekdays | {d.weekday() for d in self.days}
        if days == [self.today]:
            return True                                    # the day it is written: nobody has to give it
        if days[0] in self.days and days[-1] in self.days:
            return True
        # "Friday" in the person's words and "Friday, 26 December" in the draft: the date of the coming Friday
        return len(days) == 1 and days[0].weekday() in self.weekdays and abs(days[0] - self.today) <= timedelta(days=14)

    def _time(self, v) -> bool:
        hours = set(v.hours or (v.hour,))
        if any(o.kind == 'time' and o.minute == v.minute and hours & set(o.hours or (o.hour,)) for o in self.values):
            return True
        # "from 9 to 5": a bare number is not read as an hour, and it is one often enough
        return not v.minute and any(re.search(rf'(?<![\d.,:])0?{h % 12 or 12}(?![\d:]|[.,]\d)|(?<![\d.,:]){h}(?![\d:]|[.,]\d)',
                                              self.words) for h in hours if h is not None)

    def offer(self, quote: str, said: str, lang: str) -> bool:
        """Did the person give this offer? Their words that the draft's writer names stand in what they gave, or the
        offer's own words do: every one of a short offer, more than half of a longer sentence."""
        proof = _fold(said)
        if proof and _whole(proof, self.folded):
            return True
        words = _tokens(quote)
        words = [w for w in words if len(w) > 3] or words
        found = sum(any(_alike(w, t) for t in self.tokens) for w in words)
        return found == len(words) if len(words) <= 3 else found * 2 > len(words)


def _day_of(v):
    """A moment read with its day is also that day."""
    from services.agent.evidence import values
    if v.kind == 'time' and v.date_at:
        return values.Value('date', '', 0, year=v.date_at[0], month=v.date_at[1], day=v.date_at[2])
    return v


def _fold(text: str) -> str:
    text = str(text or '').casefold().replace('\u2019', "'").replace('\u2018', "'")
    return ' '.join(text.split()).strip(' .,;:!?"\'\u201c\u201d')


def _whole(words: str, text: str) -> bool:
    return bool(words) and bool(re.search(r'(?<!\w)' + re.escape(words) + r'(?!\w)', text))


def _tokens(text: str) -> list[str]:
    return re.findall(r'[^\W\d_]+', str(text or '').casefold())


def _alike(a: str, b: str) -> bool:
    """The same word in another form ("discount", "discounts"): one starts with the other, or both with the same four
    letters or more and at most three letters differ."""
    if a == b:
        return True
    if min(len(a), len(b)) < 4:
        return False
    same = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    return same >= 4 and max(len(a), len(b)) - same <= 3


# ------------------------------------------------------------------ the review

def offers_of(rows, *texts: str) -> list[dict]:
    """The offers the writer of the draft named, each once, that really stand in its text or subject."""
    out = []
    for row in rows if isinstance(rows, (list, tuple)) else ():
        if not isinstance(row, dict):
            continue
        quote = str(row.get('quote') or '').strip()
        if quote and any(quote in str(text or '') for text in texts):
            got = {'quote': quote, 'said': str(row.get('said') or '').strip()}
            if got not in out:
                out.append(got)
    return out


def review(text: str, owner, lang: str = 'en', *, tz: str | None = None, now: datetime | None = None, reads=(),
           offers=(), known=(), names=()) -> Review:
    """What of this draft the person did not give, in the order written. `owner`: the ledger of the owner's word.
    `reads`: the mails, pages and files this request read (price_source.Source). `offers`: what the draft's writer named
    (`SCHEMA`). `known`: every text the writer was given, for an address, a link or a phone number. `names`: the business's
    own name, as it is written or in capitals: a time or a number inside it ("Midnight Bakery", "Studio 54") is its name,
    no detail of the message. A name that is itself such a value ("Noon") says nothing apart from it: still named."""
    from services.agent import checks
    from services.agent.owner_word import OwnerWord
    from services.brain import price_source
    from services.agent.evidence import values
    if not isinstance(owner, OwnerWord):
        raise TypeError("a draft is compared with the ledger of the owner's word, never with a text")
    text = str(text or '')
    if not text.strip():
        return Review([], price_source.Story())
    zone = tz or values.UTC
    given = Given(given_texts(owner), lang, zone, now)
    view = _digit_view(text, lang)
    own = {w for n in names if (w := str(n or '').strip())}
    named = [m.span() for n in own | {w.upper() for w in own}
             for m in re.finditer(rf'(?<!\w){re.escape(n)}(?!\w)', view)]
    read = [v for v in values.values_in(view, lang, zone, now)
            if not any(a <= v.at and (v.end or v.at + len(v.text)) <= b and b - a > len(v.text) for a, b in named)]
    spelled = [(a, b) for a, b, _ in values.spelled_runs(text, lang)]

    def stated(v) -> Stated:
        # a value read from words stands where those words start ("fifteen percent", not "en percent")
        start = min([v.at] + [a for a, b in spelled if a <= v.at < b])
        end = v.end or v.at + len(v.text)
        return Stated(text[start:end].strip(), start, end, v)

    open_ = [v for v in read if (v.kind in ('date', 'time', 'percent', 'money') or (v.kind == 'quantity' and _period(v)))
             and (v.amount is not None or v.kind in ('date', 'time')) and not given.has(v)]
    mine = [v for v in read if v not in open_]
    open_, sums = price_source.worked_out(open_, mine, given.values, text, lang, given.words)
    sourced = [price_source.Sourced(v, hits) for v in open_ if (hits := price_source.holders(v, reads, lang, zone, now))]
    out = [stated(v) for v in open_ if not any(s.value is v for s in sourced)]
    for a, b, shown in price_source.unread(view, read, lang):          # an amount no reader can put one value on
        if not _whole(_fold(shown), given.folded) and not any(s.start < b and s.end > a for s in out):
            out.append(Stated(text[a:b].strip(), a, b))
    for row in offers_of(offers, text):
        at = text.find(row['quote'])
        end = at + len(row['quote'])
        inside = [s for s in out if at <= s.start and s.end <= end]
        borrowed = any(at <= s.value.at < end for s in sourced)
        if not inside and not borrowed and given.offer(row['quote'], row['said'], lang):
            continue
        if len(row['quote'].split()) > 8 and inside:
            continue                                       # a whole sentence: the value in it is named already
        out = [s for s in out if s not in inside] + [Stated(row['quote'], at, end)]
    for problem in checks.contacts(text, [given.words, *known]):
        at = text.find(problem)
        out.append(Stated(problem, at, at + len(problem)))
    seen, kept = set(), []
    for s in sorted(out, key=lambda s: (s.start, s.end)):
        if s.text and s.text.casefold() not in seen:
            seen.add(s.text.casefold())
            kept.append(s)
    return Review(kept, price_source.Story(sourced, sums))


def not_yours(found) -> str:
    """The one line that names what the person did not give, '' when there is nothing."""
    named = [' '.join(s.text.split()).rstrip('.,;:!?') for s in found or ()]
    if not named:
        return ''
    if len(named) > SHOWN_MAX:
        named = [*named[:SHOWN_MAX], line('more', n=len(named) - SHOWN_MAX)]
    if len(named) == 1:
        return line('not_yours_one', what=named[0])
    return line('not_yours', what=', '.join(named[:-1]) + f" {_data('en')['list_and']} " + named[-1])


def note(text: str, start: int, end: int, *, for_: str) -> dict:
    """The answer's typed record of one draft in its words (code-written): who it is for and where it stands in the
    answer's text, counted as the screen counts (UTF-16)."""
    def utf16(at: int) -> int:
        return len(text[:at].encode('utf-16-le')) // 2
    return {'draft': {'for': str(for_ or ''), 'start': utf16(start), 'end': utf16(end)}}
