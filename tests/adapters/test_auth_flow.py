"""Admin login end-to-end (GATE 0 items 4 and 5)."""

from __future__ import annotations

import pytest

from app.api.session import COOKIE_NAME, SessionPolicy, issue, read


class TestLogin:
    def test_correct_credentials_set_a_session_cookie(self, client, admin_credentials):
        username, password, _ = admin_credentials
        response = client.post(
            "/api/admin/login", json={"username": username, "password": password}
        )
        assert response.status_code == 200
        assert response.json() == {"username": username}
        assert COOKIE_NAME in response.cookies

    @pytest.mark.parametrize(
        "payload",
        [
            {"username": "admin", "password": "wrong"},
            {"username": "wrong", "password": "test-password-not-the-real-one"},
            {"username": "wrong", "password": "wrong"},
        ],
    )
    def test_wrong_credentials_are_rejected_without_a_cookie(self, client, payload):
        response = client.post("/api/admin/login", json=payload)
        assert response.status_code == 401
        assert COOKIE_NAME not in response.cookies
        assert response.json()["detail"] == "Invalid username or password"

    def test_the_error_does_not_reveal_which_field_was_wrong(self, client):
        wrong_user = client.post(
            "/api/admin/login", json={"username": "nope", "password": "nope"}
        ).json()
        wrong_pass = client.post(
            "/api/admin/login", json={"username": "admin", "password": "nope"}
        ).json()
        assert wrong_user == wrong_pass

    @pytest.mark.parametrize(
        "payload",
        [{}, {"username": "admin"}, {"password": "x"}, {"username": "", "password": "x"}],
    )
    def test_malformed_payloads_are_422_not_500(self, client, payload):
        assert client.post("/api/admin/login", json=payload).status_code == 422

    def test_the_cookie_is_httponly_and_samesite_lax(self, client, admin_credentials):
        username, password, _ = admin_credentials
        response = client.post(
            "/api/admin/login", json={"username": username, "password": password}
        )
        header = response.headers["set-cookie"].lower()
        assert "httponly" in header
        assert "samesite=lax" in header
        # Local development is plain http; Secure would make the cookie unusable.
        assert "secure" not in header


class TestSession:
    def test_whoami_returns_the_admin_and_the_lgu_name(self, admin_client):
        response = admin_client.get("/api/admin/whoami")
        assert response.status_code == 200
        assert response.json() == {"username": "admin", "lgu_name": "City of Butuan"}

    def test_whoami_slides_the_expiry(self, admin_client):
        """§2.7: an 8-hour *sliding* lifetime, not an absolute one."""
        response = admin_client.get("/api/admin/whoami")
        assert COOKIE_NAME in response.cookies, "the session cookie was not re-issued"

    def test_logout_clears_the_cookie_and_ends_access(self, admin_client):
        assert admin_client.post("/api/admin/logout").status_code == 204
        assert admin_client.get("/api/admin/whoami").status_code == 401


class TestSessionSigning:
    """Unit-level checks on the signer, independent of the HTTP layer."""

    @pytest.fixture
    def policy(self):
        return SessionPolicy(secret="a" * 40, max_age_seconds=3600, secure=False)

    def test_round_trips(self, policy):
        assert read(policy, issue(policy, "admin")) == "admin"

    def test_the_username_is_not_stored_in_clear_alone(self, policy):
        """It is signed, so it may be readable — but it must not be accepted unsigned."""
        assert read(policy, "admin") is None

    @pytest.mark.parametrize("bad", [None, "", "garbage", "admin.badsig", "a.b.c.d"])
    def test_invalid_values_return_none(self, policy, bad):
        assert read(policy, bad) is None

    def test_expiry_is_enforced(self):
        policy = SessionPolicy(secret="a" * 40, max_age_seconds=0, secure=False)
        import time

        token = issue(policy, "admin")
        time.sleep(1.1)
        assert read(policy, token) is None

    def test_a_different_secret_cannot_verify(self, policy):
        other = SessionPolicy(secret="b" * 40, max_age_seconds=3600, secure=False)
        assert read(other, issue(policy, "admin")) is None

    def test_a_different_salt_cannot_verify(self, policy):
        """Guards against cross-purpose signature replay if a secret is reused."""
        from itsdangerous import TimestampSigner

        foreign = TimestampSigner(policy.secret, salt="some-other-purpose")
        assert read(policy, foreign.sign(b"admin").decode()) is None
