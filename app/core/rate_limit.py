"""In-process login brute-force protection.

Failed logins are counted in a sliding window, per account (email) and per client IP.
Once a key reaches its limit, further attempts are rejected *before* the password is
checked, until the oldest failure leaves the window.

Limitation: state lives in this process's memory. With several workers/instances each
one keeps its own counters (an attacker gets N x the budget) and counters reset on
restart. For multi-instance deployments, back this with a shared store (e.g. Redis
INCR + EXPIRE) or rate-limit at the gateway; the interface here stays the same.
"""

import math
import time
from collections import OrderedDict, deque
from typing import Callable, Optional

from app.core.config import Settings

Clock = Callable[[], float]


class SlidingWindowCounter:
    """Counts events per key within the last `window_seconds`.

    Memory is bounded: at most `max_keys` keys are tracked (least recently updated are
    evicted first) and each key holds at most `limit` timestamps.
    """

    def __init__(
        self,
        *,
        limit: int,
        window_seconds: float,
        max_keys: int = 10_000,
        clock: Clock = time.monotonic,
    ) -> None:
        self.limit = limit
        self.window = window_seconds
        self.max_keys = max_keys
        self._clock = clock
        self._events: OrderedDict[str, deque[float]] = OrderedDict()

    def retry_after(self, key: str) -> Optional[float]:
        """Seconds until `key` may try again, or None if it is under the limit."""
        events = self._prune(key)
        if events is None or len(events) < self.limit:
            return None
        return max(events[0] + self.window - self._clock(), 0.0)

    def hit(self, key: str) -> None:
        events = self._prune(key)
        if events is None:
            events = self._events[key] = deque(maxlen=self.limit)
            while len(self._events) > self.max_keys:
                self._events.popitem(last=False)
        else:
            self._events.move_to_end(key)
        events.append(self._clock())

    def reset(self, key: str) -> None:
        self._events.pop(key, None)

    def _prune(self, key: str) -> Optional[deque[float]]:
        events = self._events.get(key)
        if events is None:
            return None
        cutoff = self._clock() - self.window
        while events and events[0] <= cutoff:
            events.popleft()
        if not events:
            del self._events[key]
            return None
        return events


class LoginRateLimiter:
    """Per-account and per-IP failed-login limits.

    The per-account limit stops password guessing against one user; the (higher)
    per-IP limit stops one client from spraying passwords across many accounts.
    """

    def __init__(
        self,
        *,
        max_failures_per_account: int,
        max_failures_per_ip: int,
        window_seconds: float,
        clock: Clock = time.monotonic,
    ) -> None:
        self._accounts = SlidingWindowCounter(
            limit=max_failures_per_account, window_seconds=window_seconds, clock=clock
        )
        self._ips = SlidingWindowCounter(
            limit=max_failures_per_ip, window_seconds=window_seconds, clock=clock
        )

    @classmethod
    def from_settings(cls, settings: Settings) -> "LoginRateLimiter":
        return cls(
            max_failures_per_account=settings.login_max_failures_per_account,
            max_failures_per_ip=settings.login_max_failures_per_ip,
            window_seconds=settings.login_failure_window_seconds,
        )

    def retry_after(self, email: str, ip: str) -> Optional[int]:
        """Whole seconds to wait (>= 1) if either limit is reached, else None."""
        waits = [
            wait
            for wait in (self._accounts.retry_after(email), self._ips.retry_after(ip))
            if wait is not None
        ]
        return max(1, math.ceil(max(waits))) if waits else None

    def record_failure(self, email: str, ip: str) -> None:
        self._accounts.hit(email)
        self._ips.hit(ip)

    def record_success(self, email: str) -> None:
        # Only the account counter is cleared: a successful login on one account must
        # not wipe the IP's failures against other accounts.
        self._accounts.reset(email)
