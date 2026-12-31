"""Which currency a sign or a word names, and what one unit of a currency is worth in US dollars.

The rates themselves (any two currencies, live feeds, the labelled fixed fallback) live in services/currency.py.
"""
from __future__ import annotations

from functools import lru_cache

from services import currency as _cur
from services import locale_defaults as _defaults
from services import locale_format as lf

USD = 'USD'


@lru_cache(maxsize=1)
def _names() -> tuple[dict, dict]:
    """({sign: code}, {WORD: code}) of the defaults table (locale_defaults.CURRENCIES)."""
    signs, words = {}, {}
    for code, info in _defaults.CURRENCIES.items():
        sign = info.get('sign') or ''
        if sign and not sign.isalpha():
            signs.setdefault(sign, code)
    signs.update(_defaults.SIGN_OWNER)          # a shared sign belongs to its owner ($ -> US dollars)
    for code, info in _defaults.CURRENCIES.items():
        for word in (code, *(info.get('aliases') or ()), *[w for pair in (info.get('names') or {}).values() for w in pair]):
            words.setdefault(str(word).upper(), code)
        if (info.get('sign') or '').isalpha():
            words.setdefault(info['sign'].upper(), code)
    return signs, words


def code_of(text) -> str | None:
    """The currency a sign, code or word names, or None ('euros' -> 'EUR', '$' -> 'USD')."""
    t = str(text or '').strip()
    if not t:
        return None
    signs, words = _names()
    return signs.get(t) or words.get(t.upper()) or lf.known_code(t)


async def usd_rate(currency: str) -> tuple:
    """(rate, source) - how many US dollars one unit of `currency` is worth, and where that came from
    ('same currency', 'daily', 'fixed' or 'unknown currency')."""
    return await _cur.rate(_cur.code(currency) or lf.currency(), USD)
