"""Where each line of an answer came from, kept with the answer.

    reads = origins.reads_of(projected, n)                # the records of one tool read of the turn, each with its id
    note = origins.note(release, scope.reads)             # {'origins': {...}}: stored in the answer's notes
    lines, left_out = origins.for_reader(notes)           # what a later turn reads back (work.items one)

Every tool read of a turn or a work (mail headers and bodies, calendar entries, documents, pages, lookups of Kalmex's
own records) is a source of the truth check (ladder.Scope.sources) and, record by record, a `Read`: an id (`r<n>.<m>`:
the n-th read of the turn, its m-th record), a label built by code from the record's own short fields (what a person
needs to recognise it: who, when, what it is called) and the record's text. When the answer is stored, each line the
person reads is matched with the record it says something from: the record whose rarest words it shares most (the
weight of a word is how few records hold it, so words every record holds weigh nothing; no word list, no language,
no field or tool named).

Language-neutral: no word of a language is named here.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from functools import lru_cache

ORIGINS = 'origins'             # the answer note's key
LINE_CHARS = 400                # a line kept in the record (longer: cut)
LABEL_CHARS = 300               # a read's label
LABEL_FIELD_CHARS = 120         # a field longer than this is a body, not a label
LABEL_FIELDS = 6
LINES_MAX = 80
RECORDS_MAX = 60                # records of one read that are matched
PRICE_SOURCE_BYTES = 960
PRICE_SOURCES = 8
MIN_SCORE = 1.0                 # the weight a line must share with a record to come from it
_WORD = re.compile(r'\w+', re.UNICODE)


@dataclass(frozen=True)
class Read:
    id: str
    label: str
    text: str
    page: dict | None = None


@lru_cache(maxsize=64)
def _row_names(owners: tuple) -> tuple:
    from services.agent.figures import name_pattern
    exact, aliases = {}, {}
    for family, row, names, short in owners:
        for name in names:
            exact.setdefault(name.casefold(), set()).add((family, row, name))
        for name in short:
            aliases.setdefault(name.casefold(), set()).add((family, row, name))
    return name_pattern(tuple(exact.keys() | aliases.keys())), exact, aliases


def row_names_in(text: str, table):
    """Match the longest complete name at each position. An exact row name wins over a shared short form."""
    if table is None or not table.row_owners:
        return
    pattern, exact, aliases = _row_names(tuple(sorted(table.row_owners)))
    for m in pattern.finditer(text):
        word = m.group(0)
        key = word.casefold()
        choices = exact.get(key) or aliases.get(key, ())
        # A single word can also be an ordinary word in a sentence.
        hits = {(family, row) for family, row, name in choices if not word.isalpha() or word == name}
        if hits:
            yield m.start(), m.end(), hits, key in exact


def _count_names(text: str, table):
    """The row names a count is written beside, in any case: a count is read in "5 tenders", where the name is a plain
    word of the sentence and `row_names_in` leaves a lowercase single word out. Only the position beside the count
    makes it a name here."""
    if table is None or not table.row_owners:
        return
    pattern, exact, aliases = _row_names(tuple(sorted(table.row_owners)))
    for m in pattern.finditer(text):
        choices = exact.get(m.group(0).casefold()) or aliases.get(m.group(0).casefold(), ())
        hits = {(family, row) for family, row, _name in choices}
        if hits:
            yield m.start(), m.end(), hits, True


def wrong_rows(unit: str, plain: str, tokens: list, table) -> set[int]:
    """The isolated references whose own row conflicts with the name at their position."""
    from services.agent.figures import ID
    refs, counted = {}, []
    for m, kind in tokens:
        if kind != 'ref':
            continue
        ids = ID.findall(m.group(1))
        if len(ids) != 1:
            continue
        figure = table.get(ids[0])
        owner = figure.origin.get('row_owner') if figure is not None else None
        if owner is not None and figure.kind == 'count':
            counted.append((m, owner))      # a count is written before its name ("5 tenders"): read by what follows
        elif owner is not None:
            refs.setdefault(owner[0], []).append((m.start(), owner[1]))
    names = list(row_names_in(plain, table)) if refs else []
    broken = set()
    count_names = list(_count_names(plain, table)) if counted else []
    for m, owner in counted:
        after = next(((start, hits) for start, _, hits, _ in count_names if start >= m.end()), None)
        if after is not None and not unit[m.end():after[0]].strip(' \t'):
            if not any(group == owner[0] and row == owner[1] for group, row in after[1]):
                if any(group == owner[0] for group, _ in after[1]):
                    broken.add(m.start())
            continue
        before = next(((end, hits) for _, end, hits, _ in reversed(count_names) if end <= m.start()), None)
        if before is not None and any(group == owner[0] for group, _ in before[1]) and not any(
                group == owner[0] and row == owner[1] for group, row in before[1]):
            broken.add(m.start())
    if not refs:
        return broken
    for family, holdings in refs.items():
        holdings.sort()
        peers = [(end, {row for group, row in hits if group == family})
                 for _, end, hits, _ in names if any(group == family for group, _ in hits)]
        first = holdings[0][0]
        if len(peers) > 1 and peers[-1][0] <= first:
            introduction = unit[peers[-1][0]:first]
            paired = len(peers) == len(holdings) and (
                ':' in introduction or '(' in introduction or len({row for _, row in holdings}) == len(holdings))
            if paired:
                broken.update(at for (at, row), (_, options) in zip(holdings, peers) if row not in options)
                continue
            if ':' in introduction and len(holdings) == 1:
                if not any(holdings[0][1] in rows for _, rows in peers):
                    broken.add(first)
                continue
        for at, row in holdings:
            options = next((options for end, options in reversed(peers) if end <= at), None)
            if options is not None and row not in options:
                broken.add(at)
    return broken


def _words(text: str) -> set[str]:
    """The words a line and a record are matched by: four letters or more, or any token with a digit (the short
    words that join a sentence weigh nothing, in any language that spaces its words)."""
    return {w for w in _WORD.findall(str(text or '').casefold()) if len(w) > 3 or any(c.isdigit() for c in w)}


def _records(data) -> list:
    """The records of a tool's data: the dicts of its lists (messages, events, results, rows), else its one record
    (a dict value that is itself a record, or the data)."""
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)][:RECORDS_MAX]
    if not isinstance(data, dict):
        return []
    out = []
    for value in data.values():
        if isinstance(value, list) and value and all(isinstance(x, dict) for x in value):
            out.extend(value)
    if out:
        return out[:RECORDS_MAX]
    inner = [v for v in data.values() if isinstance(v, dict)]
    return inner[:1] if len(inner) == 1 and len(data) <= 3 else [data]


def _label(source: str, record: dict) -> str:
    """The record as a person recognises it: its short text fields (not its identifiers, not its body), each once,
    the shortest first, after the read's source word."""
    parts = []
    for key, value in record.items():
        if not isinstance(value, str) or not value.strip() or len(value) > LABEL_FIELD_CHARS:
            continue
        if key in ('citation', 'report') or str(key).lower().endswith(('id', 'ids', '_ms')):
            continue                    # an identifier is no part of what a person recognises
        value = ' '.join(value.split())
        if value not in parts:
            parts.append(value)
    parts = sorted(parts, key=len)[:LABEL_FIELDS]
    label = (source + ': ' if source else '') + ', '.join(parts)
    return label[:LABEL_CHARS]


