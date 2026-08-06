"""The server is the enforcement boundary (§2.7, §5.7).

React route guards are convenience. These tests enumerate the real router and
assert every admin path rejects anonymous access, so a future route cannot
forget the guard.
"""

from __future__ import annotations

import pytest
from fastapi.routing import APIRoute

from app.api.deps import require_admin

#: The only admin path that must NOT require an existing session — it is how a
#: session is obtained. Anything else appearing here should be challenged.
UNGUARDED_ADMIN_PATHS = {"/api/admin/login"}


def all_api_routes(app) -> list[APIRoute]:
    """Every APIRoute, however the FastAPI version chose to nest them.

    FastAPI 0.141 wraps ``include_router`` results in ``_IncludedRouter`` rather
    than flattening them into ``app.routes``, so a naive scan of ``app.routes``
    finds nothing and every guard assertion passes vacuously. This walks both
    shapes, and ``test_route_walk_matches_the_openapi_schema`` fails loudly if a
    future version invents a third.
    """
    found: list[APIRoute] = []
    seen: set[int] = set()

    def walk(routes) -> None:
        for route in routes:
            if id(route) in seen:
                continue
            seen.add(id(route))
            if isinstance(route, APIRoute):
                found.append(route)
                continue
            nested = getattr(route, "routes", None)
            if nested is None:
                original = getattr(route, "original_router", None)
                nested = getattr(original, "routes", None)
            if nested:
                walk(nested)

    walk(app.routes)
    return found


def admin_routes(app) -> list[APIRoute]:
    return [r for r in all_api_routes(app) if r.path.startswith("/api/admin")]


def depends_on_require_admin(route: APIRoute) -> bool:
    """Walk the route's full dependency tree, not just its top level.

    Checking only the immediate dependencies would miss a guard applied via a
    router-level dependency or a nested Annotated alias.
    """
    stack = list(route.dependant.dependencies)
    seen: set[int] = set()
    while stack:
        dependency = stack.pop()
        if id(dependency) in seen:
            continue
        seen.add(id(dependency))
        if dependency.call is require_admin:
            return True
        stack.extend(dependency.dependencies)
    return False


def test_there_are_admin_routes_to_check(app):
    assert admin_routes(app), "no /api/admin routes found — the test would vacuously pass"


def test_route_walk_matches_the_openapi_schema(app):
    """Cross-check the walker against an independent view of the routes.

    The guard tests are only as good as this enumeration. If a FastAPI upgrade
    changes how routers nest, this fails rather than letting every downstream
    assertion quietly pass over an empty list.
    """
    walked = {route.path for route in all_api_routes(app)}
    documented = set(app.openapi()["paths"])
    assert documented <= walked, f"routes the walker missed: {documented - walked}"


def test_every_admin_route_depends_on_require_admin(app):
    unguarded = [
        f"{sorted(r.methods)} {r.path}"
        for r in admin_routes(app)
        if r.path not in UNGUARDED_ADMIN_PATHS and not depends_on_require_admin(r)
    ]
    assert not unguarded, "admin routes missing require_admin:\n" + "\n".join(unguarded)


@pytest.mark.parametrize(
    "method,path",
    [("GET", "/api/admin/whoami"), ("POST", "/api/admin/logout")],
)
def test_anonymous_access_is_rejected_with_no_data(client, method, path):
    response = client.request(method, path)
    assert response.status_code == 401
    body = response.json()
    assert set(body) == {"detail"}
    assert body["detail"] == "Not authenticated"


def test_every_guarded_route_returns_401_anonymously(client, app):
    """The dependency-tree check and the live behaviour must agree."""
    for route in admin_routes(app):
        if route.path in UNGUARDED_ADMIN_PATHS or "{" in route.path:
            continue
        for method in sorted(route.methods - {"HEAD", "OPTIONS"}):
            response = client.request(method, route.path)
            assert response.status_code == 401, (
                f"{method} {route.path} returned {response.status_code}, expected 401"
            )


def test_a_tampered_cookie_is_rejected(client):
    client.cookies.set("lgu_kb_session", "admin.forged-signature")
    assert client.get("/api/admin/whoami").status_code == 401


def test_a_cookie_signed_with_another_secret_is_rejected(client):
    from app.api.session import SessionPolicy, issue

    foreign = SessionPolicy(
        secret="a-completely-different-secret", max_age_seconds=3600, secure=False
    )
    client.cookies.set("lgu_kb_session", issue(foreign, "admin"))
    assert client.get("/api/admin/whoami").status_code == 401


def test_public_routes_are_not_accidentally_guarded(client):
    assert client.get("/api/health").status_code == 200
