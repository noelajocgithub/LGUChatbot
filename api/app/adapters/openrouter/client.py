"""OpenRouter adapter. Implements ``ChatPort`` for the chat and router roles.

Operator decision (DECISIONS.md 2026-08-06-02): the two generative roles move
off Ollama to ``deepseek/deepseek-v4-flash-0731``. **Embeddings do not** —
OpenRouter serves no embedding models, so ``OllamaEmbedding`` stays exactly as
it was and the 1024-dim vectors already in the database remain valid.

Structurally this is a straight swap: both classes satisfy the same ``ChatPort``
protocol, so nothing in ``core/`` or ``services/`` knows which one it is holding.
That is the ports-and-adapters rule earning its keep — the change is one
constructor in ``container.py`` plus this file.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any

from app.adapters.deadline import DEFAULT_DEADLINE, call_with_deadline

DEFAULT_HOST = "https://openrouter.ai/api/v1"

#: Per-socket-operation timeout handed to ``urlopen``.
DEFAULT_TIMEOUT = 180


#: Sent as OpenRouter attribution headers. They are optional, but a request
#: without them is attributed to nothing on the dashboard, which makes spend
#: impossible to trace back to this app.
APP_TITLE = "LGU Knowledge Base"
APP_REFERER = "http://localhost:5173"


class OpenRouterError(RuntimeError):
    pass


def _post(
    host: str,
    path: str,
    payload: dict[str, Any],
    api_key: str,
    timeout: int,
    deadline: int = DEFAULT_DEADLINE,
) -> dict[str, Any]:
    request = urllib.request.Request(
        f"{host.rstrip('/')}{path}",
        data=json.dumps(payload).encode(),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "HTTP-Referer": APP_REFERER,
            "X-Title": APP_TITLE,
        },
    )

    def send() -> dict[str, Any]:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read())

    try:
        return call_with_deadline(
            send,
            deadline=deadline,
            on_timeout=lambda seconds: OpenRouterError(
                f"OpenRouter did not respond within {seconds}s. The connection stayed open, "
                "which a socket timeout alone does not catch."
            ),
        )
    except urllib.error.HTTPError as exc:
        body = exc.read().decode(errors="replace")[:400]
        # 401 and 402 are the two an operator will actually hit, and the generic
        # "HTTP 401" tells them nothing about which of the two it is.
        if exc.code == 401:
            raise OpenRouterError(
                "OpenRouter rejected the API key (401). Check OPENROUTER_API_KEY in .env."
            ) from exc
        if exc.code == 402:
            raise OpenRouterError(
                "OpenRouter reports insufficient credit (402). Top up the account."
            ) from exc
        if exc.code == 429:
            raise OpenRouterError(
                "OpenRouter rate-limited this request (429). Retry, or raise the account limit."
            ) from exc
        raise OpenRouterError(f"HTTP {exc.code} from OpenRouter: {body}") from exc
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise OpenRouterError(
            f"OpenRouter unreachable at {host}: {exc}. Unlike Ollama this needs working internet."
        ) from exc


def _is_json_schema(candidate: Any) -> bool:
    return isinstance(candidate, dict) and "type" in candidate and "properties" in candidate


class OpenRouterChat:
    """Implements ChatPort against OpenRouter's OpenAI-compatible endpoint.

    Two behaviours are carried over from ``OllamaChat`` deliberately, because
    the reasons behind them are about *this application*, not about Ollama:

    **Reasoning is disabled on every call** — ``{"enabled": False}``, not
    ``{"exclude": True}``. The difference is not cosmetic and cost real latency
    before it was found: ``exclude`` suppresses reasoning from the *response*
    while the model still generates it, so the tokens are still produced, still
    billed and still waited on. Measured on the router prompt, same question:

    ===========================  ================  ==================
    setting                      reasoning tokens  completion tokens
    ===========================  ================  ==================
    ``{"exclude": True}``        146               269
    ``{"enabled": False}``       0                 124
    ``{"effort": "minimal"}``    882               1002
    ===========================  ================  ==================

    This is the hosted equivalent of the local ``think: false``, and the same
    trap in a different costume — the local one failed loudly with empty
    content, this one just quietly took twice as long.

    **A real JSON Schema is sent, not ``{"type": "json_object"}``.** Plain JSON
    mode yields valid JSON in a schema the model invented; the citation contract
    then parses cleanly and produces zero claims. The model advertises
    ``structured_outputs`` support, so the schema constrains generation itself.
    """

    def __init__(
        self,
        model: str,
        *,
        api_key: str,
        host: str = DEFAULT_HOST,
        timeout: int = DEFAULT_TIMEOUT,
        deadline: int = DEFAULT_DEADLINE,
        max_tokens: int | None = None,
    ) -> None:
        if not api_key:
            raise OpenRouterError(
                "No OpenRouter API key. Set OPENROUTER_API_KEY in .env — "
                "the chat and router roles cannot run without it."
            )
        self.model = model
        self.api_key = api_key
        self.host = host.rstrip("/")
        self.timeout = timeout
        self.deadline = deadline
        self.max_tokens = max_tokens
        self.last_latency_ms: float = 0.0

    def complete(
        self,
        system: str,
        user: str,
        *,
        json_schema: dict[str, Any] | None = None,
        temperature: float = 0.0,
    ) -> str:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": temperature,
            "stream": False,
            # `enabled: False`, not `exclude: True` — see the class docstring.
            # `exclude` only hides the reasoning; the model still generates it.
            "reasoning": {"enabled": False},
            # OpenRouter reroutes per request, and providers differ sharply:
            # four consecutive probe calls landed on CoreWeave, SiliconFlow,
            # DeepInfra and Venice, with a 6x spread in latency. Sorting by
            # throughput trades a possible fraction of a cent for a far tighter
            # latency distribution, which is what a user actually feels.
            "provider": {"sort": "throughput"},
        }
        if self.max_tokens:
            payload["max_tokens"] = self.max_tokens

        if json_schema is not None:
            if _is_json_schema(json_schema):
                payload["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "response",
                        "strict": True,
                        "schema": json_schema,
                    },
                }
            else:
                payload["response_format"] = {"type": "json_object"}

        started = time.monotonic()
        result = _post(
            self.host, "/chat/completions", payload, self.api_key, self.timeout, self.deadline
        )
        self.last_latency_ms = (time.monotonic() - started) * 1000

        # OpenRouter returns upstream provider failures as a 200 with an `error`
        # member rather than an HTTP error status, so a bare `choices` lookup
        # would surface a real outage as "malformed response".
        if "error" in result and not result.get("choices"):
            error = result["error"]
            message = error.get("message") if isinstance(error, dict) else str(error)
            raise OpenRouterError(f"OpenRouter returned an error: {message}")

        choices = result.get("choices") or []
        if not choices:
            raise OpenRouterError(f"no choices in response: {str(result)[:200]}")

        message = choices[0].get("message") or {}
        content = message.get("content")

        if isinstance(content, str) and content.strip():
            return content

        # Empty content with reasoning present means the model spent the budget
        # thinking. Name the remedy, as the Ollama adapter does for `think`.
        if message.get("reasoning"):
            finish = choices[0].get("finish_reason")
            raise OpenRouterError(
                f"{self.model} returned only reasoning and no answer "
                f"(finish_reason={finish!r}). Reasoning is already excluded; "
                "raise max_tokens if this persists."
            )
        if not isinstance(content, str):
            raise OpenRouterError(f"no message content in response: {str(result)[:200]}")
        return content


def list_models(
    host: str = DEFAULT_HOST, api_key: str | None = None, timeout: int = 10
) -> list[dict[str, Any]]:
    """The catalogue, for the admin models panel.

    Shaped like ``ollama list`` output so the existing panel keeps working:
    ``name`` and ``parameter_size``. ``size_gb`` is meaningless for a hosted
    model and is reported as 0 rather than invented — nothing is resident.
    """
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    request = urllib.request.Request(f"{host.rstrip('/')}/models", headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read())
    except (urllib.error.URLError, OSError, TimeoutError, json.JSONDecodeError) as exc:
        raise OpenRouterError(f"could not list OpenRouter models: {exc}") from exc

    models: list[dict[str, Any]] = []
    for entry in payload.get("data") or []:
        identifier = entry.get("id")
        if not identifier:
            continue
        models.append(
            {
                "name": identifier,
                "size": 0,
                "details": {"parameter_size": None},
                "context_length": entry.get("context_length"),
            }
        )
    return models
