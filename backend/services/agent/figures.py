"""Money by reference (S18 - FIGURES-F1; checks/design-figures-by-reference DESIGN.md Parts 4 to 7 and 12.2).

An amount of this business reaches the model only beside its reference: every amount code gives the model is written
by `mark` (`{{c_k3f9q:$0.0041}}`: the id, then the amount exactly as the screen writes it), and entered in the
turn's figure table in the same step, so the table never needs a second read. The model writes the reference in its
sentence (`{{c_k3f9q}}`, or the whole of it); before a unit is shown, `render` writes each reference as the screen
writes money. An amount the model types itself is a figure like any other: the truth ladder asks whether it is given
(services/agent/evidence/ladder.py). A general figure is written `{{~$500 to $900}}`: shown as typed, under one line that
says it is not from the records.

    table = figures.Table(figures.chat_scope(chat_id))
    words = figures.mark_words(message, table)            # the person's amounts: {{u_...:$5}}, their own characters
    entry = figures.mark_fields(item, 'board', table, {'source': 'board', 'number': 3})
    result = figures.mark_look(result, table)             # a `look` result, by the registry's declared kinds
    text = figures.dumps(value)                           # JSON for the model: every other '{' escaped
    shown = figures.render(unit, table)                   # .text as shown, .missing the broken references

The ids (S18 - FIGURE-IDS-KEYED, checks/registry-2-20-left/DESIGN-N1.md option A): one lower-case letter, '_' and a
key of 5 base32 characters: HMAC(server secret, the table's scope, the figure's origin and value). An id is valid only
where the text that names it could not have known it: the same fact in the same chat keeps its id (the business
block's bytes and cache hold across turns), any other chat or work run gets another one, so an id typed, stored or
guessed anywhere else names nothing (an unknown id is refused). A clash in one table adds a character. The letter names
where the figure came from (data/figures.json `letters`). A reference is `{{id}}` or `{{id:amount}}` (the amount is a
hint, never shown: a hint whose amount is not the figure's is refused), `{{a+b}}` a sum, `{{a-b}}` a difference
(refused when negative: the comparison word is the wrong way round), `{{a/b}}` the share of a in b in percent (refused
when b is 0), `{{g1}}` a group's breakdown, one line per group written by code (names from the model catalog's
labels and the language's dates). Ids of two currencies in one expression are refused.

A reference that cannot be written (Part 7) is replaced in place by the visible words MISSING_KEY, never by a guess:
  unknown_reference     an id the turn's table does not hold
  reference_mismatch    a hint whose amount differs from the figure's
  not_computable        a negative difference, mixed currencies, a share of zero or over 100%, two terms that are one
                        fact (the same id, or one fact through the registry's links), a sum of two terms that may
                        share charges (`_apart`), an operand that is no amount
  malformed_reference   a reference-shaped token that is not whole ("{{c1}", "{{C1}}", "{{c1+}}", an old ordinal
                        id); other braces ("{{ name }}", "${{ secrets.X }}") are ordinary text, shown as typed
  raw_reference         an id of the turn's table written outside a reference ("m_k3f9q is the gift wrapping
                        price"): the machinery's name never reaches the person (exact match of the id's key)

What a figure is (`origin`): where code read it, and for a registry field the fact it is (one fact, one origin, rule
6): a field the registry links to its home item (stores.json `links`, the cap's month spend is the charges' month
total) has the home's origin, with `via` naming the field it was shown in. `fact(origin)` is the fact alone.

A figure that is not recorded gets no id: a read that answers `recorded: false` has no value to mark, a group whose
charges are all open has none, and a board or look spend of 0 is nothing recorded (no id, never "$0.00").
Pure: no read, no model, no clock. The one setting it reads is the server secret of the ids (`SECRET_SETTING`).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import string
import unicodedata
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path
from typing import Mapping, NamedTuple

DATA = Path(__file__).with_name('evidence') / 'data' / 'figures.json'
LANG = 'en'                     # English only until the language system
# an id: its letter, '_', its key (ID_LEN base32 characters, more after a clash); '_' is no operator of an expression
ID_LEN, ID_MAX = 5, 12
_ID = r'[a-z]_[a-z2-7]{%d,%d}' % (ID_LEN, ID_MAX)
ID = re.compile(_ID)
REF = re.compile(r'\{\{\s*(' + _ID + r'(?:\s*[-+/]\s*' + _ID + r')*)\s*(?::([^{}]*))?\}\}')
# what an id looked like before (an ordinal: "c1") or looks like now: either, not whole, is a malformed reference
_ID_SHAPE = r'[a-z](?:_[a-z2-7]{1,%d}|\d{1,4})' % ID_MAX
SECRET_SETTING = 'KALMEX_FIGURE_SECRET'     # the server secret of the ids (docs/DEPLOY-CHECKLIST.md); never printed
_PROCESS_SECRET = secrets.token_bytes(32)   # neither the setting nor the service key: ids hold for this process only
_logger = logging.getLogger(__name__)
_SECRET_WARNED: list = []        # the missing setting is said once per process, never silently passed over
_HOLE = chr(0xFDD0)             # an escaped '{' while json.dumps writes the text (a noncharacter)
_HOLE_ASCII = '\\ufdd0'         # the same, as json.dumps writes it with ensure_ascii
# how a '{' that code did not write reaches the model (S18 - FACTS-LIST-FIX2 N1): a different character, the
# fullwidth left curly bracket, never a JSON escape of the same '{' (the model reads that escape as '{', so stored
# text could still write a reference); the same character in both encodings of JSON
ESCAPED_BRACE = '\uff5b'
ESCAPED_BRACE_ASCII = '\\uff5b'
# an amount of money, each with its currency (`money:USD`): `approval` is the most work may spend, shown rounded up
# (show_approval), never below the approval; its figure is money like any other
MONEY_KINDS = ('money', 'cost', 'approval', 'worked', 'rate')
KINDS = (*MONEY_KINDS, 'count', 'number', 'text', 'flag', 'time', 'list', 'object')
OPS = re.compile(r'[-+/]')
# a reference-shaped token (S18 - FIGURES-F1-FIX, ruling L2): what looks like a reference but is not one whole: '{{'
# before a single letter (an id's letter: "{{c1", "{{C1}}", "{{x"), an id in single braces ("{c1}}"), an id closing
# with '}}' it never opened ("c1}}"). Other braces are ordinary text ("{{ name }}", "{{title}}", "${{ secrets.X }}").
# An amount typed inside the braces ("{{8377.15}}", "{{-12}}", "{{₪40}}") is a figure written by hand in a
# reference's place: reference-shaped too, so it is refused like any malformed id and never shown in braces
# (remark 93, 21 Dec: "{{8377.15}}" reached the screen as text)
_OPENS = r'\{\{\s*(?:~|[A-Za-z](?![A-Za-z])|[-+\u2212]?[^\w\s{}]{0,3}\s?\d)'
OPENER = re.compile(_OPENS)
SHAPED = re.compile(_OPENS + r'(?:[^{}\n]{0,80}\}{1,2}|[\w+/:-]*)|(?<!\{)\{\s*' + _ID_SHAPE
                    + r'(?![\w.])[^{}\n]{0,40}\}{1,2}|(?<![\w{])' + _ID_SHAPE + r'\s*\}\}')
# a general figure, labelled by the model: shown as typed
GENERAL = re.compile(r'\{\{\s*~\s*([^{}\n]*[^{}\s])\s*\}\}')
MISSING_KEY = 'chat.figure_missing'     # the words in place of a figure nothing gives (services/brain/data/en.json)


@lru_cache(maxsize=1)
def data() -> dict:
    return json.loads(DATA.read_text(encoding='utf-8'))


@lru_cache(maxsize=1)
def registry() -> dict:
    from services.registry import look
    return look.registry()


def kind_of(declared: str | None) -> tuple[str | None, str | None]:
    """'money:USD' -> ('money', 'USD'); 'count' -> ('count', None); None -> (None, None)."""
    if not declared:
        return None, None
    name, _, currency = str(declared).partition(':')
    return name, (currency or None)


# ------------------------------------------------------------------ the table

class Ref(str):
    """A reference as `mark` wrote it: the one form of '{{' code places before the model (`dumps` keeps it)."""


@dataclass(frozen=True)
class Figure:
    id: str
    kind: str                       # 'money', 'breakdown' or 'number'
    value: Decimal | None
    currency: str | None
    shown: str                      # exactly what is written in place of the reference
    origin: dict
    money_kind: str | None = None    # presentation kind of a marked amount
    quote: bool = False             # the source's own characters (u, m, q)
    rows: tuple = ()                # a breakdown: (name, figure id) per line


def _secret() -> bytes:
    """The server secret of the ids: the setting, else a key derived from the service key (as signed links do), else
    this process's own random key (ids still unguessable; only the block's cache does not outlive the process)."""
    own = os.getenv(SECRET_SETTING, '').strip()
    if own:
        return own.encode()
    if not _SECRET_WARNED:
        # never silent (CHECK-N1 L2): one plain line naming the setting, never a value. A release refuses a backend
        # without it (deploy/environments.json release_settings, tools/release/security_preflight.py)
        _SECRET_WARNED.append(True)
        _logger.warning('%s is not set: figure ids are keyed on a fallback key and change when that key changes',
                        SECRET_SETTING)
    from services.supabase_client import derived_secret
    return derived_secret(b'kalmex figure ids v1') or _PROCESS_SECRET


def chat_scope(chat_id) -> str:
    """The scope of a chat's tables: every request of one chat keys its ids on it."""
    return f'chat:{chat_id}'


