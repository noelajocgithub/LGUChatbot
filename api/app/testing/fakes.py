"""Fakes, shipped inside the package rather than in ``tests/`` (§5.2).

Two reasons they live here: the admin UI can optionally run against them to
answer "is retrieval broken, or is Ollama broken?", and they stay under the same
type-checking and linting as production code.

**No fake here calls a real model, a network, or a disk.**
"""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time
from typing import Any


class DeterministicEmbedding:
    """A hashing bag-of-tokens embedder with *real* lexical similarity.

    Random vectors would make retrieval tests meaningless: ranking becomes
    arbitrary, so an assertion about ordering asserts nothing. Instead each
    token is hashed into one of ``dim`` buckets and accumulated with sublinear
    term weighting, then L2-normalised. The result is that "business permit fee"
    genuinely scores closer to a permit-fee chunk than to a garbage-collection
    chunk, so ordering assertions are both deterministic and meaningful.
    """

    def __init__(self, dim: int = 64, model: str = "fake-deterministic") -> None:
        if dim <= 0:
            raise ValueError("dim must be positive")
        self.dim = dim
        self.model = model
        self.calls: list[list[str]] = []

    def _tokens(self, text: str) -> list[str]:
        return re.findall(r"[a-z0-9]+", text.lower())

    def _bucket(self, token: str) -> int:
        digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
        return int.from_bytes(digest, "big") % self.dim

    def embed_one(self, text: str) -> list[float]:
        vector = [0.0] * self.dim
        counts: dict[str, int] = {}
        for token in self._tokens(text):
            counts[token] = counts.get(token, 0) + 1
        for token, count in counts.items():
            # Sublinear weighting, as in tf-idf: a token repeated ten times is
            # more important than one occurrence, but not ten times so.
            vector[self._bucket(token)] += 1.0 + math.log(count)

        norm = math.sqrt(sum(value * value for value in vector))
        if norm == 0.0:
            return vector
        return [value / norm for value in vector]

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        return [self.embed_one(text) for text in texts]


def cosine(a: list[float], b: list[float]) -> float:
    """Convenience for tests asserting on similarity directly."""
    return sum(x * y for x, y in zip(a, b, strict=True))


class ScriptedChatError(AssertionError):
    """Raised when a prompt matches no script entry."""


@dataclass
class ChatCall:
    system: str
    user: str
    json_schema: dict[str, Any] | None
    temperature: float


class ScriptedChat:
    """A ChatPort whose responses are chosen by matching the prompt.

    Constructed with ``(matcher, response)`` pairs where the matcher is a
    substring or a compiled regex tested against the combined prompt.

    **On no match it raises loudly.** A silent default response would let a
    broken prompt pass every test in the suite, which is the exact failure mode
    a fake is supposed to prevent.
    """

    def __init__(
        self,
        script: list[tuple[str | re.Pattern[str], str]] | None = None,
        model: str = "fake-chat",
    ) -> None:
        self.script = list(script or [])
        self.model = model
        self.calls: list[ChatCall] = []

    def add(self, matcher: str | re.Pattern[str], response: str) -> ScriptedChat:
        self.script.append((matcher, response))
        return self

    def complete(
        self,
        system: str,
        user: str,
        *,
        json_schema: dict[str, Any] | None = None,
        temperature: float = 0.0,
    ) -> str:
        self.calls.append(ChatCall(system, user, json_schema, temperature))
        haystack = f"{system}\n{user}"
        for matcher, response in self.script:
            if isinstance(matcher, re.Pattern):
                if matcher.search(haystack):
                    return response
            elif matcher in haystack:
                return response
        raise ScriptedChatError(
            "ScriptedChat has no entry matching this prompt. Add one, or assert "
            "the failure deliberately.\n"
            f"--- system ---\n{system[:400]}\n--- user ---\n{user[:400]}"
        )


class ScriptedReranker:
    """Reorders candidates by an explicit id list, so rerank needs no model."""

    def __init__(self, order: list[int], name: str = "scripted-reranker") -> None:
        self.order = list(order)
        self.name = name
        self.calls: list[tuple[str, int]] = []

    def rank(self, query: str, candidates: list[Any], top_k: int) -> list[Any]:
        self.calls.append((query, len(candidates)))
        position = {chunk_id: index for index, chunk_id in enumerate(self.order)}
        ordered = sorted(
            candidates,
            key=lambda c: position.get(getattr(c, "chunk_id", None), len(self.order)),
        )
        return ordered[:top_k]


class IdentityReranker:
    """Pass-through, for tests where reranking is not the subject."""

    name = "identity-reranker"

    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []

    def rank(self, query: str, candidates: list[Any], top_k: int) -> list[Any]:
        self.calls.append((query, len(candidates)))
        return list(candidates[:top_k])


@dataclass
class FixedClock:
    """A ClockPort frozen at a stated date, so every temporal test says its 'today'."""

    today_value: date = date(2026, 3, 1)
    time_value: time = time(9, 0, 0)

    def today(self) -> date:
        return self.today_value

    def now(self) -> datetime:
        return datetime.combine(self.today_value, self.time_value)

    def advance(self, days: int) -> None:
        from datetime import timedelta

        self.today_value = self.today_value + timedelta(days=days)


@dataclass
class InMemoryConfigRepo:
    """A ConfigRepo backed by a dict, seeded from the §12 defaults."""

    values: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.values:
            from app.config import SYSTEM_CONFIG_DEFAULTS

            self.values = dict(SYSTEM_CONFIG_DEFAULTS)

    def get(self, key: str, default: Any = None) -> Any:
        return self.values.get(key, default)

    def set(self, key: str, value: Any) -> None:
        self.values[key] = value

    def all(self) -> dict[str, Any]:
        return dict(self.values)
