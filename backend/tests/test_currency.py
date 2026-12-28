"""Money displays in the report currency honestly: real conversion, named rate, records untouched."""

import asyncio
import logging
import types

from services import currency


def check(label, condition):
    if not condition:
        raise AssertionError(label)
    print("PASS " + label)


class _Client:
    """A stand-in for httpx.AsyncClient: each feed address answers from `answers` (or raises)."""
    answers: dict = {}
    calls: list = []

    def __init__(self, *a, **k): ...
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False

    async def get(self, url, *a, **k):
        _Client.calls.append(url)
        body = _Client.answers.get(url)
        if body is None:
            raise RuntimeError("feed down")
        return types.SimpleNamespace(json=lambda: body, raise_for_status=lambda: None)


def _feeds(*bodies):
    """Answer the defaults table's market feeds in order with these bodies (None = that feed is down)."""
    from services import locale_defaults
    urls = [t.format(base="USD") for t in locale_defaults.MARKET_FEEDS]
    _Client.answers = {u: b for u, b in zip(urls, bodies) if b is not None}
    _Client.calls = []
    currency._cache.clear()


async def main():
    import time
    import httpx
    from services import tenancy
    from unittest.mock import patch

    old_cache = currency._cache.copy()
    client = patch.object(httpx, "AsyncClient", _Client)
    client.start()
    try:
        # Seed the cache: no feed is asked while it is fresh.
        currency._cache.clear()
        currency._cache["per_usd"] = (time.time(), {"USD": 1.0, "ILS": 3.65, "EUR": 0.8})
        converted = await currency.convert(1300, "ILS", "USD")
        check("an amount in the business's currency converts at the named rate",
              converted["amount"] == round(1300 / 3.65, 2) and abs(converted["rate"] - 1 / 3.65) < 1e-12
              and converted["rate_source"] == "daily" and converted["usd"] == converted["amount"])
        check("...into the workspace's report currency by default",
              (await currency.convert(1300))["currency"] == "USD")
        r, source = await currency.rate("EUR", "USD")
        check("any pair is a cross rate: units of `to` per one unit of `from`",
              abs(r - 1.25) < 1e-12 and source == "daily")
        r, _ = await currency.rate("EUR", "ILS")
        check("...between two currencies that are not dollars too", abs(r - 3.65 / 0.8) < 1e-12)
        check("a sign or word is read as its currency", (await currency.rate("€", "dollars"))[0] == r / 3.65)
        same = await currency.convert(42, "USD", "USD")
        check("the same currency is not converted", same["amount"] == 42 and same["rate_source"] == "same currency")
        unknown = await currency.convert(5, "XYZ", "USD")
        check("an unknown currency is not converted, and says so",
              unknown["amount"] is None and "XYZ" in unknown["reason"])
        check("no amount converts to nothing, not to zero", (await currency.convert(None, "ILS"))["amount"] is None)

        # A New York workspace counts in US dollars; a euro amount converts into them.
        with tenancy.workspace_context("ny"):
            ny = await currency.convert(100, "EUR")
            check("a New York workspace converts into US dollars by default",
                  ny["currency"] == "USD" and ny["amount"] == 125.0)
            check("...and its own currency is the default source", (await currency.rate())[0] == 1.0)

        # Live feeds: the first plausible answer wins; an absurd value is never used.
        _feeds({"rates": {"ILS": 30.0, "EUR": 0.9}}, {"rates": {"ILS": 3.1, "EUR": 0.92}})
        r, source = await currency.rate("USD", "ILS")
        check("an implausible feed is skipped for the next one", r == 3.1 and source == "daily"
              and len(_Client.calls) == 2)
        _feeds({"rates": {"ILS": 3.0, "JPY": 99999}})
        r, source = await currency.rate("USD", "ILS")
        check("a plausible rate is used even when another rate in the feed is broken", r == 3.0)
        r, source = await currency.rate("USD", "JPY")
        check("...while the broken one falls back to the fixed table, labelled fixed",
              r == 150.0 and source == "fixed")

        # Feeds dead -> the fixed fallback is used and LABELLED fixed, never passed off as daily.
        _feeds(None, None)
        r, source = await currency.rate("ILS", "USD")
        check("dead feeds fall back to the fixed rate and say so",
              abs(r - 1 / 3.65) < 1e-12 and source == "fixed")
        conv = await currency.convert(100, "ILS", "USD")
        check("a fallback conversion carries a warning the answer must speak",
              conv["rate_source"] == "fixed" and "approximate" in conv.get("warning", ""))
        asked = len(_Client.calls)
        await currency.rate("ILS", "USD")
        check("a dead feed is not asked again at once", len(_Client.calls) == asked)
        currency._cache.clear()
        currency._cache["per_usd"] = (time.time(), {"USD": 1.0, "ILS": 2.99})
        live_conv = await currency.convert(100, "ILS", "USD")
        check("a live-rate conversion carries no warning", "warning" not in live_conv)
    finally:
        client.stop()
        currency._cache.clear()
        currency._cache.update(old_cache)

    # Revenue now uses its screen's net ledger, covered by test_connected_business.
    # Currency conversion remains tested above for callers that actually need it.


def test_currency_conversion_and_fallbacks(monkeypatch):
    from tests.workspace_helpers import use_settings, use_workspace

    use_workspace(monkeypatch, "owner")
    use_settings(monkeypatch, "owner", timezone="Asia/Jerusalem", currency="ILS", report_currency="USD")
    use_settings(monkeypatch, "ny", timezone="America/New_York", currency="USD")
    asyncio.run(main())


def test_the_error_ring_records_the_exception_name(monkeypatch):
    from collections import deque
    from services import error_ring

    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", root.handlers.copy())
    monkeypatch.setattr(error_ring, "_RING", deque(maxlen=50))
    error_ring.install()
    probe = logging.getLogger("tests.currency_probe")
    try:
        raise ValueError("the real cause")
    except ValueError:
        probe.exception("BRAIN DOWN while testing")
    rows = error_ring.recent_errors(1)
    assert rows and rows[0].get("error", "").startswith("ValueError: the real cause")
