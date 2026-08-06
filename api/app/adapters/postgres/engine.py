"""Engine and session factory. Adapter layer."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from app.settings import get_settings


def make_engine(url: str | None = None, **kwargs) -> Engine:
    settings = get_settings()
    engine = create_engine(
        url or settings.database_url,
        pool_pre_ping=True,
        future=True,
        **kwargs,
    )

    @event.listens_for(engine, "connect")
    def _register_vector(dbapi_conn, _record):
        # pgvector's psycopg3 adapter must be registered per raw connection,
        # otherwise list[float] round-trips as a string and every similarity
        # search silently compares text.
        from pgvector.psycopg import register_vector

        register_vector(dbapi_conn)

    return engine


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False, future=True)


@contextmanager
def session_scope(factory: sessionmaker[Session]) -> Iterator[Session]:
    """Commit on success, roll back on any exception."""
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
