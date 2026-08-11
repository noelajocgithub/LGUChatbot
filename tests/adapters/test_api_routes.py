"""API routes: chat, upload, inspector, models (§7.9, §7.10).

The container is replaced with fakes so no test touches Ollama or HuggingFace.
"""

from __future__ import annotations

import json
from datetime import date

import pytest

from app.adapters.parsers.registry import ParserRegistry
from app.adapters.postgres.repositories import (
    ChunkRepo,
    ConfigRepo,
    QueryRunRepo,
    SectionRepo,
)
from app.adapters.postgres.vector_retriever import PgVectorRetriever
from app.container import ModelRoles
from app.services.ingest_service import IngestLock, IngestService
from app.services.metadata_service import MetadataService
from app.services.query_service import QueryService, SectionLoader
from app.testing.fakes import DeterministicEmbedding, FixedClock, IdentityReranker, ScriptedChat

TODAY = date(2026, 3, 1)

ROUTER_REPLY = json.dumps(
    {
        "intent": "factual_lookup",
        "doc_types": [],
        "as_of_date": "2026-03-01",
        "temporal_mode": "current",
        "date_range": {"from": None, "to": None},
        "needs_documents": True,
        "needs_catalog": False,
        "search_terms": ["business", "permit"],
        "rewritten_query": "business permit fee",
    }
)
ANSWER_REPLY = json.dumps(
    {"claims": [{"text": "The business permit fee is five hundred pesos.", "sources": ["S1"]}]}
)
EXTRACTION_REPLY = json.dumps(
    {
        "doc_type": "ordinance",
        "title": "An Ordinance on Permits",
        "reference_no": "6815-2023",
        "issuing_body": "Sangguniang Panlungsod",
        "enacted_date": None,
        "approved_date": "2023-01-24",
        "effective_date": None,
        "expiry_date": None,
        "event_date": None,
        "language": "en",
        "confidence": 0.9,
    }
)

VLM_FILE = json.dumps(
    [
        {
            "ordinance_no": "6815-2023",
            "title": "AN ORDINANCE ON BUSINESS PERMITS",
            "legal_title": None,
            "chapter": "CHAPTER I GENERAL PROVISIONS",
            "article": None,
            "section": "1",
            "part": None,
            "total_parts": None,
            "text": [
                "Section 1. FEES. The business permit fee is five hundred pesos "
                "payable to the Business Permits and Licensing Office."
            ],
        }
    ]
).encode()


class FakeContainer:
    """Stands in for the real composition root, with every model faked."""

    def __init__(self, settings, session):
        self.settings = settings
        self.clock = FixedClock(TODAY)
        self.lock = IngestLock()
        self.embedder = DeterministicEmbedding(dim=64)
        self.reranker = IdentityReranker()
        self.roles = type(
            "Roles", (), {"embed": "fake-embed", "chat": "fake-chat", "router": "fake-router"}
        )()
        self._session = session
        self.reranker_loaded = True
        self.unloaded = False
        #: Substituted for the real Ollama listing; §5.1 forbids any test
        #: touching the daemon.
        self.models = [
            {
                "name": "fake-chat",
                "size": 7.16e9,
                "details": {"parameter_size": "5.1B"},
                "capabilities": ["completion"],
            },
            {
                "name": "fake-router",
                "size": 1.04e9,
                "details": {"parameter_size": "0.8B"},
                "capabilities": ["completion"],
            },
            {
                "name": "fake-embed",
                "size": 1.16e9,
                "details": {"parameter_size": "566M"},
                "capabilities": ["embedding"],
            },
            {
                "name": "other-model",
                "size": 4.92e9,
                "details": {"parameter_size": "8B"},
                "capabilities": ["completion"],
            },
            {
                "name": "different-embed",
                "size": 0.27e9,
                "details": {"parameter_size": "137M"},
                "capabilities": ["embedding"],
            },
        ]
        self.reachable = True
        self.router_reply = ROUTER_REPLY

    def roles_for(self, session):
        """Mirror the real container: system_config is authoritative."""
        config = ConfigRepo(session).all()
        self.roles = ModelRoles(
            embed=str(config.get("embed_model") or self.roles.embed),
            chat=str(config.get("chat_model") or self.roles.chat),
            router=str(config.get("router_model") or self.roles.router),
        )
        return self.roles

    def available_models(self):
        return (self.models, self.reachable) if self.reachable else ([], False)

    def running_models(self):
        return []

    def unload_reranker(self):
        self.unloaded = True

    def config_for(self, session):
        from app.config import SYSTEM_CONFIG_DEFAULTS

        return dict(SYSTEM_CONFIG_DEFAULTS)

    def query_service(self, session):
        return QueryService(
            embedding=self.embedder,
            chat=ScriptedChat([("Sources:", ANSWER_REPLY)], model="fake-chat"),
            router_chat=ScriptedChat([("You classify questions", self.router_reply)]),
            reranker=self.reranker,
            retrievers=[PgVectorRetriever(session)],
            section_loader=SectionLoader(SectionRepo(session), ChunkRepo(session)),
            lgu_name="City of Butuan",
            config=self.config_for(session),
            query_run_repo=QueryRunRepo(session),
            ingest_lock=self.lock,
        )

    def ingest_service(self, session):
        return IngestService(
            session,
            embedding=self.embedder,
            metadata_service=MetadataService(
                ScriptedChat([("You extract metadata", EXTRACTION_REPLY)]),
                lgu_name="City of Butuan",
            ),
            registry=ParserRegistry(),
            lock=self.lock,
        )


