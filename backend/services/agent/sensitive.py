"""Sensitive numbers in the agent's chat replies are masked: bank accounts, IBANs, payment cards and
identity numbers show only their last four digits ("••••6655"), in the streamed text and in the saved reply alike,
on every run. Only values the person supplied are exempt. A deliberate reveal is private and short-lived.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

KEEP = 4
MASK = '•' * 4
# no nested choice of group length: one character at a time, each with at most one separator before it
IBAN = re.compile(r'\b[A-Za-z]{2}\d{2}(?:(?:[ \-]?[A-Z0-9]){11,30}|[A-Za-z0-9]{11,30})\b')
BANK_GROUPS = re.compile(r'(?<![\d\-+])\d{2,3}[\- /]\d{3}[\- /]\d{5,12}(?![\d\-])')   # bank-branch-account
SSN = re.compile(r'(?<![\d\-])\d{3}-\d{2}-\d{4}(?![\d\-])')
# a date or date-time is never an account number: 2026-12-09, 2026-12-09 04:40, 09/12/2026, 9.12.2026 (optional :SS)
DATE_SHAPE = re.compile(
    r'(?<![\d\-/.])(?:(?:19|20)\d{2}-\d{2}(?!-)|\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|\d{4}(?=,?[ ]+\d{1,2}:\d{2})|\d{1,2}[-/.]\d{1,2}[-/.]\d{4})(?:[ T]\d{1,2}:\d{2}(?::\d{2})?)?(?!\d)')
ISRAEL_ID = re.compile(r'(?<!\d)(?:\d{9}|\d{3}[ -]\d{3}[ -]\d{3}|\d{8}-\d)(?!\d)')
# Direct labels only. No inference from an earlier word in the sentence.
_LABELS = json.loads(Path(__file__).with_name('sensitive_labels.json').read_text(encoding='utf8'))
LABELLED = re.compile(r'(?<!\w)(?:' + '|'.join(_LABELS.values()) + r')[ \t]*[:#=-]?[ \t]*(\d{6,})(?!\d|[.,]\d)', re.I)
RANGE = re.compile(r'(?<!\d)\d+\s*-\s*\d+(?!\d)')
AMOUNT = re.compile(r'(?<!\d)(?:\d{1,3}(?:[,.]\d{3})+(?:[.,]\d+)?|\d+[.,]\d+)(?!\d)')


def _currency():
    from services.locale_defaults import money_tokens
    signs, names = money_tokens()
    tokens = set(signs + names)
    return re.compile('|'.join(re.escape(x) for x in sorted(tokens, key=len, reverse=True) if x), re.I)


CURRENCY = _currency()


def _amount_near(text, start, end):
    before = text[max(0, start - 32):start].rstrip()
    after = text[end:end + 32].lstrip()
    return any(m.end() == len(before) and (not m[0][0].isalpha() or not before[:m.start()][-1:].isalpha())
               for m in CURRENCY.finditer(before)) or bool(
        (m := CURRENCY.match(after)) and (not m[0][-1].isalpha() or not after[m.end():m.end()+1].isalpha()))


def _digits(s: str) -> str:
    return re.sub(r'\D', '', s)


def _luhn(d: str) -> bool:
    total, alt = 0, False
    for ch in reversed(d):
        n = int(ch)
        if alt:
            n *= 2
            if n > 9:
                n -= 9
        total += n
        alt = not alt
    return total % 10 == 0


def _masked(token: str) -> str:
    d = _digits(token) or token
    return MASK + d[-KEEP:]          # bullets, not asterisks (an asterisk starts markdown italics)


MAX_TEXT = 200_000              # a reply is far smaller; beyond it nothing is scanned or shown
MAX_SEPARATOR = 4               # at most this many non-alphanumeric characters between two digit groups of one run
CARD_GROUPS = ((4, 6, 5), (4, 6, 4), (8, 8))


def digit_runs(text: str, start: int = 0):
    """Digits joined by short separators, in one pass: each run is a list of (start, end) digit groups."""
    run: list[tuple[int, int]] = []
    i, n = start, len(text)
    while i < n:
        if not text[i].isdecimal():
            i += 1
            continue
        j = i + 1
        while j < n and text[j].isdecimal():
            j += 1
        if run and not (i - run[-1][1] <= MAX_SEPARATOR and not any(c.isalnum() for c in text[run[-1][1]:i])):
            yield run
            run = []
        run.append((i, j))
        i = j
    if run:
        yield run


def _card_shaped(sizes: list[int]) -> bool:
    if all(x == 1 for x in sizes):
        return True
    if tuple(sizes) in CARD_GROUPS:
        return True
    return len(sizes) >= 3 and all(x == 4 for x in sizes[:-1]) and 1 <= sizes[-1] <= 4


def _plainly_grouped(text: str, part: list[tuple[int, int]]) -> bool:
    """Any grouping counts when every separator is one space or one hyphen and the number starts as cards do (2-6);
    dates and local phone numbers keep their own shapes and do not join up."""
    if not '2' <= text[part[0][0]] <= '6':
        return False
    if any(text[x[1]:y[0]] not in (' ', '-') for x, y in zip(part, part[1:])):
        return False
    sizes = [b - a for a, b in part]
    pairs = list(zip(sizes, sizes[1:]))
    triples = list(zip(sizes, sizes[1:], sizes[2:]))
    # a date (2026-11-09, 09-11-2026) or a phone number (054-1234567, 54 123 4567, 054 123 4567) inside the window.
    # Accepted false positive: spaced figures that happen to pass Luhn and start 2-6 are masked.
    local = any(sizes[i:i + 3] == [3, 3, 4] and text[part[i][0]] == '0' for i in range(len(part)))
    return not ({(4, 2, 2), (2, 2, 4), (2, 3, 4)} & set(triples) or {(3, 7), (2, 7)} & set(pairs) or local)


def _windows(text: str, run: list[tuple[int, int]]):
    """(start, end) of every Luhn-valid window of 13 to 19 digits in a run. Across groups a window must be card-shaped
    (so an amount, a date or a phone number never joins up); a contiguous card must pass as a whole."""
    sizes = [b - a for a, b in run]
    if len(run) >= 13 and all(size == 1 for size in sizes):
        # Each digit may belong to seven lengths at nineteen starts. Prefix sums for the
        # two Luhn parities avoid repeatedly joining and rescanning the same digits.
        sums = ([0], [0])
        for i, (a, _) in enumerate(run):
            digit = int(text[a])
            plain, doubled = sums[i % 2], sums[1 - i % 2]
            plain.append(plain[-1] + digit)
            doubled.append(doubled[-1] + (digit * 2 if digit < 5 else digit * 2 - 9))
        for i in range(len(run)):
            for j in range(i + 12, min(i + 19, len(run))):
                prefix = sums[j % 2]
                if (prefix[j + 1] - prefix[i]) % 10 == 0:
                    yield run[i][0], run[j][1]
        return
    for i in range(len(run)):
        total = 0
        for j in range(i, min(i + 19, len(run))):
            total += sizes[j]
            if total > 19:
                break
            if j > i and total >= 13 and (_card_shaped(sizes[i:j + 1]) or _plainly_grouped(text, run[i:j + 1])):
                digits = ''.join(text[a:b] for a, b in run[i:j + 1])
                if _luhn(digits):
                    yield run[i][0], run[j][1]
    for (a, b), size in zip(run, sizes):
        if 13 <= size <= 19 and _luhn(text[a:b]):
            yield a, b
        elif 17 <= size <= 19 and _luhn(text[b-16:b]):
            # A short numeric prefix can be stuck to a full 16-digit card.
            yield a, b


def find_cards(text: str, start: int = 0) -> list[tuple[int, int]]:
    """Every card number in the text, as (start, end). One hand-written linear scan, used by mask() and the stream alike.
    Grouped windows are scanned independently so preceding figures cannot swallow a card;
    overlapping windows are resolved so that no card-shaped digits stay visible next to a mask. Accepted false positive: any
    Luhn-valid long number or card-shaped reference (1234.5678.9012.3452) is masked; hiding one costs less than
    showing a card."""
    out: list[tuple[int, int]] = []
    for run in digit_runs(text, start):
        windows = sorted(set(_windows(text, run)))
        starts = {a for a, _ in windows}
        first = len(out)
        for a, b in windows:
            if len(out) > first and a < out[-1][1]:
                # overlaps the card before it: joined only when no card of its own starts where that one ends, so a
                # list of cards stays a list and no card-shaped digits are left beside a mask
                if b > out[-1][1] and out[-1][1] not in starts:
                    out[-1] = (out[-1][0], b)
            else:
                out.append((a, b))
    return out


def _canonical(token):
    return ''.join(ch for ch in token.upper() if ch.isalnum())


def _candidates(text, start=0):
    # Priority shapes cannot be excused by a currency sign, phone prefix or punctuation.
    yield from find_cards(text, start)
    for pattern in (IBAN, BANK_GROUPS, SSN):
        for m in pattern.finditer(text, start):
            if pattern is not IBAN or len(_digits(m[0])) >= 8:
                yield m.span()
    for match in LABELLED.finditer(text):
        if match.start(1) >= start:
            yield match.span(1)
    skip = bytearray(len(text))
    for pattern in (DATE_SHAPE, AMOUNT):
        for m in pattern.finditer(text, start):
            skip[m.start():m.end()] = b'\1' * len(m[0])
    # A currency next to either end applies to the entire interval.
    for m in RANGE.finditer(text, start):
        if _amount_near(text, *m.span()):
            skip[m.start():m.end()] = b'\1' * len(m[0])
    # The nine-digit Israeli ID uses the same alternating check as Luhn.
    for m in ISRAEL_ID.finditer(text, start):
        a, b = m.span()
        if not any(skip[a:b]) and _luhn(_digits(m[0])) and not _amount_near(text, a, b):
            yield a, b


def _spans(text: str, message: str = '', start: int = 0) -> list[tuple[int, int, str]]:
    written = {_canonical(message[a:b]) for a, b in _candidates(message)} if message else set()
    merged = []
    for a, b in sorted(_candidates(text, start)):
        if merged and a < merged[-1][1]:
            merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
        else:
            merged.append((a, b))
    return [(a, b, text[a:b]) for a, b in merged if _canonical(text[a:b]) not in written]


def _assemble(text: str, spans, start: int = 0, begun: bool = False) -> str:
    """The text from `start` on with its spans (all at or after `start`) masked. `begun`: the first one started before
    `start`."""
    out, last = [], start
    for a, b, token in spans:
        lead = len(token) - len(token.lstrip())
        out.append(text[last:a + lead])
        # a number whose first digits are already on the screen shows none of the rest
        out.append(MASK if a == start and begun else _masked(token))
        last = b
    out.append(text[last:])
    return ''.join(out)


def mask(text: str, message: str = '') -> str:
    """The reply with every sensitive number masked, except numbers they wrote."""
    if not text:
        return text
    text = text[:MAX_TEXT]
    return _assemble(text, _spans(text, message))


def mask_after(before: str, text: str, message: str = '') -> str:
    """`text` masked as `mask` does, read with the words before it (the label, or the first digits, of its number)."""
    if not text:
        return text
    whole, at = (before + text)[:MAX_TEXT], len(before)
    found = [(a, b) for a, b, _ in _spans(whole, message) if b > at]
    spans = [(max(a, at), b, whole[max(a, at):b]) for a, b in found]
    return _assemble(whole, spans, at, begun=any(a < at for a, _ in found))
