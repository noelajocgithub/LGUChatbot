"""HTTP-level hardening: login throttling, response headers, upload limits."""

from __future__ import annotations

import pytest

from app.api.session import COOKIE_NAME
from app.api.throttle import LoginThrottle
from app.api.uploads import MAX_UPLOAD_BYTES
from app.main import SECURITY_HEADERS


@pytest.fixture
def strict_throttle(app) -> LoginThrottle:
    """Three strikes, so the test does not pay for ten argon2 verifications."""
    throttle = LoginThrottle(max_failures=3, window_seconds=60, lockout_seconds=120)
    app.state.login_throttle = throttle
    return throttle


class TestLoginThrottling:
    def test_repeated_failures_are_locked_out(self, client, strict_throttle):
        for _ in range(3):
            response = client.post(
                "/api/admin/login", json={"username": "admin", "password": "wrong"}
            )
            assert response.status_code == 401

        response = client.post("/api/admin/login", json={"username": "admin", "password": "wrong"})
        assert response.status_code == 429
        assert int(response.headers["retry-after"]) > 0

    def test_a_locked_out_client_cannot_use_the_real_password(
        self, client, strict_throttle, admin_credentials
    ):
        """The lockout must not be bypassable by finally guessing correctly."""
        username, password, _ = admin_credentials
        for _ in range(3):
            client.post("/api/admin/login", json={"username": username, "password": "wrong"})

        response = client.post(
            "/api/admin/login", json={"username": username, "password": password}
        )
        assert response.status_code == 429
        assert COOKIE_NAME not in response.cookies

    def test_a_success_clears_the_count(self, client, strict_throttle, admin_credentials):
        username, password, _ = admin_credentials
        client.post("/api/admin/login", json={"username": username, "password": "wrong"})
        client.post("/api/admin/login", json={"username": username, "password": "wrong"})
        assert (
            client.post(
                "/api/admin/login", json={"username": username, "password": password}
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/admin/login", json={"username": username, "password": "wrong"}
            ).status_code
            == 401
        )


class TestSecurityHeaders:
    def test_public_responses_carry_them(self, client):
        response = client.get("/api/status")
        for header, value in SECURITY_HEADERS.items():
            assert response.headers[header] == value

    def test_admin_responses_carry_them(self, client):
        response = client.get("/api/admin/whoami")
        assert response.status_code == 401
        assert response.headers["X-Frame-Options"] == "DENY"

    def test_the_docs_page_is_not_blanked_by_the_json_policy(self, client):
        response = client.get("/api/docs")
        assert response.status_code == 200
        assert "Content-Security-Policy" not in response.headers


def test_the_upload_limit_is_generous_enough_for_a_real_document():
    assert MAX_UPLOAD_BYTES >= 32 * 1024 * 1024
