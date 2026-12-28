"""Compare independent picture reads by field, row and heading before admitting figures."""

from __future__ import annotations

import asyncio
import json
import re
import unicodedata
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints, model_validator

from services.agent.connectors import ToolFailed
from services.agent.page_words import RULE, blend, has, normal
from services.ai.sealed import open_tree


def _printed(value: str) -> str:
    if re.search(r'[\x00-\x1f\x7f-\x9f\u2028\u2029\ud800-\udfff]', value):
        raise ValueError
    return value


Printed = Annotated[str, AfterValidator(_printed)]
Label = Annotated[Printed, StringConstraints(strip_whitespace=True, min_length=1)]


class Shape(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')


class Field(Shape):
    name: Label
    value: Printed | None


class Table(Shape):
    headings: list[Label]
    key: int
    rows: list[list[Printed | None]]

    @model_validator(mode='after')
    def rectangular(self):
        width = len(self.headings)
        if not 0 <= self.key < width or len(set(map(normal, self.headings))) != width:
            raise ValueError
        if any(len(row) != width for row in self.rows):
            raise ValueError
        return self


class Picture(Shape):
    fields: list[Field]
    tables: list[Table]
    text: list[Label]


def parse(raw: str) -> Picture:
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError
        return result

    text = raw.strip()
    fence = re.fullmatch(r'```(?:json)?\s*\n(.*)\n\s*```', text, re.S | re.I)
    if fence:
        text = fence.group(1)           # a reply wrapped in a code fence (seen on Haiku 5.5, 20 Dec): only the wrapper goes
    data = json.loads(text, object_pairs_hook=unique)
    for table in (data.get('tables') if isinstance(data, dict) else None) or ():
        # a table that prints no heading row (a till receipt, a quote): the model sends [] or blank headings; the
        # positions are named by code ("column 2"), never by a word the picture does not print
        if isinstance(table, dict) and isinstance(table.get('headings'), list) and isinstance(table.get('rows'), list):
            heads = table['headings']
            width = len(heads) or max((len(r) for r in table['rows'] if isinstance(r, list)), default=0)
            if not heads or all(isinstance(h, str) and not h.strip() for h in heads):
                table['headings'] = [RULE['column'].format(column=i + 1) for i in range(width)]
    return Picture.model_validate(data)


@dataclass(frozen=True)
class Reading:
    text: str
    checks: tuple[str, ...] = ()
    differs: bool = False


@dataclass(eq=False)
class Entry:
    kind: str
    number: int
    label: str
    value: str | None
    heading: str = ''
    column: int = 0
    key_heading: str = ''
    occurrence: int = 0
    headings: tuple[str, ...] = ()

    @property
    def row(self):
        return (_fold(self.label), self.occurrence) if self.kind == 'row' else None

    @property
    def positional(self):
        return self.heading == RULE['column'].format(column=self.column)

    def names(self):
        if not self.heading:
            return {_fold(self.label)}
        names = {_fold(self.label + ' ' + self.heading)}
        if len(self.headings) == 2:
            names.add(_fold(self.label))
        for symbol, code in RULE['currencies'].items():
            # A currency by itself cannot distinguish unit price from total.
            if symbol in self.heading and sum(symbol in h for h in self.headings) == 1:
                names.add(_fold(self.label + ' ' + code))
        return names


def _fold(label):
    return ' '.join(unicodedata.normalize('NFC', label).casefold().split()).rstrip(':').rstrip()


def _rows(doc):
    counts = Counter()
    for table in doc.tables:
        for i, row in enumerate(table.rows, 1):
            key = table.key
            if not (row[key] or '').strip():
                # A subtotal can start in the middle of a wider table.
                words = [j for j, v in enumerate(row) if v and normal(v)[0] == 'text' and re.search(r'[^\W\d_]', v)]
                if len(words) == 1:
                    key = words[0]
            label = row[key] or ''
            counts[_fold(label)] += 1
            for j, value in enumerate(row):
                if j != key and value != '':
                    yield Entry('row', i, label, value, table.headings[j], j + 1, table.headings[key],
                                counts[_fold(label)], tuple(table.headings))


def _split(line, labels):
    # Prefer the longest complete label. Never use a shared item prefix as a vote.
    if normal(line)[0] != 'text':
        return '', line
    for sep in reversed(list(re.finditer(r'\s*:\s*|\s+', line))):
        name, value = line[:sep.start()], line[sep.end():]
        if name and value and _fold(name) in labels:
            return name, value
    return '', line


def _entries(doc, rows, labels, literals, common):
    fields = []
    for i, field in enumerate(doc.fields, 1):
        name, value = field.name, field.value
        if value:
            prefix, rest = _split(value, labels)
            if prefix and (_fold(name) == _fold(prefix) or _fold(name).startswith(_fold(prefix) + ' ')):
                value = rest
            elif prefix:
                name, value = prefix, rest
            elif _fold(value) in literals and normal(value)[0] == 'text':
                name = ''
            # A separate caption can be joined to the following field in one reading.
            for sep in re.finditer(r'\s+', name):
                if (normal(value)[0] == 'date' and _fold(name[:sep.start()]) in literals
                        and _fold(name[sep.end():]) in labels):
                    fields.append(Entry('field', i, '', name[:sep.start()]))
                    name = name[sep.end():]
                    break
        entry = Entry('field', i, name, value)
        if not any(_mirror(entry, cell, rows, common) for cell in rows):
            fields.append(entry)
    yield from fields
    yield from rows
    for i, line in enumerate(doc.text, 1):
        name, value = _split(line, labels)
        if not name and normal(line)[0] == 'text':
            match = re.fullmatch(r'(.+?)\s*:\s+(.+)', line)
            if match:
                name, value = match.groups()
            else:
                for sep in re.finditer(r'\s+', line):
                    if normal(line[sep.end():])[0] != 'text':
                        name, value = line[:sep.start()], line[sep.end():]
                        break
        entry = Entry('line', i, name, value)
        if not any(_same(entry, e) and _compatible(entry, e) for e in fields + rows):
            yield entry


def _same(a, b):
    return a.value is not None and b.value is not None and normal(a.value) == normal(b.value)


def _mirror(field, cell, rows, common):
    if not _same(field, cell):
        return False
    return (_fold(field.label) in cell.names() or
            (_fold(field.label) not in common and normal(field.value)[0] == 'number'
             and _fold(field.label) == _fold(cell.heading) and
             sum(_fold(r.heading) == _fold(cell.heading) for r in rows) == 1))


def _compatible(a, b):
    if a.row and b.row:
        if a.row != b.row:
            return False
        if a.positional or b.positional:
            return a.column == b.column
        return normal(a.heading) == normal(b.heading)
    if not a.label or not b.label:
        return not a.label and not b.label and _same(a, b)
    return bool(a.names() & b.names())


def _in_order(groups, entries):
    """{number of the group: its entry or None} for facts whose name stands several times: the first "Rent" belongs to the
    first and the second to the second, whatever their values. When one reading has fewer of them, the longest run of equal
    values in the same order; the others have no partner."""
    out = {}
    for name in {_fold(e.label) for e in entries if e.label and not e.row}:
        places = [i for i, g in enumerate(groups) if not g[0].row and _fold(g[0].label) == name]
        theirs = [e for e in entries if not e.row and _fold(e.label) == name]
        if len(places) < 2 and len(theirs) < 2 or not places:
            continue
        if len(places) == len(theirs):
            out.update(zip(places, theirs))
            continue
        same = [[any(_same(e, x) for e in groups[i]) for x in theirs] for i in places]
        run = [[0] * (len(theirs) + 1) for _ in range(len(places) + 1)]
        for i in reversed(range(len(places))):
            for k in reversed(range(len(theirs))):
                run[i][k] = run[i + 1][k + 1] + 1 if same[i][k] else max(run[i + 1][k], run[i][k + 1])
        i = k = 0
        out.update(dict.fromkeys(places))
        while i < len(places) and k < len(theirs):
            if same[i][k]:
                out[places[i]] = theirs[k]
                i, k = i + 1, k + 1
            elif run[i + 1][k] >= run[i][k + 1]:
                i += 1
            else:
                k += 1
    return out


def _align(groups, entries, extend):
    # Reserve every exact match before pairing disagreements. Consume each vote once.
    remaining = dict.fromkeys(entries)
    paired = set()
    used = {}
    ordered = _in_order(groups, entries)
    for exact in (True, False):
        for i, group in enumerate(groups):
            if i in paired:
                continue
            if i in ordered:
                match = ordered[i] if ordered[i] in remaining else None
            else:
                match = next((entry for entry in remaining if entry not in ordered.values()
                              and all(_compatible(e, entry) for e in group)
                              and (not exact or any(_same(e, entry) for e in group))), None)
            if match is None:
                continue
            # Consume a duplicate third vote without reformatting a settled pair.
            if len(group) == 1 or not _same(*group):
                group.append(match)
            paired.add(i)
            used[match] = group
            del remaining[match]
    if extend:
        groups.extend([e] for e in remaining)
    return used


def _winner(values):
    votes = Counter(normal(v) for v in values if v is not None)
    return next((v for v in values if v is not None and votes[normal(v)] >= 2), None)


def _option(value):
    """Show compact printed alternatives as quoted data. Do not publish addresses or raw markup."""
    if not value:
        return None
    if normal(value)[0] in ('number', 'date'):
        return value
    if re.fullmatch(r'[\w /()-]{1,60}', value) and len(value.split()) <= 5:
        return '"' + value + '"'
    return None


def compare(first: Picture, second: Picture, third: Picture | None = None) -> Reading:
    """Only the first pair opens positions. A tie-breaker cannot add facts of its own."""
    docs = [first, second] + ([third] if third else [])
    rows = [list(_rows(doc)) for doc in docs]
    left, right = ({_fold(f.name) for f in doc.fields} for doc in docs[:2])
    labels = left | right
    labels.update(name for cells in rows[:2] for cell in cells for name in cell.names())
    literals = {_fold(line) for doc in docs[:2] for line in doc.text}
    literals.update(_fold(f.name) for doc in docs[:2] for f in doc.fields if f.value == f.name)
    # A document caption can itself contain its identifier under different metadata names.
    for a in first.fields:
        if a.value and re.search(r'\w.*\s\d+$', a.value) and normal(a.value)[0] == 'text':
            if any(b.value == a.value and _fold(b.name) != _fold(a.name) for b in second.fields):
                literals.add(_fold(a.value))
    reads = [list(_entries(doc, cells, labels, literals, left & right)) for doc, cells in zip(docs, rows)]
    groups = [[e] for e in reads[0]]
    _align(groups, reads[1], True)
    settled = _align(groups, reads[2], False) if third else {}

    output = {}
    checks = []
    # Lines that no reading gave as a field or a cell are the running text: compared in the order of the page, word by word.
    fact = {e for g in groups if any(e.kind != 'line' for e in g) for e in g}
    fact |= {e for e, g in settled.items() if g[0] in fact}
    # and a short line with a name and a sum, "Milk 7.50", that stands in no other reading: it is asked about by its name
    names = [{_fold(e.label) for e in entries if e.kind == 'line'} for entries in reads]
    for e in (g[0] for g in groups if len(g) == 1 and g[0].kind == 'line'):
        mine = next(k for k, entries in enumerate(reads) if e in entries)
        if (0 < len(e.label.split()) < 5 and e.value and normal(e.value)[0] != 'text' and sum(_fold(e.label) in x for x in names) == 1
                and not any(has(doc.text, docs[mine].text[e.number - 1]) for doc in docs if doc is not docs[mine])):
            fact.add(e)
    text = [[doc.text[e.number - 1] for e in entries if e.kind == 'line' and e not in fact] for doc, entries in zip(docs, reads)]
    running = blend(text[0], text[1], text[2] if third else [], '[' + RULE['unclear'] + ']')
    differs = not running.sure

    def unclear(place, options, fallback):
        if not re.fullmatch(r'[\w $£€₪%()/]{1,60}', place):
            place = fallback
        values = list(dict.fromkeys(option for v in options if (option := _option(v))))
        if values:
            checks.append(RULE['check'].format(place=place, values=' / '.join(values)))
        return RULE['unclear']

    shared = {e.row for e in rows[0]} & {e.row for e in rows[1]}
    confirmed = {group[0].row for group in groups if len(group) >= 2}
    for group in groups:
        e = group[0]
        place = RULE[e.kind].format(number=e.number, row=e.number)
        if e.kind == 'line' and e not in fact:
            continue
        values = [x.value for x in group]
        value = _winner(values)
        if len(group) < 2 or (value is None and any(v is not None for v in values)):
            differs = True
        if e.row and (not e.label.strip() or (e.row not in confirmed and e.row not in shared)):
            if e.row not in output:
                options = [e.label] + [g[0].value for g in groups if g[0].row == e.row]
                output[e.row] = [place + ' ' + unclear(place, options, place)]
            continue
        if len(group) < 2 and not e.row:
            # a loose word one read saw and the other did not has no name a person could look for: marked, never asked about
            output[e] = [place + ' ' + (unclear(e.label, values, place) if e.label else RULE['unclear'])]
            continue
        if not e.label and e.value and normal(e.value)[0] == 'number':
            value = None
        if e.row in shared and all(x.row for x in group):
            key = e.key_heading if sum(x.key_heading == e.key_heading for x in group) >= 2 else ''
            if len(e.headings) == 2 and any(x.positional for x in group):
                key = ''
            parts = output.setdefault(e.row, [(key + ' ' + e.label).strip()])
            heading = e.heading
            if sum(x.heading == heading for x in group) < 2:
                heading = RULE['column'].format(column=e.column)
            if value is not None and len(e.headings) == 2 and any(x.positional for x in group):
                heading = ''
            if value is None:
                heading = RULE['cell'].format(heading=heading, row=e.number)
                value = unclear(heading, values, place)
        else:
            parts = output[e] = []
            flat = next((x for x in group if not x.row), e)
            heading = flat.label
            if flat.row:
                if len(e.headings) == 2 and value is not None:
                    heading = e.label
                else:
                    seen = sum(x.heading == e.heading for x in group) >= 2
                    heading = e.label + ' ' + (e.heading if seen else RULE['column'].format(column=e.column))
            if value is None:
                value = unclear(heading or place, values, place)
        parts.append((heading + ' ' + value).strip())
    for i, line in enumerate(running.lines, 1):
        output['text', i] = [line or RULE['line'].format(number=i) + ' ' + RULE['unclear']]
    for i, label, values in running.open:
        unclear(label, values, RULE['line'].format(number=i + 1))
    return Reading('\n'.join(' | '.join(parts) for parts in output.values()), tuple(checks), differs and third is None)


SILENCE = 10.0              # seconds a company may be silent before the next one is asked
ROOM = 2300                 # tokens of one answer: a receipt, an invoice, a photo; a page of small print needs more


async def _readers(workspace_id) -> list[str]:
    """One model of each company, in the catalogue's order; a company whose account refused last, or whose model just
    paused, is asked after the others. One without a key is passed over when its turn comes, without a call."""
    from services.ai import catalog, health, pauses
    models = catalog.source_transcription_models()
    said = await asyncio.to_thread(health.read, str(workspace_id))
    late = {m for p, m in models.items() if said.get(p) in health.KINDS.values()} | pauses.skipped()
    return sorted(models.values(), key=lambda m: m in late)


class Unusable(ToolFailed):
    """The picture was read, and paid, but the answers were cut off or not of the form that was asked for: asking the same
    again would cost the same and most likely give the same."""

    def __init__(self):
        super().__init__(RULE['unusable'])


async def read_twice(ctx, image, *, room: int = ROOM, earlier: Sequence[str] = (), keep=None, most: int = 3) -> Reading:
    """Ask independently, with the same bytes and no conversational context. A company that can not answer is not asked
    again for this picture: the next one with a key takes over. `room`: tokens each answer may have. Raises `Unusable` when
    answers came and none of them could be used.

    An answer is paid when it comes, whatever happens to the next one: `keep` is awaited with each new one at once ('' for
    one that was cut off), and `earlier` takes them back for the same picture, each in the place of a call. `most`: answers
    there may be in all; with 2 a pair that differs comes back with its marks and no third is asked."""
    from services import ai
    from services.agent.turn_budget import VISION_USD
    from services.ai import background_http, catalog, health, pauses, router
    from services.ai.errors import ProviderError
    from services.usage.ledger import CapReached, SpendingCapReached

    readers = await _readers(ctx.workspace_id)

    async def read():
        while readers:
            model = readers[0]
            try:
                return await read_with(model)
            except (router.ModelUnavailable, ProviderError) as exc:
                if model in readers:
                    readers.remove(model)
                kind = getattr(exc, 'kind', None)
                if pauses.is_pause(kind):
                    pauses.mark(model)
                elif health.state_of(kind):
                    await asyncio.to_thread(health.note_error, str(ctx.workspace_id), catalog.provider_for(model), kind)
        raise ToolFailed(RULE['unavailable'])

    async def read_with(model):
        held = ctx.budget is not None
        if held:
            try:
                ctx.budget.admit(VISION_USD, fatal=False)
            except CapReached:
                raise ToolFailed(RULE['unavailable']) from None
        cost = 0.0
        try:
            reply = await router.run('pictures', model=model, effort='low',
                                     prompt=RULE['prompt'],
                                     image=image, feature='agent_read_image', max_output_tokens=room,
                                     http=background_http(), retry=ai.NO_RETRIES, thinking_timeout=SILENCE)
            cost = reply.cost_usd
        finally:
            if held:
                ctx.budget.settle(VISION_USD, cost)
        said = reply.text if reply.response.finish_reason == 'stop' else None
        if keep is not None:
            await asyncio.shield(keep(open_tree(said) or ''))
        return said

    # Await both calls so a failed read cannot leave its sibling running after the tool returns.
    earlier = list(earlier)[:most]
    calls = await asyncio.gather(*(read() for _ in range(2 - len(earlier))), return_exceptions=True)
    for response in calls:
        if isinstance(response, BaseException):
            raise response
    responses = [*earlier[:2], *calls]

    def decode(raw):
        try:
            return parse(raw) if raw else None
        except (ValueError, RecursionError):
            return None

    docs = [doc for raw in open_tree(tuple(responses)) if (doc := decode(raw)) is not None]
    if not docs:
        raise Unusable()                          # a third read alone could never be confirmed
    # beside the server's own work: a page full of words takes a second or more
    pair = await asyncio.to_thread(compare, *docs) if len(docs) == 2 else None
    if pair and not pair.differs:
        return pair
    extra = None
    if len(earlier) > 2:
        extra = decode(earlier[2])
    elif most > 2:
        try:
            extra = decode(open_tree(await read()))
        except (ToolFailed, TimeoutError):
            pass
        except (CapReached, SpendingCapReached):        # the pair is paid and says what both have
            if not pair:
                raise
    if extra is not None and len(docs) == 2:
        return await asyncio.to_thread(compare, *docs, extra)
    if extra is not None and len(docs) == 1:
        return await asyncio.to_thread(compare, docs[0], extra)  # one read did not decode: the third stands in for it, and they must agree
    if pair:
        return pair
    raise Unusable()
