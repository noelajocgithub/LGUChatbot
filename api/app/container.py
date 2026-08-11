"""The single composition root (§4.2).

Process-wide singletons — the cross-encoder, the ingest lock, the model role
assignment — live here. Request-scoped services are built per request from a
session, because a SQLAlchemy session must not outlive its request.

This is the only module allowed to know how everything fits together.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from app.adapters.ollama.client import OllamaEmbedding
from app.adapters.openrouter.client import OpenRouterChat
from app.adapters.parsers.registry import ParserRegistry
from app.adapters.parsers.vlm_json import OverrideStore
from app.adapters.postgres.catalog_retriever import PgCatalogRetriever
from app.adapters.postgres.keyword_retriever import (
    PgKeywordRetriever,
    PgReferenceRetriever,
)
from app.adapters.postgres.repositories import (
    ChunkRepo,
    ConfigRepo,
    QueryRunRepo,
    SectionRepo,
)
from app.adapters.postgres.vector_retriever import PgVectorRetriever
from app.adapters.rerank.cross_encoder import CrossEncoderReranker, NullReranker
from app.adapters.system.clock import SystemClock
from app.config import CHAT_MODEL, EMBED_MODEL, KEEP_ALIVE, LGU_NAME, ROUTER_MODEL
from app.services.catalog_service import CatalogService
from app.services.ingest_service import IngestLock, IngestService
from app.services.metadata_service import MetadataService
from app.services.query_service import QueryService, SectionLoader
from app.settings import Settings

logger = logging.getLogger("lgu_kb.container")


@dataclass
class ModelRoles:
    """The three model assignments, resolved from ``system_config``."""

    embed: str = EMBED_MODEL
    chat: str = CHAT_MODEL
    router: str = ROUTER_MODEL


@dataclass
class Container:
    settings: Settings
    lock: IngestLock = field(default_factory=IngestLock)
    clock: SystemClock = field(default_factory=SystemClock)
    _reranker: Any = None
    #: Opens a short-lived session for committing ingest progress. Set by the
    #: app at startup; left None in tests so nothing escapes the test
    #: transaction.
    progress_session_factory: Any = None
    #: Last resolved roles, so `/api/admin/models` and the probe can report them
    #: without a session. Refreshed on every request that touches config.
    roles: ModelRoles = field(default_factory=ModelRoles)

    def roles_for(self, session) -> ModelRoles:
        """Resolve model roles from ``system_config``, which is authoritative.

        The values in ``config.py`` are **seeds**, not settings: the migration
        writes them once, and after that the admin owns them (§7.10c). Reading
        the constants at runtime would silently ignore an admin's change, and —
        the way this was actually found — editing ``config.py`` would appear to
        change nothing because the stored row still held the old value.
        """
        config = self.config_for(session)
        roles = ModelRoles(
            embed=str(config.get("embed_model") or EMBED_MODEL),
            chat=str(config.get("chat_model") or CHAT_MODEL),
            router=str(config.get("router_model") or ROUTER_MODEL),
        )
        self.roles = roles
        return roles

    # -- resident singletons ------------------------------------------------ #

    @property
    def reranker(self):
        """Lazy-loaded and kept resident (§2.4).

        Falls back to ``NullReranker`` only if the real model cannot load, and
        that fallback is visible: its name reaches the trace and the inspector,
        so "why are results unranked?" has an answer on screen.
        """
        if self._reranker is None:
            try:
                encoder = CrossEncoderReranker(
                    self.settings.reranker_model, device=self.settings.reranker_device
                )
                encoder.load()
                self._reranker = encoder
            except Exception as exc:
                logger.error("cross-encoder failed to load: %s", exc)
                self._reranker = NullReranker(f"{type(exc).__name__}: {exc}")
        return self._reranker

    def unload_reranker(self) -> None:
        """Explicit admin action (§2.4)."""
        if self._reranker is not None and hasattr(self._reranker, "unload"):
            self._reranker.unload()
        self._reranker = None

    @property
    def reranker_loaded(self) -> bool:
        return self._reranker is not None and getattr(self._reranker, "loaded", False)

    # -- adapters ------------------------------------------------------------ #

    def embedding(self, *, for_ingest: bool = False, model: str | None = None) -> OllamaEmbedding:
        """§2.6 keep-alive policy: 0 interactively, 10m for the length of a job."""
        return OllamaEmbedding(
            model or self.roles.embed,
            host=self.settings.ollama_host,
            dim=self.settings.embed_dim,
            keep_alive=KEEP_ALIVE["embed_ingest" if for_ingest else "embed_interactive"],
        )

    def chat(self, model: str | None = None) -> OpenRouterChat:
        """Hosted (DECISIONS 2026-08-06-02). No keep-alive — nothing is resident."""
        return OpenRouterChat(
            model or self.roles.chat,
            api_key=self.settings.openrouter_api_key or "",
            host=self.settings.openrouter_host,
        )

    def router_chat(self, model: str | None = None) -> OpenRouterChat:
        return OpenRouterChat(
            model or self.roles.router,
            api_key=self.settings.openrouter_api_key or "",
            host=self.settings.openrouter_host,
        )

    # -- provider introspection ---------------------------------------------- #
    #
    # Routed through the container rather than called from the route, so tests
    # can substitute it. A route that reaches into an adapter directly cannot be
    # tested without the daemon running, which §5.1 forbids outright — and that
    # now covers OpenRouter too: no test may make a billed call.

    def available_models(self) -> tuple[list[dict[str, Any]], bool]:
        """``(models, reachable)`` across **both** providers.

        The two roles now live in different places, so one list would let an
        admin assign a hosted model to the embed role or bge-m3 to chat. Each
        entry carries its ``provider`` and the panel filters on it.

        Never raises — §10 wants a banner, not a 500 — and one provider being
        down must not hide the other's models.
        """
        from app.adapters.ollama.client import OllamaError
        from app.adapters.ollama.client import list_models as ollama_models
        from app.adapters.openrouter.client import (
            OpenRouterError,
        )
        from app.adapters.openrouter.client import (
            list_models as openrouter_models,
        )

        models: list[dict[str, Any]] = []
        reachable = True

        try:
            for entry in openrouter_models(
                self.settings.openrouter_host, self.settings.openrouter_api_key
            ):
                models.append({**entry, "provider": "openrouter"})
        except OpenRouterError:
            reachable = False

        try:
            for entry in ollama_models(self.settings.ollama_host):
                models.append({**entry, "provider": "ollama"})
        except OllamaError:
            reachable = False

        return models, reachable

    def running_models(self) -> list[dict[str, Any]]:
        """``ollama ps`` for the live memory panel (§2.6).

        Still meaningful, and still only about Ollama: the embedding model is
        the one thing left that occupies local memory. A hosted model is
        resident nowhere and correctly never appears here.
        """
        from app.adapters.ollama.client import running_models

        return running_models(self.settings.ollama_host)

    # -- request-scoped services --------------------------------------------- #

    def config_for(self, session) -> dict[str, Any]:
        """The live §12 values. Read per request so admin edits take effect now."""
        try:
            return ConfigRepo(session).all()
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("could not read system_config: %s", exc)
            return {}

    def query_service(self, session) -> QueryService:
        config = self.config_for(session)
        roles = self.roles_for(session)
        return QueryService(
            embedding=self.embedding(model=roles.embed),
            chat=self.chat(roles.chat),
            router_chat=self.router_chat(roles.router),
            reranker=self.reranker,
            # Phase 2: three lists into weighted RRF. `reference` returns
            # nothing unless the question names an ordinance number, so it costs
            # one cheap indexed lookup and contributes only when it should.
            retrievers=[
                PgVectorRetriever(session, ef_search=int(config.get("hnsw_ef_search", 100))),
                PgKeywordRetriever(session),
                PgReferenceRetriever(session),
            ],
            # §9.4: held separately, so it structurally cannot reach fusion.
            catalog_retriever=PgCatalogRetriever(session),
            section_loader=SectionLoader(SectionRepo(session), ChunkRepo(session)),
            lgu_name=str(config.get("lgu_name", LGU_NAME)),
            config=config,
            query_run_repo=QueryRunRepo(session),
            ingest_lock=self.lock,
        )

    def catalog_service(self, session) -> CatalogService:
        """Import service. The router model resolves columns the rules cannot."""
        roles = self.roles_for(session)
        return CatalogService(session, chat=self.router_chat(roles.router))

    def ingest_service(self, session) -> IngestService:
        from app.core.chunking import ChunkingConfig

        config = self.config_for(session)
        roles = self.roles_for(session)
        return IngestService(
            session,
            embedding=self.embedding(for_ingest=True, model=roles.embed),
            metadata_service=MetadataService(
                self.router_chat(roles.router),
                lgu_name=str(config.get("lgu_name", LGU_NAME)),
                policy=config.get("effectivity_policy", "immediate"),
            ),
            registry=ParserRegistry(OverrideStore.from_file(self.settings.corpus_overrides)),
            lock=self.lock,
            policy=config.get("effectivity_policy", "immediate"),
            batch_size=int(config.get("embed_batch_size", 16)),
            chunking=ChunkingConfig(
                target_tokens=int(config.get("chunk_target_tokens", 450)),
                max_tokens=int(config.get("chunk_max_tokens", 700)),
                overlap_tokens=int(config.get("chunk_overlap_tokens", 60)),
            ),
            # Job progress commits on its own session so the admin can watch an
            # ingest while its transaction is still open. `None` in tests, which
            # keeps every write inside the one rolled-back transaction.
            progress_factory=self.progress_session_factory,
        )
