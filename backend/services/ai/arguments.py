"""The one acceptor of tool arguments the model wrote (design review 4, "Tool arguments by declared kind, through one
acceptor").

Every string and number leaf of every Kalmex tool schema has a kind, kept as data beside the schemas
(services/ai/data/argument_kinds.json, held equal to them by the figures guard):

  shown              released as one unit with the caller's table and scope (anything a person sees, that is stored,
                     or that is sent outside): `release` names how the caller releases it; by default the stored-field
                     release (services/agent/release.py release_field) with the caller's sources; KEEP leaves the
                     sealed value for the caller's own release, which reads it later (the conversation's acts and the
                     planner, each with its own failure path)
  closed:<checker>   opened only when it passes its checker (CHECKERS below): an enum of its schema, a record id, an
                     ISO date or time, a timezone, a recipient, a need quote found exactly in the person's own words
                     (dropped to empty, not refused, when it is not), a tool name, a code word, a link, a currency
                     code, an expression for the calculator, a page range, a look slip's record (`of`)
  money              an amount: only a reference that resolves in the turn's figure table, never a typed number (the
                     owner's Option B: an amount with a currency attached is always code-written)
  count, measure, setting
                     numbers, as numbers
  given              a text of a tool a developer added: as `shown`, but a value that stands whole in the person's words or
                     in what the turn read (an order number an earlier read gave) passes as it stands there

Outside connector tools (services/agent/tool_cycle.py) have schemas Kalmex does not own: every string is shown and their
numbers pass (`outside=True`; residual risk). A leaf no schema declares is dropped (none of its words pass). A refused argument returns None,
and each dispatcher keeps its own failure path.
"""
from __future__ import annotations

import json
import re
from functools import cache
from pathlib import Path
from typing import NamedTuple, Sequence

from services.ai.sealed import ModelText, ReleasedText, open_text

KEEP = object()            # `release=KEEP`: a shown leaf stays sealed for the caller's own release


@cache
def kinds() -> dict[str, dict[str, str]]:
    from services.agent import custom_tools
    return {**json.loads((Path(__file__).with_name('data') / 'argument_kinds.json').read_text(encoding='utf-8')),
            **custom_tools.argument_kinds()}


class Refused(ValueError):
    """A declared argument did not pass its kind."""


def _is_read(tool: str) -> bool:
    """A tool of the catalogue that only reads (services/agent/tools.py, kind read)."""
    from services.agent import tools
    spec = tools.BY_NAME.get(tool)
    return spec is not None and spec.kind == 'read'


@cache
def schemas() -> dict[str, tuple]:
    """Every Kalmex tool schema by tool name (one name can be a conversation lookup and a legacy tool)."""
    from services.agent import tools
    from services.registry import look
    out: dict[str, list] = {'look': [look.schema()]}
    for spec in tools.BY_NAME.values():
        out.setdefault(spec.name, []).append(spec.params)
    return {k: tuple(v) for k, v in out.items()}


def leaf_schema(tool: str, path: str) -> dict:
    for schema in schemas().get(tool, ()):
        node = schema
        for part in re.findall(r'\[\]|[^.\[\]]+', path):
            if not isinstance(node, dict):
                break
            if part == '[]':
                node = node.get('items')
            elif part == '*':
                extra = node.get('additionalProperties')
                node = extra if isinstance(extra, dict) else None
            else:
                node = (node.get('properties') or {}).get(part)
        if isinstance(node, dict):
            return node
    return {}


class Checked(NamedTuple):
    """A closed value as its checker passed it, with its proof: where the value was proven ('person': the person's own
    words; 'record': a record, page or result the turn read; 'schema': an enum of the tool's schema; 'catalog': a name
    of Kalmex's own catalog), or None when only its shape was checked. The proof is set where the checker proved the
    value and travels with it; it is never derived again from the text."""
    value: str
    proof: str | None = None


