"""The words of facts: quotes from the person's message, pasted text inside it, and the whole-word
match of a term that a forget removes.

    find_quote(quote, message)        the quote as it stands in the message, or None
    in_pasted(quote, message)         is the quote inside pasted, quoted or forwarded text of the message
    restated_earlier(new, old)        the words of the earlier value that a new value repeats as history, or None
    dropped_parts(new, old)           what the earlier value also says and a new value leaves out
    repeats(text)                     does the text state something that repeats (every two weeks, each Monday)
    term_regex(term)                  the whole-word match, the same as kalmex_private.fact_term_pattern
"""
from __future__ import annotations

import re
import unicodedata
import uuid
from difflib import SequenceMatcher

SUBJECT = re.compile(r'^[a-z0-9][a-z0-9_.:-]{0,119}$')
CATEGORIES = ('price', 'discount', 'payment_terms', 'hours', 'policy', 'service', 'staff', 'schedule',
              'supplier', 'customer', 'stock', 'equipment', 'preference', 'personal', 'other')


def norm(text: str) -> str:
    text = unicodedata.normalize('NFKC', text or '')
    text = re.sub(r'[‘’‚‛׳`\']', "'", text)
    text = re.sub(r'[“”„״"]', '"', text)
    text = re.sub('[\u2010-\u2015\u2212]', '-', text)       # every kind of dash and the minus sign
    return re.sub(r'\s+', ' ', text).strip().lower()


def find_quote(quote: str, message: str) -> str | None:
    """The quote as it stands in the message (its own characters), or None when the message does not hold it. Small
    differences of spacing, quote marks and dashes are allowed; the returned text is the message's own, word for
    word (the database checks it again)."""
    q, m = norm(quote), norm(message)
    if not q or not m:
        return None
    stripped = (quote or '').strip()
    if stripped and stripped in (message or ''):
        return stripped
    if q in m:
        return _span(q, message)
    match = SequenceMatcher(None, m, q, autojunk=False).find_longest_match(0, len(m), 0, len(q))
    if match.size >= max(8, int(len(q) * 0.85)):
        return _span(m[match.a:match.a + match.size], message)
    return None


def _span(normalized: str, message: str) -> str | None:
    """The message's own text for a normalized piece of it, or None."""
    words = [w for w in re.split(r"[\s'\"-]+", normalized) if w]
    pattern = r'[\W_]*'.join(re.escape(w) for w in words)
    found = re.search(pattern, message or '', re.I | re.S) if pattern else None
    return found.group(0) if found else None


# where pasted, quoted or forwarded text starts inside a message
_PASTE_START = re.compile(
    r'^-{2,}\s*(?:forwarded|original) message|^begin forwarded message|^(?:from|sent|to|subject|date):\s'
    r'|^>|^-{3,}\s*$|^(?:here is|here\'s|this is) (?:what|the (?:mail|email|e-mail|message|text|post|ad|page))'
    r'|^(?:he|she|they|the supplier|the customer|[A-Z][a-z]+) (?:wrote|writes|sent|said in (?:his|her|their) message):'
    r'|^הודעה (?:שהועברה|מקורית)|^(?:מאת|נשלח|אל|נושא):\s|^(?:הנה|זה) מה ש\S+ (?:כתב|כתבה|שלח|שלחה)',
    re.I | re.M)


# the person says they paste, copy or forward a text, then a colon: what follows is that text ("Pasting the text
# of our old website, just so you know: ...")
_PASTE_SAID = re.compile(
    r'(?<!\w)(?:past(?:e|ed|ing)|copied|copying|forward(?:ed|ing)|'
    r'מדביק|מדביקה|הדבקתי|מעתיק|מעתיקה|העתקתי|מעביר|מעבירה|העברתי)(?!\w)[^.:\n]{0,160}:', re.I)
# a text inside single quotation marks of 40 characters or more (an apostrophe inside a word does not end it)
_SINGLE_QUOTED = re.compile(r"(?:(?<=[\s:(])|^)['‘‚]((?:[^'‘’\n]|(?<=\w)['’](?=\w)){40,})['’](?=[\s.,;!?)]|$)", re.M)