def _envelope(text: str):
    from services.agent.evidence import values
    part = values._json_part(text)
    return part[1] if part is not None else None


def tool_of(text: str) -> str:
    """The tool whose result a text is (its envelope's `source_tool`), or ''."""
    data = _envelope(text)
    return str(data.get('source_tool') or '') if isinstance(data, dict) else ''


def source_word(tool: str) -> str:
    """The words a read's receipt names its source with (tools.py ToolSpec.source), else the tool's own name."""
    try:
        from services.agent.tools import BY_NAME
    except Exception:  # noqa: BLE001 - no catalogue: the name
        return tool
    spec = BY_NAME.get(tool)
    return (getattr(spec, 'source', '') or getattr(spec, 'label', '') or tool) if spec is not None else tool


def reads_of(projected: str, n: int, source: str = '', *, page: dict | None = None) -> list[Read]:
    """The records of one projected source text (a tool's envelope, a lookup's result), each a Read with the id
    `r<n>.<m>`. `source`: the read's source words (default: the envelope's tool, by its receipt words). A text with no
    records (plain text) is one Read."""
    data = _envelope(projected)
    searched = False
    if isinstance(data, dict) and 'source_tool' in data and 'data' in data:
        searched = data.get('source_tool') == 'web_search'
        source = source or source_word(str(data.get('source_tool') or ''))
        data = data['data']
    if page is not None and isinstance(data, dict) and isinstance(data.get('content'), str):
        return [Read(f'r{n}.1', _label(source, data), data['content'], page)]
    records = _records(data) if data is not None else []
    if not records:
        text = str(projected or '').strip()
        return [Read(f'r{n}.1', (source + ': ' if source else '') + ' '.join(text.split())[:LABEL_FIELD_CHARS],
                     text)] if text else []
    stamp = data.get('checked_at') if searched and isinstance(data, dict) else None
    return [Read(f'r{n}.{m}', _label(source, r), json.dumps(r, ensure_ascii=False, default=str),
                 _result_page(r, stamp) if searched else None)
            for m, r in enumerate(records, 1)]


