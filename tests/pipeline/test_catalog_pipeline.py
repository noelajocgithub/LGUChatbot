"""Catalog wiring (§9.4) — including the one structural guard the spec singles out.

§9.4: "This is the one structural property of the pipeline most likely to be
quietly broken by a later refactor, so it gets an explicit guard."
"""

from __future__ import annotations

import json
from datetime import date

import pytest

from app.adapters.postgres import models as db
from app.adapters.postgres.catalog_retriever import PgCatalogRetriever
from app.adapters.postgres.keyword_retriever import PgKeywordRetriever
from app.adapters.postgres.repositories import ChunkRepo, SectionRepo
from app.adapters.postgres.vector_retriever import PgVectorRetriever
from app.services.query_service import QueryService, SectionLoader
from app.testing.fakes import DeterministicEmbedding, IdentityReranker, ScriptedChat

TODAY = date(2026, 3, 1)

DOC_TEXT = (
    "Section 12. FEES. The business permit fee for a new establishment shall be "
    "five hundred pesos payable to the Business Permits and Licensing Office."
)

SERVICES = [
    # (name, office, fee, valid_from, valid_until, active)
    (
        "New Business Permit",
        "Business Permits and Licensing Office",
        "PHP 1,200.00",
        date(2025, 1, 1),
        None,
        True,
    ),
    ("Sanitary Permit", "City Health Office", "PHP 350.00", date(2024, 4, 10), None, True),
    (
        "COVID-19 Certificate Reprint",
        "City Health Office",
        "Free",
        date(2021, 6, 1),
        date(2023, 12, 31),
        False,
    ),
]


def router_reply(**overrides) -> str:
    return json.dumps(
        {
            "intent": "service_inquiry",
            "doc_types": [],
            "as_of_date": "2026-03-01",
            "temporal_mode": "current",
            "date_range": {"from": None, "to": None},
            "needs_documents": True,
            "needs_catalog": True,
            "catalog_filters": {},
            "search_terms": ["business", "permit"],
            "rewritten_query": "business permit fee",
            **overrides,
        }
    )


@pytest.fixture
def embedder():
    return DeterministicEmbedding(dim=64)


@pytest.fixture
def seeded(db_session, embedder):
    document = db.Document(
        title="Ordinance 6815-2023",
        source_filename="a.json",
        content_hash="cat-1",
        mime_type="application/json",
        doc_type="ordinance",
        status="active",
        reference_no="6815-2023",
        metadata_source="pipeline",
        raw_text=DOC_TEXT,
    )
    db_session.add(document)
    db_session.flush()
    section = db.Section(
        document_id=document.id,
        heading="Section 12",
        heading_path="Section 12",
        ordinal=0,
        depth=0,
        char_start=0,
        char_end=len(DOC_TEXT),
        text=DOC_TEXT,
    )
    db_session.add(section)
    db_session.flush()
    db_session.add(
        db.Chunk(
            document_id=document.id,
            section_id=section.id,
            ordinal=0,
            text=DOC_TEXT,
            token_count=len(DOC_TEXT.split()),
            char_start=0,
            char_end=len(DOC_TEXT),
            embedding=embedder.embed_one(DOC_TEXT),
            embed_model=embedder.model,
        )
    )

    dataset = db.CatalogDataset(
        name="Citizen's Charter", source_file="services.csv", row_count=len(SERVICES)
    )
    db_session.add(dataset)
    db_session.flush()
    for order, (key, role) in enumerate([("name", "name"), ("office", "office"), ("fee", "fee")]):
        db_session.add(
            db.CatalogField(
                dataset_id=dataset.id,
                source_column=key.title(),
                field_key=key,
                label=key.title(),
                data_type="money" if role == "fee" else "text",
                semantic_role=role,
                searchable=role != "fee",
                display_order=order,
            )
        )
    for name, office, fee, valid_from, valid_until, active in SERVICES:
        db_session.add(
            db.CatalogRow(
                dataset_id=dataset.id,
                data={"name": name, "office": office, "fee": fee},
                search_text=f"{name} {office}",
                valid_from=valid_from,
                valid_until=valid_until,
                active=active,
            )
        )
    db_session.flush()
    return dataset


def build(db_session, embedder, *, router=None, chat=None, with_catalog=True):
    return QueryService(
        embedding=embedder,
        chat=chat or ScriptedChat([("Sources:", json.dumps({"claims": []}))]),
        router_chat=router or ScriptedChat([("You classify questions", router_reply())]),
        reranker=IdentityReranker(),
        retrievers=[PgVectorRetriever(db_session), PgKeywordRetriever(db_session)],
        catalog_retriever=PgCatalogRetriever(db_session) if with_catalog else None,
        section_loader=SectionLoader(SectionRepo(db_session), ChunkRepo(db_session)),
        lgu_name="City of Butuan",
        config={"vector_top_n": 50, "keyword_top_n": 50, "catalog_top_n": 5, "rerank_top_k": 5},
    )


