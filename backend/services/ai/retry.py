"""When and how long to wait before trying a failed model call again.

Only ServerError, ProviderTimeoutError and RateLimitError are retried, at most three times (two by
default). A wrong key, a refusal, a too-long prompt or any other request error is returned at once.
A timeout on our side AFTER the request went out (the model was silent too long, or the whole answer took
too long) is not retried either: the provider may still bill that attempt, so a
silent model must not turn one question into three billed requests. Only a connection that never opened
(ConnectTimeout, PoolTimeout) and the provider's own timeout answers (HTTP 408, 504) are retried, and a
timeout only ONCE (session S10, feature 2.2: at most one retry, and only when nothing was billed).
A streamed answer is retried only before its first piece reached the caller; after that the caller
gets StreamInterruptedError with the partial text instead, so nothing is ever shown twice.
"""
from __future__ import annotations

import random
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone

from services.ai.errors import ProviderError

MAX_RETRIES_CEILING = 3
MAX_TIMEOUT_RETRIES = 1     # a timeout that cost nothing is tried once more, never twice


@dataclass(frozen=True)
class RetryPolicy:
    max_retries: int = 2            # retries after the first attempt
    base_delay: float = 0.5         # seconds before the first retry; doubles each time
    max_delay: float = 8.0
    max_retry_after: float = 20.0   # a provider asking to wait longer gets its RateLimitError back at once
    jitter: float = 0.2             # +/- share of the delay, so parallel callers do not retry in step

    def __post_init__(self):
        if not 0 <= self.max_retries <= MAX_RETRIES_CEILING:
            raise ValueError(f'max_retries must be between 0 and {MAX_RETRIES_CEILING}')

    def delay(self, error: ProviderError, retries_done: int) -> float | None:
        """Seconds to wait before the next attempt, or None when the error must not be retried."""
        if not error.retryable or retries_done >= self.max_retries:
            return None
        if may_be_billed(error):
            return None
        if error.kind == 'timeout' and retries_done >= MAX_TIMEOUT_RETRIES:
            return None
        if error.retry_after is not None:
            if error.retry_after > self.max_retry_after:
                return None
            return max(0.0, error.retry_after)
        wait = min(self.max_delay, self.base_delay * (2 ** retries_done))
        return max(0.0, wait * (1 + random.uniform(-self.jitter, self.jitter)))


NO_RETRIES = RetryPolicy(max_retries=0)
NOT_SENT_TIMEOUTS = ('ConnectTimeout', 'PoolTimeout')


def may_be_billed(error: ProviderError) -> bool:
    """A timeout on our side once the request was sent: the attempt may be billed, so it is not repeated."""
    return error.kind == 'timeout' and error.status is None and str(error.code or '') not in NOT_SENT_TIMEOUTS


def retry_after_seconds(headers) -> float | None:
    """Read retry-after-ms or retry-after (seconds or an HTTP date) from response headers."""
    try:
        if headers.get('retry-after-ms'):
            return float(headers['retry-after-ms']) / 1000
        value = headers.get('retry-after')
        if not value:
            return None
        try:
            return float(value)
        except ValueError:
            moment = parsedate_to_datetime(value)
            return max(0.0, (moment - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError):
        return None


def duration_seconds(text) -> float | None:
    """Google's '12.5s' duration strings."""
    if isinstance(text, str) and text.endswith('s'):
        try:
            return float(text[:-1])
        except ValueError:
            return None
    return None
