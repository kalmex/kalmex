"""The truth check's words per language (data/<lang>.json) and its language-neutral tables (data/currencies.json)."""
from __future__ import annotations

import functools
import json
import re
from pathlib import Path

DATA = Path(__file__).resolve().parent / 'data'
DEFAULT = 'en'


def _name(lang: str | None) -> str:
    return re.sub(r'[^a-z]', '', str(lang or DEFAULT).lower())[:8] or DEFAULT


@functools.lru_cache(maxsize=32)
def has_words(lang: str | None) -> bool:
    """Is there a data file for this language? Without one the words around a figure cannot be read."""
    return (DATA / f'{_name(lang)}.json').is_file()


@functools.lru_cache(maxsize=8)
def words(lang: str = DEFAULT) -> dict:
    """The words of a language; the default language's when there is no file for it (has_words says which)."""
    path = DATA / f'{_name(lang)}.json'
    if not path.is_file():
        path = DATA / f'{DEFAULT}.json'
    return json.loads(path.read_text(encoding='utf-8'))


@functools.lru_cache(maxsize=1)
def currencies() -> dict:
    """The currencies beyond the defaults table: ISO codes, signs, shared signs (language-neutral)."""
    return json.loads((DATA / 'currencies.json').read_text(encoding='utf-8'))


@functools.lru_cache(maxsize=1)
def calendar() -> dict:
    """The calendar factors between a calendar unit and a duration unit (data/calendar.json, language-neutral)."""
    return json.loads((DATA / 'calendar.json').read_text(encoding='utf-8'))


@functools.lru_cache(maxsize=1)
def sources() -> dict:
    """The writer table of the tagged sources (data/sources.json, language-neutral: S18 - TRUTH-SCOPE B6): who writes
    each field the truth check reads."""
    return json.loads((DATA / 'sources.json').read_text(encoding='utf-8'))


def alt(items) -> str:
    """A regex alternation of literal words, longest first."""
    return '|'.join(re.escape(i) for i in sorted({str(i) for i in items if str(i)}, key=len, reverse=True))


def grouped(ordered, fold: bool = True) -> str:
    """The alternation of `ordered` (literal words, already in their order of preference) grouped by first character,
    each group behind a lookahead on that character: the same matches with the same preference (only words that begin
    with the same character can match at one place, and each group keeps their order), without trying every word at
    every place. `fold`: the pattern runs case-insensitively (the groups are keyed by the lower-case character).
    Since FIGURES-F1 the money marks hold every generated currency form, and a plain alternation of them was most of
    the reader's time (CHECK-OPTB-FIX3C High 4, the fuzz run)."""
    groups: dict[str, list[str]] = {}
    for item in ordered:
        if item:
            groups.setdefault(item[0].lower() if fold else item[0], []).append(item)
    if len(groups) < 2:
        return '|'.join(re.escape(i) for g in groups.values() for i in g)
    return '|'.join('(?=' + re.escape(k) + ')(?:' + '|'.join(re.escape(i) for i in g) + ')' for k, g in groups.items())


def alt_grouped(items) -> str:
    """alt(items), grouped by first character (case-insensitive patterns): the same matches, faster on long lists."""
    return grouped(sorted({str(i) for i in items if str(i)}, key=len, reverse=True), fold=True)


__all__ = ['words', 'has_words', 'currencies', 'calendar', 'sources', 'alt', 'grouped', 'alt_grouped']
