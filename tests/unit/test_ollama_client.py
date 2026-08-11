"""The Ollama adapters' request shaping and error paths.

No test here contacts the daemon (§5.1) — the HTTP call is substituted. What is
tested is the *payload we send* and how we interpret what comes back, both of
which caused real failures on this machine.
"""

from __future__ import annotations

import pytest

from app.adapters.ollama.client import (
    OllamaChat,
    OllamaEmbedding,
    OllamaError,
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


class TestFailuresThatDegradeGracefullyStillSayWhy:
    """§2.6's memory panel reports what it can reach and no more.

    A daemon that is down and a daemon that is idle look identical there, so the
    reason is written to the log — nothing else records it.
    """

    def test_a_failed_unload_is_logged(self, monkeypatch, caplog):
        def refuse(*args, **kwargs):
            raise OllamaError("Ollama unreachable at http://127.0.0.1:11434")

        monkeypatch.setattr("app.adapters.ollama.client._post", refuse)
        with caplog.at_level("WARNING", logger="lgu_kb.ollama"):
            OllamaEmbedding("nomic-embed-text").unload()
        assert "could not unload nomic-embed-text" in caplog.text

    def test_an_unreachable_daemon_reports_no_models_and_is_logged(self, monkeypatch, caplog):
        import urllib.error

        def refuse(*args, **kwargs):
            raise urllib.error.URLError("connection refused")

        monkeypatch.setattr("urllib.request.urlopen", refuse)
        with caplog.at_level("WARNING", logger="lgu_kb.ollama"):
            assert running_models() == []
        assert "could not read resident models" in caplog.text
