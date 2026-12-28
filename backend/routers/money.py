"""routers/money.py - what one currency is worth in another today, for the screens that add money up.

The owner, 2026-08-24: "i need an auto conversion to dollars from [his own currency], also on kalmex,
no money in count."

The Revenue panel summed his orders in the browser and printed a $ in front of the result - and every
one of those amounts was in his own currency, because that is what his price list is in. The number
was never wrong; the symbol was, on every screen, from the beginning.

Rather than have the browser guess a rate (and drift from what the backend counts), it asks for the
same one `services/currency.py` uses - live, refreshed daily, with a fixed fallback that says so. One
rate, one answer, both sides. Since feature 1.3 any pair: GET /money/rate?currency=EUR&to=USD, `to`
defaulting to the workspace's report currency and `currency` to the workspace's own currency.
"""

from services.refusals import Refused
import re

from fastapi import APIRouter, Depends, Query

# services.auth, NOT routers.auth. I wrote the wrong one and the import error took the WHOLE
# BACKEND DOWN on deploy - uvicorn could not load the app at all, so every endpoint died, not
# just this one. A router that cannot be imported is not a broken feature, it is a broken server.
from services.auth import current_user
from services import currency as fx
from services import locale_format as lf
from services import money

router = APIRouter(prefix="/money", tags=["money"])


def _code(value, default):
    code = fx.code(value) or default
    if not re.fullmatch(r"[A-Z]{3}", code or ""):
        raise Refused(422, 'request_invalid', 'use a three-letter currency code (for example USD)')
    return code


@router.get("/rate")
async def rate(currency: str | None = Query(default=None, max_length=24),
               to: str | None = Query(default=None, max_length=24),
               user_id: str = Depends(current_user)):
    """{currency, to, rate, usd_per_unit, source}: `rate` is how many units of `to` one unit of
    `currency` is worth (the web app's contract), `usd_per_unit` the same in US dollars (older callers).

    `source` is not decoration: a fallback rate quietly applied to real money is how figures drift
    without anyone noticing, so the screen can say which it used ('daily', 'fixed', 'same currency'
    or 'unknown currency')."""
    frm = _code(currency, lf.currency())
    target = _code(to, lf.report_currency())
    r, src = await fx.rate(frm, target)
    usd, _ = await money.usd_rate(frm)
    return {"currency": frm, "to": target, "rate": r, "usd_per_unit": usd, "source": src}