def _candidate(kind: str, value, tool: str, path: str, context: dict, name: str = ''):
    """The one opening of a closed or money leaf (design review 4, line 650: closed kinds are opened only when the value
    passes its checker; line 651: money only as a reference). It returns only what its checker proved, never the
    sealed text itself: a closed value as checked (None when refused), a money leaf as the value of the reference it
    names in the turn's figure table (None when it names none). A value with a proof passes as it is, whatever it
    looks like; only a value whose shape alone was checked meets the money reader (CHECK-OPTB-FIX3D High 1)."""
    from services.agent import figures
    table = context.get('table')
    if kind == 'money' and (not isinstance(value, ModelText) or table is None):
        return None                    # a typed number, or no table to resolve a reference in
    text = open_text(value)
    if kind == 'money':
        m = figures.REF.fullmatch(text.strip())
        fig = table.get(m.group(1)) if m and figures.ID.fullmatch(m.group(1)) else None
        return float(fig.value) if fig is not None and getattr(fig, 'value', None) is not None else None
    got = CHECKERS[kind.split(':', 1)[1]](text, leaf=leaf_schema(tool, path), context=context, name=name)
    if got is None:
        return None
    if got.proof is None and got.value and (figures.render(got.value, None).missing or figures.has_amount(got.value)):
        return None                    # unproven, and the money reader reads an amount in it
    return got.value


def _proven_in(text: str, context: dict) -> str | None:
    """Where this exact value was read in the turn: 'person' (the person's own words) or 'record' (a record, page or
    result the turn read, `sources`), as a whole token; None when nowhere."""
    if not text:
        return None
    token = re.compile(r'(?<![\w\-])' + re.escape(text) + r'(?![\w\-])')
    for proof, key in (('person', 'person_words'), ('record', 'sources')):
        if any(isinstance(s, str) and token.search(s) for s in context.get(key) or ()):
            return proof
    return None


# a code word: lower-case words of letters (a short number inside a word, as in "mp4" or "last_7_days"), joined by "_",
# "." or "-"; never a decimal, never a long number
# a part may start with a digit (3d_model.delivery_time) and the case is the model's: the code holds a letter, and the
# number rule below still keeps amounts and ids out (S18.387 real run 20 Dec: every remember of a '3D model' fact was refused)
_CODE = re.compile(r'^(?=[^a-z]*[a-z])[a-z0-9]+(?:[_.\-][a-z0-9]+)*$', re.IGNORECASE)
# a record's id as the connections write them (a uuid, "em-101", a provider's token): letters, digits and the joiners of
# ids, no dot (so never a decimal), no space
_ID = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_:@/+=\-]{0,199}$')
_OWN_ID = re.compile(r'^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}(?::[A-Za-z0-9_\-]{1,160})?$')
_DATE = re.compile(r'^\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?$')
_PAGES = re.compile(r'^[0-9]{1,4}(?:\s*[-,]\s*[0-9]{1,4}){0,9}$')
_EMAIL = re.compile(r'^[^@\s<>"]{1,64}@[A-Za-z0-9.\-]{1,190}\.[A-Za-z]{2,24}$')
_PHONE = re.compile(r'^\+?[0-9][0-9 ()\-]{5,24}$')
_NAME = re.compile(r"^[^\W\d_][^\W\d_.'\-]*(?:[ .'\-]+[^\W\d_][^\W\d_.'\-]*){0,5}\.?$")
_LONG_NUMBER = re.compile(r'\d{3,}')
# a web address: http or https, a host of DNS labels (or an IP), then printable ASCII with no space, quote or angle
_URL = re.compile(r'^(?:https?://)?(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}\.?(?::\d{1,5})?'
                  r'(?:[/?#][\x21-\x7e]*)?$', re.I)


def _enum(text, *, leaf, **_):
    return Checked(text, 'schema') if text in (leaf.get('enum') or ()) else None


def _shape(regex):
    """A value whose form alone is checked (a date, a page range): no proof."""
    return lambda text, **_: Checked(text) if regex.match(text) else None


def _id(text, *, context, **_):
    """A record's id: its form (_ID), proven when the turn read it in a record or the person wrote it. An id Kalmex
    writes itself (a uuid, alone or before a provider's id) is known by its form: the hex of a uuid is no amount."""
    if not _ID.match(text):
        return None
    return Checked(text, _proven_in(text, context) or ('form' if _OWN_ID.match(text) else None))


def _tool(text, **_):
    from services.agent.tools import BY_NAME
    from services.brain import abilities
    return Checked(text, 'catalog') if text in BY_NAME or text in abilities.tool_facts() else None