def pasted_spans(message: str) -> list[tuple[int, int]]:
    """The parts of the message that are pasted, quoted or forwarded text: from a forwarding header, a quoted line
    ("> ..."), a line that introduces someone else's text, or the person's own word that they paste, copy or forward
    a text, to the end of that block (an empty line ends a quoted block of "> " lines); text inside double quotation
    marks of 80 characters or more, or single ones of 40 or more."""
    text = message or ''
    spans = []
    for m in _PASTE_START.finditer(text):
        start = m.start()
        if text[start:start + 1] == '>':
            end = start
            for line in text[start:].splitlines(keepends=True):
                if not line.lstrip().startswith('>'):
                    break
                end += len(line)
        else:
            end = len(text)
        spans.append((start, end))
    for m in _PASTE_SAID.finditer(text):
        spans.append((m.end(), len(text)))
    for m in re.finditer(r'["“„«]([^"”»]{80,})["”»]', text):
        spans.append((m.start(1), m.end(1)))
    for m in _SINGLE_QUOTED.finditer(text):
        spans.append((m.start(1), m.end(1)))
    return spans


def in_pasted(quote: str, message: str) -> bool:
    """Is this quote (as it stands in the message) inside pasted, quoted or forwarded text?"""
    if not quote:
        return False
    at = (message or '').find(quote)
    if at < 0:
        return False
    end = at + len(quote)
    return any(s <= at and end <= e + 1 for s, e in pasted_spans(message))


# ------------------------------------------------------------------ a new value states only what is true now

# words that turn a part of a value into history ("changed from net 30", "previously apprentice", "not an apprentice")
_HISTORY = re.compile(
    r'(?<!\w)(?:changed from|changing from|previously|formerly|used to|instead of|rather than|up from|down from|'
    r'no longer|not|was|were|before|earlier|until now|replaces|replacing|'
    r'במקום|לשעבר|קודם|לפני כן|היה|היתה|הייתה|היו|כבר לא|ולא|לא|שונה מ|עודכן מ)(?!\w)', re.I)
_PART = re.compile(r'[^(),;]+|[(),;]')
_PIECE = re.compile(r'\d+(?:[.,:/-]\d+)*|[^\W\d_]{3,}', re.UNICODE)


def _pieces(text: str) -> set:
    return {p.lower() for p in _PIECE.findall(text or '')}


def restated_earlier(new: str, old: str) -> str | None:
    """The words of the earlier value that the new value repeats as history, or None. A value in force states only
    what is true now ("Net 45", never "Net 45 (changed from net 30)"): the store keeps the earlier value itself, as
    history that no answer is given. A part of the new value (between commas, brackets or semicolons) is history when
    it holds a history word and a word or number of the earlier value that the rest of the new value does not hold.
    A value that is one single part is never refused: a plain negation ("We do not deliver on Mondays") is a value."""
    parts = [p for p in _PART.findall(new or '') if p.strip() and p not in '(),;']
    history = [p for p in parts if _HISTORY.search(p)]
    now = [p for p in parts if not _HISTORY.search(p)]
    if not history or not now:
        return None
    gone = _pieces(old) - _pieces(' '.join(now))
    for part in history:
        words = [w for w in _PIECE.findall(part) if w.lower() in gone and not _HISTORY.fullmatch(w)]
        if words:
            return ' '.join(part.split())[:120]
    return None


_PARTS = re.compile(r'[();\n]|,(?!\d)')


def dropped_parts(new: str, old: str) -> list[str]:
    """What the earlier value also says and the new one leaves out, as written. "Costs 25 USD, takes 3 days" corrected to
    "Costs 30 USD" would lose the three days, because a new value takes the whole place of the old one. Read by shape,
    never by a list of words, so in every language: a value of several parts (between commas, brackets, semicolons) that
    becomes one of fewer parts leaves out each part none of whose words or numbers it holds; and an amount, a duration, a
    time or a date of which the new value holds fewer than the old, when the two share a kind. Whether the person meant
    to end that part is not decided here: the caller asks once."""
    from services.agent.evidence import values

    def kinds(text):
        out = {}
        for v in values.values_in(str(text or '')):
            unit = values.UNITS.get(v.unit) if v.kind == 'quantity' else None
            out.setdefault((v.kind, unit[0] if unit else v.unit if v.kind == 'quantity' else None), []).append(v.text.strip())
        return out

    was, now = ([p.strip() for p in _PARTS.split(str(t or '')) if p.strip()] for t in (old, new))
    if len(now) < len(was):
        kept = _pieces(new)
        gone = [p for p in was if not _pieces(p) & kept]
        # with nothing in common the part that changed is not known: the whole old value is what may be lost
        if gone and (len(gone) > 1 or len(was) > 1):
            return gone
    before, after = kinds(old), kinds(new)
    if not before.keys() & after.keys():
        return []
    return [text for kind, texts in before.items() if len(after.get(kind, ())) < len(texts)
            for text in texts if text not in after.get(kind, ())]


