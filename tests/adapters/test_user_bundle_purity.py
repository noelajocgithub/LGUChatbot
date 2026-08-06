"""The user bundle must contain no trace of the admin surface (§1, §5.7).

"No link, no route hint, no conditionally-rendered nav item, nothing in the DOM."
This builds the real frontend and greps what a visitor to ``/`` actually
downloads.

Marked ``slow``: it runs ``npm run build``. Skipped when node_modules is absent
so a backend-only checkout still runs green.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
WEB_DIR = REPO_ROOT / "web"
DIST = WEB_DIR / "dist"

pytestmark = pytest.mark.slow


@pytest.fixture(scope="module")
def built_bundle() -> Path:
    if not (WEB_DIR / "node_modules").is_dir():
        pytest.skip("web/node_modules is absent; run `npm --prefix web install`")
    if shutil.which("npm") is None:
        pytest.skip("npm is not on PATH")

    result = subprocess.run(
        ["npm", "run", "build"],
        cwd=WEB_DIR,
        capture_output=True,
        text=True,
        timeout=300,
    )
    if result.returncode != 0:
        pytest.fail(f"npm run build failed:\n{result.stdout}\n{result.stderr}")
    return DIST


def entry_scripts(dist: Path) -> list[Path]:
    """Every JS file the user's index.html actually loads."""
    html = (dist / "index.html").read_text(encoding="utf-8")
    names = re.findall(r"/assets/([\w.\-]+\.js)", html)
    assert names, "index.html references no scripts — the grep would be vacuous"
    return [dist / "assets" / name for name in names]


def test_index_html_never_mentions_admin(built_bundle):
    """Catches modulepreload hints, which would make browsers prefetch it."""
    html = (built_bundle / "index.html").read_text(encoding="utf-8")
    assert "admin" not in html.lower(), "index.html references the admin surface:\n" + "\n".join(
        line for line in html.splitlines() if "admin" in line.lower()
    )


def test_no_user_entry_script_contains_the_string_admin(built_bundle):
    offences: list[str] = []
    for script in entry_scripts(built_bundle):
        source = script.read_text(encoding="utf-8", errors="replace")
        count = len(re.findall(r"admin", source, re.I))
        if count:
            offences.append(f"{script.name}: {count} occurrence(s)")
    assert not offences, "the user bundle leaks the admin surface:\n" + "\n".join(offences)


def test_the_admin_chunk_exists_but_is_not_referenced_by_the_user_page(built_bundle):
    """Proves the test is not passing simply because admin was never built."""
    admin_chunks = list((built_bundle / "assets").glob("admin-*.js"))
    assert admin_chunks, "no admin chunk was built — the purity check would be vacuous"

    referenced = {script.name for script in entry_scripts(built_bundle)}
    assert not (referenced & {chunk.name for chunk in admin_chunks})


def test_the_admin_entry_page_exists_for_typed_urls(built_bundle):
    """§2.7: reachable only by typing the URL — but it must be reachable."""
    admin_html = built_bundle / "admin.html"
    assert admin_html.is_file()
    assert "noindex" in admin_html.read_text(encoding="utf-8")


def test_no_user_script_references_an_api_admin_route(built_bundle):
    for script in entry_scripts(built_bundle):
        source = script.read_text(encoding="utf-8", errors="replace")
        assert "/api/admin" not in source, f"{script.name} references an admin endpoint"


def test_tailwind_is_pinned_to_v3(built_bundle):
    """§2.2: Tailwind v3.4, not v4 — deliberate, for stable plugin behaviour."""
    manifest = json.loads((WEB_DIR / "node_modules" / "tailwindcss" / "package.json").read_text())
    assert manifest["version"].startswith("3.4"), manifest["version"]
