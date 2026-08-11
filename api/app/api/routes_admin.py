"""Admin routes. Every one depends on `require_admin` except login itself."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, File, Form, HTTPException, Query, Response, UploadFile, status
from pydantic import BaseModel, Field

from app.adapters.postgres.repositories import (
    ChunkRepo,
    ConfigRepo,
    DocumentRepo,
    JobRepo,
    QueryRunRepo,
    ResetRepo,
)
from app.api.deps import AdminDep, ContainerDep, DbDep, SessionPolicyDep, SettingsDep
from app.api.session import COOKIE_NAME, cookie_kwargs, issue
from app.auth import verify_password
from app.config import LGU_NAME
from app.services.ingest_service import IngestBusy

router = APIRouter(prefix="/api/admin", tags=["admin"])


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=1, max_length=1024)


class LoginResponse(BaseModel):
    username: str


class WhoAmIResponse(BaseModel):
    username: str
    lgu_name: str


@router.post("/login", response_model=LoginResponse)
def login(
    payload: LoginRequest,
    response: Response,
    settings: SettingsDep,
    policy: SessionPolicyDep,
) -> Any:
    """Authenticate and set the session cookie.

    Deliberately not guarded by `require_admin` — it is how a session is
    obtained. The structural test that enumerates admin routes excludes exactly
    this path and nothing else.
    """
    if not settings.admin_username or not settings.admin_password_hash:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Admin credentials are not configured",
        )

    # Verify the password even when the username is wrong, so that response
    # timing does not reveal whether the username exists.
    password_ok = verify_password(payload.password, settings.admin_password_hash)
    if payload.username != settings.admin_username or not password_ok:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
        )

    response.set_cookie(COOKIE_NAME, issue(policy, payload.username), **cookie_kwargs(policy))
    return LoginResponse(username=payload.username)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(response: Response, policy: SessionPolicyDep, admin: AdminDep) -> None:
    response.delete_cookie(COOKIE_NAME, path="/")


@router.get("/whoami", response_model=WhoAmIResponse)
def whoami(admin: AdminDep, response: Response, policy: SessionPolicyDep) -> Any:
    """Confirm the session and slide its expiry.

    Re-issuing the cookie on each authenticated request is what makes the
    8-hour lifetime *sliding* rather than absolute (§2.7). Declaring
    ``response: Response`` lets FastAPI merge these cookies into the real
    response; ``request.state`` carries no response object.
    """
    response.set_cookie(COOKIE_NAME, issue(policy, admin), **cookie_kwargs(policy))
    return WhoAmIResponse(username=admin, lgu_name=LGU_NAME)


# --------------------------------------------------------------------------- #
# Documents and ingestion (§7.10a)
# --------------------------------------------------------------------------- #


class DocumentOut(BaseModel):
    id: int
    title: str
    reference_no: str | None
    doc_type: str
    status: str
    effective_date: date | None
    effective_date_is_approximate: bool
    expiry_date: date | None
    superseded_by_id: int | None
    metadata_source: str
    metadata_confidence: float | None
    chunk_count: int
    source_filename: str
    uploaded_at: datetime
    notes: str | None


class UploadResult(BaseModel):
    document_id: int | None = None
    job_id: int | None = None
    filename: str
    ok: bool
    title: str | None = None
    reference_no: str | None = None
    status: str | None = None
    sections: int = 0
    chunks: int = 0
    needs_review: bool = False
    supersedes: list[str] = Field(default_factory=list)
    demoted: list[int] = Field(default_factory=list)
    error: str | None = None


@router.post("/documents", response_model=list[UploadResult])
def upload_documents(
    files: Annotated[list[UploadFile], File()],
    admin: AdminDep,
    container: ContainerDep,
    db: DbDep,
) -> Any:
    """Upload and index files.

    Each file is reported independently: one bad file in a drag-and-drop of
    twenty must not discard the other nineteen, and the admin needs to see
    which one failed and why (§7.10a).
    """
    service = container.ingest_service(db)
    results: list[UploadResult] = []

    for upload in files:
        name = upload.filename or "unnamed"
        try:
            data = upload.file.read()
            outcome = service.ingest_bytes(data, filename=name, today=container.clock.today())
            results.append(
                UploadResult(
                    document_id=outcome.document_id,
                    job_id=outcome.job_id,
                    filename=name,
                    ok=True,
                    title=outcome.title,
                    reference_no=outcome.reference_no,
                    status=outcome.status,
                    sections=outcome.sections,
                    chunks=outcome.chunks,
                    needs_review=outcome.needs_review,
                    supersedes=outcome.supersedes,
                    demoted=outcome.demoted,
                )
            )
        except IngestBusy as busy:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Another indexing job is running: {busy.current}",
            ) from busy
        except Exception as exc:
            results.append(UploadResult(filename=name, ok=False, error=str(exc)))
    return results


@router.get("/documents", response_model=list[DocumentOut])
def list_documents(admin: AdminDep, db: DbDep) -> Any:
    chunks = ChunkRepo(db)
    return [
        DocumentOut(
            id=d.id,
            title=d.title,
            reference_no=d.reference_no,
            doc_type=d.doc_type,
            status=d.status,
            effective_date=d.effective_date,
            effective_date_is_approximate=d.effective_date_is_approximate,
            expiry_date=d.expiry_date,
            superseded_by_id=d.superseded_by_id,
            metadata_source=d.metadata_source,
            metadata_confidence=d.metadata_confidence,
            chunk_count=chunks.count_for(d.id),
            source_filename=d.source_filename,
            uploaded_at=d.uploaded_at,
            notes=d.notes,
        )
        for d in DocumentRepo(db).list_all()
    ]


@router.delete("/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(document_id: int, admin: AdminDep, db: DbDep) -> None:
    repo = DocumentRepo(db)
    if repo.get(document_id) is None:
        raise HTTPException(status_code=404, detail="No such document")
    repo.delete(document_id)


class JobOut(BaseModel):
    id: int
    filename: str
    state: str
    stage_detail: str | None
    progress: float | None
    #: Item counts behind the percentage, so the admin can show "370 / 598"
    #: rather than a bar alone. Null before the count is known.
    items_done: int | None
    items_total: int | None
    error: str | None
    document_id: int | None
    created_at: datetime


@router.get("/jobs", response_model=list[JobOut])
def list_jobs(admin: AdminDep, db: DbDep) -> Any:
    """Per-file live pipeline state, with the failing stage named on error."""
    return [
        JobOut(
            id=j.id,
            filename=j.filename,
            state=j.state,
            stage_detail=j.stage_detail,
            progress=float(j.progress) if j.progress is not None else None,
            items_done=j.items_done,
            items_total=j.items_total,
            error=j.error,
            document_id=j.document_id,
            created_at=j.created_at,
        )
        for j in JobRepo(db).recent()
    ]


# --------------------------------------------------------------------------- #
# Retrieval inspector (§7.10b)
# --------------------------------------------------------------------------- #


class InspectRequest(BaseModel):
    query: str = Field(min_length=1, max_length=4000)
    as_of: date | None = None


class InspectResponse(BaseModel):
    """The §4.5 Trace for a query run live, right now.

    Distinct from the query log below, which reads back runs that already
    happened — including the ones real users asked, which is the point.
    """

    query_id: str
    answer: str
    trace: dict[str, Any]
    dropped_claims: list[dict[str, Any]]
    reranker: str
    chat_model: str | None


@router.post("/inspect", response_model=InspectResponse)
def inspect(payload: InspectRequest, admin: AdminDep, container: ContainerDep, db: DbDep) -> Any:
    service = container.query_service(db)
    try:
        result = service.answer(payload.query, today=payload.as_of or container.clock.today())
    except IngestBusy as busy:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(busy)) from busy
    return InspectResponse(
        query_id=result.trace.query_id,
        answer=result.answer,
        trace=result.trace.to_dict(),
        dropped_claims=result.dropped_claims,
        reranker=getattr(container.reranker, "name", "unknown"),
        chat_model=result.chat_model,
    )


# --------------------------------------------------------------------------- #
# Reset — blanking the content stores so a pilot can start clean
# --------------------------------------------------------------------------- #
#
# Deliberately narrow. It clears **content an operator can put back by
# uploading**, and never configuration: model roles, tuning values and the
# admin credentials survive. A reset that logged the operator out or reverted
# the model selection would be a different and much worse tool.
#
# There is no undo and no backup. The confirmation phrase is therefore typed,
# not clicked, matching the embedding-model change (§7.10c) — the only other
# action in this app that destroys work.

RESET_PHRASE = "delete all data"


class ResetRequest(BaseModel):
    #: Documents, sections, chunks — and therefore every vector, since the
    #: embeddings live on `chunks.embedding`. Ingest job history goes with them,
    #: being upload records for content that will no longer exist.
    documents: bool = False
    #: Datasets, their field mappings and their rows.
    catalog: bool = False
    #: Past questions and answers. Not "uploaded" data, so it is opt-in: it is
    #: also the diagnostic history for anything being investigated.
    query_log: bool = False
    confirm: str | None = None


class ResetResponse(BaseModel):
    """What was removed. Counts are read *before* deleting, so the operator
    sees what actually went rather than a row of zeroes."""

    deleted: dict[str, int]
    kept: list[str]


@router.get("/reset", response_model=dict)
def reset_preview(admin: AdminDep, db: DbDep) -> Any:
    """What a reset would remove. Nothing is deleted by this call."""
    return {"counts": ResetRepo(db).counts(), "phrase": RESET_PHRASE}


@router.post("/reset", response_model=ResetResponse)
def reset(payload: ResetRequest, admin: AdminDep, db: DbDep) -> Any:
    if payload.confirm != RESET_PHRASE:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Type {RESET_PHRASE!r} to confirm. Nothing was deleted.",
        )
    if not (payload.documents or payload.catalog or payload.query_log):
        raise HTTPException(
            status_code=422, detail="Select at least one thing to clear. Nothing was deleted."
        )

    repo = ResetRepo(db)
    before = repo.counts()
    deleted: dict[str, int] = {}

    if payload.documents:
        repo.clear_documents()
        deleted.update(
            {
                "documents": before["documents"],
                "sections": before["sections"],
                "chunks": before["chunks"],
                "ingest_jobs": before["ingest_jobs"],
            }
        )
    if payload.catalog:
        repo.clear_catalog()
        deleted.update(
            {
                "catalog_datasets": before["catalog_datasets"],
                "catalog_rows": before["catalog_rows"],
            }
        )
    if payload.query_log:
        repo.clear_query_log()
        deleted["query_runs"] = before["query_runs"]

    db.commit()
    return ResetResponse(
        deleted=deleted,
        kept=["model roles", "tuning configuration", "admin credentials"],
    )


# --------------------------------------------------------------------------- #
# Query log — what was actually asked, and what was actually answered
# --------------------------------------------------------------------------- #
#
# §13 lists "a stored query-history browser" as a non-goal, and until now the
# inspector honoured that by only ever showing a query run live. The operator
# asked for this deliberately: the inspector answers "why did *this* query
# behave that way", and cannot answer "what are people asking, and are we
# answering them" — which is the question that decides what to ingest next.
#
# Nothing new is collected. `query_runs` has been written on every query since
# Phase 1 with nothing reading it back; this is the read.


class QueryRunSummary(BaseModel):
    """One row of the log. Deliberately not the trace — that is a click away.

    Carries enough to triage without opening anything: an empty answer or a
    high drop count is a bad answer visible at a glance.
    """

    id: int
    query: str
    answer_preview: str | None
    as_of_date: date
    intent: str | None
    chat_model: str | None
    total_ms: float | None
    #: Which stage dominated this run, so "why was it slow" is answerable while
    #: scanning rather than only after opening the row. The answer is not always
    #: the same one — reranking dominated with a local chat model, generation
    #: dominates with a hosted one.
    slowest_stage: str | None
    slowest_ms: float | None
    #: Every step's duration, keyed by stage name, so the log can give each step
    #: its own column. Carried on the *summary* rather than left to the detail
    #: because the question it answers — "is this step slow on every query or
    #: just this one" — is a comparison down a column, and a per-run detail view
    #: structurally cannot answer it.
    stage_ms: dict[str, float]
    dropped_count: int
    kept_count: int
    created_at: datetime


class QueryRunPage(BaseModel):
    runs: list[QueryRunSummary]
    total: int


class QueryRunDetail(BaseModel):
    """One run in full: the prompt, the response, and the reasoning between."""

    id: int
    query: str
    answer: str | None
    as_of_date: date
    router_output: dict[str, Any]
    trace: dict[str, Any]
    dropped_claims: list[dict[str, Any]]
    latency_ms: dict[str, Any]
    chat_model: str | None
    created_at: datetime


def _generate_stage(trace: dict[str, Any]) -> dict[str, Any]:
    for stage in trace.get("stages", []) or []:
        if stage.get("stage") == "generate":
            return stage
    return {}


def _stage_ms(trace: dict[str, Any]) -> dict[str, float]:
    """Duration per stage. Later stages of a repeated name win, which only
    happens for the relaxed-retry retrievers, and those carry a distinct
    ``:relaxed`` suffix — so in practice nothing collides."""
    return {
        str(stage.get("stage")): round(float(stage.get("took_ms") or 0.0), 2)
        for stage in trace.get("stages", []) or []
        if stage.get("took_ms") is not None
    }


def _slowest_stage(trace: dict[str, Any]) -> tuple[str | None, float | None]:
    """The stage that took longest. ``None`` when a run recorded no timings."""
    timed = [
        (str(stage.get("stage")), float(stage.get("took_ms") or 0.0))
        for stage in trace.get("stages", []) or []
        if stage.get("took_ms") is not None
    ]
    if not timed:
        return None, None
    name, took = max(timed, key=lambda pair: pair[1])
    return name, round(took, 1)


def _summarise(run: Any) -> QueryRunSummary:
    trace = run.trace or {}
    output = _generate_stage(trace).get("output") or {}
    slowest_stage, slowest_ms = _slowest_stage(trace)
    answer = run.answer or None
    return QueryRunSummary(
        id=run.id,
        query=run.query,
        # Truncated here rather than in the browser: the log lists 50 rows and
        # the full answers are the bulk of the payload.
        answer_preview=(answer[:200] if answer else None),
        as_of_date=run.as_of_date,
        intent=(run.router_output or {}).get("intent"),
        chat_model=run.chat_model,
        total_ms=(run.trace or {}).get("total_ms"),
        slowest_stage=slowest_stage,
        slowest_ms=slowest_ms,
        stage_ms=_stage_ms(trace),
        dropped_count=len(output.get("dropped") or []),
        kept_count=len(output.get("kept") or []),
        created_at=run.created_at,
    )


@router.get("/query-runs", response_model=QueryRunPage)
def list_query_runs(
    admin: AdminDep,
    db: DbDep,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> Any:
    repo = QueryRunRepo(db)
    return QueryRunPage(
        runs=[_summarise(run) for run in repo.recent(limit=limit, offset=offset)],
        total=repo.count(),
    )


@router.get("/query-runs/{run_id}", response_model=QueryRunDetail)
def get_query_run(run_id: int, admin: AdminDep, db: DbDep) -> Any:
    run = QueryRunRepo(db).get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="No such query run")
    dropped = run.dropped_claims
    return QueryRunDetail(
        id=run.id,
        query=run.query,
        answer=run.answer,
        as_of_date=run.as_of_date,
        router_output=run.router_output or {},
        trace=run.trace or {},
        # Written as a JSONB list, but a null column and a stray dict both
        # reach here from older rows; the browser must not have to care.
        dropped_claims=dropped if isinstance(dropped, list) else [],
        latency_ms=run.latency_ms or {},
        chat_model=run.chat_model,
        created_at=run.created_at,
    )


# --------------------------------------------------------------------------- #
# Models and memory (§7.10c, §2.6)
# --------------------------------------------------------------------------- #


class ModelInfo(BaseModel):
    name: str
    size_gb: float
    parameter_size: str | None = None
    capabilities: list[str] = Field(default_factory=list)
    #: "openrouter" or "ollama". The roles no longer live in one place
    #: (DECISIONS 2026-08-06-02), so the panel must not offer a hosted model for
    #: the embed role or bge-m3 for chat.
    provider: str = "ollama"


class ModelsResponse(BaseModel):
    available: list[ModelInfo]
    embed: str
    chat: str
    router: str
    embed_dim: int
    reranker: str
    reranker_loaded: bool
    running: list[dict[str, Any]]
    indexed_documents: int
    #: True only when *both* providers answered. Kept under the original name so
    #: the §10 banner contract does not change; ``providers`` says which is down.
    ollama_reachable: bool
    providers: dict[str, bool]


@router.get("/models", response_model=ModelsResponse)
def get_models(admin: AdminDep, container: ContainerDep, db: DbDep) -> Any:
    models, reachable = container.available_models()
    roles = container.roles_for(db)

    return ModelsResponse(
        available=[
            ModelInfo(
                name=m["name"],
                size_gb=round(m.get("size", 0) / 1e9, 2),
                parameter_size=(m.get("details") or {}).get("parameter_size"),
                capabilities=m.get("capabilities") or [],
                provider=m.get("provider", "ollama"),
            )
            for m in sorted(models, key=lambda m: m["name"])
        ],
        embed=roles.embed,
        chat=roles.chat,
        router=roles.router,
        embed_dim=container.settings.embed_dim,
        reranker=getattr(container.reranker, "name", "unknown"),
        reranker_loaded=container.reranker_loaded,
        running=container.running_models(),
        indexed_documents=DocumentRepo(db).count(),
        ollama_reachable=reachable,
        providers={
            "openrouter": any(m.get("provider") == "openrouter" for m in models),
            "ollama": any(m.get("provider") == "ollama" for m in models),
        },
    )


class SetRolesRequest(BaseModel):
    chat: str | None = None
    router: str | None = None
    embed: str | None = None
    #: Changing the embedding model invalidates every stored vector, so the
    #: admin must type the confirmation phrase (§7.10c).
    confirm_reindex: str | None = None


REINDEX_PHRASE = "re-index everything"


@router.post("/models", response_model=ModelsResponse)
def set_models(
    payload: SetRolesRequest, admin: AdminDep, container: ContainerDep, db: DbDep
) -> Any:
    """Change model roles.

    Chat and router swap freely. Changing **embed** is different in kind: every
    stored vector was produced by the old model, so mixing them silently
    degrades every future search. It requires typed confirmation and a re-index.
    """
    models, _reachable = container.available_models()
    available = {m["name"] for m in models}
    roles = container.roles_for(db)

    # The embedding-model guard is checked *before* the name check: a typo in
    # the model name must not mask the far more consequential warning that every
    # stored vector is about to be invalidated.
    if payload.embed and payload.embed != roles.embed:
        affected = DocumentRepo(db).count()
        if payload.confirm_reindex != REINDEX_PHRASE:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Changing the embedding model invalidates the vectors for all "
                    f"{affected} indexed document(s). Every one must be re-indexed "
                    f"before search is trustworthy again. To proceed, send "
                    f"confirm_reindex={REINDEX_PHRASE!r}."
                ),
            )

    # Which provider serves which role. Telling an admin to `ollama pull
    # deepseek/deepseek-v4-flash-0731` would send them after a model that does
    # not exist locally and never will.
    provider_of = {m["name"]: m.get("provider", "ollama") for m in models}
    for role in ("chat", "router", "embed"):
        name = getattr(payload, role)
        if not name or not available:
            continue
        if name not in available:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"{name!r} is not available. Pull it with `ollama pull {name}`, "
                    "or pick a model OpenRouter serves."
                ),
            )
        if role == "embed" and provider_of.get(name) != "ollama":
            raise HTTPException(
                status_code=422,
                detail=(
                    f"{name!r} is hosted on OpenRouter, which serves no embedding "
                    "models. The embed role must be an Ollama model."
                ),
            )

    # system_config is the authoritative store; the container caches whatever
    # it last read. Write here, then let get_models re-resolve.
    config = ConfigRepo(db)
    config.set("chat_model", payload.chat or roles.chat)
    config.set("router_model", payload.router or roles.router)
    config.set("embed_model", payload.embed or roles.embed)
    return get_models(admin, container, db)


@router.post("/reranker/unload", status_code=status.HTTP_204_NO_CONTENT)
def unload_reranker(admin: AdminDep, container: ContainerDep) -> None:
    """Free the cross-encoder's ~2.2 GB (§2.4). It reloads on next use."""
    container.unload_reranker()