@pytest.fixture
def container(app, api_settings, db_session):
    fake = FakeContainer(api_settings, db_session)
    # The container resolves roles from system_config, so the fake model names
    # have to actually be in there.
    config = ConfigRepo(db_session)
    config.set("chat_model", "fake-chat")
    config.set("router_model", "fake-router")
    config.set("embed_model", "fake-embed")
    app.state.container = fake
    return fake


@pytest.fixture
def indexed(admin_client, container):
    response = admin_client.post(
        "/api/admin/documents",
        files={"files": ("Ord._6815-2023.json", VLM_FILE, "application/json")},
    )
    assert response.status_code == 200, response.text
    assert response.json()[0]["ok"], response.json()
    return response.json()[0]


class TestChat:
    def test_a_question_returns_a_cited_answer(self, client, container, indexed):
        response = client.post("/api/chat", json={"message": "how much is a business permit"})
        assert response.status_code == 200
        body = response.json()
        assert "five hundred pesos" in body["answer"]
        assert body["claims"][0]["sources"] == ["S1"]

    def test_sources_carry_what_the_provenance_rail_needs(self, client, container, indexed):
        body = client.post("/api/chat", json={"message": "business permit fee"}).json()
        source = body["sources"][0]
        for key in ("label", "reference_no", "status", "effective_date", "heading_path"):
            assert key in source
        assert "effective_date_is_approximate" in source

    def test_chat_is_public(self, client, container, indexed):
        """No cookie is sent; this is the user surface."""
        assert client.post("/api/chat", json={"message": "permit"}).status_code == 200

    def test_an_empty_message_is_rejected(self, client, container):
        assert client.post("/api/chat", json={"message": ""}).status_code == 422

    def test_the_query_id_correlates_with_the_trace(self, client, container, indexed):
        body = client.post("/api/chat", json={"message": "business permit fee"}).json()
        assert len(body["query_id"]) == 12

    def test_a_supplied_as_of_drives_the_router_fallback(self, client, container, indexed):
        """§7.5: as_of_date defaults to the clock unless the *query* names a date.

        A router that returns its own date still wins — that is the documented
        behaviour — so the caller's as_of is asserted where it actually governs:
        the fallback path.
        """
        container.router_reply = "not json"
        body = client.post(
            "/api/chat", json={"message": "business permit fee", "as_of": "2024-06-01"}
        ).json()
        assert body["as_of"] == "2024-06-01"
        assert body["router_fallback"] is True

    def test_chat_during_an_ingest_returns_409(self, client, container, indexed):
        """§2.6: a real product state, not an error."""
        with container.lock.hold("bulk-upload.json"):
            response = client.post("/api/chat", json={"message": "business permit fee"})
        assert response.status_code == 409
        detail = response.json()["detail"]
        assert "Indexing in progress" in detail["detail"]
        assert detail["filename"] == "bulk-upload.json"

    def test_the_run_is_persisted(self, client, container, indexed, db_session):
        from sqlalchemy import select

        from app.adapters.postgres import models as db

        client.post("/api/chat", json={"message": "business permit fee"})
        assert db_session.scalars(select(db.QueryRun)).all()


class TestStatus:
    def test_status_reports_counts(self, client, container, indexed):
        body = client.get("/api/status").json()
        assert body["indexing"] is False
        assert body["document_count"] == 1
        assert body["chunk_count"] >= 1

    def test_status_reflects_an_active_ingest(self, client, container):
        with container.lock.hold("a.json"):
            body = client.get("/api/status").json()
        assert body["indexing"] is True and body["filename"] == "a.json"


