"""SQL fragments the four retrievers share (§8.2, §9.3).

Vector, keyword, reference and catalog retrieval each build their own
statement, but they must agree on what "current" means, what a chunk's metadata
looks like, and how a failed statement is reported. Those three answers live
here rather than in each adapter: two retrievers disagreeing about the validity
window would be a silent bug that the §5.4 contract suite runs against all of
them precisely to catch.
"""

from __future__ import annotations

import time
from typing import Any

from sqlalchemy import ColumnElement, Select, and_, func, literal, or_, select
from sqlalchemy.orm import Session

from app.adapters.postgres import models as db
from app.core.query_text import trigram_query
from app.core.temporal import INCLUSIVE_VALIDITY
from app.ports.retriever import Candidate, RankedList, RetrievalQuery

#: Statuses excluded from `current` mode (§4.3 contract rule 7).
LAPSED_STATUSES = ("superseded", "expired", "repealed")

#: Trigram scores are scaled by this before they join full-text scores in a
#: single ordering, so a fuzzy match never outranks a real lexeme hit.
TRIGRAM_SCORE_SCALE = 0.1


def elapsed_ms(started: float) -> float:
    return (time.monotonic() - started) * 1000


def empty_result(name: str, started: float) -> RankedList:
    """Contract rule 6: nothing to search for is an empty list, not an error."""
    return RankedList(name, [], elapsed_ms(started))


def within_validity(start_column, end_column, as_of) -> ColumnElement[bool]:
    """The as-of window: started by ``as_of``, not yet ended at ``as_of``.

    An open end of the window (a NULL date) never excludes a row. Whether the
    boundary dates themselves count is one decision, ``INCLUSIVE_VALIDITY``,
    applied to documents and catalog rows alike.
    """
    started_ok = or_(
        start_column.is_(None),
        start_column <= as_of if INCLUSIVE_VALIDITY else start_column < as_of,
    )
    not_ended = or_(
        end_column.is_(None),
        end_column >= as_of if INCLUSIVE_VALIDITY else end_column > as_of,
    )
    return and_(started_ok, not_ended)


def apply_temporal(statement: Select, query: RetrievalQuery) -> Select:
    """Contract rules 7 and 8, for every retriever over documents.

    Only `current` filters. `historical` is a deliberate request for what a
    superseded or repealed document used to say, so nothing is excluded by
    status; `any` applies no temporal filter at all.

    Under the operator's `immediate` effectivity policy the not-yet-effective
    clause never fires in practice, but it is still applied: the contract is
    defined over the *stored* dates, and a document an admin explicitly marked
    with a future effective date should still be excluded from `current`.
    """
    if query.temporal_mode != "current":
        return statement

    return statement.where(
        and_(
            db.Document.status.notin_(LAPSED_STATUSES),
            within_validity(db.Document.effective_date, db.Document.expiry_date, query.as_of),
        )
    )


def apply_doc_types(statement: Select, query: RetrievalQuery) -> Select:
    """Contract rule 10."""
    if query.doc_types:
        return statement.where(db.Document.doc_type.in_(query.doc_types))
    return statement


def apply_filters(statement: Select, query: RetrievalQuery) -> Select:
    """Everything a document retriever filters on: type, reference, time."""
    statement = apply_doc_types(statement, query)
    if query.reference_no:
        statement = statement.where(db.Document.reference_no == query.reference_no)
    return apply_temporal(statement, query)


def chunk_select(*extra_columns) -> Select:
    """Chunk joined to its document and section — every chunk query needs both."""
    return (
        select(db.Chunk, db.Document, db.Section, *extra_columns)
        .join(db.Document, db.Chunk.document_id == db.Document.id)
        .join(db.Section, db.Chunk.section_id == db.Section.id)
    )


def rows_or_empty(session: Session, statement: Select) -> list[Any]:
    """Run the statement, or report no rows.

    A malformed tsquery or an unparseable cast is a bad *query*, not a server
    error: rule 6 says return nothing rather than raise. The rollback is what
    lets the caller keep using the session afterwards.
    """
    try:
        return list(session.execute(statement))
    except Exception:
        session.rollback()
        return []


def trigram_needle(query: RetrievalQuery) -> str:
    """The text the fuzzy fallback matches on; empty when there is nothing to match."""
    needle = trigram_query(query.text) or " ".join(query.terms)
    return needle if needle.strip() else ""


def word_similarity(needle: str, column) -> ColumnElement[float]:
    """`word_similarity`, not `similarity`.

    The latter compares trigram sets of the *whole* strings, so a one-word
    misspelling against a 400-token chunk scores near zero however good the
    match is. `word_similarity` finds the best-matching word extent inside the
    text, which is exactly what a typo fallback needs. Both use the same GIN
    trgm index, over the unaccented text so query folding matches the index.
    """
    return func.word_similarity(literal(needle), func.lgu_unaccent(column))


def append_unseen(candidates: list[Candidate], extra: list[Candidate]) -> list[Candidate]:
    """Merge the fallback results in, keeping rule 4 (no duplicate identities)."""
    seen = {candidate.identity for candidate in candidates}
    for candidate in extra:
        if candidate.identity not in seen:
            seen.add(candidate.identity)
            candidates.append(candidate)
    return candidates


def chunk_metadata(document, section, **extra) -> dict[str, Any]:
    """What the provenance rail needs about the chunk's document and section."""
    return {
        "title": document.title,
        "reference_no": document.reference_no,
        "status": document.status,
        "doc_type": document.doc_type,
        "effective_date": (
            document.effective_date.isoformat() if document.effective_date else None
        ),
        "effective_date_is_approximate": document.effective_date_is_approximate,
        "heading_path": section.heading_path,
        "page": section.page_from,
        **extra,
    }


def chunk_candidate(chunk, document, section, score: float, **metadata) -> Candidate:
    return Candidate(
        source_kind="chunk",
        text=chunk.text,
        score=score,
        rank=0,
        chunk_id=chunk.id,
        document_id=document.id,
        section_id=section.id,
        metadata=chunk_metadata(document, section, **metadata),
    )