class Table:
    """The figures of one request, written only by the marks, each id keyed on the table's scope (a chat or a work
    run) and the figure: text that never saw this table cannot name one of its figures."""

    def __init__(self, scope: str):
        scope = str(scope or '').strip()
        if not scope or scope.endswith(':') or scope.endswith(':None'):
            raise ValueError('a figure table needs its scope: chat_scope(chat id)')
        self.scope = scope
        self._key: bytes | None = None      # the scope's key, made at the first figure (an empty table reads nothing)
        self.figures: dict[str, Figure] = {}
        self.bare_amounts = ()
        self.row_owners: set[tuple] = set()
        self.looks = 0                  # the `look` results marked so far (their order in the request)
        self.undeclared: list[str] = []     # number fields with no declared kind (the guard keeps this empty)
        self.sums: list[str] = []           # the sums `render` worked out (`{{a+b}}`), as shown

    def key(self, letter: str, fields: Mapping) -> str:
        """The figure's key in this scope: HMAC of its letter, origin, kind, currency and shown value (one fact, one
        key: the same fact in the same chat keeps its id), as lower-case base32."""
        material = json.dumps({'letter': letter, 'origin': fields.get('origin'), 'kind': fields.get('kind'),
                               'currency': fields.get('currency'), 'shown': fields.get('shown'),
                               'rows': [list(r) for r in fields.get('rows') or ()]},
                              sort_keys=True, default=str, ensure_ascii=True, separators=(',', ':'))
        if self._key is None:
            self._key = hmac.new(_secret(), b'kalmex figure ids v1\n' + self.scope.encode('utf-8'),
                                 hashlib.sha256).digest()
        digest = hmac.new(self._key, material.encode('ascii'), hashlib.sha256).digest()
        return base64.b32encode(digest).decode('ascii').rstrip('=').lower()

    def add(self, letter: str, **fields) -> Figure:
        """The figure under its keyed id. The same figure again keeps its id; another figure whose key begins the
        same (a clash) gets one more character, never the first one's id."""
        body = self.key(letter, fields)
        for n in range(ID_LEN, ID_MAX + 1):
            fig = Figure(id=f'{letter}_{body[:n]}', **fields)
            have = self.figures.get(fig.id)
            if have is None:
                self.figures[fig.id] = fig
                return fig
            if have == fig:
                return have
        raise RuntimeError('figure ids: no free id')     # 8 clashes in a row: never in a table of one request

    def ids(self, letter: str | None = None) -> list[str]:
        """The ids in writing order (of one letter): how a test or a harness names a figure, read from the table."""
        return [fid for fid in self.figures if letter is None or fid[:1] == letter]

    def get(self, fid: str) -> Figure | None:
        return self.figures.get(fid)

    def __contains__(self, fid) -> bool:
        return fid in self.figures

    def __len__(self) -> int:
        return len(self.figures)

    def copy(self) -> 'Table':
        """The table as it is now (a retry starts from the request's own figures, not an earlier call's)."""
        t = Table.__new__(Table)
        t.scope, t._key = self.scope, self._key
        t.figures, t.looks = dict(self.figures), self.looks
        t.bare_amounts = self.bare_amounts
        t.row_owners = self.row_owners.copy()
        t.undeclared = list(self.undeclared)
        t.sums = list(self.sums)
        return t

    def given(self) -> str:
        """Every amount of the table as one source text: each as the screen writes it and by its exact value, and the
        sums worked out from them (the truth ladder reads it beside the turn's sources)."""
        rows = [(f.shown, *((f'{f.value} {f.currency or f.origin.get("unit") or ""}',)
                           if f.value is not None else ()))
                for f in self.figures.values() if not (f.id.startswith('n') and f.value is not None)]
        return '\n'.join(dict.fromkeys(x.strip() for x in (*(x for row in rows for x in row), *self.sums)))

    def counts(self) -> str:
        """The counts and measures of the records as a source of their own, each under its kind: a bare "5" in prose could
        stand for an amount of money, a count of 5 never does."""
        found = {f.id: {str(f.kind or 'number'): str(f.value)} for f in self.figures.values()
                 if f.id.startswith('n') and f.value is not None}
        return json.dumps(found) if found else ''

    def dump(self) -> dict:
        return {f.id: {'kind': f.kind, 'value': None if f.value is None else str(f.value), 'currency': f.currency,
                       'shown': f.shown, 'origin': f.origin, **({'rows': [list(r) for r in f.rows]} if f.rows else {})}
                for f in self.figures.values()}


def reference(fig: Figure, hint: bool = True) -> Ref:
    return Ref('{{' + fig.id + (':' + fig.shown if hint and fig.kind != 'breakdown' else '') + '}}')


def fact(origin: Mapping) -> dict:
    """The fact a figure is, without where this request read it (one fact, one origin)."""
    return {k: v for k, v in dict(origin or {}).items() if k not in ('source', 'look', 'via')}


# ------------------------------------------------------------------ formats (the screen's own)

def _under_words(lang: str = LANG):
    from services.agent.evidence.lexicon import words
    text = (words(lang).get('money_words') or {}).get('cost_under') or words('en')['money_words']['cost_under']
    return lambda floor: text.replace('{{amount}}', floor)


def show_cost(value: Decimal, currency: str = 'USD', lang: str = LANG) -> str:
    from services import locale_format
    return locale_format.format_money('cost', value, currency or 'USD', language=lang, under=_under_words(lang))


def show_approval(value: Decimal, currency: str | None, lang: str = LANG) -> str:
    """An approval (the kind `approval`): rounded up to the currency's decimals, as the web app's cards show it."""
    from services import locale_format
    return locale_format.format_money('approval', value, currency or 'USD', language=lang)


def show_money(value: Decimal, currency: str | None, lang: str = LANG) -> str:
    from services import locale_format
    return locale_format.format_money('money', value, currency or 'USD', language=lang, compact=True)


def show_share(percent: Decimal) -> str:
    r = data()['render']
    step = Decimal(1) if abs(percent) >= Decimal(str(r['share_whole_from'])) else Decimal('0.1')
    return r['share'].format(value=format(percent.quantize(step, rounding=ROUND_HALF_UP), 'f'))


def _decimal(value) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return value if isinstance(value, Decimal) else Decimal(repr(float(value)))
    except (TypeError, ValueError, InvalidOperation):
        return None


# ------------------------------------------------------------------ marks (the one writer of ids)

def mark_money(table: Table, letter: str, value, currency: str, origin: dict, *, kind: str | None = None,
               cost: bool = True, zero_is_none: bool = False) -> Ref | None:
    """Enter a sourced amount with its presentation kind. A missing value has no reference."""
    from services import locale_format
    d = _decimal(value)
    if d is None or not d.is_finite() or (zero_is_none and d == 0):
        return None
    kind = kind or ('cost' if cost else 'money')
    options = {'under': _under_words(LANG)} if kind == 'cost' else {'compact': True} if kind == 'money' and not cost else {}
    shown = locale_format.format_money(kind, d, currency or 'USD', language=LANG, **options)
    return reference(table.add(letter, kind='money', value=d, currency=currency, shown=shown, origin=dict(origin),
                               money_kind=kind))


def _number(v) -> bool:
    return isinstance(v, (int, float, Decimal)) and not isinstance(v, bool)


def mark_fields(obj: Mapping, source: str, table: Table, origin: dict, letter: str | None = None) -> dict:
    """A flat source code builds itself (the board's entry) with its money fields marked, by
    the kinds data/figures.json declares for it. A spend or budget of 0 is nothing recorded: no id (never "$0.00"),
    the field is written as null."""
    kinds = data()['sources'][source]
    letter = letter or {'board': 'b'}[source]
    out = {}
    for key, value in obj.items():
        name, currency = kind_of(kinds.get(key))
        if name in MONEY_KINDS:
            got = mark_money(table, letter, value, currency or 'USD', {**origin, 'field': key}, zero_is_none=True,
                             kind=name)
            out[key] = got                      # None: nothing recorded (no value, or 0)
            continue
        if name is None and _number(value):
            table.undeclared.append(f'{source}.{key}')
        if isinstance(value, Mapping):
            table.undeclared.extend(f'{source}.{key}.{k}' for k, v in value.items()
                                    if _number(v) and kinds.get(k) is None)
        out[key] = (record_ref(table, name, value, {**origin, 'field': key})
                    if name == 'count' and _number(value) else value)
    return out


