"""The dependency callables, called directly rather than through a request.

``require_admin`` is the server-side enforcement boundary (§2.7), and the rest
decide what happens when the app is only half-configured. Those failure paths
are hard to provoke through a live app — a running app has a database — so they
are asserted here against a stand-in request object, with no I/O anywhere.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.deps import (
    get_container,
    get_db,
    require_admin,
    session_policy,
    settings_dep,
)
from app.api.session import SessionPolicy, issue
from app.settings import Settings


def request_with(**state) -> SimpleNamespace:
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(**state)))


@dataclass
class FakeSession:
    """Records the lifecycle calls ``get_db`` is contracted to make."""

    events: list[str] = field(default_factory=list)
    fail_on_commit: bool = False

    def commit(self) -> None:
        self.events.append("commit")
        if self.fail_on_commit:
            raise RuntimeError("deadlock detected")

    def rollback(self) -> None:
        self.events.append("rollback")

    def close(self) -> None:
        self.events.append("close")


class TestSettingsDep:
    def test_the_settings_the_app_was_built_with_win(self):
        """Otherwise the ``Settings`` passed to ``create_app`` are decorative."""
        configured = Settings(admin_username="operator")

        assert settings_dep(request_with(settings=configured)) is configured

    def test_an_app_without_settings_falls_back_to_the_environment(self):
        resolved = settings_dep(request_with())

        assert isinstance(resolved, Settings)


class TestSessionPolicy:
    def test_the_policy_is_built_from_the_settings(self):
        policy = session_policy(Settings(session_secret="s" * 40, session_hours=3))

        assert policy.secret == "s" * 40
        assert policy.max_age_seconds == 3 * 3600
        assert policy.secure is False

    def test_production_marks_the_cookie_secure(self):
        settings = Settings(session_secret="s" * 40, app_env="production")

        assert session_policy(settings).secure is True

    def test_a_missing_secret_fails_closed_with_503(self):
        """No secret means no cookie can be verified, so nothing is authenticated."""
        with pytest.raises(HTTPException) as caught:
            session_policy(Settings(session_secret=None))

        assert caught.value.status_code == 503
        assert "SESSION_SECRET" in caught.value.detail


class TestGetDb:
    def test_the_session_is_committed_and_closed(self):
        session = FakeSession()
        generator = get_db(request_with(session_factory=lambda: session))

        assert next(generator) is session
        with pytest.raises(StopIteration):
            next(generator)
        assert session.events == ["commit", "close"]

    def test_a_failing_request_rolls_back_and_still_closes(self):
        session = FakeSession()
        generator = get_db(request_with(session_factory=lambda: session))
        next(generator)

        with pytest.raises(RuntimeError):
            generator.throw(RuntimeError("route blew up"))
        assert session.events == ["rollback", "close"]

    def test_a_failing_commit_rolls_back_and_still_closes(self):
        session = FakeSession(fail_on_commit=True)
        generator = get_db(request_with(session_factory=lambda: session))
        next(generator)

        with pytest.raises(RuntimeError):
            next(generator)
        assert session.events == ["commit", "rollback", "close"]

    def test_no_factory_is_503_rather_than_a_request_building_an_engine(self):
        with pytest.raises(HTTPException) as caught:
            next(get_db(request_with()))

        assert caught.value.status_code == 503
        assert caught.value.detail == "database is not configured"


class TestRequireAdmin:
    POLICY = SessionPolicy(secret="k" * 40, max_age_seconds=3600, secure=False)
    SETTINGS = Settings(admin_username="operator")

    def test_a_valid_cookie_yields_the_username(self):
        cookie = issue(self.POLICY, "operator")

        assert require_admin(self.POLICY, self.SETTINGS, cookie) == "operator"

    @pytest.mark.parametrize(
        "cookie",
        [None, "", "not-a-cookie", "operator.tampered.signature"],
        ids=["absent", "empty", "malformed", "tampered"],
    )
    def test_anything_short_of_a_valid_cookie_is_401(self, cookie):
        """Absent, tampered and expired are indistinguishable to the caller (§2.7)."""
        with pytest.raises(HTTPException) as caught:
            require_admin(self.POLICY, self.SETTINGS, cookie)

        assert caught.value.status_code == 401
        assert caught.value.detail == "Not authenticated"

    def test_a_cookie_signed_with_another_secret_is_401(self):
        other = SessionPolicy(secret="z" * 40, max_age_seconds=3600, secure=False)

        with pytest.raises(HTTPException) as caught:
            require_admin(self.POLICY, self.SETTINGS, issue(other, "operator"))

        assert caught.value.status_code == 401

    def test_a_validly_signed_but_unknown_username_is_401(self):
        """Rotating ADMIN_USERNAME must invalidate cookies naming the old one."""
        with pytest.raises(HTTPException) as caught:
            require_admin(self.POLICY, self.SETTINGS, issue(self.POLICY, "someone-else"))

        assert caught.value.status_code == 401


class TestGetContainer:
    def test_the_composition_root_is_returned(self):
        container = object()

        assert get_container(request_with(container=container)) is container

    def test_a_missing_container_is_503(self):
        with pytest.raises(HTTPException) as caught:
            get_container(request_with())

        assert caught.value.status_code == 503
        assert caught.value.detail == "application is not fully configured"
