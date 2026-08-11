"""PgCatalogRetriever (§9.3) — the third RetrieverPort implementation.

Added to the §5.4 contract suite's parameter list, again with no new contract
test code.

Two things make it different from the document retrievers, and both are
deliberate:

* ``source_kind="catalog"``, so assembly labels its results ``[C1]``, ``[C2]``
  and the UI can render structured cards instead of text excerpts.
* It is **not routed through fusion or rerank** (§9.4). Structured rows are
  selected by SQL predicates, not scored against prose chunks; ranking them
  against each other by RRF would be comparing incomparable scores. That
  bypass is guarded by ``test_catalog_bypasses_fusion``.
"""

from __future__ import annotations

import logging
import time
from dataclasses import replace
from typing import Any

from sqlalchemy import Float, Select, and_, func, literal, or_, select
from sqlalchemy.orm import Session

from app.adapters.postgres import models as db
from app.adapters.postgres.errors import BadQueryError
from app.core.query_text import build_tsquery, trigram_query
from app.core.temporal import INCLUSIVE_VALIDITY
from app.ports.retriever import Candidate, RankedList, RetrievalQuery, renumber

logger = logging.getLogger("lgu_kb.retrieval.catalog")

#: §12 default. Catalog results are shown as cards, and five is as many as a
#: reader will look at.
DEFAULT_TOP_N = 5

#: Below this many full-text hits, the trigram fallback runs too — service names
#: are short, so a single typo costs the whole match.
TRIGRAM_THRESHOLD = 3
TRIGRAM_MIN_SIMILARITY = 0.35

#: Every catalog row is a "service" in §3's doc_type vocabulary.
CATALOG_DOC_TYPE = "service"


