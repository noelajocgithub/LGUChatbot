"""The Ollama adapters' request shaping and error paths.

No test here contacts the daemon (§5.1) — the HTTP call is substituted. What is
tested is the *payload we send* and how we interpret what comes back, both of
which caused real failures on this machine.
"""

from __future__ import annotations

import io
import json
import urllib.error

import pytest

from app.adapters.ollama.client import (
    OllamaChat,
    OllamaEmbedding,
    OllamaError,
    _post,
    list_models,
    normalize,
    running_models,
)


@pytest.fixture
def captured(monkeypatch):
    """Capture the outgoing payload and return a scripted response."""
    seen: dict = {}
    response: dict = {"message": {"content": '{"ok": true}'}}

    def fake_post(host, path, payload, timeout):
        seen.update({"host": host, "path": path, "payload": payload})
        return response

    monkeypatch.setattr("app.adapters.ollama.client._post", fake_post)
    return seen, response


class TestChatPayload:
    def test_thinking_is_disabled_by_default(self, captured):
        """The single most consequential setting on this machine.

        With thinking on, `qwen3.5:0.8b` spends its whole budget reasoning and
        returns empty content — measured at 39s of nothing versus 1.9s of valid
        JSON with it off.
        """
        seen, _ = captured
        OllamaChat("qwen3.5:0.8b").complete("sys", "user")
        assert seen["payload"]["think"] is False

    def test_thinking_can_be_re_enabled_deliberately(self, captured):
        seen, _ = captured
        OllamaChat("m", think=True).complete("sys", "user")
        assert seen["payload"]["think"] is True

    def test_json_format_is_requested_only_with_a_schema(self, captured):
        seen, _ = captured
        OllamaChat("m").complete("sys", "user")
        assert "format" not in seen["payload"]
        OllamaChat("m").complete("sys", "user", json_schema={"a": 1})
        assert seen["payload"]["format"] == "json"

    def test_the_system_and_user_messages_are_sent_in_order(self, captured):
        seen, _ = captured
        OllamaChat("m").complete("SYSTEM", "USER")
        messages = seen["payload"]["messages"]
        assert [m["role"] for m in messages] == ["system", "user"]
        assert messages[0]["content"] == "SYSTEM"

    def test_keep_alive_is_sent(self, captured):
        seen, _ = captured
        OllamaChat("m", keep_alive="5m").complete("s", "u")
        assert seen["payload"]["keep_alive"] == "5m"

    def test_temperature_is_passed_through(self, captured):
        seen, _ = captured
        OllamaChat("m").complete("s", "u", temperature=0.2)
        assert seen["payload"]["options"]["temperature"] == 0.2

    def test_latency_is_recorded(self, captured):
        chat = OllamaChat("m")
        chat.complete("s", "u")
        assert chat.last_latency_ms >= 0


class TestChatResponse:
    def test_content_is_returned_verbatim(self, captured):
        _, response = captured
        response["message"]["content"] = '{"intent": "factual_lookup"}'
        assert OllamaChat("m").complete("s", "u") == '{"intent": "factual_lookup"}'

    def test_reasoning_only_is_a_precise_error_not_a_generic_one(self, captured):
        """The remedy is specific, so the message must be too."""
        _, response = captured
        response["message"] = {"content": "", "thinking": "Thinking Process: ..."}
        response["done_reason"] = "length"
        with pytest.raises(OllamaError, match="only reasoning"):
            OllamaChat("qwen3.5:0.8b").complete("s", "u")

    def test_the_error_names_the_model_and_the_fix(self, captured):
        _, response = captured
        response["message"] = {"content": "", "thinking": "..."}
        with pytest.raises(OllamaError) as caught:
            OllamaChat("qwen3.5:0.8b").complete("s", "u")
        assert "qwen3.5:0.8b" in str(caught.value)
        assert "think=False" in str(caught.value)

    def test_empty_content_without_reasoning_is_returned_for_the_caller_to_judge(self, captured):
        """Blank but present is not the reasoning failure, so it is not that error."""
        _, response = captured
        response["message"] = {"content": "   "}
        assert OllamaChat("m").complete("s", "u") == "   "

    def test_a_missing_content_field_is_an_error(self, captured):
        _, response = captured
        response["message"] = {}
        with pytest.raises(OllamaError, match="no message content"):
            OllamaChat("m").complete("s", "u")


