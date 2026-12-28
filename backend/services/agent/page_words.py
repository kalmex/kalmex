"""The running text of a picture: two or three readings of it, laid beside each other word by word.

Compared line by line, one "mouth" for "month" threw a whole clause away, and other line ends nearly the whole page (real
readings of photos, 26 Dec 2026). Here every place of the page has one column with what each reading has there, a word or
nothing. A word stands when two readings have it in the same column. Every other column gets the mark, also when only one
of three has a word there. One thing goes without a sign: a whole line one reading has at another place than the two others.

Table cells, fields and facts with a name that one of the readings gave as such stay with `source_transcription.compare`.
What two readings take wrong in the same way, nothing here can see."""

from __future__ import annotations

import json
import re
import unicodedata
from bisect import bisect_left
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from difflib import SequenceMatcher
from functools import lru_cache
from itertools import combinations
from pathlib import Path

RULE = json.loads(Path(__file__).with_name('source_transcription.json').read_text(encoding='utf-8'))
_CODES = '|'.join(RULE['currencies'].values())
_MONEY = re.compile(rf'([+-]?) ?({_CODES})? ?([+-]?) ?(\d{{1,3}}(?:,\d{{3}})+|\d+)(\.\d+)? ?({_CODES}|%)?', re.I)
_BREAK = re.compile(r'[^\W\d_][-\u2010\u00ad]$')            # a letter and a hyphen at the end of a line
_FIGURE = re.compile(r'\d')
_ALONE = re.compile('([\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff])')  # writing without spaces: each sign is a word
_SAME_SIGN = str.maketrans({'\u2018': "'", '\u2019': "'", '\u201a': "'", '\u2032': "'", '\u201c': '"', '\u201d': '"', '\u201e': '"', '\u2033': '"'})

SMALL, LARGE = 1_000, 8_000      # columns are searched in full up to so many combinations; first the page is cut at words that stand there once
ALL = 120_000                    # and so many for a whole page: beyond it the rest gets the mark
LOOSE = 3
NEVER = -10 ** 9
PASSAGE = 8                      # a line of so many words that stands elsewhere in the other reading is shown, with a mark before it


def normal(value: str):
    folded = ' '.join(unicodedata.normalize('NFC', value).casefold().split())
    for sign, code in RULE['currencies'].items():
        folded = folded.replace(sign, code.casefold())
    match = _MONEY.fullmatch(folded)
    if match:
        sign, before, inner, whole, fraction, after = match.groups()
        if not (before and after or sign and inner or whole.startswith('0') and len(whole) > 1):
            # three digits behind the point: 250.000 is a quarter of a million in much of the world, and never 250.00
            thousands = (fraction,) if fraction and len(fraction) == 4 else ()
            return ('number', before or after, Decimal((sign or inner) + whole.replace(',', '') + (fraction or '')), *thousands)
    if 8 <= len(folded) <= 20 and re.search(r'\b\d{4}\b', folded):
        for fmt in RULE['dates']:
            try:
                return ('date', datetime.strptime(folded, fmt).date())
            except ValueError:
                pass
    return ('text', folded)


@dataclass(eq=False)
class Word:
    text: str
    line: int
    key: str
    glued: bool = False         # no space before it


def words(lines: list[str]) -> list[Word]:
    return [Word(text, i, _key(text), n > 0) for i, line in enumerate(lines) for run in line.split()
            for n, text in enumerate(x for x in _ALONE.split(run) if x)]


@lru_cache(4096)
def _key(word: str) -> str:
    folded = unicodedata.normalize('NFC', word).casefold().translate(_SAME_SIGN)
    if _FIGURE.search(folded):          # as it is printed: brackets, a dash, a stroke or a nought at a figure can change it
        return folded.rstrip('.,;:!')
    return folded.strip('"\'.,;:!()[]-\u2013\u2014') or folded


@lru_cache(65536)
def _pair(a: str, b: str) -> int:
    """What it is worth to put two words into one column: the same, one misread for the other, or two different words."""
    if a == b:
        return 4
    figures = [bool(_FIGURE.search(x)) for x in (a, b)]
    return -2 if all(figures) or not any(figures) and SequenceMatcher(None, a, b, autojunk=False).ratio() >= .5 else -6


