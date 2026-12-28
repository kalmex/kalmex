"""What stands in a reply: its figures, its private numbers, and Kalmex's own lines under it.

    unit = ladder.read_unit(sentence, scope, before, written)    # .text as shown, .missing, .general
    step = await ladder.finish(release, language)                # after the reply is written: .notes and .lines

A reply is shown as it was written. No sentence is held or dropped for what it seems to mean: a wrong guess would
destroy a right answer, and nobody would see it. What code knows better it says beside the words, never instead of them:

  a figure      switched on by an event, never by the wording: a lookup returned this business's records in this turn
                (`Scope.business`, set by the scope's builder: conversation.turn_scope, work_truth.scope_of). Then every
                figure of the reply is one of these: a value in anything read this turn or written by the person
                (matched by kind and value, `values.given`), an amount of the turn's figure table or a sum worked out
                from it, a sum code can repeat from the given figures beside it (`worked_beside`: "2 hours at $25: $50",
                and the total under such lines), a number inside one of Kalmex's own names, or a figure the model
                labelled as general (`{{~...}}`). Any other one, and any broken reference, is replaced in place by the
                visible words of figures.MISSING_KEY and named in `Unit.missing`. With no such lookup no figure is
                checked; an amount the model typed itself is then a general one, and the answer says so in one line of
                Kalmex's own (`Unit.general`). A text for someone else (`Scope.draft`) keeps every figure: what the
                person did not give is named under it (services/brain/commitments.py).
  a private     a card, an account or an identity number the person did not write shows its last digits only, in place
  number        (services/agent/sensitive.py).
  an address    an e-mail address, a link or a phone number that nothing read or typed holds stays, and one line under
                the reply names it as not checked.
  an act        what Kalmex did is shown by the records: the receipts code writes, and the rows the model cites by their
                tag (truth/actions.py). When the reply says of itself that something was done and no record of this turn
                or this chat supports it, one line under the reply says there is no record.
  a page        the address of an opened page the reply names, and a plain line for one that was not opened, are written
                beside it (checks.page_notes).
  an internal   recorded in the notes only.
  name

The boundary: the check can never take the reply down. `read_unit` is the one boundary around every check of a unit. Its
figure check reads its inputs inside the limits of limits.py and runs inside a time budget (limits.UNIT_MS for a unit, the
first unit's reading of the sources included; limits.REPLY_MS for the whole reply). Any exception inside it, the budget
running out, a unit longer than limits.UNIT_CHARS, or a figure whose only possible source lies beyond a limit (a source
cut) is the rule for a reply that could not be checked, the same as for a language with no data file: the figure stands,
and the reply's notes carry the code. It is logged with the request id and the kind of failure, never the content, and
counted (`COUNTS`, and the reply's notes carry `{'kind': 'reply', 'code': ...}`: check_failed, over_budget, unit_too_long,
source_cut).
"""
from __future__ import annotations

import asyncio
import functools
import itertools
import json
import logging
import re
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from dataclasses import replace as _replace
from decimal import Decimal
from datetime import datetime
from typing import NamedTuple

from services.agent.evidence import limits
from services.agent.evidence import sentences as sentences_mod
from services.agent.evidence import values as values_mod

logger = logging.getLogger(__name__)

values_mod.warm()     # the zone and value tables are built off the event loop while the first request runs

CONTEXT = 200                   # characters before a sentence that its checks may read (what a number belongs to)
COUNTS: Counter = Counter()     # replies whose figures could not all be checked, by code (the measure; never content)
_COUNTS_LOCK = threading.Lock()


class Check:
    """One reply's check: its budget and what could not be checked (codes only). One per reply, shared by its units
    (the release judges them in a worker thread, one at a time)."""

    def __init__(self, request_id: str = '', reply_ms: float = limits.REPLY_MS, unit_ms: float = limits.UNIT_MS):
        self.request_id = str(request_id or '')
        self.reply_ms, self.unit_ms = reply_ms, unit_ms
        self.spent_ms = 0.0
        self.figure_reads = None
        self.codes: list[str] = []      # why figures were not checked, in order, each once

    def left_s(self) -> float:
        return max(0.0, min(self.unit_ms, self.reply_ms - self.spent_ms)) / 1000

    def fresh(self) -> Check:
        """A new check of the same budget (each text has its own)."""
        return Check(self.request_id, self.reply_ms, self.unit_ms)

    def unchecked(self, code: str, exc: BaseException | None = None) -> None:
        if code not in self.codes:
            self.codes.append(code)
            with _COUNTS_LOCK:
                COUNTS[code] += 1
        if exc is not None:
            # the request id and the kind of failure only: never a word of the reply or of a source
            logger.warning('truth: request %s: a unit could not be checked (%s: %s)', self.request_id or '-', code,
                           type(exc).__name__)

    def notes(self) -> list[dict]:
        return [{'kind': 'reply', 'code': c} for c in self.codes]


