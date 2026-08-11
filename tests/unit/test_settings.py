"""Environment-derived settings: the mapping, the integer parsing, the problems.

``Settings.validate`` returns a list rather than raising, because ``/api/health``
must still answer and say what is wrong during setup (§2.7). Both halves are
tested here: that every problem is *reported*, and that a complete environment
reports none.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.settings import REPO_ROOT, Settings, get_settings

ARGON2_HASH = "$argon2id$v=19$m=65536,t=3,p=4$c29tZXNhbHQ$" + "a" * 43

#: Every environment variable ``get_settings`` reads, so a test can start clean.
ENVIRONMENT_KEYS = (
    "ADMIN_USERNAME",
    "ADMIN_PASSWORD_HASH",
    "SESSION_SECRET",
    "SESSION_HOURS",
    "DATABASE_URL",
    "TEST_DATABASE_URL",
    "OLLAMA_HOST",
    "EMBED_DIM",
    "RERANKER_MODEL",
    "RERANKER_DEVICE",
    "CORPUS_DIR",
    "CORPUS_OVERRIDES",
    "APP_ENV",
    "LOG_LEVEL",
)


@pytest.fixture
def clean_environment(monkeypatch):
    """Drop every settings variable, and keep the cache from leaking either way."""
    for key in ENVIRONMENT_KEYS:
        monkeypatch.delenv(key, raising=False)
    get_settings.cache_clear()
    yield monkeypatch
    get_settings.cache_clear()


def complete(**overrides) -> Settings:
    fields = {
        "admin_username": "operator",
        "admin_password_hash": ARGON2_HASH,
        "session_secret": "s" * 48,
        **overrides,
    }
    return Settings(**fields)


class TestValidate:
    def test_a_complete_configuration_has_no_problems(self):
        assert complete().validate() == []

    @pytest.mark.parametrize(
        ("overrides", "expected"),
        [
            ({"admin_username": None}, "ADMIN_USERNAME is not set"),
            ({"admin_password_hash": None}, "run: make hash-password"),
            ({"admin_password_hash": "plaintext"}, "not an argon2 hash"),
            ({"session_secret": None}, "run: make session-secret"),
            ({"session_secret": "short"}, "shorter than 32 characters"),
            ({"session_hours": 0}, "SESSION_HOURS must be positive"),
            ({"session_hours": -1}, "SESSION_HOURS must be positive"),
        ],
    )
    def test_each_defect_is_named_in_the_problems(self, overrides, expected):
        problems = complete(**overrides).validate()

        assert any(expected in problem for problem in problems), problems

    def test_the_plaintext_password_check_does_not_hide_the_missing_one(self):
        """A hash that is absent and one that is wrong are different remedies."""
        absent = complete(admin_password_hash=None).validate()
        wrong = complete(admin_password_hash="hunter2").validate()

        assert absent != wrong
        assert len(absent) == len(wrong) == 1

    def test_several_problems_are_all_reported_at_once(self):
        problems = Settings().validate()

        assert len(problems) == 3

    def test_validation_never_raises_so_health_can_still_answer(self):
        assert isinstance(Settings(session_hours=0).validate(), list)


class TestProduction:
    def test_only_the_exact_production_value_counts(self):
        assert Settings(app_env="production").is_production is True
        assert Settings(app_env="development").is_production is False
        assert Settings(app_env="test").is_production is False


class TestGetSettings:
    def test_the_environment_is_mapped_onto_the_fields(self, clean_environment):
        for key, value in {
            "ADMIN_USERNAME": "operator",
            "ADMIN_PASSWORD_HASH": ARGON2_HASH,
            "SESSION_SECRET": "s" * 48,
            "SESSION_HOURS": "12",
            "DATABASE_URL": "postgresql+psycopg://localhost:5432/other",
            "TEST_DATABASE_URL": "postgresql+psycopg://localhost:5432/other_test",
            "OLLAMA_HOST": "http://elsewhere:11434",
            "EMBED_DIM": "64",
            "RERANKER_MODEL": "BAAI/bge-reranker-base",
            "RERANKER_DEVICE": "cpu",
            "CORPUS_DIR": "/tmp/corpus",
            "CORPUS_OVERRIDES": "/tmp/overrides.yaml",
            "APP_ENV": "production",
            "LOG_LEVEL": "DEBUG",
        }.items():
            clean_environment.setenv(key, value)

        settings = get_settings()

        assert settings.admin_username == "operator"
        assert settings.session_hours == 12
        assert settings.database_url.endswith("/other")
        assert settings.test_database_url.endswith("/other_test")
        assert settings.ollama_host == "http://elsewhere:11434"
        assert settings.embed_dim == 64
        assert settings.reranker_model == "BAAI/bge-reranker-base"
        assert settings.reranker_device == "cpu"
        assert settings.corpus_dir == Path("/tmp/corpus")
        assert settings.corpus_overrides == Path("/tmp/overrides.yaml")
        assert settings.is_production is True
        assert settings.log_level == "DEBUG"

    def test_an_empty_environment_falls_back_to_the_declared_defaults(self, clean_environment):
        settings = get_settings()

        assert settings.session_hours == 8
        assert settings.embed_dim == 1024
        assert settings.ollama_host == "http://127.0.0.1:11434"
        assert settings.corpus_dir == REPO_ROOT / "tests" / "fixtures" / "corpus"
        assert settings.corpus_overrides == REPO_ROOT / "data" / "corpus_overrides.yaml"
        assert settings.app_env == "development"

    def test_a_blank_integer_is_treated_as_absent(self, clean_environment):
        clean_environment.setenv("EMBED_DIM", "   ")

        assert get_settings().embed_dim == 1024

    def test_a_non_numeric_integer_is_a_startup_error_naming_the_variable(self, clean_environment):
        """A dimension mismatch silently corrupts the HNSW index, so guess nothing."""
        clean_environment.setenv("EMBED_DIM", "1024-ish")

        with pytest.raises(RuntimeError, match="EMBED_DIM must be an integer"):
            get_settings()

    def test_the_problems_are_populated_on_the_built_settings(self, clean_environment):
        assert get_settings().problems == Settings().validate()

    def test_settings_are_cached_until_the_cache_is_cleared(self, clean_environment):
        first = get_settings()
        clean_environment.setenv("LOG_LEVEL", "DEBUG")

        assert get_settings() is first
        get_settings.cache_clear()
        assert get_settings().log_level == "DEBUG"
