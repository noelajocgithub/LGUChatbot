"""Ollama HTTP adapters (§2.3, §2.6). Thin: they translate, they do not decide."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any

from app.adapters.deadline import DEFAULT_DEADLINE, call_with_deadline

DEFAULT_TIMEOUT = 300


class OllamaError(RuntimeError):
    """Raised when Ollama is unreachable or returns an unusable response."""


def _post(
    host: str,
    path: str,
    payload: dict[str, Any],
    timeout: int,
    deadline: int = DEFAULT_DEADLINE,
) -> dict[str, Any]:
    request = urllib.request.Request(
        f"{host}{path}",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    def send() -> dict[str, Any]:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read())

    try:
        # Same hazard as the hosted client: `urlopen`'s timeout bounds each
        # socket operation, not the request. A wedged Ollama that holds the
        # connection open would freeze an ingest — embeddings run in a loop over
        # every batch — with no error and no end.
        return call_with_deadline(
            send,
            deadline=deadline,
            on_timeout=lambda seconds: OllamaError(
                f"Ollama did not respond within {seconds}s at {host}. The connection stayed "
                "open, which a socket timeout alone does not catch."
            ),
        )
    except urllib.error.HTTPError as exc:
        raise OllamaError(f"{path} returned {exc.code}: {exc.read()[:200]!r}") from exc
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise OllamaError(f"Ollama unreachable at {host}. Start it with: ollama serve") from exc


class OllamaEmbedding:
    """Implements EmbeddingPort.

    Vectors are L2-normalised at write time (§2.5) so cosine distance in pgvector
    is a plain dot product and the HNSW index behaves as intended.
    """

    def __init__(
        self,
        model: str,
        *,
        host: str = "http://127.0.0.1:11434",
        dim: int | None = None,
        keep_alive: str = "0",
        timeout: int = DEFAULT_TIMEOUT,
        deadline: int = DEFAULT_DEADLINE,
    ) -> None:
        self.model = model
        self.host = host.rstrip("/")
        self.keep_alive = keep_alive
        self.timeout = timeout
        self.deadline = deadline
        self._dim = dim

    @property
    def dim(self) -> int:
        if self._dim is None:
            self._dim = len(self.embed(["dimension probe"])[0])
        return self._dim

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        payload = {"model": self.model, "input": texts, "keep_alive": self.keep_alive}
        result = _post(self.host, "/api/embed", payload, self.timeout, self.deadline)
        vectors = result.get("embeddings")
        if not isinstance(vectors, list) or len(vectors) != len(texts):
            raise OllamaError(f"expected {len(texts)} embeddings, got {len(vectors or [])}")
        return [normalize(vector) for vector in vectors]

    def unload(self) -> None:
        """Drop the model from memory (§2.6 keep-alive policy)."""
        try:
            _post(
                self.host,
                "/api/embed",
                {"model": self.model, "input": "", "keep_alive": 0},
                timeout=30,
            )
        except OllamaError:
            pass  # unloading is best-effort; failing to free memory is not fatal


def _is_json_schema(candidate: Any) -> bool:
    """Is this a real JSON Schema, or just a shape hint for the prompt?"""
    return isinstance(candidate, dict) and "type" in candidate and "properties" in candidate


def normalize(vector: list[float]) -> list[float]:
    magnitude = sum(value * value for value in vector) ** 0.5
    if magnitude == 0:
        return list(vector)
    return [value / magnitude for value in vector]


class OllamaChat:
    """Implements ChatPort.

    **Reasoning is disabled on every call** (``think: false``). Both configured
    models are thinking models, and Ollama returns their reasoning in a separate
    ``thinking`` field rather than as inline ``<think>`` tags. Left enabled,
    ``qwen3.5:0.8b`` spends its whole token budget reasoning — ``done_reason``
    comes back as ``length`` with an **empty** ``content`` — so every structured
    call fails and falls back. Measured on this machine: 39s of nothing with
    thinking on, 1.9s of valid JSON with it off.

    ``core.llm_output.extract_json`` still guards the response: it handles code
    fences, prose, and inline ``<think>`` tags from models or Ollama versions
    that emit them that way.
    """

    def __init__(
        self,
        model: str,
        *,
        host: str = "http://127.0.0.1:11434",
        keep_alive: str = "5m",
        timeout: int = DEFAULT_TIMEOUT,
        deadline: int = DEFAULT_DEADLINE,
        num_ctx: int | None = None,
        think: bool = False,
    ) -> None:
        self.model = model
        self.host = host.rstrip("/")
        self.keep_alive = keep_alive
        self.timeout = timeout
        self.deadline = deadline
        self.num_ctx = num_ctx
        self.think = think
        self.last_latency_ms: float = 0.0

    def complete(
        self,
        system: str,
        user: str,
        *,
        json_schema: dict[str, Any] | None = None,
        temperature: float = 0.0,
    ) -> str:
        options: dict[str, Any] = {"temperature": temperature}
        if self.num_ctx:
            options["num_ctx"] = self.num_ctx

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "stream": False,
            "keep_alive": self.keep_alive,
            "think": self.think,
            "options": options,
        }
        if json_schema is not None:
            # A real JSON Schema constrains *generation*, not just the syntax.
            # With plain `format: "json"` gemma4:e2b returns valid JSON in a
            # schema it invented — `{"S1": "forty-five pesos"}` where the
            # contract asked for `{"claims": [...]}` — which parses fine and
            # then yields no claims at all. Passing the schema fixes it at the
            # source rather than by begging in the prompt.
            payload["format"] = json_schema if _is_json_schema(json_schema) else "json"

        started = time.monotonic()
        result = _post(self.host, "/api/chat", payload, self.timeout, self.deadline)
        self.last_latency_ms = (time.monotonic() - started) * 1000

        message = result.get("message") or {}
        content = message.get("content")

        if isinstance(content, str) and content.strip():
            return content

        # An empty content with a populated `thinking` field means the model
        # reasoned instead of answering — usually because it hit the token limit
        # mid-thought. Report it precisely rather than as "no content", because
        # the remedy (think=False, or a bigger num_predict) is specific.
        thinking = message.get("thinking")
        if thinking:
            raise OllamaError(
                f"{self.model} returned only reasoning and no answer "
                f"(done_reason={result.get('done_reason')!r}). "
                "Set think=False for structured calls."
            )
        if not isinstance(content, str):
            raise OllamaError(f"no message content in response: {str(result)[:200]}")
        return content


def list_models(host: str = "http://127.0.0.1:11434", timeout: int = 10) -> list[dict[str, Any]]:
    """`ollama list` equivalent, for the admin models panel."""
    request = urllib.request.Request(f"{host.rstrip('/')}/api/tags")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read()).get("models", [])
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise OllamaError(f"Ollama unreachable at {host}") from exc


def running_models(host: str = "http://127.0.0.1:11434", timeout: int = 10) -> list[dict[str, Any]]:
    """`ollama ps` equivalent, for the admin live memory panel (§2.6)."""
    request = urllib.request.Request(f"{host.rstrip('/')}/api/ps")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read()).get("models", [])
    except (urllib.error.URLError, OSError, TimeoutError):
        return []
