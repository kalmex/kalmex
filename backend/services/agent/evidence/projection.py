"""What may support a statement: one projection of every source (S18 - TRUTH-SCOPE, DESIGN 2.1 rules 1 to 3, design
item 1).

    text = projection.project_text(source_text, 'en', source='context')     # the conversation's context block
    text = projection.project_text(envelope_text, 'en')                      # a tool result (agent path, work)

A source is a record of fields, and every field has a writer class (the writer table `source_writers` of
truth/data/sources.json): `person` (the person's own words), `system` (computed by code from records), `checked`
(model text that passed the ladder where it was written and carries a stamp), `outside` (text from the world) and
`model` (model text that was not checked). A field the table does not place is `model`. Only person, system, checked and outside fields
support anything; a `model` field is label words only: its words may say what a record is about, with every token
that holds a digit, an at sign, a link, a currency sign or a currency code removed.

The scope builders (conversation.turn_scope, work_truth.scope_of) project every structured source
once with this module and hand the ladder the projected texts only, so every reader of source text (the typed field
walker, identifier and address tokens, phone digits, versions, counted items, the contact and link check, the
done-claim check, the calculator's operand check) sees what may support a statement and nothing else, by
construction. values._walk keeps its own writer filter as a second line.

Tool results of the work: every field is `system` (a tool computed it), but a tool that makes or
sends something echoes the model's own arguments back (a created task's title, a draft's text): the argument names of
such a tool (every kind but `read`) are `model` fields of its result, and the calculator's expression is `model` (its
own table `calculate`). B6 replaces this rule with each tool's contract.

Language-neutral: the writer table and the currency signs and codes are data; no word of a language is named here.
"""
from __future__ import annotations

import functools
import json
import re

from services.agent.evidence.lexicon import sources, words

SUPPORTS = frozenset({'person', 'system', 'checked', 'outside'})    # the writer classes that support a statement
MODEL = 'model'
_TAG = re.compile(r'<([a-z_]+)[^<>]*>\s*$')
_LINK = re.compile(r'://|^www\.|\w\.\w', re.I)
_PUNCT = '.,;:!?()[]{}"\'`'


def table(source: str | None, lang: str = 'en') -> dict | None:
    """The writer table of a named source (truth/data/sources.json `source_writers`: not a language's words, B6), or
    None when it has none. `lang` is kept for the callers; the table is the same in every language."""
    if not source:
        return None
    got = (sources().get('source_writers') or {}).get(source)
    return dict(got) if isinstance(got, dict) else None


def supporting(tab: dict | None) -> frozenset | None:
    """The fields of a table whose writer class supports a statement (None: no table)."""
    if tab is None:
        return None
    return frozenset(f for f, who in tab.items() if who in SUPPORTS)


@functools.lru_cache(maxsize=8)
def _money_marks(lang: str) -> tuple:
    """(the currency signs, the currency codes) of the language's grammar: the marks a label word may not carry."""
    from services.agent.evidence import values
    g = values._grammar(lang)
    return tuple(s for s in g['signs'] if s and not s.isalnum()), frozenset(g['upper'])


def label_words(text, lang: str = 'en') -> str:
    """The words of a model-written text that may label a record: every token that holds a digit, an at sign, a link,
    a currency sign or a currency code is removed. The rest keeps its order."""
    signs, codes = _money_marks(lang)
    kept = []
    for token in str(text or '').split():
        bare = token.strip(_PUNCT)
        if not bare:
            continue
        if any(c.isdigit() for c in token) or '@' in token or _LINK.search(bare):
            continue
        if any(s in token for s in signs):
            continue
        if bare.isupper() and bare in codes:
            continue
        kept.append(token)
    return ' '.join(kept)


def _label(node, lang: str):
    """A model-written value as label words: strings become label words, numbers and flags are dropped, a key that
    holds a digit is dropped with its value."""
    if isinstance(node, str):
        return label_words(node, lang)
    if isinstance(node, dict):
        return {k: _label(v, lang) for k, v in node.items()
                if not any(c.isdigit() for c in str(k)) and isinstance(v, (str, dict, list))}
    if isinstance(node, list):
        return [_label(v, lang) for v in node if isinstance(v, (str, dict, list))]
    return None


def _norm(value) -> str:
    """A value as compared with the model's arguments: case folded, spaces collapsed, outer punctuation removed."""
    return ' '.join(str(value).casefold().split()).strip(_PUNCT + ' ')


def project_data(data, lang: str = 'en', *, allowed: frozenset | None = None, model: frozenset = frozenset(),
                 args: dict | None = None):
    """A source's data with every field that may not support a statement turned into label words. `allowed`: the
    fields that support (a table's own; a field it does not place is `model`), None when every field not named in
    `model` supports. A value supports only when every field on its path does (a board entry's title is model under a
    system board). `args`: the arguments the model wrote in the call; a value that repeats one of them is the model's
    own words back (an echo, F3), so it supports nothing: a text equal to a text of the arguments, wherever it
    stands, or a number equal to the argument of the same name. Never a field by its name alone (S18.316, design 4.7:
    the argument `registered: true` made the object `registered` the model's own). The projection keeps the shape."""
    echoes = _echo_values(args)

    def echo(name, v) -> bool:
        if isinstance(v, str):
            return bool(echoes) and _norm(v) in echoes
        return (args is not None and name in args and not isinstance(v, (bool, dict, list)) and v is not None
                and _norm(v) == _norm(args[name]))

    def walk(node, path_ok: bool, name=None):
        if not path_ok or echo(name, node):
            return _label(node, lang)
        if isinstance(node, dict):
            got = {k: walk(v, (allowed is None or k in allowed) and k not in model, k) for k, v in node.items()}
            return {k: v for k, v in got.items() if v is not None}
        if isinstance(node, list):
            return [x for x in (walk(v, True) for v in node) if x is not None]
        return node
    return walk(data, True)


