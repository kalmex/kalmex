"""Values, not text (CONTRACT 6.1, B2 part A): the figures of a reply read as typed values and compared by value.

    from services.agent.evidence import values
    found = values.values_in('The game is at 9:00 PM UTC, 23:00 on your clock.', 'en', tz)
    ok = values.given(v, values.sources_of(texts, 'en', tz), tz)     # is it one of the figures given?
    found = values.reply_values(written, sentence, 'en', tz)     # one unit of a reply, read with what came before it

How a text is read:
  1. Every value is read with its span over the whole text and typed before anything is compared: a time, a date or
     a date range, money, a percent, a unit quantity (every duration unit too: minutes to years, business days; a
     duration written in parts is one: "2 hours 45 minutes"), a year, a season label ("2025-26"), a decade ("the
     1990s"), an identifier ("order #10023", "gate B42", "INV-1043", "4471-22"), a version, a street number, a
     phone number (its digits), an ordinal, a ratio or score ("3:1", "92 out of 100", odds "5 to 1"), a plain number
     (a count or a decimal, with its approximate or bound word), or no figure (a link, an e-mail address, a list
     item's number, an idiom such as "24/7").
  2. The parts of a moment are bound before it is judged: a time of day, the date or weekday and the zone written
     with it in the same unit are one moment. A time with no zone of its own is read in the zone the reply's context
     states (the last zone named before it in what the person reads, else in the person's question) and on the
     business's clock. An ambiguous zone word of the reply is read as the sources read the same word, else on the
     business's clock (zones.resolve).

The sources are read once per request into typed values (`sources_of`): a tool result's JSON field by field (the field
name types the value: "attendees" is a count, "transit_days" a duration in days, "amount" beside "currency" money,
"number" of an invoice an identifier; a list gives its length), web text, the person's message and the business block by
their words. A zone word in a source is read from the source's own context: the places it names, its other zone words,
the country of its web address; never from the business's zone. When none decides, every candidate is kept.

A reply value is compared only with source values of its own kind (`_equal`): a time of day never with a count, a
count never with a year, money never with a figure of another currency. It is given when one of them equals it at the
precision it is written with (`given`). Whose figure it is, is not asked: code cannot read that from a
sentence, and every rule that tried held correct answers.

The kinds and their rules:
  time      the same instant: the same hour and minute in the reply's zone, and, when a date or weekday is bound,
            the same local date and weekday. A source time without a zone is read in the zones its own text names,
            else on the business's clock; without a date only the time of day is compared and the reply's date is
            judged as a date. A source's plain numbers are hours only next to an hours word ("open 8-16").
  date      the same day; a weekday must match its date; "today", "tomorrow", "next Sunday" on the business's clock;
            "Thursday the 19th" is one date. A date range holds every day inside it; a reply range needs both ends.
  year      a year a source names, or this year on the business's clock. A season label equals a source season;
            with no season in the sources, one of its years. A decade holds a source year inside it.
  number    1,500 = 1500 = 1.5k = 1.5 thousand. A figure with a scale word, an approximate word or at least two
            significant digits equals a source figure rounded to the last digit written ("about 40" holds 41, never
            12); "nearly" also says not above, "just over" not below. A comparison holds what it compares:
            "over 400,000" and "under 500,000" hold 474,530 within the place of their leading digit. A limit ("up to
            52", "max 25") is a figure of its own: only a source that states that figure gives it, never a smaller
            one. A source bound holds the same figure only. A whole number may be the count of the found items the sources list.
  money     amount and currency: the sign, the code and the name are one (the defaults table, data/currencies.json,
            data/<lang>.json). A source number is money only by its field or words ("amount", "price"); a bare one
            in a record that names its currency supports an amount in it.
  percent   15% = 15 percent = 0.15 when the source writes it as a share.
  quantity  the same quantity in the same dimension by exact factors, compared at the precision written. A word that
            is both a unit and a currency ("pounds") is a unit when its sentence speaks of what it measures.
  id, version, address, phone
            the same string as a source writes it (separators aside).
  ordinal, ratio   no claim on their own.

Anything else worked out (a sum, a difference, a share, another currency) is given only by the result of a
calculation of the same request (`worked`). Every word that depends on a language is data (`data/<lang>.json`); this module names no zone, currency, place or language word of its own.
Deterministic, no model call; a source text is read once and kept.
"""
from __future__ import annotations

import functools
import json
import math
import re
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time as dtime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext

from services.agent.evidence import limits

from services.agent.evidence import sentences as sentences_mod
from services.agent.evidence import zones as zones_mod
from services.agent.evidence.lexicon import alt as _alt, alt_grouped as _alt_grouped
from services.agent.evidence.lexicon import currencies as _currency_data
from services.agent.evidence.lexicon import has_words, words

UTC = zones_mod.UTC

# exact factors to one base unit per dimension (physics, not language: the words for them are data)
UNITS = {
    'mm': ('length', Decimal('0.001')), 'cm': ('length', Decimal('0.01')), 'm': ('length', Decimal(1)),
    'km': ('length', Decimal(1000)), 'mi': ('length', Decimal('1609.344')), 'ft': ('length', Decimal('0.3048')),
    'inch': ('length', Decimal('0.0254')), 'yd': ('length', Decimal('0.9144')),
    'mg': ('mass', Decimal('0.001')), 'g': ('mass', Decimal(1)), 'kg': ('mass', Decimal(1000)),
    't': ('mass', Decimal(1000000)), 'lb': ('mass', Decimal('453.59237')), 'oz': ('mass', Decimal('28.349523125')),
    'ms': ('duration', Decimal('0.001')), 's': ('duration', Decimal(1)), 'min': ('duration', Decimal(60)), 'h': ('duration', Decimal(3600)),
    'day': ('duration', Decimal(86400)), 'week': ('duration', Decimal(604800)),
    'bday': ('business_duration', Decimal(1)),                  # business days: no fixed number of days
    'month': ('calendar_duration', Decimal(1)), 'year': ('calendar_duration', Decimal(12)),
    'ml': ('volume', Decimal('0.001')), 'l': ('volume', Decimal(1)),
    'm2': ('area', Decimal(1)), 'km2': ('area', Decimal(1000000)), 'ha': ('area', Decimal(10000)),
    'acre': ('area', Decimal('4046.8564224')), 'dunam': ('area', Decimal(1000)), 'sqft': ('area', Decimal('0.09290304')),
    'W': ('power', Decimal(1)), 'kW': ('power', Decimal(1000)), 'MW': ('power', Decimal(1000000)),
    'GW': ('power', Decimal(1000000000)),
    'Wh': ('energy', Decimal(1)), 'kWh': ('energy', Decimal(1000)), 'MWh': ('energy', Decimal(1000000)),
    'GWh': ('energy', Decimal(1000000000)),
    'kmh': ('speed', Decimal(1000) / Decimal(3600)), 'mph': ('speed', Decimal('1609.344') / Decimal(3600)),
    'C': ('temperature', Decimal(1)), 'F': ('temperature', Decimal(5) / Decimal(9)),
}
UNIT_OFFSET = {'F': Decimal(-32) * Decimal(5) / Decimal(9)}      # temperature: base = value * factor + offset
YEARS = (1900, 2100)        # a four-digit whole number in this range, written without separators, is a year
KINDS = ('time', 'date', 'number', 'money', 'percent', 'quantity', 'year', 'season', 'decade', 'id', 'version',
         'address', 'phone', 'ordinal', 'ratio')
DURATIONS = frozenset({'duration', 'business_duration', 'calendar_duration'})
_DASH = r'(?:-|\u2013|\u2014)'


@dataclass(frozen=True)
class Value:
    kind: str                               # one of KINDS
    text: str                               # as written
    at: int                                 # where it starts in the text
    end: int = 0                            # where it ends
    amount: Decimal | None = None           # number, money, percent (as written: 15 for 15%), quantity, year, ordinal
    step: Decimal | None = None             # the last digit written, in the same unit (1.5k: 100)
    sig: int = 0                            # significant digits written
    scaled: bool = False                    # written with a scale word or letter (1.5k, 290 thousand)
    approx: str = ''                        # '', 'about', 'below' (nearly), 'above' (just over), 'over', 'under', 'limit'
    currency: str | None = None
    currencies: tuple = ()                  # money: every currency a shared name may be (the business's first)
    unit: str | None = None
    hour: int | None = None
    minute: int | None = None
    zone: str | None = None                 # a time: the zone key written or bound ('UTC', an IANA name, 'UTC+hh:mm')
    zones: tuple = ()                       # a time: every zone the written word may name (zones.resolve narrows)
    zone_pref: str | None = None            # the language file's own reading of an ambiguous zone word
    context: tuple = ()                     # a time with no zone: the zones the reply's context states
    year: int | None = None
    month: int | None = None
    day: int | None = None
    weekday: int | None = None              # 0 Monday
    options: tuple = ()                     # the dates a numeric date may be (day first, month first)
    days: tuple = ()                        # a date range: every (year?, month, day) in it, both ends included
    date_at: tuple | None = None            # a time: the (year?, month, day) bound to it
    dates_at: tuple = ()                    # a time: each reading of its date, when it has two (`options`)
    weekday_at: int | None = None           # a time: the weekday bound to it
    bound: bool = False                     # a date that is part of a moment (judged with its time)
    whole: bool = False                     # a bare whole number (a count when small)
    token: str = ''                         # id, version, address: the digits as written
    years: tuple = ()                       # a season label: its years
    relative: bool = False                  # a date written as "today", "tomorrow", "next Sunday"
    weekdays: tuple = ()                    # a range of weekdays ("Sun-Thu"): every weekday in it, in order
    hours: tuple = ()                       # a time written "4:25" with no am or pm, or a bare number that may be an hour
                                            # ("at 9"): both hours it may be
    ahead: bool = False                     # a duration written as "in 16 days": the day it reaches from today
    ratio: tuple = ()                       # a ratio or score ("3:1", "92 out of 100"): (a, b)
    span_years: tuple = ()                  # a decade ("the 1990s"): its first and last year
    claim: str = ''                         # id: 'record' (order, invoice, gate), 'sequence' (step 2), 'code' (B42)
    typed: bool = False                     # a source value that IS a tool field's number (its name typed it)
    text_zones: frozenset = frozenset()     # a source time: the zones its own text names (read in them)
    excluded: tuple = ()                    # a time: the weekdays an exclusion takes out of it ("closed on
                                            # Saturday"); a weekday date: its own weekday when it is under one


# ------------------------------------------------------------------ the language's words

_WARMED: set = set()


def warm(lang: str = 'en') -> None:
    """Build the reader's tables once per process in a background thread, beside the zone tables (zones.warm): the
    value grammar, which holds every generated currency form since FIGURES-F1 mechanism 2, and the money reader's own
    grammar. The first reply of a process then does not spend its unit budget (limits.UNIT_MS) compiling them."""
    zones_mod.warm(lang)
    if lang in _WARMED:
        return
    _WARMED.add(lang)
    import threading

    def build():
        try:
            _grammar(lang)
            from services.agent import figures
            figures._money_grammar(lang)
        except Exception:  # noqa: BLE001 - a table that cannot be built now is built when it is first needed
            pass
    threading.Thread(target=build, name='truth-value-tables', daemon=True).start()


