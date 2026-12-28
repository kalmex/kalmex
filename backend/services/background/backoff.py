"""Retry clocks for background database work. Never used for an active lease."""
import random


class Backoff:
    def __init__(self):
        self.ceiling = 0.0

    def failed(self, base: float) -> float:
        # Leave time for a bounded database call inside the recovery minute.
        first = base * (1.35 if base >= 30 else 2)
        self.ceiling = min(55.0, max(first, self.ceiling * 2))
        return random.uniform(0.8, 1.0) * self.ceiling

    def reset(self):
        self.ceiling = 0.0
