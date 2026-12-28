"""The person's answer rules: a standing wish about how Kalmex answers them, read as a typed rule and measured by code

Why it failed: "From now on keep replies short, up to two sentences" was kept only if the model chose to, reached the
answer only as words, and nothing counted the answer: "tell me a story" got three sentences (owner test 25 Nov,
remark 25). The general feature: the wish is the person's chat style in the fact store (one home); code reads it as a
typed rule from the person's own quoted words, on every chat turn and every work run, and measures every answer
against it: within the rule it is shown, broken it gets the one retry, still broken it is cut at the last whole unit
within the limit. Never shown broken.

    rules = answer_rules.of(viewer, rows, today)        # the viewer's own chat styles in force -> (Rule, ...)
    answer_rules.cut(text, rules)                       # the text up to the last whole unit within every limit

A rule's kind is one of the data's closed list (max_sentences, max_words, max_lines, no_lists, no_tables, other);
`other` is followed by the model and never measured. What the person asks for in the message itself (a length, a number
of items, a list, a table) wins over the standing rule for that one answer (check 1 H1, owner question Q-C): the answer
stands with the "as you asked" line when it is longer than the rule. The model signals this with [[more:yes]].
Units are the truth ladder's own (brain/truth/sentences.units), so a
"sentence" is what the release shows: a list item is a unit, a table line is a table. Every word that depends on the
language is data (data/answer_rules_<lang>.json); the code reads shapes only.
"""
from __future__ import annotations

import functools
import json
import re
from dataclasses import dataclass
from pathlib import Path

from services.agent.evidence import sentences

DATA = Path(__file__).resolve().parent / 'data'
LENGTH_UNITS = ('max_sentences', 'max_words', 'max_lines')
RULE_KINDS = ('length', 'no_lists', 'no_tables', 'other')
MEASURED = (*LENGTH_UNITS, 'no_lists', 'no_tables')


def identity(kind: str) -> str:
    return 'length' if kind in LENGTH_UNITS else kind


_TOKEN = re.compile(r"[^\W_]+(?:'[^\W_]+)?")
_TABLE = re.compile(r'^\s*\|.*\|')


@dataclass(frozen=True)
class Rule:
    """One answer rule of the person: `kind` (the data's closed list), `limit` (a count for max_sentences,
    max_words and max_lines, else None), `quote` (the person's own words it was read from), `fact_id` (their chat
    style's id)."""
    kind: str
    limit: int | None
    quote: str
    fact_id: str = ''

    @property
    def measured(self) -> bool:
        return self.kind in MEASURED

    def as_context(self) -> dict:
        out = {'kind': self.kind, 'saved': True}
        if self.limit is not None:
            out['limit'] = self.limit
        out['your_words'] = self.quote
        return out


@functools.lru_cache(maxsize=8)
def _data(lang: str) -> dict:
    path = DATA / f'answer_rules_{lang}.json'
    if not path.exists():
        path = DATA / 'answer_rules_en.json'
    return json.loads(path.read_text(encoding='utf-8'))


def _tokens(text: str) -> list[str]:
    return _TOKEN.findall(str(text or '').lower().replace('’', "'"))


def _phrases(items) -> list[tuple[str, ...]]:
    return sorted({tuple(_tokens(i)) for i in items if _tokens(i)}, key=len, reverse=True)


@functools.lru_cache(maxsize=8)
def _lexicon(lang: str) -> dict:
    d = _data(lang)
    units = {}
    for kind, names in (d.get('units') or {}).items():
        for name in names:
            units[name.lower()] = kind
    return {
        'units': units,
        'numbers': {tuple(_tokens(k)): int(v) for k, v in (d.get('number_words') or {}).items()},
        'short': _phrases(d.get('short_words') or ()),
        'closes': frozenset(t for p in _phrases(d.get('closes_clause') or ()) for t in p),
        'per_unit': frozenset(t for p in _phrases(d.get('per_unit') or ()) for t in p),
        'strict': _phrases(d.get('strict') or ()),
        'negations': _phrases(d.get('negations') or ()),
        'lists': _phrases(d.get('list_words') or ()),
        'tables': _phrases(d.get('table_words') or ()),
        'answer': frozenset(t for p in _phrases(d.get('answer_words') or ()) for t in p),
        'line_words': int(d.get('line_words') or 20),
        'after_unit': frozenset(t for p in _phrases(d.get('after_unit') or ()) for t in p),
        'number_window': int(d.get('number_window') or 3),
        'negation_window': int(d.get('negation_window') or 3),
        'bare_words': int(d.get('bare_words') or 4),
        'short_default': int(d.get('short_default') or 3),
    }


