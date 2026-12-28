"""Each paid call of the loop: held in the usage ledger before it is sent, settled at what it cost, released when it
was never sent. The ledger (services/usage) owns the monthly cap; a hold it refuses is `NoBudget`."""
from __future__ import annotations

import asyncio
import logging
import uuid

from services import db_retry
from services.ai import catalog, pauses

logger = logging.getLogger(__name__)
SETTLE_SECONDS = 480.0          # a settlement is asked again for as long as the hold lives (the ledger's ten minutes)


class NoBudget(Exception):
    """The month's AI budget is used up. `summary`: what the ledger said when it refused."""

    def __init__(self, summary: dict | None = None):
        super().__init__()
        self.summary = summary or {}


class JobLimit(Exception):
    """A background job reached the most its author allowed it to cost."""


class NotCounted(Exception):
    """The ledger cannot count right now, so nothing is sent."""


def _picture_tokens(pictures: int) -> int:
    from services.brain.estimate import unseen_ceiling
    return pictures * unseen_ceiling()['picture'] if pictures else 0


HELD_BYTES = 2                  # bytes of text a call holds a token for: 1 can never be passed, and holds twice as much


def bound(model: str, input_bytes: int, max_tokens: int, pictures: int = 0, a_token: int = 2) -> float:
    """The most one call can cost: every two bytes (`a_token`) a token at the dearest cache-write rate, its pictures, and the
    whole output."""
    if catalog.free(model):
        return 0.0
    tokens = input_bytes // a_token + 2000 + _picture_tokens(pictures)
    price = catalog.prices(model, input_tokens=tokens)
    if price is None:
        raise NotCounted(f'no price for {model}')
    config = catalog.provider_config(catalog.model_info(model).provider)
    write = max(1.0, float(config['cache_write_multiplier']['long']))
    return (tokens * price['input'] * write + max_tokens * price['output']) / 1_000_000


def of_text(model: str, provider: str, body: dict, pictures: int = 0) -> float:
    """About what the text of a call costs to send: what the ledger charges when nobody comes back to say how it ended."""
    from services.usage.ended import input_tokens
    if catalog.free(model):
        return 0.0
    tokens = input_tokens(provider, body) + _picture_tokens(pictures)
    price = catalog.prices(model, input_tokens=tokens)
    if price is None:
        raise NotCounted(f'no price for {model}')
    return tokens * price['input'] / 1_000_000


class Call:
    """One model call: `async with Call(...) as call`, then `call.progress` goes to the provider's client."""

    def __init__(self, workspace_id: str, model: str, usd: float, max_tokens: int, tag: str, feature: str = 'conversation',
                 text_usd: float | None = None):
        from services.usage.ended import Progress
        self.ws, self.model, self.usd, self.max_tokens = str(workspace_id), model, usd, max_tokens
        self.tag, self.feature = tag, feature
        self.text_usd = usd if text_usd is None else min(usd, text_usd)
        self.progress = Progress(model)
        self.response = self.entry = self.cost = None
        self.fees, self.looked = None, 0.0                  # what the company takes beside its tokens (research.py): of the answer; of the
        #                                                     searches seen so far, for a call that never came to an answer
        self.raw = {}

    async def __aenter__(self) -> 'Call':
        from services.usage import ledger
        from services.usage.tags import usage_tag
        provider = 'local' if self.model.startswith('local:') else catalog.model_info(self.model).provider

        def hold():
            with usage_tag(build=self.tag, feature=self.feature, specialist='conversation', optional=provider != 'local'):
                return ledger.reserve(provider=provider, model=self.model, estimate=self.usd, input_estimate=self.text_usd,
                                      entry_id=str(uuid.uuid4()))
        asked = asyncio.create_task(asyncio.to_thread(hold))
        try:
            self.entry = await asyncio.shield(asked)
        except asyncio.CancelledError:
            _keep(self._given_back(asked), self.tag)            # the hold lands all the same, and nothing was sent for it
            raise
        except ledger.SpendingCapReached as refused:
            raise NoBudget(refused.summary) from None
        except Exception as exc:  # noqa: BLE001 - not counted is not sent
            raise NotCounted(type(exc).__name__) from None
        return self

    async def _given_back(self, asked) -> None:
        try:
            self.entry = await asked
        except Exception:  # noqa: BLE001 - there is no hold
            return
        await self._close(0.0, 'measured', reason='never sent')

    async def _close(self, cost, basis, **more) -> None:
        from services.usage import ledger

        def settle():
            with db_retry.patient(SETTLE_SECONDS):
                ledger.settle(self.entry, cost=cost, basis=basis, **more)
        try:
            await asyncio.to_thread(settle)
        except Exception as gone:  # noqa: BLE001 - the hold then ends at its estimate
            logger.warning('a call was not settled (%s)', type(gone).__name__)

    async def __aexit__(self, kind, exc, _tb):
        from services.usage.ended import ended_cost
        cost, basis, units = ended_cost(self.model, self.usd, progress=self.progress, response=self.response,
                                        failure=exc, raw=self.raw, output_limit=self.max_tokens)
        if self.fees and self.response is not None:
            cost += self.fees(self.response)
        elif self.response is None:
            cost += self.looked
        if self.response is None and pauses.stop_code(getattr(exc, 'kind', None)):
            cost, basis, units = 0.0, 'measured', {}       # refused for the key or the account: nothing was written
        self.cost = cost
        ref = getattr(self.response, 'request_id', '') or self.progress.request_ref
        reason = '' if self.progress.sent or self.response is not None else 'never sent'
        self.settled = _keep(self._close(cost, basis, units=units or None, request_ref=ref, reason=reason), self.tag)
        return False


_OPEN: dict = {}                # settlements still running, kept so they are not collected -> whose they are


def _keep(work, tag: str) -> asyncio.Task:
    task = asyncio.create_task(work)
    _OPEN[task] = tag
    task.add_done_callback(lambda done: _OPEN.pop(done, None))
    return task


async def settled(tag: str, seconds: float) -> None:
    """Wait until every call of this one that ended here has its price, so long at most."""
    if mine := [t for t, whose in _OPEN.items() if whose == tag]:
        await asyncio.wait(mine, timeout=seconds)
