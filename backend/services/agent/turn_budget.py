"""Per-turn spending limits. The usage ledger enforces the monthly cap."""
from __future__ import annotations

import os
from dataclasses import dataclass

from services.usage.ledger import CapReached

DEFAULT_USD = 2.0
DEFAULT_CALLS = 20
LOW_SHARE = 0.85                # of the dollar limit: from here on the next model round is the last
RESERVED_CALLS = 3              # a tool's call never takes the model's last round and the reply's check from it
SEARCH_USD = 0.01               # the upper price of one web search attempt in the providers we use
VISION_USD = 0.05               # the upper price of looking at one attached picture


def _number(name: str, default: float) -> float:
    try:
        value = float(os.getenv(name) or default)
    except ValueError:
        return default
    return value if value > 0 else default


@dataclass
class TurnBudget:
    """Every call is reserved before it is sent, at its known upper cost, and settled at what it really cost, so calls
    running side by side cannot pass the limit together."""
    limit_usd: float
    max_calls: int
    spent_usd: float = 0.0
    held_usd: float = 0.0
    calls: int = 0
    reached: bool = False

    @classmethod
    def for_turn(cls) -> 'TurnBudget':
        return cls(_number('KALMEX_CONVERSATION_TURN_BUDGET_USD', DEFAULT_USD),
                   int(_number('KALMEX_AGENT_TURN_MAX_CALLS', DEFAULT_CALLS)))

    def admit(self, estimate: float, *, fatal: bool = True) -> None:
        """Raises CapReached before anything is sent. `fatal` False: the caller works around it (a search is refused,
        the turn goes on)."""
        room = self.max_calls - (0 if fatal else RESERVED_CALLS)
        cost = float(estimate or 0)
        if self.calls + 1 > room or self.spent_usd + self.held_usd + cost > self.limit_usd:
            if fatal:
                self.reached = True
            raise CapReached('the limit of one turn')
        self.calls += 1
        self.held_usd += cost

    def low(self) -> bool:
        """Little is left: the next model round should be the last one, written without tools, so the work ends with
        words and its reply can still be checked (BRAIN-CONTEXT). A call limit too small to hold anything back from
        (not above twice the reserve) is not planned with: it stops the turn where it is reached, as before."""
        few_calls = self.max_calls > 2 * RESERVED_CALLS and self.max_calls - self.calls <= RESERVED_CALLS + 1
        return few_calls or self.spent_usd + self.held_usd >= LOW_SHARE * self.limit_usd

    def settle(self, estimate: float, cost: float) -> None:
        self.held_usd = max(0.0, self.held_usd - float(estimate or 0))
        self.spent_usd += float(cost or 0)