def _quote(text, *, context, **_):
    """A need's quote counts only when the person wrote it: exactly (the conversation, CONTRACT 3.1), or with case and
    spaces folded (`quote_match` normalized: the planner's rule); found, its proof is the person's words. Not found:
    dropped to empty (`quote` drop, the conversation's need is then missing) or refused (`quote` refuse, the planner
    plans again). An empty quote quotes nothing and claims nothing: it stays empty, refused by neither rule (a need the
    person let Kalmex pick has no words to quote; S14 - PLAN-WAITING-STATES)."""
    if not str(text).strip():
        return Checked('')
    own = list(context.get('person_words') or ())
    # the person's own amounts appear to the model as their quote ids: opened back into their own characters first
    opened = _open_person(text, context)
    text = opened if opened is not None else text
    if context.get('quote_match') == 'normalized':
        fold = lambda s: ' '.join(str(s).lower().split())  # noqa: E731
        found = bool(text.strip()) and any(fold(text) in fold(w) for w in own)
    else:
        found = quote_found(text, own)
    if found:
        return Checked(text, 'person')
    if context.get('quote') == 'refuse' and text.strip():
        # a fact the person typed with a small typing error: the model quotes the corrected form, the fact keeps the
        # person's own spelling; a changed number, currency or unit is not a typing error and stays refused
        from services.stated_facts.terms import own_spelling
        for said in own:
            mine = own_spelling(text, said) if isinstance(said, str) else None
            if mine:
                return Checked(mine, 'person')
    if context.get('quote_match') == 'normalized' and text.strip() and any(
            fold(text) in fold(w) for w in context.get('quote_also') or ()):
        return Checked(text)          # in the brief only (the conversation model's words): counted, proves nothing
    return None if context.get('quote') == 'refuse' else Checked('')


def _recipient(text, *, context, **_):
    if '<' in text and text.rstrip().endswith('>'):
        # a mail header's "Name <address>": only the bare address goes on (the shown name is dropped, S18.305). One
        # address only: a field that holds two (a second "<", a second "@", a comma, a semicolon, a line break), a
        # comment, a space or a letter that is not ASCII in the address is refused whole, never read as its last part
        inner = text.rstrip()[:-1].rsplit('<', 1)[1]
        two = text.count('<') != 1 or text.count('>') != 1 or text.count('@') != 1 or re.search(r'[,;\r\n]', text)
        if two or re.search(r'[()\[\]\\]', inner) or not inner.isascii() or not _EMAIL.match(inner) or inner != inner.strip():
            return None
        text = inner
    elif ',' in text or ';' in text or text.count('@') > 1:
        return None
    if _EMAIL.match(text) or _PHONE.match(text) or _NAME.match(text.strip()):
        return Checked(text, _proven_in(text, context))
    return None


def _timezone(text, **_):
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    try:
        ZoneInfo(text)
    except (ZoneInfoNotFoundError, ValueError):
        return None
    return Checked(text, 'catalog')                 # a name of the zone database


def _currency(text, **_):
    from services.locale_defaults import CURRENCIES
    return Checked(text, 'catalog') if text.upper() in CURRENCIES else None


def _url(text, *, context, **_):
    """A web address and nothing else: http or https, a host of DNS labels, printable ASCII after it (no space, no
    invisible mark), at most 2,048 characters; proven when the person wrote it or the turn read it (with or without
    its scheme). Whether it may be opened stays the gate's link ledger's decision (services/agent/trusted_links.py)."""
    if len(text) > 2048 or not _URL.match(text):
        return None
    bare = re.sub(r'^https?://', '', text, flags=re.I)
    return Checked(text, _proven_in(text, context) or _proven_in(bare, context))


def _code(text, **_):
    """A code word (_CODE), with no number of three digits or more in it: its form only."""
    return Checked(text) if len(text) <= 64 and _CODE.match(text) and not _LONG_NUMBER.search(text) else None


# which record a `look` slip names (`of`): last, previous, or a number shown in this chat (S18 - REGISTRY-SLICE-2:
# work.items one, of the item's number)
_OF = re.compile(r'^(?:last|previous|[1-9][0-9]{0,5})$')


def _of(text, **_):
    """A look slip's `of`: its form only (a word of two or a short number; never an amount)."""
    return Checked(text) if _OF.match(text) else None


def _expression(text, **_):
    """An expression the calculator itself reads (its own parser and allow-list: numbers, dates, + - * / and powers,
    brackets, today and its functions; services/agent/calculator.py) and that holds no currency sign or code."""
    from services.agent import calculator
    try:
        calculator._parse(calculator._prepare(text))
    except (calculator.CalcError, SyntaxError, ValueError):
        return None
    return None if calculator._has_money_sign(text) else Checked(text)


