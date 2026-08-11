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

    def test_the_row_names_the_step_that_dominated(self, admin_client, container, indexed):
        """A total says a query was slow; only the step says what to go fix.

        Which step it is is not fixed: reranking dominated with a local chat
        model, generation dominates with a hosted one.
        """
        admin_client.post("/api/chat", json={"message": "business permit fee"})
        run = admin_client.get("/api/admin/query-runs").json()["runs"][0]
        assert run["slowest_stage"] in {
            "router",
            "vector",
            "keyword",
            "reference",
            "catalog",
            "fusion",
            "rerank",
            "assembly",
            "generate",
        }
        assert run["slowest_ms"] is not None

    def test_the_slowest_step_is_actually_the_slowest(self, admin_client, container, indexed):
        """Guards the `max` — a `min` here would be silently plausible."""
        admin_client.post("/api/chat", json={"message": "business permit fee"})
        run_id = admin_client.get("/api/admin/query-runs").json()["runs"][0]["id"]
        summary = admin_client.get("/api/admin/query-runs").json()["runs"][0]
        stages = admin_client.get(f"/api/admin/query-runs/{run_id}").json()["trace"]["stages"]
        assert summary["slowest_ms"] == pytest.approx(max(s["took_ms"] for s in stages), abs=0.1)

    def test_the_detail_carries_a_timing_for_every_step(self, admin_client, container, indexed):
        """The breakdown is rendered from the trace, so every stage needs one."""
        admin_client.post("/api/chat", json={"message": "business permit fee"})
        run_id = admin_client.get("/api/admin/query-runs").json()["runs"][0]["id"]
        stages = admin_client.get(f"/api/admin/query-runs/{run_id}").json()["trace"]["stages"]
        assert stages
        assert all(isinstance(s.get("took_ms"), (int, float)) for s in stages)

    def test_the_row_carries_a_time_for_every_step(self, admin_client, container, indexed):
        """The log gives each step its own column, so the summary must carry
        each step — a detail view cannot answer "is this step slow on every
        query", which is a comparison down a column."""
        admin_client.post("/api/chat", json={"message": "business permit fee"})
        run = admin_client.get("/api/admin/query-runs").json()["runs"][0]
        assert set(run["stage_ms"]) >= {"router", "vector", "fusion", "assembly", "generate"}
        assert all(isinstance(v, (int, float)) for v in run["stage_ms"].values())

    def test_stage_times_sum_to_the_total(self, admin_client, container, indexed):
        """`trace.total_ms` is defined as this sum, so a column that did not add
        up would mean the summary had lost a stage."""
        admin_client.post("/api/chat", json={"message": "business permit fee"})
        run = admin_client.get("/api/admin/query-runs").json()["runs"][0]
        assert sum(run["stage_ms"].values()) == pytest.approx(run["total_ms"], abs=0.5)

    def test_an_unknown_run_is_404_not_an_empty_shell(self, admin_client, container):
        assert admin_client.get("/api/admin/query-runs/999999").status_code == 404

    def test_limit_is_bounded(self, admin_client, container):
        """An unbounded limit turns one request into a full-table read."""
        assert admin_client.get("/api/admin/query-runs?limit=500").status_code == 422
        assert admin_client.get("/api/admin/query-runs?offset=-1").status_code == 422


