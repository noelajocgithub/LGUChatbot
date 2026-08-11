"""PgKeywordRetriever and PgReferenceRetriever (§8.2).

Both implement ``RetrieverPort`` and are added to the §5.4 contract suite's
parameter list — **with no new contract test code**. That is the payoff of the
shared port: whatever these do internally, they behave like every other
retriever before their results reach fusion.

Three lookup strategies, in order of decisiveness:

1. **Exact reference** (`PgReferenceRetriever`) — "Ordinance No. 6815-2023" is
   an unambiguous statement of intent, so it is its own high-weight list rather
   than a term competing against prose.
2. **Full-text**, over both the `english` and `simple` vectors, merged.
3. **Trigram fallback**, only when full-text returns too little — LGU documents
   carry typos and inconsistent place-name spellings.
"""

from __future__ import annotations

import logging
import time

from sqlalchemy import Float, Select, and_, cast, func, literal, or_, select
from sqlalchemy.orm import Session

from app.adapters.postgres import models as db
from app.adapters.postgres.errors import BadQueryError
from app.core.query_text import (
    build_tsquery,
    detect_reference_numbers,
    trigram_query,
)
from app.core.temporal import INCLUSIVE_VALIDITY
from app.ports.retriever import Candidate, RankedList, RetrievalQuery, renumber

logger = logging.getLogger("lgu_kb.retrieval.keyword")

LAPSED_STATUSES = ("superseded", "expired", "repealed")

#: Below this many full-text hits, the trigram fallback also runs (§8.1).
TRIGRAM_THRESHOLD = 5

#: Minimum trigram similarity to be worth returning at all. Tuned against
#: ``word_similarity``, which scores far higher than whole-string
#: ``similarity`` for a short needle: "Baksanova" against a real chunk scores
#: 0.54 by word and only 0.08 by whole string, while an unrelated chunk scores
#: 0.10 by word. 0.35 sits cleanly between the two.
TRIGRAM_MIN_SIMILARITY = 0.35


def apply_temporal(statement: Select, query: RetrievalQuery) -> Select:
    """Contract rules 7 and 8, identical in meaning to the vector retriever.

    Shared rather than duplicated: two retrievers disagreeing about what
    "current" means would be a silent and very confusing bug, and the contract
    suite runs the same assertions against both.
    """
    if query.temporal_mode != "current":
        return statement

    expiry_ok = or_(
        db.Document.expiry_date.is_(None),
        db.Document.expiry_date >= query.as_of
        if INCLUSIVE_VALIDITY
        else db.Document.expiry_date > query.as_of,
    )
    effective_ok = or_(
        db.Document.effective_date.is_(None),
        db.Document.effective_date <= query.as_of
        if INCLUSIVE_VALIDITY
        else db.Document.effective_date < query.as_of,
    )
    return statement.where(
        and_(db.Document.status.notin_(LAPSED_STATUSES), expiry_ok, effective_ok)
    )


def apply_filters(statement: Select, query: RetrievalQuery) -> Select:
    if query.doc_types:
        statement = statement.where(db.Document.doc_type.in_(query.doc_types))
    if query.reference_no:
        statement = statement.where(db.Document.reference_no == query.reference_no)
    return apply_temporal(statement, query)


def build_metadata(chunk, document, section, **extra) -> dict:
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


