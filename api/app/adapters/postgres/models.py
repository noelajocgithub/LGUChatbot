"""SQLAlchemy 2.0 models for the §3 schema.

Adapter layer: ``core`` never imports this. The repositories translate between
these rows and the pure dataclasses in ``core.models``.

Phase 3's ``catalog_datasets`` / ``catalog_fields`` / ``catalog_rows`` are
deliberately absent — §3 says not to create them early.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    Computed,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from app.settings import get_settings


class Base(DeclarativeBase):
    pass


def _embed_dim() -> int:
    """Vector width, read at import time from the environment.

    The test harness sets ``EMBED_DIM=64`` so HNSW builds are instant (§5.3);
    production uses the probed 1024. A mismatch between this and the stored
    ``system_config.embed_dim`` silently corrupts the index, which is why
    startup refuses to serve when they disagree.
    """
    return get_settings().embed_dim


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    source_filename: Mapped[str] = mapped_column(Text, nullable=False)
    #: sha256 of the raw bytes. UNIQUE, so a re-upload is rejected by name.
    content_hash: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    mime_type: Mapped[str] = mapped_column(Text, nullable=False)
    doc_type: Mapped[str] = mapped_column(Text, nullable=False)

    # -- temporal validity --------------------------------------------------
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="active")
    effective_date: Mapped[date | None] = mapped_column(Date)
    expiry_date: Mapped[date | None] = mapped_column(Date)
    event_date: Mapped[date | None] = mapped_column(Date)
    enacted_date: Mapped[date | None] = mapped_column(Date)
    #: Set by the approval date extraction; the anchor for relative effectivity.
    approved_date: Mapped[date | None] = mapped_column(Date)
    superseded_by_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("documents.id"))
    #: True when effective_date was derived against a proxy anchor because the
    #: real one is unknown (DECISIONS 2026-08-04-06). Unused under the
    #: "immediate" policy but persisted so switching policies needs no backfill.
    effective_date_is_approximate: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )
    reference_no: Mapped[str | None] = mapped_column(Text)
    issuing_body: Mapped[str | None] = mapped_column(Text)

    # -- provenance ---------------------------------------------------------
    metadata_source: Mapped[str] = mapped_column(Text, nullable=False, server_default="llm")
    metadata_confidence: Mapped[float | None] = mapped_column(Float)
    raw_text: Mapped[str] = mapped_column(Text, nullable=False)
    page_count: Mapped[int | None] = mapped_column(Integer)
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    notes: Mapped[str | None] = mapped_column(Text)

    sections: Mapped[list[Section]] = relationship(
        back_populates="document", cascade="all, delete-orphan"
    )
    chunks: Mapped[list[Chunk]] = relationship(
        back_populates="document", cascade="all, delete-orphan"
    )

    __table_args__ = (
        Index("ix_documents_status", "status"),
        Index("ix_documents_doc_type", "doc_type"),
        Index("ix_documents_effective_date", "effective_date"),
        Index("ix_documents_expiry_date", "expiry_date"),
        Index("ix_documents_reference_no", "reference_no"),
    )


class DocumentSupersedes(Base):
    """Supersession edges, one row per reference.

    A join table rather than a column because repealing clauses name several
    ordinances at once (DECISIONS 2026-08-04-08) — the corpus yields 109 edges
    across 19 documents, and 6796-2022 alone repeals 57.

    ``target_document_id`` stays null until a document with that reference
    number is ingested, so a forward reference to a not-yet-uploaded ordinance
    is recorded rather than lost.
    """

    __tablename__ = "document_supersedes"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    document_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    reference_no: Mapped[str] = mapped_column(Text, nullable=False)
    target_document_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("documents.id", ondelete="SET NULL")
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        Index("ix_document_supersedes_document_id", "document_id"),
        Index("ix_document_supersedes_reference_no", "reference_no"),
        Index(
            "uq_document_supersedes",
            "document_id",
            "reference_no",
            unique=True,
        ),
    )


class Section(Base):
    __tablename__ = "sections"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    document_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    parent_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("sections.id", ondelete="CASCADE")
    )
    heading: Mapped[str | None] = mapped_column(Text)
    #: "CHAPTER I > ARTICLE I > Section 1-4"
    heading_path: Mapped[str | None] = mapped_column(Text)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    depth: Mapped[int] = mapped_column(Integer, nullable=False)
    char_start: Mapped[int] = mapped_column(Integer, nullable=False)
    char_end: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    page_from: Mapped[int | None] = mapped_column(Integer)
    page_to: Mapped[int | None] = mapped_column(Integer)

    document: Mapped[Document] = relationship(back_populates="sections")
    chunks: Mapped[list[Chunk]] = relationship(back_populates="section")

    __table_args__ = (Index("ix_sections_document_ordinal", "document_id", "ordinal"),)


class Chunk(Base):
    __tablename__ = "chunks"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    document_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    section_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sections.id", ondelete="CASCADE"), nullable=False
    )
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False)
    char_start: Mapped[int] = mapped_column(Integer, nullable=False)
    char_end: Mapped[int] = mapped_column(Integer, nullable=False)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(_embed_dim()))
    embed_model: Mapped[str] = mapped_column(Text, nullable=False)
    #: Phase 2 (§8.1). **Generated columns** — Postgres computes them from
    #: `text`, so they cannot drift and a re-index is impossible to forget.
    #: Marked read-only here so SQLAlchemy never tries to INSERT them, which
    #: Postgres rejects outright for a generated column.
    fts_en: Mapped[Any | None] = mapped_column(
        TSVECTOR, Computed("to_tsvector('english', lgu_unaccent(text))", persisted=True)
    )
    fts_simple: Mapped[Any | None] = mapped_column(
        TSVECTOR, Computed("to_tsvector('simple', lgu_unaccent(text))", persisted=True)
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    document: Mapped[Document] = relationship(back_populates="chunks")
    section: Mapped[Section] = relationship(back_populates="chunks")

    __table_args__ = (Index("ix_chunks_document_id", "document_id"),)


class IngestJob(Base):
    __tablename__ = "ingest_jobs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    document_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("documents.id", ondelete="SET NULL")
    )
    filename: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    stage_detail: Mapped[str | None] = mapped_column(Text)
    progress: Mapped[float | None] = mapped_column(Float, server_default="0")
    #: Item counts behind the percentage — "370 / 598 chunks embedded". The
    #: ingest already computes both; storing them lets the admin show progress
    #: an operator can reason about rather than a bare bar.
    items_done: Mapped[int | None] = mapped_column(Integer)
    items_total: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class QueryRun(Base):
    """Powers the admin inspector and is the persisted §4.5 Trace."""

    __tablename__ = "query_runs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    query: Mapped[str] = mapped_column(Text, nullable=False)
    as_of_date: Mapped[date] = mapped_column(Date, nullable=False)
    router_output: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    trace: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    answer: Mapped[str | None] = mapped_column(Text)
    dropped_claims: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    latency_ms: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    chat_model: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class CatalogDataset(Base):
    """One imported CSV/XLSX (§9.1). Re-import deactivates rather than deletes."""

    __tablename__ = "catalog_datasets"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    source_file: Mapped[str] = mapped_column(Text, nullable=False)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")

    fields: Mapped[list[CatalogField]] = relationship(
        back_populates="dataset", cascade="all, delete-orphan"
    )
    rows: Mapped[list[CatalogRow]] = relationship(
        back_populates="dataset", cascade="all, delete-orphan"
    )


class CatalogField(Base):
    """The admin-reviewed column mapping for one dataset (§9.2 step 3)."""

    __tablename__ = "catalog_fields"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    dataset_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("catalog_datasets.id", ondelete="CASCADE"), nullable=False
    )
    source_column: Mapped[str] = mapped_column(Text, nullable=False)
    field_key: Mapped[str] = mapped_column(Text, nullable=False)
    label: Mapped[str] = mapped_column(Text, nullable=False)
    data_type: Mapped[str] = mapped_column(Text, nullable=False)
    semantic_role: Mapped[str | None] = mapped_column(Text)
    searchable: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    display_order: Mapped[int] = mapped_column(Integer, nullable=False)

    dataset: Mapped[CatalogDataset] = relationship(back_populates="fields")


class CatalogRow(Base):
    """One service, as structured data rather than prose."""

    __tablename__ = "catalog_rows"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    dataset_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("catalog_datasets.id", ondelete="CASCADE"), nullable=False
    )
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    search_text: Mapped[str] = mapped_column(Text, nullable=False)
    valid_from: Mapped[date | None] = mapped_column(Date)
    valid_until: Mapped[date | None] = mapped_column(Date)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    #: Generated by Postgres from `search_text` (§9.1).
    fts_simple: Mapped[Any | None] = mapped_column(
        TSVECTOR, Computed("to_tsvector('simple', lgu_unaccent(search_text))", persisted=True)
    )

    dataset: Mapped[CatalogDataset] = relationship(back_populates="rows")


class SystemConfig(Base):
    __tablename__ = "system_config"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
