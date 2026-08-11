"""Ingestion (§7.1–§7.4). Composes parsers, chunking, metadata and embedding.

**Ingestion and chat never run concurrently** (§2.6). The lock lives here rather
than in the API layer because it is a property of the work, not of the transport
— a chat request arriving during an ingest gets 409, which the UI renders as a
real product state.
"""

from __future__ import annotations

import logging
import tempfile
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from app.adapters.parsers.registry import ParserRegistry
from app.adapters.postgres.repositories import (
    ChunkRepo,
    DocumentRepo,
    JobRepo,
    SectionRepo,
    SupersessionRepo,
    content_hash,
)
from app.core.chunking import ChunkingConfig, chunk_document
from app.core.corpus_checks import detect_directive_content
from app.core.temporal import EffectivityPolicy, derive_status
from app.ports.services import EmbeddingPort
from app.services.metadata_service import MetadataService, needs_review

logger = logging.getLogger("lgu_kb.ingest")

MIME_TYPES = {
    ".json": "application/json",
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".txt": "text/plain",
    ".csv": "text/csv",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".xlsm": "application/vnd.ms-excel.sheet.macroEnabled.12",
    ".pdf": "application/pdf",
}


class IngestBusy(Exception):
    """Raised when work is refused because an ingest holds the lock.

    The API turns this into 409, which the UI renders as "Indexing in progress"
    — a real product state, not an error (§2.6).
    """

    def __init__(self, current: str | None) -> None:
        super().__init__(f"Indexing in progress: {current or 'a job is running'}")
        self.current = current