class TestEmbedding:
    def test_vectors_are_normalised_at_write_time(self, monkeypatch):
        """§2.5: cosine distance in pgvector is then a plain dot product."""
        monkeypatch.setattr(
            "app.adapters.ollama.client._post",
            lambda *a, **k: {"embeddings": [[3.0, 4.0]]},
        )
        vector = OllamaEmbedding("m").embed(["x"])[0]
        assert vector == [0.6, 0.8]
        assert sum(v * v for v in vector) == pytest.approx(1.0)

    def test_an_empty_batch_makes_no_request(self, monkeypatch):
        def explode(*a, **k):
            raise AssertionError("should not have called Ollama")

        monkeypatch.setattr("app.adapters.ollama.client._post", explode)
        assert OllamaEmbedding("m").embed([]) == []

    def test_a_short_batch_is_an_error_not_a_silent_mismatch(self, monkeypatch):
        """Returning fewer vectors than texts would misalign every chunk."""
        monkeypatch.setattr(
            "app.adapters.ollama.client._post", lambda *a, **k: {"embeddings": [[1.0]]}
        )
        with pytest.raises(OllamaError, match="expected 2 embeddings"):
            OllamaEmbedding("m").embed(["a", "b"])

    def test_interactive_keep_alive_is_zero(self, monkeypatch):
        seen: dict = {}

        def fake_post(host, path, payload, timeout):
            seen.update(payload)
            return {"embeddings": [[1.0]]}

        monkeypatch.setattr("app.adapters.ollama.client._post", fake_post)
        OllamaEmbedding("m", keep_alive="0").embed(["x"])
        assert seen["keep_alive"] == "0"

    def test_the_zero_vector_survives_normalisation(self):
        assert normalize([0.0, 0.0]) == [0.0, 0.0]


class TestStructuredOutputSchema:
    """§7.8 depends on the model returning *our* schema, not a plausible one.

    With plain `format: "json"`, gemma4:e2b returns valid JSON in a schema it
    invented — `{"S1": "forty-five pesos"}` where the contract asked for
    `{"claims": [...]}`. That parses cleanly and yields no claims at all, so the
    answer silently becomes a no-answer. Passing a real JSON Schema constrains
    generation instead of requesting it.
    """

    REAL_SCHEMA = {
        "type": "object",
        "properties": {"claims": {"type": "array"}},
        "required": ["claims"],
    }

    def test_a_real_schema_is_sent_as_the_format(self, captured):
        seen, _ = captured
        OllamaChat("m").complete("s", "u", json_schema=self.REAL_SCHEMA)
        assert seen["payload"]["format"] == self.REAL_SCHEMA

    def test_a_shape_hint_falls_back_to_plain_json_mode(self, captured):
        """A dict without `type`/`properties` is a prompt illustration."""
        seen, _ = captured
        OllamaChat("m").complete("s", "u", json_schema={"claims": [{"text": "..."}]})
        assert seen["payload"]["format"] == "json"

    def test_no_schema_means_no_format_at_all(self, captured):
        seen, _ = captured
        OllamaChat("m").complete("s", "u")
        assert "format" not in seen["payload"]

    def test_the_real_schemas_shipped_are_valid_json_schemas(self):
        from app.core.routing import ROUTER_JSON_SCHEMA
        from app.services.metadata_service import EXTRACTION_SCHEMA
        from app.services.query_service import ANSWER_SCHEMA

        for schema in (ANSWER_SCHEMA, EXTRACTION_SCHEMA, ROUTER_JSON_SCHEMA):
            assert schema["type"] == "object"
            assert schema["properties"]
            assert schema["required"]

    def test_the_answer_schema_requires_claims(self):
        from app.services.query_service import ANSWER_SCHEMA

        assert "claims" in ANSWER_SCHEMA["required"]
        item = ANSWER_SCHEMA["properties"]["claims"]["items"]
        assert set(item["required"]) == {"text", "sources"}


def fake_urlopen(monkeypatch, body=None, *, raises: Exception | None = None) -> list:
    """Substitute the socket, not the adapter. Returns the requests it saw."""
    seen: list = []

    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

    def opener(request, timeout=None):
        seen.append((request, timeout))
        if raises is not None:
            raise raises
        return Response(json.dumps(body if body is not None else {}).encode())

    monkeypatch.setattr("urllib.request.urlopen", opener)
    return seen


class TestTransport:
    def test_the_payload_is_posted_as_json_to_the_host(self, monkeypatch):
        seen = fake_urlopen(monkeypatch, {"ok": True})

        assert _post("http://h:11434", "/api/chat", {"model": "m"}, 30) == {"ok": True}
        request, timeout = seen[0]
        assert request.full_url == "http://h:11434/api/chat"
        assert request.headers["Content-type"] == "application/json"
        assert json.loads(request.data) == {"model": "m"}
        assert timeout == 30

    def test_an_http_error_reports_the_status_and_the_body(self, monkeypatch):
        error = urllib.error.HTTPError(
            "http://h/api/chat", 404, "Not Found", {}, io.BytesIO(b"model not found")
        )
        fake_urlopen(monkeypatch, raises=error)

        with pytest.raises(OllamaError, match="returned 404") as caught:
            _post("http://h", "/api/chat", {}, 30)
        assert "model not found" in str(caught.value)

    @pytest.mark.parametrize(
        "failure",
        [urllib.error.URLError("refused"), OSError("broken pipe"), TimeoutError()],
    )
    def test_an_unreachable_daemon_names_the_remedy(self, monkeypatch, failure):
        """The message has to say `ollama serve`, or the operator has to guess."""
        fake_urlopen(monkeypatch, raises=failure)

        with pytest.raises(OllamaError, match="ollama serve"):
            _post("http://127.0.0.1:11434", "/api/embed", {}, 30)


