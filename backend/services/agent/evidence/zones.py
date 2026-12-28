"""The zone a word beside a time names (CONTRACT 6.1, B2 part A fix round 2).

    from services.agent.evidence import zones
    found = zones.mentions(text, 'en', tz)     # every zone named in a text: (start, end, keys, how, free)
    tzinfo = zones.zone('Europe/Paris')

A zone is named by:
  - a zone word of the language (data/<lang>.json "zones": "ET", "Eastern", "Pacific Time", "UTC", ...),
  - an abbreviation of the system's zone database ("CET", "JST", "PST", ...), read from the zone data at run time,
  - an offset ("UTC-5", "GMT-05:00"), an IANA name ("Europe/Paris"),
  - the words of the business's clock ("your time", "local time"): the business's zone,
  - a place: "<place> time" ("Paris time", "UK time") or "in <place>" right after a time or at the start of a clause
    ("In Paris that is 10 PM"). Places are the cities of the zone database and the countries of its country table
    (zone.tab, iso3166.tab), plus the aliases of the language file ("UK", "USA").

A word that names more than one zone (an abbreviation several regions use, a country with several zones) keeps every
candidate; `resolve` narrows them: the business's zone when it is one of them, else the zones the sources use, else
the language file's own reading of the word, else every candidate is tried (CONTRACT 6.1: "zones tried", restricted
to what the word can mean). Zones with the same rules all year are one candidate. Daylight saving comes from the zone
database, never from a fixed offset. No zone, place or language word is written in this module.
"""
from __future__ import annotations

import functools
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, available_timezones

from services.agent.evidence.lexicon import alt, words
from services.locale_defaults import COUNTRY_CODES

UTC = 'UTC'
AREAS = ('Africa', 'America', 'Asia', 'Atlantic', 'Australia', 'Europe', 'Indian', 'Pacific')
_PROBES = tuple(datetime(y, m, d, 12, tzinfo=timezone.utc) for y in (2025, 2026, 2027) for m in range(1, 13)
                for d in (1, 15))


def zone(key: str | None):
    """The tzinfo of a zone key ('UTC', an IANA name, 'UTC+hh:mm'), or None."""
    if not key:
        return None
    if key == UTC:
        return timezone.utc
    m = re.fullmatch(r'UTC([+-])(\d{2}):(\d{2})', key)
    if m:
        delta = timedelta(hours=int(m.group(2)), minutes=int(m.group(3)))
        return timezone(delta if m.group(1) == '+' else -delta)
    return _zoneinfo(key)


@functools.lru_cache(maxsize=1024)
def _zoneinfo(key: str):
    try:
        return ZoneInfo(key)
    except Exception:  # noqa: BLE001 - an unknown zone is no zone
        return None


def offset_key(sign: str, hours: str, minutes: str | None) -> str:
    return f'UTC{sign}{int(hours):02d}:{int(minutes or 0):02d}'


@functools.lru_cache(maxsize=1)
def _canonical() -> tuple:
    """The zone database's own zones (zone.tab: no links, no old names); every zone when the table is missing."""
    listed = sorted({row[2] for row in _tab('zone.tab') if len(row) >= 3})
    return tuple(listed or sorted(k for k in available_timezones() if k.split('/', 1)[0] in AREAS))


def _tab(name: str) -> list[list[str]]:
    """A table of the zone database (zone.tab, iso3166.tab): the tzdata package's, else the system's."""
    text = ''
    try:
        from importlib import resources
        text = resources.files('tzdata').joinpath('zoneinfo').joinpath(name).read_text(encoding='utf-8')
    except Exception:  # noqa: BLE001 - fall back to the system's zone data
        for root in ('/usr/share/zoneinfo', '/usr/lib/zoneinfo', '/usr/share/lib/zoneinfo'):
            p = Path(root) / name
            if p.is_file():
                text = p.read_text(encoding='utf-8')
                break
    return [line.split('\t') for line in text.splitlines() if line and not line.startswith('#')]


