"""FastAPI application factory. Wiring only — no logic (§4.1)."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.adapters.postgres.engine import make_engine, make_session_factory
from app.api import routes_admin, routes_public
from app.config import LGU_NAME
from app.container import Container
from app.settings import Settings, get_settings

logger = logging.getLogger("lgu_kb")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    engine = make_engine(settings.database_url)
    app.state.engine = engine
    app.state.session_factory = make_session_factory(engine)
    app.state.container = Container(settings=settings)

    for problem in settings.problems:
        # Logged as a warning, not raised: /api/health must still answer and
        # name the problem, which is more useful during setup than a crash.
        logger.warning("configuration problem: %s", problem)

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