# search words of a lookup (look's filter words, 2.20 part 2): one to six words, single spaces; a word is letters and
# their marks in any script (category L or M, so Hindi, Thai and a decomposed "cafe" with its accent pass), with an
# apostrophe or a hyphen only between them ("owner's", "e-mail"); no digits, no other sign. Its form only: the words
# choose which of the asker's own rows a list keeps, are matched in Python on rows already read, and state nothing.
WORD_JOINERS = ("'", '-', '’')


def _a_word(word: str) -> bool:
    import unicodedata
    if not word or unicodedata.category(word[0])[0] != 'L':
        return False
    prev_joiner = False
    for ch in word:
        if ch in WORD_JOINERS:
            if prev_joiner:
                return False
            prev_joiner = True
        elif unicodedata.category(ch)[0] in ('L', 'M'):
            prev_joiner = False
        else:
            return False
    return not prev_joiner


def _words(text, **_):
    words = str(text).split(' ')
    return Checked(text) if len(text) <= 60 and 1 <= len(words) <= 6 and all(_a_word(w) for w in words) else None


# a name of Kalmex's own price table (prices.outside filter words): one to six words, single spaces; a word is letters
# and digits with ".", "-" or "_" between them ("GPT 6.1 Sol", "Claude Sonnet 4.6", "gpt-6-sol", "eleven_v3"). The form
# proves nothing; the value is proven ('catalog') only when it is a name of the price tables in a form people write it
# (reads.is_price_name: case, hyphens and spaces folded, so "GPT-6.1 Sol" and "GPT6.1 Sol" are GPT 6.1 Sol, fix 4 M1).
# Anything else meets the money reader in `_candidate` like any other unproven value: "5 dollars", "free of charge" or
# "GPT 6.1 Sol 5 dollars" is refused.
_NAME_WORD = re.compile(r'^[^\W_](?:[._\-]?[^\W_])*$')


def _table_name(text, **_):
    words = str(text).split(' ')
    if not (len(text) <= 60 and 1 <= len(words) <= 6 and all(_NAME_WORD.match(w) for w in words)):
        return None
    from services.registry import reads
    return Checked(text, 'catalog' if reads.is_price_name(text) else None)


def _digits(text, **_):
    return Checked(text) if text.isdigit() and len(text) <= 9 else None


# the forms a look item may declare for a filter key it allows (stores.json `filter`, the item's own declaration):
# a list of values is that list; any other form is one of these
FILTER_FORMS = {'words': _words, 'name': _table_name, 'code': _code, 'number': _digits}


def filter_value(spec, text) -> 'Checked | None':
    """A look filter's value by the form its item declares for that key: one of the listed values, or a FILTER_FORMS
    form. The one rule of a filter value, read by the slip check (services/registry/look.py) and by the argument check
    of every look call, so the two can never disagree."""
    if not isinstance(text, str) or not text.strip():
        return None
    if isinstance(spec, list):
        return Checked(text, 'schema') if text in spec else None
    form = FILTER_FORMS.get(spec)
    return form(text) if form is not None else None


def _look_filter(text, *, context, name='', **_):
    """A look slip's filter value, checked by the rule its own item declares for that key (stores.json `filter`),
    never by a shape shared by every item: the item is the call's own `item` argument (context `args`)."""
    from services.registry import look
    item = look.askable().get(str((context.get('args') or {}).get('item') or ''))
    spec = ((item or {}).get('filter') or {}).get(name)
    return None if spec is None else filter_value(spec, text)


def _open_person(text: str, context: dict) -> str | None:
    """The person's own amounts (their `u` quote ids in this turn's figure table) opened back into their own
    characters; None when the text holds any other reference (a figure the person did not say). In a correction, a
    reference to an amount of the very fact it corrects (`saved`, its value) opens too: that amount is theirs from before,
    and the memory shows it to the model only as a reference."""
    from services.agent import figures
    table, saved = context.get('table'), str(context.get('saved') or '')
    refused = []

    def of_saved(fig):
        shown = str(getattr(fig, 'shown', None) or '')
        return bool(shown) and bool(re.search(r'(?<![\w.,])' + re.escape(shown) + r'(?![\w\-]|[.,]\d)', saved))

    def opened(m):
        # a quote id of the person (letter u, keyed on the chat: S18 - FIGURE-IDS-KEYED)
        own = table is not None and m.group(1).startswith('u_') and figures.ID.fullmatch(m.group(1))
        fig = table.get(m.group(1)) if own else None
        if fig is None and saved and table is not None and figures.ID.fullmatch(m.group(1)):
            other = table.get(m.group(1))
            fig = other if of_saved(other) else None
        if fig is None or not getattr(fig, 'shown', None):
            refused.append(m.group(0))
            return m.group(0)
        return str(fig.shown)
    value = figures.REF.sub(opened, str(text or ''))
    return None if refused else value