class ConfigResponse(BaseModel):
    values: dict[str, Any]


@router.get("/config", response_model=ConfigResponse)
def get_config(admin: AdminDep, db: DbDep) -> Any:
    return ConfigResponse(values=ConfigRepo(db).all())


@router.put("/config", response_model=ConfigResponse)
def update_config(payload: ConfigResponse, admin: AdminDep, db: DbDep) -> Any:
    """Admin-editable §12 values, applied without a restart."""
    from app.config import SYSTEM_CONFIG_DEFAULTS

    repo = ConfigRepo(db)
    unknown = set(payload.values) - set(SYSTEM_CONFIG_DEFAULTS)
    if unknown:
        raise HTTPException(status_code=422, detail=f"unknown config keys: {sorted(unknown)}")
    for key, value in payload.values.items():
        repo.set(key, value)
    return ConfigResponse(values=repo.all())


# --------------------------------------------------------------------------- #
# Service catalog (§9.2)
# --------------------------------------------------------------------------- #


class FieldMapping(BaseModel):
    """One column mapping, as proposed and as the admin may edit it."""

    source_column: str
    field_key: str
    label: str
    data_type: str
    semantic_role: str | None = None
    searchable: bool = True
    display_order: int
    rationale: str = ""
    needs_llm: bool = False
    samples: list[str] = Field(default_factory=list)


