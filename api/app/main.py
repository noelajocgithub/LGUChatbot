"""FastAPI application factory. Wiring only — no logic (§4.1)."""

from __future__ import annotations

import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.adapters.postgres.engine import make_engine, make_session_factory
from app.api import routes_admin, routes_public
from app.config import LGU_NAME
from app.container import Container
from app.settings import Settings, get_settings

logger = logging.getLogger("lgu_kb")


def _preload_reranker(app: FastAPI) -> None:
    """Failure is not fatal: the reranker degrades to `NullReranker` at query
    time, and refusing to boot over a warm-up would be worse than a slow first
    query."""
    try:
        started = time.monotonic()
        app.state.container.reranker.load()
        logger.info("reranker preloaded in %.1fs", time.monotonic() - started)
    except Exception as exc:
        logger.warning("reranker preload failed, will retry on first query: %s", exc)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    engine = make_engine(settings.database_url)
    app.state.engine = engine
    app.state.session_factory = make_session_factory(engine)
    app.state.container = Container(settings=settings)
    # Ingest progress is written on its own committed session; without this the
    # admin's progress card cannot see a job until the upload has finished.
    app.state.container.progress_session_factory = app.state.session_factory

    for problem in settings.problems:
        # Logged as a warning, not raised: /api/health must still answer and
        # name the problem, which is more useful during setup than a crash.
        logger.warning("configuration problem: %s", problem)

    # Load the cross-encoder now rather than inside the first query. It is
    # 2.2 GB and lazy-loaded, so the first question after a restart paid the
    # whole load — about two minutes — while a real user waited. Startup is the
    # right place to spend that.
    #
    # Failure is not fatal: the reranker degrades to `NullReranker` at query
    # time, and refusing to boot over a warm-up would be worse than a slow
    # first query.
    if not settings.preload_reranker:
        logger.info("reranker preload disabled; it will load on first query")
    else:
        _preload_reranker(app)

    try:
        yield
    finally:
        engine.dispose()


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    logging.basicConfig(level=settings.log_level)

    app = FastAPI(
        title=f"{LGU_NAME} Knowledge Base",
        version="0.1.0",
        lifespan=lifespan,
        # The OpenAPI schema enumerates every admin path. Harmless locally, but
        # it is an admin-surface hint, so it is off outside development.
        docs_url="/api/docs" if not settings.is_production else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if not settings.is_production else None,
    )
    app.state.settings = settings

    app.include_router(routes_public.router)
    app.include_router(routes_admin.router)
    return app


app = create_app()
