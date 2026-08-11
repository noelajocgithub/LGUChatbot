"""FastAPI application factory. Wiring only — no logic (§4.1)."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from starlette.responses import Response

from app.adapters.postgres.engine import make_engine, make_session_factory
from app.api import routes_admin, routes_public
from app.api.throttle import LoginThrottle
from app.config import LGU_NAME
from app.container import Container
from app.settings import Settings, get_settings

logger = logging.getLogger("lgu_kb")

#: Sent on every API response. The API answers with JSON and nothing else, so
#: the policy can be the strictest one there is: no subresource may load and no
#: page may frame a response. It keeps a body that happens to contain markup —
#: an ordinance excerpt, an error string — from being rendered as a document if
#: a browser is pointed straight at an endpoint.
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; base-uri 'none'",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
}

#: The interactive docs are a real HTML page that loads its own assets, so the
#: JSON policy would blank it. Development-only; both are off in production.
DOCS_PATHS = ("/api/docs", "/api/openapi.json")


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
    app.state.login_throttle = LoginThrottle()

    @app.middleware("http")
    async def security_headers(request: Request, call_next) -> Response:
        response = await call_next(request)
        if request.url.path not in DOCS_PATHS:
            for header, value in SECURITY_HEADERS.items():
                response.headers.setdefault(header, value)
        return response

    app.include_router(routes_public.router)
    app.include_router(routes_admin.router)
    return app


app = create_app()