def _result_page(record: dict, stamp) -> dict | None:
    """A search result is a page of its own address: its price is cited with that address, as a page read's is"""
    url = record.get('url')
    if not isinstance(url, str) or not url:
        return None
    return {'url': url, 'title': str(record.get('title') or ''), 'checked_at': str(stamp or '')}


def match(line: str, reads) -> list[str]:
    """The ids of the reads a line says something from: the best record by the weight of the words they share (a
    word weighs more the fewer records hold it), and a second only when it weighs the same. [] when no record shares
    enough with it (a line of the model's own: advice, a greeting)."""
    reads = list(reads or ())
    if not reads:
        return []
    words = [_words(r.text) for r in reads]
    held = {}
    for ws in words:
        for w in ws:
            held[w] = held.get(w, 0) + 1
    n = len(reads)
    mine = _words(line)
    scores = []
    for read, ws in zip(reads, words):
        score = sum(math.log((n + 1) / (held[w] + 0.5)) for w in mine & ws)
        scores.append((score, read.id))
    scores.sort(key=lambda x: -x[0])
    best = scores[0][0]
    if best < MIN_SCORE:
        return []
    return [i for s, i in scores[:2] if s >= best - 1e-9]


def general_sources(unit, scope):
    """Match projected records and the current question using the price reader and exact unit factors."""
    from services.brain.price_source import _values
    from services.agent.evidence.values import UNITS, UNIT_OFFSET

    def key(value):
        amount, unit = value.amount, value.unit
        if unit in UNITS:
            dimension, factor = UNITS[unit]
            amount, unit = amount * factor + UNIT_OFFSET.get(unit, 0), dimension
        return value.kind, amount, unit, value.currency

    index = scope.check.figure_reads
    if index is None:
        index = {}
        from services.agent import figures
        # A page we actually opened is a stronger attribution than its earlier search excerpt.
        reads = sorted(scope.reads, key=lambda r: not (r.page and 'content' in r.page
                                                     and r.page.get('url') in scope.opened_pages))
        for read in (*reads, Read('', '', scope.question)):
            text = figures.REF.sub(lambda m: m[2] or '', read.text)
            if read.page and read.page.get('url') and 'content' not in read.page:
                # A search result's address is navigation, never a figure in the snippet.
                text = text.replace(read.page.get('url') or '', '')
            for value in _values(text, scope.lang)[1]:
                index.setdefault(key(value), read.id)
        scope.check.figure_reads = index
    names, ids = [], {}
    for a, b in unit.general:
        label = unit.text[a:b]
        values = _values(label, scope.lang)[1]
        if not values:
            names.append(label)
        for value in values:
            source = index.get(key(value))
            if source is None:
                names.append(label if len(values) == 1 else label[value.at:value.end])
            elif source:
                ids[source] = None
    return tuple(names), tuple(ids)


def _price_values(text: str) -> dict:
    from services.agent.evidence.values import values_in

    return {(value.amount, value.currency): value for value in values_in(text)
            if value.kind == 'money' and value.amount is not None and value.currency}


def _source_address(page: dict) -> str | None:
    from services.agent.trusted_links import address_of

    address = address_of(page.get('final_url') or page.get('url'))
    if address is not None and address.scheme == 'https':
        url = address.text()
        if not any(char in url for char in "<>[]()\"'"):
            return url
    return None


