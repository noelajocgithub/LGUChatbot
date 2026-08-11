"""Public routes. No authentication, and no admin affordance of any kind (§7.9)."""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.adapters.postgres.repositories import ChunkRepo, DocumentRepo, JobRepo
from app.api.deps import ContainerDep, DbDep, SettingsDep
from app.config import LGU_NAME
from app.services.ingest_service import IngestBusy

logger = logging.getLogger("lgu_kb.api")

router = APIRouter(prefix="/api", tags=["public"])


def _abandon_transaction(db: Session) -> None:
    """Clear a failed transaction so the next probe — and the commit in
    ``get_db`` — does not fail with ``PendingRollbackError``. A health endpoint
    that 500s because it found a problem reports nothing at all.
    """
    try:
        db.rollback()
    except Exception as exc:  # pragma: no cover - the connection is already gone
        logger.warning("could not roll back after a failed health probe: %s", exc)


class HealthComponent(BaseModel):
    name: str
    ok: bool
    detail: str | None = None


class HealthResponse(BaseModel):
    ok: bool
    lgu_name: str
    app_env: str
    components: list[HealthComponent]
    problems: list[str]


@router.get("/health", response_model=HealthResponse)
def health(settings: SettingsDep, db: DbDep) -> Any:
    """Probe summary (GATE 0 item 2).

    Reports rather than raises: during setup, a health endpoint that answers and
    names the problem is far more useful than a process that refuses to start.
    """
    components: list[HealthComponent] = []

    try:
        db.execute(text("SELECT 1"))
        components.append(HealthComponent(name="database", ok=True))
    except Exception as exc:  # pragma: no cover - exercised by hand at GATE 0
        logger.error("health: database probe failed: %s", exc, exc_info=True)
        _abandon_transaction(db)
        components.append(HealthComponent(name="database", ok=False, detail=type(exc).__name__))

    stored_dim: int | None = None
    unreadable: str | None = None
    try:
        row = db.execute(
            text("SELECT value FROM system_config WHERE key = 'embed_dim'")
        ).scalar_one_or_none()
        stored_dim = int(row) if row is not None else None
    except Exception as exc:
        # "Could not be read" and "was never written" need different fixes, so
        # the failure is named rather than collapsed into a missing value.
        logger.warning("could not read the stored embed_dim: %s", exc, exc_info=True)
        _abandon_transaction(db)
        unreadable = f"{type(exc).__name__}: {exc}"

    # A dimension mismatch silently corrupts the HNSW index (§2.3), so it is
    # surfaced as a hard component failure rather than a warning.
    dim_ok = stored_dim is not None and stored_dim == settings.embed_dim
    if unreadable is not None:
        dim_detail = f"configured {settings.embed_dim}, stored value unreadable: {unreadable}"
    elif dim_ok:
        dim_detail = str(stored_dim)
    else:
        dim_detail = f"configured {settings.embed_dim}, stored {stored_dim}"
    components.append(
        HealthComponent(
            name="embed_dim",
            ok=dim_ok,
            detail=dim_detail,
        )
    )

    components.append(
        HealthComponent(
            name="admin_auth",
            ok=not settings.problems,
            detail="; ".join(settings.problems) or None,
        )
    )

    return HealthResponse(
        ok=all(c.ok for c in components),
        lgu_name=LGU_NAME,
        app_env=settings.app_env,
        components=components,
        problems=list(settings.problems),
    )


# --------------------------------------------------------------------------- #
# Chat
# --------------------------------------------------------------------------- #


class SourceOut(BaseModel):
    """One stamped source: a document excerpt, or a structured service row."""

    label: str
    #: "chunk" renders on the provenance rail; "catalog" renders as a card (§9.4).
    source_kind: str = "chunk"
    text: str
    data: dict[str, Any] | None = None
    dataset: str | None = None
    valid_from: str | None = None
    valid_until: str | None = None
    document_id: int | None = None
    title: str | None = None
    reference_no: str | None = None
    status: str | None = None
    effective_date: str | None = None
    #: The date is the earliest possible one, not an exact date. The rail must
    #: say so (DECISIONS 2026-08-04-06).
    effective_date_is_approximate: bool = False
    heading_path: str | None = None
    page: int | None = None


class ClaimOut(BaseModel):
    text: str
    sources: list[str]


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    #: Overrides the clock, for reproducing a dated question.
    as_of: date | None = None


class ChatResponse(BaseModel):
    answer: str
    claims: list[ClaimOut]
    sources: list[SourceOut]
    query_id: str
    as_of: date
    intent: str
    router_fallback: bool
    has_lapsed_sources: bool


class IndexingResponse(BaseModel):
    """The 409 body. A real product state, not an error (§2.6)."""

    detail: str
    filename: str | None = None
    progress: float | None = None


@router.post(
    "/chat",
    response_model=ChatResponse,
    responses={409: {"model": IndexingResponse, "description": "Indexing in progress"}},
)
def chat(payload: ChatRequest, container: ContainerDep, db: DbDep) -> Any:
    """Answer a question. Public — this is the user surface."""
    service = container.query_service(db)
    as_of = payload.as_of or container.clock.today()

    try:
        result = service.answer(payload.message, today=as_of)
    except IngestBusy as busy:
        job = JobRepo(db).active()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "detail": "Indexing in progress — chat resumes when it finishes.",
                "filename": busy.current,
                "progress": float(job.progress) if job and job.progress else None,
            },
        ) from busy

    claims = (
        [ClaimOut(text=c.text, sources=c.sources) for c in result.guard_result.kept]
        if result.guard_result
        else []
    )
    return ChatResponse(
        answer=result.answer,
        claims=claims,
        sources=[
            SourceOut(
                label=s.label,
                text=s.text,
                document_id=s.document_id,
                title=s.title,
                reference_no=s.reference_no,
                status=s.status,
                effective_date=s.effective_date,
                effective_date_is_approximate=s.effective_date_is_approximate,
                heading_path=s.heading_path,
                page=s.page,
                source_kind=s.source_kind,
                data=s.data or None,
                dataset=s.dataset,
                valid_from=s.valid_from,
                valid_until=s.valid_until,
            )
            for s in result.sources
        ],
        query_id=result.trace.query_id,
        as_of=result.decision.as_of_date,
        intent=result.decision.intent,
        router_fallback=result.decision.fallback,
        has_lapsed_sources=result.context.has_lapsed_sources,
    )


class IndexStatus(BaseModel):
    """Lets the user surface show the banner without polling chat."""

    indexing: bool
    filename: str | None = None
    progress: float | None = None
    document_count: int
    chunk_count: int


@router.get("/status", response_model=IndexStatus)
def index_status(container: ContainerDep, db: DbDep) -> Any:
    job = JobRepo(db).active()
    return IndexStatus(
        indexing=container.lock.busy,
        filename=container.lock.current,
        progress=float(job.progress) if job and job.progress else None,
        document_count=DocumentRepo(db).count(),
        chunk_count=ChunkRepo(db).count(),
    )
