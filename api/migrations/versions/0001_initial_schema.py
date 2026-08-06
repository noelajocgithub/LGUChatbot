"""Initial schema (§3): documents, sections, chunks, jobs, query runs, config.

Revision ID: 0001
Revises:
Create Date: 2026-08-04
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _embed_dim() -> int:
    """Vector width for this database.

    Read from settings rather than hardcoded, because the test harness runs the
    same migration at dimension 64 to keep HNSW builds instant (§5.3). That is
    the §2.3 discovered-dimension mechanism exercised as a feature.
    """
    from app.settings import get_settings

    return get_settings().embed_dim


def upgrade() -> None:
    # -- extensions ---------------------------------------------------------
    # Verified available in Phase 0: vector 0.8.5, pg_trgm 1.6, unaccent 1.1.
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute("CREATE EXTENSION IF NOT EXISTS unaccent")

    dim = _embed_dim()

    # -- documents ----------------------------------------------------------
    op.create_table(
        "documents",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("source_filename", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=False, unique=True),
        sa.Column("mime_type", sa.Text(), nullable=False),
        sa.Column("doc_type", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="active"),
        sa.Column("effective_date", sa.Date()),
        sa.Column("expiry_date", sa.Date()),
        sa.Column("event_date", sa.Date()),
        sa.Column("enacted_date", sa.Date()),
        sa.Column("approved_date", sa.Date()),
        sa.Column("superseded_by_id", sa.BigInteger(), sa.ForeignKey("documents.id")),
        sa.Column(
            "effective_date_is_approximate",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("reference_no", sa.Text()),
        sa.Column("issuing_body", sa.Text()),
        sa.Column("metadata_source", sa.Text(), nullable=False, server_default="llm"),
        sa.Column("metadata_confidence", sa.Float()),
        sa.Column("raw_text", sa.Text(), nullable=False),
        sa.Column("page_count", sa.Integer()),
        sa.Column(
            "uploaded_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("notes", sa.Text()),
        sa.CheckConstraint(
            "status IN ('active','superseded','repealed','expired','draft','unknown')",
            name="ck_documents_status",
        ),
        sa.CheckConstraint(
            "doc_type IN ('ordinance','resolution','service','report','announcement','other')",
            name="ck_documents_doc_type",
        ),
        sa.CheckConstraint(
            "metadata_source IN ('llm','admin','pipeline','filename')",
            name="ck_documents_metadata_source",
        ),
    )
    op.create_index("ix_documents_status", "documents", ["status"])
    op.create_index("ix_documents_doc_type", "documents", ["doc_type"])
    op.create_index("ix_documents_effective_date", "documents", ["effective_date"])
    op.create_index("ix_documents_expiry_date", "documents", ["expiry_date"])
    op.create_index("ix_documents_reference_no", "documents", ["reference_no"])

    # -- supersession edges -------------------------------------------------
    op.create_table(
        "document_supersedes",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "document_id",
            sa.BigInteger(),
            sa.ForeignKey("documents.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("reference_no", sa.Text(), nullable=False),
        sa.Column(
            "target_document_id",
            sa.BigInteger(),
            sa.ForeignKey("documents.id", ondelete="SET NULL"),
        ),
        sa.Column("resolved_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index("ix_document_supersedes_document_id", "document_supersedes", ["document_id"])
    op.create_index("ix_document_supersedes_reference_no", "document_supersedes", ["reference_no"])
    op.create_index(
        "uq_document_supersedes",
        "document_supersedes",
        ["document_id", "reference_no"],
        unique=True,
    )

    # -- sections -----------------------------------------------------------
    op.create_table(
        "sections",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "document_id",
            sa.BigInteger(),
            sa.ForeignKey("documents.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("parent_id", sa.BigInteger(), sa.ForeignKey("sections.id", ondelete="CASCADE")),
        sa.Column("heading", sa.Text()),
        sa.Column("heading_path", sa.Text()),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("depth", sa.Integer(), nullable=False),
        sa.Column("char_start", sa.Integer(), nullable=False),
        sa.Column("char_end", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("page_from", sa.Integer()),
        sa.Column("page_to", sa.Integer()),
    )
    op.create_index("ix_sections_document_ordinal", "sections", ["document_id", "ordinal"])

    # -- chunks -------------------------------------------------------------
    op.create_table(
        "chunks",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "document_id",
            sa.BigInteger(),
            sa.ForeignKey("documents.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "section_id",
            sa.BigInteger(),
            sa.ForeignKey("sections.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("token_count", sa.Integer(), nullable=False),
        sa.Column("char_start", sa.Integer(), nullable=False),
        sa.Column("char_end", sa.Integer(), nullable=False),
        sa.Column("embedding", Vector(dim)),
        sa.Column("embed_model", sa.Text(), nullable=False),
        sa.Column("fts_en", postgresql.TSVECTOR()),
        sa.Column("fts_simple", postgresql.TSVECTOR()),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index("ix_chunks_document_id", "chunks", ["document_id"])
    # Cosine distance, normalised at write time (§2.5).
    op.execute(
        "CREATE INDEX chunks_embedding_hnsw ON chunks "
        "USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64)"
    )

    # -- ingest jobs --------------------------------------------------------
    op.create_table(
        "ingest_jobs",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "document_id",
            sa.BigInteger(),
            sa.ForeignKey("documents.id", ondelete="SET NULL"),
        ),
        sa.Column("filename", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("stage_detail", sa.Text()),
        sa.Column("progress", sa.Float(), server_default="0"),
        sa.Column("error", sa.Text()),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "state IN ('queued','parsing','extracting_metadata','chunking',"
            "'embedding','done','failed','needs_review')",
            name="ck_ingest_jobs_state",
        ),
    )

    # -- query runs ---------------------------------------------------------
    op.create_table(
        "query_runs",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("query", sa.Text(), nullable=False),
        sa.Column("as_of_date", sa.Date(), nullable=False),
        sa.Column("router_output", postgresql.JSONB(), nullable=False),
        sa.Column("trace", postgresql.JSONB(), nullable=False),
        sa.Column("answer", sa.Text()),
        sa.Column("dropped_claims", postgresql.JSONB()),
        sa.Column("latency_ms", postgresql.JSONB()),
        sa.Column("chat_model", sa.Text()),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )

    # -- system config ------------------------------------------------------
    op.create_table(
        "system_config",
        sa.Column("key", sa.Text(), primary_key=True),
        sa.Column("value", postgresql.JSONB(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    _seed_system_config(dim)


def _seed_system_config(dim: int) -> None:
    """Seed every §12 key. The completeness test (§5.7) asserts all are present."""
    from app.config import SYSTEM_CONFIG_DEFAULTS

    defaults = dict(SYSTEM_CONFIG_DEFAULTS)
    # The migration is the authority on what was actually built, so the stored
    # dimension is the one the vector column really has.
    defaults["embed_dim"] = dim

    table = sa.table(
        "system_config",
        sa.column("key", sa.Text),
        sa.column("value", postgresql.JSONB),
    )
    # Pass native Python values, not json.dumps output: the JSONB column does
    # its own serialisation, so pre-encoding stores the *string* '"gemma4:e2b"'
    # instead of the value, and every numeric setting comes back as text.
    op.bulk_insert(
        table,
        [{"key": key, "value": value} for key, value in defaults.items()],
    )


def downgrade() -> None:
    op.drop_table("system_config")
    op.drop_table("query_runs")
    op.drop_table("ingest_jobs")
    op.execute("DROP INDEX IF EXISTS chunks_embedding_hnsw")
    op.drop_table("chunks")
    op.drop_table("sections")
    op.drop_table("document_supersedes")
    op.drop_table("documents")
