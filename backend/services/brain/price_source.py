"""Where the amounts and dates of a draft come from when the person did not write them: a mail, a page or a file this
request read (one line with the source, on the card and under the draft), or a sum of amounts the person gave.
"""
from __future__ import annotations

import itertools
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from services.mail_people import parseaddr

MAIL_TOOLS = ('search_email', 'read_email')
FILE_TOOLS = ('read_document',)
_MONTHS = ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec')


def _data(lang: str) -> dict:
    from services.brain.commitments import _data as settings
    return settings(lang).get('price_source') or {}


@dataclass(frozen=True)
class Source:
    """One mail, page or file this request read: who wrote it, when, and its words, split into its own and quoted older text."""
    kind: str                     # 'mail' | 'file' | 'page'
    ref: str
    name: str = ''                # the sender's shown name, or the file's name
    address: str = ''             # the sender's bare address, lower case ('' when it does not read as one)
    when: datetime | None = None
    text: str = ''                # subject and body (a file: its text)
    cut: int = 0                  # where older quoted text starts in `text` (len(text): none)
    order: int = 0


@dataclass(frozen=True)
class Hit:
    source: Source
    quoted: bool                  # it stands only in older quoted text of that mail


@dataclass(frozen=True)
class Sourced:
    value: object                 # the amount or date in the draft (truth Value)
    hits: tuple                   # of Hit


@dataclass(frozen=True)
class Sum:
    value: object
    parts: tuple                  # the Values it is made of
    count: object = None          # the count it was multiplied by (product), else None
    share: object = None          # the percentage it was worked out with, else None


@dataclass
class Story:
    sourced: list = field(default_factory=list)
    sums: list = field(default_factory=list)


@dataclass(frozen=True)
class Recipient:
    """Who the draft goes to, as far as it is known: bare addresses and a shown name. Nothing known: nothing is said."""
    addresses: tuple = ()
    names: tuple = ()


# ------------------------------------------------------------------ what was read

def quoted_start(text: str, lang: str = 'en') -> int:
    """Where older quoted text begins in a mail: the first line a mark of the data's `history` fits (a quoted line, a
    header block of any language, "... wrote:", a forwarding or original-message line, a rule). The line before a
    wrapped "wrote:" that starts with "On " goes with it. Everything from there on is read as quoted: a wrong cut only
    adds a warning, never hides an amount."""
    marks = [re.compile(m, re.I) for m in _data(lang).get('history', ())]
    lines = text.split('\n')
    at = 0
    for n, row in enumerate(lines):
        if any(m.search(row) for m in marks):
            if n and re.match(r'\s*(?:on|am|le|el)\s', lines[n - 1], re.I) and len(lines[n - 1]) < 200:
                n -= 1
                at -= len(lines[n]) + 1
            return max(0, at)
        at += len(row) + 1
    return len(text)


def _received(text: str):
    """'9 Dec 2026, 04:40' (the business's clock, services/agent/connectors.received_local) -> a naive datetime."""
    m = re.match(r'\s*(\d{1,2}) ([A-Z][a-z]{2}) (\d{4}),? ?(\d{1,2}):(\d{2})', str(text or ''))
    if not m or m.group(2) not in _MONTHS:
        return None
    try:
        return datetime(int(m.group(3)), _MONTHS.index(m.group(2)) + 1, int(m.group(1)), int(m.group(4)), int(m.group(5)))
    except ValueError:
        return None


def _bare(address: str) -> str:
    address = address.strip().lower()
    return address if re.fullmatch(r"[\w.+'-]{1,64}@[\w-]+(?:\.[\w-]+)+", address) and len(address) <= 100 else ''


