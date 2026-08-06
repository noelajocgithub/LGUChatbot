"""Test object builders (§5.2).

Every builder has sensible defaults so a test states only what it cares about.
This one file is what prevents the fixture sprawl that makes suites rot: a
schema change is fixed here, not in fifty test functions.
"""

from __future__ import annotations

import itertools
from datetime import date
from typing import Any

from app.core.models import (
    Block,
    Chunk,
    ExtractedMetadata,
    RelativeEffectivity,
    Section,
)

_ordinals = itertools.count()


def reset_counters() -> None:
    """Make ids reproducible within a test that cares about them."""
    global _ordinals
    _ordinals = itertools.count()


def make_block(
    text: str = "Section 1. TITLE. This Ordinance shall be known as the Code.",
    *,
    chapter: str | None = None,
    article: str | None = None,
    section: str | None = "1",
    legal_title: str | None = None,
    part: int | None = None,
    total_parts: int | None = None,
    page: int | None = None,
    kind: str = "paragraph",
) -> Block:
    return Block(
        kind=kind,  # type: ignore[arg-type]
        text=text,
        page=page,
        structure={
            "legal_title": legal_title,
            "chapter": chapter,
            "article": article,
            "section": section,
            "part": part,
            "total_parts": total_parts,
        },
    )


def make_section(
    text: str = "Section text.",
    *,
    ordinal: int | None = None,
    depth: int = 0,
    heading: str | None = "Section 1",
    heading_path: str | None = "Section 1",
    parent_ordinal: int | None = None,
    char_start: int = 0,
    char_end: int | None = None,
) -> Section:
    ordinal = next(_ordinals) if ordinal is None else ordinal
    return Section(
        ordinal=ordinal,
        depth=depth,
        text=text,
        char_start=char_start,
        char_end=char_end if char_end is not None else char_start + len(text),
        heading=heading,
        heading_path=heading_path,
        parent_ordinal=parent_ordinal,
    )


def make_chunk(
    text: str = "The business permit fee is five hundred pesos.",
    *,
    ordinal: int | None = None,
    section_ordinal: int = 0,
    token_count: int | None = None,
    char_start: int = 0,
    char_end: int | None = None,
) -> Chunk:
    ordinal = next(_ordinals) if ordinal is None else ordinal
    return Chunk(
        ordinal=ordinal,
        section_ordinal=section_ordinal,
        text=text,
        token_count=token_count if token_count is not None else max(1, len(text.split())),
        char_start=char_start,
        char_end=char_end if char_end is not None else char_start + len(text),
    )


def make_metadata(
    *,
    doc_type: str = "ordinance",
    title: str = "AN ORDINANCE ADOPTING THE MEAT INSPECTION CODE",
    reference_no: str | None = "6815-2023",
    status_dates: dict[str, date] | None = None,
    approved_date: date | None = date(2023, 1, 24),
    effective_date: date | None = None,
    expiry_date: date | None = None,
    event_date: date | None = None,
    supersedes: list[str] | None = None,
    relative_effectivity: RelativeEffectivity | None = None,
    confidence: float = 0.9,
    metadata_source: str = "pipeline",
    **extra: Any,
) -> ExtractedMetadata:
    dates = status_dates or {}
    return ExtractedMetadata(
        doc_type=doc_type,  # type: ignore[arg-type]
        title=title,
        reference_no=reference_no,
        approved_date=dates.get("approved", approved_date),
        effective_date=dates.get("effective", effective_date),
        expiry_date=dates.get("expiry", expiry_date),
        event_date=dates.get("event", event_date),
        supersedes_references=list(supersedes or []),
        relative_effectivity=relative_effectivity,
        confidence=confidence,
        metadata_source=metadata_source,  # type: ignore[arg-type]
        **extra,
    )


def make_relative_effectivity(
    offset_days: int | None = 15,
    anchor: str = "publication",
    source_text: str = "take effect fifteen (15) days following its publication",
) -> RelativeEffectivity:
    return RelativeEffectivity(
        offset_days=offset_days,
        anchor=anchor,  # type: ignore[arg-type]
        source_text=source_text,
    )


def make_vlm_record(
    *,
    ordinance_no: str = "6815-2023",
    title: str = "AN ORDINANCE ADOPTING THE MEAT INSPECTION CODE OF BUTUAN CITY",
    legal_title: str | None = None,
    chapter: str | None = None,
    article: str | None = None,
    section: str | None = "1",
    part: int | None = None,
    total_parts: int | None = None,
    text: list[str] | None = None,
) -> dict[str, Any]:
    """A record in the shape the VLM pipeline actually emits."""
    return {
        "ordinance_no": ordinance_no,
        "title": title,
        "legal_title": legal_title,
        "chapter": chapter,
        "article": article,
        "section": section,
        "part": part,
        "total_parts": total_parts,
        "text": text if text is not None else ["Section 1. TITLE. This Ordinance..."],
    }