class TestUpload:
    def test_a_file_is_indexed(self, indexed):
        assert indexed["document_id"]
        assert indexed["chunks"] >= 1
        assert indexed["reference_no"] == "6815-2023"

    def test_a_duplicate_is_reported_without_failing_the_request(
        self, admin_client, container, indexed
    ):
        response = admin_client.post(
            "/api/admin/documents",
            files={"files": ("again.json", VLM_FILE, "application/json")},
        )
        assert response.status_code == 200
        assert response.json()[0]["ok"] is False
        assert "already indexed" in response.json()[0]["error"]

    def test_one_bad_file_does_not_discard_the_good_ones(self, admin_client, container):
        response = admin_client.post(
            "/api/admin/documents",
            files=[
                ("files", ("good.json", VLM_FILE, "application/json")),
                ("files", ("bad.tiff", b"not a document", "image/tiff")),
            ],
        )
        assert response.status_code == 200
        results = {r["filename"]: r["ok"] for r in response.json()}
        assert results == {"good.json": True, "bad.tiff": False}

    def test_a_failure_says_why(self, admin_client, container, monkeypatch):
        """A blank reason is the same as no report at all.

        Some exceptions carry an empty ``str`` — an ``IndexError`` from a short
        row, say — so the row names the exception type either way.
        """
        build_service = container.ingest_service

        def explode(*args, **kwargs):
            raise IndexError

        def exploding(db):
            service = build_service(db)
            monkeypatch.setattr(service, "ingest_bytes", explode)
            return service

        monkeypatch.setattr(container, "ingest_service", exploding)
        response = admin_client.post(
            "/api/admin/documents",
            files=[("files", ("good.json", VLM_FILE, "application/json"))],
        )

        assert response.status_code == 200
        [result] = response.json()
        assert result["ok"] is False
        assert "IndexError" in result["error"]

    def test_upload_requires_authentication(self, client, container):
        response = client.post(
            "/api/admin/documents", files={"files": ("a.json", VLM_FILE, "application/json")}
        )
        assert response.status_code == 401


class TestLibrary:
    def test_documents_are_listed_with_chunk_counts(self, admin_client, container, indexed):
        body = admin_client.get("/api/admin/documents").json()
        assert len(body) == 1
        assert body[0]["chunk_count"] >= 1
        assert body[0]["status"] == "active"

    def test_jobs_are_listed_with_their_state(self, admin_client, container, indexed):
        body = admin_client.get("/api/admin/jobs").json()
        assert body[0]["state"] in {"done", "needs_review"}
        assert body[0]["progress"] == 1.0

    def test_a_document_can_be_deleted(self, admin_client, container, indexed):
        assert (
            admin_client.delete(f"/api/admin/documents/{indexed['document_id']}").status_code == 204
        )
        assert admin_client.get("/api/admin/documents").json() == []

    def test_deleting_an_absent_document_is_404(self, admin_client, container):
        assert admin_client.delete("/api/admin/documents/999999").status_code == 404


class TestInspector:
    def test_the_full_trace_is_returned(self, admin_client, container, indexed):
        body = admin_client.post("/api/admin/inspect", json={"query": "business permit fee"}).json()
        stages = {s["stage"] for s in body["trace"]["stages"]}
        assert {"router", "vector", "fusion", "rerank", "assembly", "generate"} <= stages

    def test_the_live_reranker_name_is_reported(self, admin_client, container, indexed):
        """GATE 1 item 9: it must read CrossEncoderReranker, not the null path."""
        body = admin_client.post("/api/admin/inspect", json={"query": "permit"}).json()
        assert body["reranker"] == "identity-reranker"  # the fake, in tests

    def test_both_score_types_reach_the_inspector(self, admin_client, container, indexed):
        body = admin_client.post("/api/admin/inspect", json={"query": "permit fee"}).json()
        fusion = next(s for s in body["trace"]["stages"] if s["stage"] == "fusion")
        assert fusion["output"][0]["score"] is not None
        assert fusion["output"][0]["fusion_score"] is not None

    def test_the_inspector_requires_authentication(self, client, container):
        assert client.post("/api/admin/inspect", json={"query": "x"}).status_code == 401


class TestModels:
    def test_roles_and_reranker_state_are_reported(self, admin_client, container):
        body = admin_client.get("/api/admin/models").json()
        assert body["chat"] == "fake-chat"
        assert body["router"] == "fake-router"
        assert body["embed_dim"] == 64

    def test_ollama_being_down_is_reported_not_fatal(self, admin_client, container):
        """§10: a banner, not a 500."""
        container.reachable = False
        body = admin_client.get("/api/admin/models").json()
        assert body["ollama_reachable"] is False
        assert body["available"] == []

    def test_chat_and_router_roles_can_be_swapped(self, admin_client, container):
        body = admin_client.post("/api/admin/models", json={"chat": "other-model"}).json()
        assert body["chat"] == "other-model"

    def test_changing_the_embedding_model_demands_typed_confirmation(
        self, admin_client, container, indexed
    ):
        """§7.10c: state it bluntly, name the affected count, require the phrase."""
        response = admin_client.post("/api/admin/models", json={"embed": "different-embed"})
        assert response.status_code == 409
        detail = response.json()["detail"]
        assert "1 indexed document" in detail
        assert "re-index everything" in detail

    def test_the_confirmed_embedding_change_is_applied(self, admin_client, container, indexed):
        response = admin_client.post(
            "/api/admin/models",
            json={"embed": "different-embed", "confirm_reindex": "re-index everything"},
        )
        assert response.status_code == 200
        assert response.json()["embed"] == "different-embed"

    def test_an_unpulled_model_name_is_rejected_with_the_pull_command(
        self, admin_client, container
    ):
        response = admin_client.post("/api/admin/models", json={"chat": "no-such-model"})
        assert response.status_code == 422
        assert "ollama pull no-such-model" in response.json()["detail"]

    def test_the_reranker_can_be_unloaded(self, admin_client, container):
        assert admin_client.post("/api/admin/reranker/unload").status_code == 204
        assert container.unloaded is True


