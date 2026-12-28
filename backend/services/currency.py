"""One home for exchange rates between any two currencies.

Every record keeps the currency it was charged in, and every workspace counts its totals in its
report currency (services/locale_format.report_currency(): its own currency unless an owner chose
another one to count in). So displays convert - but the records stay untouched, customer quotes stay
in their own currency, and every converted number names its rate, because a converted amount without
its rate is a number nobody can check.

    from services import currency
    r, source = await currency.rate('EUR', 'USD')   # units of USD per one EUR; source 'daily' | 'fixed'
    out = await currency.convert(1300, 'EUR')       # {'amount', 'currency', 'rate', 'rate_source', ...}
                                                    #   into the workspace's report currency

The rates come from the public daily market feeds of the defaults table (locale_defaults.MARKET_FEEDS,
quoted per US dollar, so any pair is a cross rate), tried in order, cached for half a day and checked
against PLAUSIBLE_PER_USD. When no feed answers, FALLBACK_PER_USD is used and LABELLED 'fixed' - a
silent fallback would let a stale rate masquerade as today's. Bookkeeping (a payment converted on its
own date) prefers an official source when one publishes the pair (locale_defaults.RATE_SOURCES; see
services/payment_fx.py, which uses official_source() and apply() here).
"""

from __future__ import annotations

import logging
import math
import time

from services import locale_defaults as defaults
from services.provider_http import tls

logger = logging.getLogger(__name__)

# Two independent daily feeds, tried in order. The first feed launched with was a single
# address that had MOVED (301) - every call failed silently and revenue converted at the
# fallback, ~20% off the real rate (caught live, 2026-08-31). One source is a single point
# of quiet wrongness.
_TTL_SECONDS = 12 * 3600
_RETRY_SECONDS = 600          # a dead feed is retried after ten minutes, not hammered
_cache: dict = {}             # 'per_usd': (fetched_at, {code: units per one US dollar}); 'failed': {code: at}
_BASE = 'USD'                 # the feeds quote every currency per one US dollar


def code(value, default: str | None = None) -> str | None:
    """A currency code from a code, sign or word ('usd', '$', 'euros'); an unknown code passes through
    upper-cased; nothing -> `default`."""
    from services import locale_format as lf
    text = str(value or '').strip()
    if not text:
        return default
    return lf.known_code(text) or text.upper()


def plausible(cur: str, per_usd) -> bool:
    """Is this many units per US dollar a believable price for `cur`?"""
    try:
        value = float(per_usd)
    except (TypeError, ValueError):
        return False
    if not math.isfinite(value) or value <= 0:
        return False
    bounds = defaults.PLAUSIBLE_PER_USD.get(cur)
    return bounds is None or bounds[0] < value < bounds[1]


async def _fetch(needed: str) -> dict | None:
    """The first feed that prices `needed` plausibly -> {code: units per US dollar}, or None."""
    import httpx
    for template in defaults.MARKET_FEEDS:
        url = template.format(base=_BASE)
        try:
            async with httpx.AsyncClient(verify=tls(), timeout=6.0, follow_redirects=True) as client:
                response = await client.get(url)
                response.raise_for_status()
                raw = (response.json() or {}).get('rates') or {}
            table = {}
            for key, value in raw.items():
                try:
                    value = float(value)
                except (TypeError, ValueError):
                    continue
                if plausible(str(key).upper(), value):
                    table[str(key).upper()] = value
            table[_BASE] = 1.0
            if needed not in table:
                raise ValueError(f'no plausible rate for {needed}')
            return table
        except Exception as exc:
            logger.warning('exchange rate feed %s unavailable: %s', url, type(exc).__name__)
    return None


async def per_usd(cur: str) -> tuple[float | None, str | None]:
    """(units of `cur` per one US dollar, 'daily' | 'fixed'), or (None, 'unknown currency')."""
    cur = code(cur)
    if cur == _BASE:
        return 1.0, None
    now = time.time()
    hit = _cache.get('per_usd')
    if hit and now - hit[0] < _TTL_SECONDS and cur in hit[1]:
        return hit[1][cur], 'daily'
    failed = (_cache.get('failed') or {}).get(cur)
    if not failed or now - failed >= _RETRY_SECONDS:
        table = await _fetch(cur)
        if table:
            _cache['per_usd'] = (now, table)
            (_cache.get('failed') or {}).pop(cur, None)
            return table[cur], 'daily'
        _cache.setdefault('failed', {})[cur] = now
    fallback = defaults.FALLBACK_PER_USD.get(cur)
    if fallback:
        return float(fallback), 'fixed'
    return None, 'unknown currency'


