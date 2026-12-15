"""Bounded in-process authentication abuse limiter for Phase 6.1 local deployments.

IMPORTANT DEPLOYMENT LIMITATION:
This rate limiter stores counters in process memory. It bounds automated brute-force
and registration bursts within a single Uvicorn worker, NOT across multiple processes
or containers. Multi-worker / public production deployments should enforce shared rate
limits via PostgreSQL or a reverse proxy / WAF.
"""

from __future__ import annotations

from collections import deque
import math
import threading
import time


class AuthRateLimitError(RuntimeError):
    """Raised when an authentication endpoint exceeds its sliding-window attempt limit."""

    def __init__(self, message: str, *, retry_after_seconds: int) -> None:
        super().__init__(message)
        self.retry_after_seconds = max(1, retry_after_seconds)


class InMemoryAuthRateLimiter:
    """Thread-safe bounded sliding-window rate limiter for login and registration attempts."""

    def __init__(
        self,
        *,
        max_attempts: int = 10,
        window_seconds: int = 300,
        max_tracked_keys: int = 4096,
    ) -> None:
        self._max_attempts = max(1, max_attempts)
        self._window_seconds = max(1, window_seconds)
        self._max_tracked_keys = max(64, max_tracked_keys)
        self._buckets: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def _prune_key(self, key: str, now_monotonic: float) -> deque[float]:
        """Drop expired timestamps for `key` and return its active timestamp deque."""
        bucket = self._buckets.get(key)
        if bucket is None:
            return deque()
        cutoff = now_monotonic - self._window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if not bucket:
            self._buckets.pop(key, None)
        return bucket

    def _evict_if_full(self, now_monotonic: float) -> None:
        """Bound dictionary cardinality so random attacker emails/IPs cannot exhaust RAM."""
        if len(self._buckets) < self._max_tracked_keys:
            return
        cutoff = now_monotonic - self._window_seconds
        expired_keys = [
            existing_key
            for existing_key, timestamps in self._buckets.items()
            if not timestamps or timestamps[-1] <= cutoff
        ]
        for expired_key in expired_keys:
            self._buckets.pop(expired_key, None)
        # If still at capacity after pruning stale entries, evict the oldest key.
        while len(self._buckets) >= self._max_tracked_keys:
            oldest_key = next(iter(self._buckets))
            self._buckets.pop(oldest_key, None)

    def check_allowed(self, keys: tuple[str, ...]) -> None:
        """Raise AuthRateLimitError if any key in `keys` is already at or above limit."""
        now_monotonic = time.monotonic()
        with self._lock:
            for key in keys:
                bucket = self._prune_key(key, now_monotonic)
                if len(bucket) >= self._max_attempts:
                    retry_after = max(
                        1,
                        math.ceil(self._window_seconds - (now_monotonic - bucket[0])),
                    )
                    raise AuthRateLimitError(
                        "Too many authentication attempts. Please wait a moment and try again.",
                        retry_after_seconds=retry_after,
                    )

    def record_attempt(self, keys: tuple[str, ...]) -> None:
        """Record an authentication failure/attempt across all given rate-limit keys."""
        now_monotonic = time.monotonic()
        with self._lock:
            for key in keys:
                self._prune_key(key, now_monotonic)
                self._evict_if_full(now_monotonic)
                bucket = self._buckets.setdefault(key, deque())
                bucket.append(now_monotonic)

    def reset_key(self, key: str) -> None:
        """Clear accumulated failure count for a specific key after legitimate authentication."""
        with self._lock:
            self._buckets.pop(key, None)

    def check_and_record(self, keys: tuple[str, ...]) -> None:
        """Verify all rate-limit keys remain below limit; record the attempt atomically."""
        now_monotonic = time.monotonic()
        with self._lock:
            for key in keys:
                bucket = self._prune_key(key, now_monotonic)
                if len(bucket) >= self._max_attempts:
                    retry_after = max(
                        1,
                        math.ceil(self._window_seconds - (now_monotonic - bucket[0])),
                    )
                    raise AuthRateLimitError(
                        "Too many authentication attempts. Please wait a moment and try again.",
                        retry_after_seconds=retry_after,
                    )

            for key in keys:
                self._evict_if_full(now_monotonic)
                bucket = self._buckets.setdefault(key, deque())
                bucket.append(now_monotonic)
