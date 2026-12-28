"""Why a call was not made, when somebody else than Core refused it.

Core refuses for the month's budget, a missing key and a refused key, and says so itself (talk.py, jobs.py). A part added
to Kalmex that refuses for a reason of its own puts its function in `explain`; the person then reads that reason, and a job
waits or ends as it says. Without one nothing here does anything.

    explain(workspace_id, error, job, paid) -> Reason | None (None: Core's own sentence stands)

`error`: money.NoBudget with the ledger's `summary`, or loop.Broken with its `cause`: the company's error, whose `provider`
tells which key was refused, or the choice that found no model, whose `dropped` tells why. `job`: background work. `paid`: a call
of this answer was paid for before."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Reason:
    line: str                                           # what the person reads, word for word
    usage: bool = False                                 # the way to Usage and spending stands under the answer
    over: Callable[[], Awaitable] | None = None         # comes back when the refusal is over: a job waits for it. None: it ends
    waiting: str = ''                                   # what the job says while it waits


class Ended(Exception):
    """A job ends with this line."""


explain: Callable | None = None


async def reason(workspace_id: str, error: Exception, *, job: bool = False, paid: bool = False) -> Reason | None:
    if explain is None:
        return None
    try:
        return await asyncio.to_thread(explain, str(workspace_id), error, job, paid)
    except Exception as exc:  # noqa: BLE001 - Core's own sentence is always there
        logger.warning('a refusal was not explained (%s)', type(exc).__name__)
        return None