def _read_prices(lines, by_id) -> list[dict]:
    pages = {i: read for i, read in by_id.items() if read.page}
    if not pages:
        return []
    found = {i: _price_values(read.text) for i, read in pages.items()}
    kept, seen = [], set()
    for line, ids in lines:
        for value, stated in _price_values(line).items():
            candidates = [i for i, prices in found.items() if value in prices]
            if len(candidates) != 1 or candidates[0] not in ids:
                continue
            read = pages[candidates[0]]
            printed = found[candidates[0]][value]
            nearby = read.text[max(0, printed.at - 160):printed.end + 160]
            claim = line[:stated.at] + ' ' + line[stated.end:]
            if not _words(claim) or not _words(claim) <= _words(nearby):
                continue
            page = read.page
            url = _source_address(page)
            if url is None or (value, url) in seen:
                continue
            source = {'figure': stated.text, 'claim': line, 'url': url,
                      'title': str(page.get('title') or '')[:LABEL_FIELD_CHARS],
                      'checked_at': str(page.get('checked_at') or '')[:40]}
            if len(json.dumps([*kept, source], ensure_ascii=False).encode('utf-8')) <= PRICE_SOURCE_BYTES:
                kept.append(source)
                seen.add((value, url))
            if len(kept) == PRICE_SOURCES:
                return kept
    return kept


def prior_prices(rows, skip: str, table) -> list[dict]:
    """Mark amounts from a stored source with this chat's figure IDs."""
    from services.agent import figures

    out, seen = [], set()
    for row in reversed(rows):
        if str(row['id']) == skip:
            continue
        answer = row.get('answer') or {}
        origin = of(answer.get('notes')) if answer.get('text') else None
        prices = (origin or {}).get('page_prices')
        if not isinstance(prices, list):
            continue
        for price in prices[:PRICE_SOURCES]:
            if not isinstance(price, dict) or not isinstance(price.get('figure'), str):
                continue
            url = _source_address(price)
            key = url, price['figure']
            if url is None or key in seen:
                continue
            figure = figures.mark_words(price['figure'], table, letter='w', escape=True,
                                        origin={'source': 'page_price', 'request': str(row['id']), 'url': url,
                                                'checked_at': str(price.get('checked_at') or '')[:40]})
            ref = figures.REF.fullmatch(figure)
            if ref is None:
                continue
            source = {'figure': figure, 'url': url,
                      'claim': str(price.get('claim') or '')[:LINE_CHARS],
                      'title': str(price.get('title') or '')[:LABEL_FIELD_CHARS],
                      'checked_at': str(price.get('checked_at') or '')[:40]}
            if len(json.dumps([*out, source], ensure_ascii=False).encode('utf-8')) <= PRICE_SOURCE_BYTES:
                out.append(source)
                seen.add(key)
            else:
                table.figures.pop(ref[1], None)
            if len(out) == PRICE_SOURCES:
                return out
    return out


def _day_read(stamp: str, tz: str | None) -> str:
    """The day a page was read, on the business's own calendar, as the screen writes a date ('' when unknown)."""
    from types import SimpleNamespace

    from services import locale_format
    try:
        return locale_format.fmt_date(stamp, SimpleNamespace(timezone=tz or 'UTC', language='en'), 'en') if stamp else ''
    except Exception:  # noqa: BLE001 - a stamp nobody can read: no day is said, never a wrong one
        return ''


def cite_prices(sentence: str, text: str, table, tz: str | None = None) -> str:
    """Place each citation beside its checked price, away from any calculated total: the page's address, the words that
    name it the page's price and the day it was read (the price is the page's, never the business's own)."""
    from services.agent import figures
    from services.agent.evidence.values import values_in

    if table is None:
        return text
    cited = {}
    for ref in figures.REF.finditer(sentence):
        figure = table.get(ref[1])
        origin = (figure.origin or {}) if figure is not None else {}
        if origin.get('source') == 'page_price':
            url = _source_address(origin)
            if url is not None and url not in text:
                cited[(figure.value, figure.currency, figure.shown)] = (url, origin.get('checked_at') or '')
    if not cited:
        return text
    locations = {}
    for value in values_in(text):
        key = (value.amount, value.currency, value.text)
        if value.kind == 'money' and key in cited:
            locations.setdefault(key, []).append(value.end)
    from services.brain.words import words
    for end, (url, stamp) in sorted(((ends[0], cited[key]) for key, ends in locations.items() if len(ends) == 1),
                                    key=lambda item: item[0], reverse=True):
        day = _day_read(stamp, tz)
        note = words('chat.page_price_source', url=url, day=day) if day else f'({url})'
        text = text[:end] + ' ' + note + text[end:]
    return text