@dataclass(frozen=True)
class Scope:
    """What the sentences of one reply are checked against."""
    question: str = ''
    said: tuple = ()                # the person's own messages of the chat, each apart
    sources: tuple = ()             # texts: the request, the conversation's records, every tool and search result
    tz: str = 'UTC'
    now: datetime | None = None
    currency: str | None = None     # the business's currency
    lang: str = 'en'
    draft: bool = False             # a text for someone else: every figure stands, its own line names what is not given
    business: bool = False          # a lookup returned this business's records in this turn: its figures are checked
    worked: tuple = ()              # results of calculation records whose inputs came from the sources
    action_rows: tuple = ()         # (reference, status, kind, report, origin) from this request's reads
    outcomes: tuple = ()            # this request's typed outcomes: what was really done in it
    earlier: tuple = ()             # the kinds of act the chat's earlier answers hold a receipt of
    request_id: str = ''
    check: Check | None = None      # the reply's budget and what could not be checked (shared by its units)
    opened_pages: tuple = ()        # addresses from successful page read envelopes, for links only
    page_texts: tuple = ()          # page text can describe a link without having opened it
    table: object = None            # the turn's figure table (figures.Table): its references, its amounts, its sums
    names: tuple = ()               # names of the records read that hold a figure (projection.record_names): repeated
                                    # word for word, a name is no figure
    reads: tuple = ()               # every record a tool read in this turn or work, with its id and label
                                    # (truth/origins.py Read): the answer's record of where each line came from
    csv_views: tuple = ()
    csv_results: tuple = ()
    csv_columns: dict = field(default_factory=dict, repr=False, compare=False)


def _page_result(record) -> dict | None:
    try:
        result = json.loads(record)
    except (TypeError, ValueError):
        return None
    if not isinstance(result, dict) or result.get('source_tool') != 'browse_page' or result.get('available') is not True:
        return None
    page = result.get('data')
    return page if isinstance(page, dict) else None


def opened_page_urls(read_records) -> tuple[str, ...]:
    """Read addresses from the page reader's own fields in successful tool result envelopes."""
    urls = {}
    for record in read_records:
        page = _page_result(record)
        if page is None:
            continue
        for address in (page.get('url'), page.get('final_url')):
            if isinstance(address, str) and address.startswith(('https://', 'http://')):
                urls[address] = None
    return tuple(urls)


class Unread(Exception):
    """The check did not finish. An amount may still need to be named in the general line."""

    def __init__(self, amount: bool):
        super().__init__()
        self.amount = amount


@functools.lru_cache(maxsize=8)
def _name_count(lang: str) -> re.Pattern:
    from services.agent.evidence.lexicon import alt, words
    grammar = values_mod._grammar(lang)
    endings = set(grammar['units']) | set(words(lang).get('name_count_nouns', ()))
    return re.compile(r'^[\s*_`]+(?:' + alt(endings) + r')(?!\w)', re.I)


def _business_name_spans(text: str, names: set[str], lang: str):
    from services.agent.figures import name_pattern
    grammar = values_mod._grammar(lang)
    for match in name_pattern(tuple(sorted(names))).finditer(text):
        at, end = match.span()
        before = re.split(r'[,;!?\n]|[.]\s', text[max(0, at - 48):at])[-1]
        money = grammar['money_ctx_re']
        estimate = grammar['approx_re']
        wrong = (match.group() not in names or (money and money.search(before))
                 or (estimate and estimate.search(before.rstrip(' *_`"')))
                 or _name_count(lang).match(text[end:]))
        yield at, end, bool(wrong)


def _record_name_spans(text: str, names: tuple):
    """Where the text repeats a record's whole name (any case, any white space between its words)."""
    for name in names:
        words = r'\s+'.join(map(re.escape, name.split()))
        for m in re.finditer(r'(?<!\w)' + words + r'(?!\w)', text, re.I):
            yield m.span()