def _stated(text, context=None, **_):
    """What a person stated, as the model keeps it (remember's fact, label and value; S18 - CHAT-REMEMBER-FIX RM1):
    the person's own amounts opened back into their own characters (_open_person), and every amount then in it one
    the person said in this message (an amount the person said is the person's, never a figure the model made); any
    other reference or amount is refused. Its form only otherwise (at most 2,000 characters): the store keeps the
    person's quote beside it as its origin. An amount is the person's only in the unit they said it in: the same
    number in another currency or unit is refused (CHECK-REMEMBER-FIX RM4, `calculator.same_amounts`)."""
    from services.agent import calculator
    context = context or {}
    value = _open_person(text, context)
    if value is None or len(value) > 2000 or not value.strip():
        return None
    if not calculator.same_amounts(value, [str(w or '') for w in context.get('person_words') or ()]):
        return None
    return Checked(value, 'person' if calculator.amounts_with_units(value) else None)


def _given(text, *, context, **_):
    """A text that stands whole in the person's words or in what the turn read; nothing else."""
    proof = _proven_in(text, context)
    return Checked(text, proof) if proof else None


CHECKERS = {'given': _given, 'enum': _enum, 'code': _code, 'id': _id, 'date': _shape(_DATE),
            'pages': _shape(_PAGES), 'tool': _tool, 'quote': _quote, 'recipient': _recipient,
            'timezone': _timezone, 'currency': _currency, 'url': _url, 'expression': _expression, 'of': _of,
            'words': _words, 'stated': _stated, 'look_filter': _look_filter}


