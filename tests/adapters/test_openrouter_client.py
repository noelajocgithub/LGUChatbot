"""L2: the OpenRouter chat adapter (DECISIONS 2026-08-06-02).

**No test here makes a real request.** §5.1 forbade tests calling Ollama or
HuggingFace; hosted models extend that with a second reason — a test that
reaches the network spends the operator's money, and a suite run in a loop
spends it repeatedly. Every test below stubs `_post`, so the payload the adapter
*builds* is what is asserted on, which is the part that can actually be wrong.
"""

from __future__ import annotations

import json
import urllib.error

import pytest

from app.adapters.openrouter.client import (
    OpenRouterChat,
    OpenRouterError,
    list_models,
)

SCHEMA = {
    "type": "object",
    "properties": {"claims": {"type": "array", "items": {"type": "string"}}},
    "required": ["claims"],
}


def reply(content: str = "hello", **overrides):
    return {"choices": [{"message": {"content": content}, "finish_reason": "stop"}], **overrides}


@pytest.fixture
def capture(monkeypatch):
    """Intercept the transport and record what the adapter tried to send."""
    sent: list[dict] = []

    def fake_post(host, path, payload, api_key, timeout, deadline=None):
        sent.append({"host": host, "path": path, "payload": payload, "api_key": api_key})
        return sent[-1].pop("_response", None) or reply()

    monkeypatch.setattr("app.adapters.openrouter.client._post", fake_post)
    return sent


def chat(**kwargs) -> OpenRouterChat:
    return OpenRouterChat("deepseek/deepseek-v4-flash-0731", api_key="test-key", **kwargs)


class TestTheRequestItBuilds:
    def test_the_model_and_messages_are_sent(self, capture):
        chat().complete("you are a router", "how much is a permit")
        payload = capture[0]["payload"]
        assert payload["model"] == "deepseek/deepseek-v4-flash-0731"
        assert payload["messages"] == [
            {"role": "system", "content": "you are a router"},
            {"role": "user", "content": "how much is a permit"},
        ]

    def test_it_posts_to_the_chat_completions_endpoint(self, capture):
        chat().complete("s", "u")
        assert capture[0]["path"] == "/chat/completions"

    def test_reasoning_is_disabled_not_merely_hidden(self, capture):
        """``exclude`` is the trap. It suppresses reasoning from the *response*
        while the model still generates it — so the tokens are still produced,
        still billed and still waited on.

        Measured on the router prompt: ``exclude`` left 146 reasoning tokens and
        269 completion tokens; ``enabled: False`` gave 0 and 124. This assertion
        is what stops the two being swapped back by someone reading them as
        synonyms.
        """
        chat().complete("s", "u")
        assert capture[0]["payload"]["reasoning"] == {"enabled": False}

    def test_a_real_schema_constrains_generation(self, capture):
        """Not ``{"type": "json_object"}`` — that yields JSON in a schema the
        model invented, which parses fine and produces zero claims."""
        chat().complete("s", "u", json_schema=SCHEMA)
        fmt = capture[0]["payload"]["response_format"]
        assert fmt["type"] == "json_schema"
        assert fmt["json_schema"]["strict"] is True
        assert fmt["json_schema"]["schema"] == SCHEMA

    def test_a_non_schema_falls_back_to_plain_json_mode(self, capture):
        chat().complete("s", "u", json_schema={"not": "a schema"})
        assert capture[0]["payload"]["response_format"] == {"type": "json_object"}

    def test_no_response_format_when_none_is_asked_for(self, capture):
        chat().complete("s", "u")
        assert "response_format" not in capture[0]["payload"]

    def test_temperature_is_passed_through(self, capture):
        chat().complete("s", "u", temperature=0.2)
        assert capture[0]["payload"]["temperature"] == 0.2

    def test_max_tokens_is_omitted_unless_configured(self, capture):
        chat().complete("s", "u")
        assert "max_tokens" not in capture[0]["payload"]
        chat(max_tokens=512).complete("s", "u")
        assert capture[1]["payload"]["max_tokens"] == 512


class TestTheResponseItReads:
    def test_the_message_content_is_returned(self, capture, monkeypatch):
        monkeypatch.setattr(
            "app.adapters.openrouter.client._post",
            lambda *a, **k: reply('{"claims": []}'),
        )
        assert chat().complete("s", "u") == '{"claims": []}'

    def test_latency_is_recorded_for_the_trace(self, capture):
        client = chat()
        client.complete("s", "u")
        assert client.last_latency_ms >= 0

    def test_an_upstream_error_returned_as_http_200_is_raised(self, monkeypatch):
        """OpenRouter reports provider failures in the body, not the status.

        A bare ``choices`` lookup would surface a real outage as "malformed
        response", sending the operator after the wrong problem.
        """
        monkeypatch.setattr(
            "app.adapters.openrouter.client._post",
            lambda *a, **k: {"error": {"message": "upstream provider is down"}},
        )
        with pytest.raises(OpenRouterError, match="upstream provider is down"):
            chat().complete("s", "u")

    def test_reasoning_with_no_answer_names_the_remedy(self, monkeypatch):
        monkeypatch.setattr(
            "app.adapters.openrouter.client._post",
            lambda *a, **k: {
                "choices": [
                    {
                        "message": {"content": "", "reasoning": "let me think"},
                        "finish_reason": "length",
                    }
                ]
            },
        )
        with pytest.raises(OpenRouterError, match="only reasoning"):
            chat().complete("s", "u")

    def test_an_empty_choices_list_is_reported(self, monkeypatch):
        monkeypatch.setattr("app.adapters.openrouter.client._post", lambda *a, **k: {"choices": []})
        with pytest.raises(OpenRouterError, match="no choices"):
            chat().complete("s", "u")