class PgKeywordRetriever:
    """Postgres full-text search over both dictionary configurations."""

    name = "keyword"

    def __init__(
        self,
        session: Session,
        *,
        trigram_threshold: int = TRIGRAM_THRESHOLD,
        trigram_min_similarity: float = TRIGRAM_MIN_SIMILARITY,
    ) -> None:
        self.session = session
        self.trigram_threshold = trigram_threshold
        self.trigram_min_similarity = trigram_min_similarity

    def retrieve(self, query: RetrievalQuery, limit: int) -> RankedList:
        started = time.monotonic()

        tsquery_text = build_tsquery(query.text, terms=query.terms)
        if not tsquery_text or limit <= 0:
            # Contract rule 6: never an exception.
            return RankedList(self.name, [], (time.monotonic() - started) * 1000)

        candidates = self._full_text(query, tsquery_text, limit)

        if len(candidates) < self.trigram_threshold:
            seen = {c.identity for c in candidates}
            for candidate in self._trigram(query, limit):
                if candidate.identity not in seen:
                    seen.add(candidate.identity)
                    candidates.append(candidate)

        # Contract rule 2: a single non-increasing ordering across both
        # strategies. Trigram scores are deliberately scaled below full-text so
        # a fuzzy match never outranks a real lexeme hit.
        candidates.sort(key=lambda c: (-c.score, c.chunk_id or 0))
        return RankedList(
            retriever=self.name,
            candidates=renumber(candidates[:limit]),
            took_ms=(time.monotonic() - started) * 1000,
        )

    def _full_text(self, query: RetrievalQuery, tsquery_text: str, limit: int) -> list[Candidate]:
        """Query both configurations and take the better rank for each chunk.

        `english` stems the English majority; `simple` matches Filipino and
        Bisaya exactly. A chunk that scores under either is a hit — taking the
        maximum rather than the sum avoids double-counting English words, which
        both configurations index.
        """
        en_query = func.to_tsquery("english", tsquery_text)
        simple_query = func.to_tsquery("simple", tsquery_text)

        rank = func.greatest(
            func.ts_rank_cd(db.Chunk.fts_en, en_query),
            func.ts_rank_cd(db.Chunk.fts_simple, simple_query),
        ).label("rank")

        statement = (
            select(db.Chunk, db.Document, db.Section, rank)
            .join(db.Document, db.Chunk.document_id == db.Document.id)
            .join(db.Section, db.Chunk.section_id == db.Section.id)
            .where(
                or_(
                    db.Chunk.fts_en.op("@@")(en_query),
                    db.Chunk.fts_simple.op("@@")(simple_query),
                )
            )
        )
        statement = apply_filters(statement, query)
        # chunk id as tiebreaker keeps rule 9 (determinism) true when several
        # chunks share a rank, which duplicated boilerplate makes common.
        statement = statement.order_by(rank.desc(), db.Chunk.id).limit(limit)

        try:
            rows = list(self.session.execute(statement))
        except BadQueryError:
            # A malformed tsquery is a bad query, not a server error. Rule 6
            # says return nothing rather than raise. A connection or schema
            # failure is not caught here — it propagates and becomes a 500.
            logger.warning("keyword full-text query rejected: %s", tsquery_text, exc_info=True)
            self.session.rollback()
            return []

        return [
            Candidate(
                source_kind="chunk",
                text=chunk.text,
                score=float(score),
                rank=0,
                chunk_id=chunk.id,
                document_id=document.id,
                section_id=section.id,
                metadata=build_metadata(chunk, document, section, match="fts"),
            )
            for chunk, document, section, score in rows
        ]

    def _trigram(self, query: RetrievalQuery, limit: int) -> list[Candidate]:
        """Fuzzy fallback for typos and inconsistent spellings (§8.1)."""
        needle = trigram_query(query.text) or " ".join(query.terms)
        if not needle.strip():
            return []

        # `word_similarity`, not `similarity`: the latter compares trigram sets
        # of the *whole* strings, so a one-word misspelling against a 400-token
        # chunk scores near zero however good the match is. `word_similarity`
        # finds the best-matching word extent inside the text, which is exactly
        # what a typo fallback needs. Both use the same GIN trgm index.
        unaccented = func.lgu_unaccent(db.Chunk.text)
        similarity = func.word_similarity(literal(needle), unaccented).label("sim")

        statement = (
            select(db.Chunk, db.Document, db.Section, similarity)
            .join(db.Document, db.Chunk.document_id == db.Document.id)
            .join(db.Section, db.Chunk.section_id == db.Section.id)
            .where(similarity > cast(literal(self.trigram_min_similarity), Float))
        )
        statement = apply_filters(statement, query)
        statement = statement.order_by(similarity.desc(), db.Chunk.id).limit(limit)

        try:
            rows = list(self.session.execute(statement))
        except BadQueryError:
            logger.warning("keyword trigram query rejected: %s", needle, exc_info=True)
            self.session.rollback()
            return []

        return [
            Candidate(
                source_kind="chunk",
                text=chunk.text,
                # Scaled below full-text so a fuzzy match never outranks a real
                # lexeme hit in the merged ordering.
                score=float(score) * 0.1,
                rank=0,
                chunk_id=chunk.id,
                document_id=document.id,
                section_id=section.id,
                metadata=build_metadata(
                    chunk, document, section, match="trigram", similarity=float(score)
                ),
            )
            for chunk, document, section, score in rows
        ]


class PgReferenceRetriever:
    """Exact ordinance-number lookup — its own high-weight list (§8.1).

    Separate from keyword search because an explicitly named ordinance number is
    a statement of intent, not a term to be scored against prose. It carries the
    heaviest default RRF weight (1.5) for exactly that reason.
    """

    name = "reference"

    def __init__(self, session: Session) -> None:
        self.session = session

    def retrieve(self, query: RetrievalQuery, limit: int) -> RankedList:
        started = time.monotonic()

        references = detect_reference_numbers(query.text)
        if query.reference_no and query.reference_no not in references:
            references.insert(0, query.reference_no)

        if not references or limit <= 0:
            return RankedList(self.name, [], (time.monotonic() - started) * 1000)

        # Stored reference numbers carry a prefix in some corpora ("ORD-2024-08")
        # and none in others ("6815-2023"), while a user types only the number.
        # Match the bare number, or that number at the end of a prefixed one —
        # a plain `IN` silently returns nothing whenever the prefix convention
        # differs from the one the question used.
        conditions = [db.Document.reference_no.in_(references)]
        for reference in references:
            conditions.append(db.Document.reference_no.ilike(f"%-{reference}"))
            conditions.append(db.Document.reference_no.ilike(f"%{reference}"))

        statement = (
            select(db.Chunk, db.Document, db.Section)
            .join(db.Document, db.Chunk.document_id == db.Document.id)
            .join(db.Section, db.Chunk.section_id == db.Section.id)
            .where(or_(*conditions))
        )
        # Temporal and doc_type filters still apply — the contract is the
        # contract, and "show me ordinance X" in current mode should not
        # resurrect a repealed one without the caller asking for it.
        statement = apply_temporal(statement, query)
        if query.doc_types:
            statement = statement.where(db.Document.doc_type.in_(query.doc_types))
        statement = statement.order_by(db.Chunk.document_id, db.Chunk.ordinal).limit(limit)

        rows = list(self.session.execute(statement))
        candidates = [
            Candidate(
                source_kind="chunk",
                text=chunk.text,
                # Descending so rule 2 holds; the first chunk of the named
                # ordinance is the most useful entry point into it.
                score=1.0 - (index * 1e-6),
                rank=0,
                chunk_id=chunk.id,
                document_id=document.id,
                section_id=section.id,
                metadata=build_metadata(
                    chunk,
                    document,
                    section,
                    match="reference",
                    matched_reference=document.reference_no,
                ),
            )
            for index, (chunk, document, section) in enumerate(rows)
        ]
        return RankedList(
            retriever=self.name,
            candidates=renumber(candidates),
            took_ms=(time.monotonic() - started) * 1000,
        )