class MappingProposalOut(BaseModel):
    name: str
    source_file: str
    fields: list[FieldMapping]
    preview: list[dict[str, Any]]
    total_rows: int
    notes: list[str]


class CommitRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    source_file: str
    fields: list[FieldMapping]
    replace_existing: bool = True


class ImportResultOut(BaseModel):
    dataset_id: int
    name: str
    rows_imported: int
    rows_inactive: int
    deactivated_datasets: list[int]
    notes: list[str]


class DatasetOut(BaseModel):
    id: int
    name: str
    source_file: str
    row_count: int
    active: bool
    imported_at: datetime
    fields: list[FieldMapping] = Field(default_factory=list)


@router.post("/catalog/propose", response_model=MappingProposalOut)
def propose_catalog_mapping(
    file: Annotated[UploadFile, File()],
    admin: AdminDep,
    container: ContainerDep,
    db: DbDep,
    name: Annotated[str | None, Form()] = None,
) -> Any:
    """Phase 1 of the import (§9.2 steps 1-4). **Writes nothing.**

    Returns the proposed mapping and a 10-row preview for the admin to edit.
    §9.2 calls this the highest-risk screen in Phase 3, so there is no path that
    imports without a human having seen this first.
    """
    proposal = container.catalog_service(db).propose(
        file.file.read(), filename=file.filename or "upload.csv", name=name
    )
    if not proposal.fields:
        raise HTTPException(status_code=422, detail="; ".join(proposal.notes) or "unreadable file")
    return MappingProposalOut(
        name=proposal.name,
        source_file=proposal.source_file,
        fields=[FieldMapping(**vars(f)) for f in proposal.fields],
        preview=proposal.preview,
        total_rows=proposal.total_rows,
        notes=proposal.notes,
    )