class TestTheErrorsAnOperatorWillActuallyHit:
    """A bare "HTTP 401" does not tell anyone which of these it was."""

    def _raise(self, monkeypatch, code: str | int, body: str = "{}"):
        def fake_urlopen(*args, **kwargs):
            raise urllib.error.HTTPError(
                "https://openrouter.ai",
                int(code),
                "err",
                {},
                __import__("io").BytesIO(body.encode()),
            )

        monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    def test_a_bad_key_says_so(self, monkeypatch):
        self._raise(monkeypatch, 401)
        with pytest.raises(OpenRouterError, match="OPENROUTER_API_KEY"):
            chat().complete("s", "u")

    def test_no_credit_says_so(self, monkeypatch):
        self._raise(monkeypatch, 402)
        with pytest.raises(OpenRouterError, match="insufficient credit"):
            chat().complete("s", "u")

    def test_a_rate_limit_says_so(self, monkeypatch):
        self._raise(monkeypatch, 429)
        with pytest.raises(OpenRouterError, match="rate-limited"):
            chat().complete("s", "u")

    def test_no_internet_says_that_this_one_needs_it(self, monkeypatch):
        """The whole rest of the app runs offline; this adapter is the exception."""

        def fake_urlopen(*args, **kwargs):
            raise urllib.error.URLError("nodename nor servname provided")

        monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
        with pytest.raises(OpenRouterError, match="needs working internet"):
            chat().complete("s", "u")

    def test_constructing_without_a_key_fails_immediately(self):
        """Not at the first query — an empty key is a setup error, and finding
        out at query time means finding out in front of a user."""
        with pytest.raises(OpenRouterError, match="No OpenRouter API key"):
            OpenRouterChat("deepseek/deepseek-v4-flash-0731", api_key="")


class TestListingModels:
    def _serve(self, monkeypatch, payload: dict):
        class FakeResponse:
            def read(self):
                return json.dumps(payload).encode()

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: FakeResponse())

    def test_models_are_shaped_like_the_ollama_panel_expects(self, monkeypatch):
        self._serve(
            monkeypatch,
            {"data": [{"id": "deepseek/deepseek-v4-flash-0731", "context_length": 1048576}]},
        )
        models = list_models(api_key="test-key")
        assert models[0]["name"] == "deepseek/deepseek-v4-flash-0731"
        assert models[0]["context_length"] == 1048576

    def test_a_hosted_model_reports_no_local_size(self, monkeypatch):
        """0 rather than an invented number — nothing is resident locally."""
        self._serve(monkeypatch, {"data": [{"id": "deepseek/deepseek-v4-flash-0731"}]})
        assert list_models(api_key="test-key")[0]["size"] == 0

    def test_entries_without_an_id_are_skipped(self, monkeypatch):
        self._serve(monkeypatch, {"data": [{"context_length": 4096}, {"id": "a/b"}]})
        assert [m["name"] for m in list_models(api_key="test-key")] == ["a/b"]

    def test_an_unreachable_catalogue_raises_rather_than_returning_empty(self, monkeypatch):
        """An empty list and a network failure look identical to the panel, and
        one of them means "you have no models", which is the wrong conclusion."""

        def fake_urlopen(*args, **kwargs):
            raise urllib.error.URLError("offline")

        monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
        with pytest.raises(OpenRouterError, match="could not list"):
            list_models(api_key="test-key")


class TestItCannotHangForever:
    """A socket timeout is not a request timeout.

    ``urlopen``'s timeout applies per socket operation. A server that trickles
    keepalive bytes while waiting on a slow upstream resets that clock on every
    read, so the call can hang indefinitely without ever breaching it.

    This is not hypothetical: a 6 KB document sat in metadata extraction for
    over ten minutes with the connection ESTABLISHED, holding the ingest lock —
    and therefore blocking chat — and an open database transaction the whole
    time.
    """

    def test_a_request_that_never_returns_is_abandoned(self, monkeypatch):
        import time

        def hang(*args, **kwargs):
            time.sleep(30)  # longer than the deadline below
            raise AssertionError("should have been abandoned")

        monkeypatch.setattr("urllib.request.urlopen", hang)
        client = OpenRouterChat("m", api_key="k", deadline=1)
        started = time.monotonic()
        with pytest.raises(OpenRouterError, match="did not respond within"):
            client.complete("s", "u")
        # Fails fast rather than waiting out the socket timeout.
        assert time.monotonic() - started < 10

    def test_the_error_names_the_cause_precisely(self, monkeypatch):
        import time

        monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: time.sleep(30))
        with pytest.raises(OpenRouterError, match="socket timeout alone does not catch"):
            OpenRouterChat("m", api_key="k", deadline=1).complete("s", "u")

    def test_a_normal_response_is_unaffected(self, capture):
        """The deadline must not add latency to the 99.9% that answer promptly."""
        assert chat().complete("s", "u") == "hello"