def ungiven(text: str, scope: Scope, written: str = '', skip=()) -> list[tuple[int, int, str]]:
    """The figures of a shown text that nothing gave, (start, end, kind) each in order: the typed values of the text
    and the amounts the money reader finds beside them, but the ones inside `skip` (what code wrote, a labelled
    figure) or inside one of Kalmex's own names. An amount the reader cannot put one value on is given when a source
    writes it the same way; an amount in words is no figure. `written`: the reply before it (the zones of a time)."""
    from services.agent import figures
    lang, now = scope.lang, scope.now
    from services.agent.evidence import origins, projection
    names, texts = set(), []
    for source in scope.sources:
        name, evidence = projection.business_name(source)
        if name:
            names.add(name)
        texts.append(evidence)
    if scope.table is not None:
        texts.append(scope.table.given())
        texts.append(scope.table.counts())
    src = values_mod.sources_of((scope.question, *texts), lang, scope.tz, now)
    spans = list(_business_name_spans(text, names, lang)) if names else []
    free = [*skip, *figures.names_in(text),
            *((at, end) for at, end, _, exact in origins.row_names_in(text, scope.table) if exact),
            *((at, end) for at, end, _ in spans), *_record_name_spans(text, scope.names)]
    found = []
    read = values_mod.reply_values((written or '')[-limits.UNIT_CHARS:], text, lang, scope.tz, now,
                                   asked=(scope.question or '')[:limits.SOURCE_CHARS])
    norm, where = figures.shown_text(text)
    for a in figures.amounts(norm, lang)[0]:
        at = where[a.at]
        end = at + len(text[at:where[a.end - 1] + 1].rstrip('.,;:!? '))
        if a.words or any(v.kind == 'money' and v.at <= at and end <= v.end for v in read):
            continue
        if a.value is None and any(v.kind == 'money' and at <= v.at and v.end <= end and all(
                not part or values_mod.names_only(part, v.currency, lang) for part in (text[at:v.at], text[v.end:end]))
                for v in read):
            continue
        # the money reader reads more than the amount ("$0.36" that code wrote, then "million"): its reading counts
        read = [v for v in read if not (v.at < end and at < v.end)]
        read.append(values_mod.amount_value(text[at:end], at, end, a.value, a.currency))
    for v in sorted(read, key=lambda v: v.at):
        if v.kind == 'phone' or any(a <= v.at and v.end <= b for a, b in free):
            continue                        # a phone number is a contact: the safety screen's
        same = v.kind == 'money' and v.amount is None and any(v.text in t for t in src.texts)
        if not same and not values_mod.given(v, src, scope.tz, now=now, currency=scope.currency, lang=lang,
                                             worked=scope.worked):
            found.append(v)
    if found:
        found = worked_beside(text, read, found, written, lang, scope)
    found = [(v.at, v.end, v.kind) for v in found]
    if found and src.partial:                       # its only source may lie beyond a limit: not checked
        if scope.check is not None:
            scope.check.unchecked('source_cut')
        raise Unread(any(kind == 'money' for _, _, kind in found))
    return sorted([*found, *((a, b, 'name') for a, b, wrong in spans if wrong
                            and not any(x <= a and b <= y for x, y in skip))])


_LINE = re.compile(r'[^\n]+')
_ENTRY = re.compile(r'\s*(?:\||[-*+] |\d+[.)] )')      # a table row or a list item: a line a total may stand under
_RULE = re.compile(r'[\s|:-]+')                          # the line under a table's header, an empty line


def worked_beside(text: str, read: list, found: list, written: str, lang: str, scope: Scope) -> list:
    """The figures of `found` that no exact sum explains. Code repeats the sum the reader sees, so no tool
    call is needed for it and a wrong result still has no source:
      - beside: the product, the total, the difference or the percentage of two given figures of the same line;
      - under: the total of the amounts that end the table rows or list items right above it (two of them or more,
        every one of them given or worked out the same way).
    A figure counts only as it is written, whole and exact, at its last digit; a figure worked out this way is a given
    one for the next. A wrong, a rounded-off or a hidden sum stays missing."""
    lines = [m.span() for m in _LINE.finditer(text)] or [(0, len(text))]
    home = lambda v: next((i for i, (a, b) in enumerate(lines) if a <= v.at < b), 0)  # noqa: E731
    usable = [v for v in read if v.amount is not None and v.kind in _IN_SUMS and not v.approx]
    left = [v for v in found if v not in usable]
    open_ = sorted((v for v in found if v in usable), key=lambda v: v.at)
    moved = True
    while moved and open_:
        moved = False
        for v in list(open_):
            beside = [o for o in usable if o not in open_ and home(o) == home(v)]
            if not _repeats(v, beside) and not _totals(v, text, lines[home(v)], usable, open_, written, lang, scope):
                continue
            open_.remove(v)
            moved = True
    return sorted([*left, *open_], key=lambda v: v.at)


_IN_SUMS = ('money', 'number', 'quantity', 'percent')


def _equals(v, amount: Decimal) -> bool:
    """Is this what `v` writes, to its last digit (never coarser than a cent)?"""
    step = min(v.step, Decimal(1)) if v.step else Decimal(1)
    return v.amount == amount or (step <= Decimal('0.01') and abs(v.amount - amount) <= step / 2)


