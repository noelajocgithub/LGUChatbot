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

import time

from sqlalchemy import Float, cast, func, literal, or_
from sqlalchemy.orm import Session

from app.adapters.postgres import models as db
from app.adapters.postgres.retrieval_sql import (
    TRIGRAM_SCORE_SCALE,
    append_unseen,
    apply_doc_types,
    apply_filters,
    apply_temporal,
    chunk_candidate,
    chunk_select,
    elapsed_ms,
    empty_result,
    rows_or_empty,
    trigram_needle,
    word_similarity,
)
from app.core.query_text import build_tsquery, detect_reference_numbers
from app.ports.retriever import Candidate, RankedList, RetrievalQuery, renumber

#: Below this many full-text hits, the trigram fallback also runs (§8.1).
TRIGRAM_THRESHOLD = 5

#: Minimum trigram similarity to be worth returning at all. Tuned against
#: ``word_similarity``, which scores far higher than whole-string
#: ``similarity`` for a short needle: "Baksanova" against a real chunk scores
#: 0.54 by word and only 0.08 by whole string, while an unrelated chunk scores
#: 0.10 by word. 0.35 sits cleanly between the two.
TRIGRAM_MIN_SIMILARITY = 0.35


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
            return empty_result(self.name, started)

        candidates = self._full_text(query, tsquery_text, limit)

        if len(candidates) < self.trigram_threshold:
            append_unseen(candidates, self._trigram(query, limit))

        # Contract rule 2: a single non-increasing ordering across both
        # strategies. Trigram scores are deliberately scaled below full-text so
        # a fuzzy match never outranks a real lexeme hit.
        candidates.sort(key=lambda c: (-c.score, c.chunk_id or 0))
        return RankedList(
            retriever=self.name,
            candidates=renumber(candidates[:limit]),
            took_ms=elapsed_ms(started),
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

        statement = chunk_select(rank).where(
            or_(
                db.Chunk.fts_en.op("@@")(en_query),
                db.Chunk.fts_simple.op("@@")(simple_query),
            )
        )
        statement = apply_filters(statement, query)
        # chunk id as tiebreaker keeps rule 9 (determinism) true when several
        # chunks share a rank, which duplicated boilerplate makes common.
        statement = statement.order_by(rank.desc(), db.Chunk.id).limit(limit)

        return [
            chunk_candidate(chunk, document, section, float(score), match="fts")
            for chunk, document, section, score in rows_or_empty(self.session, statement)
        ]

    def _trigram(self, query: RetrievalQuery, limit: int) -> list[Candidate]:
        """Fuzzy fallback for typos and inconsistent spellings (§8.1)."""
        needle = trigram_needle(query)
        if not needle:
            return []

        similarity = word_similarity(needle, db.Chunk.text).label("sim")
        statement = chunk_select(similarity).where(
            similarity > cast(literal(self.trigram_min_similarity), Float)
        )
        statement = apply_filters(statement, query)
        statement = statement.order_by(similarity.desc(), db.Chunk.id).limit(limit)

        return [
            chunk_candidate(
                chunk,
                document,
                section,
                float(score) * TRIGRAM_SCORE_SCALE,
                match="trigram",
                similarity=float(score),
            )
            for chunk, document, section, score in rows_or_empty(self.session, statement)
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
            return empty_result(self.name, started)

        # Stored reference numbers carry a prefix in some corpora ("ORD-2024-08")
        # and none in others ("6815-2023"), while a user types only the number.
        # Match the bare number, or that number at the end of a prefixed one —
        # a plain `IN` silently returns nothing whenever the prefix convention
        # differs from the one the question used.
        conditions = [db.Document.reference_no.in_(references)]
        for reference in references:
            conditions.append(db.Document.reference_no.ilike(f"%-{reference}"))
            conditions.append(db.Document.reference_no.ilike(f"%{reference}"))

        statement = chunk_select().where(or_(*conditions))
        # Temporal and doc_type filters still apply — the contract is the
        # contract, and "show me ordinance X" in current mode should not
        # resurrect a repealed one without the caller asking for it.
        statement = apply_doc_types(apply_temporal(statement, query), query)
        statement = statement.order_by(db.Chunk.document_id, db.Chunk.ordinal).limit(limit)

        candidates = [
            chunk_candidate(
                chunk,
                document,
                section,
                # Descending so rule 2 holds; the first chunk of the named
                # ordinance is the most useful entry point into it.
                1.0 - (index * 1e-6),
                match="reference",
                matched_reference=document.reference_no,
            )
            for index, (chunk, document, section) in enumerate(self.session.execute(statement))
        ]
        return RankedList(
            retriever=self.name,
            candidates=renumber(candidates),
            took_ms=elapsed_ms(started),
        )
