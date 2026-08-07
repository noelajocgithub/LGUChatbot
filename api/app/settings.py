"""Environment-derived settings. Infrastructure and secrets only.

Everything tunable lives in ``system_config`` (§12) so the admin can change it
without a restart; this module holds only what must be known *before* the
database is reachable.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[2]

load_dotenv(REPO_ROOT / ".env")


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be an integer, got {raw!r}") from exc


@dataclass(frozen=True)
class Settings:
    admin_username: str | None = None
    admin_password_hash: str | None = None
    session_secret: str | None = None
    session_hours: int = 8

    database_url: str = "postgresql+psycopg://localhost:5432/lgu_kb"
    test_database_url: str = "postgresql+psycopg://localhost:5432/lgu_kb_test"

    #: Ollama still serves **embeddings only** (DECISIONS 2026-08-06-02).
    #: OpenRouter has no embedding models, so bge-m3 stays local and the
    #: 1024-dim vectors already indexed remain valid.
    ollama_host: str = "http://127.0.0.1:11434"
    embed_dim: int = 1024

    #: Chat and router. Requires working internet, unlike everything else.
    openrouter_api_key: str | None = None
    openrouter_host: str = "https://openrouter.ai/api/v1"

    #: Load the cross-encoder at startup instead of inside the first query.
    #: Off in tests: §5.1 forbids a test loading a HuggingFace model, and a
    #: lifespan that does it turns a 12-second suite into an 8-minute one.
    preload_reranker: bool = True

    reranker_model: str = "BAAI/bge-reranker-v2-m3"
    reranker_device: str = "mps"

    corpus_dir: Path = REPO_ROOT / "tests" / "fixtures" / "corpus"
    corpus_overrides: Path = REPO_ROOT / "data" / "corpus_overrides.yaml"

    app_env: str = "development"
    log_level: str = "INFO"

    #: Populated by :meth:`validate`; empty means the app may serve.
    problems: list[str] = field(default_factory=list)

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    def auth_problems(self) -> list[str]:
        """Reasons this configuration cannot serve **admin** routes."""
        problems: list[str] = []
        if not self.admin_username:
            problems.append("ADMIN_USERNAME is not set")
        if not self.admin_password_hash:
            problems.append("ADMIN_PASSWORD_HASH is not set — run: make hash-password")
        elif not self.admin_password_hash.startswith("$argon2"):
            problems.append("ADMIN_PASSWORD_HASH is not an argon2 hash")
        if not self.session_secret:
            problems.append("SESSION_SECRET is not set — run: make session-secret")
        elif len(self.session_secret) < 32:
            problems.append("SESSION_SECRET is shorter than 32 characters")
        if self.session_hours <= 0:
            problems.append("SESSION_HOURS must be positive")
        return problems

    def llm_problems(self) -> list[str]:
        """Reasons **generation** cannot run. Separate from auth on purpose.

        A missing API key and a missing session secret are different failures
        with different remedies, and folding them together would report the
        admin login as broken because chat is unconfigured.
        """
        if not self.openrouter_api_key:
            return [
                "OPENROUTER_API_KEY is not set — chat and routing cannot run "
                "(ingest, keyword and reference search still work)"
            ]
        return []

    def validate(self) -> list[str]:
        """Everything wrong with this configuration.

        Deliberately returns a list rather than raising: ``/api/health`` should
        still answer and say what is wrong, which is far more useful during
        setup than a process that will not start.
        """
        return [*self.auth_problems(), *self.llm_problems()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Build settings from the environment. Cached; call ``.cache_clear()`` in tests."""
    corpus = os.environ.get("CORPUS_DIR")
    overrides = os.environ.get("CORPUS_OVERRIDES")
    settings = Settings(
        admin_username=os.environ.get("ADMIN_USERNAME"),
        admin_password_hash=os.environ.get("ADMIN_PASSWORD_HASH"),
        session_secret=os.environ.get("SESSION_SECRET"),
        session_hours=_int("SESSION_HOURS", 8),
        database_url=os.environ.get("DATABASE_URL", "postgresql+psycopg://localhost:5432/lgu_kb"),
        test_database_url=os.environ.get(
            "TEST_DATABASE_URL", "postgresql+psycopg://localhost:5432/lgu_kb_test"
        ),
        ollama_host=os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434"),
        openrouter_api_key=os.environ.get("OPENROUTER_API_KEY"),
        openrouter_host=os.environ.get("OPENROUTER_HOST", "https://openrouter.ai/api/v1"),
        embed_dim=_int("EMBED_DIM", 1024),
        preload_reranker=os.environ.get("RERANKER_PRELOAD", "1") not in {"0", "false", "no"},
        reranker_model=os.environ.get("RERANKER_MODEL", "BAAI/bge-reranker-v2-m3"),
        reranker_device=os.environ.get("RERANKER_DEVICE", "mps"),
        corpus_dir=Path(corpus) if corpus else REPO_ROOT / "tests" / "fixtures" / "corpus",
        corpus_overrides=(
            Path(overrides) if overrides else REPO_ROOT / "data" / "corpus_overrides.yaml"
        ),
        app_env=os.environ.get("APP_ENV", "development"),
        log_level=os.environ.get("LOG_LEVEL", "INFO"),
    )
    object.__setattr__(settings, "problems", settings.validate())
    return settings