def _repeats(v, given: list) -> bool:
    if v.kind in ('number', 'quantity') and v.whole and any(
            a.currency == b.currency and b.amount and a.amount == v.amount * b.amount
            for a, b in itertools.permutations([o for o in given if o.kind == 'money'], 2)):
        return True                                      # how many times the price goes into the amount of its row
    for a, b in itertools.combinations(given, 2):
        coins = {o.currency for o in (a, b) if o.kind == 'money'}
        if len(coins) > 1 or (v.kind == 'money' and v.currency and coins and coins != {v.currency}):
            continue
        shares = [o for o in (a, b) if o.kind == 'percent']
        if v.kind == 'percent':
            if len(coins) == 1 and not shares and a.kind == b.kind == 'money' and any(
                    y and _equals(v, 100 * x / y) for x, y in ((a.amount, b.amount), (b.amount, a.amount))):
                return True
            continue
        if len(shares) == 2:
            continue
        if a.kind == b.kind == 'money':                  # two amounts are added or taken away, never multiplied
            if v.kind == 'money' and (_equals(v, a.amount + b.amount) or _equals(v, abs(a.amount - b.amount))):
                return True
            continue
        if coins and v.kind not in ('money', 'number'):
            continue
        product = a.amount * b.amount / (100 if shares else 1)
        if _equals(v, product):
            return True
        if shares:                                       # the price with, or less, its percentage
            whole = a.amount if b in shares else b.amount
            if _equals(v, whole + product) or _equals(v, whole - product):
                return True
    return False


COUNT_MAX = 20                      # a bare whole number up to this is read as a count of what the answer lists


def _worked_out(name: str, scope: Scope, before: str, shown: str) -> bool:
    """Is this figure a count, or a sum, difference, product or share of two figures that stand together: in one message
    of the person, or in the question and the answer? Then it is no general knowledge, whoever worked it out."""
    def read(text):
        return [v for v in values_mod.reply_values('', text, scope.lang, scope.tz, scope.now)
                if v.kind in _IN_SUMS and v.amount]
    asked = read(name)
    if len(asked) != 1:
        return False
    v = asked[0]
    if v.kind == 'number' and v.amount == int(v.amount) and v.amount <= COUNT_MAX:
        return True
    if any(_near(v, amount) for amount in map(_plain_decimal, scope.worked) if amount is not None):
        return True                      # what `calculate` gave in this turn, rounded as an amount is written
    for text in dict.fromkeys(('\n'.join((scope.question, before[-limits.UNIT_CHARS:], shown)), *reversed(scope.said))):
        given = {(o.kind, o.amount, o.unit, o.currency): o for o in read(text)
                 if not (_alike(o, v) and o.amount == v.amount)}
        if any(_near(v, amount) for a, b in itertools.permutations(given.values(), 2) for amount in _results(v, a, b)):
            return True
    return False


def _plain_decimal(value) -> Decimal | None:
    try:
        return Decimal(str(value))
    except (ArithmeticError, ValueError):
        return None


def _alike(a, b) -> bool:
    return a.kind == b.kind and a.unit == b.unit and (a.currency == b.currency or not (a.currency and b.currency))


def _results(v, a, b):
    """What `a` and `b` come to, in the kind of figure `v` is."""
    if v.kind == 'percent':
        if a.kind != 'percent' and _alike(a, b):
            yield 100 * a.amount / b.amount
        return
    if not _alike(a, v):
        return
    if _alike(a, b) or b.kind == 'number':
        yield a.amount + b.amount
        yield abs(a.amount - b.amount)
    if b.kind == 'percent':
        yield a.amount * b.amount / 100
        yield a.amount * (100 + b.amount) / 100
        yield a.amount * (100 - b.amount) / 100
    elif b.kind in ('number', 'quantity') and not (a.kind == 'quantity' and _alike(a, b)):
        yield a.amount * b.amount
        yield a.amount / b.amount


def _near(v, amount: Decimal) -> bool:
    """The amount as written, or rounded to the digits written (two or more: 6,133 said as about 6,100)."""
    if _equals(v, amount):
        return True
    digits = len(v.amount.normalize().as_tuple().digits)
    return digits >= 2 and amount > 0 and round(amount, digits - 1 - amount.adjusted()) == v.amount


