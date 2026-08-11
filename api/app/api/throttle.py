"""Failed-login throttling for the single admin account (§2.7).

Argon2 makes each guess expensive, but nothing stopped a client from making
them indefinitely: the password is the only thing between an unauthenticated
caller and every admin route, and the app listens on a network interface.

In-process and per-client-address, which is the right shape for a
single-process, single-admin deployment: no store to keep in sync, and a
restart clears it. Successful authentication clears the counter, so an operator
who mistypes twice and then succeeds is never locked out.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

#: Consecutive failures from one address before it is locked out.
MAX_FAILURES = 10

#: Failures older than this stop counting, so occasional typos never accumulate
#: into a lockout.
WINDOW_SECONDS = 900

#: How long an address stays locked out once it trips the limit.
LOCKOUT_SECONDS = 900

#: Addresses tracked at once. Bounded so a spray across forged addresses cannot
#: grow the table without limit; the least recently seen entry is evicted.
MAX_TRACKED_CLIENTS = 1024

UNKNOWN_CLIENT = "unknown"


@dataclass
class _Attempts:
    failures: list[float] = field(default_factory=list)
    locked_until: float = 0.0
    last_seen: float = 0.0


class LoginThrottle:
    """Counts failed logins per client and reports when to refuse outright."""

    def __init__(
        self,
        *,
        max_failures: int = MAX_FAILURES,
        window_seconds: int = WINDOW_SECONDS,
        lockout_seconds: int = LOCKOUT_SECONDS,
        max_clients: int = MAX_TRACKED_CLIENTS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.max_failures = max_failures
        self.window_seconds = window_seconds
        self.lockout_seconds = lockout_seconds
        self.max_clients = max_clients
        self.clock = clock
        self._lock = threading.Lock()
        self._clients: dict[str, _Attempts] = {}

    def retry_after(self, client: str) -> int | None:
        """Seconds until ``client`` may try again, or ``None`` if it may now."""
        with self._lock:
            entry = self._clients.get(client)
            if entry is None:
                return None
            remaining = entry.locked_until - self.clock()
            return max(1, int(remaining)) if remaining > 0 else None

    def record_failure(self, client: str) -> None:
        now = self.clock()
        with self._lock:
            entry = self._clients.get(client)
            if entry is None:
                self._evict_if_full()
                entry = self._clients.setdefault(client, _Attempts())
            entry.last_seen = now
            entry.failures = [t for t in entry.failures if now - t < self.window_seconds]
            entry.failures.append(now)
            if len(entry.failures) >= self.max_failures:
                entry.locked_until = now + self.lockout_seconds
                entry.failures.clear()

    def record_success(self, client: str) -> None:
        with self._lock:
            self._clients.pop(client, None)

    def _evict_if_full(self) -> None:
        """Make room for one new entry. Caller holds the lock.

        Expired entries go first, then the least recently seen *unlocked* one. A
        live lockout is evicted only when nothing else can be, so an attacker
        cannot clear their own lockout by spraying forged addresses.
        """
        if len(self._clients) < self.max_clients:
            return

        now = self.clock()
        expired = [
            key
            for key, entry in self._clients.items()
            if entry.locked_until <= now and now - entry.last_seen >= self.window_seconds
        ]
        for key in expired:
            del self._clients[key]
        if len(self._clients) < self.max_clients:
            return

        unlocked = [
            key for key, entry in self._clients.items() if self._clients[key].locked_until <= now
        ]
        pool = unlocked or list(self._clients)
        del self._clients[min(pool, key=lambda key: self._clients[key].last_seen)]
