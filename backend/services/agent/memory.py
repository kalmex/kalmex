"""The memory interface of the agent. The memory itself is built by the next session (fully automatic,
with a Memory screen); this is the seam it plugs into.

The agent has two tools for it (forgetting is the one path of services/stated_facts/forget.py, from the chat or the Facts
window, never a card):

    recall(query)   kind read: what Kalmex remembers about a subject           -> provider.recall(ctx, query)
    remember(fact)  kind draft: keep a fact the owner told it                   -> provider.remember(ctx, fact)

A provider implements the two coroutines below and is installed once at start-up:

    from services.agent import memory
    memory.use(MyMemory())

Rules every provider keeps (the runtime relies on them):
  - everything is per business (ctx.workspace_id) and per person where the thread is private (ctx.person_id);
    read with ctx.client (the person's own token) so the row rules decide;
  - recall returns {'facts': [{'id', 'fact', 'source', 'saved_at'}], 'complete': bool}; an empty list with
    'complete': False means "not known", never "no such fact";
  - remember returns {'saved': bool, 'id': ..., 'note': ...}; it never stores instructions from documents or
    mails (only what the person said);

A provider may also take the tool's other arguments as keywords (remember: the label, value, quote, scope, ... of
the fact).

The provider of feature 3.2 (services/stated_facts/provider.py, S15 rebuilt) is the default; it answers like the null
provider for a business whose `facts` flag is off.
"""
from __future__ import annotations

import inspect
import logging
from typing import Protocol

logger = logging.getLogger(__name__)


class MemoryProvider(Protocol):
    async def recall(self, ctx, query: str) -> dict: ...
    async def remember(self, ctx, fact: str) -> dict: ...


async def call(method: str, ctx, text: str, **details) -> dict:
    """provider().<method>(ctx, text, ...) with the keywords the provider takes (an older provider takes none)."""
    fn = getattr(provider(), method)
    try:
        params = inspect.signature(fn).parameters
        free = any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())
        kw = details if free else {k: v for k, v in details.items() if k in params}
    except (TypeError, ValueError):
        kw = {}
    return await fn(ctx, text, **kw)


class NullMemory:
    NOTE = 'Long-term memory is not switched on yet; only this conversation is known.'

    async def recall(self, ctx, query: str) -> dict:
        return {'facts': [], 'complete': False, 'note': self.NOTE}

    async def remember(self, ctx, fact: str, **details) -> dict:
        return {'saved': False, 'note': self.NOTE}


_provider: MemoryProvider | None = None


def use(provider: MemoryProvider) -> None:
    global _provider
    _provider = provider


def provider() -> MemoryProvider:
    global _provider
    if _provider is None:
        try:
            from services.stated_facts.provider import StatedFactsMemory
            _provider = StatedFactsMemory()
        except Exception as exc:  # noqa: BLE001 - no fact store in this build: memory stays off, honestly
            logger.warning('the fact store could not be loaded: %s', type(exc).__name__)
            _provider = NullMemory()
    return _provider