def _totals(v, text: str, line: tuple, usable: list, open_: list, written: str, lang: str, scope: Scope) -> bool:
    """Is `v` the total of the amounts that end the rows right above its line?"""
    if v.kind not in ('money', 'number'):
        return False
    above, total = [], Decimal(0)
    here = [(text[a:b], a) for a, b in (m.span() for m in _LINE.finditer(text[:line[0]]))]
    before = [(row, None) for row in (written or '')[-limits.UNIT_CHARS:].split('\n')]
    for row, at in reversed([*before, *here]):
        if _RULE.fullmatch(row) or not row:
            continue
        if not _ENTRY.match(row):
            break
        if at is None:
            values = [o for o in values_mod.reply_values('', row, lang, scope.tz, scope.now) if o.kind in _IN_SUMS]
        else:
            values = [o for o in usable if at <= o.at < at + len(row)]
        last = max(values, key=lambda o: o.at, default=None)
        if last is None or last.amount is None or last in open_ or last.kind not in ('money', 'number'):
            break
        if last.kind == 'money' and v.currency and last.currency not in (None, v.currency):
            break
        above.append(last)
        total += last.amount
        if len(above) > 1 and _equals(v, total):
            return True
    return False


class Unit(NamedTuple):
    """One unit of a reply as the checks leave it."""
    text: str                       # as shown: references written, a missing figure replaced by the visible words
    missing: tuple = ()             # the figures nothing gave: (code, as the model wrote it) each
    general: bool = False           # it states a figure that is not from the records (labelled, or nothing was read)
    names: tuple = ()
    read_ids: tuple = ()
    cited: bool = False             # its words name a record of an act, written by code
    notes: tuple = ()               # what was found in it, for the reply's record: ({kind, code}, ...)


def _private(text: str, before: str, scope: Scope | None) -> str:
    """The text with a private number nobody typed shown by its last digits only."""
    from services.agent import sensitive
    try:
        return sensitive.mask_after((before or '')[-CONTEXT:], text,
                                    scope.question if scope is not None else '')
    except Exception as exc:  # noqa: BLE001 - never shown in full because a reader failed
        if scope is not None and scope.check is not None:
            scope.check.unchecked('check_failed', exc)
        return re.sub(r'\d(?:[\s.-]?\d){7,}', sensitive.MASK, text)


def read_unit(sentence: str, scope: Scope, before: str = '', written: str | None = None) -> Unit:
    """One unit through the references, the figure check and the private numbers (module docstring). `before`: the reply
    released so far (what a number belongs to); `written`: what the person reads before this unit (the units shown and
    what waits to be shown with it: its zones are the context of a time with no zone). Deterministic, no model call; the
    codes never carry the sentence's words.

    The boundary of the check: past the references it never raises. What could not be checked is recorded on
    `scope.check`."""
    from services.agent import checks
    from services.agent import figures
    from services.agent.evidence import actions, origins
    check = scope.check if scope.check is not None else Check(scope.request_id)
    scope = _replace(scope, check=check)
    began = time.perf_counter()
    sentence, cited, notes = actions.resolve(sentence, scope)
    unit = figures.render(sentence, scope.table, scope.lang)
    pages = []
    names, ids = (), ()
    try:
        try:
            if checks.names(unit.text, scope.lang):
                notes = (*notes, {'kind': 'internal', 'code': 'internal_name'})
            if not cited:
                pages = checks.page_notes(unit.text, scope, before)
        except Exception as exc:  # noqa: BLE001 - nothing is added to a unit that could not be read
            check.unchecked('check_failed', exc)
        if unit.general:
            try:
                with limits.budget(check.left_s()):
                    names, ids = origins.general_sources(unit, scope)
            except Exception as exc:  # noqa: BLE001 - no verified origin, keep the labels
                check.unchecked('over_budget' if isinstance(exc, limits.OverBudget) else 'check_failed', exc)
                names = tuple(unit.text[a:b] for a, b in unit.general)
        found = [] if scope.draft else _figures(unit, scope, before if written is None else written)
    except Unread as exc:
        # The check did not finish. Keep the existing refusal for unverified sums.
        if exc.amount:
            names += _unchecked_amounts(unit, scope)
        found = [(a, b, 'not_computable') for a, b, _ in unit.claims]
    finally:
        check.spent_ms += (time.perf_counter() - began) * 1000
    # one amount of the person's own, times or over a plain number, is worked out by code here: nothing is claimed
    worked = [(a, b) for a, b, raw in unit.claims if figures.one_amount(raw)]
    found = [f for f in found if not any(f[0] < b and a < f[1] for a, b in worked)]
    # a sum of the person's own amounts that nothing beside it explains is left out in every answer: "of which $300 is
    # for ads" added to the $500 that holds it (figures._own_sum)
    claimed = [(a, b, 'not_computable', raw) for a, b, raw in unit.claims
               if any(x < b and a < y for x, y, _ in found)]
    typed = [(a, b, k) for a, b, k in found if not any(a < y and x < b for x, y, *_ in claimed)]
    if not scope.business:
        names += tuple(unit.text[a:b] for a, b, k in typed if k == 'money')
        typed = [(a, b, k) for a, b, k in typed if k == 'name']
    if names:
        try:
            with limits.budget(max(check.left_s(), 0.01)):
                names = tuple(n for n in names if not _worked_out(n, scope, before, unit.text))
        except Exception as exc:  # noqa: BLE001 - not decided: the line stays
            check.unchecked('over_budget' if isinstance(exc, limits.OverBudget) else 'check_failed', exc)
    text, refused = _without(unit.text, sorted([*claimed, *((a, b, f'not_given_{k}', unit.text[a:b]) for a, b, k in typed)]))
    for at, note in reversed(pages if not refused else []):
        text = text[:at] + note + text[at:]
    if cited and cited[0][3]:
        ids = (cited[0][3],)
    return Unit(_private(text, before, scope), (*unit.missing, *refused), bool(names), names, ids, bool(cited), tuple(notes))


