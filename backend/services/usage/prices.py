"""Prices for the usage ledger: AI tokens from services/ai/models.json (the adapters'
catalog), everything else from prices.json next to this file (dated, each provider's page cited).

    from services.usage import prices
    prices.token_cost('claude-haiku-5-5', input_tokens=1200, output_tokens=300)   # US dollars or None
    prices.tool_cost('openai:web_search', 2)                                       # US dollars
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

PATH = Path(__file__).with_name('prices.json')


@lru_cache(maxsize=1)
def table() -> dict:
    return json.loads(PATH.read_text(encoding='utf-8'))


def provider(name: str) -> dict:
    return table()['providers'].get(name) or {}


def tool(name: str) -> dict:
    return table()['tools'].get(name) or {}


def defaults() -> dict:
    """The numbers the meter uses when a call names none (prices.json meter_defaults)."""
    return table()['meter_defaults']


def unpriced_rates() -> dict:
    """Per-million input and output prices of a model nobody priced yet: deliberately high, marked estimated."""
    return defaults()['unpriced_model_per_million']


def search_request(provider_name: str, depth=None) -> tuple[int, float]:
    """(credits, dollars) of one search API request (Perplexity, Tavily) at its depth."""
    api = defaults()['search_api'][provider_name]
    credits = int(api['credits'].get(str(depth or 'basic'), api['credits']['basic']))
    return credits, credits * float(api['per_credit'])


def model_rates(model: str, input_tokens: int = 0) -> dict | None:
    """Per-million input, output and cache-read prices of a catalog model (None: not in the catalog)."""
    try:
        from services.ai import catalog
        return catalog.prices(model, input_tokens=input_tokens)
    except Exception:
        return None


def picture_rates(model: str) -> dict | None:
    """Per-million prices of a model that makes pictures: text_input, image_input, output (the picture), and text_output where
    the company also bills what the model thought. None: not in the table, so no picture is made with it."""
    return next((dict(rows[model]) for p in table()['providers'].values() if model in (rows := p.get('images_per_million') or {})), None)


def picture_cost(model: str, *, text_in: int = 0, image_in: int = 0, text_out: int = 0, image_out: int = 0) -> float | None:
    """Dollars for one picture from the token numbers of its answer."""
    rates = picture_rates(model)
    if rates is None:
        return None
    return (text_in * rates['text_input'] + image_in * rates['image_input'] + text_out * rates.get('text_output', rates['output'])
            + image_out * rates['output']) / 1e6


def cache_write_multipliers(provider_name: str) -> dict:
    """A provider's cache-write price as a multiple of its input price, from the catalog; a provider the catalog does
    not hold: the highest multiple of any provider it holds (an upper bound, never a number of its own)."""
    from services.ai import catalog
    providers = catalog.data()['providers']
    if provider_name in providers:
        return dict(providers[provider_name].get('cache_write_multiplier') or {'short': 1.0, 'long': 1.0})
    return {life: max(float((p.get('cache_write_multiplier') or {}).get(life, 1.0)) for p in providers.values())
            for life in ('short', 'long')}


def token_cost(model: str, *, input_tokens: int, output_tokens: int, cache_read: int = 0, cache_write: int = 0,
               cache_write_long: int = 0) -> float | None:
    """Dollars for one answer from its token numbers (input_tokens: the whole prompt, cache included)."""
    try:
        from services.ai import catalog
        from services.ai.types import Usage
        return catalog.cost(model, Usage(input_tokens=int(input_tokens), output_tokens=int(output_tokens),
                                         cache_read_tokens=int(cache_read), cache_write_tokens=int(cache_write),
                                         cache_write_long_tokens=int(cache_write_long)))
    except Exception:
        return None


def fallback_token_cost(input_tokens: int, output_tokens: int) -> float:
    rates = unpriced_rates()
    return (input_tokens * rates['input'] + output_tokens * rates['output']) / 1e6


def upper_rates(provider_name: str, model: str, input_tokens: int = 0, cache: str = '') -> tuple[float, float]:
    """(input, output) dollars per token for a reservation's upper bound: the long-prompt tier if it may
    apply, and the cache-write rate when the request asks for caching ('short' or 'long' lifetime)."""
    rates = model_rates(model, input_tokens) or unpriced_rates()
    mult = cache_write_multipliers(provider_name).get(cache, 1.0) if cache else 1.0
    return rates['input'] * max(1.0, mult) / 1e6, rates['output'] / 1e6


def tool_cost(name: str, calls: int) -> float:
    return round(float(tool(name).get('per_call') or 0.0) * max(0, int(calls)), 8)


def search_cost(model: str, searches: int, *, output: int = 0, start: int = 0, kept: bool = False) -> float:
    """The most a call costs in which the company's own model searches the web so often: the searches, what they bring, `start` tokens that
    stand before them, and `output` tokens it writes. Priced like the bill itself (catalog.cost). Where the model reads everything again
    with each search, what is there already comes out of the company's cache, which such a request has to ask for; each time the call is
    handed back and sent again it is paid as new. `kept`: the cache still holds all of it, as it does when nothing waits in between."""
    from services.ai import catalog
    from services.ai.types import Usage
    name = f'{catalog.model_info(model).provider}:web_search'
    one = tool(name)
    brought = searches * one['tokens']
    if not one.get('reads_again'):
        return catalog.cost(model, Usage(input_tokens=start + brought, output_tokens=output)) + tool_cost(name, searches)
    sent_again = 0 if kept else sum(start + n * one['tokens'] for n in range(one['rounds'], searches + 1, one['rounds']))
    write = brought + (0 if kept else start) + sent_again
    read = searches * start + one['tokens'] * searches * (searches + 1) // 2 + (start if kept else 0)
    return catalog.cost(model, Usage(input_tokens=write + read, output_tokens=output, cache_read_tokens=read, cache_write_tokens=write)) + tool_cost(name, searches)
