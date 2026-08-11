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

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.adapters.postgres import models as db
from app.adapters.postgres.retrieval_sql import (
    append_unseen,
    apply_filters,
    chunk_candidate,
    chunk_select,
    elapsed_ms,
    empty_result,
)
from app.ports.retriever import Candidate, RankedList, RetrievalQuery, renumber


class PgVectorRetriever:
    """Implements RetrieverPort over pgvector HNSW, cosine distance."""

    name = "vector"

    def __init__(self, session: Session, *, ef_search: int = 100) -> None:
        self.session = session
        self.ef_search = ef_search

    def retrieve(self, query: RetrievalQuery, limit: int) -> RankedList:
        started = time.monotonic()

        # Contract rule 6: empty or whitespace query returns an empty list.
        if query.embedding is None or query.is_empty or limit <= 0:
            return empty_result(self.name, started)

        self.session.execute(text(f"SET LOCAL hnsw.ef_search = {int(self.ef_search)}"))

        distance = db.Chunk.embedding.cosine_distance(query.embedding)
        statement = chunk_select(distance.label("distance")).where(db.Chunk.embedding.is_not(None))
        statement = apply_filters(statement, query)
        # Ordering by chunk id as a tiebreaker makes rule 9 (determinism) hold
        # even when two chunks sit at identical distance, which duplicated
        # boilerplate makes common.
        statement = statement.order_by(distance, db.Chunk.id).limit(limit)

        rows = [
            chunk_candidate(
                chunk,
                document,
                section,
                # Cosine similarity, so higher is better and rule 2 holds.
                1.0 - float(dist),
                distance=float(dist),
            )
            for chunk, document, section, dist in self.session.execute(statement)
        ]
        # Rule 4, belt and braces: a repeated chunk is dropped, not ranked twice.
        candidates: list[Candidate] = append_unseen([], rows)

        return RankedList(
            retriever=self.name,
            candidates=renumber(candidates),
            took_ms=elapsed_ms(started),
        )