# something that repeats: its date is the day it starts, never the day it ends
_REPEATS = re.compile(
    r'(?<!\w)(?:(?:every|each|weekly|bi-?weekly|fortnightly|monthly|daily|yearly|annually|'
    r'כל (?:יום|שבוע|שבועיים|חודש|חודשיים|שנה)|מדי)(?!\w)|פעם ב|אחת ל)', re.I)


def repeats(text: str) -> bool:
    """Does the text state something that repeats (every two weeks, each Monday, monthly)?"""
    return bool(_REPEATS.search(text or ''))


def subject(value: str, label: str) -> str:
    """A short lowercase dotted key for a thing (basic_tune_up.price), made from what the model gave or the label."""
    text = unicodedata.normalize('NFKD', (value or '').strip().lower())
    text = re.sub(r'[^a-z0-9_.:-]+', '_', text).strip('_.:-')
    if not SUBJECT.match(text or ''):
        text = re.sub(r'[^a-z0-9]+', '_', unicodedata.normalize('NFKD', (label or '').lower())).strip('_')
        text = ('fact.' + text)[:120] if text else 'fact.' + uuid.uuid4().hex[:8]
    return text[:120]


# ------------------------------------------------------------------ the person's own spelling

_TOKEN = re.compile(r'\d+(?:[.,:/-]\d+)*|[^\W\d_]+', re.UNICODE)


def _fold(word: str) -> str:
    return unicodedata.normalize('NFKC', word or '').casefold()


def _distance(a: str, b: str) -> int:
    """Edits between two words (insert, delete, change, swap of two neighbours)."""
    rows = [[0] * (len(b) + 1) for _ in range(len(a) + 1)]
    for i in range(len(a) + 1):
        rows[i][0] = i
    for j in range(len(b) + 1):
        rows[0][j] = j
    for i in range(1, len(a) + 1):
        for j in range(1, len(b) + 1):
            rows[i][j] = min(rows[i - 1][j] + 1, rows[i][j - 1] + 1, rows[i - 1][j - 1] + (a[i - 1] != b[j - 1]))
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                rows[i][j] = min(rows[i][j], rows[i - 2][j - 2] + 1)
    return rows[-1][-1]


def same_word(typed: str, said: str) -> bool:
    """Is `said` the word the person typed, allowing a small typing error? Equal after folding case; or letters only,
    at least four of them, and one edit apart (two from eight letters). A word with a digit is never fuzzy: a number
    the person did not type is a different number."""
    a, b = _fold(typed), _fold(said)
    if a == b:
        return True
    if any(c.isdigit() for c in a + b) or min(len(a), len(b)) < 4:
        return False
    return _distance(a, b) <= (1 if min(len(a), len(b)) < 8 else 2)


def own_spelling(quote: str, message: str) -> str | None:
    """The person's own spelling of a quote: the stretch of `message` whose words are the quote's words one for one
    (case, punctuation and small typing errors folded away), or None. The model may quote the corrected form of a word
    the person mistyped; the fact is kept with the words as they were typed. Never a different number, currency or
    unit: those words must be equal."""
    want = [m.group(0) for m in _TOKEN.finditer(quote or '')]
    if not want:
        return None
    have = [(m.group(0), m.start(), m.end()) for m in _TOKEN.finditer(message or '')]
    for at in range(len(have) - len(want) + 1):
        if all(same_word(have[at + k][0], w) for k, w in enumerate(want)):
            return message[have[at][1]:have[at + len(want) - 1][2]]
    return None
