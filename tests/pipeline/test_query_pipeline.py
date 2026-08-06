"""L3: the full query flow against fakes, asserting on the Trace (§4.5, §5.1).

No test here calls Ollama or HuggingFace. `DeterministicEmbedding` gives real
lexical similarity, so ranking assertions are meaningful, and `ScriptedChat`
raises on an unmatched prompt so a broken prompt cannot pass silently.
"""

from __future__ import annotations

import json
from datetime import date

import pytest

from app.adapters.postgres import models as db
from app.adapters.postgres.repositories import ChunkRepo, SectionRepo
from app.adapters.postgres.vector_retriever import PgVectorRetriever
from app.services.query_service import QueryService, SectionLoader
from app.testing.fakes import DeterministicEmbedding, IdentityReranker, ScriptedChat

TODAY = date(2026, 3, 1)
EMBED_DIM = 64

PERMIT_TEXT = (
    "Section 12. FEES. The business permit fee for a new establishment shall be "
    "five hundred pesos payable upon application to the Business Permits and "
    "Licensing Office."
)
SANITATION_TEXT = (
    "Section 5. SANITARY PERMIT. Every food establishment shall secure a "
    "sanitary permit from the City Health Office before commencing operations."
)
OLD_SANITATION_TEXT = (
    "Section 5. SANITARY PERMIT. The former rules required an annual inspection "
    "fee of two hundred pesos for every food establishment in the city."
)

CORPUS = [
    ("6815-2023", "active", PERMIT_TEXT, date(2023, 2, 3)),
    ("7095-2024", "active", SANITATION_TEXT, date(2024, 4, 10)),
    ("3623-2010", "superseded", OLD_SANITATION_TEXT, date(2010, 6, 25)),
]

ROUTER_REPLY = json.dumps(
    {
        "intent": "factual_lookup",
        "doc_types": [],
        "as_of_date": "2026-03-01",
        "temporal_mode": "current",
        "date_range": {"from": None, "to": None},
        "needs_documents": True,
        "needs_catalog": False,
        "search_terms": ["business", "permit", "fee"],
        "rewritten_query": "business permit fee",
    }
)

ANSWER_REPLY = json.dumps(
    {
        "claims": [
            {
                "text": "The business permit fee for a new establishment shall be "
                "five hundred pesos.",
                "sources": ["S1"],
            }
        ],
        "unsupported_note": None,
    }
)


@pytest.fixture
def embedder():
    return DeterministicEmbedding(dim=EMBED_DIM)


