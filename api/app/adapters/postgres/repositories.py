"""SQLAlchemy repositories. Thin: they translate rows, they do not decide."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.adapters.postgres import models as db
from app.core.models import Chunk as CoreChunk
from app.core.models import ExtractedMetadata
from app.core.models import Section as CoreSection


def content_hash(data: bytes) -> str:
    """sha256 of the raw bytes. Blocks re-upload of identical content (§3)."""
    return hashlib.sha256(data).hexdigest()


class DocumentRepo:
    def __init__(self, session: Session) -> None:
        self.session = session

    def by_hash(self, digest: str) -> db.Document | None:
        return self.session.scalar(select(db.Document).where(db.Document.content_hash == digest))

    def by_reference_no(self, reference_no: str) -> db.Document | None:
        """Most recently uploaded document with this reference number."""
        return self.session.scalar(
            select(db.Document)
            .where(db.Document.reference_no == reference_no)
            .order_by(db.Document.uploaded_at.desc(), db.Document.id.desc())
        )

    def get(self, document_id: int) -> db.Document | None:
        return self.session.get(db.Document, document_id)

    def create(
        self,
        *,
        title: str,
        source_filename: str,
        digest: str,
        mime_type: str,
        raw_text: str,
        metadata: ExtractedMetadata,
        status: str,
        page_count: int | None = None,
        notes: str | None = None,
    ) -> db.Document:
        document = db.Document(
            title=title or source_filename,
            source_filename=source_filename,
            content_hash=digest,
            mime_type=mime_type,
            doc_type=metadata.doc_type,
            status=status,
            effective_date=metadata.effective_date,
            expiry_date=metadata.expiry_date,
            event_date=metadata.event_date,
            enacted_date=metadata.enacted_date,
            approved_date=metadata.approved_date,
            effective_date_is_approximate=metadata.effective_date_is_approximate,
            reference_no=metadata.reference_no,
            issuing_body=metadata.issuing_body,
            metadata_source=metadata.metadata_source,
            metadata_confidence=metadata.confidence,
            raw_text=raw_text,
            page_count=page_count,
            notes=notes,
        )
        self.session.add(document)
        self.session.flush()
        return document

    def list_all(self, *, limit: int = 500) -> list[db.Document]:
        return list(
            self.session.scalars(
                select(db.Document)
                .order_by(db.Document.uploaded_at.desc(), db.Document.id.desc())
                .limit(limit)
            )
        )

    def count(self) -> int:
        return self.session.scalar(select(func.count()).select_from(db.Document)) or 0

    def delete(self, document_id: int) -> None:
        self.session.execute(delete(db.Document).where(db.Document.id == document_id))

    def set_status(
        self, document_id: int, status: str, *, superseded_by: int | None = None
    ) -> None:
        document = self.session.get(db.Document, document_id)
        if document is None:
            return
        document.status = status
        document.updated_at = datetime.now(UTC)
        if superseded_by is not None:
            document.superseded_by_id = superseded_by


class SupersessionRepo:
    """The supersession graph (DECISIONS 2026-08-04-08).

    Edges are stored per reference, so a repealing clause naming several
    ordinances keeps every edge. Targets resolve lazily: a reference to a
    document that has not been uploaded yet is recorded now and linked when it
    arrives, which is what makes retroactive supersession work.
    """

    def __init__(self, session: Session) -> None:
        self.session = session

    def replace_edges(self, document_id: int, references: list[str]) -> None:
        self.session.execute(
            delete(db.DocumentSupersedes).where(db.DocumentSupersedes.document_id == document_id)
        )
        for reference in dict.fromkeys(references):
            self.session.add(db.DocumentSupersedes(document_id=document_id, reference_no=reference))
        self.session.flush()

    def unresolved(self) -> list[db.DocumentSupersedes]:
        return list(
            self.session.scalars(
                select(db.DocumentSupersedes).where(
                    db.DocumentSupersedes.target_document_id.is_(None)
                )
            )
        )

    def edges_for(self, document_id: int) -> list[db.DocumentSupersedes]:
        return list(
            self.session.scalars(
                select(db.DocumentSupersedes).where(
                    db.DocumentSupersedes.document_id == document_id
                )
            )
        )

    def resolve_all(self) -> list[tuple[int, int]]:
        """Link every edge whose target now exists. Returns (superseded, by) pairs.

        Runs over the whole table after every ingest, because a new document can
        retroactively demote an old one (§7.3).
        """
        resolved: list[tuple[int, int]] = []
        by_reference: dict[str, int] = {}
        for reference, document_id in self.session.execute(
            select(db.Document.reference_no, db.Document.id).where(
                db.Document.reference_no.is_not(None)
            )
        ):
            # Latest id wins when a reference number appears twice.
            by_reference[reference] = max(by_reference.get(reference, 0), document_id)

        for edge in self.unresolved():
            target = by_reference.get(edge.reference_no)
            if target is None or target == edge.document_id:
                continue  # not yet uploaded, or a self-reference
            edge.target_document_id = target
            edge.resolved_at = datetime.now(UTC)
            resolved.append((target, edge.document_id))
        self.session.flush()
        return resolved


class SectionRepo:
    def __init__(self, session: Session) -> None:
        self.session = session

    def bulk_create(self, document_id: int, sections: list[CoreSection]) -> dict[int, int]:
        """Insert sections, returning ordinal → database id.

        Parents are linked in a second pass because a child may be inserted
        before its parent has an id.
        """
        rows: dict[int, db.Section] = {}
        for section in sections:
            row = db.Section(
                document_id=document_id,
                heading=section.heading,
                heading_path=section.heading_path,
                ordinal=section.ordinal,
                depth=section.depth,
                char_start=section.char_start,
                char_end=section.char_end,
                text=section.text,
                page_from=section.page_from,
                page_to=section.page_to,
            )
            self.session.add(row)
            rows[section.ordinal] = row
        self.session.flush()

        for section in sections:
            if section.parent_ordinal is not None and section.parent_ordinal in rows:
                rows[section.ordinal].parent_id = rows[section.parent_ordinal].id
        self.session.flush()
        return {ordinal: row.id for ordinal, row in rows.items()}

    def get(self, section_id: int) -> db.Section | None:
        return self.session.get(db.Section, section_id)

    def by_ids(self, section_ids: list[int]) -> dict[int, db.Section]:
        if not section_ids:
            return {}
        rows = self.session.scalars(select(db.Section).where(db.Section.id.in_(section_ids)))
        return {row.id: row for row in rows}


class ChunkRepo:
    def __init__(self, session: Session) -> None:
        self.session = session

    def bulk_create(
        self,
        document_id: int,
        chunks: list[CoreChunk],
        section_ids: dict[int, int],
        embeddings: list[list[float]],
        embed_model: str,
    ) -> list[db.Chunk]:
        rows: list[db.Chunk] = []
        for chunk, embedding in zip(chunks, embeddings, strict=True):
            rows.append(
                db.Chunk(
                    document_id=document_id,
                    section_id=section_ids[chunk.section_ordinal],
                    ordinal=chunk.ordinal,
                    text=chunk.text,
                    token_count=chunk.token_count,
                    char_start=chunk.char_start,
                    char_end=chunk.char_end,
                    embedding=embedding,
                    embed_model=embed_model,
                )
            )
        self.session.add_all(rows)
        self.session.flush()
        return rows

    def count_for(self, document_id: int) -> int:
        return (
            self.session.scalar(
                select(func.count())
                .select_from(db.Chunk)
                .where(db.Chunk.document_id == document_id)
            )
            or 0
        )

    def count(self) -> int:
        return self.session.scalar(select(func.count()).select_from(db.Chunk)) or 0

    def neighbours_bulk(self, chunk_ids: list[int]) -> dict[int, list[str]]:
        """Adjacent chunk texts for many chunks in one round-trip.

        Retrieval routinely returns several chunks from the same document, so
        the per-chunk query was both N+1 and largely redundant.
        """
        if not chunk_ids:
            return {}
        targets = {
            row.id: row
            for row in self.session.scalars(select(db.Chunk).where(db.Chunk.id.in_(chunk_ids)))
        }
        if not targets:
            return {}

        wanted: set[tuple[int, int]] = set()
        for chunk in targets.values():
            wanted.add((chunk.document_id, chunk.ordinal - 1))
            wanted.add((chunk.document_id, chunk.ordinal + 1))

        document_ids = {chunk.document_id for chunk in targets.values()}
        ordinals = {ordinal for _, ordinal in wanted}
        by_key: dict[tuple[int, int], str] = {}
        for row in self.session.scalars(
            select(db.Chunk).where(
                db.Chunk.document_id.in_(document_ids),
                db.Chunk.ordinal.in_(ordinals),
            )
        ):
            by_key[(row.document_id, row.ordinal)] = row.text

        result: dict[int, list[str]] = {}
        for chunk_id, chunk in targets.items():
            around = [
                by_key.get((chunk.document_id, chunk.ordinal - 1)),
                by_key.get((chunk.document_id, chunk.ordinal + 1)),
            ]
            result[chunk_id] = [text for text in around if text]
        return result

    def neighbours(self, chunk_id: int) -> list[str]:
        """Adjacent chunk texts, for the §7.7 unexpanded path."""
        chunk = self.session.get(db.Chunk, chunk_id)
        if chunk is None:
            return []
        rows = self.session.scalars(
            select(db.Chunk)
            .where(
                db.Chunk.document_id == chunk.document_id,
                db.Chunk.ordinal.in_([chunk.ordinal - 1, chunk.ordinal + 1]),
            )
            .order_by(db.Chunk.ordinal)
        )
        return [row.text for row in rows]


class ConfigRepo:
    """`system_config` (§12). Every value is admin-editable at runtime."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, key: str, default: Any = None) -> Any:
        row = self.session.get(db.SystemConfig, key)
        return row.value if row is not None else default

    def set(self, key: str, value: Any) -> None:
        row = self.session.get(db.SystemConfig, key)
        if row is None:
            self.session.add(db.SystemConfig(key=key, value=value))
        else:
            row.value = value
            row.updated_at = datetime.now(UTC)
        self.session.flush()

    def all(self) -> dict[str, Any]:
        return {row.key: row.value for row in self.session.scalars(select(db.SystemConfig))}


