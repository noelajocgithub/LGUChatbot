"""The RetrieverPort — one interface, three implementations (§4.3).

This is what makes vector, keyword and catalog retrieval uniformly testable.
All three satisfy the same contract, so **one shared contract test suite runs
against all of them**, parameterised. Adding a retriever in a later phase means
implementing this port and appending it to the suite's parameter list — not
writing a new test file from scratch.

Ports import only ``core``. Nothing here touches a socket, a disk, or the clock.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal, Protocol, runtime_checkable

TemporalMode = Literal["current", "historical", "any"]
SourceKind = Literal["chunk", "catalog"]


@dataclass(frozen=True)
class RetrievalQuery:
    """Everything a retriever needs, whatever kind it is."""

    text: str
    #: ``None`` for keyword and catalog retrievers.
    embedding: list[float] | None = None
    terms: list[str] = field(default_factory=list)
    as_of: date = date(1970, 1, 1)
    temporal_mode: TemporalMode = "current"
    doc_types: list[str] = field(default_factory=list)
    reference_no: str | None = None
    filters: dict[str, Any] = field(default_factory=dict)

    @property
    def is_empty(self) -> bool:
        """Whitespace-only queries return an empty list, never an exception."""
        return not self.text.strip() and not self.terms


@dataclass(frozen=True)
class Candidate:
    """One retrieved item, from any retriever."""

    source_kind: SourceKind
    text: str
    score: float
    rank: int  #: 1-based, contiguous
    chunk_id: int | None = None
    catalog_row_id: int | None = None
    document_id: int | None = None
    section_id: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    #: Populated downstream; the inspector shows retrieval, fusion and rerank
    #: scores side by side, so none of them may overwrite another.
    fusion_score: float | None = None
    rerank_score: float | None = None

    @property
    def identity(self) -> tuple[str, int | None]:
        """The pair that must be unique within a RankedList."""
        return (
            self.source_kind,
            self.chunk_id if self.source_kind == "chunk" else self.catalog_row_id,
        )


@dataclass(frozen=True)
class RankedList:
    retriever: str  #: "vector" | "keyword" | "catalog" | "reference"
    candidates: list[Candidate]
    took_ms: float = 0.0

    def __len__(self) -> int:
        return len(self.candidates)


@runtime_checkable
class RetrieverPort(Protocol):
    """The contract every retriever satisfies (§4.3, tested by §5.4).

    1. Returns at most ``limit`` candidates.
    2. ``score`` is monotonically non-increasing across the list.
    3. ``rank`` is 1-based and contiguous with no gaps.
    4. No duplicate ``(source_kind, id)`` pairs.
    5. ``RankedList.retriever`` matches ``self.name``.
    6. Empty or whitespace query → empty ``RankedList``, never an exception.
    7. ``temporal_mode="current"`` excludes superseded/expired/repealed
       documents, and those whose ``effective_date`` is after ``as_of`` or whose
       ``expiry_date`` is before ``as_of``.
    8. ``temporal_mode="any"`` applies no temporal filter.
    9. Identical inputs on the same data produce identical output ordering.
    10. A ``doc_types`` filter never returns other types.
    """

    name: str

    def retrieve(self, query: RetrievalQuery, limit: int) -> RankedList: ...


def renumber(candidates: list[Candidate]) -> list[Candidate]:
    """Assign contiguous 1-based ranks, preserving order.

    Every retriever ends with this, so contract rule 3 holds by construction
    rather than by each implementation remembering to do it.
    """
    from dataclasses import replace

    return [replace(candidate, rank=index) for index, candidate in enumerate(candidates, 1)]