class _Table:
    """The columns of up to three readings, each a place in every reading or None."""

    def __init__(self, readings: list[list[str]]):
        self.keys, self.left = readings, ALL
        self.unsure = set()                                 # columns that could as well be laid otherwise
        self.columns = []
        self._between([(0, len(r)) for r in readings])

    def _put(self, column, unsure=False):
        if unsure:
            self.unsure.add(len(self.columns))
        self.columns.append(tuple(column))

    def _between(self, at):
        """Lay the words of these stretches, one of each reading, into columns."""
        here = [r for r, (a, b) in enumerate(at) if a < b]
        least = min((b - a for a, b in at if a < b), default=0) if len(here) > 1 else 0
        head = tail = 0
        while head < least and len({self.keys[r][at[r][0] + head] for r in here}) == 1:
            head += 1
        while tail < least - head and len({self.keys[r][at[r][1] - tail - 1] for r in here}) == 1:
            tail += 1
        if any(at[r][1] - at[r][0] != head + tail for r in here):
            head, tail = max(head - LOOSE, 0), max(tail - LOOSE, 0)     # the last ones may belong to another place
        for n in range(head):
            self._put(at[r][0] + n if r in here else None for r in range(len(at)))
        self._middle([(a + head, b - tail) if r in here else (a, b) for r, (a, b) in enumerate(at)])
        for n in range(tail, 0, -1):
            self._put(at[r][1] - n if r in here else None for r in range(len(at)))

    def _middle(self, at):
        here = [r for r, (a, b) in enumerate(at) if a < b]
        nothing = [(a, a) for a, _ in at]
        size = 1
        for a, b in at:
            size *= b - a + 1
        if len(here) > 1 and size > SMALL:
            cuts = self._cuts(at, here)
            if cuts:
                last = [a for a, _ in at]
                for places, n in cuts:
                    self._between([(last[r], places[r]) if r in here else nothing[r] for r in range(len(at))])
                    for k in range(n):
                        self._put(places[r] + k if r in here else None for r in range(len(at)))
                    last = [places[r] + n if r in here else last[r] for r in range(len(at))]
                return self._between([(last[r], at[r][1]) if r in here else nothing[r] for r in range(len(at))])
            if len(here) == 3:              # one reading has something else here: the two others are laid beside each other without it
                two = max(combinations(here, 2), key=lambda two: sum(n for _, n in self._cuts(at, two)))
                if self._cuts(at, two):
                    self._middle([at[r] if r in two else nothing[r] for r in range(len(at))])
                    return self._alone(at, next(r for r in here if r not in two))
        if len(here) < 2 or size > LARGE or size > self.left:
            for r in here:
                self._alone(at, r)
            return None
        self.left -= size
        return self._search(at, here)

    def _alone(self, at, r):
        for i in range(*at[r]):
            self._put(i if x == r else None for x in range(len(at)))

    def _cuts(self, at, here):
        """Runs of words that stand once in each of these stretches, in the same order: [({reading: where}, how many)]."""
        for n in (6, 4, 3, 2):
            found = []
            for r in here:
                keys, (a, b) = self.keys[r], at[r]
                runs = [tuple(keys[i:i + n]) for i in range(a, b - n + 1)]
                count = Counter(runs)
                found.append({run: a + i for i, run in enumerate(runs) if count[run] == 1})
            shared = sorted((place, *(f[run] for f in found[1:])) for run, place in found[0].items() if all(run in f for f in found[1:]))
            for k in range(1, len(here)):
                shared = _rising(shared, k)
            out = []
            for places in shared:
                if out and any(p < q + out[-1][1] for p, q in zip(places, out[-1][0])):
                    longer = {p + n - q for p, q in zip(places, out[-1][0])}
                    if len(longer) == 1:                    # the same run, some words further
                        out[-1] = (out[-1][0], longer.pop())
                else:
                    out.append((places, n))
            if out:
                return [(dict(zip(here, places)), n) for places, n in out]
        return []

    def _search(self, at, here):
        """The best columns of small stretches, searched in full. Where two ways are equally good and do not say the same, the difference is unsure."""
        seq = [self.keys[r][at[r][0]:at[r][1]] for r in here]
        dims = [len(s) + 1 for s in seq]
        k = len(here)
        steps = [1] * k
        for i in range(k - 2, -1, -1):
            steps[i] = steps[i + 1] * dims[i + 1]
        moves = [m for size in range(k, 0, -1) for m in combinations(range(k), size)]
        worth = {(x, y): [[_pair(a, b) for b in seq[y]] for a in seq[x]] for x, y in combinations(range(k), 2)}
        price = [-2 * len(m) * (k - len(m)) for m in moves]
        jump = [sum(steps[x] for x in m) for m in moves]
        spots = [()]
        for d in dims:
            spots = [(*s, i) for s in spots for i in range(d)]
        # best[place][n]: the best way to here whose last column was of kind n; going on in another kind costs a little, so
        # that a run of words stays together
        best = [None] * len(spots)
        best[0] = [0] * len(moves)
        kinds = range(len(moves))
        for here_at, spot in enumerate(spots):
            if not here_at:
                continue
            row = [NEVER] * len(moves)
            for n, m in enumerate(moves):
                if all(spot[x] for x in m):
                    before = best[here_at - jump[n]]
                    got = price[n] + max(before[n], max(before) - 1)
                    for x, y in combinations(m, 2):
                        got += worth[x, y][spot[x] - 1][spot[y] - 1]
                    row[n] = got
            best[here_at] = row

        def way(order):
            spot, here_at, out = spots[-1], len(spots) - 1, []
            top = max(best[here_at])
            n = next(n for n in order if best[here_at][n] == top)
            while here_at:
                m = moves[n]
                out.append(tuple(at[r][0] + spot[here.index(r)] - 1 if r in here and here.index(r) in m else None for r in range(len(at))))
                spot = tuple(s - (x in m) for x, s in enumerate(spot))
                here_at -= jump[n]
                if here_at:
                    before = best[here_at]
                    top = max(before[n], max(before) - 1)
                    n = next(o for o in order if before[o] - (o != n) == top)
            return out[::-1]
        ways = [way(kinds), way(kinds[::-1])]
        sure = [[(key, n) for n, c in enumerate(w) if (key := _vote(self.keys, c)[0])] for w in ways]
        said = [[key for key, _ in x] for x in sure]
        first, last = len(ways[0]), 0
        if said[0] != said[1]:              # another way is as good and says something else: open from the first difference to the last
            short, same, back = min(map(len, said)), 0, 0
            while same < short and said[0][same] == said[1][same]:
                same += 1
            while back < short - same and said[0][-back - 1] == said[1][-back - 1]:
                back += 1
            first = sure[0][same - 1][1] + 1 if same else 0
            last = sure[0][-back][1] if back else len(ways[0])
            if first >= last:               # the other way has a word more between two that stand beside each other here
                first, last = max(first - 1, 0), first
        for n, column in enumerate(ways[0]):
            self._put(column, first <= n < last)


