"""The scan of a forget: which stored texts state the forgotten fact.

Why it failed: forget part 1 hides only the requests it can trace by provenance, so a reply in which Kalmex repeated the
fact in other words stayed readable. The class: forgetting judged by where a text came from, never by what it says.
The general feature (fix round 1): the scan asks "how much of the fact does ONE sentence of this text say". One rule for
every business size and every fact length; no model call; the database checks every proposed row again before it hides
it.

The fact is split into parts (each sentence of its stored texts) and each part into items: words of 3 or more letters
(Unicode letter classes, matched by containment), figures (typed values the truth check reads as the fact's own, a date
of a range only at its edges or as the whole range) and identifiers (e-mail addresses, links, phone numbers, codes with
digits). An item weighs log((N + 1) / (df + 0.5)), N the requests of the business and df the requests that hold it, not
below `min_weight`; the sentences that already say a whole part are left out of df, or restating the fact would make
its words look common. The coverage of a sentence for a part is the weight of the part's items it holds over the
weight of all the part's items. A request is proposed when one of its sentences reaches `coverage_threshold` for one
part, or holds an identifier of the fact. No word list; nothing depends on the size of the business.

The fact's text lives in the Anchors of one scan and nowhere else: nothing here logs a text, a word or a figure, and an
error says only its type. The scan proposes rows; it hides nothing itself.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

from services.agent.evidence import sentences as sentence_reader, values

DATA = json.loads((Path(__file__).parent / 'data' / 'forget.json').read_text(encoding='utf-8'))
JOINERS = frozenset(DATA['number_joiners'])
LETTERS = re.compile(r'[^\W\d_]+')
WORD = re.compile(r'[^\W\d_]{%d,}' % int(DATA['word_min_letters']), re.UNICODE)
IDENTIFIER_KINDS = frozenset({'id', 'version', 'address', 'phone'})
LANG = 'en'                     # the truth check's one language file today


def _sentences(text: str) -> list:
    try:
        parts = sentence_reader.split(text or '', LANG)
    except Exception:  # noqa: BLE001 - an unreadable text is one sentence
        parts = [text or '']
    return [p for p in parts if p.strip()] or ([text] if (text or '').strip() else [])


def without_own(text: str, spans) -> str:
    """The words of an answer that a person or a source gave: the text without Kalmex's own lines (the answer's
    own_lines spans, [[start, end], ...]). The one place the scan leaves Kalmex's own lines out; what lies outside the
    spans, the model's sentences, is judged as before. A span out of range or unreadable is ignored."""
    text = str(text or '')
    cuts = []
    for sp in spans if isinstance(spans, list) else ():
        try:
            a, b = int(sp[0]), int(sp[1])
        except (TypeError, ValueError, IndexError, KeyError):
            continue
        if 0 <= a < b:
            cuts.append((a, min(b, len(text))))
    out, at = [], 0
    for a, b in sorted(cuts):
        if a > at:
            out.append(text[at:a])
        at = max(at, b)
    out.append(text[at:])
    return ''.join(out)


def own_values(text: str, spans) -> str:
    """The values put INTO Kalmex's own lines (an address, a title, a search word, a name): the text of the own spans
    without its figures. The words around them are Kalmex's own ("Searched the web", "Read:") and weigh nothing, as
    common words; the figures of a counter ("(3)", "0.02 USD") are Kalmex's own and are dropped; addresses (links and
    e-mail addresses) are kept whole, digits included."""
    text = str(text or '')
    out = []
    for sp in spans if isinstance(spans, list) else ():
        try:
            a, b = int(sp[0]), int(sp[1])
        except (TypeError, ValueError, IndexError, KeyError):
            continue
        if not 0 <= a < b:
            continue
        seg = text[a:b]
        kept = []
        for rx in (values._EMAIL, values._URL):
            kept += [m.group(0) for m in rx.finditer(seg)]
        out.append(' '.join(kept) + ' ' + re.sub(r'\d+', '', re.sub(r'https?://\S+', ' ', seg)))
    return '\n'.join(out)


class Quote(str):
    """A stored text that is the person's own words for the fact (its source quote), not its label or value."""