def _without(text: str, parts: list) -> tuple[str, list]:
    """The text with each (start, end, code, as written) replaced by the visible words, and the codes."""
    from services.agent import figures
    out, at = [], 0
    for a, b, *_ in parts:
        if a < at:
            at = max(at, b)
            continue
        out += [text[at:a], figures.missing_words()]
        at = b
    return ''.join(out) + text[at:], [(code, raw) for _, _, code, raw in parts]


def unread(sentence: str, scope: Scope | None) -> Unit:
    """A unit whose read did not finish: its references written, its private numbers hidden, no figure checked."""
    from services.agent import figures
    unit = figures.render(sentence, scope.table if scope is not None else None, scope.lang if scope is not None else 'en')
    text, refused = _without(unit.text, [(a, b, 'not_computable', raw) for a, b, raw in unit.claims])
    names = tuple(unit.text[a:b] for a, b in unit.general) + _unchecked_amounts(unit, scope)
    return Unit('' if unit.missing or refused else _private(text, '', scope), (*unit.missing, *refused), bool(names), names)


def _unchecked_amounts(unit, scope: Scope | None) -> tuple:
    """The amounts typed outside references when the full check did not finish."""
    from services.agent import figures
    plain = list(unit.text)
    for a, b in (*unit.written, *unit.general):
        plain[a:b] = ' ' * (b - a)
    plain = ''.join(plain)
    try:
        with limits.budget(limits.UNIT_MS / 1000):
            norm, where = figures.shown_text(plain)
            amounts = figures.amounts(norm, scope.lang if scope is not None else 'en')[0]
            return tuple(plain[where[a.at]:where[a.end - 1] + 1].strip().rstrip('.,;:!?') for a in amounts)
    except Exception:  # noqa: BLE001 - not even that could be read: any number may be an amount
        return tuple(re.findall(r'\d+(?:[.,]\d+)*', plain))


def _figures(unit, scope: Scope, written: str) -> list:
    """`ungiven` inside the limits; raises Unread when the figures could not be read (counted on the check)."""
    check = scope.check
    if not values_mod.has_words(scope.lang) or not unit.text.strip():
        return []                           # the words around a figure cannot be read: the reply's note says so
    if len(unit.text) > limits.UNIT_CHARS:
        check.unchecked('unit_too_long')
        raise Unread(True)
    left = check.left_s()
    if left <= 0:
        check.unchecked('over_budget')
        raise Unread(True)
    try:
        with limits.budget(left):
            return ungiven(unit.text, scope, written, (*unit.written, *unit.general))
    except Unread:
        raise
    except limits.OverBudget as exc:
        check.unchecked('over_budget', exc)
    except Exception as exc:  # noqa: BLE001 - the boundary: a failure of the checker never fails the reply
        check.unchecked('check_failed', exc)
    raise Unread(True)


# ------------------------------------------------------------------ what is said under a reply

@dataclass
class Step:
    """What a finished reply carries beside its words."""
    notes: list = field(default_factory=list)   # [{kind, code}]
    lines: list = field(default_factory=list)   # Kalmex's own lines about it, each written under the reply
    missing: tuple = ()                     # the figures nothing gave: (code, as written) each, replaced in place
    general: bool = False                   # a figure that is not from the records stands in it
    general_names: tuple = ()


def unchecked_addresses(text: str, scope: Scope) -> list[str]:
    """The e-mail addresses, links and phone numbers of a text that nothing the person typed or this turn read holds."""
    from services.agent import checks
    groups = [scope.question, *scope.sources]
    pages = set(scope.page_texts)
    link_groups = [checks.URL.sub('', group) if group in pages else group for group in groups]
    # A named external link is citable as a link. Its destination is still unopened.
    for record in pages:
        link_groups.extend(url for url in (_page_result(record) or {}).get('other_site', ()) if isinstance(url, str))
    # the page code names beside a price it gave (origins.cite_prices)
    priced = [url for f in getattr(scope.table, 'figures', {}).values() if (url := (f.origin or {}).get('url'))]
    return checks.contacts(text, groups, link_groups=link_groups, opened_pages=(*scope.opened_pages, *priced))