@functools.lru_cache(maxsize=1)
def _countries() -> tuple[dict, dict]:
    """(country code -> its zones, country code -> its names) from the zone database's tables."""
    zones_of: dict[str, list[str]] = {}
    for row in _tab('zone.tab'):
        if len(row) >= 3 and row[0] in COUNTRY_CODES:
            zones_of.setdefault(row[0], []).append(row[2])
    names: dict[str, list[str]] = {}
    for row in _tab('iso3166.tab'):
        if len(row) >= 2 and row[0] in COUNTRY_CODES:
            name = row[1].strip()
            out = [name]
            m = re.fullmatch(r'(.+?)\s*\((.+)\)', name)
            if m:
                out.append(m.group(1).strip())
            names[row[0]] = out
    return zones_of, names


@functools.lru_cache(maxsize=8)
def places(lang: str = 'en') -> dict:
    """Place name -> its zone keys: the zone database's cities and countries, and the language file's aliases."""
    w = words(lang)
    excluded = set(w.get('place_excluded', ()))
    out: dict[str, list[str]] = {}
    for key in _canonical():
        name = key.rsplit('/', 1)[-1].replace('_', ' ')
        if name not in excluded and len(name) > 2:
            out.setdefault(name, []).append(key)
    zones_of, names = _countries()
    for code, names_of in names.items():
        for name in names_of:
            if name not in excluded and code in zones_of and len(name) > 1:
                out.setdefault(name, []).extend(zones_of[code])
    for alias, code in (w.get('country_aliases') or {}).items():
        if code in zones_of:
            out.setdefault(alias, []).extend(zones_of[code])
    return {k: tuple(dict.fromkeys(v)) for k, v in out.items()}


@functools.lru_cache(maxsize=1)
def abbreviations() -> dict:
    """Abbreviation -> the zones that use it, from the zone database ("CET", "JST", "PST", ...)."""
    out: dict[str, list[str]] = {}
    for key in _canonical():
        z = _zoneinfo(key)
        if z is None:
            continue
        for probe in (datetime(2026, 1, 15, 12), datetime(2026, 7, 15, 12)):
            name = probe.replace(tzinfo=z).tzname() or ''
            if re.fullmatch(r'[A-Z]{2,5}', name) and key not in out.get(name, ()):
                out.setdefault(name, []).append(key)
    return {k: tuple(v) for k, v in out.items()}


@functools.lru_cache(maxsize=2048)
def rules_of(key: str) -> tuple:
    """A zone's offsets over three years: two zones with the same rules are one candidate."""
    z = zone(key)
    if z is None:
        return (key,)
    return tuple(int(p.astimezone(z).utcoffset().total_seconds()) for p in _PROBES)


def same_zone(a: str, b: str) -> bool:
    return a == b or rules_of(a) == rules_of(b)


def resolve(candidates, *, tz: str | None = None, used=(), preferred: str | None = None) -> tuple:
    """The zones an ambiguous word is read as (module doc): the business's zone, else the zones the sources use,
    else the language file's reading, else every candidate (one per set of rules)."""
    cands = tuple(dict.fromkeys(candidates or ()))
    if len(cands) <= 1:
        return cands
    if tz and any(same_zone(c, tz) for c in cands):
        return (tz,)
    hit = [u for u in dict.fromkeys(used or ()) if any(same_zone(c, u) for c in cands)]
    if hit:
        return tuple(hit)
    if preferred:
        return (preferred,)
    groups: dict[tuple, str] = {}
    for c in cands:
        groups.setdefault(rules_of(c), c)
    return tuple(groups.values())


