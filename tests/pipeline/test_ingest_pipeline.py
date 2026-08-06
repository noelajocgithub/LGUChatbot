"""L3: ingestion end to end against fakes (§7.1–§7.4).

The most stateful path in the system — it writes five tables and mutates the
supersession graph — and until now it had no test at all.
"""

from __future__ import annotations

import json
from datetime import date

import pytest

from app.adapters.parsers.registry import ParserRegistry
from app.adapters.postgres.repositories import (
    ChunkRepo,
    DocumentRepo,
    JobRepo,
    SupersessionRepo,
)
from app.services.ingest_service import (
    DuplicateDocument,
    IngestBusy,
    IngestLock,
    IngestService,
)
from app.services.metadata_service import MetadataService
from app.testing.fakes import DeterministicEmbedding, ScriptedChat

TODAY = date(2026, 3, 1)


def vlm_file(ordinance_no: str, title: str, body: list[str], **structure) -> bytes:
    base = {
        "legal_title": None,
        "chapter": None,
        "article": None,
        "section": "1",
        "part": None,
        "total_parts": None,
    }
    return json.dumps(
        [{"ordinance_no": ordinance_no, "title": title, "text": body, **base, **structure}]
    ).encode()


def extraction(ordinance_no: str, *, approved: str = "2023-01-24", doc_type="ordinance") -> str:
    return json.dumps(
        {
            "doc_type": doc_type,
            "title": f"An Ordinance {ordinance_no}",
            "reference_no": ordinance_no,
            "issuing_body": "Sangguniang Panlungsod",
            "enacted_date": None,
            "approved_date": approved,
            "effective_date": None,
            "expiry_date": None,
            "event_date": None,
            "language": "en",
            "confidence": 0.9,
        }
    )


@pytest.fixture
def embedder():
    return DeterministicEmbedding(dim=64)


@pytest.fixture
def lock():
    return IngestLock()


def build_service(db_session, embedder, lock, *, chat=None):
    chat = chat or ScriptedChat([("You extract metadata", extraction("6815-2023"))])
    return IngestService(
        db_session,
        embedding=embedder,
        metadata_service=MetadataService(chat, lgu_name="City of Butuan"),
        registry=ParserRegistry(),
        lock=lock,
        batch_size=4,
    )


MEAT_BODY = [
    "Section 1. TITLE. This Ordinance shall be known as the Butuan City Meat Inspection Code.",
    "Section 2. REPEALING CLAUSE. Ordinance Nos. 817-1990 and 6332-2021 are hereby repealed.",
    "Section 3. EFFECTIVITY. This Ordinance shall take effect ten (10) days after its approval.",
]


class TestHappyPath:
    def test_a_document_is_created_with_sections_and_chunks(self, db_session, embedder, lock):
        service = build_service(db_session, embedder, lock)
        result = service.ingest_bytes(
            vlm_file("6815-2023", "Meat Inspection Code", MEAT_BODY),
            filename="Ord._6815-2023.json",
            today=TODAY,
        )
        assert result.document_id
        assert result.sections >= 1
        assert result.chunks >= 1
        assert ChunkRepo(db_session).count_for(result.document_id) == result.chunks

    def test_every_chunk_gets_an_embedding_of_the_right_width(self, db_session, embedder, lock):
        service = build_service(db_session, embedder, lock)
        result = service.ingest_bytes(
            vlm_file("6815-2023", "Meat", MEAT_BODY), filename="a.json", today=TODAY
        )
        from sqlalchemy import select

        from app.adapters.postgres import models as db

        rows = db_session.scalars(
            select(db.Chunk).where(db.Chunk.document_id == result.document_id)
        ).all()
        assert rows
        assert all(row.embedding is not None and len(row.embedding) == 64 for row in rows)
        assert all(row.embed_model == embedder.model for row in rows)

    def test_pipeline_metadata_beats_the_llm(self, db_session, embedder, lock):
        """§6.1a: the VLM's own ordinance_no is authoritative."""
        chat = ScriptedChat([("You extract metadata", extraction("9999-9999"))])
        service = build_service(db_session, embedder, lock, chat=chat)
        result = service.ingest_bytes(
            vlm_file("6815-2023", "Meat", MEAT_BODY), filename="a.json", today=TODAY
        )
        assert result.reference_no == "6815-2023"

    def test_the_job_reaches_a_terminal_state(self, db_session, embedder, lock):
        service = build_service(db_session, embedder, lock)
        result = service.ingest_bytes(
            vlm_file("6815-2023", "Meat", MEAT_BODY), filename="a.json", today=TODAY
        )
        job = JobRepo(db_session).recent(1)[0]
        assert job.id == result.job_id
        assert job.state in {"done", "needs_review"}
        assert job.progress == 1.0
        assert job.finished_at is not None

    def test_status_is_active_under_the_immediate_policy(self, db_session, embedder, lock):
        service = build_service(db_session, embedder, lock)
        result = service.ingest_bytes(
            vlm_file("6815-2023", "Meat", MEAT_BODY), filename="a.json", today=TODAY
        )
        assert result.status == "active"