@router.post("/catalog/commit", response_model=ImportResultOut)
def commit_catalog_import(
    file: Annotated[UploadFile, File()],
    payload: Annotated[str, Form()],
    admin: AdminDep,
    container: ContainerDep,
    db: DbDep,
) -> Any:
    """Phase 2 (§9.2 step 4): import under the admin-approved mapping."""
    from app.core.catalog_mapping import FieldProposal

    try:
        request = CommitRequest.model_validate_json(payload)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"invalid mapping payload: {exc}") from exc

    fields = [
        FieldProposal(
            source_column=f.source_column,
            field_key=f.field_key,
            label=f.label,
            data_type=f.data_type,
            semantic_role=f.semantic_role,  # type: ignore[arg-type]
            searchable=f.searchable,
            display_order=f.display_order,
        )
        for f in request.fields
    ]
    try:
        result = container.catalog_service(db).commit(
            file.file.read(),
            filename=file.filename or request.source_file,
            name=request.name,
            fields=fields,
            today=container.clock.today(),
            replace_existing=request.replace_existing,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return ImportResultOut(**vars(result))


@router.get("/catalog/datasets", response_model=list[DatasetOut])
def list_catalog_datasets(admin: AdminDep, db: DbDep) -> Any:
    from app.services.catalog_service import CatalogRepo

    repo = CatalogRepo(db)
    return [
        DatasetOut(
            id=d.id,
            name=d.name,
            source_file=d.source_file,
            row_count=d.row_count,
            active=d.active,
            imported_at=d.imported_at,
            fields=[
                FieldMapping(
                    source_column=f.source_column,
                    field_key=f.field_key,
                    label=f.label,
                    data_type=f.data_type,
                    semantic_role=f.semantic_role,
                    searchable=f.searchable,
                    display_order=f.display_order,
                )
                for f in repo.fields_for(d.id)
            ],
        )
        for d in repo.datasets()
    ]


@router.post("/catalog/datasets/{dataset_id}/active", status_code=status.HTTP_204_NO_CONTENT)
def set_catalog_dataset_active(dataset_id: int, active: bool, admin: AdminDep, db: DbDep) -> None:
    from app.services.catalog_service import CatalogRepo

    CatalogRepo(db).set_active(dataset_id, active)


@router.delete("/catalog/datasets/{dataset_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_catalog_dataset(dataset_id: int, admin: AdminDep, db: DbDep) -> None:
    from app.services.catalog_service import CatalogRepo

    CatalogRepo(db).delete(dataset_id)