def _label(by: str | None, key) -> str:
    """A group's key as people read it: a model by the catalog's label, a day or a month in the language's dates, any
    other key as the system writes it."""
    from services import locale_format
    text = str(key or '')
    if by == 'model':
        from services.ai.router import display_name
        return display_name(text)
    try:
        if by == 'day':
            return locale_format.fmt_date(date.fromisoformat(text), language=LANG)
        if by == 'month':
            return locale_format.fmt_month(date.fromisoformat(text + '-01'), language=LANG)
    except ValueError:
        return text
    return text


def record_ref(table, kind, value, origin):
    # Keep measurements separate from money references in calculations and source lists.
    numeric = Decimal(str(value)) if _number(value) else None
    shown = str(value)
    if kind == 'date':
        # a stored day is shown as a person writes it, with the month's name: the same in every date order
        try:
            day = date.fromisoformat(shown[:10])
            shown = f'{day.day} {day:%B} {day.year}' + (f', {shown[11:16]}' if len(shown) > 10 else '')
        except ValueError:
            pass
    return reference(table.add('n', kind=kind, value=numeric, currency=None, shown=shown, origin=origin))


def mark_look(result: Mapping, table: Table, *, snapshot=False) -> dict:
    """A `look` result with every money value written as a reference, by the registry's declared kinds (stores.json
    `envelope_kinds` and the item's `kinds`; never by a field's name). A group result gets `breakdown`: {{g1}}, its
    lines written by code. The origin of each figure: the slip (item, op, period, filter, by, of), the field, the row's
    own keys; a field the item links to its home item has the home's origin."""
    reg = registry()
    item_key = str(result.get('item') or '')
    item = reg['items'].get(item_key) or {}
    kinds = {**(reg.get('envelope_kinds') or {}), **(item.get('kinds') or {})}
    links = item.get('links') or {}
    if not snapshot:
        table.looks += 1
    letter = 'm' if snapshot else 'c'
    n = 0 if snapshot else table.looks
    asked = dict(result.get('asked') or {})
    base = {'source': 'look', 'look': n, 'item': item_key, 'op': result.get('op'),
            **{k: asked[k] for k in ('of', 'period', 'filter', 'by') if k in asked}}
    if result.get('period'):
        base['period'] = result['period']

    def origin(path: str, extra: Mapping) -> dict:
        leaf = path.rsplit('.', 1)[-1]
        link = links.get(leaf)
        if link:
            home = {k: v for k, v in link.items() if k != 'field'}
            return {'source': 'look', 'look': n, **home, 'field': link.get('field', leaf),
                    'via': {'item': item_key, 'field': leaf},
                    **({'row_owner': extra['row_owner']} if 'row_owner' in extra else {})}
        return {**base, 'field': path, **{k: v for k, v in extra.items() if v is not None}}

    def walk(obj, path: str, extra: dict):
        if isinstance(obj, Mapping):
            out = {}
            for k, v in obj.items():
                p = f'{path}.{k}' if path else k
                if k in ('asked', 'limits'):
                    out[k] = v
                    continue
                name, currency = kind_of(kinds.get(k))
                if path in item.get('count_groups', ()) and _number(v):
                    name = 'count'
                if _number(v):
                    if name in MONEY_KINDS:
                        got = mark_money(table, 'c', v, currency or 'USD', origin(p, extra), kind=name)
                        out[k] = got if got is not None else v
                        continue
                    if name == 'count' and 'row_owner' in extra and not extra.get('by') and float(v).is_integer() and v >= 0:
                        # a count of a named row keeps its row's name (S18.339 part 7, as S18.309 does for prices):
                        # it is a figure with the row's owner, so "5 tenders, 3 quotes" is read against the names
                        from services import locale_format
                        out[k] = reference(table.add('c', kind='count', value=Decimal(int(v)), currency=None,
                                                     shown=locale_format.fmt_number(float(v), 0),
                                                     origin=origin(p, extra)))
                        continue
                    if name is None:
                        table.undeclared.append(f'{item_key}:{p}')
                    unit = (item.get('units') or {}).get(k)
                    if isinstance(unit, dict):
                        unit = obj.get(unit['field'])
                    out[k] = (record_ref(table, name, v, origin(p, {**extra, 'unit': unit}))
                              if name in ('count', 'number', 'percent') else v)
                elif (name == 'time' and k != 'as_of' and isinstance(v, str)
                      and re.fullmatch(r'\d{4}-\d\d(?:-\d\d(?:[T ]\d\d:\d\d(?::\d\d(?:\.\d+)?)?)?)?', v)):
                    out[k] = record_ref(table, 'date', v, origin(p, extra))
                elif isinstance(v, list):
                    rows = []
                    for x in v:
                        keys = _row_keys(x, k, asked)
                        owner = _row_owner(x, keys, p, item_key, item)
                        if owner is not None:
                            table.row_owners.add(owner)
                            keys['row_owner'] = owner
                        rows.append(walk(x, p, {**extra, **keys}))
                    out[k] = rows
                    if k == 'groups':
                        out.update(_breakdown(out[k], table, origin(p, extra), asked.get('by')))
                elif isinstance(v, Mapping):
                    out[k] = walk(v, p, {**extra, **({'request': v.get('request')} if k == 'row' else {})})
                elif isinstance(v, str) and name == 'words':
                    # stored words (a stated fact's value, the person's quote): an amount in them is data Kalmex
                    # holds, so it reaches the model only as a reference written by code, with its item and field as
                    # the origin (S18 - FACTS-LIST-FIX M1: the one rule for every amount from stored data)
                    out[k] = mark_words(v, table, letter=letter, escape=True, origin=origin(p, extra),
                                        currency=obj.get('currency'))
                elif isinstance(v, str) and (item.get('fields') or {}).get(k) == 'checked':
                    # a work's own checked answer (the stamped answer text): its amounts become `w` quote ids, the
                    # answer's own characters, so the chat can repeat them by reference (DESIGN Part 8.1; the old
                    # rule of the retired board-item lookup, now the look's: S18 - REGISTRY-SLICE-2)
                    out[k] = mark_words(v, table, letter='w', escape=True, origin=origin(p, extra))
                else:
                    out[k] = v
            return out
        return obj
    return walk(result, '', {})


def _row_keys(row, list_name: str, asked: Mapping) -> dict:
    """What a row of a list is about (its own keys), for its figures' origins."""
    if not isinstance(row, Mapping):
        return {}
    got = {k: row.get(k) for k in ('model', 'part', 'feature', 'at', 'provider') if row.get(k) is not None}
    if list_name == 'groups':
        by = asked.get('by')
        got.update({'by': by, 'key': row.get('key')})
        if by in ('model', 'part', 'feature', 'day', 'month'):
            got[by] = row.get('key')
    return got


def _row_owner(row, keys: dict, path: str, item_key: str, item: dict) -> tuple | None:
    """Read the names from the source row, with its list as the scope of competing names."""
    if not isinstance(row, Mapping):
        return None
    from services.agent.evidence.projection import SUPPORTS
    fields = item.get('fields') or {}
    source_name = fields.get('name') in SUPPORTS or (
        path == 'row.services' and fields.get('services') == 'person')
    label = row.get('name') if source_name else None
    by = keys.get('by')
    if by and keys.get('key') is not None:
        label = _label(by, keys['key'])
    if not isinstance(label, str) or not label.strip() or len(label) > 200:
        return None
    model = keys.get('model')
    is_model = bool(model or row.get('what') == 'ai_model')
    names = (label, str(model)) if model and model != label else (label,)
    aliases = tuple(re.findall(r'[^\W\d_]{2,}', label)[1:]) if is_model else ()
    family = (item_key, path, str(by or ''))
    identity = str(model or label)
    if item_key == 'prices.outside':
        family = (item_key, path, 'model' if is_model else 'service')
        provider = row.get('provider')
        if not is_model and isinstance(provider, str) and provider:
            identity = f'{provider} {label}'
            names = (*names, identity)
    return family, identity.casefold(), names, aliases


def _breakdown(groups: list, table: Table, origin: dict, by) -> dict:
    """A group result's breakdown: one line per group that has a figure, written by code (data/figures.json
    `breakdown_line`); none when no group has a figure."""
    rows, lines = [], []
    line = data()['render']['breakdown_line']
    for g in groups:
        value = g.get('value_usd') if isinstance(g, Mapping) else None
        m = REF.fullmatch(value) if isinstance(value, Ref) else None
        if not m:
            continue
        fig = table.get(m.group(1))
        name = _label(by, g.get('key'))
        rows.append((name, fig.id))
        lines.append(line.format(name=name, figure=fig.shown))
    if not rows:
        return {}
    fig = table.add('g', kind='breakdown', value=None, currency=None, shown='\n'.join(lines),
                    origin={**{k: v for k, v in origin.items() if k != 'field'}, 'field': 'breakdown', 'by': by},
                    rows=tuple(rows))
    return {'breakdown': reference(fig)}