class TestEmbeddingDimension:
    def test_the_dimension_is_probed_when_it_is_not_supplied(self, monkeypatch):
        """§2.3: the dimension is discovered by embedding, never read from metadata."""
        seen: list = []

        def fake_post(host, path, payload, timeout):
            seen.append(payload)
            return {"embeddings": [[1.0] * 64]}

        monkeypatch.setattr("app.adapters.ollama.client._post", fake_post)
        embedding = OllamaEmbedding("m")

        assert embedding.dim == 64
        assert seen[0]["input"] == ["dimension probe"]

    def test_the_probe_runs_once_and_is_remembered(self, monkeypatch):
        calls: list = []

        def fake_post(host, path, payload, timeout):
            calls.append(payload)
            return {"embeddings": [[1.0] * 8]}

        monkeypatch.setattr("app.adapters.ollama.client._post", fake_post)
        embedding = OllamaEmbedding("m")

        assert (embedding.dim, embedding.dim) == (8, 8)
        assert len(calls) == 1

    def test_a_configured_dimension_is_not_probed(self, monkeypatch):
        def explode(*a, **k):
            raise AssertionError("should not have called Ollama")

        monkeypatch.setattr("app.adapters.ollama.client._post", explode)

        assert OllamaEmbedding("m", dim=1024).dim == 1024


class TestEmbeddingUnload:
    def test_unloading_asks_ollama_to_drop_the_model(self, monkeypatch):
        seen: dict = {}

        def fake_post(host, path, payload, timeout):
            seen.update({"path": path, "payload": payload, "timeout": timeout})
            return {}

        monkeypatch.setattr("app.adapters.ollama.client._post", fake_post)
        OllamaEmbedding("bge-m3:latest").unload()

        assert seen["path"] == "/api/embed"
        assert seen["payload"] == {"model": "bge-m3:latest", "input": "", "keep_alive": 0}
        assert seen["timeout"] == 30

    def test_a_failed_unload_is_not_fatal(self, monkeypatch):
        """Failing to free memory must not fail the request that asked for it."""

        def explode(*a, **k):
            raise OllamaError("unreachable")

        monkeypatch.setattr("app.adapters.ollama.client._post", explode)

        OllamaEmbedding("m").unload()


class TestContextWindow:
    def test_num_ctx_is_sent_only_when_configured(self, captured):
        seen, _ = captured
        OllamaChat("m", num_ctx=8192).complete("s", "u")
        assert seen["payload"]["options"]["num_ctx"] == 8192

        OllamaChat("m").complete("s", "u")
        assert "num_ctx" not in seen["payload"]["options"]


class TestModelIntrospection:
    def test_the_installed_models_are_listed(self, monkeypatch):
        seen = fake_urlopen(monkeypatch, {"models": [{"name": "llama3.1:8b"}]})

        assert list_models("http://h:11434/") == [{"name": "llama3.1:8b"}]
        assert seen[0][0].full_url == "http://h:11434/api/tags"

    def test_a_response_without_models_is_an_empty_list(self, monkeypatch):
        fake_urlopen(monkeypatch, {})

        assert list_models() == []

    def test_listing_against_a_dead_daemon_raises(self, monkeypatch):
        """The admin models panel needs to distinguish "none" from "unreachable"."""
        fake_urlopen(monkeypatch, raises=urllib.error.URLError("refused"))

        with pytest.raises(OllamaError, match="unreachable"):
            list_models()

    def test_the_resident_models_are_reported(self, monkeypatch):
        seen = fake_urlopen(monkeypatch, {"models": [{"name": "bge-m3:latest"}]})

        assert running_models("http://h:11434") == [{"name": "bge-m3:latest"}]
        assert seen[0][0].full_url == "http://h:11434/api/ps"

    def test_a_dead_daemon_means_nothing_is_resident_not_an_error(self, monkeypatch):
        """The live memory panel is informational; it may not break the page."""
        fake_urlopen(monkeypatch, raises=urllib.error.URLError("refused"))

        assert running_models() == []
