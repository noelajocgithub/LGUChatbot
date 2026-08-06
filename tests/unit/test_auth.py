"""Admin password hashing (§2.7).

argon2 is deliberately slow, so hashes are computed once at module scope rather
than per test — otherwise this file alone would dominate the suite's runtime.
"""

from __future__ import annotations

import pytest

from app.auth import (
    hash_password,
    load_admin_credentials,
    needs_rehash,
    password_warnings,
    verify_password,
)

PASSWORD = "correct horse battery staple"


@pytest.fixture(scope="module")
def digest() -> str:
    return hash_password(PASSWORD)


class TestHashPassword:
    def test_produces_an_argon2id_hash(self, digest):
        assert digest.startswith("$argon2id$")

    def test_never_contains_the_plaintext(self, digest):
        """The single most important property of this module."""
        assert PASSWORD not in digest
        for word in PASSWORD.split():
            assert word not in digest

    def test_is_salted_so_two_hashes_of_one_password_differ(self):
        assert hash_password("same input") != hash_password("same input")

    def test_empty_password_is_rejected(self):
        with pytest.raises(ValueError):
            hash_password("")


class TestVerifyPassword:
    def test_correct_password_verifies(self, digest):
        assert verify_password(PASSWORD, digest)

    @pytest.mark.parametrize(
        "wrong",
        [
            "Correct horse battery staple",  # case
            "correct horse battery stapl",  # truncated
            "correct  horse battery staple",  # extra space
            "",
        ],
    )
    def test_wrong_password_is_rejected(self, wrong, digest):
        assert not verify_password(wrong, digest)

    @pytest.mark.parametrize(
        "bad_hash",
        ["", "not-a-hash", "$argon2id$garbage", "$2b$12$notargon", None],
    )
    def test_a_malformed_hash_fails_closed(self, bad_hash):
        """A corrupted .env must reject the login, not raise a 500."""
        assert verify_password(PASSWORD, bad_hash) is False

    def test_independently_salted_hashes_both_verify(self):
        one, two = hash_password("shared"), hash_password("shared")
        assert verify_password("shared", one) and verify_password("shared", two)


class TestNeedsRehash:
    def test_a_current_hash_does_not_need_rehashing(self, digest):
        assert not needs_rehash(digest)

    def test_a_malformed_hash_is_treated_as_needing_rehash(self):
        assert needs_rehash("not-a-hash")


class TestPasswordWarnings:
    def test_a_strong_password_produces_none(self):
        assert password_warnings("correct horse battery staple") == []

    @pytest.mark.parametrize(
        ("weak", "fragment"),
        [
            ("short1!", "shorter than"),
            ("password@123", "'password'"),
            ("admin12345", "'admin'"),
            ("abcdefghij", "one character class"),
            ("1234567890", "one character class"),
        ],
    )
    def test_weak_passwords_are_flagged(self, weak, fragment):
        assert any(fragment in w for w in password_warnings(weak))

    def test_warnings_are_advisory_and_never_block_hashing(self):
        """The operator's call. This app is local-only with one account."""
        weak = "password@123"
        assert password_warnings(weak)
        assert verify_password(weak, hash_password(weak))


class TestLoadAdminCredentials:
    def test_reads_both_values_from_the_environment(self, monkeypatch):
        monkeypatch.setenv("ADMIN_USERNAME", "admin")
        monkeypatch.setenv("ADMIN_PASSWORD_HASH", "$argon2id$x")
        assert load_admin_credentials() == ("admin", "$argon2id$x")

    def test_missing_values_return_none_so_startup_can_refuse(self, monkeypatch):
        monkeypatch.delenv("ADMIN_USERNAME", raising=False)
        monkeypatch.delenv("ADMIN_PASSWORD_HASH", raising=False)
        assert load_admin_credentials() == (None, None)


class TestEnvFileHygiene:
    """The .env on this machine must never regress into holding a plaintext."""

    @pytest.fixture
    def env_text(self):
        from pathlib import Path

        path = Path(__file__).resolve().parents[2] / ".env"
        if not path.exists():
            pytest.skip(".env not present")
        return path.read_text(encoding="utf-8")

    def test_password_hash_is_an_argon2id_hash(self, env_text):
        line = next(
            (line for line in env_text.splitlines() if line.startswith("ADMIN_PASSWORD_HASH=")),
            None,
        )
        assert line is not None, "ADMIN_PASSWORD_HASH is missing"
        assert line.split("=", 1)[1].startswith("$argon2id$")

    def test_env_is_gitignored(self):
        from pathlib import Path

        ignore = Path(__file__).resolve().parents[2] / ".gitignore"
        assert ".env" in ignore.read_text(encoding="utf-8").split()
