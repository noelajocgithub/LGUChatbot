"""PgVectorRetriever — the first RetrieverPort implementation (§7.6).

Registered in the §5.4 shared contract suite, which is what proves it behaves
like every other retriever before its results ever reach fusion.

Temporal filters are applied as SQL predicates **before** the ANN scan. HNSW
over-fetching would be the alternative, but a `current`-mode query in this
corpus can exclude a large fraction of documents (a codification supersedes 57
at once), and post-filtering an over-fetched window can silently return fewer
results than requested.
"""

from __future__ import annotations

import time

from sqlalchemy import Select, and_, or_, select, text
from sqlalchemy.orm import Session

from app.adapters.postgres import models as db
from app.core.temporal import INCLUSIVE_VALIDITY
from app.ports.retriever import Candidate, RankedList, RetrievalQuery, renumber

#: Statuses excluded from `current` mode (§4.3 contract rule 7).
LAPSED_STATUSES = ("superseded", "expired", "repealed")


class PgVectorRetriever:
    """Implements RetrieverPort over pgvector HNSW, cosine distance."""

    name = "vector"

    def __init__(self, session: Session, *, ef_search: int = 100) -> None:
        self.session = session
        self.ef_search = ef_search

    def _apply_temporal(self, statement: Select, query: RetrievalQuery) -> Select:
        """Apply contract rules 7 and 8.

        Under the operator's `immediate` effectivity policy the not-yet-effective
        clause never fires in practice, but it is still applied here: the
        retriever contract is defined in terms of the *stored* dates, and a
        document explicitly marked with a future effective date by an admin
        should still be excluded from `current`.
        """
        if query.temporal_mode == "any":
            return statement

        if query.temporal_mode == "current":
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
                and_(
                    db.Document.status.notin_(LAPSED_STATUSES),
                    expiry_ok,
                    effective_ok,
                )
            )

        # "historical" — the caller is deliberately asking what a superseded or
        # repealed document used to say, so nothing is excluded by status.
        return statement

    def retrieve(self, query: RetrievalQuery, limit: int) -> RankedList:
        started = time.monotonic()

        # Contract rule 6: empty or whitespace query returns an empty list.
        if query.embedding is None or query.is_empty or limit <= 0:
            return RankedList(self.name, [], (time.monotonic() - started) * 1000)

        self.session.execute(text(f"SET LOCAL hnsw.ef_search = {int(self.ef_search)}"))

        distance = db.Chunk.embedding.cosine_distance(query.embedding)
        statement = (
            select(db.Chunk, db.Document, db.Section, distance.label("distance"))
            .join(db.Document, db.Chunk.document_id == db.Document.id)
            .join(db.Section, db.Chunk.section_id == db.Section.id)
            .where(db.Chunk.embedding.is_not(None))
        )
        statement = self._apply_temporal(statement, query)

        if query.doc_types:
            statement = statement.where(db.Document.doc_type.in_(query.doc_types))
        if query.reference_no:
            statement = statement.where(db.Document.reference_no == query.reference_no)

        # Ordering by chunk id as a tiebreaker makes rule 9 (determinism) hold
        # even when two chunks sit at identical distance, which duplicated
        # boilerplate makes common.
        statement = statement.order_by(distance, db.Chunk.id).limit(limit)

        candidates: list[Candidate] = []
        seen: set[tuple[str, int | None]] = set()
        for chunk, document, section, dist in self.session.execute(statement):
            identity = ("chunk", chunk.id)
            if identity in seen:  # rule 4, belt and braces
                continue
            seen.add(identity)
            candidates.append(
                Candidate(
                    source_kind="chunk",
                    text=chunk.text,
                    # Cosine similarity, so higher is better and rule 2 holds.
                    score=1.0 - float(dist),
                    rank=0,
                    chunk_id=chunk.id,
                    document_id=document.id,
                    section_id=section.id,
                    metadata={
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
                        "distance": float(dist),
                    },
                )
            )

        return RankedList(
            retriever=self.name,
            candidates=renumber(candidates),
            took_ms=(time.monotonic() - started) * 1000,
        )