@pytest.fixture
def corpus(db_session, embedder):
    for ref, status, body, effective in CORPUS:
        document = db.Document(
            title=f"Ordinance {ref}",
            source_filename=f"{ref}.json",
            content_hash=f"h-{ref}",
            mime_type="application/json",
            doc_type="ordinance",
            status=status,
            effective_date=effective,
            reference_no=ref,
            metadata_source="pipeline",
            raw_text=body,
        )
        db_session.add(document)
        db_session.flush()
        section = db.Section(
            document_id=document.id,
            heading="Section 12",
            heading_path="CHAPTER I > Section 12",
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
    db_session.flush()


def build_service(db_session, embedder, *, chat=None, router=None, reranker=None):
    chat = chat or ScriptedChat([("Sources:", ANSWER_REPLY)], model="fake-chat")
    router = router or ScriptedChat([("You classify questions", ROUTER_REPLY)])
    return QueryService(
        embedding=embedder,
        chat=chat,
        router_chat=router,
        reranker=reranker or IdentityReranker(),
        retrievers=[PgVectorRetriever(db_session)],
        section_loader=SectionLoader(SectionRepo(db_session), ChunkRepo(db_session)),
        lgu_name="City of Butuan",
        config={"vector_top_n": 50, "rerank_top_k": 8},
    )


class TestHappyPath:
    def test_the_answer_quotes_the_ordinance(self, db_session, corpus, embedder):
        service = build_service(db_session, embedder)
        result = service.answer("how much is a business permit", today=TODAY)
        assert "five hundred pesos" in result.answer

    def test_every_stage_appears_in_the_trace(self, db_session, corpus, embedder):
        result = build_service(db_session, embedder).answer("business permit fee", today=TODAY)
        for stage in ("router", "vector", "fusion", "rerank", "assembly", "generate"):
            assert result.trace.stage(stage) is not None, f"{stage} missing from the trace"

    def test_the_trace_reads_as_the_spec_shows(self, db_session, corpus, embedder):
        """§4.5's worked example, as an actual assertion."""
        result = build_service(db_session, embedder).answer("business permit fee", today=TODAY)
        vector = result.trace.stage("vector")
        assert vector is not None
        assert vector.output[0]["reference_no"] == "6815-2023"
        assert "NullReranker active" not in (result.trace.stage("rerank") or {}).notes

    def test_the_top_result_is_the_permit_ordinance(self, db_session, corpus, embedder):
        """DeterministicEmbedding makes this a real ranking assertion."""
        result = build_service(db_session, embedder).answer("business permit fee", today=TODAY)
        assert result.trace.stage("vector").output[0]["reference_no"] == "6815-2023"

    def test_sources_are_stamped_and_returned(self, db_session, corpus, embedder):
        result = build_service(db_session, embedder).answer("business permit fee", today=TODAY)
        assert result.sources
        assert result.sources[0].label == "S1"
        assert result.sources[0].reference_no

    def test_latency_is_recorded_per_stage(self, db_session, corpus, embedder):
        result = build_service(db_session, embedder).answer("business permit fee", today=TODAY)
        assert set(result.trace.latency_ms) >= {"router", "vector", "generate"}

    def test_the_trace_serialises_for_persistence(self, db_session, corpus, embedder):
        result = build_service(db_session, embedder).answer("business permit fee", today=TODAY)
        payload = result.trace.to_dict()
        assert json.dumps(payload)  # must not raise
        assert payload["query_id"]


class TestTemporalCorrectness:
    def test_a_superseded_ordinance_does_not_surface_as_current(self, db_session, corpus, embedder):
        """The system's whole thesis, end to end."""
        router = ScriptedChat(
            [
                (
                    "You classify questions",
                    json.dumps(
                        {
                            **json.loads(ROUTER_REPLY),
                            "search_terms": ["sanitary", "permit"],
                            "rewritten_query": "sanitary permit food establishment",
                        }
                    ),
                )
            ]
        )
        chat = ScriptedChat([("Sources:", json.dumps({"claims": [], "unsupported_note": None}))])
        service = build_service(db_session, embedder, chat=chat, router=router)
        result = service.answer("do I need a sanitary permit", today=TODAY)
        refs = [c["reference_no"] for c in result.trace.stage("vector").output]
        assert "7095-2024" in refs
        assert "3623-2010" not in refs

    def test_historical_mode_surfaces_the_superseded_one(self, db_session, corpus, embedder):
        router = ScriptedChat(
            [
                (
                    "You classify questions",
                    json.dumps(
                        {
                            **json.loads(ROUTER_REPLY),
                            "temporal_mode": "historical",
                            "search_terms": ["sanitary", "permit"],
                            "rewritten_query": "sanitary permit annual inspection fee",
                        }
                    ),
                )
            ]
        )
        chat = ScriptedChat([("Sources:", json.dumps({"claims": [], "unsupported_note": None}))])
        service = build_service(db_session, embedder, chat=chat, router=router)
        result = service.answer("what did the old sanitation code say", today=TODAY)
        refs = [c["reference_no"] for c in result.trace.stage("vector").output]
        assert "3623-2010" in refs


class TestRouterFallback:
    def test_invalid_router_json_does_not_break_chat(self, db_session, corpus, embedder):
        """§7.5: fed invalid JSON, the pipeline still answers."""
        router = ScriptedChat([("You classify questions", "I think you want permits!")])
        service = build_service(db_session, embedder, router=router)
        result = service.answer("how much is a business permit", today=TODAY)
        assert result.answer
        assert result.decision.fallback

    def test_the_fallback_is_visible_in_the_trace(self, db_session, corpus, embedder):
        router = ScriptedChat([("You classify questions", "not json")])
        service = build_service(db_session, embedder, router=router)
        result = service.answer("business permit", today=TODAY)
        assert "router fallback fired" in result.trace.stage("router").notes

    def test_a_router_exception_is_survivable(self, db_session, corpus, embedder):
        class Exploding:
            model = "boom"

            def complete(self, *a, **k):
                raise RuntimeError("router process died")

        service = build_service(db_session, embedder, router=Exploding())
        result = service.answer("business permit fee", today=TODAY)
        assert result.answer
        assert result.decision.fallback


class TestOutOfScope:
    def test_out_of_scope_short_circuits_before_retrieval(self, db_session, corpus, embedder):
        router = ScriptedChat(
            [
                (
                    "You classify questions",
                    json.dumps({**json.loads(ROUTER_REPLY), "intent": "out_of_scope"}),
                )
            ]
        )
        service = build_service(db_session, embedder, router=router)
        result = service.answer("what is the capital of France", today=TODAY)
        assert "City of Butuan" in result.answer
        assert result.trace.stage("vector") is None, "retrieval must not run"


class TestCitationGuard:
    def test_a_hallucinated_source_id_is_dropped(self, db_session, corpus, embedder):
        chat = ScriptedChat(
            [
                (
                    "Sources:",
                    json.dumps(
                        {"claims": [{"text": "The fee is five hundred pesos.", "sources": ["S99"]}]}
                    ),
                )
            ]
        )
        service = build_service(db_session, embedder, chat=chat)
        result = service.answer("business permit fee", today=TODAY)
        assert result.guard_result.dropped
        assert result.dropped_claims[0]["reason"] == "unknown_source"

    def test_all_claims_dropped_yields_the_no_answer_response(self, db_session, corpus, embedder):
        """§7.8: never an empty answer."""
        chat = ScriptedChat(
            [
                (
                    "Sources:",
                    json.dumps(
                        {
                            "claims": [
                                {"text": "The mayor owns eleven helicopters.", "sources": ["S1"]}
                            ]
                        }
                    ),
                )
            ]
        )
        service = build_service(db_session, embedder, chat=chat)
        result = service.answer("business permit fee", today=TODAY)
        assert result.answer.strip()
        assert "could not find" in result.answer
        assert "closest documents retrieved" in result.answer

    def test_a_generator_failure_still_produces_an_answer(self, db_session, corpus, embedder):
        class Exploding:
            model = "boom"

            def complete(self, *a, **k):
                raise RuntimeError("model crashed")

        service = build_service(db_session, embedder, chat=Exploding())
        result = service.answer("business permit fee", today=TODAY)
        assert result.answer.strip()
        assert any("generation error" in n for n in result.trace.stage("generate").notes)

    def test_drops_are_recorded_for_query_runs(self, db_session, corpus, embedder):
        chat = ScriptedChat(
            [("Sources:", json.dumps({"claims": [{"text": "Invented.", "sources": []}]}))]
        )
        service = build_service(db_session, embedder, chat=chat)
        result = service.answer("business permit fee", today=TODAY)
        assert result.dropped_claims[0]["reason"] == "no_sources"


class TestRerankStage:
    def test_the_reranker_name_reaches_the_trace(self, db_session, corpus, embedder):
        result = build_service(db_session, embedder).answer("business permit fee", today=TODAY)
        assert "reranker" in result.trace.stage("rerank").input_summary

    def test_the_null_reranker_is_flagged_loudly(self, db_session, corpus, embedder):
        from app.adapters.rerank.cross_encoder import NullReranker

        service = build_service(db_session, embedder, reranker=NullReranker("test"))
        result = service.answer("business permit fee", today=TODAY)
        assert "NullReranker active" in result.trace.stage("rerank").notes

    def test_rerank_respects_top_k(self, db_session, corpus, embedder):
        service = build_service(db_session, embedder)
        service.config["rerank_top_k"] = 1
        result = service.answer("business permit fee", today=TODAY)
        assert len(result.trace.stage("rerank").output) == 1


class TestFusionStage:
    def test_a_single_contributing_list_is_labelled_degenerate(self, db_session, corpus, embedder):
        """Honest labelling: one list is not fusion, whatever the stage is called."""
        result = build_service(db_session, embedder).answer("business permit fee", today=TODAY)
        assert any("degenerate fusion" in n for n in result.trace.stage("fusion").notes)

    def test_fusion_preserves_the_single_list_order(self, db_session, corpus, embedder):
        result = build_service(db_session, embedder).answer("business permit fee", today=TODAY)
        vector = [c["chunk_id"] for c in result.trace.stage("vector").output]
        fusion = [c["chunk_id"] for c in result.trace.stage("fusion").output]
        assert fusion == vector


class TestQueryRunPersistence:
    """§3 and §7.8: the run powers the inspector and records dropped claims."""

    def test_the_run_is_written(self, db_session, corpus, embedder):
        from app.adapters.postgres.repositories import QueryRunRepo

        service = build_service(db_session, embedder)
        service.query_run_repo = QueryRunRepo(db_session)
        service.answer("business permit fee", today=TODAY)

        from sqlalchemy import select as sa_select

        from app.adapters.postgres import models as db_models

        runs = db_session.scalars(sa_select(db_models.QueryRun)).all()
        assert len(runs) == 1
        assert runs[0].query == "business permit fee"
        assert runs[0].chat_model == "fake-chat"

    def test_the_trace_is_persisted_in_full(self, db_session, corpus, embedder):
        from sqlalchemy import select as sa_select

        from app.adapters.postgres import models as db_models
        from app.adapters.postgres.repositories import QueryRunRepo

        service = build_service(db_session, embedder)
        service.query_run_repo = QueryRunRepo(db_session)
        service.answer("business permit fee", today=TODAY)

        run = db_session.scalars(sa_select(db_models.QueryRun)).one()
        stages = {s["stage"] for s in run.trace["stages"]}
        assert {"router", "vector", "fusion", "rerank", "assembly", "generate"} <= stages
        assert run.latency_ms

    def test_dropped_claims_are_recorded(self, db_session, corpus, embedder):
        from sqlalchemy import select as sa_select

        from app.adapters.postgres import models as db_models
        from app.adapters.postgres.repositories import QueryRunRepo

        chat = ScriptedChat(
            [
                (
                    "Sources:",
                    json.dumps(
                        {"claims": [{"text": "The fee is five hundred pesos.", "sources": ["S99"]}]}
                    ),
                )
            ]
        )
        service = build_service(db_session, embedder, chat=chat)
        service.query_run_repo = QueryRunRepo(db_session)
        service.answer("business permit fee", today=TODAY)

        run = db_session.scalars(sa_select(db_models.QueryRun)).one()
        assert run.dropped_claims
        assert run.dropped_claims[0]["reason"] == "unknown_source"

    def test_persistence_failure_never_loses_the_answer(self, db_session, corpus, embedder):
        class Broken:
            def create(self, **kwargs):
                raise RuntimeError("disk full")

        service = build_service(db_session, embedder)
        service.query_run_repo = Broken()
        result = service.answer("business permit fee", today=TODAY)
        assert "five hundred pesos" in result.answer

    def test_a_run_without_a_repo_still_answers(self, db_session, corpus, embedder):
        """Unit tests run the pipeline with no database at all."""
        service = build_service(db_session, embedder)
        assert service.query_run_repo is None
        assert service.answer("business permit fee", today=TODAY).answer


class TestPerRetrieverLimits:
    def test_each_retriever_gets_its_own_configured_limit(self, db_session, embedder):
        """Phase 2 would otherwise silently ignore keyword_top_n."""
        service = build_service(db_session, embedder)
        service.config.update({"vector_top_n": 50, "keyword_top_n": 25, "catalog_top_n": 5})
        assert service._limit_for("vector") == 50
        assert service._limit_for("keyword") == 25
        assert service._limit_for("catalog") == 5

    def test_an_unknown_retriever_falls_back_to_the_vector_limit(self, db_session, embedder):
        service = build_service(db_session, embedder)
        service.config["vector_top_n"] = 33
        assert service._limit_for("mystery") == 33


class TestZeroResultRecovery:
    """§10: distinguish "nothing matched" from "matched but filtered out".

    The router guesses doc_types from the question. One mis-classified document
    is enough to filter away the only relevant match, which then reads to the
    user as "we have no information" — the most misleading possible answer.
    """

    def _router(self, **overrides):
        return ScriptedChat(
            [("You classify questions", json.dumps({**json.loads(ROUTER_REPLY), **overrides}))]
        )

    def test_an_over_narrow_doc_type_filter_is_retried_without_it(
        self, db_session, corpus, embedder
    ):
        router = self._router(doc_types=["report"])  # nothing in the corpus is a report
        service = build_service(db_session, embedder, router=router)
        result = service.answer("business permit fee", today=TODAY)

        assert result.trace.stage("vector").output == [], "the filtered pass should be empty"
        relaxed = result.trace.stage("vector:relaxed")
        assert relaxed is not None and relaxed.output, "the relaxed pass should recover"

    def test_the_relaxation_is_explained_in_the_trace(self, db_session, corpus, embedder):
        router = self._router(doc_types=["report"])
        service = build_service(db_session, embedder, router=router)
        result = service.answer("business permit fee", today=TODAY)

        note = result.trace.stage("retrieval_relaxed")
        assert note is not None
        assert any("excluded by" in n for n in note.notes)
        assert "doc_types=['report']" in note.input_summary["original_filters"][0]

    def test_a_temporal_exclusion_is_recovered_and_named(self, db_session, corpus, embedder):
        """Everything superseded: current mode finds nothing, historical does."""
        from sqlalchemy import update

        from app.adapters.postgres import models as db_models

        db_session.execute(update(db_models.Document).values(status="superseded"))
        db_session.flush()

        service = build_service(db_session, embedder)
        result = service.answer("business permit fee", today=TODAY)

        note = result.trace.stage("retrieval_relaxed")
        assert note is not None
        assert any("temporal_mode=current" in f for f in note.input_summary["original_filters"])
        assert result.trace.stage("vector:relaxed").output

    def test_a_genuinely_empty_index_is_not_retried_endlessly(self, db_session, embedder):
        """No corpus at all: one relaxed attempt, then an honest no-answer."""
        chat = ScriptedChat([("Sources:", json.dumps({"claims": []}))])
        service = build_service(db_session, embedder, chat=chat)
        result = service.answer("business permit fee", today=TODAY)

        assert result.answer.strip()
        assert "could not find" in result.answer
        assert result.trace.stage("retrieval_relaxed") is None

    def test_results_under_the_original_filters_are_not_relaxed(self, db_session, corpus, embedder):
        service = build_service(db_session, embedder)
        result = service.answer("business permit fee", today=TODAY)
        assert result.trace.stage("retrieval_relaxed") is None
        assert result.trace.stage("vector:relaxed") is None


def build_fused_service(db_session, embedder, *, chat=None, router=None, config=None):
    """Phase 2 wiring: all three retrievers into weighted RRF."""
    from app.adapters.postgres.keyword_retriever import PgKeywordRetriever, PgReferenceRetriever

    return QueryService(
        embedding=embedder,
        chat=chat or ScriptedChat([("Sources:", ANSWER_REPLY)], model="fake-chat"),
        router_chat=router or ScriptedChat([("You classify questions", ROUTER_REPLY)]),
        reranker=IdentityReranker(),
        retrievers=[
            PgVectorRetriever(db_session),
            PgKeywordRetriever(db_session),
            PgReferenceRetriever(db_session),
        ],
        section_loader=SectionLoader(SectionRepo(db_session), ChunkRepo(db_session)),
        lgu_name="City of Butuan",
        config=config or {"vector_top_n": 50, "keyword_top_n": 50, "rerank_top_k": 8},
    )


class TestRealFusion:
    """§8.3: fusion stops being degenerate."""

    def test_all_three_retrievers_appear_in_the_trace(self, db_session, corpus, embedder):
        result = build_fused_service(db_session, embedder).answer(
            "business permit fee", today=TODAY
        )
        for stage in ("vector", "keyword", "reference"):
            assert result.trace.stage(stage) is not None, f"{stage} missing"

    def test_vector_and_keyword_both_contribute(self, db_session, corpus, embedder):
        result = build_fused_service(db_session, embedder).answer(
            "business permit fee", today=TODAY
        )
        assert result.trace.stage("vector").output
        assert result.trace.stage("keyword").output
        assert any("fused" in n for n in result.trace.stage("fusion").notes)

    def test_the_fusion_stage_records_each_input_rank(self, db_session, corpus, embedder):
        """The diagnostic that reveals which retriever is earning its keep."""
        result = build_fused_service(db_session, embedder).answer(
            "business permit fee", today=TODAY
        )
        fused = result.trace.stage("fusion").output
        contributed = [c for c in fused if c.get("fusion_ranks")]
        assert contributed
        multi = [c for c in contributed if len(c["fusion_ranks"]) > 1]
        assert multi, "no candidate was found by more than one retriever"
        assert set(multi[0]["fusion_ranks"]) <= {"vector", "keyword", "reference"}

    def test_reference_stays_silent_without_a_reference_number(self, db_session, corpus, embedder):
        result = build_fused_service(db_session, embedder).answer(
            "business permit fee", today=TODAY
        )
        assert result.trace.stage("reference").output == []

    def test_naming_an_ordinance_activates_the_reference_list(self, db_session, corpus, embedder):
        router = ScriptedChat(
            [
                (
                    "You classify questions",
                    json.dumps(
                        {
                            **json.loads(ROUTER_REPLY),
                            "search_terms": ["6815-2023"],
                            "rewritten_query": "what does Ordinance No. 6815-2023 say",
                        }
                    ),
                )
            ]
        )
        chat = ScriptedChat([("Sources:", json.dumps({"claims": []}))])
        result = build_fused_service(db_session, embedder, chat=chat, router=router).answer(
            "what does Ordinance No. 6815-2023 say", today=TODAY
        )
        reference = result.trace.stage("reference").output
        assert reference, "the reference retriever should have fired"
        assert all(c["reference_no"] == "6815-2023" for c in reference)

    def test_the_named_ordinance_wins_the_fused_ordering(self, db_session, corpus, embedder):
        """§12 gives `reference` weight 1.5 precisely so this holds."""
        router = ScriptedChat(
            [
                (
                    "You classify questions",
                    json.dumps(
                        {
                            **json.loads(ROUTER_REPLY),
                            "search_terms": ["sanitary", "permit"],
                            "rewritten_query": (
                                "what does Ordinance No. 7095-2024 say about sanitary permits"
                            ),
                        }
                    ),
                )
            ]
        )
        chat = ScriptedChat([("Sources:", json.dumps({"claims": []}))])
        result = build_fused_service(db_session, embedder, chat=chat, router=router).answer(
            "what does Ordinance No. 7095-2024 say about sanitary permits", today=TODAY
        )
        assert result.trace.stage("fusion").output[0]["reference_no"] == "7095-2024"

    def test_weights_are_read_from_config(self, db_session, corpus, embedder):
        service = build_fused_service(
            db_session,
            embedder,
            config={
                "vector_top_n": 50,
                "keyword_top_n": 50,
                "rerank_top_k": 8,
                "rrf_weights": {"vector": 0.0, "keyword": 5.0, "reference": 1.5},
                "rrf_k": 60,
            },
        )
        result = service.answer("business permit fee", today=TODAY)
        top = result.trace.stage("fusion").output[0]
        # With vector zeroed, the top slot must be something keyword ranked well.
        assert "keyword" in (top["fusion_ranks"] or {})

    def test_per_retriever_limits_are_honoured(self, db_session, corpus, embedder):
        service = build_fused_service(
            db_session,
            embedder,
            config={"vector_top_n": 1, "keyword_top_n": 3, "rerank_top_k": 8},
        )
        result = service.answer("business permit fee", today=TODAY)
        assert len(result.trace.stage("vector").output) <= 1
        assert len(result.trace.stage("keyword").output) <= 3

    def test_temporal_filtering_holds_across_all_three(self, db_session, corpus, embedder):
        """A superseded document must not slip in via a second retriever."""
        router = ScriptedChat(
            [
                (
                    "You classify questions",
                    json.dumps(
                        {
                            **json.loads(ROUTER_REPLY),
                            "search_terms": ["sanitary", "permit", "3623-2010"],
                            "rewritten_query": "sanitary permit Ordinance No. 3623-2010",
                        }
                    ),
                )
            ]
        )
        chat = ScriptedChat([("Sources:", json.dumps({"claims": []}))])
        result = build_fused_service(db_session, embedder, chat=chat, router=router).answer(
            "sanitary permit rules", today=TODAY
        )
        for stage in ("vector", "keyword", "reference", "fusion"):
            refs = [c["reference_no"] for c in result.trace.stage(stage).output]
            assert "3623-2010" not in refs, f"{stage} leaked a superseded document"


#: A document whose subject appears *only* in its title. Real ordinances look
#: like this: the first chunk is an explanatory note reciting the Local
#: Government Code, and the title is the sole statement of what the thing is.
MEAT_TITLE = "AN ORDINANCE ADOPTING THE MEAT INSPECTION CODE OF BUTUAN CITY, AND FOR OTHER PURPOSES"
MEAT_BODY = (
    "EXPLANATORY NOTE WHEREAS, Section 16 of Republic Act No. 7160, otherwise known as "
    "the Local Government Code of 1991, mandates all local government units to promote "
    "the general welfare of their inhabitants and to enact ordinances which ensure the "
    "effective and efficient delivery of basic services;"
)


class TestAnAnswerDrawnFromTheTitleSurvivesTheGuard:
    """End to end: what the generator is shown is what the guard checks.

    The guard grounded claims against the chunk body while `render_sources`
    hands the model a header — ordinance number, title, status, heading path —
    above that body. So "what does ordinance 6815-2023 cover", whose answer *is*
    the title, produced a correct sentence that the guard could not see support
    for and dropped, leaving the user with "I could not find an answer" about a
    document that was sitting right there.

    Asserted at L3 rather than L1 because the defect was the seam between two
    correct components, and only the full flow exercises that seam.
    """

    @pytest.fixture
    def titled_corpus(self, db_session, embedder):
        document = db.Document(
            title=MEAT_TITLE,
            source_filename="6815-2023.json",
            content_hash="h-meat",
            mime_type="application/json",
            doc_type="ordinance",
            status="active",
            effective_date=date(2023, 2, 3),
            reference_no="6815-2023",
            metadata_source="pipeline",
            raw_text=MEAT_BODY,
        )
        db_session.add(document)
        db_session.flush()
        section = db.Section(
            document_id=document.id,
            heading="Explanatory Note",
            heading_path="Explanatory Note",
            ordinal=0,
            depth=0,
            char_start=0,
            char_end=len(MEAT_BODY),
            text=MEAT_BODY,
        )
        db_session.add(section)
        db_session.flush()
        db_session.add(
            db.Chunk(
                document_id=document.id,
                section_id=section.id,
                ordinal=0,
                text=MEAT_BODY,
                token_count=len(MEAT_BODY.split()),
                char_start=0,
                char_end=len(MEAT_BODY),
                embedding=embedder.embed_one(MEAT_BODY),
                embed_model=embedder.model,
            )
        )
        db_session.flush()

    def _service(self, db_session, embedder, claim_text):
        chat = ScriptedChat(
            [("Sources:", json.dumps({"claims": [{"text": claim_text, "sources": ["S1"]}]}))],
            model="fake-chat",
        )
        router = ScriptedChat(
            [
                (
                    "You classify questions",
                    json.dumps(
                        {
                            **json.loads(ROUTER_REPLY),
                            "search_terms": ["meat", "inspection", "code"],
                            "rewritten_query": "meat inspection code",
                        }
                    ),
                )
            ]
        )
        return build_service(db_session, embedder, chat=chat, router=router)

    def test_the_title_claim_reaches_the_user(self, db_session, titled_corpus, embedder):
        service = self._service(
            db_session,
            embedder,
            "Ordinance No. 6815-2023 covers the Meat Inspection Code of Butuan City.",
        )
        result = service.answer("what does ordinance 6815-2023 cover", today=TODAY)
        assert "could not find" not in result.answer, result.answer
        assert "Meat Inspection Code" in result.answer

    def test_an_invented_figure_is_still_dropped(self, db_session, titled_corpus, embedder):
        """The seam was widened, not the threshold. Hallucinations still go."""
        service = self._service(
            db_session, embedder, "The meat inspection permit costs one thousand pesos."
        )
        result = service.answer("what does ordinance 6815-2023 cover", today=TODAY)
        assert "could not find" in result.answer
        assert result.guard_result.dropped[0].reason.value == "no_text_overlap"