async def rate(frm: str | None = None, to: str | None = None) -> tuple[float | None, str]:
    """(units of `to` per one unit of `frm`, source). `frm` defaults to the workspace's currency, `to`
    to its report currency. Source: 'same currency', 'daily' (a live feed), 'fixed' (the fallback
    table, every feed down) or 'unknown currency' (rate None)."""
    from services import locale_format as lf
    a, b = code(frm) or lf.currency(), code(to) or lf.report_currency()
    if a == b:
        return 1.0, 'same currency'
    va, sa = await per_usd(a)
    vb, sb = await per_usd(b)
    if va is None or vb is None:
        return None, 'unknown currency'
    return vb / va, 'fixed' if 'fixed' in (sa, sb) else 'daily'


FIXED_WARNING = ('emergency fallback rate - the live exchange feeds did not answer; say the conversion '
                 'is approximate')


async def convert(amount, frm: str | None = None, to: str | None = None) -> dict:
    """One amount in `frm` (the workspace's currency by default) in `to` (its report currency by
    default): {'amount', 'currency', 'original', 'original_currency', 'rate', 'rate_source'}, plus a
    'warning' the answer must speak when the rate is the fixed fallback, and 'usd' when `to` is US
    dollars. {'amount': None, 'reason': ...} when it cannot be converted honestly - never zero."""
    from services import locale_format as lf
    a, b = code(frm) or lf.currency(), code(to) or lf.report_currency()
    if amount is None or amount == '':
        return {'amount': None, 'currency': b, 'reason': 'no amount'}
    try:
        original = float(amount)
    except (TypeError, ValueError):
        return {'amount': None, 'currency': b, 'reason': 'not an amount'}
    r, source = await rate(a, b)
    if r is None:
        return {'amount': None, 'currency': b, 'reason': f'unknown currency {a}', 'original': original,
                'original_currency': a}
    result = {'amount': round(original * r, lf.decimals(b)), 'currency': b, 'original': original,
              'original_currency': a, 'rate': r, 'rate_source': source}
    if b == _BASE:
        result['usd'] = result['amount']
    if source == 'fixed':
        # The label must reach the ANSWER, not only this record - a fallback rate shipped as if it
        # were today's rate while every feed was failing.
        result['warning'] = FIXED_WARNING
    return result


# ------------------------------------------------------------------ official sources (bookkeeping)

def official_source(a: str, b: str) -> tuple[str | None, dict | None]:
    """(own, source) when an official source publishes the pair a/b: its values are units of `own` per
    one unit of source['per'] (a central bank publishing its own currency per US dollar). (None, None) else."""
    for own, other in ((a, b), (b, a)):
        source = defaults.RATE_SOURCES.get(own)
        if source and source.get('per') == other:
            return own, source
    return None, None


def official_key(own: str, per: str) -> str:
    """The saved field of an official value: units of own per one `per` (a stored contract, e.g. the
    single-business era's saved payment rates)."""
    return f'{own.lower()}_per_{per.lower()}'


def factor(detail: dict, a: str, b: str) -> float | None:
    """Units of `b` per one `a` from a rate detail (an official value or a plain `rate`), or None."""
    if not isinstance(detail, dict):
        return None
    own, source = official_source(a, b)
    if own:
        value = detail.get(official_key(own, source['per']))
        if isinstance(value, (int, float)) and math.isfinite(value) and value > 0:
            return 1.0 / value if a == own else float(value)
    value = detail.get('rate')
    if isinstance(value, (int, float)) and math.isfinite(value) and value > 0:
        return float(value)
    return None


def apply(amount, detail: dict, a: str, b: str) -> float | None:
    """`amount` in `a` expressed in `b` with a rate detail, unrounded; None when the detail cannot price
    the pair. An official value is divided or multiplied the way its source quotes it, exactly as the
    saved conversions of the single-business era were computed."""
    if amount is None or not isinstance(detail, dict):
        return None
    if a == b:
        return float(amount)
    own, source = official_source(a, b)
    if own:
        value = detail.get(official_key(own, source['per']))
        if isinstance(value, (int, float)) and math.isfinite(value) and value > 0:
            return float(amount) / value if a == own else float(amount) * value
    r = factor(detail, a, b)
    return None if r is None else float(amount) * r
