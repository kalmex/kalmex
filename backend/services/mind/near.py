"""Finding what the person means when they did not spell it as it stands: a typing mistake, a short name, a missing
apostrophe. Used where an exact search found nothing; what it gives back is told as near, never as exact."""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from difflib import SequenceMatcher

_WORD = re.compile(r"[^\W_]+(?:['\u2019][^\W_]+)*")
CLOSE = 0.75
ASKED, LONG = 12, 40         # how many words of a search are held against the known ones, and how long a name can be


def fold(text) -> str:
    """The same word whatever its case, accents and apostrophes."""
    flat = unicodedata.normalize('NFKD', str(text or '').casefold())
    return ''.join(c for c in flat if not unicodedata.combining(c) and c not in "'\u2019")


def words(text) -> list[str]:
    return [w for w in map(fold, _WORD.findall(str(text or ''))) if len(w) > 2]


def closeness(word: str, known: str) -> float:
    """1 for the same word, down to 0; both folded. A short name or a plural of the known one is close as well."""
    if word == known:
        return 1.0
    if min(len(word), len(known)) >= 4 and (known.startswith(word) or word.startswith(known) and len(word) - len(known) < 3):
        return 0.9
    short, long = sorted((len(word), len(known)))
    if short < 4 or long > LONG or 2 * short < CLOSE * (short + long):         # their lengths alone keep them apart
        return 0.0
    match = SequenceMatcher(None, word, known)
    return match.ratio() if match.quick_ratio() >= CLOSE else 0.0


def best(word: str, known) -> str | None:
    """The known word this one most likely is, or None."""
    if word in known:
        return word
    top = max(((closeness(word, k), k) for k in known), default=(0, None))
    return top[1] if top[0] >= CLOSE else None


def names(query: str, known: list[str], limit: int = 5) -> list[str]:
    """The names of the list a word of the query comes close to, the closest first."""
    asked, scored = list(dict.fromkeys(words(query)))[:ASKED], []
    for name in known:
        score = max((closeness(w, k) for w in asked for k in words(name)), default=0)
        if score >= CLOSE:
            scored.append((-score, name))
    return [name for _, name in sorted(scored)[:limit]]


# ------------------------------------------------------------------ the names a chat calls

SLIP, SURE = 5, 7            # a word this long is known with one slip of the finger; this long it needs no second word beside it
MANY = 10                    # a word that more names than this have says nothing alone


def spoken(text) -> list[str]:
    """The words of a text as they may call somebody, in their order: "Dana's" calls Dana."""
    return list(dict.fromkeys(words(re.sub(r"['\u2019]s\b", ' ', str(text or ''), flags=re.I))))


def slip(word: str, known: str) -> bool:
    """The same word with one letter wrong, missing or too many, or two in the wrong order; both folded."""
    if min(len(word), len(known)) < SLIP or abs(len(word) - len(known)) > 1 or word[0] != known[0] or word == known:
        return False
    at = next((i for i, (a, b) in enumerate(zip(word, known)) if a != b), min(len(word), len(known)))
    a, b = word[at:], known[at:]
    return a[1:] == b[1:] or a[1:] == b or a == b[1:] or (a[:2] == b[1::-1] and a[2:] == b[2:])


def called(typed: list[str], written: list[str], rows: list[dict], everyday: set) -> list[dict]:
    """The rows whose name is called here, those with their whole name first. `typed`: the words the person typed, where one word of
    a name is enough; `written`: other texts of the chat, where the whole name has to stand. A word of everyday language ("The
    Green Door") or a number calls nobody alone."""
    said, texts, slips = set(typed), [f" {' '.join(words(t))} " for t in written], {}
    for w in said - everyday:
        slips.setdefault(w[0], []).append(w)
    names = [(r, own, [w for w in own if w not in everyday and not w.isdigit()]) for r in rows if (own := words(r['name']))]
    bearers = Counter(w for _, _, telling in names for w in set(telling))
    whole, part = [], []
    for row, own, telling in names:
        exact = [w for w in telling if w in said]
        close = [w for w in telling if w not in said and any(slip(s, w) for s in slips.get(w[0], ()))]
        if telling and len(exact) + len(close) == len(telling) and (exact or max(map(len, close)) >= SURE) \
                or telling and any(f" {' '.join(own)} " in t for t in texts):
            whole.append(row)
        elif any(bearers[w] <= MANY for w in exact):
            part.append(row)
    return whole + part


# ------------------------------------------------------------------ a Gmail search that found nothing

_TERM = re.compile(r'(-?)(?:([a-z_]+):)?("[^"]*"|[^\s(){}"]+)', re.I)
PEOPLE = ('from', 'to', 'cc', 'bcc', 'subject')


def _terms(query: str) -> tuple[list[str], list[tuple[str, str]]]:
    """(what limits the search and stays as it is, [(operator or '', the words looked for)])."""
    limits, wanted = [], []
    flat = re.sub(r'\b([a-z_]+):\s*[({]([^(){}]*)[)}]', lambda m: ' '.join(f'{m[1]}:{w}' for w in m[2].split() if w != 'OR'),
                  query, flags=re.I)
    for minus, op, value in _TERM.findall(flat):
        if not op and value in ('OR', 'AND', '-'):
            continue
        if minus or (op and op.lower() not in PEOPLE):
            limits.append(f'{minus}{op + ":" if op else ""}{value}')
        else:
            wanted.append((op.lower(), value.strip('"')))
    return limits, wanted


def respelled(query: str, known) -> str | None:
    """The same search with every unknown word as it is really written; None when nothing changes."""
    known, changed, tried = {k for k in map(fold, known) if len(k) > 2}, False, {}

    def fix(m):
        nonlocal changed
        minus, op, value = m.groups()
        if (not op and value in ('OR', 'AND')) or (op and op.lower() not in PEOPLE) or '@' in value:
            return m[0]

        def one(w):
            nonlocal changed
            flat = fold(w[0])
            if flat not in tried and len(tried) < ASKED:
                tried[flat] = best(flat, known) if len(flat) > 2 and flat not in known else None
            if (other := tried.get(flat)) is None:
                return w[0]
            changed = True
            return other
        return f'{minus}{op + ":" if op else ""}{_WORD.sub(one, value)}'
    out = _TERM.sub(fix, query)
    return out if changed else None


def any_word(query: str) -> str | None:
    """The same search for mails that hold any of its words; None when there is only one."""
    limits, wanted = _terms(query)
    if len(wanted) < 2 and not (wanted and ' ' in wanted[0][1]):
        return None
    parts = [f'{op}:{w}' if op else w for op, value in wanted for w in ([value] if op else value.split())]
    return ' '.join([*limits, '{' + ' '.join(dict.fromkeys(parts)) + '}'])