class JobRepo:
    """Ingest job rows, including live progress.

    ``progress_factory`` is the reason this class is not a plain repository.
    Ingest runs inside one transaction that commits only at the end, so a
    progress update written on the ingest's own session is invisible to every
    other connection until the upload has already finished — the admin's
    progress card would sit empty and then jump straight to "done".

    When a factory is supplied, ``update`` writes the row on its **own** session
    and commits immediately, so progress is observable while the work happens.
    That is deliberately outside the ingest transaction: a job row is a
    progress side-channel, and committing it must never drag a half-written
    document along with it. If the ingest later fails and rolls back, the job
    row correctly survives showing how far it got.
    """

    def __init__(self, session: Session, *, progress_factory: Any = None) -> None:
        self.session = session
        self.progress_factory = progress_factory

    def create(self, filename: str) -> db.IngestJob:
        """Create the job row, committed independently when possible.

        The commit is not optional bookkeeping. Progress updates are written on
        a *separate* session, and a separate session cannot see a row that the
        ingest transaction has not committed — ``session.get`` returns ``None``
        and every subsequent update silently does nothing. Observed exactly
        that: the job sat at ``queued / 0%`` for a whole ingest that succeeded.

        The row therefore lives outside the ingest transaction from the start,
        which is also what makes a failed ingest leave a job row explaining why
        rather than rolling the evidence back with the work.
        """
        if self.progress_factory is not None:
            with self.progress_factory() as session:
                job = db.IngestJob(filename=filename, state="queued", progress=0.0)
                session.add(job)
                session.commit()
                # `expire_on_commit=False` on the factory, so `job.id` survives.
                return job
        job = db.IngestJob(filename=filename, state="queued", progress=0.0)
        self.session.add(job)
        self.session.flush()
        return job

    def update(
        self,
        job_id: int,
        *,
        state: str | None = None,
        stage_detail: str | None = None,
        progress: float | None = None,
        error: str | None = None,
        document_id: int | None = None,
        items_done: int | None = None,
        items_total: int | None = None,
    ) -> None:
        if self.progress_factory is not None:
            # `document_id` is the one field that must NOT go out on the
            # progress session: it references a document row that still lives
            # inside the caller's uncommitted transaction, so an outside
            # connection fails the foreign key —
            #   Key (document_id)=(51) is not present in table "documents"
            # It belongs to the ingest's atomic result, not to the progress
            # side-channel, and is written on the caller's own session.
            if document_id is not None:
                self._apply(self.session, job_id, document_id=document_id)

            if any(
                field is not None
                for field in (state, stage_detail, progress, error, items_done, items_total)
            ):
                with self.progress_factory() as session:
                    self._apply(
                        session,
                        job_id,
                        state=state,
                        stage_detail=stage_detail,
                        progress=progress,
                        error=error,
                        items_done=items_done,
                        items_total=items_total,
                    )
                    session.commit()
            return
        self._apply(
            self.session,
            job_id,
            state=state,
            stage_detail=stage_detail,
            progress=progress,
            error=error,
            document_id=document_id,
            items_done=items_done,
            items_total=items_total,
        )

    def _apply(
        self,
        session: Session,
        job_id: int,
        *,
        state: str | None = None,
        stage_detail: str | None = None,
        progress: float | None = None,
        error: str | None = None,
        document_id: int | None = None,
        items_done: int | None = None,
        items_total: int | None = None,
    ) -> None:
        job = session.get(db.IngestJob, job_id)
        if job is None:
            return
        if items_done is not None:
            job.items_done = items_done
        if items_total is not None:
            job.items_total = items_total
        if state is not None:
            job.state = state
            if state == "queued":
                job.started_at = None
            elif job.started_at is None:
                job.started_at = datetime.now(UTC)
            if state in {"done", "failed", "needs_review"}:
                job.finished_at = datetime.now(UTC)
        if stage_detail is not None:
            job.stage_detail = stage_detail
        if progress is not None:
            job.progress = progress
        if error is not None:
            job.error = error
        if document_id is not None:
            job.document_id = document_id
        session.flush()

    # `now()` in Postgres is *transaction* time, not statement time, so several
    # jobs created in one transaction share a created_at exactly. Ordering by
    # id as well makes "most recent" mean insertion order rather than whatever
    # the planner happens to return.
    _NEWEST_FIRST = (db.IngestJob.created_at.desc(), db.IngestJob.id.desc())

    def active(self) -> db.IngestJob | None:
        """The job currently blocking chat (§2.6)."""
        return self.session.scalar(
            select(db.IngestJob)
            .where(db.IngestJob.state.notin_(["done", "failed", "needs_review"]))
            .order_by(*self._NEWEST_FIRST)
        )

    def recent(self, limit: int = 50) -> list[db.IngestJob]:
        return list(
            self.session.scalars(select(db.IngestJob).order_by(*self._NEWEST_FIRST).limit(limit))
        )


