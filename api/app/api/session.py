"""Signed session cookie (§2.7).

HttpOnly, SameSite=Lax, 8-hour sliding lifetime. The cookie carries a signed
payload, not a session id, so there is no server-side session store to keep in
sync — appropriate for a single-admin local application.

The signature covers the username and issue time. Rotating ``SESSION_SECRET``
invalidates every existing cookie, which is the intended way to force a logout.
"""

from __future__ import annotations

from dataclasses import dataclass

from itsdangerous import BadSignature, SignatureExpired, TimestampSigner
from itsdangerous.exc import BadTimeSignature

COOKIE_NAME = "lgu_kb_session"


@dataclass(frozen=True)
class SessionPolicy:
    secret: str
    max_age_seconds: int
    secure: bool

    @property
    def signer(self) -> TimestampSigner:
        # A distinct salt means a signature minted for one purpose cannot be
        # replayed for another if the same secret is ever reused elsewhere.
        return TimestampSigner(self.secret, salt="lgu-kb-session")


def issue(policy: SessionPolicy, username: str) -> str:
    """Mint a signed cookie value for ``username``."""
    return policy.signer.sign(username.encode("utf-8")).decode("ascii")


def read(policy: SessionPolicy, raw: str | None) -> str | None:
    """Return the username from a cookie value, or ``None`` if it is not valid.

    Returns ``None`` for a tampered signature, an expired timestamp, and
    malformed input alike. The caller cannot distinguish them, and should not:
    every case is simply "not authenticated".
    """
    if not raw:
        return None
    try:
        value = policy.signer.unsign(raw, max_age=policy.max_age_seconds)
    except (SignatureExpired, BadTimeSignature, BadSignature, ValueError):
        return None
    return value.decode("utf-8")


def cookie_kwargs(policy: SessionPolicy) -> dict[str, object]:
    """Keyword arguments for ``Response.set_cookie``.

    ``httponly`` blocks JavaScript access, so an XSS bug cannot exfiltrate the
    session. ``samesite="lax"`` blocks cross-site POSTs while still allowing the
    admin to arrive via a typed URL. ``secure`` is off for local http and on in
    production.
    """
    return {
        "httponly": True,
        "samesite": "lax",
        "secure": policy.secure,
        "max_age": policy.max_age_seconds,
        "path": "/",
    }