class TestChatStream:
    """SSE progress events (Option B).

    A query takes ~10s and 69% of it is one stage, so a user watching a static
    screen cannot tell a working system from a broken one. These events exist
    to answer "is it still going", and the guarantee that matters is that they
    never change the *answer*.
    """

    def _events(self, body: str) -> list[tuple[str, dict]]:
        import json as _json

        out = []
        for block in body.strip().split("\n\n"):
            if not block.strip():
                continue
            name = payload = None
            for line in block.splitlines():
                if line.startswith("event: "):
                    name = line[7:]
                elif line.startswith("data: "):
                    payload = _json.loads(line[6:])
            if name:
                out.append((name, payload))
        return out

    def test_it_announces_the_steps_before_doing_any_work(self, client, container, indexed):
        """The client renders the whole list greyed and lights each one.

        A list that grows an item at a time gives no sense of how much is left,
        which is most of what someone waiting wants to know.
        """
        body = client.post("/api/chat/stream", json={"message": "business permit fee"}).text
        events = self._events(body)
        assert events[0][0] == "start"
        stages = [s["stage"] for s in events[0][1]["steps"]]
        assert stages[0] == "router" and stages[-1] == "generate"
        assert all(s["label"] for s in events[0][1]["steps"]), (
            "every step needs a plain-language label"
        )

    def test_each_stage_reports_as_it_completes(self, client, container, indexed):
        body = client.post("/api/chat/stream", json={"message": "business permit fee"}).text
        names = [d["stage"] for kind, d in self._events(body) if kind == "stage"]
        assert "router" in names
        assert "generate" in names
        assert names.index("router") < names.index("generate"), (
            "events must arrive in pipeline order"
        )

    def test_stage_events_are_labelled_for_a_resident_not_an_engineer(
        self, client, container, indexed
    ):
        """ "vector" and "rrf" mean nothing to someone asking about a permit."""
        body = client.post("/api/chat/stream", json={"message": "business permit fee"}).text
        labels = {d["stage"]: d["label"] for kind, d in self._events(body) if kind == "stage"}
        assert labels.get("generate") == "Writing the answer"
        assert labels.get("router") == "Understanding the question"

    def test_the_answer_is_identical_to_the_blocking_endpoint(self, client, container, indexed):
        """The whole point: progress is additive, never a different answer."""
        blocking = client.post("/api/chat", json={"message": "business permit fee"}).json()
        body = client.post("/api/chat/stream", json={"message": "business permit fee"}).text
        streamed = next(d for kind, d in self._events(body) if kind == "answer")
        for field in ("answer", "claims", "intent", "has_lapsed_sources"):
            assert streamed[field] == blocking[field], field
        assert [s["label"] for s in streamed["sources"]] == [
            s["label"] for s in blocking["sources"]
        ]

    def test_it_is_served_as_an_event_stream(self, client, container, indexed):
        response = client.post("/api/chat/stream", json={"message": "business permit fee"})
        assert response.headers["content-type"].startswith("text/event-stream")
        # Without this an intermediary may buffer the lot and defeat the point.
        assert response.headers.get("x-accel-buffering") == "no"

    def test_an_ingest_in_progress_is_a_state_not_an_error(self, client, container, indexed):
        """§2.6 again: a 409 is a product state. Over SSE it is an event, and
        the stream must still close cleanly rather than hang."""
        with container.lock.hold("bulk.json"):
            body = client.post("/api/chat/stream", json={"message": "business permit fee"}).text
        kinds = [kind for kind, _ in self._events(body)]
        assert "indexing" in kinds
        assert "answer" not in kinds

    def test_the_stream_is_public_like_chat(self, client, container, indexed):
        assert client.post("/api/chat/stream", json={"message": "permit"}).status_code == 200

    def test_a_run_reaches_the_query_log_exactly_once(self, client, container, indexed, db_session):
        """Streaming must not double-persist, or the log would count every
        streamed question twice."""
        from sqlalchemy import func, select

        from app.adapters.postgres import models as db

        before = db_session.scalar(select(func.count()).select_from(db.QueryRun))
        client.post("/api/chat/stream", json={"message": "business permit fee"})
        after = db_session.scalar(select(func.count()).select_from(db.QueryRun))
        assert after == before + 1