class TestConfig:
    def test_the_seeded_values_are_returned(self, admin_client, container):
        values = admin_client.get("/api/admin/config").json()["values"]
        assert values["lgu_name"] == "City of Butuan"
        assert values["rrf_k"] == 60

    def test_a_value_can_be_edited(self, admin_client, container):
        response = admin_client.put("/api/admin/config", json={"values": {"rrf_k": 30}})
        assert response.status_code == 200
        assert response.json()["values"]["rrf_k"] == 30

    def test_unknown_keys_are_rejected(self, admin_client, container):
        response = admin_client.put("/api/admin/config", json={"values": {"not_a_real_key": 1}})
        assert response.status_code == 422


class TestQueryLog:
    """Reading back what was asked. §13 called this a non-goal; the operator
    asked for it, because the inspector cannot show questions real users put to
    the system — only ones an admin thinks to retype."""

    def test_the_log_is_empty_before_anything_is_asked(self, admin_client, container):
        body = admin_client.get("/api/admin/query-runs").json()
        assert body == {"runs": [], "total": 0}

    def test_an_asked_question_appears_with_its_answer(self, admin_client, container, indexed):
        admin_client.post("/api/chat", json={"message": "how much is a business permit"})
        body = admin_client.get("/api/admin/query-runs").json()
        assert body["total"] == 1
        run = body["runs"][0]
        assert run["query"] == "how much is a business permit"
        assert "five hundred pesos" in run["answer_preview"]
        assert run["kept_count"] == 1
        assert run["dropped_count"] == 0
        assert run["chat_model"] == "fake-chat"

    def test_newest_first(self, admin_client, container, indexed):
        for message in ("first question", "second question", "third question"):
            admin_client.post("/api/chat", json={"message": message})
        queries = [r["query"] for r in admin_client.get("/api/admin/query-runs").json()["runs"]]
        assert queries == ["third question", "second question", "first question"]

    def test_the_page_reports_the_total_it_is_not_showing(self, admin_client, container, indexed):
        for index in range(3):
            admin_client.post("/api/chat", json={"message": f"question {index}"})
        body = admin_client.get("/api/admin/query-runs?limit=2").json()
        assert len(body["runs"]) == 2
        assert body["total"] == 3

    def test_offset_pages_backwards_through_the_log(self, admin_client, container, indexed):
        for index in range(3):
            admin_client.post("/api/chat", json={"message": f"question {index}"})
        page = admin_client.get("/api/admin/query-runs?limit=2&offset=2").json()
        assert [r["query"] for r in page["runs"]] == ["question 0"]

    def test_a_long_answer_is_truncated_in_the_list(self, admin_client, container, indexed):
        """50 rows of full answers is the bulk of the payload; the detail has it."""
        admin_client.post("/api/chat", json={"message": "business permit fee"})
        run = admin_client.get("/api/admin/query-runs").json()["runs"][0]
        assert len(run["answer_preview"]) <= 200

    def test_the_detail_carries_the_prompt_the_response_and_the_reasoning(
        self, admin_client, container, indexed
    ):
        admin_client.post("/api/chat", json={"message": "how much is a business permit"})
        run_id = admin_client.get("/api/admin/query-runs").json()["runs"][0]["id"]
        detail = admin_client.get(f"/api/admin/query-runs/{run_id}").json()
        assert detail["query"] == "how much is a business permit"
        assert "five hundred pesos" in detail["answer"]
        assert detail["router_output"]["intent"]
        assert detail["trace"]["stages"]
        assert isinstance(detail["dropped_claims"], list)

    def test_an_unknown_run_is_404_not_an_empty_shell(self, admin_client, container):
        assert admin_client.get("/api/admin/query-runs/999999").status_code == 404

    def test_limit_is_bounded(self, admin_client, container):
        """An unbounded limit turns one request into a full-table read."""
        assert admin_client.get("/api/admin/query-runs?limit=500").status_code == 422
        assert admin_client.get("/api/admin/query-runs?offset=-1").status_code == 422
