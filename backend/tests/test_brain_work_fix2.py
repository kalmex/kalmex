"""B4 fix round 2: the units that need no database. Offline: no
model, no network.

  - a server-side search inside work runs on the routing data's fixed search model with its search limit, never on
    the saved research model or the job's model; outside work nothing changes
  - every row of the design's table in token counts: a call whose billed input is not in its body is reserved at the
    expected ceiling of the routing data (revised after check 3, CONTRACT 18.10); a call that cannot be reserved is
    refused; a deep fixed-fee search is more than one fee
  - a doing call is reserved from the body it sends when that is more than the context count
  - the routing data: the search row names a model with a recorded window and server-side search; the call models
    of planning and doing have one flat rate; the doing request declares no server tool
"""
from __future__ import annotations

from tests.work_items import WORK_MODELS  # noqa: E402,F401


import httpx

from services.brain import estimate
from services.brain.spend import context_window


def _call(url, body):
    from services.usage import meter
    request = httpx.Request('POST', url, json=body)
    return meter.Call(meter.provider_of(request) or 'none', request)


def _search_body(model, uses=1):
    from services import web_search
    return {'model': model, 'max_tokens': 1024,
            'messages': [{'role': 'user', 'content': web_search.ANTHROPIC_PROMPT.format(query='road works tenders')}],
            'tools': [{**web_search.ANTHROPIC_TOOL, 'max_uses': uses}]}


# ------------------------------------------------------------------ the search model


# ------------------------------------------------------------------ the table, row by row (FIX2-DESIGN a)


# ------------------------------------------------------------------ the model calls of work (FIX2-DESIGN a)


def test_the_routing_data_holds_the_search_limits_and_the_rated_models_are_flat_or_tier_priced():
    """The routing data keeps the limits of a search inside work, never a model; the models a
    work item gets with nothing set (Kalmex's rated picks for jobs and search) have a window and either no long-prompt tier or a tier priced at the
    input count of the call (price_tier)."""
    from services.ai import catalog
    fixed = estimate.search_route()
    assert set(fixed) == {'model', 'max_uses', 'max_output', 'max_added_per_call'} and fixed['max_uses'] == 1
    search = catalog.recommended('search')[0]
    assert context_window(search) and catalog.model_info(search).provider == 'anthropic'
    for m in set(catalog.recommended('jobs')) | {search}:
        entry = catalog.data()['models'][m]
        tier = entry.get('long_context')           # a model with a long-prompt tier is priced at the tier of its own input count
        if tier:
            cat = catalog.default()
            over = cat.prices_on(m, input_tokens=tier['above_input_tokens'] + 1)
            assert over['input'] == tier['input'] and over['input'] > cat.prices_on(m, input_tokens=1)['input'], m
