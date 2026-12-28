"""Work's planner inputs, bounded search request and measured model context.

The server supplies token counts, rates and fees. The database prices each call and its closing room, and stores
the plan's estimate inputs on the approved version. The ordinary chat uses its own turn budget.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
ESTIMATE = HERE / 'estimate.json'
WORK_TABLE = HERE / 'data' / 'models.json'
PRICES = HERE.parent / 'usage' / 'prices.json'


@lru_cache(maxsize=1)
def data() -> dict:
    value = json.loads(ESTIMATE.read_text(encoding='utf-8'))
    value['tokens']['max_added_per_call'] = search_route()['max_added_per_call']
    return value


@lru_cache(maxsize=1)
def table() -> dict:
    return json.loads(WORK_TABLE.read_text(encoding='utf-8'))


# the price table's tool key of a provider's web search (services/usage/prices.json `tools`)
_SEARCH_KEYS = ('{p}:web_search', '{p}:search_grounding')


def search_fee(model: str | None = None) -> float | None:
    """What one web search costs on this search model's provider, from the one price table (services/usage/
    prices.json `tools`), per call in USD; None when the table holds no price for that provider's web search (S118.05:
    unknown is never 0). No model: the route's own search model."""
    from services.ai import catalog
    try:
        route = search_route()
        provider = catalog.provider_for(model or route['model'])
    except Exception:
        return None
    tools = json.loads(PRICES.read_text(encoding='utf-8')).get('tools') or {}
    for key in _SEARCH_KEYS:
        fee = (tools.get(key.format(p=provider)) or {}).get('per_call')
        if isinstance(fee, (int, float)) and fee > 0:
            return float(fee)
    return None


def search_route(kind: str = 'long') -> dict:
    """The search request and locally enforced result limit for this work mode."""
    row = table()['search']
    mode = row['modes'][kind]
    model = row['model'] if kind == 'long' else row['short_model']
    return {'model': model, 'max_output': row['max_output'], **mode}


def search_results_billed() -> int:
    """The result tokens a provider may bill inside one search: it reads whole results, whatever part of them the work gets."""
    return int(table()['search']['billed_results_tokens'])


def unseen_ceiling() -> dict:
    """The expected picture and document sizes, in tokens."""
    row = table()['unseen_input']
    return {'picture': int(row['picture_tokens']),
            'document_page': int(row['document_page_tokens'])}


def tokens_of(text: str) -> int:
    """An upper bound of a text's tokens: about one per three characters (the meter's own bound is tighter)."""
    return max(1, len(text or '') // 3)