def _rising(places, k):
    """The longest part of these places that also rises in their k-th number."""
    tops, ends, before = [], [], {}
    for n, p in enumerate(places):
        i = bisect_left(tops, p[k])
        tops[i:i + 1], ends[i:i + 1] = [p[k]], [n]
        before[n] = ends[i - 1] if i else None
    out, n = [], ends[-1] if ends else None
    while n is not None:
        out.append(places[n])
        n = before[n]
    return out[::-1]


def _vote(keys, column):
    """(the word two readings have in this column or None, the readings that have it)."""
    has = [(keys[r][i], r) for r, i in enumerate(column) if i is not None]
    for key, _ in has:
        who = [r for other, r in has if other == key]
        if len(who) > 1:
            return key, who
    return None, []


@dataclass(frozen=True)
class Blend:
    lines: tuple[str | None, ...]       # in the lines of the first reading; None for one in which nothing is sure
    open: tuple[tuple[int, str, tuple[str, ...]], ...]     # short lines with one open place: which line, the words around it, what the readings have there
    sure: bool
    more: tuple = ()


def blend(first: list[str], second: list[str], third: list[str], mark: str) -> Blend:
    """What two of the readings have at the same place; `mark` stands where they do not agree."""
    said = [words(x) for x in (first, second, third)]
    said = said if third else said[:2]
    keys = [[w.key for w in x] for x in said]
    table = _Table(keys)
    columns = [(c, *_vote(keys, c), n in table.unsure) for n, c in enumerate(table.columns)]
    columns = _joined(said, columns)
    quiet, passage = _moved(said, columns)
    lines, options, inside = [[]], {}, False
    whole = {}                                              # lines of the later readings the first has nothing of
    for column, key, _who, _unsure in columns:
        for r, i in enumerate(column):
            if r and i is not None:
                whole[r, said[r][i].line] = whole.get((r, said[r][i].line), True) and column[0] is None
    for n, (column, key, who, unsure) in enumerate(columns):
        if n in quiet:
            continue
        r = 0 if column[0] is not None else (who or [x for x, i in enumerate(column) if i is not None])[0]
        word = said[r][column[r]]
        begins = column[r] == 0 or said[r][column[r] - 1].line != word.line
        own = r > 0 and whole[r, word.line]
        if lines[-1] and (begins and (r == 0 or own) or inside != own):
            lines.append([])
        inside = own
        if n in passage:
            if n in passage[n][:1]:
                lines[-1].append((mark, False))
            lines[-1].append((word.text, word.glued))
        elif key is None or unsure:
            lines[-1].append((mark, False))
            options.setdefault(len(lines) - 1, []).append([said[x][i].text for x, i in enumerate(column) if i is not None])
        else:
            shown = said[who[0]][column[who[0]]]
            lines[-1].append((shown.text, shown.glued))
    out, open_, last, sure = [], [], None, True
    for n, line in enumerate(x for x in lines if x):
        text = ''
        for word, glued in line:
            if word == mark and text.endswith(mark):
                continue
            text += word if glued or not text else ' ' + word
        rest = text.replace(mark, ' ').split()
        # a sum without a word says nothing: nobody knows what it is for. Read alike, so no further reading helps
        kind = 'open' if not rest else 'bare' if normal(text)[0] == 'number' and not text.isdigit() else 'said'
        sure = sure and kind != 'open' and mark not in text
        if kind != 'said':
            out += [None] if kind != last else []
            last = kind
            continue
        last = kind
        out.append(text)
        if text.count(mark) == 1 and len(rest) < PASSAGE and len(options.get(n, [])) == 1:
            open_.append((n, ' '.join(rest), tuple(options[n][0])))
    return Blend(tuple(out), tuple(open_), sure)