class IngestLock:
    """Application-level serialisation between ingest and chat (§2.6).

    Resident models plus the cross-encoder will not fit alongside a bulk embed
    job in 16 GB, so this is a memory constraint expressed as a lock, not
    fastidiousness. Non-blocking on purpose: a chat request during an ingest
    must be refused immediately with 409, never queued behind a job that may run
    for minutes.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._current: str | None = None

    @property
    def busy(self) -> bool:
        return self._current is not None

    @property
    def current(self) -> str | None:
        return self._current

    @contextmanager
    def hold(self, label: str) -> Iterator[None]:
        """Hold the lock for the duration of a job, or raise ``IngestBusy``."""
        if not self._lock.acquire(blocking=False):
            raise IngestBusy(self._current)
        self._current = label
        try:
            yield
        finally:
            self._current = None
            self._lock.release()

    def guard(self) -> None:
        """Refuse work that must not run during an ingest. Raises ``IngestBusy``."""
        if self.busy:
            raise IngestBusy(self._current)


class DuplicateDocument(Exception):
    """Identical bytes already ingested (§7.4)."""

    def __init__(self, existing_title: str, existing_id: int) -> None:
        super().__init__(
            f"This file is already indexed as {existing_title!r} (document {existing_id})."
        )
        self.existing_id = existing_id
        self.existing_title = existing_title


@dataclass
class IngestResult:
    document_id: int
    job_id: int
    title: str
    reference_no: str | None
    status: str
    sections: int
    chunks: int
    needs_review: bool
    supersedes: list[str]
    demoted: list[int]
    notes: list[str]


class IngestService:
    def __init__(
        self,
        session,
        *,
        embedding: EmbeddingPort,
        metadata_service: MetadataService,
        registry: ParserRegistry,
        lock: IngestLock,
        policy: EffectivityPolicy = "immediate",
        batch_size: int = 16,
        chunking: ChunkingConfig | None = None,
        progress_factory: Any = None,
    ) -> None:
        self.session = session
        self.embedding = embedding
        self.metadata_service = metadata_service
        self.registry = registry
        self.lock = lock
        self.policy = policy
        self.batch_size = batch_size
        self.chunking = chunking or ChunkingConfig()

        self.documents = DocumentRepo(session)
        self.sections = SectionRepo(session)
        self.chunks = ChunkRepo(session)
        # Progress is written on its own committed session when a factory is
        # supplied, so the admin can watch a job while this transaction is
        # still open. Without it the card would stay empty until the upload
        # finished and then jump straight to "done" — see `JobRepo`.
        self.jobs = JobRepo(session, progress_factory=progress_factory)
        self.supersessions = SupersessionRepo(session)

    def ingest_path(self, path: str | Path, *, today: date) -> IngestResult:
        return self.ingest_bytes(Path(path).read_bytes(), filename=Path(path).name, today=today)

    def ingest_bytes(self, data: bytes, *, filename: str, today: date) -> IngestResult:
        """Ingest one file, holding the lock for the whole job.

        The lock is taken before the job row is created so a refused request
        leaves no queued job behind for the admin to wonder about.
        """
        with self.lock.hold(filename):
            return self._ingest_locked(data, filename=filename, today=today)

    def _ingest_locked(self, data: bytes, *, filename: str, today: date) -> IngestResult:
        job = self.jobs.create(filename)
        try:
            return self._run(data, filename=filename, today=today, job_id=job.id)
        except DuplicateDocument as exc:
            self.jobs.update(job.id, state="failed", error=str(exc))
            raise
        except Exception as exc:
            logger.exception("ingest failed for %s", filename)
            self.jobs.update(job.id, state="failed", error=f"{type(exc).__name__}: {exc}")
            raise

    def _run(self, data: bytes, *, filename: str, today: date, job_id: int) -> IngestResult:
        digest = content_hash(data)
        existing = self.documents.by_hash(digest)
        if existing is not None:
            # Identical content_hash is rejected with a message naming the
            # existing document (§7.4).
            raise DuplicateDocument(existing.title, existing.id)

        suffix = Path(filename).suffix.lower()
        notes: list[str] = []

        # -- parse ---------------------------------------------------------- #
        self.jobs.update(job_id, state="parsing", progress=0.1, stage_detail=filename)
        parser = self.registry.for_path(filename)
        # A real temp file, not a predictable path: two concurrent ingests of
        # the same bytes would collide on a hash-derived name, and the platform
        # temp dir is not always /tmp.
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as handle:
            handle.write(data)
            temp = Path(handle.name)
        try:
            parsed = parser.parse(temp)
        finally:
            temp.unlink(missing_ok=True)

        for finding in parsed.findings:
            notes.append(str(finding))
        for finding in detect_directive_content(parsed.raw_text):
            notes.append(str(finding))

        # -- metadata ------------------------------------------------------- #
        self.jobs.update(job_id, state="extracting_metadata", progress=0.3)
        metadata = self.metadata_service.extract(
            parsed.raw_text,
            filename=filename,
            today=today,
            pipeline_meta=parsed.source_meta,
        )
        notes.extend(metadata.notes)

        # -- chunk ---------------------------------------------------------- #
        # `stage_detail` is written for a person, not a log grep: the admin's
        # progress card renders it verbatim as "Current Activity".
        self.jobs.update(
            job_id,
            state="chunking",
            progress=0.45,
            stage_detail=f"Chunking {len(parsed.blocks)} blocks",
        )
        sections, chunks = chunk_document(parsed.blocks, config=self.chunking)
        if not chunks:
            notes.append("no chunks produced; the document has no extractable text")

        status = derive_status(
            as_of=today,
            doc_type=metadata.doc_type,
            effective_date=metadata.effective_date,
            expiry_date=metadata.expiry_date,
            event_date=metadata.event_date,
            extraction_failed=metadata.metadata_source == "filename",
            policy=self.policy,
        )

        document = self.documents.create(
            title=metadata.title or parsed.title or filename,
            source_filename=filename,
            digest=digest,
            mime_type=MIME_TYPES.get(suffix, "application/octet-stream"),
            raw_text=parsed.raw_text,
            metadata=metadata,
            status=status,
            page_count=parsed.page_count,
            notes="\n".join(notes) or None,
        )
        section_ids = self.sections.bulk_create(document.id, sections)

        # -- embed ---------------------------------------------------------- #
        self.jobs.update(
            job_id,
            state="embedding",
            progress=0.6,
            items_done=0,
            items_total=len(chunks),
            stage_detail=f"Embedding chunk 0 of {len(chunks)}",
        )
        embeddings: list[list[float]] = []
        for start in range(0, len(chunks), self.batch_size):
            batch = chunks[start : start + self.batch_size]
            try:
                embeddings.extend(self.embedding.embed([c.text for c in batch]))
            except Exception as exc:
                # Permanent failure names the chunk ordinal (§7.4).
                raise RuntimeError(
                    f"embedding failed at chunk ordinal {batch[0].ordinal}: {exc}"
                ) from exc
            done = start + len(batch)
            # Both numbers were already computed here to derive the percentage;
            # persisting them is what turns a bar into "370 / 598".
            self.jobs.update(
                job_id,
                progress=0.6 + 0.3 * done / max(1, len(chunks)),
                items_done=done,
                items_total=len(chunks),
                stage_detail=f"Embedding chunk {done} of {len(chunks)}",
            )

        if chunks:
            self.chunks.bulk_create(
                document.id, chunks, section_ids, embeddings, self.embedding.model
            )

        # -- supersession --------------------------------------------------- #
        self.jobs.update(
            job_id, state="chunking", progress=0.92, stage_detail="Resolving supersession"
        )
        self.supersessions.replace_edges(document.id, metadata.supersedes_references)
        demoted = self._resolve_supersession(today=today)

        unresolved = any(
            edge.target_document_id is None for edge in self.supersessions.edges_for(document.id)
        )
        review = needs_review(metadata, unresolved_supersedes=unresolved)
        if unresolved:
            notes.append(
                "some superseded ordinances are not in the index yet; "
                "the edges are recorded and will resolve when they are uploaded"
            )

        self.jobs.update(
            job_id,
            state="needs_review" if review else "done",
            progress=1.0,
            stage_detail=None,
        )
        # Linked *last*, and deliberately so. `document_id` is written on this
        # transaction's own session (the document it references is not
        # committed yet, so no other connection could satisfy the foreign key),
        # which takes a row lock on `ingest_jobs`. Any progress update after
        # this point would be issued from the progress session and block on
        # that lock until this transaction commits — while this transaction is
        # waiting for that very update to return. Observed: an ingest frozen at
        # 45% forever. Nothing may touch the job row after this line.
        self.jobs.update(job_id, document_id=document.id)
        return IngestResult(
            document_id=document.id,
            job_id=job_id,
            title=document.title,
            reference_no=document.reference_no,
            status=document.status,
            sections=len(sections),
            chunks=len(chunks),
            needs_review=review,
            supersedes=metadata.supersedes_references,
            demoted=demoted,
            notes=notes,
        )

    def _resolve_supersession(self, *, today: date) -> list[int]:
        """Run over the whole table; a new document can demote an old one (§7.3).

        Every status flip is logged. Cycles cannot loop here because resolution
        is a single pass over recorded edges rather than a graph walk.
        """
        demoted: list[int] = []
        for target_id, by_id in self.supersessions.resolve_all():
            target = self.documents.get(target_id)
            if target is None or target.status in {"repealed", "superseded"}:
                continue
            logger.info("document %s superseded by %s", target_id, by_id)
            self.documents.set_status(target_id, "superseded", superseded_by=by_id)
            demoted.append(target_id)
        return demoted