@functools.lru_cache(maxsize=8)
def _grammar(lang: str) -> dict:
    w = words(lang)
    from services.locale_defaults import CURRENCIES, SIGN_OWNER
    data = _currency_data()
    months = {name.lower(): i + 1 for i, names in enumerate(w['months']) for name in names}
    weekdays = {name.lower(): i for i, names in enumerate(w['weekdays']) for name in names}
    full_weekdays = {names[0].lower(): i for i, names in enumerate(w['weekdays'])}
    # currencies: sign -> candidates (the owner first); word (lower) -> candidates; codes read only in upper case
    signs: dict[str, tuple] = {}
    names: dict[str, tuple] = {}
    upper: set[str] = set()
    for code, info in CURRENCIES.items():
        sign = info.get('sign') or ''
        if sign and SIGN_OWNER.get(sign, code) == code:
            signs[sign] = (code,)
        for a in info.get('aliases', ()):
            names[str(a).lower()] = (code,)
        for n in (info.get('names', {}).get(lang) or info.get('names', {}).get('en') or ()):
            names[str(n).lower()] = (code,)
        names[code.lower()] = (code,)
        upper.add(code)
    for sign, owner in SIGN_OWNER.items():
        signs[sign] = (owner,)
    for sign, code in (data.get('signs') or {}).items():
        signs.setdefault(sign, (code,))
    for sign, codes in (data.get('shared_signs') or {}).items():
        first = signs.get(sign, ())
        signs[sign] = tuple(dict.fromkeys([*first, *codes]))
    after_only = set(data.get('after_only') or ())
    for code in data.get('codes') or ():
        names.setdefault(code.lower(), (code,))
        upper.add(code)
    from services.agent.evidence.currency_forms import names as currency_names
    for name, codes in currency_names(lang).items():
        names.setdefault(name, codes)
    unit_words = {}
    for key, unit_names in w['units'].items():
        for n in unit_names:
            unit_words[n] = key
    group = w['number']['group']
    dec = re.escape(w['number']['decimal'])
    fdec = re.escape(w['number'].get('foreign_decimal') or '')
    num = r'\d{1,3}(?:[' + re.escape(group) + r' \u00a0\u202f]\d{3})+|\d+'
    head = r'(?<![\w.,\u00a0\u202f/])(?<![A-Za-z]-)'
    tail = r'(?P<glue>(?=[^\W\d_]|[\u00b0\u00b2]))?(?![\d_]|' + dec + r'\d)'
    plain = r'(?P<w>' + num + r')(?:' + dec + r'(?P<f>\d+))?'
    foreign = (r'(?P<fw>\d+)' + fdec + r'(?P<ff>\d{1,2})(?!\d|' + fdec + r'\d)|') if fdec else ''
    sentence_words = w.get('sentences') or {}
    return {
        'w': w, 'months': months, 'weekdays': weekdays, 'full_weekdays': full_weekdays,
        'signs': signs, 'names': names, 'upper': frozenset(upper), 'after_only': frozenset(after_only),
        'units': unit_words, 'scale': {k: Decimal(v) for k, v in w['scale'].items()},
        'scale_money': {k: Decimal(v) for k, v in w['scale_with_money'].items()},
        'scale_case': frozenset(w.get('scale_case_sensitive') or ()),
        'number': re.compile(head + '(?:' + plain + ')' + tail),
        'number_source': re.compile(head + '(?:' + foreign + plain + ')' + tail),
        'month_re': _alt(months), 'weekday_re': _alt(weekdays), 'full_weekday_re': _alt(full_weekdays),
        # a weekday: its full name in any case, or its short name capitalised ("Sun", never "sun")
        'weekday_any_re': '(?i:' + _alt(full_weekdays) + ')|' + _alt(n.capitalize() for n in weekdays
                                                                    if n not in full_weekdays),
        'suffix_re': _alt(w['ordinal_suffixes']), 'of_re': _alt(w['date_of']),
        'am_re': _alt(w['am']), 'pm_re': _alt(w['pm']),
        'noon_re': _alt(w['noon']), 'midnight_re': _alt(w['midnight']),
        'lead_re': _alt(w.get('weekday_lead') or ()),
        'joiners_re': _alt(w.get('range_joiners') or ()),
        'approx_re': _ends_with(w['approximate']), 'below_re': _ends_with(w.get('approximate_below') or ()),
        'above_re': _ends_with(w.get('approximate_above') or ()),
        'lower_re': _ends_with(w['lower_bound']), 'upper_re': _ends_with(w['upper_bound']),
        'limit_re': _ends_with(w.get('limit') or ()),
        'percent_re': _alt(w['percent']),
        'relative': {k.lower(): int(v) for k, v in w['relative_days'].items()},
        'next_re': _alt(w['next_words']),
        'idioms_re': re.compile(r'(?<![\w/])(?:' + _alt(w.get('idioms') or ()) + r')(?![\w/])', re.I)
        if w.get('idioms') else None,
        'id_re': re.compile(r'(?:(?<![\w#])(?P<hash>#)\s?|(?<![\w])(?P<word>' + _alt(
            x for x in w.get('identifier_words') or () if x != '#') + r')\s?(?:#|:)?\s?)'
            r'(?P<tok>(?:[A-Za-z]{1,4}-?)?\d[\d-]*\d(?:[A-Z](?![a-z]))?|(?:[A-Za-z]{1,4}-?)?\d(?:[A-Z](?![a-z]))?)'
            r'(?![\w]|[.,]\d)', re.I)
        if w.get('identifier_words') else None,
        'sequence': frozenset(str(x).lower() for x in w.get('sequence_words') or ()),
        # a code of letters and digits that no identifier word introduces ("B42", "12B"); scale letters excluded
        'code_re': re.compile(r'(?<![\w$\u20ac\u00a3-])((?=[A-Z0-9-]*\d)(?=[A-Z0-9-]*[A-Z])[A-Z0-9]+(?:-[A-Z0-9]+)*)'
                              r'(?![\w-]|[.,]\d)'),
        'dash_id_re': re.compile(r'(?<![\w./:-])(\d{2,})((?:-\d{2,})+)(?![\w/:-]|\.\d)'),
        'version_re': re.compile(r'(?:(?<![\w])(?:' + _alt(w.get('version_words') or ()) + r')\s?)'
                                 r'(\d+(?:\.\d+)+)(?![\w]|\.\d)', re.I) if w.get('version_words') else None,
        'ratio_any_re': re.compile(r'(?<![\w.,])(\d+(?:\.\d+)?)\s+(?:' + _alt(w.get('ratio_any') or ()) +
                                   r')\s+(\d+(?:\.\d+)?)(?![\w]|[.,]\d)', re.I) if w.get('ratio_any') else None,
        'ratio_down_re': re.compile(r'(?<![\w.,])(\d+)\s+(?:' + _alt(w.get('ratio_descending') or ()) +
                                    r')\s+(\d+)(?![\w]|[.,]\d|\s*[^\W\d_])', re.I) if w.get('ratio_descending') else None,
        'decade_re': re.compile(r'(?<![\w])((?:1[89]|20)\d0)(?:' + _alt(w.get('decade_suffixes') or ('s',)) +
                                r')(?![\w])'),
        'hours_re': re.compile(r'(?<![\w])(?:' + _alt(w.get('hours_words') or ()) + r')(?![\w])', re.I)
        if w.get('hours_words') else None,
        'hour_lead_re': re.compile(r'(?<![\w])(?:' + _alt(w.get('hour_lead') or ()) + r')\s$', re.I)
        if w.get('hour_lead') else None,
        'measure_ctx': {u: re.compile(r'(?<![\w])(?:' + _alt(ws) + r')(?![\w])', re.I)
                        for u, ws in (w.get('measure_context') or {}).items() if ws},
        'money_ctx_re': re.compile(r'(?<![\w])(?:' + _alt(w.get('money_context') or ()) + r')(?![\w])', re.I)
        if w.get('money_context') else None,
        'label_re': _label_re(w.get('ordinal_suffixes') or ()),
        'street_re': re.compile(r'(?<![\w,.])(\d{1,5}[A-Za-z]?)\s+((?:[A-Z][\w\'.-]*\s+){0,3})(?:'
                                + _alt(w.get('street_words') or ('-',)) + r')(?![\w])'),
        # grouped by first letter: every generated currency form is in these (FIGURES-F1 mechanism 2)
        'names_after': re.compile(r'\s?(' + _alt_grouped(names) + r')(?![\w])', re.I),
        'names_any': re.compile(r'(?<![\w])(' + _alt_grouped(n for n in names if len(n) > 3) + r')(?![\w])', re.I),
        'scale_res': [((re.compile((r'' if len(word) <= 3 else r'\s?') + re.escape(word) + r'(?![\w])',
                                   0 if word in set(w.get('scale_case_sensitive') or ()) else re.I),
                        *((re.compile(r'\s' + re.escape(word) + r'(?![\w])'),) if 1 < len(word) <= 3 else ())),
                       Decimal(factor)) for word, factor in sorted(w['scale'].items(), key=lambda p: -len(p[0]))],
        'scale_money_res': [(re.compile(re.escape(word) + r'(?![\w])'), Decimal(factor))
                            for word, factor in w['scale_with_money'].items()],
        'sign_before_re': re.compile(r'([A-Za-z]{0,3})(' + _alt(signs) + r')\s?$') if signs else None,
        'sign_after_re': re.compile(r'\s?(' + _alt(signs) + r')(?![\w$])') if signs else None,
        'unit_short_re': re.compile(r'\s?(' + _alt(u for u in unit_words if len(u) <= 3) + r')(?![\w\u00b2])'),
        'unit_long_re': re.compile(r'[\s-]?(' + _alt(u for u in unit_words if len(u) > 3) + r')(?![\w\u00b2])', re.I),
        'ahead_re': re.compile(r'(?<![\w])(?:' + _alt(w['ahead_words']) + r')\s+$', re.I) if w.get('ahead_words')
        else None,
        'never_end': frozenset(str(x).lower() for x in sentence_words.get('never_end', ())),
        'ordinal_day_re': re.compile(r'(?<![\w])(?:' + _alt(w['ordinal_day_lead']) + r')\s+(?P<day>(?P<n>\d{1,2})(?:'
                                     + _alt(w['ordinal_suffixes']) + r'))(?![\w])', re.I)
        if w.get('ordinal_day_lead') and w.get('ordinal_suffixes') else None,
        # a weekday (or a list of them) under an exclusion ("closed on Saturday", "every day except Sat and Sun",
        # "closed Saturdays"): the words are data
        'exclude_re': re.compile(r'(?<![\w])(?i:' + _alt(w['exclusion_words']) + r')\s+(?:(?i:' + _alt(
            w.get('exclusion_lead') or ('\x00',)) + r')\s+)?((?:' + '(?i:' + _alt(full_weekdays) + ')|' + _alt(
            n.capitalize() for n in weekdays if n not in full_weekdays) + r')s?(?:(?:\s*,\s*|\s+(?i:' + _alt(
            w.get('exclusion_list_joiners') or ('\x00',)) + r')\s+)(?:(?i:' + _alt(full_weekdays) + ')|' + _alt(
            n.capitalize() for n in weekdays if n not in full_weekdays) + r')s?)*)(?![\w])')
        if w.get('exclusion_words') else None,
        'ordinal_after_re': re.compile(r'\s*(?:$|[.,;:!?)\]\n]|(?:' + _alt(w.get('ordinal_day_after') or ('at',))
                                       + r')(?![\w]))', re.I),
    }


def _ends_with(items) -> re.Pattern:
    items = list(items or ())
    if not items:
        return re.compile(r'(?!x)x')
    return re.compile(r'(?:^|(?<=[^\w]))(?:' + _alt(items) + r')\s*$', re.I)


# ------------------------------------------------------------------ reading a text

_QUOTED = re.compile(r'"[^"\n]{1,200}"|\u201c[^\u201c\u201d\n]{1,200}\u201d')
_URL = re.compile(r'https?://[^\s<>()\[\]"\'`]+|www\.[^\s<>()\[\]"\'`]+')
_EMAIL = re.compile(r'(?<![\w.+-])[\w.+-]{1,254}@[\w-]{1,253}(?:\.[\w-]{1,63}){1,8}')
_PHONE = re.compile(r'(?<![\w.])\+?(?:\(\d{1,4}\)\s?\d[\d \-]{4,30}\d|\d[\d \-]{7,30}\d)(?![\w]|\.\d)|(?<![\w.])\+?\d{1,3}\.\d{3,4}\.\d{3,4}'
                    r'(?:\.\d{2,4})?(?![\w.]|\.\d)')


def _label_re(suffixes) -> re.Pattern:
    """Structure is never a figure: the counter of a list item, a step or a heading,
    told apart by its role in the text, never by its words. Its role is its position: it is the first token of its
    line or heading (after any indent, list bullet, quote mark, heading mark or bold mark):
      a bare counter closed by ".", ")" or ":"                      "1. Call Ruth", "2) Send", "## 1. Plan"
      a heading line that is only a bare counter                    "## 3", "**4**"
      a list marker: a word and a counter ("Step 1:", "Part 2 - Costs", "2nd step:"), only when the same word marks
      a counter on a neighbouring line of the list (_counters): the word is then the list's own marker
    A word followed by a number on its own ("Overdue 12:", "**Total 12**", "## Overdue 12") is a figure and is judged
    (a sequence word of the language data, "step 1", numbers the reply's own list: no claim). A counter is
    one or two digits (a record's number is longer, one with letters is never a counter); an ordinal's suffix comes
    from the language data. Any other number at the start of a line (a time "9:30", a range "Days 3 - 5") is read
    as it is."""
    sfx = r'(?:' + _alt(suffixes) + r')' if suffixes else r'(?!x)x'
    gap = r'[ \t]'
    lead = gap + r'*(?:(?:#{1,6}|>|[*+\u2022\u00b7-])' + gap + r'+)?(?:\*\*|__)?'
    word = r"[^\W\d_][\w'\u2019]*"
    close = r'(?:\*\*|__)?'
    dash = gap + r'+[-\u2013\u2014]' + gap + r'+(?=[^\W\d_])'
    return re.compile(
        r'(?m)^(?:' + gap + r'*(?:#{1,6}' + gap + r'+|\*\*|__)(?P<c4>\d{1,2}' + sfx + r'?)' + close + gap + r'*$'
        r'|' + lead + r'(?:'
        r'(?P<c1>\d{1,2}' + sfx + r'?)' + close + r'[.):]' + close + r'(?=\s|$)'
        r'|(?P<w2>' + word + r')' + gap + r'+(?P<c2>\d{1,2}' + sfx + r'?)' + close
        + r'(?:[:)]' + close + r'(?=\s|$)|' + dash + r')'
        r'|(?P<c3>\d{1,2}' + sfx + r')' + gap + r'+(?P<w3>' + word + r')' + close + r'[:)]' + close
        + r'(?=\s|$)))')


def _counters(text: str, label_re: re.Pattern, before: str = '') -> list[tuple[int, int]]:
    """The spans of the structure counters of a text (_label_re): no value is read in them. `before`: what the
    reply wrote before this unit (its last lines), so a list marker can repeat on the line above it. A unit opens its
    own line (the ladder reads each unit stripped, so the line break before it is not in `before`). A list marker is
    structure only when the same word marks a counter on the nearest non-blank line above or below it."""
    before = (before or '')[-limits.UNIT_CHARS:]
    if before and not before.endswith('\n'):
        before += '\n'
    full = before + (text or '')
    bare, marked = [], {}
    lines = full.split('\n')
    for m in label_re.finditer(full):
        line = full.count('\n', 0, m.start())
        for name in ('c1', 'c4'):
            if m.group(name):
                bare.append(m.span(name))
        for name, w in (('c2', 'w2'), ('c3', 'w3')):
            if m.group(name):
                marked[line] = (m.group(w).casefold(), m.span(name))
    filled = [i for i, ln in enumerate(lines) if ln.strip()]
    for line, (w, span) in marked.items():
        k = filled.index(line) if line in filled else -1
        near = [filled[j] for j in (k - 1, k + 1) if 0 <= j < len(filled)] if k >= 0 else []
        if any(marked.get(n, ('',))[0] == w for n in near):
            bare.append(span)
    shift = len(before)
    return sorted((a - shift, b - shift) for a, b in bare if a >= shift)


_RATIO = re.compile(r'(?<![\w/.,])(\d+(?:\.\d+)?)/(\d+)(?![\w/]|\.\d)|(?<![\w:.])(\d{1,2}):(\d)(?![\d:])')


def _number_ok(x) -> bool:
    """A number inside the limits (limits.NUMBER_DIGITS digits, finite): one the check can round and compare."""
    try:
        return (x.is_finite() and len(x.as_tuple().digits) <= limits.NUMBER_DIGITS
                and -limits.NUMBER_DIGITS <= x.adjusted() <= limits.NUMBER_DIGITS)
    except (AttributeError, InvalidOperation, ValueError):
        return False


def _bounded(x) -> bool:
    """A number worked out from numbers inside the limits (a unit conversion has more digits, never a larger size)."""
    try:
        return x.is_finite() and abs(x.adjusted()) <= 2 * limits.NUMBER_DIGITS
    except (AttributeError, InvalidOperation, ValueError):
        return False


def _in_limits(v: Value) -> bool:
    """A value whose numbers are inside the limits. An identifier, a phone, a version or an address is compared as
    its string, so only its amount is dropped; any other value past them is no value."""
    if v.amount is not None and not _number_ok(v.amount) and v.kind in ('id', 'phone', 'version', 'address'):
        return True
    return all(x is None or _number_ok(x) for x in (v.amount, v.step, *(v.ratio or ())))