class PgCatalogRetriever:
    """Structured service rows: full-text, trigram fallback, JSONB predicates."""

    name = "catalog"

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

    # -- filters ------------------------------------------------------------ #

    def _apply_scope(self, statement: Select, query: RetrievalQuery) -> Select:
        """Active dataset, active row, and the as-of validity window.

        A row past its ``valid_until`` never returns in ``current`` mode — the
        §9.3 requirement, and the same rule the document retrievers apply to
        ``expiry_date``, so "current" means one thing across the system.
        """
        statement = statement.where(db.CatalogDataset.active.is_(True))

        if query.temporal_mode == "any":
            return statement

        until_ok = or_(
            db.CatalogRow.valid_until.is_(None),
            db.CatalogRow.valid_until >= query.as_of
            if INCLUSIVE_VALIDITY
            else db.CatalogRow.valid_until > query.as_of,
        )
        from_ok = or_(
            db.CatalogRow.valid_from.is_(None),
            db.CatalogRow.valid_from <= query.as_of
            if INCLUSIVE_VALIDITY
            else db.CatalogRow.valid_from < query.as_of,
        )
        if query.temporal_mode == "current":
            return statement.where(and_(db.CatalogRow.active.is_(True), until_ok, from_ok))
        return statement  # historical: the caller wants lapsed rows too

    def _matches_doc_types(self, query: RetrievalQuery) -> bool:
        """A catalog row is a ``service`` in §3's doc_type vocabulary.

        So a query narrowed to ordinances must not surface service rows —
        contract rule 10 applies here exactly as it does to the document
        retrievers, it just resolves to all-or-nothing because every catalog row
        is the same type.
        """
        return not query.doc_types or CATALOG_DOC_TYPE in query.doc_types

    def _apply_predicates(self, statement: Select, query: RetrievalQuery) -> Select:
        """JSONB containment for structured constraints the router extracted.

        ``filters={"catalog": {"office": "City Health Office"}}`` becomes a
        `data @> '{"office": "..."}'` containment test, which the
        ``jsonb_path_ops`` index serves directly.
        """
        constraints: dict[str, Any] = query.filters.get("catalog") or {}
        if not isinstance(constraints, dict):
            return statement

        equality = {k: v for k, v in constraints.items() if not k.endswith("_max")}
        if equality:
            statement = statement.where(db.CatalogRow.data.op("@>")(equality))

        # A fee ceiling ("under 500 pesos") is a range, not containment, so it
        # is handled separately with a numeric cast.
        for key, value in constraints.items():
            if not key.endswith("_max"):
                continue
            field_key = key[: -len("_max")]
            try:
                ceiling = float(value)
            except (TypeError, ValueError):
                continue
            # Strip currency symbols and separators before casting: fees are
            # stored as written ("₱1,200.00"), and a direct cast would fail.
            numeric = func.nullif(
                func.regexp_replace(db.CatalogRow.data[field_key].astext, r"[^0-9.]", "", "g"),
                "",
            ).cast(Float)
            statement = statement.where(numeric <= ceiling)
        return statement

    # -- retrieval ----------------------------------------------------------- #

    def retrieve(self, query: RetrievalQuery, limit: int = DEFAULT_TOP_N) -> RankedList:
        started = time.monotonic()

        tsquery_text = build_tsquery(query.text, terms=query.terms)
        if not tsquery_text or limit <= 0 or not self._matches_doc_types(query):
            return RankedList(self.name, [], (time.monotonic() - started) * 1000)

        candidates = self._full_text(query, tsquery_text, limit)

        # The router *guesses* structured filters from the question, and a
        # guessed predicate that matches nothing is indistinguishable from
        # "this city offers no such service". Observed: the router proposed
        # `{"category": "business permit"}` when the real categories are
        # "Business" and "Health" — nine text matches, zero returned.
        #
        # So a predicate that empties the result is dropped and the query rerun,
        # exactly as §10 requires for document filters.
        if not candidates and query.filters.get("catalog"):
            unfiltered = replace(query, filters={})
            candidates = self._full_text(unfiltered, tsquery_text, limit)
            if candidates:
                for index, candidate in enumerate(candidates):
                    candidates[index] = replace(
                        candidate,
                        metadata={
                            **candidate.metadata,
                            "filters_relaxed": query.filters.get("catalog"),
                        },
                    )
            query = unfiltered

        if len(candidates) < self.trigram_threshold:
            seen = {c.identity for c in candidates}
            for candidate in self._trigram(query, limit):
                if candidate.identity not in seen:
                    seen.add(candidate.identity)
                    candidates.append(candidate)

        candidates.sort(key=lambda c: (-c.score, c.catalog_row_id or 0))
        return RankedList(
            retriever=self.name,
            candidates=renumber(candidates[:limit]),
            took_ms=(time.monotonic() - started) * 1000,
        )

    def _base(self) -> Select:
        return select(db.CatalogRow, db.CatalogDataset).join(
            db.CatalogDataset, db.CatalogRow.dataset_id == db.CatalogDataset.id
        )

    def _full_text(self, query: RetrievalQuery, tsquery_text: str, limit: int) -> list[Candidate]:
        tsquery = func.to_tsquery("simple", tsquery_text)
        rank = func.ts_rank_cd(db.CatalogRow.fts_simple, tsquery).label("rank")

        statement = self._base().add_columns(rank).where(db.CatalogRow.fts_simple.op("@@")(tsquery))
        statement = self._apply_predicates(self._apply_scope(statement, query), query)
        statement = statement.order_by(rank.desc(), db.CatalogRow.id).limit(limit)

        try:
            rows = list(self.session.execute(statement))
        except BadQueryError:
            # Only a statement Postgres refused: a lost connection must surface
            # as a 500, not as "the city offers no such service".
            logger.warning("catalog full-text query rejected: %s", tsquery_text, exc_info=True)
            self.session.rollback()
            return []
        return [
            self._to_candidate(row, dataset, float(score), match="fts")
            for row, dataset, score in rows
        ]

    def _trigram(self, query: RetrievalQuery, limit: int) -> list[Candidate]:
        needle = trigram_query(query.text) or " ".join(query.terms)
        if not needle.strip():
            return []

        similarity = func.word_similarity(
            literal(needle), func.lgu_unaccent(db.CatalogRow.search_text)
        ).label("sim")
        statement = (
            self._base().add_columns(similarity).where(similarity > self.trigram_min_similarity)
        )
        statement = self._apply_predicates(self._apply_scope(statement, query), query)
        statement = statement.order_by(similarity.desc(), db.CatalogRow.id).limit(limit)

        try:
            rows = list(self.session.execute(statement))
        except BadQueryError:
            logger.warning("catalog trigram query rejected: %s", needle, exc_info=True)
            self.session.rollback()
            return []
        return [
            # Scaled below full-text so a fuzzy match never outranks an exact one.
            self._to_candidate(row, dataset, float(score) * 0.1, match="trigram")
            for row, dataset, score in rows
        ]

    def _to_candidate(self, row, dataset, score: float, *, match: str) -> Candidate:
        return Candidate(
            source_kind="catalog",
            text=row.search_text,
            score=score,
            rank=0,
            catalog_row_id=row.id,
            metadata={
                "dataset": dataset.name,
                "dataset_id": dataset.id,
                "data": row.data,
                "valid_from": row.valid_from.isoformat() if row.valid_from else None,
                "valid_until": row.valid_until.isoformat() if row.valid_until else None,
                "active": row.active,
                "doc_type": CATALOG_DOC_TYPE,
                "match": match,
            },
        )