class QueryRunRepo:
    #: Same reason as JobRepo: two runs can share a timestamp, and the log is
    #: read as a sequence, so ties must break on insertion order.
    _NEWEST_FIRST = (db.QueryRun.created_at.desc(), db.QueryRun.id.desc())

    def __init__(self, session: Session) -> None:
        self.session = session

    def recent(self, limit: int = 50, offset: int = 0) -> list[db.QueryRun]:
        """A page of the log, newest first.

        Every row here was already being written on every query — the table has
        been accumulating since Phase 1 with nothing reading it back. This adds
        the read, not the collection.
        """
        return list(
            self.session.scalars(
                select(db.QueryRun).order_by(*self._NEWEST_FIRST).limit(limit).offset(offset)
            )
        )

    def count(self) -> int:
        """Total rows, so the log can say how much it is not showing."""
        return self.session.scalar(select(func.count()).select_from(db.QueryRun)) or 0

    def get(self, run_id: int) -> db.QueryRun | None:
        return self.session.get(db.QueryRun, run_id)

    def create(
        self,
        *,
        query: str,
        as_of_date: Any,
        router_output: dict[str, Any],
        trace: dict[str, Any],
        answer: str | None,
        dropped_claims: Any,
        latency_ms: dict[str, float],
        chat_model: str | None,
    ) -> db.QueryRun:
        run = db.QueryRun(
            query=query,
            as_of_date=as_of_date,
            router_output=router_output,
            trace=trace,
            answer=answer,
            dropped_claims=dropped_claims,
            latency_ms=latency_ms,
            chat_model=chat_model,
        )
        self.session.add(run)
        self.session.flush()
        return run


