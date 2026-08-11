"""The composition root's wiring decisions, without a database or a daemon.

Only what the container itself decides is asserted here: the §2.6 keep-alive
policy, that model roles come from ``system_config`` rather than the seed
constants, that the reranker is resident and its failure visible, and that
Ollama introspection degrades into a banner instead of a 500. Building the
request-scoped services needs a real session, so that stays in the L2/L3 tiers.
"""

from __future__ import annotations

import pytest

from app.adapters.ollama.client import OllamaError
from app.adapters.rerank.cross_encoder import CrossEncoderReranker, NullReranker
from app.config import CHAT_MODEL, EMBED_MODEL, KEEP_ALIVE, ROUTER_MODEL
from app.container import Container, ModelRoles
from app.settings import Settings


@pytest.fixture
def container() -> Container:
    return Container(
        settings=Settings(
            ollama_host="http://elsewhere:11434",
            embed_dim=64,
            reranker_model="BAAI/bge-reranker-base",
            reranker_device="cpu",
        )
    )


class StubReranker:
    """Records that the container asked it to free the model."""

    def __init__(self) -> None:
        self.loaded = True
        self.unloaded = False

    def unload(self) -> None:
        self.unloaded = True
        self.loaded = False


class TestModelRoles:
    def test_the_seeds_are_the_starting_roles(self):
        assert ModelRoles() == ModelRoles(embed=EMBED_MODEL, chat=CHAT_MODEL, router=ROUTER_MODEL)

    def test_the_stored_config_wins_over_the_constants(self, container, monkeypatch):
        """§7.10c: after the seeding migration the admin owns these values."""
        monkeypatch.setattr(
            Container,
            "config_for",
            lambda self, session: {
                "embed_model": "nomic-embed-text",
                "chat_model": "llama3.1:70b",
                "router_model": "qwen3.5:0.8b",
            },
        )

        roles = container.roles_for(session=None)

        assert roles == ModelRoles(
            embed="nomic-embed-text", chat="llama3.1:70b", router="qwen3.5:0.8b"
        )

    def test_a_blank_stored_value_falls_back_to_its_seed(self, container, monkeypatch):
        monkeypatch.setattr(Container, "config_for", lambda self, session: {"chat_model": ""})

        assert container.roles_for(session=None).chat == CHAT_MODEL

    def test_the_resolved_roles_are_remembered_for_panels_without_a_session(
        self, container, monkeypatch
    ):
        monkeypatch.setattr(
            Container, "config_for", lambda self, session: {"router_model": "llama3.2:1b"}
        )
        container.roles_for(session=None)

        assert container.roles.router == "llama3.2:1b"


class TestAdapters:
    def test_embedding_unloads_immediately_during_interactive_use(self, container):
        """§2.6: the embed model is held only for the length of a job."""
        assert container.embedding().keep_alive == KEEP_ALIVE["embed_interactive"]
        assert container.embedding(for_ingest=True).keep_alive == KEEP_ALIVE["embed_ingest"]

    def test_the_embedding_carries_the_host_and_the_configured_dimension(self, container):
        embedding = container.embedding()

        assert embedding.host == "http://elsewhere:11434"
        assert embedding.dim == 64

    def test_an_explicit_model_overrides_the_resolved_role(self, container):
        assert container.embedding(model="bge-m3:latest").model == "bge-m3:latest"
        assert container.chat("llama3.1:70b").model == "llama3.1:70b"
        assert container.router_chat("qwen3.5:0.8b").model == "qwen3.5:0.8b"

    def test_the_chat_roles_default_to_the_last_resolved_roles(self, container):
        container.roles = ModelRoles(chat="chat-model", router="router-model")

        assert container.chat().model == "chat-model"
        assert container.router_chat().model == "router-model"

    def test_chat_and_router_keep_alive_differ_by_role(self, container):
        assert container.chat().keep_alive == KEEP_ALIVE["chat"]
        assert container.router_chat().keep_alive == KEEP_ALIVE["router"]


class TestReranker:
    def test_the_reranker_is_built_from_the_settings_and_kept_resident(
        self, container, monkeypatch
    ):
        monkeypatch.setattr(CrossEncoderReranker, "load", lambda self: object())

        reranker = container.reranker

        assert isinstance(reranker, CrossEncoderReranker)
        assert reranker.model_name == "BAAI/bge-reranker-base"
        assert reranker.device == "cpu"
        assert container.reranker is reranker

    def test_a_load_failure_falls_back_visibly_rather_than_raising(self, container, monkeypatch):
        """The reason reaches the trace, so unranked results have an explanation."""

        def explode(self):
            raise RuntimeError("MPS backend out of memory")

        monkeypatch.setattr(CrossEncoderReranker, "load", explode)

        reranker = container.reranker

        assert isinstance(reranker, NullReranker)
        assert reranker.reason == "RuntimeError: MPS backend out of memory"

    def test_loaded_is_false_until_something_asks_for_the_reranker(self, container):
        assert container.reranker_loaded is False

    def test_loaded_reflects_the_underlying_model(self, container):
        container._reranker = StubReranker()

        assert container.reranker_loaded is True

    def test_unloading_frees_the_model_and_forgets_it(self, container):
        stub = StubReranker()
        container._reranker = stub

        container.unload_reranker()

        assert stub.unloaded is True
        assert container._reranker is None
        assert container.reranker_loaded is False

    def test_unloading_when_nothing_is_loaded_is_harmless(self, container):
        container.unload_reranker()

        assert container.reranker_loaded is False


class TestOllamaIntrospection:
    def test_the_installed_models_are_reported_as_reachable(self, container, monkeypatch):
        monkeypatch.setattr(
            "app.adapters.ollama.client.list_models",
            lambda host, *a, **k: [{"name": "llama3.1:8b", "host": host}],
        )

        models, reachable = container.available_models()

        assert reachable is True
        assert models == [{"name": "llama3.1:8b", "host": "http://elsewhere:11434"}]

    def test_a_dead_daemon_is_a_banner_not_a_500(self, container, monkeypatch):
        def explode(host, *a, **k):
            raise OllamaError("unreachable")

        monkeypatch.setattr("app.adapters.ollama.client.list_models", explode)

        assert container.available_models() == ([], False)

    def test_the_resident_models_come_from_the_configured_host(self, container, monkeypatch):
        monkeypatch.setattr(
            "app.adapters.ollama.client.running_models",
            lambda host, *a, **k: [{"name": "bge-m3:latest", "host": host}],
        )

        assert container.running_models() == [
            {"name": "bge-m3:latest", "host": "http://elsewhere:11434"}
        ]


class TestRequestScopedServices:
    def test_the_catalog_service_gets_the_session_and_the_router_model(
        self, container, monkeypatch
    ):
        """The router model resolves the columns the mapping rules cannot (§9.2)."""
        monkeypatch.setattr(
            Container, "config_for", lambda self, session: {"router_model": "llama3.2:1b"}
        )
        session = object()

        service = container.catalog_service(session)

        assert service.session is session
        assert service.chat.model == "llama3.2:1b"
        assert service.chat.keep_alive == KEEP_ALIVE["router"]


class TestConfigFor:
    def test_an_unreadable_config_table_yields_no_values_rather_than_an_error(self, container):
        """A container built before migrations must not break ``/api/health``."""
        assert container.config_for(session=object()) == {}
