"""Password hashing and verification for the single admin account (§2.7).

**No plaintext password is ever stored, logged, or returned by this module.**
Only the argon2 hash leaves it, and `verify_password` reports a bare boolean.

Kept out of ``core/`` deliberately: argon2 is a third-party cryptographic
dependency, and hashing is a security concern rather than domain logic. It sits
alongside ``config.py`` so ``api/deps.py`` can import it without reaching into
an adapter.
"""

from __future__ import annotations

import os

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

#: argon2id with the library's current defaults, which track RFC 9106. Explicit
#: rather than implicit so a future library default change is a visible diff and
#: not a silent rehash of every stored credential.
_HASHER = PasswordHasher(
    time_cost=3,
    memory_cost=65536,  # 64 MiB
    parallelism=4,
    hash_len=32,
    salt_len=16,
)

MIN_PASSWORD_LENGTH = 8


def hash_password(password: str) -> str:
    """Return the argon2id hash of ``password``.

    The salt is generated internally and embedded in the returned string, so
    hashing the same password twice yields different output. That is correct,
    and it is why the hash must be compared with :func:`verify_password` rather
    than with ``==``.
    """
    if not password:
        raise ValueError("password must not be empty")
    return _HASHER.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Check ``password`` against ``password_hash``.

    Returns ``False`` for a mismatch, a malformed hash, or an empty input —
    never raises, so a corrupted ``.env`` value fails closed as a rejected login
    rather than as a 500 that leaks a stack trace.
    """
    if not password or not password_hash:
        return False
    try:
        return _HASHER.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    """Whether a stored hash was made with weaker parameters than current."""
    try:
        return _HASHER.check_needs_rehash(password_hash)
    except InvalidHashError:
        return True


def password_warnings(password: str) -> list[str]:
    """Advisory weaknesses. Advisory only — this never blocks the operator.

    Used by ``scripts/hash_password.py`` to say something once at generation
    time. The app is local-only with a single account, so the threat model is
    someone with access to the machine, not credential stuffing.
    """
    warnings: list[str] = []
    if len(password) < MIN_PASSWORD_LENGTH:
        warnings.append(f"shorter than {MIN_PASSWORD_LENGTH} characters")
    lowered = password.lower()
    for common in ("password", "admin", "123456", "qwerty", "letmein", "butuan"):
        if common in lowered:
            warnings.append(f"contains the common string {common!r}")
    if password.isalpha() or password.isdigit():
        warnings.append("uses only one character class")
    return warnings


def load_admin_credentials() -> tuple[str | None, str | None]:
    """Read ``ADMIN_USERNAME`` and ``ADMIN_PASSWORD_HASH`` from the environment.

    Returns ``(None, None)`` when unset so startup can refuse to serve with a
    clear message rather than silently accepting every login.
    """
    return os.environ.get("ADMIN_USERNAME"), os.environ.get("ADMIN_PASSWORD_HASH")