class TestReset:
    """Blanking the content stores for a pilot.

    There is no undo and no backup, so the tests care most about the ways this
    could destroy something it was never asked to: configuration, credentials,
    or a store the operator did not tick.
    """

    def test_the_preview_deletes_nothing(self, admin_client, container, indexed):
        before = admin_client.get("/api/admin/documents").json()
        body = admin_client.get("/api/admin/reset").json()
        assert body["counts"]["documents"] == 1
        assert body["phrase"] == "delete all data"
        assert len(admin_client.get("/api/admin/documents").json()) == len(before)

    def test_the_wrong_phrase_deletes_nothing(self, admin_client, container, indexed):
        response = admin_client.post("/api/admin/reset", json={"documents": True, "confirm": "yes"})
        assert response.status_code == 409
        assert "Nothing was deleted" in response.json()["detail"]
        assert len(admin_client.get("/api/admin/documents").json()) == 1

    def test_no_phrase_at_all_deletes_nothing(self, admin_client, container, indexed):
        assert admin_client.post("/api/admin/reset", json={"documents": True}).status_code == 409
        assert len(admin_client.get("/api/admin/documents").json()) == 1

    def test_selecting_nothing_is_refused(self, admin_client, container, indexed):
        """An empty reset that reported success would read as "it worked"."""
        response = admin_client.post("/api/admin/reset", json={"confirm": "delete all data"})
        assert response.status_code == 422
        assert len(admin_client.get("/api/admin/documents").json()) == 1

    def test_clearing_documents_removes_chunks_and_therefore_vectors(
        self, admin_client, container, indexed, db_session
    ):
        from sqlalchemy import func, select

        from app.adapters.postgres import models as db

        assert db_session.scalar(select(func.count()).select_from(db.Chunk)) > 0
        response = admin_client.post(
            "/api/admin/reset", json={"documents": True, "confirm": "delete all data"}
        )
        assert response.status_code == 200
        db_session.expire_all()
        assert db_session.scalar(select(func.count()).select_from(db.Chunk)) == 0
        assert db_session.scalar(select(func.count()).select_from(db.Section)) == 0
        assert db_session.scalar(select(func.count()).select_from(db.Document)) == 0

    def test_it_reports_what_it_removed(self, admin_client, container, indexed):
        body = admin_client.post(
            "/api/admin/reset", json={"documents": True, "confirm": "delete all data"}
        ).json()
        assert body["deleted"]["documents"] == 1
        assert body["deleted"]["chunks"] > 0

    def test_configuration_and_credentials_survive(self, admin_client, container, indexed):
        """The reset must never log the operator out or revert model roles."""
        before = admin_client.get("/api/admin/config").json()["values"]
        admin_client.post(
            "/api/admin/reset",
            json={
                "documents": True,
                "catalog": True,
                "query_log": True,
                "confirm": "delete all data",
            },
        )
        assert admin_client.get("/api/admin/whoami").status_code == 200
        assert admin_client.get("/api/admin/config").json()["values"] == before

    def test_an_unticked_store_is_left_alone(self, admin_client, container, indexed, db_session):
        """Clearing documents must not take the query log with it."""
        from sqlalchemy import func, select

        from app.adapters.postgres import models as db

        admin_client.post("/api/chat", json={"message": "business permit fee"})
        db_session.expire_all()
        runs = db_session.scalar(select(func.count()).select_from(db.QueryRun))
        assert runs > 0
        admin_client.post(
            "/api/admin/reset", json={"documents": True, "confirm": "delete all data"}
        )
        db_session.expire_all()
        assert db_session.scalar(select(func.count()).select_from(db.QueryRun)) == runs

    def test_a_superseded_document_does_not_block_the_delete(
        self, admin_client, container, db_session
    ):
        """`documents.superseded_by_id` is self-referential; a naive DELETE
        fails on the row another surviving row still points at."""
        from sqlalchemy import func, select

        from app.adapters.postgres import models as db

        old = db.Document(
            title="old",
            source_filename="a.json",
            content_hash="h1",
            mime_type="application/json",
            doc_type="ordinance",
            status="superseded",
            metadata_source="pipeline",
            raw_text="x",
        )
        new = db.Document(
            title="new",
            source_filename="b.json",
            content_hash="h2",
            mime_type="application/json",
            doc_type="ordinance",
            status="active",
            metadata_source="pipeline",
            raw_text="y",
        )
        db_session.add_all([old, new])
        db_session.flush()
        old.superseded_by_id = new.id
        db_session.commit()

        response = admin_client.post(
            "/api/admin/reset", json={"documents": True, "confirm": "delete all data"}
        )
        assert response.status_code == 200, response.text
        db_session.expire_all()
        assert db_session.scalar(select(func.count()).select_from(db.Document)) == 0

    def test_reset_is_admin_only(self, client, container):
        assert (
            client.post("/api/admin/reset", json={"confirm": "delete all data"}).status_code == 401
        )
        assert client.get("/api/admin/reset").status_code == 401