class TestCatalogBypassesFusion:
    """§9.4's named guard."""

    def test_catalog_bypasses_fusion(self, db_session, seeded, embedder):
        """The exact assertion §9.4 specifies.

        Fusion's input lists must contain no catalog candidate, and catalog rows
        must nonetheless appear in the assembly output.
        """
        result = build(db_session, embedder).answer("how do I get a business permit", today=TODAY)
        fusion = result.trace.stage("fusion")
        assert fusion is not None
        assert all(c.get("source_kind", "chunk") != "catalog" for c in fusion.output), (
            "a catalog row reached fusion"
        )
        assert not any(c.get("catalog_row_id") for c in fusion.output)

        labels = [s["label"] for s in result.trace.stage("assembly").output["sources"]]
        assert any(label.startswith("C") for label in labels), "catalog rows did not reach assembly"

    def test_the_trace_can_actually_express_a_catalog_row(self, db_session, seeded, embedder):
        """Keeps the guard above from passing vacuously.

        ``test_catalog_bypasses_fusion`` looks for ``source_kind`` and
        ``catalog_row_id`` in the trace output. For a while the trace summary
        emitted neither, so ``.get("source_kind", "chunk")`` returned the safe
        default for every candidate and the assertion could not have failed —
        including if a catalog row *had* reached fusion.

        So: prove the keys exist on the stage where catalog rows do appear. If
        the summary stops carrying them, this fails and the bypass guard is not
        left quietly asserting nothing.
        """
        result = build(db_session, embedder).answer("business permit", today=TODAY)
        rows = result.trace.stage("catalog").output
        assert rows, "the fixture must produce at least one catalog row for this to prove anything"
        assert all(r["source_kind"] == "catalog" for r in rows)
        assert all(r["catalog_row_id"] is not None for r in rows)

    def test_no_catalog_row_reaches_rerank(self, db_session, seeded, embedder):
        """A cross-encoder must not be asked to judge a table row as prose."""
        result = build(db_session, embedder).answer("business permit", today=TODAY)
        rerank = result.trace.stage("rerank")
        assert not any(c.get("catalog_row_id") for c in rerank.output)

    def test_the_catalog_stage_says_it_bypasses(self, db_session, seeded, embedder):
        result = build(db_session, embedder).answer("business permit", today=TODAY)
        assert any("bypasses fusion" in n for n in result.trace.stage("catalog").notes)

    def test_the_catalog_retriever_is_not_in_the_fusion_retriever_list(self, db_session, embedder):
        """Structural: it is held in its own attribute, not among `retrievers`."""
        service = build(db_session, embedder)
        assert all(r.name != "catalog" for r in service.retrievers)
        assert service.catalog_retriever is not None


class TestCatalogLabels:
    def test_catalog_rows_get_c_labels_and_chunks_keep_s(self, db_session, seeded, embedder):
        result = build(db_session, embedder).answer("business permit", today=TODAY)
        labels = [s.label for s in result.sources]
        assert any(label.startswith("S") for label in labels)
        assert any(label.startswith("C") for label in labels)

    def test_c_labels_are_numbered_independently_from_one(self, db_session, seeded, embedder):
        result = build(db_session, embedder).answer("business permit", today=TODAY)
        catalog_labels = [s.label for s in result.sources if s.label.startswith("C")]
        assert catalog_labels == [f"C{i}" for i in range(1, len(catalog_labels) + 1)]

    def test_the_row_data_reaches_the_source_for_card_rendering(self, db_session, seeded, embedder):
        """§9.4: structured data deserves structured presentation."""
        result = build(db_session, embedder).answer("business permit", today=TODAY)
        catalog = [s for s in result.sources if s.source_kind == "catalog"]
        assert catalog
        assert catalog[0].data.get("fee")
        assert catalog[0].data.get("office")