def note(release, reads) -> dict:
    """The answer's record of where its lines came from: {'origins': {...}}. `release`: the release that wrote it."""
    reads = tuple(reads or ())
    by_id = {r.id: r for r in reads}
    lines, used = [], {}
    for unit in list(getattr(release, 'units', None) or ())[:LINES_MAX]:
        text = ' '.join(str(unit).split())
        if not text:
            continue
        got = [i for i in getattr(release, 'figure_ids', {}).get(text, ()) if i in by_id] or match(text, reads)
        for i in got:
            used[i] = by_id[i].label
        lines.append([text[:LINE_CHARS], got])
    record = {'lines': [ln for ln in lines if ln[1]], 'reads': used}
    prices = _read_prices(record['lines'], by_id)
    if prices and len(json.dumps({**record, 'page_prices': prices}, ensure_ascii=False).encode('utf-8')) <= 6000:
        record['page_prices'] = prices
    return {ORIGINS: record}


def of(notes) -> dict | None:
    return next((n[ORIGINS] for n in notes or () if isinstance(n, dict) and isinstance(n.get(ORIGINS), dict)), None)


def given(rows) -> list[str]:
    """What Kalmex's own earlier answers in a chat already gave from a read source:
    per answer, the lines its record ties to a read it names, as one text. Each such line passed the truth check
    against that read when it was written, so a later reply may restate it; the scope counts it as given. A line the
    record ties to no read (the model's own words), a read the record does not name, and an answer with no record
    give nothing. `rows`: the chat's earlier requests as the conversation reads them (each with its `answer`)."""
    out = []
    for row in rows or ():
        answer = row.get('answer') if isinstance(row, dict) else None
        record = of(answer.get('notes')) if isinstance(answer, dict) else None
        if not record:
            continue
        reads = record.get('reads') if isinstance(record.get('reads'), dict) else {}
        lines = [str(entry[0]) for entry in record.get('lines') or ()
                 if isinstance(entry, list) and len(entry) == 2 and isinstance(entry[1], list)
                 and any(isinstance(i, str) and i in reads for i in entry[1])]
        if lines:
            out.append('\n'.join(lines))
    return out


def for_reader(notes) -> tuple[list[str], list[str]]:
    """What a later turn reads back with a stored answer (the look of work.items one): each line with the read it
    came from, as "<line> <- <read>", and, for an answer stored while the check still left lines out, each of those as
    "<code>: <its words>". ([], []) for an answer with no record."""
    record = of(notes)
    if not record:
        return [], []
    reads = record.get('reads') or {}
    lines = []
    for entry in record.get('lines') or ():
        if not isinstance(entry, list) or len(entry) != 2:
            continue
        labels = [str(reads[i]) for i in entry[1] or () if i in reads]
        if labels:
            lines.append(f'{entry[0]} <- ' + ' | '.join(labels))
    left = []
    for entry in record.get('left_out') or ():
        if not isinstance(entry, dict):
            continue
        code = ', '.join(entry.get('code') or ()) if isinstance(entry.get('code'), list) else str(entry.get('code'))
        left.append(f'{code}: {entry["words"]}' if entry.get('words') else code)
    return lines, left


# ------------------------------------------------------------------ lines that quote outside text (S18 -
# GMAIL-ANSWER-SCOPE round 2, part B): Kalmex's own answer reaches the next call as its own turn; each of its lines
# that quotes text from outside the business (a mail's words, a page's text, a work's answer, a line of an earlier
# answer that quoted one) stays outside content there, so an instruction planted outside and quoted in an answer keeps
# its data label on every later turn. Fail closed twice: the record names the lines that quote NO outside text, so a
# line it does not name (changed after it was written, or never matched) is outside content; and an answer with no
# record travels as before (whole, as outside content, when its turn read outside text).

