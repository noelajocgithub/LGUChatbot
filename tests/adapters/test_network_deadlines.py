"""Structural + behavioural test: no outbound call can hang forever.

This guards a whole class of bug rather than one instance.

``urlopen(timeout=...)`` bounds each *socket operation*, not the request. A
server that trickles bytes resets that clock on every read, so a call can hang
indefinitely without ever breaching the socket timeout. It happened: a 6 KB
document sat in metadata extraction for over ten minutes, holding the ingest
lock — which blocks chat — and an open database transaction.

**These are behavioural, deliberately.** The first version of this file only
grepped each adapter for ``call_with_deadline``, and a deliberately broken
client passed it: the string was still present on a line that no longer ran.
A guard that cannot fail is worse than no guard, because it is trusted. Each
test below hangs a fake socket and requires the client to give up.

Nothing here reaches the network (§5.1); the socket itself is the fake.
"""

from __future__ import annotations

import time
import urllib.error
from pathlib import Path

import pytest

from app.adapters.deadline import call_with_deadline
from app.adapters.ollama.client import OllamaChat, OllamaEmbedding, OllamaError
from app.adapters.openrouter.client import OpenRouterChat, OpenRouterError

ADAPTERS = Path(__file__).resolve().parents[2] / "api" / "app" / "adapters"

#: Adapter modules that open sockets, each of which must have a hang test
#: below. Adding a client without adding a test fails
#: `test_every_outbound_module_is_covered`.
COVERED_MODULES = {"ollama/client.py", "openrouter/client.py"}

#: Long enough that a working deadline is unambiguous, short enough that a
#: broken one fails the suite quickly rather than looking like a slow test.
HANG_SECONDS = 30
DEADLINE = 1
TOLERANCE = 10


@pytest.fixture
def hanging_socket(monkeypatch):
    """A server that accepts the connection and then says nothing.

    This is the real failure shape: not a refused connection, which every
    client already handles, but an open one that never answers.
    """

    def hang(*args, **kwargs):
        time.sleep(HANG_SECONDS)
        raise AssertionError("the client waited out a hang instead of abandoning it")

    monkeypatch.setattr("urllib.request.urlopen", hang)


def assert_gives_up(call, error_type):
    started = time.monotonic()
    with pytest.raises(error_type):
        call()
    elapsed = time.monotonic() - started
    assert elapsed < TOLERANCE, (
        f"took {elapsed:.1f}s to give up on a hung socket — the deadline is not being "
        "enforced, or the worker is being waited on rather than abandoned"
    )


class TestNoClientCanHang:
    def test_openrouter_chat_gives_up(self, hanging_socket):
        assert_gives_up(
            lambda: OpenRouterChat("m", api_key="k", deadline=DEADLINE).complete("s", "u"),
            OpenRouterError,
        )

    def test_ollama_chat_gives_up(self, hanging_socket):
        assert_gives_up(lambda: OllamaChat("m", deadline=DEADLINE).complete("s", "u"), OllamaError)

    def test_ollama_embedding_gives_up(self, hanging_socket):
        """Embeddings run in a loop over every batch, so a hang here freezes a
        whole ingest — and ingest holds the chat lock."""
        assert_gives_up(
            lambda: OllamaEmbedding("m", dim=8, deadline=DEADLINE).embed(["x"]), OllamaError
        )


class TestTheCoverageIsNotVacuous:
    def test_every_outbound_module_is_covered(self):
        """A new client must come with a hang test, not just a deadline call."""
        # The fully qualified call, not the bare name: `deadline.py` discusses
        # `urlopen(...)` in its docstring without ever calling it.
        opening_sockets = {
            str(path.relative_to(ADAPTERS))
            for path in ADAPTERS.rglob("*.py")
            if "urllib.request.urlopen(" in path.read_text()
        }
        assert opening_sockets, "no adapter opens a socket — has the transport moved?"
        missing = opening_sockets - COVERED_MODULES
        assert not missing, (
            f"these adapters open sockets with no hang test: {sorted(missing)}. "
            "Add one to this file rather than trusting the socket timeout."
        )


class TestTheHelperItself:
    def test_a_prompt_result_is_returned_untouched(self):
        assert call_with_deadline(lambda: 42, deadline=5, on_timeout=RuntimeError) == 42

    def test_it_raises_the_adapter_s_own_error_type(self):
        """So existing `except OllamaError` handling keeps working."""
        with pytest.raises(OpenRouterError, match="gave up"):
            call_with_deadline(
                lambda: time.sleep(HANG_SECONDS),
                deadline=DEADLINE,
                on_timeout=lambda s: OpenRouterError("gave up"),
            )

    def test_a_real_error_propagates_rather_than_becoming_a_timeout(self):
        def boom():
            raise urllib.error.URLError("connection refused")

        with pytest.raises(urllib.error.URLError):
            call_with_deadline(boom, deadline=5, on_timeout=RuntimeError)