@dataclass
class Anchors:
    """What the forgotten fact says, held in memory for one scan: its items and its parts."""
    items: list = field(default_factory=list)          # item i: ('w', word) | ('f', kind, written, fact figure) | ('i', token)
    parts: list = field(default_factory=list)          # each part: the item numbers of one sentence of the fact
    words: dict = field(default_factory=dict)          # word -> item number
    figures: list = field(default_factory=list)        # (item number, the fact's Value, the sentence it is read in)
    identifiers: dict = field(default_factory=dict)    # identifier text (lower case) -> item number
    text: str = ''
    quote_parts: set = field(default_factory=set)      # indexes of the parts that come only from a source quote
    contextual: dict = field(default_factory=dict)    # short decimal spelling -> nearby subject patterns
    own: frozenset = frozenset()                       # the items of the label and value parts

    @classmethod
    def of(cls, texts) -> 'Anchors':
        a = cls()
        a.text = '\n'.join(str(t) for t in texts if t)
        for text in sorted(texts, key=lambda t: isinstance(t, Quote)):       # the label and the value first
            for sentence in _sentences(str(text or '')):
                items = a._part(sentence, isinstance(text, Quote))
                if items and items not in a.parts:
                    a.parts.append(items)
                    if isinstance(text, Quote):
                        a.quote_parts.add(len(a.parts) - 1)
        a.own = frozenset().union(*(p for n, p in enumerate(a.parts) if n not in a.quote_parts))
        return a

    def whole(self, n: int, held) -> bool:
        """Does a sentence holding `held` say the whole of part n? (the one rule of quote parts: see whole_enough)"""
        part = self.parts[n]
        if not part <= held:
            return False
        return self.whole_enough(n, part, held)

    def whole_enough(self, n: int, part, held) -> bool:
        """The one rule of a part that comes from the quote: a quote of two or more items says the fact alone; a quote of
        one item (the word the person typed back, "Noa", "yes") counts only together with another item of the label or
        the value. The safe side: a full name typed back is marked too often (S15.27 reads those), a fact like "heart
        disease" is never missed."""
        if n not in self.quote_parts or len(part) > 1:
            return True
        typed = ' '.join(str(self.items[i][-1]) for i in part)
        # another item of the label or the value, not one the quote's own word merely contains ("day" in "Thursday")
        return any(i in held and not (self.items[i][0] == 'w' and self.items[i][1] in typed) for i in self.own - part)

    def _item(self, key) -> int:
        for i, k in enumerate(self.items):
            if k == key:
                return i
        self.items.append(key)
        return len(self.items) - 1

    def says_number(self, text):
        return any(num in text and any(rx.search(text) for rx in patterns)
                   for num, patterns in self.contextual.items())

    def _short_subject(self, sentence, found, quote):
        """A short number may be read as an id, including its label, or as a plain number.
        Neither its digits nor a fragment of its label can prove that fact on its own."""
        if len(found) != 1 or found[0].kind not in ('id', 'number'):
            return False
        value = found[0]
        number = (value.token or value.text).strip()
        if not re.fullmatch(r'\d{1,3}', number):
            return False
        match = re.search(rf'(?<!\w){number}(?!\w)', sentence)
        if not match:
            return False
        if quote and self.contextual.get(number):
            return True  # a shorter quote must not discard the stored subject
        def terms(text):
            return [w for w in LETTERS.findall(text.casefold()) if w not in JOINERS]

        label, _, prefix = sentence[:match.start()].rpartition(':')
        left, right = terms(prefix), terms(sentence[match.end():])
        # In a count the subject often follows the number and repeats the stored label.
        named = terms(label)
        subject = named if named and right[:len(named)] == named else left or named or right[:2]
        subject = subject[-2:]
        patterns = self.contextual.setdefault(number, [])
        if subject:
            words = r'[\W_]+'.join(subject)
            gap = r'[\W_]+(?:[^\W\d_]+[\W_]+){0,2}'
            digits = rf'(?<!\d[.,]){number}(?![.,]\d)'
            patterns.append(re.compile(rf'(?<!\w)(?:{words}{gap}{digits}|{digits}{gap}{words})(?!\w)', re.I))
        return True

    def _part(self, sentence: str, quote=False) -> frozenset:
        low = sentence.casefold()
        out = set()
        try:
            found = values.values_in(sentence, LANG)
        except Exception:  # noqa: BLE001 - an unreadable text has no figures; the words still hold
            found = []
        if self._short_subject(sentence, found, quote):
            return frozenset()
        absorbed = set()            # the words a figure is written with ("18 percent", "9,400 USD") are the figure's own
        for v in found:
            if v.kind not in values._FREE_KINDS and v.kind not in IDENTIFIER_KINDS:
                absorbed.update(WORD.findall(v.text.casefold()))
        for w in sorted(set(WORD.findall(low)) - absorbed)[:int(DATA['max_fact_words'])]:
            i = self.words.get(w)
            if i is None:
                i = self.words[w] = self._item(('w', w))
            out.add(i)
        for rx in (values._EMAIL, values._URL):          # the shapes the truth check itself reads (values.py)
            for m in rx.finditer(sentence):
                t = m.group(0).casefold().rstrip('.,;:!?)')
                i = self.identifiers.get(t)
                if i is None:
                    i = self.identifiers[t] = self._item(('i', t))
                out.add(i)
        for v in found:
            if v.kind in values._FREE_KINDS:
                continue
            if v.kind in IDENTIFIER_KINDS:
                t = (v.token or v.text).casefold()
                i = self.identifiers.get(t)
                if i is None:
                    i = self.identifiers[t] = self._item(('i', t))
                    self.figures.append((i, v, sentence))     # read by the truth check too: another way to write it
                out.add(i)
                continue
            key = ('f', v.kind, v.text.casefold())
            i = next((n for n, k in enumerate(self.items) if k == key), None)
            if i is None:
                i = self._item(key)
                self.figures.append((i, v, sentence))
            out.add(i)
        return frozenset(out)