def mark_words(text: str, table: Table, currency: str | None = None, lang: str = LANG, *, letter: str = 'u',
               origin: Mapping | None = None, escape: bool = False, tz: str | None = None, now=None, skip=()) -> str:
    """The amounts of a text as quote ids, in place: "I can spend $5" -> "I can spend {{u1:$5}}". The amount is found
    by the truth check's values reader (reading a source, never binding a sentence); the id renders the text's own
    characters unchanged. The person's own words (`u`, the default) are never read for references. `escape`: the text
    goes into JSON for the model (a work's stamped answer through a look of work.items, `w`): every other '{' of it is escaped
    as `dumps` escapes it, and the result is kept as written there."""
    from services.agent.evidence import values
    text = text or ''
    out, at = [], 0

    def plain(part: str) -> str:
        # the text's own braces can never write a reference (N1): in JSON every '{' is a hole `dumps` writes as the
        # neutral character; in plain text (the person's message, a block) every '{{' pair is the neutral character
        return part.replace('{', _HOLE) if escape else neutral(part)
    # read on the business's own clock when the caller has its snapshot (S18 - BUSINESS-READ: no clock of its own)
    found = values.values_in(
        text, lang, **({'tz': tz} if tz else {}), **({'now': now} if now is not None else {}))
    candidates = [Amount(v.at, v.end, v.amount, v.currency) for v in found
                  if v.kind == 'money' and v.amount is not None]
    norm, where = shown_text(text)
    for amount in amounts(norm, lang)[0]:
        if amount.value is None:
            continue
        start, end = where[amount.at], where[amount.end - 1] + 1
        if not any(v.at < end and start < v.end for v in candidates):
            candidates.append(amount._replace(at=start, end=end))
    if letter == 'u' and not origin:
        # Plain numbers stay plain in the prompt. Keep their provenance for the answer too.
        table.bare_amounts = ()
        if not candidates and not currency and not values._currencies_in(text, lang):
            table.bare_amounts = tuple(v for v in found if v.kind in ('number', 'percent', 'quantity')
                                       and v.amount is not None)
    other = {}
    if origin and origin.get('source') in ('business', 'look'):
        for value in found:
            if value.kind not in ('date', 'quantity', 'percent', 'number') or not any(c.isdigit() for c in value.text):
                continue
            if not origin.get('field') and value.kind in ('number', 'date'):
                continue
            if any(a.at < value.end and value.at < a.end for a in candidates):
                continue
            other[value.at] = value.kind
            candidates.append(Amount(value.at, value.end, value.amount, None))
    for v in sorted(candidates):
        if v.at < at or any(v.at < end and start < v.end for start, end in skip):
            continue
        fig = table.add('n' if v.at in other else letter, kind=other.get(v.at, 'money'),
                        value=Decimal(v.value) if v.value is not None else None,
                        currency=None if v.at in other else v.currency or currency,
                        shown=text[v.at:v.end], origin={**dict(origin or {'source': 'said'}), 'span': [v.at, v.end]},
                        quote=True)
        out += [plain(text[at:v.at]), reference(fig)]
        at = v.end
    out.append(plain(text[at:]))
    return Ref(''.join(out)) if escape else ''.join(out)


# ------------------------------------------------------------------ JSON for the model

