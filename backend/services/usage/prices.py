"""Prices for the usage ledger: AI tokens from services/ai/models.json (the adapters'
catalog), everything else from prices.json next to this file (dated, each provider's page cited).

    from services.usage import prices
    prices.token_cost('claude-haiku-5-5', input_tokens=1200, output_tokens=300)   # US dollars or None
    prices.audio_cost('deepgram', 'nova-3', seconds=61.2)                          # (dollars, exact?)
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
    """The numbers the meter and a work's reservation use when a call names none (prices.json meter_defaults)."""
    return table()['meter_defaults']


def unpriced_rates() -> dict:
    """Per-million input and output prices of a model nobody priced yet: deliberately high, marked estimated."""
    return defaults()['unpriced_model_per_million']


def search_request(provider_name: str, depth=None) -> tuple[int, float]:
    """(credits, dollars) of one search API request (Perplexity, Tavily) at its depth."""
    api = defaults()['search_api'][provider_name]
    credits = int(api['credits'].get(str(depth or 'basic'), api['credits']['basic']))
    return credits, credits * float(api['per_credit'])


def example_request() -> dict:
    """The size of the example request a price answer is worked for (tokens in and out), from the dated table: the
    chat's price read (services/registry/reads.py prices_outside) says this size with the figure."""
    got = table()['example_request']
    return {'input_tokens': int(got['input_tokens']), 'output_tokens': int(got['output_tokens'])}


def not_prices() -> tuple:
    """The keys of the table that hold a number named like a price but are not a provider's price (Kalmex's own
    charging fallback, its own image estimate): never listed as a price."""
    return tuple(table().get('not_prices') or ())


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


def audio_cost(provider_name: str, model: str, *, seconds: float, streaming: bool = False) -> tuple[float, bool]:
    p = provider(provider_name)
    if provider_name == 'deepgram':
        rates = p.get('streaming_per_minute' if streaming else 'prerecorded_per_minute') or {}
        rate = rates.get(model)
        exact = rate is not None
        rate = rate if rate is not None else max(rates.values() or [0.0065])
        return round(seconds / 60.0 * rate, 8), exact
    if provider_name == 'elevenlabs':
        rate = (p.get('stt_per_hour') or {}).get(model)
        exact = rate is not None
        return round(seconds / 3600.0 * (rate if rate is not None else 0.39), 8), exact
    return 0.0, False


def characters_cost(provider_name: str, model: str, characters: int) -> tuple[float, bool]:
    rates = provider(provider_name).get('tts_per_1k_characters') or {}
    rate = rates.get(model)
    exact = rate is not None
    rate = rate if rate is not None else max(rates.values() or [0.08])
    return round(characters / 1000.0 * rate, 8), exact


def video_cost(model: str, seconds: float, audio: bool = False) -> tuple[float, bool]:
    rates = provider('fal').get('per_second') or {}
    rate = rates.get(model + (':audio' if audio else '')) or rates.get(model)
    exact = rate is not None
    return round(seconds * (rate if rate is not None else max(rates.values() or [0.2])), 8), exact


def tool_cost(name: str, calls: int) -> float:
    return round(float(tool(name).get('per_call') or 0.0) * max(0, int(calls)), 8)
