"""The shared retriever contract suite (§5.4) — the centrepiece.

Every ``RetrieverPort`` implementation runs against this same suite,
parameterised. Phase 1 registers ``PgVectorRetriever``; Phase 2 adds
``PgKeywordRetriever`` and Phase 3 ``PgCatalogRetriever`` by appending to
``RETRIEVER_IMPLEMENTATIONS`` — **with zero new contract test code**.

If a new retriever fails one of these, the bug is found before it reaches
fusion, which is exactly the troubleshooting isolation the design is for.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

import pytest
from sqlalchemy import select

from app.adapters.postgres import models as db
from app.adapters.postgres.catalog_retriever import PgCatalogRetriever
from app.adapters.postgres.keyword_retriever import (
    PgKeywordRetriever,
    PgReferenceRetriever,
)
from app.adapters.postgres.vector_retriever import PgVectorRetriever
from app.ports.retriever import RetrievalQuery
from app.testing.fakes import DeterministicEmbedding

AS_OF = date(2026, 3, 1)
EMBED_DIM = 64


# --------------------------------------------------------------------------- #
# Corpus
# --------------------------------------------------------------------------- #

CORPUS_SPEC = [
    # (ref, doc_type, status, effective, expiry, text)
    (
        "6815-2023",
        "ordinance",
        "active",
        date(2023, 2, 3),
        None,
        "The business permit fee for a new establishment is five hundred pesos.",
    ),
    (
        "7095-2024",
        "ordinance",
        "active",
        date(2024, 4, 10),
        None,
        "Sanitary permits for food establishments require a health certificate.",
    ),
    (
        "3623-2010",
        "ordinance",
        "superseded",
        date(2010, 6, 25),
        None,
        "The old sanitary permit rules required an annual inspection fee.",
    ),
    (
        "9001-2019",
        "ordinance",
        "expired",
        date(2019, 8, 11),
        date(2020, 12, 31),
        "A temporary market stall fee holiday applies to all vendors.",
    ),
    (
        "9002-2026",
        "ordinance",
        "active",
        date(2026, 12, 1),
        None,
        "The digital services charter establishes an online permit portal.",
    ),
    (
        "9004-2021",
        "resolution",
        "active",
        date(2021, 1, 1),
        None,
        "A resolution confirming the annual budget calendar for the city.",
    ),
    (
        "9005-2022",
        "announcement",
        "active",
        date(2022, 1, 1),
        None,
        "A job fair will be held at the city gymnasium for local applicants.",
    ),
    (
        "9006-2018",
        "ordinance",
        "repealed",
        date(2018, 1, 1),
        None,
        "Repealed rules concerning the licensing of pushcart vendors.",
    ),
]


@dataclass(frozen=True)
class RetrieverCase:
    """How to build a retriever, and how to phrase a query it can match.

    The contract is universal; the *phrasing* cannot be. A reference retriever
    matches an ordinance number and nothing else — asking it for "sanitary
    permit" is not a contract violation, it is the wrong question. So each
    implementation supplies its own way of asking about a known document, and
    every assertion below stays identical across all three.
    """

    name: str
    build: Callable[[Any], Any]
    #: How to ask about the document with this reference number.
    query_for: Callable[[str, str], str]
    #: A query expected to match broadly across the corpus.
    broad: str
    #: The §3 doc_type this retriever's results carry, and a query that finds
    #: one. Every catalog row is a "service"; documents are their own types.
    doc_type: str = "resolution"
    filter_ref: str = "9004-2021"
    filter_prose: str = "budget calendar resolution"


#: Grows each phase. **This list is the entire cost of onboarding a retriever.**
#: Phase 2 added keyword and reference; not one assertion below changed.
RETRIEVER_IMPLEMENTATIONS = [
    RetrieverCase(
        name="vector",
        build=lambda session: PgVectorRetriever(session),
        query_for=lambda ref, prose: prose,
        broad="permit fee ordinance city",
    ),
    RetrieverCase(
        name="keyword",
        build=lambda session: PgKeywordRetriever(session),
        query_for=lambda ref, prose: prose,
        broad="permit fee ordinance city rules vendors budget job",
    ),
    RetrieverCase(
        name="catalog",
        build=lambda session: PgCatalogRetriever(session),
        # The catalog holds services, not ordinances; its corpus is seeded
        # alongside the documents so the same temporal assertions apply.
        query_for=lambda ref, prose: prose,
        # Singular *and* plural: the `simple` config matches tokens exactly and
        # does not stem, which is the whole point of using it for Filipino —
        # so "vendors" does not find "vendor".
        broad="permit fee service city stall vendor vendors charter registration",
        doc_type="service",
        filter_ref="6815-2023",
        filter_prose="meat establishment registration",
    ),
    RetrieverCase(
        name="reference",
        build=lambda session: PgReferenceRetriever(session),
        query_for=lambda ref, prose: f"what does Ordinance No. {ref} say",
        broad=" ".join(f"Ordinance No. {ref}" for ref, *_ in CORPUS_SPEC),
    ),
]


#: Catalog rows mirroring the document corpus, so the shared temporal
#: assertions mean the same thing for the catalog as for the documents. Keyed by
#: the reference number of the document they parallel.
CATALOG_SPEC = [
    (
        "6815-2023",
        "active",
        None,
        "Meat establishment registration Office of the City Veterinarian permit fee",
    ),
    (
        "3623-2010",
        "superseded",
        date(2011, 1, 1),
        "Old sanitary permit annual inspection fee City Health Office",
    ),
    (
        "9001-2019",
        "expired",
        date(2020, 12, 31),
        "Temporary market stall fee holiday for registered vendors",
    ),
    (
        "9002-2026",
        "active",
        None,
        "Digital services charter online permit portal City Administrator",
    ),
    ("9006-2018", "repealed", date(2019, 1, 1), "Pushcart vendor licensing repealed rules"),
]


@pytest.fixture(scope="module")
def embedder() -> DeterministicEmbedding:
    return DeterministicEmbedding(dim=EMBED_DIM)


@pytest.fixture
def seeded_corpus(db_session, embedder):
    """Eight documents spanning every status and temporal branch.

    Seeded through the ORM rather than raw SQL so a schema change surfaces here
    rather than as a confusing runtime error (§5.3).
    """
    created = []
    for index, (ref, doc_type, status, effective, expiry, body) in enumerate(CORPUS_SPEC, 1):
        document = db.Document(
            title=f"Ordinance {ref}",
            source_filename=f"{ref}.json",
            content_hash=f"hash-{ref}",
            mime_type="application/json",
            doc_type=doc_type,
            status=status,
            effective_date=effective,
            expiry_date=expiry,
            reference_no=ref,
            metadata_source="pipeline",
            raw_text=body,
        )
        db_session.add(document)
        db_session.flush()

        section = db.Section(
            document_id=document.id,
            heading=f"Section {index}",
            heading_path=f"Section {index}",
            ordinal=0,
            depth=0,
            char_start=0,
            char_end=len(body),
            text=body,
        )
        db_session.add(section)
        db_session.flush()

        db_session.add(
            db.Chunk(
                document_id=document.id,
                section_id=section.id,
                ordinal=0,
                text=body,
                token_count=len(body.split()),
                char_start=0,
                char_end=len(body),
                embedding=embedder.embed_one(body),
                embed_model=embedder.model,
            )
        )
        created.append(document)

    # One catalog dataset alongside the documents, so `catalog` has something to
    # retrieve under the same contract.
    dataset = db.CatalogDataset(name="Services", source_file="services.csv", row_count=0)
    db_session.add(dataset)
    db_session.flush()
    for order, key in enumerate(("name", "office", "fee")):
        db_session.add(
            db.CatalogField(
                dataset_id=dataset.id,
                source_column=key.title(),
                field_key=key,
                label=key.title(),
                data_type="text",
                semantic_role=key,
                searchable=True,
                display_order=order,
            )
        )
    for ref, status, valid_until, text in CATALOG_SPEC:
        db_session.add(
            db.CatalogRow(
                dataset_id=dataset.id,
                data={"name": text.split()[0], "reference_no": ref, "office": "City Hall"},
                search_text=text,
                valid_from=date(2015, 1, 1) if ref != "9002-2026" else date(2026, 12, 1),
                valid_until=valid_until,
                active=status == "active",
            )
        )
    dataset.row_count = len(CATALOG_SPEC)
    db_session.flush()
    return created


@pytest.fixture(params=RETRIEVER_IMPLEMENTATIONS, ids=lambda c: c.name)
def case(request) -> RetrieverCase:
    return request.param


@pytest.fixture
def retriever(case, db_session, seeded_corpus):
    return case.build(db_session)


def make_query(text: str = "business permit fee", *, embedder=None, **kwargs) -> RetrievalQuery:
    embedder = embedder or DeterministicEmbedding(dim=EMBED_DIM)
    return RetrievalQuery(
        text=text,
        embedding=embedder.embed_one(text) if text.strip() else None,
        terms=text.split(),
        as_of=kwargs.pop("as_of", AS_OF),
        **kwargs,
    )


def refs(result) -> list[str]:
    """Reference numbers, however this retriever carries them.

    Documents put it in metadata directly; catalog rows carry it inside `data`,
    because a catalog row's identity is its row, not an ordinance number.
    """
    out = []
    for c in result.candidates:
        ref = c.metadata.get("reference_no")
        if ref is None:
            ref = (c.metadata.get("data") or {}).get("reference_no")
        out.append(ref)
    return out


# --------------------------------------------------------------------------- #
# The contract
# --------------------------------------------------------------------------- #


class TestRetrieverContract:
    def test_respects_limit(self, retriever, embedder):
        assert len(retriever.retrieve(make_query(embedder=embedder), limit=3).candidates) <= 3

    def test_scores_non_increasing(self, retriever, embedder):
        scores = [c.score for c in retriever.retrieve(make_query(embedder=embedder), 10).candidates]
        assert scores == sorted(scores, reverse=True)

    def test_ranks_contiguous_from_one(self, retriever, embedder):
        result = retriever.retrieve(make_query(embedder=embedder), 10)
        assert [c.rank for c in result.candidates] == list(range(1, len(result.candidates) + 1))

    def test_no_duplicate_ids(self, retriever, embedder):
        result = retriever.retrieve(make_query(embedder=embedder), 10)
        identities = [c.identity for c in result.candidates]
        assert len(identities) == len(set(identities))

    @pytest.mark.parametrize("text", ["", "   ", "\n\t "])
    def test_empty_query_returns_empty(self, retriever, text):
        result = retriever.retrieve(
            RetrievalQuery(text=text, embedding=None, terms=[], as_of=AS_OF), 10
        )
        assert result.candidates == []

    def test_current_mode_excludes_superseded(self, retriever, case, embedder):
        query = case.query_for("3623-2010", "sanitary permit")
        result = retriever.retrieve(
            make_query(query, embedder=embedder, temporal_mode="current"), 10
        )
        assert "3623-2010" not in refs(result)

    def test_current_mode_excludes_expired(self, retriever, case, embedder):
        query = case.query_for("9001-2019", "market stall fee")
        result = retriever.retrieve(
            make_query(query, embedder=embedder, temporal_mode="current"), 10
        )
        assert "9001-2019" not in refs(result)

    def test_current_mode_excludes_repealed(self, retriever, case, embedder):
        query = case.query_for("9006-2018", "pushcart vendors")
        result = retriever.retrieve(
            make_query(query, embedder=embedder, temporal_mode="current"), 10
        )
        assert "9006-2018" not in refs(result)

    def test_current_mode_excludes_not_yet_effective(self, retriever, embedder):
        result = retriever.retrieve(
            make_query("digital services charter", embedder=embedder, temporal_mode="current"), 10
        )
        assert "9002-2026" not in refs(result)

    def test_any_mode_includes_everything(self, retriever, case, embedder):
        result = retriever.retrieve(
            make_query(case.broad, embedder=embedder, temporal_mode="any"), 50
        )
        found = set(refs(result))
        assert {"3623-2010", "9001-2019", "9006-2018", "9002-2026"} <= found

    def test_historical_mode_includes_lapsed_documents(self, retriever, case, embedder):
        query = case.query_for("3623-2010", "sanitary permit")
        result = retriever.retrieve(
            make_query(query, embedder=embedder, temporal_mode="historical"), 20
        )
        assert "3623-2010" in refs(result)

    def test_doc_type_filter_respected(self, retriever, case, embedder):
        query = case.query_for(case.filter_ref, case.filter_prose)
        result = retriever.retrieve(
            make_query(query, embedder=embedder, doc_types=[case.doc_type]), 10
        )
        assert result.candidates
        assert all(c.metadata["doc_type"] == case.doc_type for c in result.candidates)

    def test_doc_type_filter_can_return_nothing(self, retriever, case, embedder):
        query = case.query_for("6815-2023", "permit")
        result = retriever.retrieve(make_query(query, embedder=embedder, doc_types=["report"]), 10)
        assert result.candidates == []

    def test_deterministic_across_calls(self, retriever, case, embedder):
        query = make_query(case.broad, embedder=embedder)
        first = [c.identity for c in retriever.retrieve(query, 10).candidates]
        second = [c.identity for c in retriever.retrieve(query, 10).candidates]
        assert first == second

    def test_name_matches_ranked_list(self, retriever, embedder):
        assert retriever.retrieve(make_query(embedder=embedder), 5).retriever == retriever.name

    def test_took_ms_is_recorded(self, retriever, embedder):
        assert retriever.retrieve(make_query(embedder=embedder), 5).took_ms >= 0

    def test_a_zero_limit_returns_nothing(self, retriever, embedder):
        assert retriever.retrieve(make_query(embedder=embedder), 0).candidates == []


class TestVectorRetrieverSpecifics:
    """Implementation-specific behaviour, alongside the shared contract."""

    def test_the_most_similar_chunk_ranks_first(self, db_session, seeded_corpus, embedder):
        """DeterministicEmbedding gives real lexical similarity, so this is meaningful."""
        retriever = PgVectorRetriever(db_session)
        result = retriever.retrieve(make_query("business permit fee", embedder=embedder), 5)
        assert refs(result)[0] == "6815-2023"

    def test_cosine_similarity_is_reported_not_distance(self, db_session, seeded_corpus, embedder):
        retriever = PgVectorRetriever(db_session)
        result = retriever.retrieve(make_query("business permit fee", embedder=embedder), 5)
        top = result.candidates[0]
        assert top.score == pytest.approx(1.0 - top.metadata["distance"])
        assert 0.0 <= top.score <= 1.0

    def test_ef_search_is_applied(self, db_session, seeded_corpus, embedder):
        retriever = PgVectorRetriever(db_session, ef_search=250)
        assert retriever.retrieve(make_query(embedder=embedder), 5).candidates

    def test_metadata_carries_what_assembly_needs(self, db_session, seeded_corpus, embedder):
        retriever = PgVectorRetriever(db_session)
        candidate = retriever.retrieve(make_query(embedder=embedder), 1).candidates[0]
        for key in ("title", "reference_no", "status", "doc_type", "heading_path"):
            assert key in candidate.metadata

    def test_a_reference_no_filter_narrows_to_one_document(
        self, db_session, seeded_corpus, embedder
    ):
        retriever = PgVectorRetriever(db_session)
        result = retriever.retrieve(
            make_query("permit", embedder=embedder, reference_no="7095-2024"), 10
        )
        assert refs(result) == ["7095-2024"]

    def test_chunks_without_an_embedding_are_skipped(self, db_session, seeded_corpus, embedder):
        document = seeded_corpus[0]
        section = db_session.scalars(
            select(db.Section).where(db.Section.document_id == document.id)
        ).first()
        db_session.add(
            db.Chunk(
                document_id=document.id,
                section_id=section.id,
                ordinal=99,
                text="unembedded",
                token_count=1,
                char_start=0,
                char_end=11,
                embedding=None,
                embed_model="none",
            )
        )
        db_session.flush()
        retriever = PgVectorRetriever(db_session)
        result = retriever.retrieve(make_query("unembedded", embedder=embedder), 20)
        assert all(c.text != "unembedded" for c in result.candidates)