def _at(tokens: list[str], i: int, phrases) -> tuple[str, ...] | None:
    """The longest phrase of `phrases` that starts at token i."""
    for p in phrases:
        if tuple(tokens[i:i + len(p)]) == p:
            return p
    return None


def _numbers(tokens: list[str], lex: dict) -> list[tuple[int, int, int]]:
    """Every number of the words: (first token, last token, value), digits and number words."""
    out, i = [], 0
    words = sorted(lex['numbers'], key=len, reverse=True)
    while i < len(tokens):
        t = tokens[i]
        if t.isdigit():
            out.append((i, i, int(t)))
            i += 1
            continue
        hit = next((p for p in words if tuple(tokens[i:i + len(p)]) == p), None)
        if hit is not None:
            out.append((i, i + len(hit) - 1, lex['numbers'][hit]))
            i += len(hit)
            continue
        i += 1
    return out


def read(quote: str, lang: str = 'en', fact_id: str = '') -> tuple[Rule, ...]:
    """The rules one quote of the person names (none when it is empty). A quote that names no measurable shape is one
    `other` rule: followed by the model, never measured."""
    tokens = _tokens(quote)
    if not tokens:
        return ()
    lex = _lexicon(lang)
    quote = str(quote).strip()
    found: dict[str, int | None] = {}

    def keep(kind: str, limit: int | None) -> None:
        if kind not in found or (limit is not None and (found[kind] is None or limit < found[kind])):
            found[kind] = limit

    per_unit = False
    numbers = _numbers(tokens, lex)
    for u, t in enumerate(tokens):
        kind = lex['units'].get(t)
        if kind is None:
            continue
        if u > 0 and tokens[u - 1] in lex['per_unit']:
            per_unit = True
            continue
        # A saved style is already scoped to answers. In a raw request, a unit followed by a
        # subject ("write two sentences about bread") can describe a task instead of a limit.
        if (not fact_id and len(tokens) > lex['bare_words'] and u + 1 < len(tokens)
                and tokens[u + 1] not in lex['closes'] and tokens[u + 1] not in lex['after_unit']
                and not any(word in lex['answer'] for word in tokens)):
            continue
        near = [n for n in numbers if 0 < u - n[1] <= lex['number_window']
                and not any(lex['units'].get(x) for x in tokens[n[1] + 1:u])]
        near += [n for n in numbers if n[0] == u + 2 and u + 1 < len(tokens) and tokens[u + 1] in lex['after_unit']]
        if not near:
            continue
        first = min(n[0] for n in near)
        value = max(n[2] for n in near)
        before = tokens[max(0, first - 2):first]
        if any(_at(before, j, lex['strict']) for j in range(len(before))):
            value -= 1
        if value >= 1:
            keep(kind, value)
    for i in range(len(tokens)):
        p = _at(tokens, i, lex['short'])
        if p is None:
            continue
        nxt = tokens[i + len(p)] if i + len(p) < len(tokens) else None
        if nxt is None or nxt in lex['answer'] or nxt in lex['closes']:
            keep('max_sentences', lex['short_default'])
    for i in range(len(tokens)):
        if not _at(tokens, i, lex['negations']):
            continue
        ahead = tokens[i + 1:i + 1 + lex['negation_window'] + 1]
        for j in range(len(ahead)):
            if _at(ahead, j, lex['lists']):
                keep('no_lists', None)
            if _at(ahead, j, lex['tables']):
                keep('no_tables', None)
    if per_unit and 'max_sentences' in found and not any(
            lex['units'].get(t) == 'max_sentences' and i > 0 and tokens[i - 1] not in lex['per_unit']
            for i, t in enumerate(tokens)):
        found.pop('max_sentences')            # "keep each sentence short": a shape per sentence, followed by the model
    if not found:
        return (Rule('other', None, quote, fact_id),)
    return tuple(Rule(kind, limit, quote, fact_id) for kind, limit in found.items())