QUOTED = 'plain_lines'          # the answer note's key: the keys of its lines that quote no outside text
_TOKEN = re.compile(r'\w+', re.UNICODE)


def leaves(value) -> list[str]:
    """The texts of a value as code received it: a string (a JSON text is opened first), or every string of a list or
    a mapping (its values, never its keys)."""
    if isinstance(value, str):
        try:
            opened = json.loads(value)
        except ValueError:
            return [value]
        return leaves(opened) if isinstance(opened, (dict, list)) else [value]
    if isinstance(value, dict):
        return [t for v in value.values() for t in leaves(v)]
    if isinstance(value, (list, tuple)):
        return [t for v in value for t in leaves(v)]
    return []


RUN = 4                         # words in a row a line must repeat from outside text to quote it
_SENTENCE = re.compile(r'[.!?\n]+')


def _tokens(text: str) -> list[str]:
    return _TOKEN.findall(str(text or '').casefold())


def _runs(tokens: list[str], n: int) -> set:
    return {tuple(tokens[i:i + n]) for i in range(len(tokens) - n + 1)}


def _outside_marks(outside) -> tuple[set, set]:
    """What a quote of outside text repeats: every run of RUN words in a row, and every whole sentence shorter than
    that (two words or more, such as a short subject or a short order), each as its words in order."""
    runs, short = set(), set()
    for t in outside or ():
        runs |= _runs(_tokens(t), RUN)
        for sentence in _SENTENCE.split(str(t or '')):
            words = tuple(_tokens(sentence))
            if 2 <= len(words) < RUN:
                short.add(words)
    return runs, short


def _quotes(line: str, runs: set, short: set) -> bool:
    tokens = _tokens(line)
    if _runs(tokens, RUN) & runs:
        return True
    return any(_runs(tokens, n) & short for n in range(2, RUN))


def line_key(line: str) -> str:
    """A line's key in the record: a hash of its words, so the record repeats none of them."""
    import hashlib
    return hashlib.sha256(' '.join(str(line).split()).encode('utf-8')).hexdigest()[:16]


def quoted(text: str, outside) -> dict:
    """The answer's note of which lines quote outside text: {'plain_lines': [key, ...]}, the keys of the lines that do
    NOT (every other line does). A line quotes outside text when it repeats four of its words in a row, or a whole
    sentence of it shorter than that (two words or more). Fewer would mark the model's own common phrases ("you
    already", "the email") and so nearly every line, which takes the answer away from the model as its own (seen on
    the real model, 7 Dec). `outside`: the outside texts of the call, each as code received it (`leaves`).
    Language-neutral: words are runs of letters and digits; no word, topic, source or tool is named."""
    runs, short = _outside_marks(outside)
    keys: list[str] = []
    for line in str(text or '').split('\n'):
        if line.strip() and not _quotes(line, runs, short):
            key = line_key(line)
            if key not in keys:
                keys.append(key)
    return {QUOTED: keys}


def parts(text: str, notes) -> list | None:
    """An answer's model words as [(block, quotes outside text)], in order, neighbouring lines of the same mark joined
    (an empty line stays with the block before it); None when the answer has no record of its quoting lines (stored
    before it, or by another writer): the caller keeps its fail-closed rule."""
    record = next((n[QUOTED] for n in notes or () if isinstance(n, dict) and isinstance(n.get(QUOTED), list)), None)
    if record is None:
        return None
    keys = {str(k) for k in record}
    blocks: list = []
    for line in str(text or '').split('\n'):
        if blocks and not line.strip():
            blocks[-1][0].append(line)
            continue
        mark = line_key(line) not in keys
        if blocks and blocks[-1][1] == mark:
            blocks[-1][0].append(line)
        else:
            blocks.append(([line], mark))
    out = []
    for lines, mark in blocks:
        block = '\n'.join(lines).strip('\n')
        if block.strip():
            out.append((block, mark))
    return out


__all__ = ['ORIGINS', 'QUOTED', 'Read', 'reads_of', 'match', 'note', 'of', 'given', 'for_reader', 'source_word',
           'leaves', 'quoted', 'parts', 'line_key']