def sources_of(records, file_text=None, lang: str = 'en') -> list[Source]:
    """The mails, pages and files this request really read, from the code-written envelopes of its reads (never from the brief
    or a model's words). `file_text(data)` gives (name, text) of a read file's pointer, or None."""
    out: dict[str, Source] = {}
    for record in records or ():
        try:
            got = json.loads(record) if isinstance(record, str) else record
        except (TypeError, ValueError):
            continue
        data = got.get('data') if isinstance(got, dict) and got.get('available') is True else None
        if not isinstance(data, dict):
            continue
        tool = got.get('source_tool')
        if tool in MAIL_TOOLS:
            for m in (data.get('messages') or [data.get('message')]):
                if not isinstance(m, dict) or not m.get('id'):
                    continue
                shown, address = parseaddr(str(m.get('from') or ''))
                body = str(m.get('body') or m.get('snippet') or '')
                text = f"{m.get('subject') or ''}\n{body}"
                key = 'mail:' + str(m['id'])
                if key in out and len(out[key].text) >= len(text):
                    continue
                out[key] = Source('mail', str(m['id']), shown.strip() or address, _bare(address), _received(m.get('received')),
                                  text, quoted_start(text, lang), out[key].order if key in out else len(out))
        elif tool == 'browse_page' and data.get('content'):
            text = str(data['content'])
            key = 'page:' + str(data.get('url') or '')
            out[key] = Source('page', key, text=text, cut=len(text))
        elif tool in FILE_TOOLS and file_text is not None:
            found = file_text(data)
            if found and str(found[1] or '').strip():
                name, text = str(found[0] or 'file'), str(found[1])
                key = 'file:' + name + str(len(text))
                out.setdefault(key, Source('file', str(data.get('source_pointer') or name), name, '', None, text, len(text),
                                           len(out)))
    return list(out.values())


# ------------------------------------------------------------------ where an amount stands

def _values(text: str, lang: str):
    from services.brain import commitments
    from services.agent.evidence import values
    view = commitments._digit_view(text, lang)
    return view, [v for v in values.values_in(view, lang, 'UTC', None) if v.amount is not None]


_NUM = r"\d(?:\d|[.,'\u2019\u00a0\u202f](?=\d))*(?: \d{3}(?!\d))*"
_PLAIN = re.compile(r"\d+(?:\.\d{1,2})?|\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?")


def _mention_rx(lang: str):
    data = _data(lang)
    codes = '|'.join(map(re.escape, data.get('money_codes', ())))
    words = '|'.join(map(re.escape, sorted(data.get('money_words', ()), key=len, reverse=True)))
    symbols = '|'.join(map(re.escape, data.get('money_symbols', ())))
    mag = r'(?:\s?(?:k|m|mm|bn|thousand|million|billion)\b)?'
    return [
        re.compile(rf'(?<![\w])(?:[A-Z]{{1,2}})?(?:{symbols})\s?(?P<n>{_NUM}){mag}(?:\s?(?:{codes})\b)?'),
        re.compile(rf'(?<![\w.,])(?P<n>{_NUM}){mag}\s?(?:(?:[A-Za-z]+\s){{0,2}}(?:{words})\b|(?:{codes})\b|(?:{symbols}))', re.I),
        re.compile(rf'\b(?:{codes})\s?(?P<n>{_NUM}){mag}'),
    ]


def unread(view: str, vals, lang: str = 'en') -> list[tuple[int, int, str]]:
    """The places of a text that name money in a form the value reader does not read whole and plainly: a currency
    symbol, code or word beside a number whose value span does not cover it (the "CAD" of "$150 CAD", "150 cents"), or
    whose number is written in a way that can be read two ways ("1.850", "1,85", "1'200", "1 200"), or that follows
    another number ("1.5 million"). -> [(start, end, text)]. A source never lends such an amount."""
    spans = [(v.at, v.end or v.at + len(v.text)) for v in vals if v.kind == 'money']
    out, seen = [], set()
    for rx in _mention_rx(lang):
        for m in rx.finditer(view):
            a, b = m.start(), m.end()
            if (a, b) in seen:
                continue
            seen.add((a, b))
            number = m.group('n')
            covered = any(x <= a + 0 and y >= b for x, y in spans) or any(x <= m.start('n') and y >= b for x, y in spans)
            follows = re.search(r'\d[\d.,]*\s+$', view[max(0, m.start('n') - 12):m.start('n')])
            if not covered or follows or not _PLAIN.fullmatch(number):
                out.append((a, b, view[a:b]))
    return out