def _blank(text: str, spans) -> str:
    chars = list(text)
    for a, b in spans:
        for i in range(a, b):
            if chars[i] != '\n':
                chars[i] = ' '
    return ''.join(chars)


def _digits(whole: str, frac: str | None, lang: str) -> tuple[Decimal, Decimal, int]:
    """(value, step, significant digits) of a number as written."""
    g = words(lang)['number']['group']
    intpart = re.sub('[' + re.escape(g) + ' \u00a0\u202f]', '', whole)
    try:
        value = Decimal(intpart + ('.' + frac if frac else ''))
    except InvalidOperation:
        return Decimal(0), Decimal(1), 0
    if frac:
        step = Decimal(1).scaleb(-len(frac))
        sig = len((intpart + frac).lstrip('0')) or 1
    else:
        stripped = intpart.rstrip('0')
        zeros = len(intpart) - len(stripped) if stripped else 0
        step = Decimal(1).scaleb(zeros)
        sig = len(stripped.lstrip('0')) or 1
    return value, step, sig


def _num(m) -> tuple[str, str | None]:
    if m.groupdict().get('fw'):
        return m.group('fw'), m.group('ff')
    return m.group('w'), m.group('f')


class _Reader:
    """One pass over one text: every value in it, each span read once, the parts of each moment bound."""

    def __init__(self, text: str, lang: str, tz: str, today: date, source: bool, context: tuple, months: tuple = (),
                 before: str = ''):
        self.raw = text or ''
        self.lang, self.tz, self.today, self.source, self.context = lang, tz, today, source, context
        self.months = months                    # a reply: the (year, month) its context last named (ordinal days)
        self.mask = bytearray(len(self.raw))    # the characters a value took (free and take are linear in a span)
        self.g = _grammar(lang)
        self.numbers_re = self.g['number_source'] if source else self.g['number']
        spans = [m.span() for rx in (_URL, _EMAIL) for m in rx.finditer(self.raw)]
        text1 = _blank(self.raw, spans)
        # a phone number: compared as its digits (the contact check reads it too); never a quantity
        phones = []
        for m in _PHONE.finditer(text1):
            body = m.group(0).strip(' -()')
            digits = re.sub(r'\D', '', body)
            if len(digits) >= 9 and not re.search(r'\d{4}-\d{2}-\d{2}', body):
                a = m.start() + m.group(0).index(body[0])
                phones.append(Value('phone', body, a, a + len(body), token=digits))
        spans += [(v.at, v.end) for v in phones]
        if self.g['idioms_re'] is not None:
            spans += [m.span() for m in self.g['idioms_re'].finditer(text1)]
        self.text = _blank(self.raw, spans)
        self.text = _blank(self.text, _counters(self.text, self.g['label_re'], before))     # structure: no figure
        for v in phones:
            self.take(v.at, v.end)
        self.out: list[Value] = [v for v in phones if _in_limits(v)]
        self.mentions = zones_mod.mentions(self.text, lang, tz)
        self.direct: set[int] = set()            # the mentions bound right beside a time (their start)
        self._own: list | None = None            # a source: the zones its own context names (places, words, site)

    def free(self, a: int, b: int) -> bool:
        return a >= b or self.mask.find(1, max(0, a), b) < 0

    def take(self, a: int, b: int) -> None:
        a, b = max(0, a), min(len(self.mask), b)
        if b > a:
            self.mask[a:b] = b'\x01' * (b - a)

    def add(self, v: Value, a: int, b: int) -> None:
        self.take(a, b)
        if not _in_limits(v):
            return                      # a number past the limits is no value: its digits are taken, nothing is read
        if v.amount is not None and not _number_ok(v.amount):
            v = replace(v, amount=None)     # an identifier past the limits: compared as its string only
        self.out.append(replace(v, at=a, end=b) if (v.at, v.end) != (a, b) else v)

    def read(self) -> list[Value]:
        stages = [self._iso, self._ranges, self._dates, self._ordinal_days, self._times,
                  *((self._hour_ranges,) if self.source else ()), self._weekdays, self._seasons, self._decades,
                  self._versions, self._addresses, self._money, self._percents, self._quantities, self._ids,
                  self._ratios, self._codes, self._ordinals, self._numbers, self._bind]
        for stage in stages:
            limits.tick()
            stage()
        return sorted(self.out, key=lambda v: v.at)

    # -------------------------------------------------------------- zones
    def _settle(self, keys: tuple) -> tuple:
        """A word that names several zones. In a reply: every candidate, read when it is judged (the sources' reading
        of the same word, else the business's zone: _reply_zones). In a source: read from the source's own context, never from the business's zone: the places the
        source names, then the other zone words it writes, then the country of its web address; when none of them
        decides, every candidate is kept (the moment is ambiguous)."""
        if len(keys) <= 1 or not self.source:
            return keys                                 # a reply's word is read when it is judged (_reply_zones)
        for group in self._own_context():
            hit = tuple(k for k in keys if any(zones_mod.same_zone(k, z) for z in group))
            if hit:
                return hit
        return keys

    def _own_context(self) -> list:
        if self._own is None:
            plain = tuple(z for mt in self.mentions if len(mt[2]) == 1 for z in mt[2])
            self._own = [zones_mod.places_named(self.raw, self.lang), plain, zones_mod.site_zones(self.raw, self.lang),
                         self.context]          # a piece of a long source: the zones the whole text names
        return self._own

    def _zone_after(self, end: int) -> tuple[tuple, str | None, int]:
        """The zone written right beside a time: (candidate keys, preferred, where it ends)."""
        lead = re.match(r'[ \t]*\(?[ \t]*', self.text[end:end + 8])
        at = end + (lead.end() if lead else 0)
        for a, b, keys, pref, how, _ in self.mentions:
            if a == at or (a == end + 1 and self.text[end] == ' '):
                self.direct.add(a)
                return keys, pref, b
            if a > at:
                break
        return (), None, end

    def _time(self, written: str, a: int, b: int, hour: int, minute: int, zone_end: int | None = None,
              keys: tuple = (), pref: str | None = None, date_at=None):
        if not keys:
            keys, pref, zone_end = self._zone_after(b)
        keys = self._settle(keys)
        zone = (keys[0] if len(keys) == 1 else None) if keys else None
        self.add(Value('time', written, a, b, hour=hour, minute=minute, zone=zone, zones=keys if len(keys) > 1 else (),
                       zone_pref=pref, date_at=date_at), a, max(b, zone_end or b))

    # -------------------------------------------------------------- dates and times
    def _iso(self):
        rx = re.compile(r'(?<!\d)(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?\s?'
                        r'(Z|[+-]\d{2}:?\d{2})?(?![\d:])')
        for m in rx.finditer(self.text):
            y, mo, d, h, mi = (int(m.group(i)) for i in range(1, 6))
            try:
                date(y, mo, d)
            except ValueError:
                continue
            if h > 23 or mi > 59:
                continue
            z = m.group(7)
            self.add(Value('date', m.group(0)[:10], m.start(), m.start() + 10, year=y, month=mo, day=d,
                           options=((y, mo, d),), bound=True), m.start(), m.start() + 10)
            if z == 'Z':
                keys, pref, end = (UTC,), UTC, m.end()
            elif z:
                key = zones_mod.offset_key(z[0], z[1:3], z[-2:])
                keys, pref, end = (key,), key, m.end()
            else:
                keys, pref, end = self._zone_after(m.end())
            self._time(m.group(0), m.start() + 10, m.end(), h, mi, end, keys, pref, date_at=(y, mo, d))

    def _year_after(self, end: int) -> tuple[int | None, int]:
        m = re.match(r',?\s+(\d{4})(?![\d:])', self.text[end:end + 8])
        if not m:
            return None, end
        return int(m.group(1)), end + m.end()

    def _ranges(self):
        """Date ranges: "23-25 November", "November 23 to 25", "between 23 and 25 November"."""
        g = self.g
        sfx = r'(?:' + g['suffix_re'] + r')?' if g['suffix_re'] else ''
        join = r'(?:\s?' + _DASH + r'\s?' + (r'|\s+(?:' + g['joiners_re'] + r')\s+' if g['joiners_re'] else '') + r')'
        dm = re.compile(r'(?<![\w:/.])(\d{1,2})' + sfx + join + r'(\d{1,2})' + sfx + r'\s+(' + g['month_re']
                        + r')\.?(?![\w])', re.I)
        md = re.compile(r'(?<![\w])(' + g['month_re'] + r')\.?\s+(\d{1,2})' + sfx + join + r'(\d{1,2})' + sfx
                        + r'(?![\d:\w])', re.I)
        found = []
        for m in dm.finditer(self.text):
            found.append((m.start(), m.end(), int(m.group(1)), int(m.group(2)), g['months'][m.group(3).lower()]))
        for m in md.finditer(self.text):
            found.append((m.start(), m.end(), int(m.group(2)), int(m.group(3)), g['months'][m.group(1).lower()]))
        for start, end, d1, d2, mo in sorted(found):
            if d2 <= d1 or not self.free(start, end):
                continue
            y, end = self._year_after(end)
            try:
                days = tuple((y, mo, d) for d in range(d1, d2 + 1) if date(y or 2000, mo, d))
            except ValueError:
                continue
            self.add(Value('date', self.text[start:end], start, end, year=y, month=mo, day=d1, days=days,
                           options=((y, mo, d1),)), start, end)

    def _weekday_before(self, start: int) -> tuple[int | None, int]:
        lead = r'(?:(?:' + self.g['lead_re'] + r')\s+)?' if self.g['lead_re'] else ''
        m = re.search(r'(?<![\w])(' + self.g['weekday_re'] + r')\.?,?\s+' + lead + r'$', self.text[max(0, start - 16):start],
                      re.I)
        if not m:
            return None, start
        return self.g['weekdays'][m.group(1).lower()], max(0, start - 16) + m.start()

    def _dates(self):
        g = self.g
        sfx = r'(?:' + g['suffix_re'] + r')?' if g['suffix_re'] else ''
        of = r'(?:\s+(?:' + g['of_re'] + r'))?' if g['of_re'] else ''
        found = []
        for m in re.finditer(r'(?<![\d-])(\d{4})-(\d{2})-(\d{2})(?![\d])', self.text):
            found.append((m.start(), m.end(), [(int(m.group(1)), int(m.group(2)), int(m.group(3)))]))
        for m in re.finditer(r'(?<![\d./])(\d{1,2})[./](\d{1,2})[./](\d{2,4})(?![\d/]|\.\d)', self.text):
            a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
            y = y + 2000 if y < 100 else y
            found.append((m.start(), m.end(), [(y, b, a), (y, a, b)]))
        dmy = re.compile(r'(?<![\w:/.])(\d{1,2})' + sfx + of + r'\s+(' + g['month_re'] + r')\.?(?![\w])'
                         r'(?:,?\s+(\d{4})(?![\d:]))?', re.I)
        for m in dmy.finditer(self.text):
            y = int(m.group(3)) if m.group(3) else None
            found.append((m.start(), m.end(), [(y, g['months'][m.group(2).lower()], int(m.group(1)))]))
        mdy = re.compile(r'(?<![\w])(' + g['month_re'] + r')\.?\s+(\d{1,2})' + sfx + r'(?![\d:\w])'
                         r'(?:,?\s+(\d{4})(?![\d:]))?', re.I)
        for m in mdy.finditer(self.text):
            rest = self.text[m.end():m.end() + 24]
            if not m.group(3) and (self.g['unit_short_re'].match(rest) or self.g['unit_long_re'].match(rest)):
                continue                                # "in July 28 C": a quantity, not a day
            y = int(m.group(3)) if m.group(3) else None
            found.append((m.start(), m.end(), [(y, g['months'][m.group(1).lower()], int(m.group(2)))]))
        for start, end, opts in sorted(found, key=lambda f: (f[0], -f[1])):
            if not self.free(start, end):
                continue
            valid = []
            for y, mo, d in opts:
                try:
                    date(y or 2000, mo, d)
                except ValueError:
                    continue
                valid.append((y, mo, d))
            if not valid:
                continue
            wd, wstart = self._weekday_before(start)
            y, mo, d = valid[0]
            self.add(Value('date', self.text[wstart:end].strip(), wstart, end, year=y, month=mo, day=d, weekday=wd,
                           options=tuple(dict.fromkeys(valid))), wstart, end)
        # a weekday with a day of the month and no month ("Thursday the 19th"): one date, the nearest such day
        if g['suffix_re']:
            lead = r'(?:(?:' + g['lead_re'] + r')\s+)?' if g['lead_re'] else ''
            rx = re.compile(r'(?<![\w])(' + g['weekday_re'] + r')\.?,?\s+' + lead + r'(\d{1,2})(?:' + g['suffix_re']
                            + r')(?![\w])', re.I)
            for m in rx.finditer(self.text):
                if not self.free(*m.span()):
                    continue
                wd, day = g['weekdays'][m.group(1).lower()], int(m.group(2))
                best = None
                for shift in range(-62, 63):
                    d = self.today + timedelta(days=shift)
                    if d.day == day and d.weekday() == wd and (best is None or abs(shift) < abs(best[0])):
                        best = (shift, d)
                d = best[1] if best else None
                if d is None:
                    try:
                        d = self.today.replace(day=day)
                    except ValueError:
                        continue
                self.add(Value('date', m.group(0), m.start(), m.end(), year=d.year, month=d.month, day=d.day,
                               weekday=wd, options=((d.year, d.month, d.day),)), *m.span())
        rel = g['relative']
        if rel:
            for m in re.finditer(r'(?<![\w])(' + _alt(rel) + r')(?![\w])', self.text, re.I):
                if not self.free(*m.span()):
                    continue
                day = self.today + timedelta(days=rel[m.group(1).lower()])
                self.add(Value('date', m.group(0), m.start(), m.end(), year=day.year, month=day.month, day=day.day,
                               options=((day.year, day.month, day.day),), relative=True), *m.span())
        if g['next_re']:
            for m in re.finditer(r'(?<![\w])(?:' + g['next_re'] + r')\s+(' + g['full_weekday_re'] + r')(?![\w])',
                                 self.text, re.I):
                if not self.free(*m.span()):
                    continue
                wd = g['full_weekdays'][m.group(1).lower()]
                ahead = (wd - self.today.weekday()) % 7 or 7
                day = self.today + timedelta(days=ahead)
                self.add(Value('date', m.group(0), m.start(), m.end(), year=day.year, month=day.month, day=day.day,
                               weekday=wd, options=((day.year, day.month, day.day),), relative=True), *m.span())

    def _ordinal_days(self):
        """A day of the month written as an ordinal (fix round 4): "on the 18th", "by the 1st", "due the 15th", with
        a lead word before it and no noun after it (data: ordinal_day_lead, ordinal_day_after); "the 2nd option",
        "3rd floor", "1st place" stay ordinals. Its month and year: a date of its own unit, else the month the reply
        named before it (`months`), else none: then it is compared with the day of the sources' dates."""
        g = self.g
        if g['ordinal_day_re'] is None:
            return
        for m in g['ordinal_day_re'].finditer(self.text):
            a, b = m.start('day'), m.end()
            day = int(m.group('n'))
            if not 1 <= day <= 31 or not self.free(a, b) or not g['ordinal_after_re'].match(self.text, b):
                continue
            year, month = self._month_near(a)
            if month:
                try:
                    date(year or 2000, month, day)
                except ValueError:
                    continue
            self.add(Value('date', self.text[a:b], a, b, year=year, month=month, day=day,
                           options=((year, month, day),) if month else ()), a, b)

    def _month_near(self, at: int) -> tuple:
        """(year, month) for an ordinal day at `at`: the nearest date with a month in its own unit, else the reply's
        context, else (None, None)."""
        hi = self.raw.find('\n', at)
        unit = (self.raw.rfind('\n', 0, at) + 1, len(self.raw) if hi < 0 else hi)
        near = [v for v in self.out if v.kind == 'date' and v.month and not v.days and unit[0] <= v.at < unit[1]]
        if near:
            v = min(near, key=lambda d: _gap(d, Value('date', '', at, at + 1)))
            return v.year, v.month
        named = [m for m in re.finditer(r'(?<![\w])(' + self.g['month_re'] + r')(?![\w])', self.raw[unit[0]:at], re.I)
                 if m.group(1)[:1].isupper()]           # a month's name before it in its unit ("in March, on the 3rd")
        if named:
            return None, self.g['months'][named[-1].group(1).lower()]
        if self.months:
            return self.months
        return None, None

    def _times(self):
        g = self.g
        twelve = re.compile(r'(?<![\d:.])(1[0-2]|0?[1-9])(?:[:.]([0-5]\d))?\s?(?:(' + g['pm_re'] + r')|('
                            + g['am_re'] + r'))(?![\w])', re.I)
        for m in twelve.finditer(self.text):
            if not self.free(*m.span()):
                continue
            h = int(m.group(1)) % 12 + (12 if m.group(3) else 0)
            self._time(m.group(0), m.start(), m.end(), h, int(m.group(2) or 0))
        if g['noon_re'] or g['midnight_re']:
            words_re = '|'.join(x for x in (g['noon_re'], g['midnight_re']) if x)
            noon_words = {x.lower() for x in g['w']['noon']}
            for m in re.finditer(r'(?<![\w])(?:12\s?)?(' + words_re + r')(?![\w])', self.text, re.I):
                if not self.free(*m.span()):
                    continue
                self._time(m.group(0), m.start(), m.end(), 12 if m.group(1).lower() in noon_words else 0, 0)
        # a colon belongs to the time only with a digit on its other side: "12:37:" before a name ("9 Dec, 12:37:
        # Kalmex") is the time 12:37 and a punctuation colon, never the two numbers 12 and 37; "1:12:37" is no 12:37
        for m in re.finditer(r'(?<![\d.])(?<!\d:)([01]?\d|2[0-3]):([0-5]\d)(?::[0-5]\d)?(?!\d|:\d)', self.text):
            if not self.free(*m.span()):
                continue
            h = int(m.group(1))
            self._time(m.group(0), m.start(), m.end(), h, int(m.group(2)))
            if not m.group(1).startswith('0') and 1 <= h <= 11:
                # "4:25" on a 12-hour clock may be either; a day part in its unit ("afternoon") decides
                part = self._day_part(m.start())
                hours = (h,) if part == 'am' else (h + 12,) if part == 'pm' else (h, h + 12)
                self.out[-1] = replace(self.out[-1], hour=hours[0], hours=hours if len(hours) > 1 else ())

    def _hour_ranges(self):
        """A source's hours written as plain numbers next to an hours word ("open 8-16", "hours 9-17"): two times. A
        plain number anywhere else is never an hour."""
        if self.g['hours_re'] is None:
            return
        rx = re.compile(r'(?<![\d:.,/-])([01]?\d|2[0-4])\s?(?:-|\u2013)\s?([01]?\d|2[0-4])(?![\d:/]|[.,]\d|\s?[^\W\d_])')
        for m in rx.finditer(self.text):
            if not self.free(*m.span()) or not self.g['hours_re'].search(self.text[max(0, m.start() - 40):m.start()]):
                continue
            h1, h2 = int(m.group(1)), int(m.group(2))
            if h2 <= h1 and h2 + 12 <= 24:
                h2 += 12
            if h2 <= h1:
                continue
            a1, b1 = m.span(1)
            a2, b2 = m.span(2)
            self.add(Value('time', m.group(1), a1, b1, hour=h1 % 24, minute=0), a1, b1)
            self._time(m.group(2), a2, b2, h2 % 24, 0)

    def _day_part(self, at: int) -> str:
        """'am' or 'pm' when a word of the time's unit says the part of the day ("in the afternoon"), else ''."""
        window = self.text[max(0, at - 40):at + 60]
        for word, part in (self.g['w'].get('day_parts') or {}).items():
            if re.search(r'(?<![\w])' + re.escape(word) + r'(?![\w])', window, re.I):
                return part
        return ''

    def _weekdays(self):
        g = self.g
        one = g['weekday_any_re']
        joiners = r'(?:\s?' + _DASH + r'\s?' + (r'|\s+(?:' + g['joiners_re'] + r')\s+' if g['joiners_re'] else '') + r')'
        for m in re.finditer(r'(?<![\w])(' + one + r')\.?' + joiners + r'(' + one + r')\.?(?![\w])', self.text):
            if not self.free(*m.span()):
                continue
            a, b = g['weekdays'][m.group(1).lower()], g['weekdays'][m.group(2).lower()]
            span = tuple((a + i) % 7 for i in range((b - a) % 7 + 1))
            self.add(Value('date', m.group(0), m.start(), m.end(), weekdays=span), *m.span())
        # a weekday, or its plural ("closed Saturdays", "delivery on Wednesdays": every such day)
        for m in re.finditer(r'(?<![\w])(' + one + r')s?(?![\w])', self.text):
            if self.free(*m.span()):
                self.add(Value('date', m.group(0), m.start(), m.end(),
                               weekday=g['weekdays'][m.group(1).lower()]), *m.span())

    # -------------------------------------------------------------- digits that are no quantity
    def _seasons(self):
        rx = re.compile(r'(?<![\w.,/-])((?:19|20)\d{2})\s?(?:/|' + _DASH + r')\s?(\d{2}|(?:19|20)\d{2})(?![\w/-])')
        for m in rx.finditer(self.text):
            y1, tail = int(m.group(1)), m.group(2)
            y2 = int(tail) if len(tail) == 4 else (y1 // 100) * 100 + int(tail)
            if y2 != y1 + 1 or not self.free(*m.span()):
                continue
            self.add(Value('season', m.group(0), m.start(), m.end(), years=(y1, y2)), *m.span())

    def _decades(self):
        for m in self.g['decade_re'].finditer(self.text):
            if self.free(*m.span()):
                y = int(m.group(1))
                self.add(Value('decade', m.group(0), m.start(), m.end(), span_years=(y, y + 9)), *m.span())

    def _versions(self):
        for m in re.finditer(r'(?<![\w.])(\d+\.\d+\.\d+(?:\.\d+)*)(?![\w]|\.\d)', self.text):
            if self.free(*m.span()):
                self.add(Value('version', m.group(0), m.start(), m.end(), token=m.group(1)), *m.span())
        if self.g['version_re'] is None:
            return
        for m in self.g['version_re'].finditer(self.text):
            a, b = m.span(1)
            if self.free(a, b):
                self.add(Value('version', m.group(1), a, b, token=m.group(1)), a, b)

    def _addresses(self):
        for m in self.g['street_re'].finditer(self.text):
            a, b = m.span(1)
            if self.free(a, b):
                token = re.sub(r'\D', '', m.group(1))
                self.add(Value('address', m.group(0), a, b, token=token, amount=Decimal(token)), a, b)

    def _ids(self):
        if self.g['id_re'] is None:
            return
        for m in self.g['id_re'].finditer(self.text):
            a, b = m.span('tok')
            if not self.free(a, b):
                continue
            word = (m.group('word') or '').lower()
            claim = 'sequence' if word in self.g['sequence'] else 'record'
            token = _token(m.group('tok'))
            digits = re.sub(r'\D', '', token)
            self.add(Value('id', m.group(0).strip(), a, b, token=token, claim=claim,
                           amount=Decimal(digits) if digits == token else None), a, b)

    def _codes(self):
        """Letters and digits together ("B42", "INV-1043", "12B") and digits joined by dashes that are no range
        ("4471-22"): an identifier, compared as its exact string."""
        zone_words = self.g['w'].get('zones') or {}
        for m in self.g['code_re'].finditer(self.text):
            letters = re.sub(r'[\d-]', '', m.group(1))
            if (not self.free(*m.span()) or letters in self.g['upper'] or letters in zone_words
                    or re.fullmatch(r'\d+(?:' + '|'.join(re.escape(k) for k in self.g['scale_case']) + r'|K)', m.group(1))):
                continue                                # a currency, a zone, a scale ("4K", "2M")
            self.add(Value('id', m.group(0), m.start(), m.end(), token=_token(m.group(1)), claim='code'), *m.span())
        for m in self.g['dash_id_re'].finditer(self.text):
            parts = [int(x) for x in re.findall(r'\d+', m.group(0))]
            if not self.free(*m.span()) or (len(parts) == 2 and parts[1] > parts[0]):
                continue                                # "10-15" is a range
            self.add(Value('id', m.group(0), m.start(), m.end(), token=_token(m.group(0)), claim='code'), *m.span())

    def _ratios(self):
        """A ratio, fraction or score ("3:1", "3/4", "92 out of 100", odds "5 to 1"): one value of two numbers."""
        found = []
        for m in _RATIO.finditer(self.text):
            a, b = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
            found.append((m.start(), m.end(), a, b))
        for key in ('ratio_any_re', 'ratio_down_re'):
            rx = self.g[key]
            if rx is None:
                continue
            for m in rx.finditer(self.text):
                if key == 'ratio_down_re' and Decimal(m.group(2)) >= Decimal(m.group(1)):
                    continue                            # "5 to 7" is a range, "5 to 1" odds
                found.append((m.start(), m.end(), m.group(1), m.group(2)))
        for start, end, a, b in sorted(found):
            if self.free(start, end):
                self.add(Value('ratio', self.text[start:end], start, end, ratio=(Decimal(a), Decimal(b))), start, end)

    # -------------------------------------------------------------- amounts
    def _bound(self, start: int) -> str:
        before = self.text[max(0, start - 30):start]
        for key, name in (('limit_re', 'limit'), ('lower_re', 'over'), ('upper_re', 'under'), ('below_re', 'below'), ('above_re', 'above'),
                          ('approx_re', 'about')):
            if self.g[key].search(before):
                return name
        return ''

    def _scale_after(self, end: int, money: bool) -> tuple[Decimal | None, int]:
        rest = self.text[end:end + 16]
        for patterns, factor in self.g['scale_res']:
            for rx in patterns:
                m = rx.match(rest)
                if m:
                    return factor, end + m.end()
        if money:
            for rx, factor in self.g['scale_money_res']:
                m = rx.match(rest)
                if m:
                    return factor, end + m.end()
        return None, end

    def _amount(self, m, money=False) -> tuple[Decimal, Decimal, int, bool, int]:
        whole, frac = _num(m)
        value, step, sig = _digits(whole, frac, self.lang)
        factor, end = self._scale_after(m.end(), money)
        if factor is not None:
            return value * factor, step * factor, sig, True, end
        return value, step, sig, False, m.end()

    def _currency_before(self, start: int) -> tuple[tuple, int] | None:
        g = self.g
        before = self.text[max(0, start - 8):start]
        sm = g['sign_before_re'].search(before) if g['sign_before_re'] is not None else None
        if sm:
            at = start - (len(before) - sm.start())
            prefix, sign = sm.group(1), sm.group(2)
            joined = prefix + sign
            if prefix and joined in g['signs']:
                return g['signs'][joined], at
            if prefix and joined.lower() in g['names']:
                return g['names'][joined.lower()], at
            if prefix and not sign[:1].isalpha():
                return ('sign:' + joined,), at          # a sign no table knows is its own currency
            if not (sign.isalpha() and start - len(before) + sm.start(2) > 0
                    and self.text[start - len(before) + sm.start(2) - 1].isalpha()):     # "OR 97205" holds no rand
                return g['signs'][sign], at + len(prefix)
        wm = re.search(r'(?<![\w])([A-Z][A-Z$]{1,6})\s?$', self.text[max(0, start - 9):start])
        if wm and wm.group(1).lower() in g['names'] and wm.group(1) not in g['after_only']:
            return g['names'][wm.group(1).lower()], start - (len(self.text[max(0, start - 9):start]) - wm.start())
        return None

    def _currency_after(self, end: int) -> tuple[tuple, int] | None:
        g = self.g
        after = self.text[end:end + 30]
        sm = g['sign_after_re'].match(after) if g['sign_after_re'] is not None else None
        if sm:
            return g['signs'][sm.group(1)], end + sm.end()
        am = g['names_after'].match(after)
        if not am:
            return None
        word = am.group(1)
        if word.upper() in g['upper'] and not word.isupper():
            return None                                 # a code is read in upper case only ("try", "top" are words)
        unit = g['units'].get(word) or g['units'].get(word.lower())
        if unit and unit in g['measure_ctx']:
            # a word that is both a unit and a currency ("pounds"): a unit when its sentence speaks of what it
            # measures ("weighs") and not of money ("costs")
            a, b = self._sentence_at(end)
            around = self.text[a:b]
            money = g['money_ctx_re'] is not None and g['money_ctx_re'].search(around)
            if g['measure_ctx'][unit].search(around) and not money:
                return None
        return g['names'][word.lower()], end + am.end()

    def _sentence_at(self, at: int) -> tuple[int, int]:
        a = max((m.end() for m in re.finditer(r'[.!?](?=\s)|\n', self.text[:at])), default=0)
        m = re.search(r'[.!?](?=\s|$)|\n', self.text[at:])
        return a, at + m.start() if m else len(self.text)

    def _money(self):
        for m in self.numbers_re.finditer(self.text):
            if not self.free(*m.span()):
                continue
            cur = self._currency_before(m.start())
            start = cur[1] if cur else m.start()
            value, step, sig, scaled, end = self._amount(m, money=True)
            if cur is None:
                after = self._currency_after(end)
                if after is None:
                    continue
                cur = (after[0], start)
                end = after[1]
            codes = cur[0]
            if not self.free(start, end):
                continue
            self.add(Value('money', self.text[start:end].strip(), start, end, amount=value, step=step, sig=sig,
                           scaled=scaled, approx=self._bound(start), currency=codes[0], currencies=tuple(codes)),
                     start, end)

    def _percents(self):
        if not self.g['percent_re']:
            return
        for m in self.numbers_re.finditer(self.text):
            if not self.free(*m.span()):
                continue
            pm = re.match(r'\s?(?:' + self.g['percent_re'] + r')(?![\w])', self.text[m.end():m.end() + 12], re.I)
            if not pm:
                continue
            value, step, sig, _, _ = self._amount(m)
            end = m.end() + pm.end()
            self.add(Value('percent', self.text[m.start():end], m.start(), end, amount=value, step=step, sig=sig,
                           approx=self._bound(m.start())), m.start(), end)

    def _quantities(self):
        units = self.g['units']
        for m in self.numbers_re.finditer(self.text):
            if not self.free(*m.span()):
                continue
            value, step, sig, scaled, end = self._amount(m)
            rest = self.text[end:end + 30]
            # the longest unit word that follows: short ones as written ("m", "MW"), long ones in any case
            found = [um for um in (self.g['unit_short_re'].match(rest), self.g['unit_long_re'].match(rest)) if um]
            if not found:
                continue
            um = max(found, key=lambda x: x.end())
            word = um.group(1)
            unit, length = units.get(word) or units[next(k for k in units if k.lower() == word.lower())], um.end()
            ahead = (UNITS[unit][0] == 'duration' and value == value.to_integral_value() and bool(
                self.g['ahead_re'] and self.g['ahead_re'].search(self.text[max(0, m.start() - 12):m.start()])))
            # the first end of a range of this unit ("3-5 business days", "5 to 7 days") has the same unit
            joiners = r'(?:-|\u2013|\s+(?:' + self.g['joiners_re'] + r')\s+)' if self.g['joiners_re'] else r'(?:-|\u2013)'
            first = re.search(r'(?<![\w.,])(\d+(?:\.\d+)?)\s?' + joiners + r'\s?$', self.text[max(0, m.start() - 16):m.start()])
            start = m.start()
            if first:
                fa = max(0, m.start() - 16) + first.start(1)
                fb = fa + len(first.group(1))
                if self.free(fa, fb):
                    fv, fs, fsig = _digits(first.group(1).split('.')[0], (first.group(1).split('.') + [None])[1],
                                           self.lang)
                    if fv < value:
                        self.add(Value('quantity', first.group(1), fa, fb, amount=fv, step=fs, sig=fsig, unit=unit,
                                       approx=self._bound(fa)), fa, fb)
            self.add(Value('quantity', self.text[start:end + length], start, end + length, amount=value,
                           step=step, sig=sig, scaled=scaled, approx=self._bound(start), unit=unit, ahead=ahead),
                     start, end + length)
        self._compound()

    def _compound(self):
        """A duration written in parts ("2 hours 45 minutes", "2h 45m", "1 day and 3 hours") is one duration."""
        q = sorted((i for i, v in enumerate(self.out) if v.kind == 'quantity'), key=lambda i: self.out[i].at)
        drop = set()
        for n in range(len(q) - 1):
            i, j = q[n], q[n + 1]
            a, b = self.out[i], self.out[j]
            if i in drop or UNITS[a.unit][0] != 'duration':
                continue
            between = self.text[a.end:b.at]
            if not re.fullmatch(r'\s*(?:,|' + (self.g['joiners_re'] or 'and') + r')?\s*', between, re.I):
                continue
            unit_b = 'min' if (b.unit == 'm' and a.unit == 'h') else b.unit
            if UNITS[unit_b][0] != 'duration' or UNITS[unit_b][1] >= UNITS[a.unit][1]:
                continue
            total = (a.amount * UNITS[a.unit][1] + b.amount * UNITS[unit_b][1]) / UNITS[unit_b][1]
            self.out[j] = replace(b, kind='quantity', text=self.raw[a.at:b.end], at=a.at, amount=total,
                                  step=b.step, sig=len(str(int(total))), unit=unit_b, approx=a.approx)
            drop.add(i)
        if drop:
            self.out = [v for k, v in enumerate(self.out) if k not in drop]

    def _ordinals(self):
        if not self.g['suffix_re']:
            return
        for m in re.finditer(r'(?<![\w.,])(\d+)(?:' + self.g['suffix_re'] + r')(?![\w])', self.text):
            if self.free(*m.span()):
                self.add(Value('ordinal', m.group(0), m.start(), m.end(), amount=Decimal(m.group(1)), whole=True),
                         *m.span())

    def _numbers(self):
        for m in self.numbers_re.finditer(self.text):
            if not self.free(*m.span()):
                continue
            if m.group('glue') is not None:             # a number glued to letters that are no unit or scale
                factor, _ = self._scale_after(m.end(), False)
                if factor is None:
                    continue
            whole, frac = _num(m)
            value, step, sig, scaled, end = self._amount(m)
            money_near = self.g['money_ctx_re'] is not None and self.g['money_ctx_re'].search(
                self.text[max(0, m.start() - 24):m.start()])
            if (not frac and not scaled and re.fullmatch(r'\d{4}', whole) and YEARS[0] <= int(whole) <= YEARS[1]
                    and not self._bound(m.start()) and not money_near):
                self.add(Value('year', m.group(0), m.start(), m.end(), amount=value, whole=True, year=int(whole)),
                         m.start(), m.end())
                continue
            hours = ()
            if not frac and not scaled and 1 <= value <= 24 and self.g['hour_lead_re'] is not None and \
                    self.g['hour_lead_re'].search(self.text[max(0, m.start() - 16):m.start()]):
                hours = tuple(dict.fromkeys((int(value) % 24, (int(value) + 12) % 24 if value <= 12 else int(value) % 24)))
            self.add(Value('number', self.text[m.start():end], m.start(), end, amount=value, step=step, sig=sig,
                           scaled=scaled, approx=self._bound(m.start()), whole=not frac and not scaled, hours=hours),
                     m.start(), end)

    # -------------------------------------------------------------- binding the parts of a moment
    def _bind(self):
        """Within each unit: a time gets the zone named in its unit (when none is right beside it) and the date or
        weekday nearest to it; with no zone at all, the zones the text's context states. A date bound to a time is
        judged with it. What a reply quotes is a name: a day inside the quotes ("Cake for Friday", 09:52) is no date
        of a time outside them."""
        quotes = [] if self.source else [m.span() for m in _QUOTED.finditer(self.raw)]

        def quote_of(at: int):
            return next((q for q in quotes if q[0] <= at < q[1]), None)
        units = sentences_mod.units(self.raw, self.lang)
        free = [mt for mt in self.mentions if mt[5] and mt[0] not in self.direct]
        dates = [i for i, v in enumerate(self.out) if v.kind == 'date' and (v.month or v.weekday is not None)]
        times = sorted((i for i, v in enumerate(self.out) if v.kind == 'time'), key=lambda i: self.out[i].at)
        bound_dates: set[int] = set()
        # exclusion of days (S18 - TRUTH-SCOPE design item 8, R3): a weekday under an exclusion ("closed on
        # Saturday", "every day except Saturday") binds no time; it is an excluded day of the times of its unit, and
        # the weekday itself is read as an excluded one (it supports only an excluded weekday)
        out_days: dict = {}                 # unit start -> the weekdays excluded in it
        rx = self.g.get('exclude_re')
        if rx is not None:
            one = re.compile(r'(?<![\w])(' + self.g['weekday_any_re'] + r')s?(?![\w])')
            for m in rx.finditer(self.raw):
                wds = []
                for x in one.finditer(m.group(1)):
                    name = x.group(1).lower()
                    if name in self.g['weekdays']:
                        wds.append(self.g['weekdays'][name])
                if not wds:
                    continue
                unit = next(((a, b) for a, b in units if a <= m.start() < b), None)
                if unit is not None:
                    out_days.setdefault(unit[0], set()).update(wds)
                for j in list(dates):
                    d = self.out[j]
                    if not d.month and d.weekday is not None and m.start(1) <= d.at < m.end(1):
                        self.out[j] = replace(d, excluded=(d.weekday,))
                        dates.remove(j)
        for a, b in units:
            in_unit = [i for i in times if a <= self.out[i].at < b]
            for n, i in enumerate(in_unit):
                v = self.out[i]
                kw = {}
                if out_days.get(a):
                    kw['excluded'] = tuple(sorted(out_days[a]))
                if v.zone is None and not v.zones:
                    lo = self.out[in_unit[n - 1]].end if n else a
                    hi = self.out[in_unit[n + 1]].at if n + 1 < len(in_unit) else b
                    after = [mt for mt in free if v.end <= mt[0] < hi]
                    before = [mt for mt in free if lo <= mt[0] and mt[1] <= v.at and mt[5] is True]
                    pick = after[0] if after else (before[-1] if before else None)
                    if pick is not None:
                        keys = self._settle(pick[2])
                        kw.update(zone=keys[0] if len(keys) == 1 else None, zones=keys if len(keys) > 1 else (),
                                  zone_pref=pick[3])
                    else:
                        earlier = [mt for mt in self.mentions if mt[1] <= a]
                        kw['context'] = earlier[-1][2] if earlier else self.context
                if v.date_at is None:
                    # each date of the unit belongs to the time nearest to it ("7:30 PM ET, which is 2:30 AM on
                    # Saturday": Saturday is the second time's); a source's time may also take the text's date
                    in_dates = [j for j in dates if a <= self.out[j].at < b
                                and quote_of(self.out[j].at) in (None, quote_of(v.at))]
                    near = [j for j in in_dates
                            if min(in_unit, key=lambda t: (_gap(self.out[j], self.out[t]),
                                                           self.out[t].at > self.out[j].at)) == i]
                    if not near and self.source:
                        near = in_dates or [j for j in dates if self.out[j].month]
                    if near:
                        j = min(near, key=lambda j: (_gap(self.out[j], v), self.out[j].at < v.at))
                        d = self.out[j]
                        if d.month:
                            kw['date_at'] = (d.year, d.month, d.day)
                            kw['dates_at'] = d.options if len(d.options) > 1 else ()
                        if d.weekday is not None:
                            kw['weekday_at'] = d.weekday
                        if a <= d.at < b:
                            bound_dates.add(j)
                if kw:
                    self.out[i] = replace(v, **kw)
        for j in bound_dates:
            self.out[j] = replace(self.out[j], bound=True)
        if self.source:
            # a source time with no zone of its own is read in the zones its own text names (read from its own
            # context, never from the business's zone)
            named = set()
            for mt in self.mentions:
                if mt[5]:
                    named.update(self._settle(mt[2]))
            if not named and self.context:
                named = set(self.context)   # a piece of a long source: the zone words of the whole text
            if named:
                for i, v in enumerate(self.out):
                    if v.kind == 'time':
                        self.out[i] = replace(v, text_zones=frozenset(named))


def _gap(d: Value, t: Value) -> int:
    if d.at >= t.end:
        return d.at - t.end
    if d.end <= t.at:
        return t.at - d.end
    return 0


def business_day(tz: str, now: datetime | None = None) -> date:
    """Today on the business's clock."""
    return _today(tz, now)


def _today(tz: str, now: datetime | None) -> date:
    z = zones_mod.zone(tz) or timezone.utc
    return (now or datetime.now(timezone.utc)).astimezone(z).date()


@functools.lru_cache(maxsize=4096)
def _read(text: str, lang: str, tz: str, today: date, source: bool = True, context: tuple = (),
          months: tuple = (), before: str = '') -> tuple:
    return tuple(_Reader(text, lang, tz, today, source, context, months, before).read())


def values_in(text: str, lang: str = 'en', tz: str = UTC, now: datetime | None = None, *,
              context: tuple = (), months: tuple = (), before: str = '') -> list[Value]:
    """Every value written in a text, in order, the parts of each moment bound (`context`: the zones a time with
    no zone of its own is read in, besides the business's; `months`: the (year, month) the text's context last
    named, the month of an ordinal day such as "on the 18th"; `before`: the text written before it, whose last
    lines tell whether it opens a line and which list marker the line above it has: _counters)."""
    return list(_read(text or '', lang or 'en', tz or UTC, _today(tz or UTC, now), False, tuple(context or ()),
                      tuple(months or ()), _last_lines(before)))


@functools.lru_cache(maxsize=1024)
def month_context(written: str, lang: str = 'en') -> tuple:
    """The (year or None, month) the reply named last before a unit (an ordinal day after it is in that month)."""
    g = _grammar(lang or 'en')
    last = None
    for m in re.finditer(r'(?<![\w])(' + g['month_re'] + r')(?![\w])', (written or '')[-limits.UNIT_CHARS:], re.I):
        if m.group(1)[:1].isupper():                # a month's name ("May"), never the word ("you may")
            last = m
    if last is None:
        return ()
    year = re.match(r'\.?\s+\d{1,2}(?:' + (g['suffix_re'] or 'x') + r')?,?\s+(\d{4})(?!\d)|\s+(\d{4})(?!\d)',
                    written[-limits.UNIT_CHARS:][last.end():last.end() + 16])
    y = int(year.group(1) or year.group(2)) if year else None
    return (y, g['months'][last.group(1).lower()])


@functools.lru_cache(maxsize=1024)
def zone_context(written: str, asked: str, lang: str, tz: str) -> tuple:
    """The zones a reply's context states for what follows: the last zone named in the reply so far, else in the
    person's question."""
    for text in (written, asked):
        found = zones_mod.mentions(text or '', lang, tz)
        if found:
            return found[-1][2]
    return ()


def reply_values(written: str, sentence: str, lang: str = 'en', tz: str = UTC, now: datetime | None = None,
                 asked: str = '') -> list[Value]:
    """The values of one unit of a reply, read with the reply written before it (its zones are the context)."""
    return values_in(sentence, lang, tz, now, context=zone_context(written or '', asked or '', lang or 'en', tz or UTC),
                     months=month_context(written or '', lang or 'en'), before=written or '')


def _last_lines(text: str) -> str:
    """The end of a text a structure counter is read against: from the start of its last non-blank line but one
    (the line a unit continues and the non-blank line above it)."""
    text = (text or '')[-limits.UNIT_CHARS:]
    cut = text.rstrip()
    last = cut.rfind('\n')
    if last < 0:
        return text
    return text[cut[:last].rstrip().rfind('\n') + 1:]


# ------------------------------------------------------------------ the sources, read once into typed values

def _token(text: str) -> str:
    """An identifier as compared: upper case, without separators ("inv-1043" is INV1043)."""
    return re.sub(r'[\s\-./]', '', str(text or '')).upper()


@dataclass
class _Sources:
    values: list = field(default_factory=list)          # every typed value of every source
    zones: set = field(default_factory=set)             # every zone the sources name
    texts: tuple = ()
    tokens: frozenset = frozenset()                     # every identifier-like token of the sources (exact strings)
    digits: str = ''                                    # every source text with the separators inside numbers removed
    by_kind: dict = field(default_factory=dict)         # kind -> the source values of that kind (read once)
    partial: bool = False                               # a source was not read whole (a limit cut it)
    _days: set | None = None                            # every day any source value gives (built when first asked)

    def of_kinds(self, kinds) -> list:
        out = []
        for k in kinds:
            out.extend(self.by_kind.get(k, ()))
        return out

    def days(self, tz: str, today: date) -> set:
        if self._days is None:
            found = set()
            for k in ('date', 'time'):
                for v in self.by_kind.get(k, ()):
                    limits.tick()
                    found |= _days_of(v, self, tz, today)
            self._days = found
        return self._days


# the source kinds `_equal` or `_support_only` may compare a reply value of each kind with
_CANDIDATES = {
    'time': ('time',), 'date': ('date', 'time'), 'year': ('year', 'season', 'date', 'time'), 'season': ('season',),
    'decade': ('year', 'season', 'date', 'time'), 'phone': ('phone',),
    'id': ('id', 'version', 'address', 'phone', 'number'), 'version': ('id', 'version', 'address', 'phone', 'number'),
    'address': ('id', 'version', 'address', 'phone', 'number'), 'money': ('money', 'number'), 'percent': ('percent', 'number'),
    'quantity': ('quantity',),
    'number': ('number', 'id', 'address', 'ordinal', 'percent', 'ratio', 'money', 'quantity'),
}


def _currencies_in(text: str, lang: str) -> frozenset:
    """The currencies a text names anywhere (a record that keeps its amount and its currency in two fields)."""
    g = _grammar(lang)
    found = set()
    for sign, codes in g['signs'].items():
        if sign in (text or ''):
            found.add(codes[0])
    for m in re.finditer(r'(?<![\w])([A-Z]{3})(?![\w])', text or ''):
        if m.group(1) in g['upper']:
            found.add(m.group(1))
    for m in g['names_any'].finditer(text or ''):
        found.update(g['names'][m.group(1).lower()])
    return frozenset(found)


def field_words(name: str) -> tuple:
    """The words of a field name ("transit_days": transit, days; "nextPickup": next, pickup), lower case."""
    parts = re.split(r'[_\-.\s/]+|(?<=[a-z])(?=[A-Z])', str(name or ''))
    return tuple(p.lower() for p in parts if p and not p.isdigit())


def _field_unit(head: list, g: dict, w: dict) -> str | None:
    """The unit a field name states (fix round 4: anywhere in the name). Its last word or two first ("weight_kg",
    "transit_business_days"), then any other word of at least two letters that names a unit ("kg_weight",
    "last_order_days_ago", "duration_ms"), never a word the data file marks as no unit in a field name ("min", "in")."""
    lower_units = {k.lower(): u for k, u in g['units'].items() if len(k) > 1}
    for size in (2, 1):
        if len(head) >= size:
            phrase = ' '.join(head[-size:])
            unit = g['units'].get(phrase) or lower_units.get(phrase.lower())
            if unit:
                return unit
    excluded = {str(x).lower() for x in w.get('field_not_units') or ()}
    for x in reversed(head[:-1]):
        if len(x) >= 2 and x.lower() not in excluded:
            unit = g['units'].get(x) or lower_units.get(x.lower())
            if unit:
                return unit
    return None


def _field_kind(path: tuple, lang: str):
    """What a number in a tool result's field is, by its field name: a quantity with its unit (a unit word anywhere in
    the name), money, a percent, an identifier, an hour, a year, or a count or plain number. Returns (kind, extra): the
    unit of a quantity; for money {'currency': code or None, 'minor': bool}.

    Money, identifiers and counts are typed by the EXACT field name, never by a word inside a longer name (B5 truth
    sources): `field_counts` (and a name ending in one of `count_field_endings`) is a count; `identifier_field_names`
    is an identifier, which labels a thing and is a source for no number of a reply (no amount); money is a name of
    `money_field_names`, or such a name with the currency it is in or its minor unit as its last word ("total_usd",
    "price_cents"), or a name whose last word is a currency code."""
    w = words(lang)
    g = _grammar(lang)
    name = field_words(path[-1]) if path else ()
    joined = ' '.join(name)
    exact = '_'.join(name)
    if exact in set(w.get('field_counts') or ()) or any(
            exact.endswith('_' + e) for e in w.get('count_field_endings') or ()):
        return 'number', joined
    if exact in set(w.get('identifier_field_names') or ()):
        return 'id', {'label': True}
    # the unit's words stop at a word of a period ("km_this_month": km; "transit_days": days)
    period = set(w.get('field_period_words') or ())
    head = list(name)
    for i, x in enumerate(name):
        if i and x in period:
            head = list(name[:i])
            break
    minor = any(x in (w.get('minor_unit_fields') or ()) for x in name)
    if not minor:
        unit = _field_unit(head, g, w)
        if unit:
            return 'quantity', unit
    if any(x in (w.get('percent_fields') or ()) for x in name):
        return 'percent', None
    if any(x in (w.get('phone_fields') or ()) for x in name):
        return 'phone', None
    money_names = set(w.get('money_field_names') or ())
    base = list(head)
    code = base[-1].upper() if base and base[-1].upper() in g['upper'] and base[-1].upper() not in g['after_only'] \
        else None
    last_minor = bool(base) and base[-1] in (w.get('minor_unit_fields') or ())
    if (code or last_minor) and len(base) > 1:
        base = base[:-1]
    # a currency code or a minor unit at the end of a name types money only when the base is a money name (the base
    # whole, or its last word, a money word of the data file) or the name is only the code (DESIGN 2.1 rule 9, L3):
    # `id_usd` is no money
    money_words = set(w.get('money_fields') or ())
    marked = bool(code or last_minor)
    money_base = '_'.join(base) in money_names or (marked and len(name) > 1 and base[-1] in money_words)
    if money_base or (code and len(name) == 1):
        return 'money', {'currency': code, 'minor': last_minor}
    if any(x in (w.get('hour_fields') or ()) for x in name):
        return 'hour', None
    if any(x in (w.get('year_fields') or ()) for x in name):
        return 'year', None
    return 'number', joined


def _minor_scale(code: str | None) -> Decimal:
    """How many minor units one major unit of a currency has (100 for cents; 1 for a currency with no decimals)."""
    from services.locale_defaults import currency as currency_info
    try:
        return Decimal(10) ** int(currency_info(code).get('decimals', 2) if code else 2)
    except (TypeError, ValueError):
        return Decimal(100)


_PLAIN_NUMBER = re.compile(r'\s*[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?\s*')


def _typed_number(x, path: tuple, currency: str | None, lang: str) -> Value | None:
    """A number of a tool result's field (a JSON number, or a string that is only a number) as the value its field
    name types. A number past the limits (too many digits, not finite) is no value."""
    if isinstance(x, bool):
        return None
    if isinstance(x, float) and not math.isfinite(x):
        return None
    if isinstance(x, int) and x.bit_length() > 4 * limits.NUMBER_DIGITS:
        return None
    text = repr(x) if isinstance(x, float) else str(x).strip().replace(',', '')
    if len(text) > 4 * limits.NUMBER_DIGITS:
        return None
    if 'e' in text.lower():
        try:
            d = Decimal(text)
        except InvalidOperation:
            return None
        if not _number_ok(d):
            return None
        text = format(d, 'f')
    whole, _, frac = text.lstrip('+-').partition('.')
    if not whole.isdigit() or (frac and not frac.isdigit()) or len(whole) + len(frac) > limits.NUMBER_DIGITS:
        return None
    value, step, sig = _digits(whole, frac or None, lang)
    kind, extra = _field_kind(path, lang)
    common = dict(at=0, end=0, typed=True)
    if kind == 'quantity':
        return Value('quantity', text, amount=value, step=step, sig=sig, unit=extra, **common)
    if kind == 'percent':
        return Value('percent', text, amount=value * 100 if value < 1 and frac else value, step=step, sig=sig, **common)
    if kind in ('id', 'phone'):
        # an identifier labels a thing: it is a source for no number of a reply, not a count, not money, not itself
        # (B5 truth sources, rule c): no amount
        return Value(kind, text, token=_token(text) if kind == 'id' else re.sub(r'\D', '', text),
                     amount=None, claim='record', **common)
    if kind == 'money':
        code = extra.get('currency') or currency
        if extra.get('minor'):
            scale = _minor_scale(code)          # minor units, converted to the major unit before comparing
            value, step = value / scale, step / scale
        return Value('money', text, amount=value, step=step, sig=sig, currency=code,
                     currencies=(code,) if code else (), **common)
    if kind == 'hour' and not frac and 0 <= value <= 23:
        return Value('time', text, hour=int(value), minute=0, **common)
    if kind == 'year' and not frac and YEARS[0] <= value <= YEARS[1]:
        return Value('year', text, amount=value, whole=True, year=int(value), **common)
    return Value('number', text, amount=value, step=step, sig=sig, whole=not frac,
                 currencies=(currency,) if currency else (), **common)


_RECORD_REF = re.compile(r'\{\{\s*n_\w+\s*:([^{}]*)\}\}')


def _walk(root, lang: str, tz: str, today: date, out: list, allowed: frozenset | None = None) -> bool:
    """A tool result's data, field by field, into typed values; a list gives its length too (the number of rows a
    lookup returned). An explicit stack, never recursion; at most limits.JSON_FIELDS values. Returns False when a
    limit cut it. `allowed`: for a source whose writers are known (`source_writers`), the fields whose text may support
    a figure; a value under any other field is no source."""
    w = words(lang)
    skip = set(w.get('skip_fields') or ())
    currency_fields = set(w.get('currency_fields') or ())
    zone_fields = {(x,) for x in w.get('zone_fields') or ()}
    upper = _grammar(lang)['upper']
    # (node, path, currency, zone keys)
    stack = [(root, (), None, ())]
    count = 0
    while stack:
        node, path, currency, zone_keys = stack.pop()
        count += 1
        if count > limits.JSON_FIELDS:
            return False
        if count % 256 == 0:
            limits.tick()
        if len(path) > limits.JSON_DEPTH:
            continue                        # deeper than the limit: no value
        if isinstance(node, dict):
            for k, v in node.items():
                if not isinstance(v, str):
                    continue
                fw = field_words(k)
                if any(x in currency_fields for x in fw) and v.strip().upper() in upper:
                    currency = v.strip().upper()
                if fw[-1:] and fw[-1:] in zone_fields and len(v) < 64 and zones_mod.zone(v.strip()) is not None:
                    zone_keys = (v.strip(),)
            stack.extend(reversed([(v, path + (str(k),), currency, zone_keys)
                                   for k, v in node.items() if k not in skip]))
            continue
        supports = allowed is None or all(p in allowed for p in path if not p.startswith('#'))
        if isinstance(node, list):
            if supports:
                out.append(Value('number', str(len(node)), 0, 0, amount=Decimal(len(node)), step=Decimal(1), sig=1,
                                 whole=True, typed=True))
            stack.extend(reversed([(item, path + (f'#{i}',), currency, zone_keys) for i, item in enumerate(node)]))
            continue
        if node is None or isinstance(node, bool) or not supports:
            continue                        # text no checked writer wrote (B5 truth sources): supports nothing
        if isinstance(node, (int, float)):
            v = _typed_number(node, path, currency, lang)
            if v is not None:
                out.append(v)
            continue
        text = str(node)[:limits.CHUNK_CHARS]
        # a count, a number or a date handed over as a figure ("steps_total": "{{n_x:5}}") is read as its value, by its
        # own field: a count of 5 never supports "cost $5"
        plain = _RECORD_REF.fullmatch(text.strip())
        text = plain[1] if plain else text
        kind, extra = _field_kind(path, lang) if path else ('number', None)
        if kind in ('id', 'phone') and re.search(r'\d', text) and not re.fullmatch(r'\d{4}-\d{2}-\d{2}.*', text):
            token = _token(text) if kind == 'id' else re.sub(r'\D', '', text)
            # an identifier is never a figure (B5 truth sources): no amount
            out.append(Value(kind, text, 0, 0, token=token, claim='record', typed=True, amount=None))
            continue
        if path and _PLAIN_NUMBER.fullmatch(text):
            # a number written as a string ("weight_kg": "4.2", "amount": "185000"): typed by its field like a number
            v = _typed_number(text, path, currency, lang)
            if v is not None:
                out.append(v)
            continue
        for v in _read(text, lang, tz, today, True, ()):
            if v.kind == 'time' and v.zone is None and not v.zones and zone_keys:
                v = replace(v, text_zones=frozenset(zone_keys))
            if v.kind == 'number' and kind == 'money':
                code = (extra or {}).get('currency') or currency
                v = replace(v, kind='money', currency=code, currencies=(code,) if code else ())
            out.append(v)
    return True


def _allowed(before: str, lang: str) -> frozenset | None:
    """The fields that may support a figure in a source whose writers the data file knows (`source_writers`, by the
    tag the source opens with: the conversation's context block and a look result of work): those of the classes
    that support (projection.SUPPORTS: person, system, checked, outside). A field the table does not place, and text a
    model wrote unchecked (a work title, a form, recalled facts, a work's answer before its stamp), supports nothing.
    None: a source with no table (every field as before)."""
    from services.agent.evidence import projection
    m = re.search(r'<([a-z_]+)[^<>]*>\s*$', before or '')
    # the second line behind the projection: the same table, the same classes
    return projection.supporting(projection.table(m.group(1), lang) if m else None)


def _json_part(text: str):
    """(the words before it, the data, the text after it) of the first JSON object or list in a text, or None. At
    most limits.JSON_STARTS brackets are tried; a part nested deeper than limits.JSON_DEPTH is not decoded (its text
    is read as text)."""
    for n, m in enumerate(re.finditer(r'[{\[]', text or '')):
        if n >= limits.JSON_STARTS:
            return None
        if limits.json_depth(text, m.start()) > limits.JSON_DEPTH:
            return None
        try:
            data, end = json.JSONDecoder().raw_decode(text, m.start())
        except (ValueError, RecursionError):
            continue
        if isinstance(data, (dict, list)):
            return text[:m.start()], data, text[end:]
        return None
    return None


def _zone_frame(text: str, lang: str) -> tuple:
    """The zones a long source text names anywhere by a word that names one zone: the context of each of its pieces
    (a piece that names no zone reads its times in them, as the whole text would), read once."""
    return tuple(dict.fromkeys(z for mt in zones_mod.mentions(text, lang, UTC) if mt[5] and len(mt[2]) == 1
                               for z in mt[2]))


def _read_text(text: str, lang: str, tz: str, today: date) -> list:
    """A source's plain text as values: a text up to limits.CHUNK_CHARS at once; a longer one in pieces cut at a
    line or sentence end, each read once and kept (a value's context is its piece; the zones the whole text names
    are every piece's context). Linear in the text's length."""
    if len(text) <= limits.CHUNK_CHARS:
        return list(_read(text, lang, tz, today, True, ()))
    frame = _zone_frame(text, lang)
    out = []
    for piece in limits.pieces(text):
        limits.tick()
        out.extend(_read(piece, lang, tz, today, True, frame))
    return out


@functools.lru_cache(maxsize=1024)
def _read_source(text: str, lang: str, tz: str, today: date) -> tuple:
    """One source text as typed values: a tool result's JSON field by field (the tool's envelope: its `data`), and
    any plain text as text. Returns (values, whole): whole is False when a limit cut
    what was read."""
    part = _json_part(text)
    if part is None:
        vals = _read_text(text, lang, tz, today)
        named = _currencies_in(text, lang)
        if named:
            vals = [replace(v, currencies=tuple(sorted(named))) if v.kind == 'number' else v for v in vals]
        return tuple(vals), True
    before, data, after = part
    if isinstance(data, dict) and 'data' in data and 'source_tool' in data:
        data = data['data']
    out: list = []
    whole = _walk(data, lang, tz, today, out, _allowed(before, lang))
    for piece in (before, after):
        if re.search(r'\d', piece or ''):
            out.extend(_read_text(piece, lang, tz, today))
    return tuple(out), whole


@functools.lru_cache(maxsize=512)
def _sources(texts: tuple, lang: str, tz: str, today: date) -> _Sources:
    """Every source of a request read once, inside the size limits: each text up to limits.SOURCE_CHARS, all of them
    up to limits.TOTAL_CHARS; the values indexed by kind."""
    out = _Sources()
    toks = set()
    room = limits.TOTAL_CHARS
    read = []
    for t in texts:
        t, was_cut = limits.cut(t or '', min(limits.SOURCE_CHARS, max(room, 0)))
        room -= len(t)
        out.partial |= was_cut
        read.append(t)
        if not t:
            continue
        vals, whole = _read_source(t, lang, tz, today)
        out.partial |= not whole
        for v in vals:
            if v.kind == 'time':
                out.zones.update(_source_zones(v))
                out.zones.update(v.text_zones)
            if v.kind in ('id', 'phone', 'version', 'address') and v.token:
                toks.add(v.token)
            out.by_kind.setdefault(v.kind, []).append(v)
        out.values.extend(vals)
        limits.tick()
        toks.update(_token(x) for x in re.findall(r'[A-Za-z0-9][A-Za-z0-9\-./]*[A-Za-z0-9]|\d', t)
                    if re.search(r'\d', x))
        toks.update(_token(a + b) for a, b in re.findall(r'(?<![\w])([A-Z]{1,4})\s(\d{1,8})(?![\w])', t))
    out.texts = tuple(read)
    out.tokens = frozenset(toks)
    out.digits = '\n'.join(re.sub(r'(?<=\d)[\s,.\u00a0()-]+(?=\d)', '', t) for t in read)
    return out


# ------------------------------------------------------------------ comparing one value with one source value

def _round(x: Decimal, step: Decimal) -> Decimal:
    if not step:
        return x
    with localcontext() as ctx:         # numbers inside the limits never overflow this precision
        ctx.prec = 4 * limits.NUMBER_DIGITS + 8
        return (x / step).quantize(Decimal(1), rounding=ROUND_HALF_UP) * step


def _lead_step(a: Decimal) -> Decimal:
    """The place of a figure's leading digit (450: 100; 52: 10; 7: 1)."""
    if a < 1:
        return Decimal(1)
    return Decimal(10) ** (len(str(int(a))) - 1)


def _same_amount(r: Value, s: Decimal, r_amount: Decimal | None = None, converted: bool = False,
                 s_bound: str = '') -> bool:
    """A source figure `s` (in the reply's unit) is the reply's figure, by the rounding its words state. A figure of
    one significant digit is rounded only to its own last digit ("3%" for 3.2%, "$40" for 39.99, never "500,000" for
    474,530), and not at all across a unit conversion ("5 km" is not 3 miles). A comparison holds what it compares: "over
    400,000" and "under 500,000" hold 474,530 within the place of their leading digit. A limit, in the reply or in the
    source ("up to 52", "max 25"), is a figure of its own and holds the same figure only: "went up to 52" over a 51
    needs no reading of what stands before it."""
    a = r.amount if r_amount is None else r_amount
    if a is None or s is None or not _bounded(a) or not _bounded(s):
        return False                    # a number past the limits is no value: it equals nothing
    s = abs(s)
    a = abs(a)
    if s_bound in ('over', 'under', 'limit') or r.approx == 'limit':
        return s == a or (bool(r.step) and _round(s, r.step) == a and r.sig >= 2)
    if r.approx == 'over':
        return s >= a and s < a + _lead_step(a)
    if r.approx == 'under':
        return s <= a and s > a - _lead_step(a)
    if r.approx == 'below' and s > a:
        return False
    if r.approx == 'above' and s < a:
        return False
    if s == a:
        return True
    if r.step and (r.approx or r.scaled or r.sig >= 2):
        return _round(s, r.step) == a
    if r.step and not converted and not r.scaled:
        return _round(s, r.step if r.step < 1 else Decimal(1)) == a
    return False


def _nearest_year(month: int, day: int, today: date) -> int:
    best = None
    for y in (today.year - 1, today.year, today.year + 1):
        try:
            d = date(y, month, day)
        except ValueError:
            continue
        if best is None or abs((d - today).days) < abs((best - today).days):
            best = d
    return best.year if best else today.year


def weekday_matches(v: Value, today: date) -> bool:
    """A date written with a weekday: the weekday is that date's (the year written, else the nearest one)."""
    if v.kind != 'date' or v.weekday is None or not v.month:
        return True
    for y, mo, d in v.options or ((v.year, v.month, v.day),):
        y = y or _nearest_year(mo, d, today)
        try:
            if date(y, mo, d).weekday() == v.weekday:
                return True
        except ValueError:
            continue
    return False


def _source_zones(s: Value) -> tuple:
    """The zones a source time is read in: its own (an ambiguous word keeps every candidate its own context left,
    one per set of rules; never the business's zone first)."""
    if s.zones:
        groups: dict[tuple, str] = {}
        for c in s.zones:
            groups.setdefault(zones_mod.rules_of(c), c)
        return tuple(groups.values())
    return (s.zone,) if s.zone else ()


def _date_of(at: tuple | None, today: date) -> date:
    if at:
        y, mo, d = at
        try:
            return date(y or _nearest_year(mo, d, today), mo, d)
        except ValueError:
            pass
    return today


def _instants(s: Value, tz: str, today: date, fallback: tuple | None) -> list:
    """The moments a source time may be, each with whether its date is known: in its own zone, else in the zones its
    text names, else on the business's clock."""
    keys = _source_zones(s) or tuple(sorted(s.text_zones)) or (tz,)
    out = []
    for at in s.dates_at or (s.date_at or fallback,):
        day = _date_of(at, today)
        for key in keys:
            z = zones_mod.zone(key)
            if z is not None:
                for hour in s.hours or (s.hour,):
                    out.append((datetime.combine(day, dtime(hour, s.minute)).replace(tzinfo=z), s.date_at is not None))
    return out


def _reply_zones(r: Value, src: _Sources, tz: str) -> tuple:
    if r.zones:
        # an ambiguous word the sources also use for a zone (the reply repeats the zone word of the source): the sources'
        # reading of it; else the business's zone, the data file's reading, every candidate (zones.resolve)
        hit = tuple(z for z in sorted(src.zones) if any(zones_mod.same_zone(c, z) for c in r.zones))
        if hit:
            return hit
        return zones_mod.resolve(r.zones, tz=tz, used=src.zones, preferred=r.zone_pref)
    if r.zone:
        return (r.zone,)
    return tuple(dict.fromkeys([*zones_mod.resolve(r.context, tz=tz, used=src.zones), tz]))


def _same_day(at: tuple, d: date) -> bool:
    y, mo, dd = at
    return (y is None or y == d.year) and (mo, dd) == (d.month, d.day)


def _time_equal(r: Value, s: Value, src: _Sources, tz: str, today: date):
    """True: the same instant (with the date and weekday bound to it); 'undated': the same time of day from a source
    that gives no date (the reply's date is then judged as a date); False."""
    # an excluded day (design item 8): a time on a day the other takes out is not the same time ("open on Saturday
    # from 7:00" against "7:00 to 19:00, closed on Saturday"); two exclusions that name other days disagree
    if (r.weekday_at is not None and r.weekday_at in s.excluded) or (
            s.weekday_at is not None and s.weekday_at in r.excluded) or (
            r.excluded and s.excluded and set(r.excluded) != set(s.excluded)):
        return False
    reply_zones = _reply_zones(r, src, tz)
    hours = r.hours or (r.hour,)
    undated = False
    for moment, dated in _instants(s, tz, today, r.date_at):
        for key in reply_zones:
            z = zones_mod.zone(key)
            if z is None:
                continue
            local = moment.astimezone(z)
            if local.hour not in hours or local.minute != r.minute:
                continue
            if dated:
                if r.date_at and not _same_day(r.date_at, local.date()):
                    continue
                if r.weekday_at is not None and local.weekday() != r.weekday_at:
                    continue
                return True
            undated = True
    return 'undated' if undated else False


def _days_of(s: Value, src: _Sources, tz: str, today: date) -> set:
    """Every (year or None, month, day) one source value gives: a date, a range's days, a moment's local day in the
    zones tried."""
    days = set()
    if s.kind == 'date' and s.month:
        for opt in s.days or s.options or ((s.year, s.month, s.day),):
            days.add(opt)
    elif s.kind == 'time' and s.date_at:
        for moment, dated in _instants(s, tz, today, None):
            if not dated:
                continue
            for key in dict.fromkeys([tz, UTC, *sorted(src.zones)]):
                z = zones_mod.zone(key)
                if z is not None:
                    local = moment.astimezone(z).date()
                    days.add((local.year, local.month, local.day))
    return days


def _day_in(day: tuple, days: set) -> bool:
    y, mo, d = day
    return any((mo, d) == (smo, sd) and (y is None or sy is None or y == sy) for sy, smo, sd in days)


def _weekdays_of(s: Value, days: set, today: date) -> set:
    out = set(s.weekdays)
    if s.kind == 'date' and s.weekday is not None:
        out.add(s.weekday)
    for y, mo, d in days:
        try:
            out.add(date(y or _nearest_year(mo, d, today), mo, d).weekday())
        except ValueError:
            continue
    return out


def _date_equal(r: Value, s: Value, src: _Sources, tz: str, today: date) -> bool:
    days = _days_of(s, src, tz, today)
    if not r.month and s.kind == 'date' and not s.month and s.weekday is not None and bool(r.excluded) != bool(
            s.excluded):
        # an excluded weekday against one that is not (design item 8): "open on Saturday" is not "closed on
        # Saturday"; another day says nothing about it either way
        mine = (r.weekday,) if r.weekday is not None else tuple(r.weekdays)
        return False if s.weekday in mine else None
    if not r.month:                                   # a weekday alone, or a range of weekdays
        wds = _weekdays_of(s, days, today)
        if r.weekdays:
            return r.weekdays[0] in wds and r.weekdays[-1] in wds
        return r.weekday in wds
    return any(_day_in(opt, days) for opt in r.options or ((r.year, r.month, r.day),))


def _years_in(s: Value) -> set:
    if s.kind == 'year' and s.year:
        return {s.year}
    if s.kind == 'season':
        return set(s.years)
    if s.kind == 'date':
        return {y for y, _, _ in s.days or s.options or ((s.year, s.month, s.day),) if y}
    if s.kind == 'time' and s.date_at and s.date_at[0]:
        return {s.date_at[0]}
    return set()


def _to_unit(amount: Decimal, unit: str, target: str) -> Decimal | None:
    dim, f = UNITS[unit]
    tdim, tf = UNITS[target]
    if dim != tdim:
        return None
    base = amount * f + UNIT_OFFSET.get(unit, Decimal(0))
    return (base - UNIT_OFFSET.get(target, Decimal(0))) / tf


_MONTH_DAYS = Decimal('30.436875')          # the mean month of the Gregorian calendar, in days


def _calendar_approx(amount: Decimal, unit: str, target: str) -> Decimal | None:
    """An approximate figure in months or years ("about 3 months") against a duration in days or weeks: the
    duration in the reply's unit by the mean month (the reply's own rounding then decides: 90 days is about 3
    months). Only for a figure the words mark as approximate; an exact month is never a number of days."""
    dims = {UNITS[unit][0], UNITS[target][0]}
    if dims != {'duration', 'calendar_duration'}:
        return None
    month = _MONTH_DAYS * UNITS['day'][1]
    if UNITS[unit][0] == 'duration':
        return amount * UNITS[unit][1] / month / UNITS[target][1]
    return amount * UNITS[unit][1] * month / UNITS[target][1]


def _money_codes(v: Value, currency: str | None) -> tuple:
    """The currencies a written amount may be: the business's when the sign or name it uses is one of them."""
    cands = v.currencies or ((v.currency,) if v.currency else ())
    if currency and currency in cands:
        return (currency,)
    if len(cands) > 1 and v.text and not v.text[:1].isdigit() and not v.text[:1].isalpha():
        return cands[:1]                              # a shared sign: its first currency
    return cands


def _equal(r: Value, s: Value, src: _Sources, tz: str, today: date, currency: str | None):
    """Is source value `s` the reply's value `r`, by the rule of r's kind? None: s is not of a kind r is compared
    with (a time of day is never a count, a count never a year, money never a bare quantity). False or True
    otherwise; for a time, 'undated' as in _time_equal."""
    k = r.kind
    if k == 'time':
        return _time_equal(r, s, src, tz, today) if s.kind == 'time' else None
    if k == 'date':
        if s.kind not in ('date', 'time'):
            return None
        if s.kind == 'time' and not s.date_at:
            return None
        if r.day is not None and not r.month:
            # a day of the month with no month ("on the 18th"): the day of the source's dates
            if s.kind == 'date' and not s.month:
                return (s.day == r.day) if s.day is not None else None
            days = _days_of(s, src, tz, today)
            return any(d == r.day for _, _, d in days) if days else None
        if s.kind == 'date' and not (s.month or s.weekday is not None or s.weekdays):
            return None
        return _date_equal(r, s, src, tz, today)
    if k == 'year':
        ys = _years_in(s)
        return (r.year in ys) if ys else None
    if k == 'season':
        return (tuple(s.years) == tuple(r.years)) if s.kind == 'season' else None
    if k == 'decade':
        ys = _years_in(s)
        return any(r.span_years[0] <= y <= r.span_years[1] for y in ys) if ys else None
    if k == 'phone':
        if s.kind != 'phone':
            return None
        a, b = r.token[-9:], s.token[-9:]
        return a == b
    if k in ('id', 'version', 'address'):
        if s.kind not in ('id', 'version', 'address', 'phone') and not (s.kind == 'number' and s.whole):
            return None
        theirs = s.token or re.sub(r'\D', '', s.text)
        ours = r.token
        return bool(theirs) and (ours == theirs or re.sub(r'\D', '', ours) == theirs and not re.search(r'[A-Z]', theirs))
    if r.amount is None:
        return None
    if k == 'money':
        if s.kind == 'money':
            codes = set(_money_codes(r, currency))
            theirs = set(_money_codes(s, currency)) if (s.currency or s.currencies) else ({currency} if currency else set())
            return bool(codes & theirs) and _same_amount(r, s.amount, s_bound=s.approx)
        return None
    if k == 'percent':
        if s.kind == 'percent':
            return _same_amount(r, s.amount, s_bound=s.approx)
        if s.kind == 'number' and not s.whole and s.amount is not None and s.amount < 1:
            return _same_amount(r, s.amount * 100)
        return None
    if k == 'quantity':
        if s.kind != 'quantity':
            return None
        conv = _to_unit(s.amount, s.unit, r.unit)
        if conv is None and r.approx == 'about':
            conv = _calendar_approx(s.amount, s.unit, r.unit)
        if conv is None:
            return None
        return _same_amount(r, conv, converted=s.unit != r.unit, s_bound=s.approx)
    if k == 'number':
        if s.kind == 'number' and s.amount is not None:
            return _same_amount(r, s.amount, s_bound=s.approx)
        if s.kind in ('id', 'address', 'ordinal'):      # "Your room is 512" for `room: 512`
            return s.amount == r.amount if s.amount is not None else r.whole and s.token == str(int(r.amount))
        return None
    return None


def _support_only(r: Value, s: Value, currency: str | None = None) -> bool:
    """What supports a reply value but never makes it wrong: a bare reply number that a source states with its unit,
    currency or percent sign ("4.8 million" for $4.8M, "0.15" for 15%) or as the first part of a score ("4.7-star"
    for 4.7 out of 5); an amount of money that a bare source number in a record naming its currency holds."""
    if r.kind == 'money' and s.kind == 'number' and s.amount is not None and r.amount is not None:
        # a field's currency comes from its own name or its record's currency field, never from the business's
        # (DESIGN 2.1 rule 9, L2): a count such as steps_total never supports "$4"; the business currency is the
        # currency of a bare number of prose
        theirs = set(s.currencies) | ({currency} if currency and not s.typed else set())
        return bool(set(_money_codes(r, currency)) & theirs) and _same_amount(r, s.amount)
    if r.kind != 'number' or r.amount is None:
        return False
    if s.kind == 'percent' and s.amount is not None and not r.whole and r.amount < 1:
        return _same_amount(r, s.amount / 100)
    if s.kind == 'ratio' and s.ratio:
        return s.ratio[0] == r.amount
    if s.kind not in ('money', 'quantity', 'percent') or s.amount is None:
        return False
    return _same_amount(r, s.amount)


# ------------------------------------------------------------------ is a figure given?

# kinds that are no claim on their own: an ordinal in prose ("the 3rd time"), a ratio or score
_FREE_KINDS = frozenset({'ordinal', 'ratio'})


def sources_of(texts, lang: str = 'en', tz: str = UTC, now: datetime | None = None) -> _Sources:
    """Every source text of a turn read into typed values, once (`_sources` keeps it)."""
    return _sources(tuple(str(t or '') for t in texts or ()), lang or 'en', tz or UTC, _today(tz or UTC, now))


def amount_value(text: str, at: int, end: int, amount: Decimal | None, currency: str | None) -> Value:
    """An amount the money reader found (services/agent/figures.py `amounts`) as a value of a reply; no amount when
    it could put no one value on it."""
    digits = amount.as_tuple() if amount is not None else None
    return Value('money', text, at, end, amount=amount, currency=currency, currencies=(currency,) if currency else (),
                 **({'step': Decimal(1).scaleb(min(0, digits.exponent)), 'sig': len(digits.digits)} if digits else {}))


def names_only(text: str, currency: str | None, lang: str = 'en') -> bool:
    """Does this text beside an amount ("in US dollars") only name the amount's own currency again: no digit and no
    scale word, which would make it another amount?"""
    if not currency or _currencies_in(text, lang) != {currency}:
        return False
    g = _grammar(lang)
    scales = {str(k).lower() for k in (*g['scale'], *g['scale_money'])}
    return not re.search(r'\d', text) and not scales & set(re.findall(r'[^\W\d_]+', text.lower()))


def given(value: Value, src: _Sources, tz: str = UTC, *, now: datetime | None = None, currency: str | None = None,
          lang: str = 'en', worked=()) -> bool:
    """Is this figure of a reply one of the figures given: a value of its kind in anything the
    turn read or the person wrote equals it, at the precision it is written with, or code worked it out (`worked`: the
    results of calculations)? Whose figure it is, is never asked: code cannot read that from a sentence. What is no
    claim on its own is given: an ordinal, a ratio, a step number or a code, a relative day, a day judged with the time
    it is bound to."""
    tz, lang = tz or UTC, lang or 'en'
    today = _today(tz, now)
    return _given(value, src, tz, today, currency, lang, worked)


def _given(value: Value, src: _Sources, tz: str, today: date, currency, lang: str, worked) -> bool:
    k = value.kind
    if k in _FREE_KINDS or (k == 'id' and value.claim != 'record'):
        return True
    if k == 'date':
        if value.bound or value.relative:
            return True
        if not weekday_matches(value, today):
            return False                                # a weekday its date does not have
        if value.days:                                  # a range of days: both of its ends
            return all(_given(replace(value, days=(), options=(d,), year=d[0], month=d[1], day=d[2]), src, tz, today,
                              currency, lang, worked) for d in (value.days[0], value.days[-1]))
    if k == 'time' and value.dates_at:                  # "12/11 at 9:36": with either reading of its date
        return any(_given(replace(value, date_at=at, dates_at=()), src, tz, today, currency, lang, worked)
                   for at in value.dates_at)
    if k in ('number', 'money', 'percent', 'quantity') and value.amount is not None and any(
            _decimal_ok(w) and _same_amount(value, Decimal(str(w))) for w in worked or ()):
        return True
    if k == 'quantity' and value.ahead and _ahead_hits(value, src, tz, today):
        return True
    week = value.weekdays or (() if value.weekday is None else (value.weekday,))
    if k == 'date' and week and not value.month and not value.excluded and any(
            s.excluded and not set(week) & set(s.excluded) for s in src.by_kind.get('date', ())):
        return True                                     # "Sunday to Friday" for a source's "closed on Saturday"
    if k == 'year' and value.year == today.year:
        return True                                     # this year on the business's clock
    if k == 'version' and any(re.search(r'(?<![\d.])' + re.escape(value.token) + r'(?![\d]|\.\d)', t) for t in src.texts):
        return True
    if k in ('id', 'address') and value.token and value.token in src.tokens:
        return True
    if k == 'phone' and value.token and value.token[-9:] in src.digits:
        return True
    undated = False
    for n, s in enumerate(src.of_kinds(_CANDIDATES.get(k, ()))):
        if n % 128 == 0:
            limits.tick()
        eq = _equal(value, s, src, tz, today, currency)
        if eq is True or _support_only(value, s, currency):
            return True
        undated |= eq == 'undated'
    if k == 'number' and value.hours and src.by_kind.get('time'):     # "at 9" for a source's 09:00
        return any(_given(replace(value, kind='time', amount=None, hour=h, minute=0, hours=()), src, tz, today,
                          currency, lang, worked) for h in value.hours)
    if k == 'time' and not value.minute and not undated:               # "9:00" for the person's "at 9"
        undated = any(set(s.hours) & set(value.hours or (value.hour,)) for s in src.by_kind.get('number', ()))
    if undated:                                         # its day is judged as a date of its own
        return _date_alone(value, src, tz, today, currency, lang)
    if k == 'season' and not src.by_kind.get('season'):  # no season in any source: one of its years
        return any(_given(replace(value, kind='year', year=y, years=()), src, tz, today, currency, lang, worked)
                   for y in value.years)
    return False


def _date_alone(r: Value, src: _Sources, tz: str, today: date, currency, lang: str) -> bool:
    """A time whose source gives no date: the date or weekday bound to it is judged as a date of its own."""
    if r.date_at:
        y, mo, d = r.date_at
        probe = Value('date', '', 0, year=y, month=mo, day=d, weekday=r.weekday_at, options=((y, mo, d),))
    elif r.weekday_at is not None:
        probe = Value('date', '', 0, weekday=r.weekday_at)
    else:
        return True
    return _given(probe, src, tz, today, currency, lang, ())


def _ahead_hits(v: Value, src: _Sources, tz: str, today: date) -> bool:
    """"in 16 days": the day it reaches from today on the business's clock is a day the sources give."""
    if UNITS[v.unit][0] != 'duration':
        return False
    seconds = v.amount * UNITS[v.unit][1]
    if seconds % 86400:
        return False
    day = today + timedelta(days=int(seconds // 86400))
    return _day_in((day.year, day.month, day.day), src.days(tz, today))


def _decimal_ok(x) -> bool:
    try:
        return _number_ok(Decimal(str(x)))
    except (InvalidOperation, ValueError):
        return False


def spelled_amounts(text: str, lang: str = 'en') -> list:
    """The whole numbers a text writes in words (the language file's `spelled_numbers`: "three shops" gives 3), as
    Decimals in order. Read for the calculator's coverage of the person's amounts only (S18 - TRUTH-SCOPE DESIGN 7.3
    point 4): a reply's spelled number is still no figure of the reply's check."""
    return [value for _, _, value in spelled_runs(text, lang)]


def spelled_runs(text: str, lang: str = 'en') -> list:
    """Each number a text writes in words, as (start, end, Decimal) in order: the one reader of spelled numbers
    (spelled_amounts reads its values; S18 - DRAFTS-NO-PROMISE reads the places too, to judge an offer's amount)."""
    w = words(lang)
    table = w.get('spelled_numbers') or {}
    scales = w.get('spelled_scales') or {}
    if not table and not scales:
        return []
    lower = {' '.join(str(k).lower().split()): Decimal(str(v)) for k, v in table.items()}
    big = {' '.join(str(k).lower().split()): Decimal(str(v)) for k, v in scales.items()}
    rx = re.compile(r'(?<!\w)(' + _alt([*table, *scales]) + r')(?!\w)', re.I)
    joiners = {' '.join(str(j).lower().split()) for j in w.get('spelled_joiners') or ()}
    text = str(text or '')
    # a run of spelled words is one number ("twelve hundred", "two thousand five hundred", "twenty-five"): words
    # next to each other (a space or a hyphen between), or a joiner of the language after a scale ("one hundred and
    # five"); a scale multiplies what is before it
    runs, last, last_end = [], None, -1
    for m in rx.finditer(text):
        got = ' '.join(m.group(1).lower().split())
        gap = text[last_end:m.start()] if last is not None else None
        joined = gap is not None and (re.fullmatch(r'\s+|-', gap) is not None or (
            last in big and ' '.join(gap.lower().split()) in joiners and gap[:1].isspace() and gap[-1:].isspace()))
        if joined:
            runs[-1][2].append(got)
            runs[-1][1] = m.end()
        else:
            runs.append([m.start(), m.end(), [got]])
        last, last_end = got, m.end()
    out = []
    for a, b, run in runs:
        total, current = Decimal(0), None
        for got in run:
            if got in big:
                base = current if current is not None else Decimal(1)
                if big[got] < 1000:
                    current = base * big[got]
                else:
                    total, current = total + base * big[got], None
            else:
                current = (current or Decimal(0)) + lower.get(got, Decimal(0))
        out.append((a, b, total + (current or Decimal(0))))
    return out


__all__ = ['Value', 'values_in', 'reply_values', 'zone_context', 'sources_of', 'given', 'weekday_matches', 'words',
           'has_words', 'month_context', 'KINDS']