class TestRouterControlsTheCatalog:
    def test_needs_catalog_false_skips_it_entirely(self, db_session, seeded, embedder):
        # `intent` must be a non-service one. A `service_inquiry` that declines
        # the catalogue is a contradiction the router layer now resolves in
        # favour of running it, so asking for that combination here would be
        # asserting the bug rather than the behaviour.
        router = ScriptedChat(
            [
                (
                    "You classify questions",
                    router_reply(intent="factual_lookup", needs_catalog=False),
                )
            ]
        )
        result = build(db_session, embedder, router=router).answer("permit", today=TODAY)
        assert result.trace.stage("catalog") is None
        assert all(s.source_kind == "chunk" for s in result.sources)

    def test_a_service_intent_overrules_a_false_catalog_flag(self, db_session, seeded, embedder):
        """The contradiction llama3.1:8b actually produces."""
        router = ScriptedChat(
            [
                (
                    "You classify questions",
                    router_reply(intent="service_inquiry", needs_catalog=False),
                )
            ]
        )
        result = build(db_session, embedder, router=router).answer("permit", today=TODAY)
        assert result.trace.stage("catalog") is not None
        assert any("needs_catalog forced true" in n for n in result.trace.stage("router").notes)

    def test_no_catalog_retriever_configured_is_safe(self, db_session, seeded, embedder):
        result = build(db_session, embedder, with_catalog=False).answer("permit", today=TODAY)
        assert result.trace.stage("catalog") is None
        assert result.answer

    def test_a_router_office_filter_narrows_the_catalog(self, db_session, seeded, embedder):
        router = ScriptedChat(
            [
                (
                    "You classify questions",
                    router_reply(
                        search_terms=["permit"], catalog_filters={"office": "City Health Office"}
                    ),
                )
            ]
        )
        result = build(db_session, embedder, router=router).answer("permit", today=TODAY)
        rows = result.trace.stage("catalog").output
        assert rows
        assert all(c["reference_no"] is None for c in rows)  # catalog rows have none
        names = [s.data["office"] for s in result.sources if s.source_kind == "catalog"]
        assert names and all(o == "City Health Office" for o in names)


class TestCatalogTemporalRules:
    def test_a_lapsed_row_never_returns_as_current(self, db_session, seeded, embedder):
        """§9.3: past `valid_until` must not surface in current mode."""
        router = ScriptedChat(
            [("You classify questions", router_reply(search_terms=["covid", "certificate"]))]
        )
        result = build(db_session, embedder, router=router).answer(
            "covid certificate reprint", today=TODAY
        )
        catalog = [s for s in result.sources if s.source_kind == "catalog"]
        assert all("COVID" not in (s.data.get("name") or "") for s in catalog)

    def test_historical_mode_can_see_it(self, db_session, seeded, embedder):
        router = ScriptedChat(
            [
                (
                    "You classify questions",
                    router_reply(temporal_mode="historical", search_terms=["covid", "certificate"]),
                )
            ]
        )
        result = build(db_session, embedder, router=router).answer(
            "what was the covid certificate service", today=TODAY
        )
        rows = result.trace.stage("catalog").output
        assert rows, "historical mode should surface the lapsed row"


class TestGuessedFiltersDoNotSilenceTheCatalog:
    """A router-guessed predicate that matches nothing must not read as "no such service".

    Observed against the real corpus: the router proposed
    `{"category": "business permit"}` when the actual categories are "Business"
    and "Health". Nine rows matched the text query; the predicate returned zero.
    """

    def test_an_unmatchable_filter_is_dropped_and_the_query_rerun(
        self, db_session, seeded, embedder
    ):
        router = ScriptedChat(
            [
                (
                    "You classify questions",
                    router_reply(catalog_filters={"category": "no such category"}),
                )
            ]
        )
        result = build(db_session, embedder, router=router).answer("business permit", today=TODAY)
        assert result.trace.stage("catalog").output, "the guessed filter silenced the catalog"

    def test_the_relaxation_is_recorded_on_the_candidate(self, db_session, seeded, embedder):
        from app.adapters.postgres.catalog_retriever import PgCatalogRetriever
        from app.ports.retriever import RetrievalQuery

        result = PgCatalogRetriever(db_session).retrieve(
            RetrievalQuery(
                text="business permit",
                terms=["business", "permit"],
                as_of=TODAY,
                filters={"catalog": {"office": "Nonexistent Office"}},
            ),
            5,
        )
        assert result.candidates
        assert result.candidates[0].metadata.get("filters_relaxed")

    def test_a_filter_that_does_match_is_still_applied(self, db_session, seeded, embedder):
        """Relaxation must not make every filter meaningless."""
        from app.adapters.postgres.catalog_retriever import PgCatalogRetriever
        from app.ports.retriever import RetrievalQuery

        result = PgCatalogRetriever(db_session).retrieve(
            RetrievalQuery(
                text="permit",
                terms=["permit"],
                as_of=TODAY,
                filters={"catalog": {"office": "City Health Office"}},
            ),
            5,
        )
        assert result.candidates
        assert all(c.metadata["data"]["office"] == "City Health Office" for c in result.candidates)
        assert not any(c.metadata.get("filters_relaxed") for c in result.candidates)

    def test_a_genuinely_absent_service_still_returns_nothing(self, db_session, seeded, embedder):
        from app.adapters.postgres.catalog_retriever import PgCatalogRetriever
        from app.ports.retriever import RetrievalQuery

        # No lexical overlap at all: "licensing" would have matched "Business
        # Permits and Licensing Office" by trigram, correctly.
        result = PgCatalogRetriever(db_session).retrieve(
            RetrievalQuery(text="helicopter aerodrome", terms=["helicopter"], as_of=TODAY), 5
        )
        assert result.candidates == []