def amounts_in(source: Source, lang: str = 'en') -> list[tuple]:
    """The amounts of money a source holds as data: [(Value, quoted)]."""
    view, vals = _values(source.text, lang)
    bad = unread(view, vals, lang)
    return [(v, v.at >= source.cut) for v in vals if v.kind == 'money'
            and not any(a < (v.end or v.at + len(v.text)) and b > v.at for a, b, _ in bad)]


def holders(v, sources, lang: str = 'en', tz: str = 'UTC', now=None) -> tuple:
    """Every source that holds this amount (the same currency), or this date, time or period, own words first; what
    stands in the fresh words of a mail is not reported as quoted."""
    out = []
    for s in sources or ():
        if v.kind == 'money':
            mine = [q for x, q in amounts_in(s, lang) if x.amount == v.amount and x.currency == v.currency]
        elif v.kind in ('date', 'time', 'quantity'):
            from services.brain.commitments import Given
            mine = [quoted for part, quoted in ((s.text[:s.cut], False), (s.text[s.cut:], True))
                    if part.strip() and Given([part], lang, tz, now).has(v)]
        else:
            mine = []
        if mine:
            out.append(Hit(s, all(mine)))
    return tuple(out)


def _per_unit(text: str, price, lang: str):
    """The unit a price is written per ("1.85 USD per kg", "a kilo", "/kg"), as the value reader names it, or None."""
    from services.agent.evidence import values
    end = price.end or price.at + len(price.text)
    alt = '|'.join(re.escape(w) for w in sorted(_data(lang).get('per', ()), key=len, reverse=True))
    m = re.match(r'\s*(?:' + alt + r')\s*([^\W\d_]+)', text[end:end + 30], re.I)
    if not m:
        return None
    got = [x for x in values.values_in('1 ' + m.group(1), lang, 'UTC', None) if x.kind == 'quantity' and x.unit]
    return got[0].unit if got else None


def _close(a: Decimal, b: Decimal) -> bool:
    return abs(a - b) <= Decimal('0.005')


def worked_out(open_, given, typed, text: str, lang: str = 'en', own: str = '') -> tuple[list, list]:
    """The values of `open_` that are no sum of the person's own amounts, and the sums: an amount less, plus or times
    a percentage they gave, a count they typed times a price, or a total. `given`: the draft's values that are theirs;
    `typed`: the values of their own words (`own`)."""
    still, sums = list(open_), []
    standing = [v for v in given if v.kind == 'money']
    shares = [v for v in given if v.kind == 'percent']
    counts = [q for q in given if q.kind in ('number', 'quantity') and q.amount is not None and q.amount > 0
              and any(t.amount == q.amount for t in typed)]
    moved = True
    while moved and still:
        moved = False
        for v in [v for v in still if v.kind == 'money']:
            made = _shared(v, standing, shares) or _product(v, standing, counts, text, lang, own) or _total(v, standing)
            if made is not None:
                sums.append(made)
                standing.append(v)
                still.remove(v)
                moved = True
    return still, sums


def _shared(v, standing, shares):
    for price in standing:
        if price.kind != 'money' or price.currency != v.currency or price is v:
            continue
        for p in shares:
            part = price.amount * p.amount / 100
            if any(_close(x, v.amount) for x in (part, price.amount - part, price.amount + part)):
                return Sum(v, (price,), share=p)
    return None


def _unit_of(text: str, price, lang: str, own: str = ''):
    """The unit a price is per, as the draft writes it, else as the person wrote it ("25 USD an hour" for a table's
    "2 hours | 25.00 USD")."""
    unit = _per_unit(text, price, lang)
    if unit or not own:
        return unit
    from services.agent.evidence import values
    return next((u for o in values.values_in(own, lang, 'UTC', None)
                 if o.kind == 'money' and o.amount == price.amount and (u := _per_unit(own, o, lang))), None)


def _product(v, standing, counts, text: str, lang: str, own: str = ''):
    for price in standing:
        if price.kind != 'money' or price.currency != v.currency or price is v:
            continue
        for q in counts:
            if q.kind == 'quantity':
                if _unit_of(text, price, lang, own) != q.unit:
                    continue                     # never a measure the price is not per ("two hours" at 25 an hour is)
            if _close(price.amount * q.amount, v.amount):
                return Sum(v, (price,), q)
    return None