class TestDuplicates:
    def test_identical_bytes_are_rejected_by_name(self, db_session, embedder, lock):
        """§7.4: rejected with a message naming the existing document."""
        service = build_service(db_session, embedder, lock)
        data = vlm_file("6815-2023", "Meat", MEAT_BODY)
        first = service.ingest_bytes(data, filename="a.json", today=TODAY)

        with pytest.raises(DuplicateDocument) as caught:
            service.ingest_bytes(data, filename="a-again.json", today=TODAY)
        assert caught.value.existing_id == first.document_id
        assert "already indexed" in str(caught.value)

    def test_the_rejected_job_is_marked_failed(self, db_session, embedder, lock):
        service = build_service(db_session, embedder, lock)
        data = vlm_file("6815-2023", "Meat", MEAT_BODY)
        service.ingest_bytes(data, filename="a.json", today=TODAY)
        with pytest.raises(DuplicateDocument):
            service.ingest_bytes(data, filename="a.json", today=TODAY)
        assert JobRepo(db_session).recent(1)[0].state == "failed"

    def test_changed_content_creates_a_second_document(self, db_session, embedder, lock):
        service = build_service(db_session, embedder, lock)
        service.ingest_bytes(
            vlm_file("6815-2023", "Meat", MEAT_BODY), filename="a.json", today=TODAY
        )
        second = service.ingest_bytes(
            vlm_file("6815-2023", "Meat", [*MEAT_BODY, "Section 4. Extra."]),
            filename="a.json",
            today=TODAY,
        )
        assert DocumentRepo(db_session).count() == 2
        assert second.document_id


class TestSupersession:
    def test_repealing_clause_references_are_all_recorded(self, db_session, embedder, lock):
        """The list-valued schema, end to end: two references, two edges."""
        service = build_service(db_session, embedder, lock)
        result = service.ingest_bytes(
            vlm_file("6815-2023", "Meat", MEAT_BODY), filename="a.json", today=TODAY
        )
        assert set(result.supersedes) == {"817-1990", "6332-2021"}
        edges = SupersessionRepo(db_session).edges_for(result.document_id)
        assert {e.reference_no for e in edges} == {"817-1990", "6332-2021"}

    def test_an_edge_to_an_absent_document_stays_unresolved(self, db_session, embedder, lock):
        service = build_service(db_session, embedder, lock)
        result = service.ingest_bytes(
            vlm_file("6815-2023", "Meat", MEAT_BODY), filename="a.json", today=TODAY
        )
        edges = SupersessionRepo(db_session).edges_for(result.document_id)
        assert all(e.target_document_id is None for e in edges)
        assert result.demoted == []

    def test_retroactive_supersession_flips_an_existing_document(self, db_session, embedder, lock):
        """§7.3: ingest the successor *after* the original; the original flips."""
        old_chat = ScriptedChat([("You extract metadata", extraction("6332-2021"))])
        old = build_service(db_session, embedder, lock, chat=old_chat).ingest_bytes(
            vlm_file("6332-2021", "Old Code", ["Section 1. The former meat rules."]),
            filename="old.json",
            today=TODAY,
        )
        assert old.status == "active"

        new = build_service(db_session, embedder, lock).ingest_bytes(
            vlm_file("6815-2023", "Meat", MEAT_BODY), filename="new.json", today=TODAY
        )
        assert old.document_id in new.demoted

        demoted = DocumentRepo(db_session).get(old.document_id)
        assert demoted.status == "superseded"
        assert demoted.superseded_by_id == new.document_id

    def test_a_document_never_supersedes_itself(self, db_session, embedder, lock):
        body = ["Section 2. REPEALING CLAUSE. Ordinance No. 6815-2023 is hereby repealed."]
        service = build_service(db_session, embedder, lock)
        result = service.ingest_bytes(
            vlm_file("6815-2023", "Self", body), filename="self.json", today=TODAY
        )
        assert "6815-2023" not in result.supersedes
        assert DocumentRepo(db_session).get(result.document_id).status == "active"


