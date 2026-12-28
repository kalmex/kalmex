"""The test call of a saved key (S10.33 point 8g). Saving a key says nothing about it working: one real, smallest possible
answer with the provider's cheapest ready model does (a list of models proves the key, not the credit). The call goes through
the router, so it is in the usage list with its cost (feature `ai.key_test`); its word is stored in ai_provider_health, the one
record every later real call updates too. Never a key value in a log or a result."""
from __future__ import annotations

import asyncio
import logging

from services.ai import catalog, health
from services.ai.errors import ProviderError

logger = logging.getLogger(__name__)
FEATURE = 'ai.key_test'
PROMPT = 'Answer with the one word: ok'
MAX_OUTPUT = 16
TIMEOUT = 25
# the word a provider's error kind gives the key; anything else (a timeout, a server error, a network fault) says nothing
# about the key: it could not be tested
WORD = {'authentication': 'rejected', 'quota_exceeded': 'no_credit', 'permission_denied': 'not_allowed',
        'model_not_found': 'not_allowed'}


def cheapest(provider: str, cat: catalog.Catalogue | None = None) -> str | None:
    """The cheapest model of the provider that is ready for conversation (else any priced one): by input plus output price."""
    cat = cat or catalog.default()
    priced = []
    for model, entry in cat.models.items():
        if entry.get('provider') != provider or entry.get('status') == 'retired':
            continue
        price = catalog.prices(model)
        if not price:
            continue
        priced.append((0 if cat.ready_for(model, 'conversation') else 1, float(price['input']) + float(price['output']), model))
    return min(priced)[2] if priced else None


async def run(workspace: str, provider: str, *, http=None) -> dict:
    """{'provider', 'state', 'model', 'cost_usd'}; state: ok | rejected | no_credit | not_allowed | unreachable | no_key."""
    from services.ai import router
    model = cheapest(provider)
    if model is None:
        return {'provider': provider, 'state': 'unreachable', 'model': None, 'cost_usd': 0.0}
    state, cost = 'unreachable', 0.0
    try:
        answer = await asyncio.wait_for(router.run('conversation', model=model, prompt=PROMPT, feature=FEATURE,
                                                   max_output_tokens=MAX_OUTPUT, workspace_id=workspace, http=http),
                                        timeout=TIMEOUT)
        state, cost = 'ok', float(answer.cost_usd or 0.0)
    except ProviderError as exc:
        state = WORD.get(exc.kind, 'unreachable')
    except router.ModelUnavailable as exc:
        if getattr(exc, 'reason', '') == 'no_key':
            return {'provider': provider, 'state': 'no_key', 'model': model, 'cost_usd': 0.0}
    except (asyncio.TimeoutError, router.RouterError) as exc:
        logger.warning('key test of %s: %s', provider, type(exc).__name__)
    await asyncio.to_thread(health.note, workspace, provider, state)
    return {'provider': provider, 'state': state, 'model': model, 'cost_usd': cost}
