"""Migration integrity, the §12 config completeness check, and /api/health."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from sqlalchemy import inspect, text

from app.config import SYSTEM_CONFIG_DEFAULTS

REPO_ROOT = Path(__file__).resolve().parents[2]

EXPECTED_TABLES = {
    "catalog_datasets",
    "catalog_fields",
    "catalog_rows",
    "documents",
    "document_supersedes",
    "sections",
    "chunks",
    "ingest_jobs",
    "query_runs",
    "system_config",
    "alembic_version",
}


class TestSchema:
    def test_every_expected_table_exists(self, engine):
        assert EXPECTED_TABLES <= set(inspect(engine).get_table_names())

    def test_the_phase_3_catalog_tables_exist(self, engine):
        """§3 said "do not create them early" — Phase 3 has arrived (migration 0003)."""
        tables = set(inspect(engine).get_table_names())
        assert {"catalog_datasets", "catalog_fields", "catalog_rows"} <= tables

    def test_catalog_rows_carry_a_generated_fts_column(self, db_session):
        generated = db_session.execute(
            text(
                "SELECT attgenerated FROM pg_attribute "
                "WHERE attrelid = 'catalog_rows'::regclass AND attname = 'fts_simple'"
            )
        ).scalar_one()
        assert generated == "s", "fts_simple must be a stored generated column"

    def test_catalog_field_keys_are_unique_per_dataset(self, db_session):
        """Two columns collapsing into one would silently discard a column."""
        names = (
            db_session.execute(
                text(
                    "SELECT conname FROM pg_constraint "
                    "WHERE conrelid = 'catalog_fields'::regclass AND contype = 'u'"
                )
            )
            .scalars()
            .all()
        )
        assert "uq_catalog_fields_key" in names

    def test_the_vector_column_uses_the_configured_dimension(self, db_session):
        """The §5.3 mechanism: the test database really is built at dim 64."""
        actual = db_session.execute(
            text(
                "SELECT format_type(atttypid, atttypmod) FROM pg_attribute "
                "WHERE attrelid = 'chunks'::regclass AND attname = 'embedding'"
            )
        ).scalar_one()
        assert actual == "vector(64)"

    def test_the_hnsw_index_exists_with_cosine_ops(self, db_session):
        definition = db_session.execute(
            text("SELECT indexdef FROM pg_indexes WHERE indexname = 'chunks_embedding_hnsw'")
        ).scalar_one()
        assert "hnsw" in definition
        assert "vector_cosine_ops" in definition
        assert "m='16'" in definition or "m=16" in definition
        assert "ef_construction='64'" in definition or "ef_construction=64" in definition

    @pytest.mark.parametrize("extension", ["vector", "pg_trgm", "unaccent"])
    def test_required_extensions_are_installed(self, db_session, extension):
        assert db_session.execute(
            text("SELECT 1 FROM pg_extension WHERE extname = :name"), {"name": extension}
        ).scalar_one_or_none()

    def test_content_hash_is_unique(self, db_session):
        """§3: blocks re-upload of identical bytes."""
        constraints = (
            db_session.execute(
                text(
                    "SELECT conname FROM pg_constraint "
                    "WHERE conrelid = 'documents'::regclass AND contype = 'u'"
                )
            )
            .scalars()
            .all()
        )
        assert constraints, "documents.content_hash must carry a unique constraint"

    def test_status_check_constraint_rejects_an_unknown_status(self, db_session):
        from sqlalchemy.exc import IntegrityError

        with pytest.raises(IntegrityError):
            db_session.execute(
                text(
                    "INSERT INTO documents (title, source_filename, content_hash, "
                    "mime_type, doc_type, status, raw_text) VALUES "
                    "('t','f','h-status','text/plain','ordinance','bogus','x')"
                )
            )
            db_session.flush()


class TestMigrationsFromEmpty:
    """§5.3: the rollback fixture would otherwise hide migration breakage."""

    def test_migrations_run_cleanly_from_empty_to_head(self, migrated_database):
        db = "lgu_kb_migrationcheck"
        subprocess.run(["dropdb", "--if-exists", db], check=True)
        subprocess.run(
            [str(REPO_ROOT / "scripts" / "test_db.sh"), db], check=True, capture_output=True
        )
        env = {
            **os.environ,
            "EMBED_DIM": "64",
            "DATABASE_URL": f"postgresql+psycopg://localhost:5432/{db}",
        }
        try:
            result = subprocess.run(
                [str(REPO_ROOT / ".venv" / "bin" / "python"), "-m", "alembic", "upgrade", "head"],
                cwd=REPO_ROOT / "api",
                capture_output=True,
                text=True,
                env=env,
            )
            assert result.returncode == 0, result.stderr
            downgrade = subprocess.run(
                [str(REPO_ROOT / ".venv" / "bin" / "python"), "-m", "alembic", "downgrade", "base"],
                cwd=REPO_ROOT / "api",
                capture_output=True,
                text=True,
                env=env,
            )
            assert downgrade.returncode == 0, downgrade.stderr
        finally:
            subprocess.run(["dropdb", "--if-exists", db], check=False)


class TestConfigCompleteness:
    """§5.7: every §12 key exists after migration, with the documented default."""

    def test_every_documented_key_is_seeded(self, db_session):
        stored = {row[0] for row in db_session.execute(text("SELECT key FROM system_config")).all()}
        missing = set(SYSTEM_CONFIG_DEFAULTS) - stored
        assert not missing, f"unseeded config keys: {sorted(missing)}"

    def test_no_unexpected_keys_were_seeded(self, db_session):
        stored = {row[0] for row in db_session.execute(text("SELECT key FROM system_config")).all()}
        assert not (stored - set(SYSTEM_CONFIG_DEFAULTS))

    def test_values_keep_their_json_types(self, db_session):
        """Guards the double-encoding bug: numbers must not come back as strings."""
        rows = dict(
            db_session.execute(text("SELECT key, jsonb_typeof(value) FROM system_config")).all()
        )
        assert rows["rrf_k"] == "number"
        assert rows["answer_temperature"] == "number"
        assert rows["chat_model"] == "string"
        assert rows["rrf_weights"] == "object"

    def test_the_operator_decisions_are_the_seeded_values(self, db_session):
        rows = dict(db_session.execute(text("SELECT key, value FROM system_config")).all())
        assert rows["lgu_name"] == "City of Butuan"
        # Chat and router moved to OpenRouter (DECISIONS 2026-08-06-02);
        # embeddings stayed on Ollama because OpenRouter serves none.
        assert rows["chat_model"] == "deepseek/deepseek-v4-flash-0731"
        assert rows["router_model"] == "deepseek/deepseek-v4-flash-0731"
        assert rows["embed_model"] == "bge-m3:latest"
        assert rows["effectivity_policy"] == "immediate"
        # Tuned down from the §12 default of 8 (DECISIONS 2026-08-05-13).
        assert rows["rerank_top_k"] == 5


class TestHealth:
    def test_health_is_public_and_green(self, client):
        response = client.get("/api/health")
        assert response.status_code == 200
        body = response.json()
        assert body["ok"] is True, body
        assert body["lgu_name"] == "City of Butuan"

    def test_health_reports_each_component(self, client):
        names = {c["name"] for c in client.get("/api/health").json()["components"]}
        assert names == {"database", "embed_dim", "admin_auth", "openrouter"}

    def test_health_confirms_the_dimension_matches(self, client):
        components = {c["name"]: c for c in client.get("/api/health").json()["components"]}
        assert components["embed_dim"]["ok"] is True

    def test_health_body_contains_no_admin_route_hint(self, client):
        """The user bundle must carry no admin affordance; nor should health."""
        assert "/api/admin" not in client.get("/api/health").text


class TestConfigIsAuthoritative:
    """`system_config` outranks the constants in `config.py`.

    Those constants are **seeds**: the migration writes them once, and the admin
    owns them afterwards (§7.10c). This was found the hard way — editing
    `config.py` appeared to change nothing, because the stored row still held
    the old value and the container was reading the constant.
    """

    def test_roles_are_read_from_the_database_not_the_constants(self, db_session, app):
        from app.adapters.postgres.repositories import ConfigRepo
        from app.container import Container

        ConfigRepo(db_session).set("router_model", "some-other-router")
        container = Container(settings=app.state.settings)
        assert container.roles_for(db_session).router == "some-other-router"

    def test_a_missing_row_falls_back_to_the_seed_constant(self, db_session, app):
        from sqlalchemy import delete

        from app.adapters.postgres import models as db
        from app.config import ROUTER_MODEL
        from app.container import Container

        db_session.execute(delete(db.SystemConfig).where(db.SystemConfig.key == "router_model"))
        db_session.flush()
        container = Container(settings=app.state.settings)
        assert container.roles_for(db_session).router == ROUTER_MODEL

    def test_an_admin_change_is_what_later_requests_see(self, db_session, app):
        from app.adapters.postgres.repositories import ConfigRepo
        from app.container import Container

        container = Container(settings=app.state.settings)
        ConfigRepo(db_session).set("chat_model", "swapped-model")
        assert container.roles_for(db_session).chat == "swapped-model"


class TestTheRerankerPreloadStaysOutOfTests:
    """§5.1: no test may load a HuggingFace model.

    The startup preload does exactly that, and briefly did — it took the suite
    from 12s to 8m21s, with 11.6s of model loading in the *setup* of every test
    that built an app. Caught by watching the suite clock, not by a failure,
    which is why it is asserted here.
    """

    def test_the_preload_is_off_under_test_settings(self, api_settings):
        assert api_settings.preload_reranker is False

    def test_the_environment_disables_it_too(self):
        import os

        assert os.environ.get("RERANKER_PRELOAD") == "0"

    def test_it_defaults_on_so_production_still_gets_it(self):
        from app.settings import Settings

        assert Settings().preload_reranker is True

    def test_running_the_lifespan_does_not_load_the_model(self, api_settings, engine):
        """The real guard, through the real path.

        The preload lives in the lifespan, so only entering it proves anything.
        With the setting on, this line would pull 2.2 GB from HuggingFace.
        """
        from fastapi.testclient import TestClient

        from app.main import create_app

        app = create_app(api_settings)
        with TestClient(app):
            assert app.state.container.reranker_loaded is False