def of(viewer, rows, today, lang: str = 'en') -> tuple[Rule, ...]:
    """The answer rules of this person's turn: their own chat styles in force (stated_facts.store.same_style, the one
    reader that already gives them to the turn), each read from its source_quote: the person's own words, which the
    quote check proved are in their message; never the model's label or value. Several rules all apply; of a measured
    kind the smallest limit wins."""
    from services.stated_facts import store
    out: list[Rule] = []
    for r in store.same_style(viewer, list(rows or ()), 'chat', today):
        rules = read(str(r.get('source_quote') or ''), lang, str(r.get('id') or ''))
        # A single quote can state multiple wishes. Replacing one must retire its effect.
        if r.get('rule_kind') and r['rule_kind'] != 'other':
            rules = [rule for rule in rules if identity(rule.kind) == r['rule_kind'] or not rule.measured]
        out.extend(rules)
    best: dict[str, Rule] = {}
    others: list[Rule] = []
    for rule in out:
        if not rule.measured:
            others.append(rule)
        elif rule.kind not in best or (rule.limit is not None and best[rule.kind].limit is not None
                                       and rule.limit < best[rule.kind].limit):
            best[rule.kind] = rule
    return (*[best[k] for k in MEASURED if k in best], *others)


def measured(rules) -> tuple[Rule, ...]:
    return tuple(r for r in (rules or ()) if isinstance(r, Rule) and r.measured)


def plain(rules, lang: str = 'en') -> str:
    """The rules in plain words (the retry note's {rule})."""
    words = _data(lang).get('plain') or {}
    parts = []
    for r in measured(rules):
        if r.kind == 'max_sentences' and r.limit == 1 and words.get('max_sentences_one'):
            parts.append(words['max_sentences_one'])
        else:
            parts.append(str(words.get(r.kind, r.kind)).format(n=r.limit))
    return str(words.get('joiner', '; ')).join(parts)


def _units(text: str, lang: str) -> list[str]:
    return [text[a:b] for a, b in sentences.units(text, lang)]


def _is_table(unit: str) -> bool:
    return bool(_TABLE.match(unit.strip('\n')))


def _limits(rules) -> dict:
    out: dict = {}
    for r in measured(rules):
        if r.limit is None:
            out[r.kind] = True
        elif r.kind not in out or r.limit < out[r.kind]:
            out[r.kind] = r.limit
    return out


def _words(text: str) -> int:
    return len(str(text).split())


def _lines(text: str, lang: str) -> int:
    """The lines `text` takes: each text line one line per line_words words (the screen wraps a longer one)."""
    per = _lexicon(lang)['line_words']
    return sum(-(-_words(line) // per) for line in str(text).splitlines() if line.strip())


def cut(text: str, rules, lang: str = 'en') -> str:
    """`text` up to the last whole unit within every limit, never empty: list items and table lines left out under
    no_lists and no_tables. When even the first unit passes a word limit, or every unit is a list item or a table
    line, the first unit (or the whole text) stands. A unit is never split, so a figure reference inside it is never split either."""
    text = str(text or '')
    limits = _limits(rules)
    if not limits or not text.strip():
        return text
    units = _units(text, lang)
    kept, count, words = [], 0, 0
    for u in units:
        if not u.strip():
            kept.append(u)
            continue
        if limits.get('no_lists') and sentences.is_item(u):
            continue
        if limits.get('no_tables') and _is_table(u):
            continue
        if 'max_sentences' in limits and count + 1 > limits['max_sentences']:
            break
        if 'max_words' in limits and words + _words(u) > limits['max_words']:
            break
        if 'max_lines' in limits and _lines(''.join(kept) + u, lang) > limits['max_lines']:
            break
        kept.append(u)
        count += 1
        words += _words(u)
    out = ''.join(kept).strip()
    if out:
        return out
    first = next((u for u in units if u.strip() and not (limits.get('no_lists') and sentences.is_item(u))
                  and not (limits.get('no_tables') and _is_table(u))), None)
    if first is not None:
        return first.strip()
    return text.strip()


__all__ = ['Rule', 'MEASURED', 'read', 'of', 'measured', 'plain', 'cut']