@functools.lru_cache(maxsize=8)
def _grammar(lang: str) -> dict:
    w = words(lang)
    table = {str(k): v for k, v in (w.get('zones') or {}).items()}
    pl = places(lang)
    return {
        'table': table,
        'words_re': re.compile(r'(?<![\w/])(' + alt(table) + r')(?![\w/])') if table else None,
        'abbr_re': re.compile(r'(?<![\w/])([A-Z]{2,5})(?![\w/])'),
        'clock_re': re.compile(r'(?<![\w])(?:' + alt(w.get('business_clock') or ()) + r')(?![\w])', re.I)
        if w.get('business_clock') else None,
        'offset_re': re.compile(r'\s?([+-])(\d{1,2})(?::?(\d{2}))?(?![\d:])'),
        'iana_re': re.compile(r'(?<![\w/])((?:' + '|'.join(AREAS) + r')/[A-Za-z_]+(?:/[A-Za-z_]+)?)(?![\w/])'),
        'place_re': re.compile(r'(?<![\w])(' + alt(pl) + r')(?![\w])') if pl else None,
        'after': [str(x) for x in (w.get('zone_place_after') or ())],
        'before': [str(x) for x in (w.get('zone_place_before') or ())],
    }


def _word_zones(word: str, lang: str) -> tuple[tuple, str | None]:
    """The zones a zone word or abbreviation names, and the language file's own reading of it (or None)."""
    g = _grammar(lang)
    preferred = g['table'].get(word)
    found = list(abbreviations().get(word, ()))
    if preferred:
        found = [preferred] + [f for f in found if f != preferred]
    return tuple(dict.fromkeys(found)), preferred


@functools.lru_cache(maxsize=2048)
def mentions(text: str, lang: str = 'en', tz: str = UTC) -> tuple:
    """Every zone named in a text, in order: (start, end, zone keys, preferred key or None, how, free). `how`:
    'word', 'abbr', 'offset', 'iana', 'clock', 'place'. `free`: True when it may bind to a time anywhere in its unit
    (an abbreviation, the business's clock, "<place> time", an IANA name, "In <place>" opening a clause); 'after'
    for "in <place>" inside a clause: it binds to a time before it in its unit ("11:30 AM on Saturday in Sydney"),
    never to one after it ("the fair in Berlin opens at 9:00" is not read on Berlin's clock); False for a bare zone
    name ("Eastern"): only the time right before it."""
    g = _grammar(lang)
    out = []
    taken: list[tuple[int, int]] = []

    def free_span(a, b):
        return all(b <= x or a >= y for x, y in taken)

    def add(a, b, keys, preferred, how, free):
        if keys and free_span(a, b):
            out.append((a, b, tuple(keys), preferred, how, free))
            taken.append((a, b))

    for m in g['iana_re'].finditer(text):
        if zone(m.group(1)) is not None:
            add(m.start(), m.end(), (m.group(1),), m.group(1), 'iana', True)
    if g['place_re'] is not None:
        pl = places(lang)
        for m in g['place_re'].finditer(text):
            name = m.group(1)
            after = re.match(r'\s+(' + alt(g['after']) + r')(?![\w])', text[m.end():m.end() + 16], re.I) \
                if g['after'] else None
            before = re.search(r'(?:^|(?<=[\s(]))(' + alt(g['before']) + r')\s+$', text[max(0, m.start() - 8):m.start()],
                               re.I) if g['before'] else None
            if after:
                add(m.start(), m.end() + after.end(), pl[name], None, 'place', True)
            elif before:
                lead = max(0, m.start() - 8) + before.start()
                opens = not text[:lead].strip() or bool(re.search(r'[.!?;:\n,]\s*$', text[:lead]))
                add(lead, m.end(), pl[name], None, 'place', True if opens else 'after')
    if g['clock_re'] is not None:
        for m in g['clock_re'].finditer(text):
            add(m.start(), m.end(), (tz,), tz, 'clock', True)
    if g['words_re'] is not None:
        for m in g['words_re'].finditer(text):
            word = m.group(1)
            keys, preferred = _word_zones(word, lang)
            end = m.end()
            off = g['offset_re'].match(text, end)
            if off and preferred == UTC:
                key = offset_key(off.group(1), off.group(2), off.group(3))
                add(m.start(), off.end(), (key,), key, 'offset', True)
                continue
            free = bool(re.fullmatch(r'[A-Z]{2,5}', word)) or len(word.split()) > 1
            add(m.start(), end, keys, preferred, 'word', free)
    tokens = [m for m in g['abbr_re'].finditer(text) if m.group(1) not in g['table']]
    abbr = abbreviations() if tokens else {}
    for m in tokens:
        if m.group(1) in abbr:
            keys, preferred = _word_zones(m.group(1), lang)
            add(m.start(), m.end(), keys, preferred, 'abbr', True)
    return tuple(sorted(out))


