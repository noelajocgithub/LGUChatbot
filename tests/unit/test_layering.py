"""Structural test: the dependency rule is enforced mechanically (§4.1, §5.7).

`core/` may not import from `adapters/`, `api/`, SQLAlchemy, httpx, FastAPI, or
anything that touches a socket, a disk, or the clock. This is what makes the
interesting logic — chunking, temporal reasoning, fusion, citation guarding —
testable with plain function calls and no fixtures at all.

An AST walk rather than `import-linter`: 40 lines, no extra dependency, and it
reports the exact line.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

API_DIR = Path(__file__).resolve().parents[2] / "api"
CORE_DIR = API_DIR / "app" / "core"
PORTS_DIR = API_DIR / "app" / "ports"

#: Import roots `core/` may never reach for.
FORBIDDEN_IN_CORE = {
    "app.adapters",
    "app.api",
    "app.services",
    "app.main",
    "app.settings",
    "app.auth",
    "sqlalchemy",
    "alembic",
    "psycopg",
    "pgvector",
    "httpx",
    "requests",
    "fastapi",
    "starlette",
    "uvicorn",
    "openpyxl",
    "yaml",
    "tiktoken",
    "ollama",
    "sentence_transformers",
    "torch",
    "os",
    "io",
    "pathlib",
    "socket",
    "subprocess",
    "urllib",
    "sqlite3",
}


def core_modules() -> list[Path]:
    return sorted(p for p in CORE_DIR.glob("*.py") if p.name != "__init__.py")


def imported_roots(tree: ast.AST) -> list[tuple[str, int]]:
    """Every imported module root in the file, with its line number."""
    found: list[tuple[str, int]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.append((alias.name, node.lineno))
        elif isinstance(node, ast.ImportFrom):
            if node.level:  # relative import, stays inside core
                continue
            if node.module:
                found.append((node.module, node.lineno))
    return found


def violates(module: str) -> bool:
    return any(module == bad or module.startswith(bad + ".") for bad in FORBIDDEN_IN_CORE)


def test_core_package_exists():
    assert CORE_DIR.is_dir(), "core/ must exist before any logic is written"


@pytest.mark.parametrize("path", core_modules(), ids=lambda p: p.name)
def test_core_module_imports_nothing_forbidden(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    offences = [
        f"{path.name}:{line} imports {module!r}"
        for module, line in imported_roots(tree)
        if violates(module)
    ]
    assert not offences, "core/ must not depend on I/O or frameworks:\n" + "\n".join(offences)


@pytest.mark.parametrize("path", core_modules(), ids=lambda p: p.name)
def test_core_module_never_reads_the_clock(path: Path):
    """§4.4: every temporal decision takes a date argument or a ClockPort.

    Without this the temporal feature — the thing most likely to be wrong in
    production — is untestable except by waiting for the calendar.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    offences: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr in {"today", "now", "utcnow"}:
            owner = func.value
            name = owner.id if isinstance(owner, ast.Name) else getattr(owner, "attr", "")
            if name in {"date", "datetime", "time"}:
                offences.append(f"{path.name}:{node.lineno} calls {name}.{func.attr}()")
    assert not offences, "core/ must not read the clock:\n" + "\n".join(offences)


@pytest.mark.parametrize("path", core_modules(), ids=lambda p: p.name)
def test_core_module_does_no_file_or_network_io(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    offences = [
        f"{path.name}:{node.lineno} calls {node.func.id}()"
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in {"open", "input", "eval", "exec", "compile"}
    ]
    assert not offences, "core/ must not perform I/O:\n" + "\n".join(offences)


def test_ports_import_only_core_and_sibling_ports():
    """`ports` may import `core` and other ports — nothing further out.

    Sibling imports are legitimate: `services.py` builds on the `Candidate`
    defined in `retriever.py`. What matters is that no port reaches outward to
    an adapter, the API, or a driver.
    """
    if not PORTS_DIR.is_dir():
        pytest.skip("ports/ not yet populated")
    for path in PORTS_DIR.glob("*.py"):
        if path.name == "__init__.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for module, line in imported_roots(tree):
            if module.startswith("app."):
                assert module.startswith(("app.core", "app.ports")), (
                    f"{path.name}:{line} imports {module!r}; "
                    "ports may only import app.core or app.ports"
                )
            assert not module.startswith(("sqlalchemy", "fastapi", "httpx", "psycopg")), (
                f"{path.name}:{line} imports {module!r}; ports must stay driver-free"
            )


def test_adapters_do_not_import_the_api_layer():
    """Dependencies point inward: adapters know nothing about routes."""
    adapters = API_DIR / "app" / "adapters"
    for path in adapters.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for module, line in imported_roots(tree):
            assert not module.startswith("app.api"), (
                f"{path.relative_to(API_DIR)}:{line} imports {module!r}"
            )
