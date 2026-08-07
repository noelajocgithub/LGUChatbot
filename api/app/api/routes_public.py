"""Public routes. No authentication, and no admin affordance of any kind (§7.9)."""

from __future__ import annotations

import json
import logging
import queue
import threading
from datetime import date
from typing import Any

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import text

from app.adapters.postgres.repositories import ChunkRepo, DocumentRepo, JobRepo
from app.api.deps import ContainerDep, DbDep, SettingsDep
from app.config import LGU_NAME
from app.services.ingest_service import IngestBusy

logger = logging.getLogger("lgu_kb")

router = APIRouter(prefix="/api", tags=["public"])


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
        components.append(HealthComponent(name="database", ok=False, detail=type(exc).__name__))

    stored_dim: int | None = None
    try:
        row = db.execute(
            text("SELECT value FROM system_config WHERE key = 'embed_dim'")
        ).scalar_one_or_none()
        stored_dim = int(row) if row is not None else None
    except Exception:
        stored_dim = None

    # A dimension mismatch silently corrupts the HNSW index (§2.3), so it is
    # surfaced as a hard component failure rather than a warning.
    dim_ok = stored_dim is not None and stored_dim == settings.embed_dim
    components.append(
        HealthComponent(
            name="embed_dim",
            ok=dim_ok,
            detail=(
                f"configured {settings.embed_dim}, stored {stored_dim}"
                if not dim_ok
                else str(stored_dim)
            ),
        )
    )

    auth_problems = settings.auth_problems()
    components.append(
        HealthComponent(
            name="admin_auth",
            ok=not auth_problems,
            detail="; ".join(auth_problems) or None,
        )
    )

    # Chat and routing are hosted (DECISIONS 2026-08-06-02). Reported as its own
    # component so "the admin login is fine but chat cannot run" is legible at a
    # glance — they are different failures with different remedies.
    llm_problems = settings.llm_problems()
    components.append(
        HealthComponent(
            name="openrouter",
            ok=not llm_problems,
            detail="; ".join(llm_problems) or settings.openrouter_host,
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

    return _chat_payload(result)


def _chat_payload(result: Any) -> ChatResponse:
    """Build the public answer payload.

    Shared by ``/api/chat`` and ``/api/chat/stream`` so the two cannot drift. A
    streaming client and a blocking client must receive the same answer; the
    only difference between them should be *when* it arrives.
    """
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


# --------------------------------------------------------------------------- #
# Streaming chat — the same answer, with progress
# --------------------------------------------------------------------------- #
#
# A query takes ~10s, and 69% of that is a single stage (generation). A user
# watching a disabled input for ten seconds cannot tell a working system from a
# broken one — that is how this was first reported.
#
# The pipeline is synchronous and stays that way. It runs on a worker thread and
# pushes each completed stage onto a queue, which this generator drains into
# Server-Sent Events. Nothing in `core/` or `services/` knows it is being
# watched: every stage already calls `trace.add()`, which is the only hook this
# needs.
#
# `/api/chat` is unchanged and still the contract for anything that does not
# want a stream.

#: What each stage is called in front of a resident. The stage names are
#: internal vocabulary; "vector" and "rrf" mean nothing to someone asking about
#: a business permit.
STAGE_LABELS: dict[str, str] = {
    "router": "Understanding the question",
    "vector": "Searching by meaning",
    "keyword": "Searching by keyword",
    "reference": "Checking ordinance numbers",
    "catalog": "Checking the service catalogue",
    "fusion": "Combining results",
    "rerank": "Ranking the best passages",
    "assembly": "Reading the passages",
    "generate": "Writing the answer",
}

#: Emitted so the client can show the whole list up front, greyed, and light
#: each one as it completes. A list that grows one item at a time gives no
#: sense of how much is left.
STAGE_ORDER = list(STAGE_LABELS)


def _sse(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload)}\n\n"


@router.post("/chat/stream")
def chat_stream(payload: ChatRequest, container: ContainerDep, db: DbDep) -> Any:
    """The same answer as ``/api/chat``, preceded by stage events.

    Event types: ``start``, ``stage``, ``answer``, ``indexing``, ``error``.
    The client must treat ``answer`` as authoritative and ignore stage events
    entirely if it wishes — they carry no information the answer lacks.
    """
    service = container.query_service(db)
    as_of = payload.as_of or container.clock.today()

    events: queue.Queue = queue.Queue()
    DONE = object()

    def on_stage(stage: Any) -> None:
        events.put(
            (
                "stage",
                {
                    "stage": stage.stage,
                    "label": STAGE_LABELS.get(stage.stage, stage.stage),
                    "took_ms": round(stage.took_ms, 1),
                },
            )
        )

    def run() -> None:
        try:
            result = service.answer(payload.message, today=as_of, on_stage=on_stage)
            events.put(("answer", _chat_payload(result).model_dump(mode="json")))
        except IngestBusy as busy:
            job = JobRepo(db).active()
            events.put(
                (
                    "indexing",
                    {
                        "detail": "Indexing in progress — chat resumes when it finishes.",
                        "filename": busy.current,
                        "progress": float(job.progress) if job and job.progress else None,
                    },
                )
            )
        except Exception as exc:  # pragma: no cover - defensive
            logger.exception("streaming chat failed")
            events.put(("error", {"detail": f"{type(exc).__name__}: {exc}"}))
        finally:
            events.put(DONE)

    def stream():
        # Sent before any work starts, so the client can render the full step
        # list immediately rather than after the first stage completes.
        steps = [{"stage": name, "label": STAGE_LABELS[name]} for name in STAGE_ORDER]
        yield _sse("start", {"steps": steps})
        worker = threading.Thread(target=run, name="chat-stream", daemon=True)
        worker.start()
        while True:
            item = events.get()
            if item is DONE:
                break
            event, data = item
            yield _sse(event, data)
        worker.join(timeout=1)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        # Without this an intermediary may buffer the whole response and defeat
        # the entire point of streaming it.
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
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
