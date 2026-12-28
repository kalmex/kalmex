"""Switching business by a spoken or typed command: 'switch to the padel club'.

parse(text) finds the business the person names; pick(name, workspaces) matches it against the
businesses they belong to. Matching ignores case, punctuation and filler words ('the', 'my',
'business', 'workspace'), accepts a unique partial name ('padel' for 'Padel Club') and small spelling
slips; two equally good matches are reported as ambiguous instead of guessed.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

_PATTERNS = [
    r'^(?:please\s+)?(?:switch|change|move|go|jump)\s+(?:over\s+)?(?:back\s+)?(?:to|into)\s+(?P<name>.+)$',
    r'^(?:please\s+)?(?:open|use|work\s+(?:in|on))\s+(?P<name>.+?)(?:\s+(?:business|workspace|account))?$',
    r'^(?:please\s+)?(?:switch|change)\s+(?:business|workspace|account)\s+(?:to\s+)?(?P<name>.+)$',
    r'^(?:עבור|תעבור|עברי)\s+ל(?:-|\s)?(?P<name>.+)$',
]
_FILLER = {'the', 'my', 'our', 'a', 'business', 'workspace', 'account', 'company', 'please', 'now', 'one'}


def _norm(text: str) -> str:
    text = re.sub(r"[^\w\s֐-׿]", ' ', (text or '').lower())
    return ' '.join(w for w in text.split() if w not in _FILLER)


def parse(text: str) -> str | None:
    """The business named in a switch command, or None when the text is not a switch command."""
    t = ' '.join((text or '').strip().rstrip('.!?').split())
    if not t or len(t) > 120:
        return None
    for pattern in _PATTERNS:
        m = re.match(pattern, t, re.IGNORECASE)
        if m:
            name = _norm(m.group('name'))
            return name or None
    return None


def pick(name: str, workspaces: list[dict]) -> dict:
    """{'match': ws} or {'ambiguous': [ws, ...]} or {'none': True}."""
    want = _norm(name)
    if not want:
        return {'none': True}
    scored = []
    for ws in workspaces:
        have = _norm(ws.get('name') or '')
        if not have:
            continue
        if have == want:
            score = 1.0
        elif re.search(rf'\b{re.escape(want)}\b', have) or re.search(rf'\b{re.escape(have)}\b', want):
            score = 0.9
        else:
            score = SequenceMatcher(None, want, have).ratio()
        scored.append((score, ws))
    good = sorted((s for s in scored if s[0] >= 0.75), key=lambda s: -s[0])
    if not good:
        return {'none': True}
    best = [ws for score, ws in good if score == good[0][0]]
    if len(best) > 1:
        return {'ambiguous': best}
    return {'match': best[0]}