async def accept(tool: str, args: dict, *, question: str = '', outside: bool = False, sources=(), release=None,
                 context: dict | None = None, refusals: list | None = None, scope=None,
                 missing: list | None = None, complete: bool = True) -> dict | None:
    """The tool's arguments with every leaf accepted by its kind, or None when one is refused. `refusals`, when given,
    receives the refused leaf as {field: its declared path, rule: its kind}: names only, never the value (S14 -
    PLAN-WAITING-STATES: a refused plan says which rule refused which field). `scope`: what the writer of a shown
    field was given and read; a tool that writes has one, or its caller's own
    `release`. `missing` receives the figures of those fields that nothing gave; `complete` False: such a figure
    shows as missing instead of refusing the field."""
    from services.agent.release import release_field

    # a Kalmex tool with no string or number leaf has no kinds; a tool no schema knows is refused (the guard keeps the
    # kinds equal to the schemas)
    declared = {} if outside else kinds().get(tool, {} if tool in schemas() else None)
    if declared is None:
        return None
    context = dict(context or {})
    context['args'] = {}
    for k, v in _enum_tops(args, declared):
        got = _candidate('closed:enum', v, tool, k, context, name=k)
        if got is not None:
            context['args'][k] = got
    context.setdefault('person_words', (question,))
    # where a closed value can be proven: the records, pages and results the caller's turn read
    context.setdefault('sources', tuple(s for s in sources or () if isinstance(s, str)))
    # a read's words are what to look for (a search's query, a page's look_for), never a statement the person reads as a
    # fact: they are released against the person's words alone, so a number in the second search of a work is a search
    # term, not "a figure from the web" of the results the work read. The records read still
    # prove the read's closed values (a record id, a link) through the context above.
    reads = _is_read(tool)
    clock = {'tz': scope.tz, 'now': scope.now} if scope is not None else {}

    def child(path, name):
        for sub in (f'{path}.{name}' if path else name, f'{path}.*' if path else '*'):
            if any(k == sub or k.startswith(sub + '.') or k.startswith(sub + '[]') for k in declared):
                return sub
        return None

    async def shown(value, key):
        if isinstance(value, ReleasedText) or release is KEEP:
            return value
        if not value:
            return ReleasedText('')           # nothing written: nothing to release
        if release is not None:
            got = await release(value, key)
        elif scope is None and not reads:
            raise TypeError(f'{tool} writes a text: it is released with the scope of the work that wrote it')
        else:
            got = await release_field(value, question=question, scope=None if reads else scope, **clock,
                                      missing=missing, complete=complete,
                                      short=key not in ('text', 'note', 'request', 'caption', 'content', 'brief'))
            if got is None and missing:
                if refusals is not None:
                    refusals.append({'field': key if key in declared else 'action', 'rule': 'missing'})
                return ReleasedText('')       # refused below, once every field has named its figures
        if got is None:
            raise Refused
        return got

    async def visit(value, path='', key=''):
        if isinstance(value, dict):
            out = {}
            for name, item in value.items():
                sub = child(path, name)
                if sub is None and not outside:
                    if item is None or isinstance(item, bool):
                        out[name] = item
                    continue                  # a leaf no schema declares is dropped: none of its words pass
                if sub is None:
                    sub = f'{path}.{name}' if path else name
                out[name] = await visit(item, sub, name)
            return out
        if isinstance(value, list):
            return [await visit(item, path + '[]', key) for item in value]
        if value is None or isinstance(value, bool):
            return value
        if outside:
            return await shown(value, key) if isinstance(value, (str, ModelText)) else value
        kind = declared.get(path)
        try:
            return await leaf(value, path, key, kind)
        except Refused:
            if refusals is not None:
                refusals.append({'field': path, 'rule': kind or 'undeclared'})
            raise

    async def leaf(value, path, key, kind):
        if kind is None:
            raise Refused
        if kind in ('shown', 'given'):
            if not isinstance(value, (str, ModelText)):
                raise Refused
            if kind == 'given' and (read := _candidate('closed:given', value, tool, path, context, name=key)):
                return ReleasedText(read)
            return await shown(value, key)
        if kind.startswith('closed:'):
            if not isinstance(value, (str, ModelText)):
                raise Refused
            checked = _candidate(kind, value, tool, path, context, name=key)
            if checked is None:
                raise Refused
            return ReleasedText(checked)          # accepted by its checker: never sealed again
        if kind == 'money':
            got = _candidate(kind, value, tool, path, context)
            if got is None:
                raise Refused
            return got
        if kind in ('count', 'measure', 'setting') and isinstance(value, (int, float)):
            return value
        raise Refused

    try:
        out = await visit(dict(args or {}))
        return None if missing and complete else out
    except Refused:
        return None


def _enum_tops(args, declared: dict) -> list:
    """The call's own top-level arguments of a closed enum kind (a look slip's `item`): each is opened by its own
    checker in `accept` (the one opening) and put in the context as `args`, so a checker of another
    leaf knows which declaration it checks against. A value its checker refuses is left out (its leaf is refused)."""
    return [(k, v) for k, v in dict(args or {}).items()
            if declared.get(k) == 'closed:enum' and isinstance(v, (str, ModelText))]


def schema_leaves(schema: dict, path: str = ''):
    """Every string and number leaf of a tool schema: (path, type, enum). `a.b`, `a[]`, `a.*` (additionalProperties)."""
    kind = schema.get('type')
    if isinstance(kind, list):
        kind = next((k for k in kind if k != 'null'), None)
    for key in ('anyOf', 'oneOf'):
        if key in schema:
            for sub in schema[key]:
                yield from schema_leaves(sub, path)
            return
    if kind == 'object':
        for name, sub in (schema.get('properties') or {}).items():
            yield from schema_leaves(sub, f'{path}.{name}' if path else name)
        extra = schema.get('additionalProperties')
        if isinstance(extra, dict):
            yield from schema_leaves(extra, f'{path}.*' if path else '*')
    elif kind == 'array':
        yield from schema_leaves(schema.get('items') or {}, path + '[]')
    elif kind in ('string', 'number', 'integer'):
        yield path, kind, tuple(schema.get('enum') or ())


def quote_found(quote: str, own_messages: Sequence[str]) -> bool:
    """CONTRACT 3.1: a need's value counts only when its quote is found character for character in the person's own
    messages of this chat (never in outside content). An exact match of the model's quote, not a cue word."""
    return bool(quote) and any(quote in said for said in own_messages if isinstance(said, str))
