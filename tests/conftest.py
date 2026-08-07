"""Shared fixtures (§5.3).

Database tests run against ``lgu_kb_test`` on Homebrew Postgres, with no Docker.
Two layers of isolation:

* a **session-scoped** fixture runs Alembic once at ``EMBED_DIM=64``, so HNSW
  builds are instant and the discovered-dimension mechanism is exercised as a
  feature rather than mocked;
* a **function-scoped** fixture opens a transaction and rolls it back, so tests
  never see each other's data and no cleanup code is needed anywhere.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
API_DIR = REPO_ROOT / "api"

#: Small vectors keep the HNSW build instant. §5.3.
TEST_EMBED_DIM = "64"


def _test_database_url() -> str:
    return os.environ.get("TEST_DATABASE_URL", "postgresql+psycopg://localhost:5432/lgu_kb_test")


@pytest.fixture(scope="session", autouse=True)
def _test_environment() -> Iterator[None]:
    """Point settings at the test database before anything imports them.

    Autouse and session-scoped so that even unit tests, which never touch the
    database, cannot accidentally pick up the development URL.
    """
    previous = {
        key: os.environ.get(key)
        for key in (
            "DATABASE_URL",
            "EMBED_DIM",
            "APP_ENV",
            "SESSION_SECRET",
            "ADMIN_USERNAME",
            "ADMIN_PASSWORD_HASH",
            "OPENROUTER_API_KEY",
            "RERANKER_PRELOAD",
        )
    }
    os.environ["DATABASE_URL"] = _test_database_url()
    os.environ["EMBED_DIM"] = TEST_EMBED_DIM
    os.environ["APP_ENV"] = "test"
    # §5.1: no test may load a HuggingFace model. The startup preload would,
    # and did — it took the suite from 12s to 8m21s before this was set.
    os.environ["RERANKER_PRELOAD"] = "0"
    # Chat and routing are hosted (DECISIONS 2026-08-06-02), so settings treat a
    # missing key as a configuration problem and /api/health goes red. A dummy
    # value keeps the suite testing what it means to test.
    #
    # **No test may spend money.** §5.1 forbade tests calling Ollama or
    # HuggingFace; that now extends to OpenRouter. Every test uses `ScriptedChat`
    # or a stubbed transport, and this key is deliberately invalid so that a test
    # which somehow reached the network would fail loudly on a 401 rather than
    # quietly billing the operator.
    os.environ["OPENROUTER_API_KEY"] = "test-key-not-valid-for-real-calls"

    from app.settings import get_settings

    get_settings.cache_clear()
    yield
    for key, value in previous.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    get_settings.cache_clear()


def _postgres_available() -> bool:
    try:
        return subprocess.run(["pg_isready", "-q"], timeout=5).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


@pytest.fixture(scope="session")
def migrated_database(_test_environment) -> str:
    """Recreate the test database and migrate to head, once per session.

    **Dropped and rebuilt every run**, not merely created if absent. A migration
    seeds ``system_config`` exactly once, so a database left over from an
    earlier run keeps the *old* seeded values — and a config-completeness test
    then fails with `assert 'gemma4:e2b' == 'llama3.1:8b'`, which points at the
    test rather than at the stale row that actually caused it. That cost real
    debugging time three separate occasions.

    §0 rule 6 makes this safe: the test database is explicitly disposable. The
    development database is never touched. At ``EMBED_DIM=64`` the rebuild costs
    about a second.
    """
    if not _postgres_available():
        pytest.skip("Postgres is not accepting connections")

    subprocess.run(["dropdb", "--if-exists", "lgu_kb_test"], capture_output=True, text=True)
    result = subprocess.run(
        [str(REPO_ROOT / "scripts" / "test_db.sh")],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        pytest.skip(f"could not prepare the test database: {result.stderr.strip()}")

    env = {**os.environ, "EMBED_DIM": TEST_EMBED_DIM, "DATABASE_URL": _test_database_url()}
    migrate = subprocess.run(
        [str(REPO_ROOT / ".venv" / "bin" / "python"), "-m", "alembic", "upgrade", "head"],
        cwd=API_DIR,
        capture_output=True,
        text=True,
        env=env,
    )
    if migrate.returncode != 0:
        pytest.fail(f"alembic upgrade head failed:\n{migrate.stderr}")
    return _test_database_url()


@pytest.fixture(scope="session")
def engine(migrated_database):
    from app.adapters.postgres.engine import make_engine

    engine = make_engine(migrated_database)
    yield engine
    engine.dispose()


@pytest.fixture
def db_session(engine) -> Iterator:
    """A session wrapped in a transaction that is always rolled back.

    Binding the session to an explicit connection and transaction means even
    code under test that calls ``commit()`` stays inside this outer transaction,
    so nothing survives the test.
    """
    from sqlalchemy.orm import Session

    connection = engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()


# --------------------------------------------------------------------------- #
# API client
# --------------------------------------------------------------------------- #

TEST_USERNAME = "admin"
TEST_PASSWORD = "test-password-not-the-real-one"


@pytest.fixture(scope="session")
def admin_credentials() -> tuple[str, str, str]:
    """Username, plaintext and hash for tests.

    A dedicated test credential, never the operator's real one — the real hash
    lives in ``.env`` and is not read here.
    """
    from app.auth import hash_password

    return TEST_USERNAME, TEST_PASSWORD, hash_password(TEST_PASSWORD)


@pytest.fixture
def api_settings(admin_credentials):
    from app.settings import Settings

    username, _password, digest = admin_credentials
    settings = Settings(
        admin_username=username,
        admin_password_hash=digest,
        session_secret="test-secret-that-is-long-enough-to-pass-validation",
        session_hours=8,
        database_url=_test_database_url(),
        embed_dim=int(TEST_EMBED_DIM),
        app_env="test",
        # Constructed directly rather than from the environment, so the dummy
        # key set in `_test_environment` does not reach it. Deliberately not a
        # real key — see the note there.
        openrouter_api_key="test-key-not-valid-for-real-calls",
        preload_reranker=False,
    )
    object.__setattr__(settings, "problems", settings.validate())
    return settings


@pytest.fixture
def app(api_settings, engine):
    from app.main import create_app

    application = create_app(api_settings)
    application.dependency_overrides = {}
    return application


@pytest.fixture
def client(app, engine, db_session):
    """TestClient whose requests share the rolled-back transaction."""
    from fastapi.testclient import TestClient

    from app.api.deps import get_db

    app.dependency_overrides[get_db] = lambda: db_session
    app.state.session_factory = lambda: db_session
    app.state.engine = engine
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
def admin_client(client, admin_credentials):
    """A client with a valid admin session cookie."""
    username, password, _ = admin_credentials
    response = client.post("/api/admin/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return client
