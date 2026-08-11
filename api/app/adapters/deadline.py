"""A hard ceiling on one outbound request.

``urlopen(timeout=...)`` bounds each *socket operation*, not the call. A server
that trickles bytes — OpenRouter sends keepalives while waiting on a slow
upstream provider — resets that clock on every read, so a request can hang
indefinitely while never once breaching the socket timeout.

Observed in production use: a 6 KB document sat in metadata extraction for over
ten minutes with the connection ESTABLISHED and no response, holding the ingest
lock (and therefore blocking chat) and an open database transaction throughout.

Every outbound client in this application routes through here, and
``test_network_deadlines.py`` fails the build if one stops doing so.
"""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeout

#: Default ceiling on a single request. Measured normal latencies are ~1.6s for
#: routing, ~7.4s for generation and ~0.12s for one embedding, so this is
#: generous by more than an order of magnitude and fires only on a real hang.
DEFAULT_DEADLINE = 90


def call_with_deadline[T](
    work: Callable[[], T],
    *,
    deadline: int,
    on_timeout: Callable[[int], Exception],
) -> T:
    """Run ``work``, abandoning it if it outlives ``deadline`` seconds.

    ``on_timeout`` builds the adapter's own error type, so a caller still sees
    ``OllamaError`` or ``OpenRouterError`` rather than a generic timeout.

    **Not a ``with`` block.** ``ThreadPoolExecutor.__exit__`` calls
    ``shutdown(wait=True)``, which blocks until the worker finishes — the
    context-manager form waits for exactly the hang it exists to escape, and the
    deadline does nothing at all. That mistake was made here first and caught
    only because the test suite went from 2s to 60s.

    ``shutdown(wait=False)`` abandons the worker. It is blocked in a socket read
    and dies when the socket timeout fires; a leaked thread for a few minutes is
    far cheaper than a hung ingest that takes chat down with it.
    """
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        return pool.submit(work).result(timeout=deadline)
    except FuturesTimeout as exc:
        raise on_timeout(deadline) from exc
    finally:
        pool.shutdown(wait=False)
