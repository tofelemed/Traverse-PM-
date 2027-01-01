"""Request rate limits (ARC-001 §7.1.1 429 + Retry-After, §9.3 FR 7).

A token bucket per caller, held in this web process: per API key for the gateway's batches,
per client address for sign-ins. With several web processes each takes its share of the
rate (create_app).
"""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable, Hashable

MAX_CALLERS = 10_000  # remembered; those with a full bucket are forgotten first


class RateLimiter:
    def __init__(
        self,
        rate_per_s: float,
        clock: Callable[[], float] = time.monotonic,
        *,
        burst: float | None = None,
    ) -> None:
        """`burst`: how many at once after a quiet time; one second's worth if not given."""
        self.rate = rate_per_s
        self.capacity = max(rate_per_s if burst is None else burst, 1.0)
        self._clock = clock
        self._buckets: dict[Hashable, tuple[float, float]] = {}  # caller -> (tokens, last time)
        self._lock = threading.Lock()

    def _tokens(self, caller: Hashable, now: float) -> float:
        tokens, last = self._buckets.get(caller, (self.capacity, now))
        return min(self.capacity, tokens + (now - last) * self.rate)

    def acquire(self, caller: Hashable) -> float:
        """Take one token. Returns 0 if allowed, else the seconds to wait before retrying."""
        with self._lock:
            now = self._clock()
            if len(self._buckets) >= MAX_CALLERS and caller not in self._buckets:
                self._forget(now)
            tokens = self._tokens(caller, now)
            if tokens >= 1:
                self._buckets[caller] = (tokens - 1, now)
                return 0.0
            self._buckets[caller] = (tokens, now)
            return (1 - tokens) / self.rate

    def give_back(self, caller: Hashable) -> None:
        """Return the token of a request that should not count, such as a good sign-in."""
        with self._lock:
            now = self._clock()
            self._buckets[caller] = (min(self.capacity, self._tokens(caller, now) + 1), now)

    def _forget(self, now: float) -> None:
        full = [c for c in self._buckets if self._tokens(c, now) >= self.capacity]
        for caller in full or list(self._buckets)[: MAX_CALLERS // 10]:
            del self._buckets[caller]


def retry_after_header(wait_s: float) -> str:
    return str(max(1, math.ceil(wait_s)))
