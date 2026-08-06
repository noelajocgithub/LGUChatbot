"""Core dataclasses. Pure — no I/O, no framework, no clock.

Everything the pure layer passes around lives here. Nothing in this module may
import from ``adapters``, ``api``, ``sqlalchemy``, ``httpx``, or call
``date.today()`` (see BUILD_SPEC §4.1 and the layering test).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

DocType = Literal["ordinance", "resolution", "service", "report", "announcement", "other"]
DocStatus = Literal["active", "superseded", "repealed", "expired", "draft", "unknown"]
MetadataSource = Literal["llm", "admin", "pipeline", "filename"]
BlockKind = Literal["heading", "paragraph", "list", "table", "page_break"]


# --------------------------------------------------------------------------- #
# Parsing
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Block:
    """A single unit emitted by a parser, before chunking."""

    kind: BlockKind
    text: str
    depth: int = 0
    page: int | None = None
    #: Parser-supplied structural context. The VLM-JSON parser fills this with
    #: ``chapter`` / ``article`` / ``section`` so the chunker can build the
    #: section tree without re-deriving it (DECISIONS.md 2026-08-04-03).
    structure: dict[str, Any] = field(default_factory=dict)


@dataclass
class ParsedDocument:
    title: str
    raw_text: str
    blocks: list[Block]
    page_count: int | None = None
    #: Metadata the source already carried. When populated, the ingest service
    #: prefers it over the LLM extraction pass and sets
    #: ``metadata_source='pipeline'`` (BUILD_SPEC §6.1a).
    source_meta: dict[str, Any] = field(default_factory=dict)
    #: Validation findings raised while parsing. Advisory: a file with findings
    #: still ingests, but lands in the needs_review queue with the reason
    #: attached rather than failing silently or raising.
    findings: list[Any] = field(default_factory=list)


# --------------------------------------------------------------------------- #
# Chunking
# --------------------------------------------------------------------------- #


@dataclass
class Section:
    """A parent node in the document tree. Retrieval expands chunks into these."""

    ordinal: int
    depth: int
    text: str
    char_start: int
    char_end: int
    heading: str | None = None
    heading_path: str | None = None
    parent_ordinal: int | None = None
    page_from: int | None = None
    page_to: int | None = None


@dataclass
class Chunk:
    """A child node. This is what gets embedded."""

    ordinal: int
    section_ordinal: int
    text: str
    token_count: int
    char_start: int
    char_end: int


# --------------------------------------------------------------------------- #
# Metadata extraction (BUILD_SPEC §7.3)
# --------------------------------------------------------------------------- #


EffectivityAnchor = Literal["approval", "publication", "compliance", "unspecified"]


@dataclass(frozen=True)
class RelativeEffectivity:
    """A parsed 'takes effect N days after <anchor>' clause.

    LGU ordinances in this corpus never state an absolute effective date; they
    state an offset from approval or from publication. Capturing the offset
    separately from the resolved date keeps the derivation auditable — the
    admin can see *why* a date was computed, not just what it came out as.

    ``offset_days`` is ``None`` when the clause is indeterminate, e.g. "shall
    take effect after compliance with the required publications and posting" —
    real language in this corpus, and no date can honestly be derived from it.
    """

    offset_days: int | None
    anchor: EffectivityAnchor
    source_text: str

    @property
    def determinate(self) -> bool:
        return self.offset_days is not None


@dataclass
class ExtractedMetadata:
    """Result of the §7.3 extraction pass, after validation and repair.

    ``supersedes_references`` is a **list**: real repealing clauses name several
    ordinances at once ("including SP Ordinance Nos. 817-1990 and 6332-2021"),
    and collapsing them to one silently loses supersession edges.
    """

    doc_type: DocType = "other"
    title: str = ""
    reference_no: str | None = None
    issuing_body: str | None = None
    enacted_date: date | None = None
    effective_date: date | None = None
    expiry_date: date | None = None
    event_date: date | None = None
    approved_date: date | None = None
    supersedes_references: list[str] = field(default_factory=list)
    relative_effectivity: RelativeEffectivity | None = None
    #: True when ``effective_date`` was derived against a proxy anchor because
    #: the true anchor date is unknown — publication-anchored clauses are the
    #: common case, and the publication date is never stated in the document.
    #: An approximate date is the earliest the ordinance could have taken
    #: effect, so it must not be presented to users as authoritative.
    effective_date_is_approximate: bool = False
    language: Literal["en", "fil", "ceb", "mixed"] = "en"
    confidence: float = 0.0
    metadata_source: MetadataSource = "llm"
    #: Human-readable notes about repairs, rejections and derivations. Surfaced
    #: in the admin needs-review queue.
    notes: list[str] = field(default_factory=list)