def _joined(said, columns):
    """A word that is broken at the end of a line in one reading and whole in another, at the same place, is one word: the whole one."""
    out, n = [], 0
    while n < len(columns):
        two = columns[n:n + 2]
        found = None
        if len(two) == 2 and not all(key for _, key, _, _ in two):
            a, b = two[0][0], two[1][0]
            for r in range(len(said)):
                i = a[r]
                if i is None or b[r] != i + 1 or not _BREAK.search(said[r][i].text) or said[r][i].line == said[r][i + 1].line:
                    continue
                forms = {_key(said[r][i].text + said[r][i + 1].text)}
                if said[r][i + 1].text[0].islower():        # "Smith-" and "Jones" are never "Smithjones"
                    forms.add(_key(said[r][i].text[:-1] + said[r][i + 1].text))
                for other in range(len(said)):
                    if other != r and (a[other] is None) != (b[other] is None):
                        k = a[other] if a[other] is not None else b[other]
                        if said[other][k].key in forms:
                            found = (other, k, r)
        if found:
            other, k, r = found
            column = tuple(k if x == other else None if x != r else two[0][0][r] for x in range(len(said)))
            left = [x for x in range(len(said)) if x not in (other, r) and (two[0][0][x] is not None or two[1][0][x] is not None)]
            agreed = [x for x in left if [said[x][i].key for i in (two[0][0][x], two[1][0][x]) if i is not None] == [said[other][k].key]]
            out.append((column, said[other][k].key, [other, r, *agreed], False))
            n += 2
        else:
            out.append(columns[n])
            n += 1
    return out


def _moved(said, columns):
    """Whole lines that stand at another place in one reading. The two others agree where it stands: the one says nothing of its own.
    Without a majority a long passage is still shown, with a mark before it."""
    alone = [{} for _ in said]                              # word of a reading that no other has in its column: the column
    for n, (column, key, who, _unsure) in enumerate(columns):
        for r, i in enumerate(column):
            if i is not None and r not in who:
                alone[r][i] = n
    lines = [[] for _ in said]
    for r, own in enumerate(alone):
        by_line = {}
        for i, w in enumerate(said[r]):
            by_line.setdefault(w.line, []).append(i)
        lines[r] = [x for x in by_line.values() if all(i in own for i in x)]
    quiet, passage = set(), {}
    for r, found in enumerate(lines):
        others = [x for x in range(len(said)) if x != r]
        # what the two others have side by side where this one has nothing; each is the place of one line
        agreed = [key if key and not unsure and column[r] is None else None for column, key, who, unsure in columns]
        for line in found:
            keys = [said[r][i].key for i in line]
            if len(said) == 3 and (at := _within(keys, agreed)):
                agreed[at - 1:at - 1 + len(keys)] = [None] * len(keys)
                quiet |= {alone[r][i] for i in line if _only(columns[alone[r][i]][0])}
            elif r == 0 and len(line) >= PASSAGE:
                for other in others:
                    at = _within(keys, [w.key for w in said[other]])
                    spots = range(at - 1, at - 1 + len(keys)) if at else ()
                    if spots and all(i in alone[other] for i in spots):
                        mine = [alone[r][i] for i in line]
                        passage.update({n: mine for n in mine})
                        quiet |= {alone[other][i] for i in spots if _only(columns[alone[other][i]][0])}
                        break
    return quiet - set(passage), passage


def has(lines: list[str], line: str) -> bool:
    """Whether the words of this line stand side by side in this text, wherever its lines end."""
    return bool(_within([w.key for w in words([line])], [w.key for w in words(lines)]))


def _only(column):
    return sum(i is not None for i in column) == 1


def _within(part, whole):
    """Where the part stands in the whole, counted from 1; 0 when it does not."""
    n = len(part)
    return next((i + 1 for i in range(len(whole) - n + 1) if whole[i] == part[0] and whole[i:i + n] == part), 0)