# the kinds of a record in the log of acts, as the kinds of act a reply may speak of (claim_words.json)
_ROW_KINDS = {'kept': 'draft', 'rule': 'draft', 'restored': 'draft', 'confirmed': 'draft', 'forgotten': 'delete',
              'erased': 'delete', 'send': 'send', 'record': 'record', 'schedule': 'schedule', 'delete': 'delete',
              'draft': 'draft', 'post': 'post', 'pay': 'pay'}


def done_in(scope: Scope) -> set:
    """What the records of this turn and this chat say was done: kinds and tools ('*': a finished work, of any kind)."""
    done = set(scope.earlier)
    for outcome in scope.outcomes:
        if getattr(outcome, 'status', None) == 'done':
            done |= {str(getattr(outcome, 'kind', '') or ''), str(getattr(outcome, 'tool', '') or '')}
        elif getattr(outcome, 'status', None) == 'waiting_approval':
            done.add('waiting')              # an open card
    for _, status, kind, *_ in scope.action_rows:
        if status in ('done', 'sent'):
            done.add(_ROW_KINDS.get(str(kind), '*'))
    return done - {''}


def lines_under(text: str, scope: Scope, beside: str = '') -> list[str]:
    """Kalmex's own lines under a reply: what in the model's words (`text`, and `beside`, shown with it) was not checked,
    and that there is no record of an act it speaks of. They add to the reply and never change it."""
    from services.agent import checks
    from services.brain.words import words
    out = []
    loose = unchecked_addresses(f'{text}\n{beside}', scope)
    if loose:
        out.append(words('chat.not_checked', what=', '.join(loose)))
    if closed := checks.unopened_sites(text, scope):
        out.append(words('chat.page_unopened', site=', '.join(closed)))
    if checks.unrecorded(text, done_in(scope), question=scope.question, lang=scope.lang,
                         reported=scope.business or bool(scope.reads)):
        out.append(words('chat.no_record'))
    return out


def _unchecked(text: str, lang: str) -> bool:
    """A reply with figures in a language with no data file: they were not checked."""
    return not values_mod.has_words(lang) and bool(re.search(r'\d', text or ''))


_TABLE_ROW = re.compile(r'^\s*\|')
_TABLE_RULE = re.compile(r'^\s*\|?[\s:|-]*-{3,}[\s:|-]*$')


class Order:
    """When a unit is shown, so a line that opens something never stands over nothing. A line that opens a list (it ends
    with a colon), a table's header and rule rows, and a heading wait for the first unit of what they open. They are
    dropped only when everything they open was left out, which happens for one reason: a figure that no record holds."""

    def __init__(self):
        self.waiting: list[str] = []
        self.since = False          # a unit after the waiting ones was left out
        self.lost = False           # a unit under a waiting heading was left out
        self.table = False          # the waiting units include a table's header or rule
        self.in_table = False       # the rule of the current table was seen: its rows are data rows
        self.dropped = 0

    def pending(self) -> str:
        """What waits to be shown with the next released unit (it is read with that unit: the person reads both)."""
        return ''.join(self.waiting)

    def _part(self, unit: str) -> bool:
        return _is_row(unit) if self.table else sentences_mod.is_item(unit)

    def passed(self, unit: str) -> list[str]:
        """The units to show now, each with its list bullets in the one style."""
        return [sentences_mod.one_bullet(u) for u in self._passed(unit)]

    def _passed(self, unit: str) -> list[str]:
        out = []
        row = _is_row(unit)
        if not row:
            self.in_table = False
        if row and not self.in_table:
            # a table's header row or the rule under it: it waits for the table's first data row
            self.waiting.append(unit)
            self.table = True
            self.in_table = bool(_TABLE_RULE.match(unit.strip()))
            return out
        heads = list(itertools.takewhile(_opens_section, self.waiting))
        opens = self.waiting[len(heads):]               # a lead-in, a table's head
        if opens and not (self._part(unit) or not self.since):
            self.dropped += 1
            opens = []
        if _opens_section(unit):
            if opens:
                out, heads = [*heads, *opens], []
            while self.lost and heads and _heading(heads[-1]) >= _heading(unit):
                heads.pop()                             # all its section was left out
                self.dropped += 1
            self.waiting, self.since, self.table = [*heads, unit], False, False
            self.lost = self.lost and bool(heads)
            return out
        if sentences_mod.is_lead_in(unit) and not opens:
            self.waiting, self.since, self.table = [*heads, unit], False, False
            return out
        out = [*heads, *opens]
        self.waiting, self.since, self.lost, self.table = [], False, False, False
        if sentences_mod.is_lead_in(unit):
            self.waiting = [unit]
            return out
        out.append(unit)
        return out

    def left_out(self, unit: str) -> None:
        if not _is_row(unit):
            self.in_table = False
        elif not self.in_table and _TABLE_RULE.match(unit.strip()):
            self.in_table = True
        if self.waiting:
            self.since = self.lost = True

    def rest(self) -> list[str]:
        """After the last unit: a line that opened something nobody wrote is the reply's last words, and stays. One whose
        every line was left out goes."""
        if self.lost or self.since:
            return []
        out, self.waiting = self.waiting, []
        return out

    def end(self) -> int:
        if self.waiting:
            self.dropped += 1
            self.waiting, self.since, self.lost, self.table = [], False, False, False
        return self.dropped