@functools.lru_cache(maxsize=8)
def _named_re(lang: str):
    """Every place a text may name anywhere ("the Bangalore team", "the Chicago office"): the zone database's cities
    and countries, the language file's country aliases and its cities with their countries (place_countries)."""
    w = words(lang)
    zones_of, _ = _countries()
    table = dict(places(lang))
    for name, code in (w.get('place_countries') or {}).items():
        if code in zones_of:
            table[name] = tuple(zones_of[code])
    pattern = re.compile(r'(?<![\w])(' + alt(table) + r')(?![\w])') if table else None
    return pattern, table


@functools.lru_cache(maxsize=2048)
def places_named(text: str, lang: str = 'en') -> tuple:
    """The zones of every place a text names anywhere in it, in order."""
    pattern, table = _named_re(lang)
    if pattern is None:
        return ()
    out = []
    for m in pattern.finditer(text or ''):
        out.extend(table[m.group(1)])
    return tuple(dict.fromkeys(out))


@functools.lru_cache(maxsize=2048)
def site_zones(text: str, lang: str = 'en') -> tuple:
    """The zones of the country a text's web address ends with ("https://example.in/..."), when it names one."""
    generic = {str(x).lower() for x in words(lang).get('generic_web_endings') or ()}
    zones_of, _ = _countries()
    out = []
    for m in re.finditer(r'https?://(?:[\w-]+\.)+([a-z]{2})(?=[/:?#\s]|$)', text or '', re.I):
        code = m.group(1).upper()
        if m.group(1).lower() not in generic and code in zones_of:
            out.extend(zones_of[code])
    return tuple(dict.fromkeys(out))


def continues_a_time(word: str, rest: str, lang: str = 'en') -> bool:
    """Does the text `rest` (starting with `word`) name a zone right away (a sentence goes on after "p.m.")?"""
    head = rest.lstrip(' \t(')
    if any(re.match(re.escape(b) + r'\s', head, re.I) for b in _grammar(lang)['before']):
        return False                                    # "In Paris ..." opens a new sentence
    for a, _, _, _, _, _ in mentions(head[:60], lang, UTC):
        if a == 0:
            return True
    return False


_WARMED: set = set()


def warm(lang: str = 'en') -> None:
    """Build the zone tables (the zone database's abbreviations, its places, the patterns) in a background thread,
    once per process: the first reply of a process then does not wait for them on the event loop. The request that
    imports the ladder starts it; its model call takes far longer than the tables."""
    if lang in _WARMED:
        return
    _WARMED.add(lang)
    import threading

    def build():
        try:
            places(lang)
            abbreviations()
            _grammar(lang)
            _named_re(lang)
        except Exception:  # noqa: BLE001 - a table that cannot be built now is built when it is first needed
            pass
    threading.Thread(target=build, name='truth-zone-tables', daemon=True).start()


__all__ = ['zone', 'offset_key', 'places', 'abbreviations', 'resolve', 'mentions', 'same_zone', 'rules_of', 'warm',
           'continues_a_time', 'places_named', 'site_zones', 'UTC']