def _total(v, standing):
    pool = [p for p in standing if p.kind == 'money' and p.currency == v.currency and p is not v and p.amount > 0]
    seen, uniq = set(), []
    for p in pool:
        if (p.at, p.text) not in seen:
            seen.add((p.at, p.text))
            uniq.append(p)
    for n in (2, 3, 4):
        for combo in itertools.combinations(uniq[:12], n):
            if _close(sum((p.amount for p in combo), Decimal(0)), v.amount):
                return Sum(v, combo)
    return None


# ------------------------------------------------------------------ what the card says

def clean(text: str, limit: int) -> str:
    """Text of a mail or file as data on the card: no markup, links or control marks, limited."""
    text = re.sub(r'https?://\S+|www\.\S+', ' ', str(text or ''))
    text = re.sub(r"[^\w .'\-]", ' ', text)
    text = re.sub(r'\.(?=\s|$)', ' ', text)
    return re.sub(r'\s+', ' ', text).strip()[:limit]


def _day(when: datetime | None, year: int) -> str:
    if when is None:
        return ''
    return f'{when.day} {_MONTHS[when.month - 1]}' + (f' {when.year}' if when.year != year else '')


def _same_person(s: Source, to: Recipient) -> bool | None:
    """Is the mail's sender the person the draft goes to? None: cannot be known, so nothing is said."""
    if s.kind != 'mail':
        return None
    if to.addresses:
        return bool(s.address) and s.address in to.addresses
    if to.names:
        low = s.name.lower()
        return any(n and n.lower() in low for n in to.names)
    return None


def _newer(s: Source, v, sources, lang: str):
    """The latest newer mail with another price, if known."""
    if s.kind != 'mail' or s.when is None or not s.address:
        return None
    for m in sorted(sources, key=lambda x: x.when or datetime.min, reverse=True):
        if m is s or m.kind != 'mail' or m.address != s.address or m.when is None or m.when <= s.when:
            continue
        other = [x for x, q in amounts_in(m, lang) if not q and x.currency == v.currency and x.amount != v.amount]
        if other:
            return m
    return None


def card_lines(story: Story, to: Recipient, sources, year: int, lang: str = 'en') -> list[str]:
    """One line per value and source (a value in two sources: both named), then one per sum. Code-written; the text of a
    mail is data: cleaned and limited."""
    from services.brain import commitments
    line = commitments.line
    limit = int(_data(lang).get('name_max') or 40)
    out = []
    for b in story.sourced:
        what = line('what_amount' if b.value.kind == 'money' else 'what_date')
        for hit in b.hits:
            s = hit.source
            who = clean(s.name, limit) or 'a sender'
            if s.kind == 'page':
                row = line('from_page', what=what)
            elif s.kind == 'file':
                row = line('from_file', what=what, name=clean(s.name, 60) or 'file')
            elif s.when is not None:
                row = line('from_mail', what=what, who=who, when=_day(s.when, year), address=s.address or 'address unclear')
            else:
                row = line('from_mail_unknown_date', what=what, who=who, address=s.address or 'address unclear')
            notes = []
            if _same_person(s, to) is False:
                notes.append(line('warn_other_person'))
            if hit.quoted:
                notes.append(line('warn_quoted'))
            m = _newer(s, b.value, sources, lang) if b.value.kind == 'money' else None
            if m:
                notes.append(line('warn_newer', when=_day(m.when, year)))
            out.append(' '.join([row + '.', *notes]))
    for t in story.sums:
        if t.share is not None:
            out.append(commitments.line('sum_share', total=t.value.text, price=t.parts[0].text, share=t.share.text) + '.')
            continue
        if t.count is not None:
            out.append(commitments.line('sum_product', total=t.value.text, count=format(t.count.amount.normalize(), 'f'), price=t.parts[0].text) + '.')
        else:
            out.append(commitments.line('sum_parts', total=t.value.text, parts=' + '.join(p.text for p in t.parts)) + '.')
    return list(dict.fromkeys(out))      # never cut: a card too long to show in full opens no card
