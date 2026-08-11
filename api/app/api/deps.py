"""Dependency injection: settings, database sessions, and the admin guard.

``require_admin`` is the **server-side enforcement boundary** (§2.7). React
route guards are convenience only; an unauthenticated ``curl`` to any
``/api/admin/*`` route must return 401 with no data. A structural test
enumerates the router and asserts every admin path depends on this function, so
a future route cannot forget it.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated

from fastapi import Cookie, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.api.session import SessionPolicy, read
from app.api.throttle import UNKNOWN_CLIENT, LoginThrottle
from app.settings import Settings, get_settings


def settings_dep(request: Request) -> Settings:
    """Resolve settings from the running app, not from the process environment.

    Reading ``get_settings()`` directly here would make the ``Settings`` passed
    to ``create_app`` decorative — routes would silently authenticate against
    whatever is in ``.env``, which is both untestable and a real hazard if a
    process is ever started with the wrong environment loaded.
    """
    settings = getattr(request.app.state, "settings", None)
    return settings if settings is not None else get_settings()


SettingsDep = Annotated[Settings, Depends(settings_dep)]


def session_policy(settings: SettingsDep) -> SessionPolicy:
    if not settings.session_secret:
        # Fail closed: without a secret no cookie can be verified, so no
        # request may be treated as authenticated.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="SESSION_SECRET is not configured",
        )
    return SessionPolicy(
        secret=settings.session_secret,
        max_age_seconds=settings.session_hours * 3600,
        secure=settings.is_production,
    )


SessionPolicyDep = Annotated[SessionPolicy, Depends(session_policy)]


def login_throttle(request: Request) -> LoginThrottle:
    """The process-wide failed-login counter, built once at startup."""
    throttle = getattr(request.app.state, "login_throttle", None)
    if throttle is None:
        throttle = LoginThrottle()
        request.app.state.login_throttle = throttle
    return throttle


ThrottleDep = Annotated[LoginThrottle, Depends(login_throttle)]


def client_address(request: Request) -> str:
    """The caller's address, for throttling.

    Deliberately the socket peer and never ``X-Forwarded-For``: nothing in front
    of this app rewrites that header, so trusting it would let any caller reset
    their own failure count by inventing one.
    """
    return request.client.host if request.client else UNKNOWN_CLIENT


ClientDep = Annotated[str, Depends(client_address)]


def get_db(request: Request) -> Iterator[Session]:
    """Yield a request-scoped SQLAlchemy session.

    The factory is built once at startup and stashed on ``app.state``, so a
    request never constructs an engine.
    """
    factory = getattr(request.app.state, "session_factory", None)
    if factory is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="database is not configured",
        )
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


DbDep = Annotated[Session, Depends(get_db)]


def require_admin(
    policy: SessionPolicyDep,
    settings: SettingsDep,
    lgu_kb_session: Annotated[str | None, Cookie()] = None,
) -> str:
    """Return the authenticated admin username, or raise 401.

    The 401 body carries no detail about *why* authentication failed — absent,
    tampered and expired cookies are indistinguishable to a caller.
    """
    username = read(policy, lgu_kb_session)
    if username is None or username != settings.admin_username:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )
    return username


AdminDep = Annotated[str, Depends(require_admin)]


def get_container(request: Request):
    """The process-wide composition root, built once at startup."""
    container = getattr(request.app.state, "container", None)
    if container is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="application is not fully configured",
        )
    return container


ContainerDep = Annotated["object", Depends(get_container)]