class TestFailureModes:
    def test_unparseable_llm_output_falls_back_to_the_filename(self, db_session, embedder, lock):
        """§7.3: garbage in, documented fallback out — never a crash."""
        chat = ScriptedChat([("You extract metadata", "I'm not going to answer that")])
        service = build_service(db_session, embedder, lock, chat=chat)
        result = service.ingest_bytes(
            vlm_file("6815-2023", "Meat", MEAT_BODY),
            filename="Ord._6815-2023.json",
            today=TODAY,
        )
        # The pipeline still supplies the reference number.
        assert result.reference_no == "6815-2023"
        assert result.needs_review is True

    def test_an_embedding_failure_names_the_chunk_ordinal(self, db_session, embedder, lock):
        class Broken:
            model = "broken"
            dim = 64

            def embed(self, texts):
                raise RuntimeError("ollama died")

        service = IngestService(
            db_session,
            embedding=Broken(),
            metadata_service=MetadataService(
                ScriptedChat([("You extract metadata", extraction("6815-2023"))]),
                lgu_name="City of Butuan",
            ),
            registry=ParserRegistry(),
            lock=lock,
        )
        with pytest.raises(RuntimeError, match="chunk ordinal"):
            service.ingest_bytes(
                vlm_file("6815-2023", "Meat", MEAT_BODY), filename="a.json", today=TODAY
            )
        assert JobRepo(db_session).recent(1)[0].state == "failed"

    def test_an_unsupported_extension_fails_the_job_clearly(self, db_session, embedder, lock):
        service = build_service(db_session, embedder, lock)
        with pytest.raises(ValueError, match="no parser"):
            service.ingest_bytes(b"binary", filename="scan.tiff", today=TODAY)
        job = JobRepo(db_session).recent(1)[0]
        assert job.state == "failed" and "no parser" in job.error


class TestIngestLock:
    """§2.6 — the constraint that keeps a 16 GB machine from swapping."""

    def test_the_lock_is_held_for_the_duration_of_a_job(self, db_session, embedder, lock):
        observed: list[bool] = []

        class Watching(DeterministicEmbedding):
            def embed(self, texts):
                observed.append(lock.busy)
                return super().embed(texts)

        service = build_service(db_session, Watching(dim=64), lock)
        service.ingest_bytes(
            vlm_file("6815-2023", "Meat", MEAT_BODY), filename="a.json", today=TODAY
        )
        assert observed and all(observed), "the lock was not held during embedding"

    def test_the_lock_is_released_afterwards(self, db_session, embedder, lock):
        build_service(db_session, embedder, lock).ingest_bytes(
            vlm_file("6815-2023", "Meat", MEAT_BODY), filename="a.json", today=TODAY
        )
        assert not lock.busy

    def test_the_lock_is_released_even_when_the_job_fails(self, db_session, embedder, lock):
        service = build_service(db_session, embedder, lock)
        with pytest.raises(ValueError):
            service.ingest_bytes(b"x", filename="scan.tiff", today=TODAY)
        assert not lock.busy, "a failed job must not wedge the lock forever"

    def test_a_second_ingest_is_refused_while_one_holds_the_lock(self, lock):
        with lock.hold("first.json"):
            with pytest.raises(IngestBusy):
                with lock.hold("second.json"):
                    pass

    def test_guard_raises_while_busy_and_not_otherwise(self, lock):
        lock.guard()  # idle: must not raise
        with lock.hold("job.json"):
            with pytest.raises(IngestBusy) as caught:
                lock.guard()
            assert "job.json" in str(caught.value)
        lock.guard()

    def test_chat_is_refused_during_an_ingest(self, db_session, embedder, lock):
        """The 409 the UI renders as 'Indexing in progress'."""
        from app.services.query_service import QueryService

        service = QueryService(
            embedding=embedder,
            chat=ScriptedChat([("x", "y")]),
            router_chat=ScriptedChat([("x", "y")]),
            reranker=None,
            retrievers=[],
            section_loader=None,
            lgu_name="City of Butuan",
            ingest_lock=lock,
        )
        with lock.hold("bulk.json"):
            with pytest.raises(IngestBusy):
                service.answer("business permit fee", today=TODAY)
