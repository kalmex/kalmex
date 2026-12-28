"""services/money.py - ONE PLACE THAT UNDERSTANDS AN AMOUNT.

Every amount is read from whatever the site, a payment notice or the owner sent, in its own currency,
and converted for display.

A business prices in its own currency (the workspace's currency, services/locale_format.currency())
and counts its totals in its report currency (lf.report_currency(); the single business of the first
era priced in its local currency and counted in dollars). So an order that arrives in one currency is
either converted at the door or it is wrong everywhere downstream. It once arrived as "$0.0" instead,
which is worse than wrong: it reads like a free job.

THREE RULES:

1. **PARSE WHAT WAS ACTUALLY SENT.** "€350", "350 EUR", "350 euros", "1,250.00", " 350 " are all
   amounts, in every sign and spelling of the defaults table (locale_defaults.CURRENCIES). The old code
   did float() on the raw value, so anything carrying a symbol or a separator raised and became ZERO -
   indistinguishable from an order genuinely worth nothing. An amount with no currency in it is in the
   workspace's currency: parse_amount returns None for its currency (so a form's own currency field can
   win), or `default` when the caller passes one, and every caller falls back to lf.currency().

2. **CONVERT ONCE, AT THE DOOR, AND KEEP THE RECEIPT.** The stored *_usd figures are US dollars by their
   name (to_usd), so every reader that already sums them stays correct with no changes; what the owner
   reads is in the report currency (to_report, shown). The original amount, its currency and the rate
   used are kept beside it - the price charged was in its own currency and that fact should survive.

3. **A MISSING AMOUNT IS NOT ZERO.** parse_amount returns None when there was nothing to read, and the
   callers say "the site did not send an amount" rather than printing 0.00.

The rates themselves (any two currencies, live feeds, the labelled fixed fallback) live in
services/currency.py.
"""

from __future__ import annotations

import logging
import re
from functools import lru_cache

from services import currency as _cur
from services import locale_defaults as _defaults
from services import locale_format as lf

logger = logging.getLogger(__name__)

# The *_usd fields (amount_usd, value_usd, money.usd) are US dollars by their name, in every workspace.
USD = 'USD'


@lru_cache(maxsize=1)
def _readers():
    """(signs longest first as (sign, code), one pattern for every code and word, {WORD: code})."""
    signs = {}
    for code, info in _defaults.CURRENCIES.items():
        sign = info.get('sign') or ''
        if sign and not sign.isalpha():
            signs.setdefault(sign, code)
    signs.update(_defaults.SIGN_OWNER)          # a shared sign belongs to its owner ($ -> US dollars)
    words = {}
    for code, info in _defaults.CURRENCIES.items():
        for word in (code, *(info.get('aliases') or ()), *[w for pair in (info.get('names') or {}).values() for w in pair]):
            words.setdefault(str(word).upper(), code)
        if (info.get('sign') or '').isalpha():
            words.setdefault(info['sign'].upper(), code)
    alternation = '|'.join(re.escape(w) for w in sorted(words, key=len, reverse=True))
    pattern = re.compile(r'(?<!\w)(?:' + alternation + r')(?!\w)', re.I)
    return sorted(signs.items(), key=lambda kv: len(kv[0]), reverse=True), pattern, words


def code_of(text) -> str | None:
    """The currency a sign, code or word names, or None ('euros' -> 'EUR', '$' -> 'USD')."""
    t = str(text or '').strip()
    if not t:
        return None
    signs, _, words = _readers()
    return dict(signs).get(t) or words.get(t.upper()) or lf.known_code(t)


def parse_amount(value, default: str | None = None) -> tuple:
    """(amount, currency) from anything a form might send. (None, None) when there is nothing to read.
    The currency is the sign, code or word in the text (a word wins over a sign: "$350 CAD" is Canadian
    dollars), else `default` (None unless the caller passes one - normally lf.currency()).

    None IS THE POINT. An order with no amount and an order worth nothing are different facts, and
    printing 0.00 for the first one is how a real job looked free on his phone."""
    if value is None:
        return None, None
    if isinstance(value, (int, float)):
        return (float(value), default) if not isinstance(value, bool) else (None, None)
    text = str(value).strip()
    if not text:
        return None, None
    signs, pattern, words = _readers()
    cur = None
    for sign, code in signs:
        if sign in text:
            cur = code
            break
    m = pattern.search(text)
    if m:
        cur = words.get(m.group(0).upper(), cur)
    # keep digits, one decimal point, and a leading minus; thousands separators are noise
    cleaned = re.sub(r"[^\d.,-]", "", text).replace(",", "")
    m = re.search(r"-?\d+(?:\.\d+)?", cleaned)
    if not m:
        return None, cur
    try:
        return float(m.group(0)), cur or default
    except ValueError:
        return None, cur


