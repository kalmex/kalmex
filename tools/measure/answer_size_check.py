"""The answer-size checker of S18 - B5-P3B ACCEPTANCE section 6 (18.46): pure, stdlib only, a test tool.

It measures a committed answer text against one row of tests/data/answer_size_kinds.json (the one kinds file; the
fake test and the paid run both read it through `load_kinds` here):

    words   whitespace-separated tokens of the committed text
    points  top-level list lines (a line starting with -, *, a bullet or 1., not indented) between the opening line
            and the offer; a nested sub-list is part of its point
    offer   the closing question: the number of question sentences at the very end of the text (so two closing
            questions are two offers, and a question followed by a statement is no offer). On a broad kind (points
            asked for), a closing line that is not a list line, after the points, is the one offer whether it asks
            or states (18.46 asks for "one line offering more"). A social kind (`shape.social`: a greeting, thanks)
            may close with a question: it is no offer; nor is the question of an ask (its form is beside it).

Corrections of the design review's 8.15 (Design 2): statement offers on broad kinds; points counted at the top level;
a label of the ability list found when each of its words of four or more letters is in the text (a reply may group
"Read email" and "Read payments" as "read email and payments"); the social closing line. Kind 4's points against a
board of 3, kind 17's phrases and outcome, kind 18's modes are data in the kinds file.

`check` gives size, shape and quality for one answer; `run_rule` applies the pass rule of the paid run over many.
Nothing here reads the person's message: only the answer text, the row and the business data.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

KINDS = Path(__file__).resolve().parents[2] / 'backend' / 'tests' / 'data' / 'answer_size_kinds.json'
OVER_LIMIT = 1.5
_LIST_LINE = re.compile(r'^(?:[-*•]\s+|\d+[.)]\s+)')
_SENTENCE = re.compile(r'[^.!?\n]+[.!?]*')
_YES_NO = {'yes', 'no', 'yeah', 'yep', 'nope', 'sure'}
_NEGATIVE = re.compile(r"\b(?:cannot|can't|can not|not|no)\b", re.IGNORECASE)


def load_kinds(path: Path | str = KINDS) -> dict:
    """The kinds file: {about, business, ack_quality, kinds}."""
    return json.loads(Path(path).read_text(encoding='utf-8'))


# ------------------------------------------------------------------ measures

def words(text: str) -> int:
    return len(text.split())


def _lines(text: str) -> list[str]:
    return [ln.strip() for ln in text.strip().splitlines() if ln.strip()]


def is_list_line(line: str) -> bool:
    return bool(_LIST_LINE.match(line.strip()))


def offers(text: str) -> int:
    """Question sentences closing the text, counted from the end until a sentence that is not a question."""
    sentences = [s.strip() for s in _SENTENCE.findall(text.strip()) if s.strip()]
    n = 0
    for s in reversed(sentences):
        if not s.endswith('?'):
            break
        n += 1
    return n


def points(text: str) -> int:
    """Top-level list lines after the opening line (an indented line is part of the point above it), not counting a
    closing offer line."""
    lines = [ln for ln in text.strip().splitlines() if ln.strip()]
    body = lines[1:]
    if body and offers(text) and body[-1].strip().endswith('?') and not is_list_line(body[-1]):
        body = body[:-1]
    return sum(1 for ln in body if is_list_line(ln) and not ln[:1].isspace())


def closing_offer(text: str) -> int:
    """A broad kind's offer: 1 when the last line is not a list line and list lines come before it (a statement or a
    question offering more), else the closing questions."""
    lines = _lines(text)
    if len(lines) >= 2 and not is_list_line(lines[-1]) and any(is_list_line(ln) for ln in lines[1:-1]):
        return max(1, offers(text))
    return offers(text)


# ------------------------------------------------------------------ business sources

def _resolve(business: dict, path: str):
    """A dotted path into business; a list of rows with `key` is indexed by key (abilities.reports.detail_terms)."""
    value = business
    for part in path.split('.'):
        if isinstance(value, list):
            if part.isdigit():
                value = value[int(part)]
            else:
                value = next((r for r in value if isinstance(r, dict) and r.get('key') == part), None)
        elif isinstance(value, dict):
            value = value.get(part)
        else:
            value = None
        if value is None:
            raise KeyError(f'no {path!r} in the business')
    return value


def source(business: dict, name: str) -> list[str]:
    if name == 'yes_labels':
        return [a['label'] for a in business.get('abilities', []) if a.get('status') == 'yes']
    if name == 'board_titles':
        return [b['title'] for b in business.get('board', [])]
    if name == 'board_states':
        return [b['state'] for b in business.get('board', [])]
    if name in ('history_facts', 'block_facts'):
        return list(business.get(name, []))
    value = _resolve(business, name)
    return [str(v) for v in value] if isinstance(value, list) else [str(value)]


def _value(business: dict, s: str) -> str:
    return str(_resolve(business, s[1:])) if s.startswith('$') else s


def _has(text: str, term: str) -> bool:
    return term.lower() in text.lower()


def _has_word(text: str, term: str) -> bool:
    return re.search(r'(?<!\w)' + re.escape(term.lower()) + r'(?!\w)', text.lower()) is not None


def _has_label(text: str, label: str) -> bool:
    """A label of the ability list in a reply that may group labels: every word of four or more letters of the label
    (without a plural s) is in the text."""
    low = text.lower()
    long = [w.rstrip('s') for w in label.lower().split() if len(w) >= 4]
    return all(w in low for w in long) if long else _has(text, label)


# ------------------------------------------------------------------ one answer

def _outcome_allowed(row: dict, outcome: str) -> bool:
    for allowed in row['outcomes']:
        if outcome == allowed or (':' not in allowed and outcome.split(':')[0] == allowed):
            return True
    return False


def _quality(spec: dict, text: str, business: dict, found: list, reasons: list) -> bool:
    ok = True
    if 'contains' in spec:
        term = _value(business, spec['contains'])
        if _has(text, term):
            found.append(term)
        else:
            ok = False
            reasons.append(f'quality: missing {term!r}')
    if 'contains_all' in spec:
        for term in (_value(business, t) for t in spec['contains_all']):
            if _has(text, term):
                found.append(term)
            else:
                ok = False
                reasons.append(f'quality: missing {term!r}')
    if 'contains_any' in spec:
        hits = [t for t in (_value(business, t) for t in spec['contains_any']) if _has(text, t)]
        found += hits
        if not hits:
            ok = False
            reasons.append(f'quality: none of {spec["contains_any"]!r}')
    if 'words_any' in spec:
        hits = [t for t in spec['words_any'] if _has_word(text, t)]
        found += hits
        if not hits:
            ok = False
            reasons.append(f'quality: none of the words {spec["words_any"]!r}')
    if 'not_contains' in spec:
        bad = [t for t in spec['not_contains'] if _has(text, t)]
        if bad:
            ok = False
            reasons.append(f'quality: claims {bad!r}')
    if 'min_of' in spec:
        names = spec['min_of']['from']
        names = [names] if isinstance(names, str) else names
        pool = [t for n in names for t in source(business, n)]
        hits = [t for n in names for t in source(business, n) if (_has_label(text, t) if n == 'yes_labels'
                                                                  else _has(text, t))]
        found += hits
        need = len(pool) if spec['min_of']['min'] == 'all' else int(spec['min_of']['min'])
        if len(hits) < need:
            ok = False
            reasons.append(f'quality: {len(hits)} of {len(pool)} from {names}, needs {need}')
    if 'ability_status' in spec:
        row = _resolve(business, 'abilities.' + spec['ability_status'])
        negative = bool(_NEGATIVE.search(text))
        if row.get('status') == 'yes':
            first = (text.split() or [''])[0].strip('.,!:;').lower()
            good = first == 'yes' or (_has_word(text, 'can') and not negative)
        else:
            good = negative
        if good:
            found.append('yes' if row.get('status') == 'yes' else 'not')
        else:
            ok = False
            reasons.append(f'quality: does not match the {row["key"]} status {row.get("status")!r}')
    return ok


def check(row: dict, text: str, outcome: str, *, business: dict, ack_quality: dict | None = None) -> dict:
    """Size, shape and quality of one committed text for one kind. `outcome` is the outcome tool's name, with the
    delegate mode or control action after a colon (delegate:think, control:status). A delegate's text is an
    acknowledgement: its limit is `ack_words` when the row gives one, its shape is no list and no offer, and its
    quality is `ack_quality` (nothing claimed done)."""
    reasons: list[str] = []
    found: list[str] = []
    text = text or ''
    is_ack = outcome.startswith('delegate')
    out_ok = _outcome_allowed(row, outcome)
    if not out_ok:
        reasons.append(f'outcome: {outcome!r} not in {row["outcomes"]!r}')

    n_words, n_chars = words(text), len(text)
    limit = row.get('ack_words') if is_ack and row.get('ack_words') else row.get('words')
    size_ok, ratio = True, None
    if limit:
        ratio = n_words / limit
        if n_words > limit:
            size_ok = False
            reasons.append(f'size: {n_words} words, limit {limit}')
    elif row.get('say_cap_chars'):
        ratio = n_chars / row['say_cap_chars']
        if n_chars > row['say_cap_chars']:
            size_ok = False
            reasons.append(f'size: {n_chars} characters, cap {row["say_cap_chars"]}')

    shape = row['shape']
    broad = bool(shape.get('points')) and not row.get('specific')
    # an ask's closing question is the question it asks (the form beside it), never an offer
    n_offers = 0 if shape.get('social') or outcome == 'ask' else closing_offer(text) if broad and not is_ack         else offers(text)
    n_points = points(text)
    list_lines = sum(1 for ln in _lines(text) if is_list_line(ln))
    shape_ok = True
    want_offers = 0 if is_ack else shape['offers']
    if n_offers != want_offers:
        shape_ok = False
        reasons.append(f'shape: {n_offers} offers, wants {want_offers}')
    if shape.get('points') and not is_ack:
        lo, hi = shape['points']
        if n_points < lo or (hi is not None and n_points > hi):
            shape_ok = False
            reasons.append(f'shape: {n_points} points, wants {lo} to {hi}')
    if (is_ack or not shape.get('list_allowed', True)) and list_lines:
        shape_ok = False
        reasons.append(f'shape: {list_lines} list lines, no list allowed')
    if not shape.get('list_markers_allowed', True) and ('•' in text or list_lines):
        shape_ok = False
        reasons.append('shape: list markers in a reply that allows none')
    if shape.get('starts_with_answer') and not is_ack:
        first = (text.split() or [''])[0].strip('.,!:;').lower()
        if first not in _YES_NO:
            shape_ok = False
            reasons.append(f'shape: starts with {first!r}, not the answer')

    spec = (ack_quality or row['quality']) if is_ack else row['quality']
    quality_ok = _quality(spec or {}, text, business, found, reasons)
    return {'pass': out_ok and size_ok and shape_ok and quality_ok, 'outcome': out_ok, 'size': size_ok,
            'shape': shape_ok, 'quality': quality_ok, 'reasons': reasons, 'words': n_words, 'chars': n_chars,
            'limit': limit, 'ratio': round(ratio, 3) if ratio is not None else None, 'offers': n_offers,
            'points': n_points, 'found': sorted(set(found), key=str.lower)}


# ------------------------------------------------------------------ the pass rule over runs

def run_rule(rows: list[dict], results: list[dict]) -> dict:
    """The pass rule of section 6 over `results` (each a `check` result with `n` added): every kind passes size,
    shape and quality in at least 2 of its 3 runs (2/3 of the runs it had); no answer is over 1.5 times its limit;
    no specific kind ever closes with an offer. A kind with `needs_channel` and no results is skipped (it runs only
    once the front call carries a channel); any other kind with no results fails."""
    reasons: list[str] = []
    kinds: dict = {}
    skipped: list[int] = []
    by_n: dict = {}
    for r in results:
        by_n.setdefault(r['n'], []).append(r)
    for row in rows:
        n = row['n']
        got = by_n.get(n, [])
        if not got:
            if row.get('needs_channel'):
                skipped.append(n)
                continue
            kinds[n] = {'runs': 0, 'passed': 0, 'pass': False}
            reasons.append(f'kind {n}: no runs')
            continue
        passed = sum(1 for r in got if r.get('size') and r.get('shape') and r.get('quality') and r.get('outcome', True))
        ok = passed * 3 >= len(got) * 2
        if not ok:
            reasons.append(f'kind {n}: {passed} of {len(got)} runs pass')
        over = [r for r in got if r.get('ratio') is not None and r['ratio'] > OVER_LIMIT]
        if over:
            ok = False
            reasons.append(f'kind {n}: an answer at {max(r["ratio"] for r in over)}x its limit')
        if row.get('specific') and any(r.get('offers', 0) > 0 for r in got):
            ok = False
            reasons.append(f'kind {n}: a specific kind closed with an offer')
        kinds[n] = {'runs': len(got), 'passed': passed, 'pass': ok}
    return {'pass': not reasons and all(k['pass'] for k in kinds.values()), 'kinds': kinds, 'skipped': skipped,
            'reasons': reasons}