class ResetRepo:
    """Blank the stores an operator can refill by uploading (§7.10a).

    Exists so a pilot can start from a known-empty state. Deliberately narrow:
    it clears **content**, never configuration. Model roles, tuning values and
    the admin credentials survive, because a reset that logged the operator out
    or reverted the model selection would be a different and much worse tool.

    Order matters. `documents.superseded_by_id` is self-referential and
    `chunks`/`sections` point back at `documents`, so children go first and the
    self-reference is broken before the parent rows are removed.
    """

    def __init__(self, session: Session) -> None:
        self.session = session

    def counts(self) -> dict[str, int]:
        """What a reset would remove. Shown before anything is deleted."""
        return {
            "documents": self.session.scalar(select(func.count()).select_from(db.Document)) or 0,
            "sections": self.session.scalar(select(func.count()).select_from(db.Section)) or 0,
            "chunks": self.session.scalar(select(func.count()).select_from(db.Chunk)) or 0,
            "catalog_datasets": self.session.scalar(
                select(func.count()).select_from(db.CatalogDataset)
            )
            or 0,
            "catalog_rows": self.session.scalar(select(func.count()).select_from(db.CatalogRow))
            or 0,
            "ingest_jobs": self.session.scalar(select(func.count()).select_from(db.IngestJob)) or 0,
            "query_runs": self.session.scalar(select(func.count()).select_from(db.QueryRun)) or 0,
        }

    def clear_documents(self) -> None:
        """Documents, their sections and chunks — and therefore every vector.

        The embeddings live on `chunks.embedding`, so clearing chunks *is*
        clearing the vector store; there is no separate index to purge.
        """
        # Jobs reference documents; they are upload records for content that is
        # about to stop existing, so they go with it regardless of the flag.
        self.session.execute(delete(db.IngestJob))
        self.session.execute(delete(db.DocumentSupersedes))
        self.session.execute(delete(db.Chunk))
        self.session.execute(delete(db.Section))
        # Break the self-reference before deleting, or Postgres refuses the row
        # that another surviving row still points at.
        self.session.execute(db.Document.__table__.update().values(superseded_by_id=None))
        self.session.execute(delete(db.Document))

    def clear_catalog(self) -> None:
        self.session.execute(delete(db.CatalogRow))
        self.session.execute(delete(db.CatalogField))
        self.session.execute(delete(db.CatalogDataset))

    def clear_query_log(self) -> None:
        self.session.execute(delete(db.QueryRun))