def _holes(value):
    if isinstance(value, Ref):
        return str(value)
    if isinstance(value, str):
        return value.replace('{', _HOLE)
    if isinstance(value, Mapping):
        return {(_holes(k) if isinstance(k, str) else k): _holes(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_holes(v) for v in value]
    return value


_BRACES = re.compile(r'\{(?=\{)|(?<=\{)\{')


def neutral(text: str) -> str:
    """Text code did not write, against the reference grammar: every '{' of a '{{' written as the neutral character
    (ESCAPED_BRACE), so no stored or person-written text can write a reference however it is encoded. JSON never has
    '{{' of its own, so its structure is unchanged."""
    return _BRACES.sub(lambda m: ESCAPED_BRACE, str(text or ''))


class Marked(str):
    """A text block whose braces were escaped and whose amounts code then wrote as references: it goes before the model
    as it is."""


def dumps(value, **kw) -> str:
    """JSON of a source for the model: a reference `mark` wrote stays as written; a '{' in any other string is
    written \\u007b, so no title, recalled fact, outside text or tool data can write a reference (attack 12)."""
    return json.dumps(_holes(value), **kw).replace(_HOLE, ESCAPED_BRACE).replace(_HOLE_ASCII, ESCAPED_BRACE_ASCII)


# ------------------------------------------------------------------ the text as the screen shows it

# a line's own marks of markdown (heading, quote, list item) at its start; emphasis, code and strike marks anywhere
_LINE_MARKS = re.compile(r'(?m)^[ \t]*(?:(?:#{1,6}|>)[ \t]*)*(?:(?:[-*+]|\d{1,9}[.)])[ \t]+)?')
_INLINE_MARKS = frozenset('*_`~')
_MINUS_FORMS = frozenset('−➖﹣－˗')       # minus signs that are no dash punctuation (Pd)


def shown_text(text: str) -> tuple[str, list[int]]:
    """`text` as the screen shows it (S18 - FIGURES-F1-FIX2, mechanism 1), so the money reader reads what a person
    reads: markdown's marks removed (heading, quote and list marks at a line's start; emphasis, code and strike marks
    anywhere; a backslash before punctuation), format characters removed (zero-width space, word joiner, soft
    hyphen), every character in its NFKC form (full-width digits, signs and separators) and then folded by the
    confusables table (data/figures.json `confusables`, S18 - FIGURES-F1-FIX3: small capitals, Cyrillic, Greek and
    Lisu look-alikes, minus forms outside NFKC), every space and line break one space, every dash and minus one '-'.
    Returns the text and, for each of its characters, its place in `text`."""
    from services.agent.evidence.currency_forms import fold_letters

    fold = data()['confusables']
    text = str(text or '')
    drop = bytearray(len(text))
    for m in _LINE_MARKS.finditer(text):
        drop[m.start():m.end()] = b'\x01' * (m.end() - m.start())
    out: list[str] = []
    where: list[int] = []
    for i, ch in enumerate(text):
        literal_star = ch == '*' and 0 < i < len(text) - 1 and text[i - 1].isspace() and text[i + 1].isspace()
        if drop[i] or (ch in _INLINE_MARKS and not literal_star) or unicodedata.category(ch) == 'Cf':
            continue
        if ch == '\\' and i + 1 < len(text) and text[i + 1] in string.punctuation:
            continue
        letters = ch if ch.isascii() else fold_letters(unicodedata.normalize('NFKC', ch), LANG)
        for c in letters:
            c = fold.get(c, c)
            if c.isspace() or unicodedata.category(c) == 'Zs':
                c = ' '
            elif unicodedata.category(c) == 'Pd' or c in _MINUS_FORMS:
                c = '-'
            if c == ' ' and out and out[-1] == ' ':
                continue
            out.append(c)
            where.append(i)
    return ''.join(out), where


# ------------------------------------------------------------------ the one money reader

class Amount(NamedTuple):
    at: int
    end: int
    value: Decimal | None       # None: the reader cannot assign one value to the run
    currency: str | None
    words: bool = False


class Number(NamedTuple):
    at: int
    end: int
    glued: bool


class MoneyMark(NamedTuple):
    at: int
    end: int
    currencies: tuple
    minor: bool = False
    factor: Decimal = Decimal(1)


_GROUP_AFTER = re.compile(r"(?:[ ']['’]?\d{3})+(?!\d)")
_ATTACHED_OPERAND = re.compile(r'[-+/]\d')
_TAIL_SIGN = re.compile(r' *([-+±])(?![^\W\d_])')
_NUM = re.compile(r'\d+(?:[.,]\d+)*|(?<![.,])\.\d+')
_SIGN = re.compile(r'[-+±]')
_CLAUSE_END = re.compile(r'(?<!\d)\.|\.(?!\d)|[!?;|]')


def _alternatives(items) -> str:
    return '|'.join(map(re.escape, sorted(items, key=lambda item: (-len(item), item)))) or r'(?!)'


@lru_cache(maxsize=8)
def _money_grammar(lang: str) -> dict:
    from services.agent.evidence import values
    from services.agent.evidence.currency_forms import noun_forms, standard
    from services.agent.evidence.lexicon import words

    g, w = values._grammar(lang), words(lang)
    mw = w.get('money_words') or words('en')['money_words']
    codes = g['upper'] | frozenset(values._currency_data().get('other_codes') or ())
    if lang == 'en':
        codes = codes | standard().keys()
    names = {shown_text(k)[0]: v for k, v in g['names'].items() if k.upper() not in codes}
    names.update({key.lower(): (key,) for key in codes})
    names.update({form: () for key in mw['slang'] for form in noun_forms(key, lang) if form.upper() not in codes})
    minor = frozenset(mw['minor_signs'] + mw['minor_suffixes']) | {
        form for key in mw['minor_units'] for form in noun_forms(key, lang)
    }
    factors = {key: Decimal(value) for key, value in mw['slang_scales'].items()}
    prefixes = frozenset(mw['amount_prefixes'])
    hyphenated = {key + '-' for key in mw['hyphenated_amount_prefixes']}
    symbols = {shown_text(sign)[0]: owners for sign, owners in g['signs'].items()}
    if lang == 'en':
        for code, row in standard().items():
            if row['symbol'] != code:
                symbols.setdefault(shown_text(row['symbol'])[0], (code,))
    marks = symbols.keys() | names.keys() | minor | factors.keys() | prefixes | hyphenated
    ordered_marks = sorted(marks, key=lambda item: (-len(item), item))
    # One piece per mark, in the order of preference (longest first): a sign as written, any other mark in any case;
    # a mark that begins with a letter is read only at a word's start, one that ends with a letter only at a word's
    # end. Two marks whose first characters differ never match at one place, so the pieces are bucketed by first
    # character behind a lookahead: the same matches in the same order, without trying every generated currency form
    # at every place (CHECK-OPTB-FIX3C High 4: the plain alternation, split in hundreds of runs, tripled the reader's
    # time on the fuzz run).
    def piece(key: str, edges: bool = True) -> str:
        p = re.escape(key) if key in symbols else '(?i:' + re.escape(key) + ')'
        return p + r'(?![^\W\d_])' if edges and key[-1].isalpha() else p

    def bucketed(keys, edges: bool = True) -> str:
        buckets: dict[str, list[str]] = {}
        for key in keys:
            buckets.setdefault(key[0].lower(), []).append(piece(key, edges))
        return '|'.join('(?=(?i:' + re.escape(k) + '))(?:' + '|'.join(v) + ')' for k, v in buckets.items()) or '(?!)'

    letter_led = [key for key in ordered_marks if key[0].isalpha()]
    # a letter code inside a joined name ("m_mk537", "ref_usd20") is no currency; "_USD 50_" in italics still is
    mark_tokens = [r'(?<![^\W\d_])(?<![^\W_]_)(?:' + bucketed(letter_led) + ')',
                   '(?:' + bucketed(key for key in ordered_marks if not key[0].isalpha()) + ')']
    compound_marks = ['(?:' + bucketed((key for key in letter_led if key[-1].isalpha()), edges=False) + ')']
    scales = {**{k: Decimal(v) for k, v in w['spelled_scales'].items()},
              **g['scale'], **g['scale_money']}
    scales = {k: v for k, v in scales.items() if k not in factors}
    scale_token = '|'.join([
        '(?i:' + _alternatives(k for k in scales if k not in g['scale_case']) + ')',
        _alternatives(k for k in scales if k in g['scale_case']),
    ])
    number_word = _alternatives(w['spelled_numbers'].keys() | set(mw['number_words']) - factors.keys())
    long_word = _alternatives(w['spelled_scales'].keys() | set(w['spelled_numbers']) | set(mw['number_words']))
    conjunction = _alternatives(mw['number_conjunctions'])
    connector = _alternatives(mw['connectors'])
    article_token = _alternatives(mw['articles'])
    word_start, word_end = r'(?<![^\W\d_])', r'(?![^\W\d_])'
    more_words = r'(?: |-| (?:' + conjunction + r') )(?:' + long_word + ')'
    word_grammar = '(?i:(?:' + number_word + ')(?:' + more_words + ')*)'
    compound_mark = '(?:' + '|'.join(compound_marks) + ')'
    measure_joiner = _alternatives(mw['measure_joiners'])
    exclusions = _alternatives(mw['amount_prefix_exclusions'])
    display = mw['display_resolutions']
    return {
        'symbols': symbols, 'names': names, 'minor': minor, 'factors': factors, 'prefixes': prefixes,
        'homographs': frozenset(mw['name_homographs']),
        'codes': codes, 'code_words': frozenset(mw['code_words']), 'ambiguous_codes': g['after_only'],
        'payment_term': re.compile(r'(?<!\w)(?:' + _alternatives(mw.get('payment_terms', ())) + r')(?!\w|[.,]\d)', re.I),
        'clock_word': re.compile('(?:' + _alternatives((*w.get('am', ()), *w.get('pm', ()))) + r')(?!\w)', re.I),
        'short_minor': frozenset(mw['minor_suffixes']), 'minor_exclusions': frozenset(mw['minor_suffix_exclusions']),
        'units': g['units'], 'measure_context': g['measure_ctx'], 'money_context': g['money_ctx_re'],
        'display': re.compile(r'(?:' + _alternatives(display['forms']) + r') (?:'
                              + _alternatives(display['context']) + r')\b', re.I),
        'scales': scales, 'mark': re.compile(r'(?!\d)(?:' + '|'.join(mark_tokens) + ')'),
        'scale': re.compile(r' ?(?:' + scale_token + r')(?![^\W\d_])'),
        'leading_scale': re.compile(r'(?<![\w])(' + scale_token + r') ?$'),
        'words': re.compile(word_start + word_grammar + word_end),
        'compound': re.compile(r'(?!\d)' + word_start + '(?:(?P<leading>' + compound_mark + ')(?P<after>' + word_grammar
                               + ')|(?P<before>' + word_grammar + ')(?P<trailing>' + compound_mark + '))' + word_end),
        'article': re.compile(r'\b(?:' + article_token + r')\b', re.I),
        'bridge': re.compile(r' *(?:[+±-] *)*(?:(?i:' + connector + r') *(?:[+±-] *)*)?'),
        'connector': re.compile(r'\b(?:' + connector + r')\b', re.I),
        'rate': re.compile(r' (?:' + _alternatives(mw['money_rate_words']) + r')\b', re.I),
        'measure': re.compile(r' (?:' + measure_joiner + r')\b', re.I),
        'prefix_exclusions': re.compile(r' (?:' + exclusions + r')\b', re.I),
        'multiplier_before': re.compile(r'(?<![\w.,])\d+(?:\.\d+)? ?(?:'
                                        + _alternatives(mw['multipliers']) + r') ?$', re.I),
        'multiplier_after': re.compile(r' ?(?:' + _alternatives(mw['multipliers']) + r') ?\d', re.I),
        'percent_after': re.compile(r' ?(?:' + _alternatives(w['percent']) + r')(?![^\W\d_])', re.I),
        'idioms': re.compile(r'(?<!\w)(?:' + _alternatives(mw['idioms']) + r')(?!\w)', re.I),
        'phrases': re.compile(r'(?<!\w)(?:' + _alternatives(mw['money_phrases']) + r')(?!\w)', re.I),
        'edge_width': 2 + max(map(len, marks | scales.keys() | set(w['spelled_numbers']))),
    }


def _read_number(tok: str) -> Decimal | None:
    """Return the value of the written digits, or None for a malformed group."""
    from services.agent.evidence.limits import NUMBER_DIGITS
    if len(tok) > NUMBER_DIGITS * 2:
        return None
    if re.fullmatch(r'\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?', tok):
        return Decimal(tok.replace(',', ''))
    if re.fullmatch(r'\.\d+', tok):
        return Decimal('0' + tok)
    if re.fullmatch(r'\d+,\d{1,2}', tok):
        return Decimal(tok.replace(',', '.'))
    if re.fullmatch(r'\d{1,3}(?:\.\d{3})+,\d+', tok):
        return Decimal(tok.replace('.', '').replace(',', '.'))
    return None


def _marks(text: str, lex: dict, *, candidates: bool = False):
    for match in lex['mark'].finditer(text):
        mark = _money_mark(text, *match.span(), lex)
        if mark is not None and (candidates or not _ordinary_code(match[0], lex)):
            yield mark


def _ordinary_code(raw: str, lex: dict) -> bool:
    return not raw.isupper() and (raw.upper() in lex['ambiguous_codes'] or raw.lower() in lex['code_words'])


def _money_mark(text: str, at: int, end: int, lex: dict) -> MoneyMark | None:
    raw = text[at:end]
    key = raw.lower()
    if raw in lex['symbols']:
        return MoneyMark(at, end, lex['symbols'][raw])
    if raw in lex['minor_exclusions']:
        return None
    if key in lex['minor']:
        clock = lex['clock_word'].match(text, at)
        if clock and clock.end() > end:            # "3 p.m.": the letter opens a time of day, not a unit of money
            return None
        return MoneyMark(at, end, (), minor=True)
    if key in lex['factors']:
        return MoneyMark(at, end, (), factor=lex['factors'][key])
    if key in lex['names']:
        return MoneyMark(at, end, lex['names'][key])
    return MoneyMark(at, end, ())


# one or two words of letters between an amount and a currency's name (its qualifiers)
_QUALIFIED = re.compile(r" +(?:[^\W\d_][^\W\d_'-]*(?:['-][^\W\d_]+)* +){1,2}")


def _attached(text: str, start: int, end: int, mark: MoneyMark, lex: dict,
              article_amount: bool, lead: bool) -> bool:
    key = text[mark.at:mark.end]
    if key.lower() in lex['homographs']:
        past = max(end, mark.end)
        following = text[past:]
        scope = re.split(r'[.!?;|](?!\d)', text[:min(start, mark.at)])[-1]
        scope += re.split(r'[.!?;|](?!\d)', following, maxsplit=1)[0]
        if (following[:1].isspace() and following.strip() and following.lstrip()[:1].isalnum()
                and not lex['rate'].match(following) and not lex['money_context'].search(scope)):
            return False
    if article_amount and (lead or not key[0].isalpha() or key in lex['symbols'] or key.upper() in lex['codes']):
        return False
    if key.lower() in lex['short_minor'] and lead:
        return False
    # "$2,950 in all", "$30 top": an amount that has its sign takes no second currency from an everyday word
    if not lead and _ordinary_code(key, lex) and text[:start].rstrip()[-1:] in lex['symbols']:
        return False
    if key.lower() in lex['prefixes'] and (not lead or lex['prefix_exclusions'].match(text, end)):
        return False
    unit = lex['units'].get(key.lower())
    measure = lex['measure_context'].get(unit)
    if measure:
        before = re.split(r'[.!?;|] *(?=\D|$)', text[:start])[-1]
        after = re.split(r'[.!?;|]', text[max(end, mark.end):], maxsplit=1)[0]
        if not lead and lex['measure'].match(text, mark.end) and not lex['money_context'].search(after):
            return False
        if measure.search(before + after) and not lex['money_context'].search(before + after):
            return False
    gap = text[mark.end:start] if lead else text[end:mark.at]
    if not lead and not article_amount:
        # A fractional amount can carry an article after its connector, as in "half of a dollar".
        article = next(iter(lex['article'].finditer(gap)), None)
        if article and lex['connector'].search(gap[:article.start()]):
            gap = gap[:article.start()] + gap[article.end():]
    if (not lead and not lex['bridge'].fullmatch(gap) and _QUALIFIED.fullmatch(gap) and key[:1].isalpha()
            and key.lower() in lex['names'] and key.lower() not in lex['homographs']):
        # a word or two that qualify a currency's name between the amount and the name ("52 Canadian dollars",
        # "15 Caribbean dollars", "45 Aussie dollars"): any words, never a list of them, so a qualifier no standard
        # name holds is read like one that is (CHECK-OPTB-FIX3C High 3; design review 4, mechanism 2)
        gap = ' '
    if not lex['bridge'].fullmatch(gap):
        return False
    connectors = lex['connector'].findall(gap)
    if not connectors and (_ordinary_code(key, lex) or key.upper() in lex['ambiguous_codes']):
        before = text[:min(start, mark.at)]
        after = text[max(end, mark.end):]
        clause = _CLAUSE_END.split(before)[-1] + ' ' + _CLAUSE_END.split(after, maxsplit=1)[0]
        # A decimal or money context establishes the position even for a common word. In ordinary
        # prose a following noun keeps readings such as "try 2 options" and "3 cop cars" intact.
        if (after.lstrip()[:1].isalpha() and not lex['rate'].match(after)
                and not re.search(r'\d[.,]\d', text[start:end])
                and not (lex['money_context'] and lex['money_context'].search(clause))):
            return False
    # In "5 of $10" the symbol marks 10. An explicit suffix still attaches in "5 in USD per item".
    if not lead and connectors and key in lex['symbols']:
        following = text[mark.end:].lstrip()
        if _NUM.match(following) or lex['words'].match(following):
            return False
    return True


def _attached_marks(text: str, start: int, end: int, scaled_end: int, marks: list[MoneyMark],
                    lex: dict, article: bool):
    before, after = [], []
    bound = start
    for mark in reversed(marks):
        if mark.end <= bound and _attached(text, bound, end, mark, lex, article, lead=True):
            before.append(mark)
            bound = mark.at
    limits = (scaled_end, end) if scaled_end != end else (end,)
    for mark in marks:
        if any(mark.at >= limit and _attached(text, start, limit, mark, lex, article, lead=False)
               for limit in limits):
            # A mark glued to the next number starts that number, as in "$25 of $50".
            if mark.at > end and text[mark.end:mark.end + 1].isdigit():
                continue
            after.append(mark)
            limits = (mark.end,)
    return list(reversed(before)) + after


def _signed_start(text: str, start: int) -> int:
    sign = len(text[:start].rstrip()) - 1
    if sign >= 0 and _SIGN.fullmatch(text[sign]) and (sign == 0 or not text[sign - 1].isalnum()):
        return sign
    return start


def _run_together(text: str, found: list[Amount], numbers: list[Number]) -> list[Amount]:
    """A number beside an amount, or two touching amounts, has no single value."""
    starts = {n.end: n for n in numbers if not n.glued}
    out: list[Amount] = []
    for amount in sorted(found, key=lambda item: (item.at, item.end)):
        n = starts.get(amount.at - 1)
        if n is not None and text[n.end:amount.at] == ' ':
            amount = amount._replace(at=n.at, value=None)
        if out and amount.at <= out[-1].end + 1 and not text[out[-1].end:amount.at].strip():
            prior = out.pop()
            amount = Amount(prior.at, max(prior.end, amount.end), None, prior.currency, prior.words or amount.words)
        out.append(amount)
    return out


def amounts(text: str, lang: str = LANG) -> tuple[list[Amount], list[Number]]:
    """Read normalized money in either order, using the same mark, amount and connector tokens."""
    lex = _money_grammar(lang)
    text = lex['idioms'].sub(lambda match: ' ' * len(match[0]), text or '')
    marks = list(_marks(text, lex, candidates=True))
    found = [Amount(*m.span(), None, None, True) for m in lex['phrases'].finditer(text)]
    numbers = []
    tokens = [(m[0], *m.span(), False, False) for m in _NUM.finditer(text)]
    tokens += [(m[0], *m.span(), True, False) for m in lex['words'].finditer(text)]
    tokens += [(m[0], *m.span(), True, True) for m in lex['article'].finditer(text)]
    for compound in lex['compound'].finditer(text):
        mark_name, word_name = ('leading', 'after') if compound['leading'] else ('trailing', 'before')
        mark = _money_mark(text, *compound.span(mark_name), lex)
        if mark is not None:
            marks.append(mark)
            tokens.append((compound[word_name], *compound.span(word_name), True, False))
    marks = sorted(set(marks))
    for token, start, end, word, article in tokens:
        # An article inside a written amount belongs to the surrounding expression.
        if article and any(a.at <= start < a.end for a in found):
            continue
        scale_word = lex['scale'].match(text, end)
        scaled_end = scale_word.end() if scale_word else end
        touching = _attached_marks(text, start, end, scaled_end, marks, lex, article)
        if len(touching) == 1 and touching[0].end <= start:
            mark = touching[0]
            term = lex['payment_term'].match(text, mark.at)
            if term and term.end() == end == scaled_end:
                touching = []
        if touching and all(mark.minor for mark in touching) and lex['display'].match(text, start):
            touching = []
        if not touching:
            if not word:
                glued = text[start - 1:start].isalpha() or text[end:end + 1].isalpha()
                numbers.append(Number(start, end, glued))
            continue

        at = min(start, touching[0].at)
        last = max(scaled_end, touching[-1].end)
        if any(mark.at < scaled_end and mark.end > end for mark in touching):
            scale_word = None
        at = _signed_start(text, at)
        signs = _SIGN.findall(text[at:start])
        trailing_sign = _TAIL_SIGN.match(text, last)
        if trailing_sign:
            signs.append(trailing_sign[1])
            last = trailing_sign.end()
        leading_scale = lex['leading_scale'].search(text, max(0, at - lex['edge_width']), at)
        if leading_scale:
            at = leading_scale.start()
            scale_word = scale_word or leading_scale
        currency_marks = [mark for mark in touching if mark.factor == 1]
        slang_scales = [mark for mark in touching if mark.factor != 1]
        odd = (len(currency_marks) > 1 or len(slang_scales) > 1 or len(signs) > 1 or '±' in signs
               or leading_scale is not None and scaled_end != end)
        factor = -1 if signs == ['-'] else 1
        mark = (currency_marks or slang_scales)[0]
        if slang_scales:
            factor *= slang_scales[0].factor
        value = None if word else _read_number(token)
        if value is not None:
            scale = scale_word[0].strip() if scale_word else ''
            value *= factor * lex['scales'].get(scale, lex['scales'].get(scale.lower(), 1))
            if mark.minor:
                value /= 100
        mul = lex['multiplier_before'].search(text, max(0, at - 24), at)
        if mul:
            at, odd = mul.start(), True
        group = _GROUP_AFTER.match(text, last)
        if group:
            last, odd = group.end(), True
        if (lex['multiplier_after'].match(text, last) or lex['percent_after'].match(text, last)
                or _ATTACHED_OPERAND.match(text, last)):
            odd = True
        if last < len(text) and (text[last].isalnum() or text[last] in '%‰$'
                                 or text[last] in '.,' and text[last + 1:last + 2].isalnum()):
            odd = True
            while last < len(text) and (text[last].isalnum() or text[last] in '.,%‰$'):
                last += 1
        if at > 0 and (text[at - 1].isalnum() or
                       text[at - 1] in '.,' and at > 1 and text[at - 2].isdigit()):
            odd = True
            while at > 0 and (text[at - 1].isalnum() or text[at - 1] in '.,'):
                at -= 1
        found.append(Amount(at, last, None if odd else value, next(iter(mark.currencies), None), word))
    return _run_together(text, found, numbers), numbers


# ------------------------------------------------------------------ refusal and rendering

@lru_cache(maxsize=1)
def _names() -> re.Pattern:
    """Every name Kalmex's own tables hold that writes a digit ("GPT 6.1 Sol", "Claude Haiku 5.5"): the AI models of
    the catalogue, the services and providers of the price table (services/registry/reads.py `price_names`)."""
    from services.registry import reads
    names = sorted((n for n in reads.price_names() if re.search(r'\d', n) and re.search(r'[^\W\d_]', n)),
                   key=lambda n: (-len(n), n))
    return name_pattern(tuple(names))


@lru_cache(maxsize=128)
def name_pattern(names: tuple[str, ...]) -> re.Pattern:
    ordered = sorted(names, key=lambda name: (-len(name), name))
    return re.compile(r'(?<![\w.])(?:' + '|'.join(map(re.escape, ordered)) + r')(?!\w|[.,]\d)'
                      if ordered else r'(?!)', re.I)


def names_in(text: str) -> list[tuple[int, int]]:
    """Where a text writes one of Kalmex's own names: a number inside one is part of the name, no figure."""
    return [m.span() for m in _names().finditer(text or '')]


def has_amount(text: str) -> bool:
    """Does the money reader find an amount in a text, outside Kalmex's own names?"""
    norm, where = shown_text(text)
    names = names_in(text)
    return any(not any(a <= where[x.at] and where[x.end - 1] < b for a, b in names) for x in amounts(norm)[0])


class Rendered(NamedTuple):
    text: str                       # the unit as it is shown: every reference written by code
    written: tuple = ()             # where code wrote in it, (start, end) each: the other checks skip it
    missing: tuple = ()             # a broken reference: (code, as the model wrote it) each
    general: tuple = ()             # where a labelled general figure stands, (start, end) each
    claims: tuple = ()              # a refused sum of the person's own amounts, (start, end, as written) each: the
                                    # answer check lets it stand or leaves it out (truth/ladder.py read_unit)


_AMOUNT = re.compile(r'\d[\d,]*(?:\.\d+)?')


def _amount(text: str) -> Decimal | None:
    m = _AMOUNT.search(text or '')
    return Decimal(m.group(0).replace(',', '')) if m else None


def _hint_ok(hint: str, shown: str) -> bool:
    if hint.strip() == shown:
        return True
    a, b = _amount(hint), _amount(shown)
    return a is not None and b is not None and a == b


def _one_fact(figs: list) -> bool:
    """Do two terms of one expression name one fact: the same id, or one fact through the registry's links
    (`fact(origin)`, the cap's month spend and the charges' month total)? (S18 - FIGURES-F1-FIX, M2)"""
    if len({f.id for f in figs}) < len(figs):
        return True
    facts = [json.dumps(fact(f.origin), sort_keys=True, default=str) for f in figs if fact(f.origin)]
    return len(set(facts)) < len(facts)


_ROW_KEYS = ('request', 'model', 'part', 'feature', 'provider', 'day', 'month', 'at')


@lru_cache(maxsize=1)
def _periods_apart() -> frozenset:
    return frozenset(frozenset(pair) for pair in data()['periods_apart'])


def _selector(f: Mapping) -> dict:
    """Which rows of its item a figure covers, as far as its origin says: the slip's filter, a row's own keys (the
    request, the model, the part ...) and a group's key."""
    sel = {str(k): str(v).casefold() for k, v in f['filter'].items()} if isinstance(f.get('filter'), Mapping) else {}
    sel.update({k: str(f[k]).casefold() for k in _ROW_KEYS if f.get(k) is not None})
    if f.get('by') and f.get('key') is not None:
        sel[str(f['by'])] = str(f['key']).casefold()
    return sel


def _store(f: Figure) -> str | None:
    """Where a figure's charges live, as far as code can prove: its registry item (one fact through the registry's
    links), or the person's or the business block's own text (a quote of its span). None: no registry item (the
    board's spend, a work's budget and spend, a work answer's amounts), so code cannot say what it shares."""
    origin = f.origin or {}
    item = fact(origin).get('item')
    if item:
        return 'item:' + str(item)
    if origin.get('source') in ('said', 'business'):
        return f"{origin['source']}:{origin.get('span')}"
    return None


@lru_cache(maxsize=1)
def _periods_within() -> frozenset:
    return frozenset(tuple(pair) for pair in data()['periods_within'])


def _apart(a: Figure, b: Figure) -> bool:
    """Can code prove that two figures share no charge (amendment 2: proven separate terms only)? Yes when the registry
    shows them disjoint: two stores (two items with no link, the person's text and an item), two periods that never
    overlap whatever the day is (data/figures.json `periods_apart`), or rows their origins keep apart (a key both name
    with different values; a value that contains the other, "sonnet" and "claude-sonnet-5-5", keeps nothing apart).
    A term with no store, or a containment code cannot decide, is no proof."""
    sa_, sb_ = _store(a), _store(b)
    if sa_ is None or sb_ is None:
        return False                      # a term with no registry store: nothing proves it apart (CHECK-FIX3 M1)
    if sa_ != sb_:
        return True
    fa, fb = fact(a.origin), fact(b.origin)
    pa, pb = fa.get('period'), fb.get('period')
    if pa and pb and pa != pb and frozenset((pa, pb)) in _periods_apart():
        return True
    sa, sb = _selector(fa), _selector(fb)
    return any(sa[k] not in sb[k] and sb[k] not in sa[k] for k in set(sa) & set(sb))


def _inside(part: Figure, whole: Figure) -> bool:
    """Is `part` proven inside `whole`: one registry item, its period the whole's or one the whole's contains
    (data/figures.json `periods_within`), and every row key of the whole's also the part's, with the same value
    (the month's total and its Sonnet row, this month and today)?"""
    s = _store(part)
    if s is None or not s.startswith('item:') or s != _store(whole):
        return False
    fp, fw = fact(part.origin), fact(whole.origin)
    pp, pw = fp.get('period'), fw.get('period')
    if pp != pw and (pp, pw) not in _periods_within():
        return False
    sp, sw = _selector(fp), _selector(fw)
    return all(k in sp and sp[k] == v for k, v in sw.items())


def _separate(figs: list, ops: list) -> bool:
    """May these terms be summed or subtracted (amendment 2)? Every two terms proven apart; a difference of two terms
    also when the second is proven inside the first (a whole minus its part is a true rest)."""
    if ops == ['-'] and len(figs) == 2 and _inside(figs[1], figs[0]):
        return True
    return all(_apart(a, b) for i, a in enumerate(figs) for b in figs[i + 1:])


def compute(figs: list, ops: list) -> tuple[str | None, str | None]:
    """A sum, a difference or a share of table figures (Part 6): (shown, None) or (None, 'not_computable'). Refused:
    an operand that is no amount, mixed currencies, two terms that are one fact (a fact counted twice), a sum or a
    difference of terms not proven separate (`_separate`: a whole and one of its own rows summed, nested or
    overlapping periods, a term with no registry store), a negative difference and a share over 100% (the comparison
    the wrong way round: a share is a part of its whole), a share of zero. A whole minus a part proven inside it is a
    true rest and stands. A sum with a quote of the person's or the business block's words (`u`, `m`: data/figures.json
    `no_sum`) is refused, since code cannot prove what such an amount already holds; a difference of a quoted limit
    minus a registry figure stands (design review 3)."""
    if any(f.kind != 'money' or f.value is None for f in figs):
        return None, 'not_computable'
    if len({(f.currency or '').upper() for f in figs}) > 1:
        return None, 'not_computable'
    if _one_fact(figs):
        return None, 'not_computable'
    if '+' in ops and any(f.id[:1] in data()['no_sum'] for f in figs):
        return None, 'not_computable'           # a quoted amount in a sum: code cannot prove what it already holds
    if ('+' in ops or '-' in ops) and not _separate(figs, ops):
        return None, 'not_computable'
    if '/' in ops:
        if ops != ['/'] or figs[1].value == 0:
            return None, 'not_computable'
        if figs[0].value > figs[1].value:
            return None, 'not_computable'       # over 100%: the part and the whole are the wrong way round
        return show_share(figs[0].value / figs[1].value * 100), None
    value = figs[0].value
    for op, f in zip(ops, figs[1:]):
        value = value + f.value if op == '+' else value - f.value
    if '-' in ops and value < 0:
        return None, 'not_computable'           # the comparison is the wrong way round
    currency = figs[0].currency or 'USD'
    from services import locale_format
    return locale_format.format_money('worked', value, currency, language=LANG), None


EMPTY = Table('empty')          # no figures: every reference to it is unknown


_CLAIM = re.compile(r'[\s\d.+*/()-]+')


def _own_sum(expression: str, table: Table) -> str | None:
    """What an expression over the person's own amounts (and results `calculate` gave) comes to, when it is no whole
    reference or `compute` refuses it (it cannot prove what a quoted amount already holds): "2 hours at $25" written
    `{{u_a+u_a}}` or `{{u_a*2}}`, an invoice's total. It proves nothing: it is read like an amount the model typed, and
    the answer check repeats it from the figures beside it (truth/ladder.py `worked_beside`) or leaves it out."""
    from services.agent import calculator
    figs = [table.get(i) for i in ID.findall(expression)]
    if not figs or any(f is None or f.kind != 'money' or f.value is None or (f.origin or {}).get('source') not in (
            'said', 'calculate') for f in figs) or len({(f.currency or '').upper() for f in figs}) > 1:
        return None
    if not _CLAIM.fullmatch(ID.sub(' ', expression)) or len(expression) > 200:
        return None
    try:
        got = calculator.calculate(ID.sub(lambda m: f'({table.get(m[0]).value})', expression))
        value = Decimal(str(got['result']))
    except Exception:  # noqa: BLE001 - an expression the calculator does not read claims nothing
        return None
    from services import locale_format
    return locale_format.format_money('worked', value, figs[0].currency or 'USD', language=LANG) if value >= 0 else None


def one_amount(raw: str) -> bool:
    """Whether a worked reference holds one figure, only multiplied or divided by plain numbers ("{{u_a/7}}")."""
    return len(ID.findall(raw)) == 1 and not re.search(r'[+-]', ID.sub(' ', raw))


def missing_words() -> str:
    from services.brain.words import words
    return words(MISSING_KEY)


def render(unit: str, table: Table | None, lang: str = LANG) -> Rendered:
    """One unit as shown (Part 5.1, Part 7): every reference written in place by code, a labelled general figure as
    typed, and a reference that cannot be written replaced by the visible words for a figure that is missing. A sum
    it works out is kept on the table (`sums`): the answer may repeat it. No read, no model."""
    table = table if table is not None else EMPTY
    unit = unit or ''
    missing: list[tuple] = []

    typed: set = set()                                      # where a refused sum stands as the model's own claim
    claims: list[tuple] = []

    mismatched = set()

    def written(m) -> str | None:
        ids, ops = OPS.split(re.sub(r'\s+', '', m.group(1))), OPS.findall(m.group(1))
        figs, hint, code = [table.get(i) for i in ids], m.group(2), None
        if any(f is None for f in figs):
            code = 'unknown_reference'
        elif m.start() in mismatched:
            code = 'wrong_row'
        elif len(figs) == 1:
            shown = figs[0].shown
        else:
            shown, code = compute(figs, ops)
            own = _own_sum(m.group(1), table) if code == 'not_computable' and hint is None else None
            if own is not None:
                typed.add(m.start())
                return own
            if code is None and shown not in table.sums:
                table.sums.append(shown)
        if code is None and hint is not None and figs[0].kind != 'breakdown' and not _hint_ok(hint, shown):
            code = 'reference_mismatch'
        if code is None:
            return shown
        missing.append((code, m.group(0)))
        return None
    tokens = [(m, 'ref') for m in REF.finditer(unit)] + [(m, 'general') for m in GENERAL.finditer(unit)]
    free = list(unit)
    for m, _ in tokens:
        free[m.start():m.end()] = ' ' * (m.end() - m.start())
    free = ''.join(free)
    if table.row_owners and any(kind == 'ref' for _, kind in tokens):
        from services.agent.evidence.origins import wrong_rows
        mismatched = wrong_rows(unit, free, tokens, table)
    tokens += [(m, 'malformed_reference') for m in SHAPED.finditer(free)]
    tokens += [(m, 'raw_reference') for m in _raw_ids(free, table)]
    parts: list[str] = []
    spans: dict[bool, list] = {False: [], True: []}        # by "a general figure"
    at = pos = 0
    for m, kind in sorted(tokens, key=lambda t: t[0].start()):
        if m.start() < at:
            continue
        if kind == 'ref':
            shown = written(m)
        else:
            shown = m.group(1) if kind == 'general' else None
            if kind == 'malformed_reference' and m.group(0).startswith('{{') and m.group(0).endswith('}}'):
                shown = _own_sum(m.group(0)[2:-2].strip(), table)
                if shown is not None:
                    typed.add(m.start())
            if shown is None:
                missing.append((kind, m.group(0)))
        shown = missing_words() if shown is None else shown
        parts += [unit[at:m.start()], shown]
        pos += m.start() - at
        if m.start() in typed:
            claims.append((pos, pos + len(shown), m.group(0)))
        else:
            spans[kind == 'general'].append((pos, pos + len(shown)))
        pos, at = pos + len(shown), m.end()
    parts.append(unit[at:])
    return Rendered(''.join(parts), tuple(spans[False]), tuple(missing), tuple(spans[True]), tuple(claims))


def _raw_ids(text: str, table: Table) -> list:
    """Where `text` writes an id of `table` outside a reference (DESIGN-N1, L7): an exact match of an id's key, in any
    case, format characters (zero-width) between its characters or not. A key is HMAC output, so honest words never
    hold one."""
    if not table.figures or not text:
        return []
    gap = r'[\u00ad\u200b-\u200f\u2060-\u2064\ufeff]*'
    keys = '|'.join(gap.join(map(re.escape, fid[2:])) for fid in sorted(table.figures, key=len, reverse=True))
    return list(re.finditer(r'(?<![a-z0-9])(?:[a-z]' + gap + '_' + gap + ')?(?:' + keys + r')(?![a-z0-9])', text, re.I))


def open_reference(text: str, end: int) -> bool:
    """Is position `end` inside a reference that began before it and is not closed yet (the cutter never cuts
    there)? Only a reference-shaped opener counts (other braces are text, ruling L2); an opener whose next characters
    are not written yet is taken as one."""
    o = text.rfind('{{', 0, end)
    if o < 0 or text.find('}}', o + 2, end) >= 0:
        return False
    return bool(OPENER.match(text, o, end)) or not text[o + 2:end].strip()


def cut(text: str, limit: int, lang: str = LANG) -> str:
    """`text` cut to at most `limit` characters (S18 - FIGURES-F1-FIX, L5): only at a word boundary (white space)
    outside any amount or reference, so a cut never shows a part of an amount ("$1,234" never becomes "$1,2"); with
    no such boundary, before the amount the limit falls in."""
    text = str(text or '')
    if len(text) <= limit:
        return text
    window = text[:limit + 64]
    norm, where = shown_text(window)
    spans = [(where[a.at], where[a.end - 1] + 1) for a in amounts(norm, lang)[0]]
    spans += [m.span() for m in REF.finditer(window)]

    def inside(i: int) -> bool:
        return any(a < i < b for a, b in spans)
    for i in range(limit, 0, -1):
        if text[i].isspace() and not inside(i):
            return text[:i].rstrip()
    covering = [a for a, b in spans if a < limit < b]
    return text[:min(covering)] if covering else text[:limit]


__all__ = ['Table', 'Figure', 'Ref', 'Rendered', 'REF', 'ID', 'chat_scope', 'mark_money', 'mark_fields',
           'mark_look', 'mark_words', 'dumps', 'render', 'shown_text', 'amounts', 'compute', 'fact', 'names_in',
           'open_reference', 'cut', 'show_cost', 'show_money', 'show_share', 'data', 'kind_of', 'KINDS']
