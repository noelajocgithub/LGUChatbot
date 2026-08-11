"""Row builders for the database tiers (§5.2, §5.3).

The document/section/chunk trio is what almost every L2 and L3 test needs, and
spelling out three ORM constructors with a dozen required columns in each
fixture is how a suite ends up needing fifty edits for one schema change. Rows
are flushed, not committed: the function-scoped transaction still rolls back.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy.orm import Session

from app.adapters.postgres import models as db


def add_document(
    session: Session,
    body: str,
    *,
    reference_no: str,
    title: str | None = None,
    doc_type: str = "ordinance",
    status: str = "active",
    effective_date: date | None = None,
    expiry_date: date | None = None,
    heading: str = "Section 1",
    heading_path: str | None = None,
    embedding: list[float] | None = None,
    embed_model: str = "test",
    **columns: Any,
) -> db.Document:
    """A document with one section and one chunk, all holding ``body``.

    One chunk per document keeps retrieval assertions about *which document*
    came back, rather than about chunk boundaries — those are the chunker's own
    tests.
    """
    document = db.Document(
        title=title or f"Ordinance {reference_no}",
        source_filename=f"{reference_no}.json",
        content_hash=f"hash-{reference_no}",
        mime_type="application/json",
        doc_type=doc_type,
        status=status,
        effective_date=effective_date,
        expiry_date=expiry_date,
        reference_no=reference_no,
        metadata_source="pipeline",
        raw_text=body,
        **columns,
    )
    session.add(document)
    session.flush()

    section = db.Section(
        document_id=document.id,
        heading=heading,
        heading_path=heading_path or heading,
        ordinal=0,
        depth=0,
        char_start=0,
        char_end=len(body),
        text=body,
    )
    session.add(section)
    session.flush()

    session.add(
        db.Chunk(
            document_id=document.id,
            section_id=section.id,
            ordinal=0,
            text=body,
            token_count=len(body.split()),
            char_start=0,
            char_end=len(body),
            embedding=embedding,
            embed_model=embed_model,
        )
    )
    session.flush()
    return document
