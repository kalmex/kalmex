"""Bounded, denial-only admission cache. Never grants access or a rate allowance.

An exact token/business pair can reuse a database-proven refusal before entering
the shared auth executor and database pool. New tokens and businesses take the
normal live authorization path. Entries expire before either JWT expiry or the
counter window; a restart or eviction only restores the normal database path.
"""
from collections import OrderedDict
from dataclasses import dataclass
import base64
import hashlib
import json
import math
import threading
import time


@dataclass(frozen=True)
class Denial:
    deadline: float
    scope: str


class Denials:
    def __init__(self, capacity=4096, clock=time.monotonic, wall=time.time):
        self.capacity, self.clock, self.wall = capacity, clock, wall
        self.entries = OrderedDict()
        self.lock = threading.Lock()

    @staticmethod
    def key(token, workspace):
        if not token or not workspace or len(token) > 16384:
            return None
        return (hashlib.sha256(token.encode()).digest(), workspace)

    def remember(self, token, workspace, verdict, started):
        key = self.key(token, workspace)
        if key is None or not verdict.limited:
            return
        try:
            # This token has ALREADY passed authentication. Parsing here is only
            # an extra upper bound on denial lifetime, never authentication.
            payload = token.split('.')[1]
            claims = json.loads(base64.urlsafe_b64decode(payload + '=' * (-len(payload) % 4)))
            remaining = float(claims['exp']) - self.wall()
        except (ValueError, KeyError, IndexError, TypeError):
            return
        # resets_in is rounded up by SQL. Subtract one second and start the
        # timer before the RPC, so transport time cannot extend the window.
        deadline = min(started + max(0, verdict.retry_after - 1), self.clock() + remaining)
        if not math.isfinite(deadline) or deadline <= self.clock():
            return
        with self.lock:
            self.entries[key] = Denial(deadline, verdict.scope)
            self.entries.move_to_end(key)
            while len(self.entries) > self.capacity:
                self.entries.popitem(last=False)

    def get(self, token, workspace):
        key = self.key(token, workspace)
        with self.lock:
            entry = self.entries.get(key)
            if entry is None:
                return None
            left = entry.deadline - self.clock()
            if left <= 0:
                del self.entries[key]
                return None
            return entry.scope, max(1, math.ceil(left))


denials = Denials()