class Scan:
    """One pass over legacy requests without the fact_links marker: feed pages, then read the proposals once."""

    def __init__(self, anchors: Anchors, *, cache_limit: int = 20000):
        self.a = anchors
        self.n = 0
        self.rows: list = []        # (request id, side 'R3'|'R4', frozenset of item numbers) one per sentence holding an item
        self._context_hits = set()
        self._verdicts: dict = {}
        self._gate = None
        self._cache_limit = cache_limit

    # ------------------------------------------------------------ one sentence

    def keys(self, text: str) -> frozenset:
        """The item numbers one sentence holds."""
        if not text:
            return frozenset()
        low = text.casefold()
        out = set()
        for word, i in self.a.words.items():
            if word in low:
                out.add(i)
        for ident, i in self.a.identifiers.items():
            if ident in low:
                out.add(i)
        if self.a.figures and self._may_hold_a_figure(low):
            out |= self._figures(text[:int(DATA['figure_text_max_chars'])])
        return frozenset(out)

    def _may_hold_a_figure(self, low: str) -> bool:
        """Reading a sentence's typed values is the costly step. A stored figure can support one of the fact's only if
        the sentence has a digit or a word the fact's figures are written with ("December", "Friday", "percent"); a
        figure written in other words alone (nine thousand dollars for 9,400 USD) is a paraphrase, not promised."""
        if self._gate is None:
            self._gate = frozenset(w for _, fact, _ in self.a.figures for w in WORD.findall(fact.text.casefold()))
        return any(c.isdigit() for c in low) or any(w in low for w in self._gate)

    def _figures(self, text: str) -> set:
        out = set()
        try:
            found = values.values_in(text, LANG)
        except Exception:  # noqa: BLE001 - one unreadable text proposes nothing by figures
            return out
        for v in found:
            if v.kind in values._FREE_KINDS:
                continue
            memo = (v.kind, v.text)
            hit = self._verdicts.get(memo)
            if hit is None:
                hit = self._same(v)
                if len(self._verdicts) < self._cache_limit:
                    self._verdicts[memo] = hit
            out |= hit
        return out

    def _same(self, v) -> frozenset:
        """The item numbers of the fact's own figures and identifiers this stored figure is: the truth check supports it
        from the fact's text, and a date of the fact's range of days counts only at the range's edges or as the whole
        range (the reader gives "December 1-20" every day in it, and a day inside it is not the fact)."""
        out = set()
        if v.kind in IDENTIFIER_KINDS:
            i = self.a.identifiers.get((v.token or v.text).casefold())
            if i is not None:
                return frozenset([i])
        for i, fact, said in self.a.figures:
            try:
                if fact.kind != v.kind or v.relative or v.bound or not values.given(
                        v, values.sources_of((said,), LANG, values.UTC, None), lang=LANG):
                    continue
                if v.kind == 'date' and not self._date_is_an_edge(v, fact):
                    continue
                out.add(i)
            except Exception:  # noqa: BLE001 - an unreadable figure proposes nothing
                continue
        return frozenset(out)

    @staticmethod
    def _date_is_an_edge(v, f) -> bool:
        if (v.month is None or v.day is None) and not v.days:
            return True                                    # a weekday or a relative day: the truth check's verdict stands
        stored = {(d[-2], d[-1]) for d in v.days} if v.days else {(v.month, v.day)}
        if f.days:
            edges = {(f.days[0][-2], f.days[0][-1]), (f.days[-1][-2], f.days[-1][-1])}
            whole = {(d[-2], d[-1]) for d in f.days}
            return (bool(v.days) and stored == whole) or (not v.days and stored <= edges)
        if f.month is not None and f.day is not None:
            return stored == {(f.month, f.day)}
        return True

    # ------------------------------------------------------------ pages

    def feed(self, rows) -> None:
        """Rows of kalmex_forget_scan_page_v2: {id, message, kalmex: [texts], answer, own: [[start, end]]}. The answer's
        own lines are cut out here (Kalmex's own words are never judged as a person's or a source's)."""
        for row in rows:
            self.n += 1
            rid = str(row['id'])
            kalmex = [*(row.get('kalmex') or ())]
            if row.get('answer'):
                kalmex.append(without_own(row['answer'], row.get('own')))
                kalmex.append(own_values(row['answer'], row.get('own')))
                if self.a.contextual and row.get('own'):
                    # A code in an inserted title is meaningful even though counters in own lines are not.
                    for sentence in _sentences(row['answer']):
                        if self.a.says_number(sentence):
                            self._context_hits.add((rid, 'R3'))
            for side, texts in (('R4', [row.get('message') or '', *(row.get('person') or ())]), ('R3', kalmex)):
                for text in texts:
                    for sentence in _sentences(text or ''):
                        if self.a.contextual and self.a.says_number(sentence):
                            self._context_hits.add((rid, side))
                        if not self.a.items:
                            continue
                        held = self.keys(sentence)
                        if held:
                            self.rows.append((rid, side, held))

    # ------------------------------------------------------------ what it proposes

    def weights(self) -> dict:
        """item number -> weight, from the requests that hold it outside the sentences that already say a whole part."""
        holders: dict = {}
        for rid, _, held in self.rows:
            if any(self.a.whole(n, held) for n in range(len(self.a.parts))):
                continue
            for i in held:
                holders.setdefault(i, set()).add(rid)
        lowest = float(DATA['min_weight'])
        return {i: max(lowest, math.log((self.n + 1) / (len(holders.get(i, ())) + 0.5))) for i in range(len(self.a.items))}

    def _says(self, w: dict) -> set:
        """The row numbers that say the fact under these weights."""
        threshold = float(DATA['coverage_threshold'])
        top = math.log((self.n + 1) / 0.5)
        cap = float(DATA['rare_items_enough']) * top          # this many of the rarest items say a fact
        ids = set(self.a.identifiers.values())
        totals = [sum(w[i] for i in part) for part in self.a.parts]
        rare_figures = {i for i, _, _ in self.a.figures
                        if self.a.items[i][0] == 'f' and any(c.isdigit() for c in self.a.items[i][-1])
                        and not re.fullmatch(r'\d{1,3}', str(self.a.items[i][-1]).strip())
                        and w[i] >= float(DATA['rare_figure_share']) * top}
        out = set()
        for n, (_, _, held) in enumerate(self.rows):
            if held & ids or held & rare_figures or any(
                    t > 0 and sum(w[i] for i in part & held) >= min(threshold * t, cap) and self.a.whole_enough(k, part, held)
                    for k, (part, t) in enumerate(zip(self.a.parts, totals))):
                out.add(n)
        return out

    def proposals(self) -> list:
        """[(request id, 'R3' | 'R4')]: a request one of whose sentences says the fact."""
        return sorted(self._context_hits | {(self.rows[n][0], self.rows[n][1]) for n in self._says(self.weights())})