def record_names(text: str) -> tuple[str, ...]:
    """The names (`title`) of the records in a source, as written, when a name holds a figure ("Order 20 sheets of 3 mm
    aluminium"), with and without the words before its first colon ("Task: ..."). A name supports no figure
    elsewhere; repeated word for word it is the record's name, not a statement, so nothing of it is left out. A name
    of fewer than two words is none: it could be a bare figure."""
    part = _json_part(str(text or ''))
    if part is None:
        return ()
    out, stack = {}, [part[1]]
    while stack:
        node = stack.pop()
        if isinstance(node, list):
            stack.extend(node)
        elif isinstance(node, dict):
            stack.extend(v for v in node.values() if isinstance(v, (dict, list)))
            title = node.get('title')
            if isinstance(title, str):
                for name in (title, title.partition(':')[2]):
                    name = ' '.join(name.split()).strip(_PUNCT + ' ')
                    if any(c.isdigit() for c in name) and sum(w[:1].isalpha() for w in name.split()) >= 2:
                        out[name] = None
    return tuple(out)


def _encode(value) -> str:
    """JSON with <, > and & escaped (a label word can never close the source's tag)."""
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), default=str)
    return text.replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')


def _json_part(text: str):
    """(before, data, after) of the first JSON object or list of a text, or None (values' own reader)."""
    from services.agent.evidence import values
    return values._json_part(text)


@functools.lru_cache(maxsize=128)
def business_name(text: str) -> tuple[str, str]:
    """The declared business name and the source with that label removed from numeric evidence."""
    from services.business_context import BLOCK_OPEN, BLOCK_CLOSE
    if not isinstance(text, str) or not text.startswith(BLOCK_OPEN):
        return '', text
    part = _json_part(text)
    if part is None:
        return '', text
    before, data, after = part
    if before != BLOCK_OPEN or not after.startswith(BLOCK_CLOSE) or not isinstance(data, dict):
        return '', text
    name = data.get('name')
    if not isinstance(name, str) or not any(c.isdigit() for c in name):
        return '', text
    return name, before + _encode({key: value for key, value in data.items() if key != 'name'}) + after


def _echo_values(args: dict | None) -> frozenset:
    """The model's own argument values of one call, normalised (text and every text of a list)."""
    out = set()
    stack = list((args or {}).values())
    while stack:
        v = stack.pop()
        if isinstance(v, (list, tuple)):
            stack.extend(v)
        elif isinstance(v, dict):
            stack.extend(v.values())
        elif isinstance(v, str) and _norm(v):
            out.add(_norm(v))
    return frozenset(out)


def _args(args: str) -> dict:
    try:
        got = json.loads(args) if args else {}
    except ValueError:
        return {}
    return got if isinstance(got, dict) else {}


def project_text(text: str, lang: str = 'en', source: str | None = None, args=None) -> str:
    """One source text projected to what may support a statement (the one projection of every reader).

    `source` names its writer table (`context`, `outside_content`, `calculate`, `work`, ...); None: the table of the
    tag the JSON opens with (`<context>`, `<outside_content ...>`), else a tool's envelope (`source_tool`), else a
    plain text, which is returned as it is (the person's words, the business block, a page's text: no field of a
    model in it). A named source with no JSON is label words whole (a model-written text with no fields). `args`: the
    arguments the model passed in the call whose result this is (a dict), when the caller has them: a value that
    repeats one of them is `model` (F3, project_data)."""
    if isinstance(args, dict):
        args = json.dumps(args, ensure_ascii=False, sort_keys=True, default=str)
    return _project(str(text or ''), lang, source, args or '')


@functools.lru_cache(maxsize=1024)
def _project(text: str, lang: str, source: str | None, args: str) -> str:
    call = _args(args)
    part = _json_part(text)
    if part is None:
        # a named structured source that holds no fields to read is no record of a writer: label words only
        return label_words(text, lang) if source else text
    before, data, after = part
    if source is None:
        m = _TAG.search(before or '')
        source = m.group(1) if m and table(m.group(1), lang) is not None else None
    if source is not None:
        tab = table(source, lang) or {}
        projected = project_data(data, lang, allowed=supporting(tab), args=call)
        return before + _encode(projected) + after
    if isinstance(data, dict) and 'source_tool' in data and 'data' in data:
        tool = str(data.get('source_tool') or '')
        # a tool's fields are system; the fields its table places as model (calculate's expression) and the values
        # that repeat the model's own arguments are model
        own = frozenset(f for f, who in (table(tool, lang) or {}).items() if who not in SUPPORTS)
        inner = data['data']
        if tool == 'browse_page' and isinstance(inner, dict):
            # Anchor labels are navigation data, not evidence for facts about the page.
            external = [row['url'] for row in inner.get('other_site', ())
                        if isinstance(row, dict) and isinstance(row.get('url'), str) and not row.get('hidden')]
            inner = {key: value for key, value in inner.items()
                     if key not in ('links', 'other_site', 'sitemap', 'coverage', 'map_status', 'omitted',
                                    'link_groups', 'links_present', 'more_links') and not key.startswith('hidden_')}
            if external:
                inner['other_site'] = external
        inner = project_data(inner, lang, model=own, args=call)
        return before + _encode({**data, 'data': inner}) + after
    return text


project_text.cache_clear = _project.cache_clear       # the timing test clears the one cache


__all__ = ['SUPPORTS', 'MODEL', 'table', 'supporting', 'label_words', 'project_data', 'project_text', 'record_names']