async def rate(currency: str | None = None, to: str | None = None) -> tuple:
    """(rate, source): units of `to` (the report currency by default) per one unit of `currency` (the
    workspace's currency by default). See services/currency.rate."""
    return await _cur.rate(currency, to)


async def usd_rate(currency: str) -> tuple:
    """(rate, source) - how many US dollars one unit of `currency` is worth, and where that came from
    ('same currency', 'daily', 'fixed' or 'unknown currency')."""
    return await _cur.rate(_cur.code(currency) or lf.currency(), USD)


async def to_usd(amount, currency: str | None) -> dict:
    """{usd, rate, source, original, currency} - or {usd: None} when it cannot be converted honestly.
    US dollars by name, for the stored *_usd figures; what the owner reads is to_report()/shown().

    Never guesses a currency. An unknown one comes back unconverted and SAID, because a number
    counted in the wrong currency is a lie with a decimal point. A missing currency is the workspace's."""
    if amount is None:
        return {"usd": None, "reason": "no amount"}
    cur = _cur.code(currency) or lf.currency()
    rate_, source = await usd_rate(cur)
    if rate_ is None:
        return {"usd": None, "reason": f"unknown currency {cur}", "original": amount, "currency": cur}
    out = {"usd": round(float(amount) * rate_, 2), "rate": rate_, "source": source,
           "original": float(amount), "currency": cur}
    if source == "fixed":
        out["warning"] = _cur.FIXED_WARNING
    return out


async def to_report(amount, currency: str | None = None, to: str | None = None) -> dict:
    """One amount in the workspace's report currency (or `to`): services/currency.convert."""
    return await _cur.convert(amount, _cur.code(currency) or lf.currency(), to)


def format_amount(amount, currency: str | None) -> str:
    """'€350' / '$95.50' - what he reads. The sign he priced in, not the one we count in."""
    if amount is None:
        return "no amount"
    cur = _cur.code(currency) or lf.currency()
    return lf.format_money('money', amount, cur, language='en', compact=True)


def both(original, currency: str | None, converted, to: str | None = None) -> str:
    """'€350 (~$409.50)' - the price he charged, and what Kalmex counts. Never one without the other when
    they differ, so a converted number can always be checked against the real one. `converted` is the
    amount in `to` (US dollars when `to` is not given: the third argument's original meaning); pass the
    report currency's figure from to_report(), or call shown()."""
    if original is None:
        return "no amount sent"
    cur = _cur.code(currency) or lf.currency()
    target = _cur.code(to) or USD
    if cur == target or converted is None:
        return format_amount(original, cur)
    return f"{format_amount(original, cur)} (~{format_amount(converted, target)})"


async def shown(amount, currency: str | None = None) -> str:
    """both() in the workspace's report currency: the price charged and what the workspace counts."""
    if amount is None:
        return "no amount sent"
    report = await to_report(amount, currency)
    return both(amount, report.get('original_currency') or currency, report.get('amount'), report.get('currency'))


def currency_of(lead: dict) -> str:
    """What currency a stored amount is in.

    THE DEFAULT IS THE WORKSPACE'S OWN CURRENCY, AND THAT IS A CORRECTION. Every amount the first
    business ever stored came from its price list in its own currency - the original quotes and the
    site's own pages - while the Revenue panel printed the sum with a $ in front of it. The number was
    never converted; only the sign was wrong, on every screen, since the beginning. A row that says
    which currency it is wins; anything older is what it always was: the workspace's currency.
    """
    q = (lead or {}).get("quote")
    if isinstance(q, dict):
        c = (q.get("currency") or "").strip()
        if c:
            return _cur.code(c)
    return lf.currency()

# ── THE ORIGINAL SYMBOL HELPERS, RESTORED ────────────────────────────────────────────────────────
# I OVERWROTE THIS FILE ON 2026-08-24 while adding the conversion above, and took `fmt` with it -
# the morning brief and the brief loop both imported it, and the guard suite went red on the deploy.
# The file already existed for exactly this subject; the new work belongs BESIDE it, not on top.
#
# fmt() is the plain sign formatter every money line has used since 2026-08-02: an amount already in
# the workspace's report currency, with that currency's sign. Callers that add up amounts stored in
# another currency should move to to_report()/shown() rather than printing fmt() over them.


def fmt(n, decimals: int = 0) -> str:
    try:
        v = float(n or 0)
    except (TypeError, ValueError):
        v = 0.0
    return f"{lf.sign(lf.report_currency())}{v:,.{decimals}f}"