def _is_row(unit: str) -> bool:
    return bool(_TABLE_ROW.match(unit.lstrip('\n')))


_HEADING = re.compile(r'^\s*(#{1,6})\s+\S')
_BOLD_LINE = re.compile(r'^\s*\*\*[^*\n]+\*\*:?\s*$')


def _heading(unit: str) -> int | None:
    """The level of a heading line (a mark-down heading, or a line that is all bold: level 7, below every mark-down
    level), None for any other unit."""
    text = unit.lstrip('\n')
    m = _HEADING.match(text)
    if m:
        return len(m.group(1))
    return 7 if _BOLD_LINE.match(text) else None


def _opens_section(unit: str) -> bool:
    """A heading that says nothing on its own: a mark-down heading, or a bold line that is no sentence and holds no
    figure."""
    level = _heading(unit)
    return level is not None and (level < 7 or not re.search(r'\d|[.!?]\W*$', unit))


async def finish(release, lang: str = 'en', check: Check | None = None) -> Step:
    """After the reply was written: what it carries beside its words. `check`: the reply's Check (what could not be
    checked); the release's own limit (a unit its worker thread did not finish in time) is counted too."""
    await release.settle()
    dropped = release.end_units()
    codes = list(dict.fromkeys([*(check.codes if check is not None else ()), *release.unchecked]))
    step = _step(release.notes, codes, dropped, release.missing, release.general, _unchecked(release.said, lang))
    step.general_names = tuple(getattr(release, 'general_names', ()))
    if release.scope is not None:
        step.lines = await asyncio.to_thread(lines_under, release.model_words(), release.scope,
                                             getattr(release, 'beside', ''))
    return step


def _step(found, codes, dropped: int, missing, general: bool, unread_language: bool) -> Step:
    """The notes of a reply, each once (codes only)."""
    notes = [*found, *([{'kind': 'reply', 'code': 'figures_unchecked'}] if unread_language else []),
             *({'kind': 'reply', 'code': c} for c in codes),
             *([{'kind': 'reply', 'code': 'lead_in_dropped'}] if dropped else []),
             *({'kind': 'figure', 'code': code} for code in dict.fromkeys(code for code, _ in missing))]
    return Step([n for i, n in enumerate(notes) if n not in notes[:i]], [], tuple(missing), general)


def business_currency(business) -> str | None:
    """The business's currency from its business context (services/business_context.py, read once by the turn); None
    when it is not set or could not be read: a bare source figure then supports no amount of money."""
    return getattr(business, 'currency', None) or None


class Reply(NamedTuple):
    said: list                      # the units shown (stripped)
    missing: list                   # the figures nothing gave: (code, as written)
    general: bool
    step: Step


def check_reply(text: str, scope: Scope) -> Reply:
    """A whole reply through the checks, without a stream (tests, the good-reply set, the speed note): the same cut,
    order and checks as the release."""
    if scope.check is None:
        scope = _replace(scope, check=Check(scope.request_id))
    said, missing, general, notes, own = [], [], False, [], []
    before, order = '', Order()
    for a, b in sentences_mod.units(text or '', scope.lang):
        if not text[a:b].strip():
            continue
        unit = read_unit(text[a:b], scope, before, before + order.pending())
        missing += unit.missing
        general |= unit.general
        notes += unit.notes
        if not unit.cited:
            own.append(unit.text)
        for shown in order.passed(unit.text):
            said.append(shown.strip())
            before += shown
    said += [t.strip() for t in order.rest()]
    step = _step(notes, list(scope.check.codes), order.end(), missing, general, _unchecked(''.join(said), scope.lang))
    step.lines = lines_under(''.join(own), scope)
    return Reply(said, missing, general, step)


__all__ = ['Scope', 'Check', 'Unit', 'Reply', 'read_unit', 'unread', 'ungiven', 'finish', 'check_reply', 'lines_under',
           'unchecked_addresses', 'done_in', 'Step', 'Order', 'COUNTS']
