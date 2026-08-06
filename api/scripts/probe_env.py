#!/usr/bin/env python3
"""Environment probe (§6.1). Records real values; never substitutes defaults.

    python api/scripts/probe_env.py            # full report
    python api/scripts/probe_env.py --json     # machine-readable
    python api/scripts/probe_env.py --skip-reranker

Exit code is non-zero if any required check fails, so it can gate a build.

**This script does not pull models and does not ingest anything.** If an
embedding model is missing it prints the exact `ollama pull` command and stops
(§6.1), because deciding to download 1–8 GB is the operator's call.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "api"))

GREEN, YELLOW, RED, DIM, RESET = "\033[32m", "\033[33m", "\033[31m", "\033[2m", "\033[0m"

#: §2.3 preference order. First available wins.
EMBED_PREFERENCE = ["bge-m3", "mxbai-embed-large", "nomic-embed-text", "snowflake-arctic-embed2"]


@dataclass
class Check:
    name: str
    ok: bool
    value: str = ""
    required: bool = True
    remedy: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


def run(cmd: list[str], timeout: int = 15) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
    except FileNotFoundError:
        return 127, "", f"{cmd[0]} not found"
    except subprocess.TimeoutExpired:
        return 124, "", "timed out"


def http_json(url: str, payload: dict | None = None, timeout: int = 30) -> Any:
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read())


# --------------------------------------------------------------------------- #
# Checks
# --------------------------------------------------------------------------- #


def check_python() -> Check:
    version = sys.version_info
    ok = (version.major, version.minor) >= (3, 12)
    return Check(
        "python",
        ok,
        f"{version.major}.{version.minor}.{version.micro}",
        remedy="brew install python@3.12" if not ok else "",
    )


def check_node() -> Check:
    code, out, _ = run(["node", "--version"])
    if code != 0:
        return Check("node", False, "not found", remedy="brew install node")
    major = int(out.lstrip("v").split(".")[0])
    return Check("node", major >= 20, out, remedy="brew install node" if major < 20 else "")


def check_postgres() -> list[Check]:
    checks: list[Check] = []
    code, out, _ = run(["psql", "--version"])
    if code != 0:
        return [Check("postgres", False, "psql not found", remedy="brew install postgresql@16")]

    # "psql (PostgreSQL) 16.14 (Homebrew)" — the last token is the packager,
    # not the version, so match the number rather than splitting on whitespace.
    match = re.search(r"(\d+)(?:\.(\d+))?", out)
    if match is None:
        return [Check("postgres", False, f"unparsable version: {out!r}")]
    major = int(match.group(1))
    checks.append(
        Check(
            "postgres",
            major >= 16,
            out,
            remedy="brew install postgresql@16" if major < 16 else "",
        )
    )

    code, _, _ = run(["pg_isready", "-q"])
    checks.append(
        Check(
            "postgres_running",
            code == 0,
            "accepting connections" if code == 0 else "not reachable",
            remedy="brew services start postgresql@16",
        )
    )
    if code != 0:
        return checks

    code, out, _ = run(
        [
            "psql",
            "-d",
            "postgres",
            "-tAF,",
            "-c",
            "SELECT name, default_version, coalesce(installed_version,'-') "
            "FROM pg_available_extensions "
            "WHERE name IN ('vector','pg_trgm','unaccent') ORDER BY name",
        ]
    )
    available = {}
    for line in out.splitlines():
        parts = line.split(",")
        if len(parts) >= 2:
            available[parts[0]] = parts[1]

    for extension in ("vector", "pg_trgm", "unaccent"):
        present = extension in available
        checks.append(
            Check(
                f"ext_{extension}",
                present,
                available.get(extension, "missing"),
                remedy=(
                    "brew install pgvector && psql -d lgu_kb -c 'CREATE EXTENSION vector'"
                    if extension == "vector"
                    else f"psql -d lgu_kb -c 'CREATE EXTENSION {extension}'"
                ),
            )
        )
    if "vector" in available:
        version = available["vector"]
        major, minor = (int(p) for p in version.split(".")[:2])
        checks.append(
            Check(
                "pgvector_version",
                (major, minor) >= (0, 7),
                version,
                remedy="brew upgrade pgvector",
            )
        )
    return checks


def check_ollama(host: str) -> tuple[list[Check], list[dict]]:
    try:
        tags = http_json(f"{host}/api/tags", timeout=10)
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        return (
            [
                Check(
                    "ollama",
                    False,
                    f"unreachable at {host} ({type(exc).__name__})",
                    remedy="ollama serve",
                )
            ],
            [],
        )

    models = tags.get("models", [])
    checks = [Check("ollama", True, f"{len(models)} model(s) at {host}")]
    return checks, models


def classify(models: list[dict]) -> dict[str, list[str]]:
    embedding, chat = [], []
    for model in models:
        caps = model.get("capabilities") or []
        name = model["name"]
        if "embedding" in caps:
            embedding.append(name)
        elif "completion" in caps:
            chat.append(name)
    return {"embedding": embedding, "chat": chat}


def pick_embed(embedding: list[str]) -> str | None:
    for preferred in EMBED_PREFERENCE:
        for name in embedding:
            if name.split(":")[0] == preferred:
                return name
    return embedding[0] if embedding else None


def probe_embed_dimension(host: str, model: str) -> Check:
    """Embed one string and read len(embedding). Never assumed (§2.3)."""
    try:
        result = http_json(
            f"{host}/api/embed",
            {"model": model, "input": "dimension probe"},
            timeout=120,
        )
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        return Check("embed_dim", False, f"probe failed: {type(exc).__name__}")

    embeddings = result.get("embeddings") or []
    if not embeddings:
        return Check("embed_dim", False, "no embedding returned")
    dim = len(embeddings[0])
    return Check("embed_dim", dim > 0, str(dim), extra={"model": model, "dim": dim})


def check_mps() -> Check:
    try:
        import torch
    except ImportError:
        return Check(
            "mps",
            False,
            "torch not installed",
            required=False,
            remedy="uv pip install torch sentence-transformers  # needed for the reranker",
        )
    available = bool(torch.backends.mps.is_available())
    return Check("mps", available, "available" if available else "unavailable", required=False)


def check_reranker(model_name: str) -> Check:
    """Fetch and score one pair, so a network failure surfaces now (§6.1 item 9)."""
    try:
        from sentence_transformers import CrossEncoder
    except ImportError:
        return Check(
            "reranker",
            False,
            "sentence-transformers not installed",
            required=False,
            remedy="uv pip install sentence-transformers torch",
        )

    import time

    started = time.monotonic()
    try:
        encoder = CrossEncoder(model_name, max_length=512)
        score = encoder.predict([("business permit fee", "The permit fee is 500 pesos.")])
    except Exception as exc:  # pragma: no cover - network dependent
        return Check("reranker", False, f"{type(exc).__name__}: {exc}", required=False)
    elapsed = time.monotonic() - started
    return Check(
        "reranker",
        True,
        f"loaded in {elapsed:.1f}s, sample score {float(score[0]):.3f}",
        required=False,
        extra={"model": model_name, "load_seconds": round(elapsed, 1)},
    )


def check_disk_and_memory() -> list[Check]:
    checks: list[Check] = []
    usage = shutil.disk_usage(REPO_ROOT)
    free_gb = usage.free / 1e9
    checks.append(Check("disk_free", free_gb > 10, f"{free_gb:.0f} GB free", required=False))
    code, out, _ = run(["sysctl", "-n", "hw.memsize"])
    if code == 0 and out.isdigit():
        total_gb = int(out) / 1024**3
        checks.append(Check("memory", total_gb >= 8, f"{total_gb:.0f} GB", required=False))
    return checks


def check_corpus(corpus_dir: Path) -> Check:
    """Count files by extension. Reads nothing into the database (§6.1 item 10)."""
    if not corpus_dir.is_dir():
        return Check(
            "corpus",
            False,
            f"not found: {corpus_dir}",
            required=False,
        )
    counts: dict[str, int] = {}
    total_bytes = 0
    for path in corpus_dir.rglob("*"):
        if path.is_file():
            counts[path.suffix.lower()] = counts.get(path.suffix.lower(), 0) + 1
            total_bytes += path.stat().st_size
    summary = ", ".join(f"{n}{ext}" for ext, n in sorted(counts.items()))
    return Check(
        "corpus",
        bool(counts),
        f"{sum(counts.values())} files ({summary}), {total_bytes / 1e6:.1f} MB",
        required=False,
        extra={"counts": counts, "bytes": total_bytes},
    )


# --------------------------------------------------------------------------- #
# Report
# --------------------------------------------------------------------------- #


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--skip-reranker", action="store_true")
    args = parser.parse_args()

    from app.settings import get_settings

    settings = get_settings()

    checks: list[Check] = [check_python(), check_node()]
    checks.extend(check_postgres())

    ollama_checks, models = check_ollama(settings.ollama_host)
    checks.extend(ollama_checks)

    roles: dict[str, str | None] = {"embed": None, "chat": None, "router": None}
    if models:
        classified = classify(models)
        embed_model = pick_embed(classified["embedding"])
        roles["embed"] = embed_model
        if embed_model is None:
            checks.append(
                Check(
                    "embed_model",
                    False,
                    "no embedding model pulled",
                    remedy="ollama pull bge-m3   # multilingual; best for this corpus",
                )
            )
        else:
            checks.append(Check("embed_model", True, embed_model))
            checks.append(probe_embed_dimension(settings.ollama_host, embed_model))

        from app.config import CHAT_MODEL, ROUTER_MODEL

        names = {m["name"] for m in models}
        roles["chat"], roles["router"] = CHAT_MODEL, ROUTER_MODEL
        checks.append(
            Check(
                "chat_model",
                CHAT_MODEL in names,
                CHAT_MODEL if CHAT_MODEL in names else f"{CHAT_MODEL} not pulled",
                remedy=f"ollama pull {CHAT_MODEL}",
            )
        )
        checks.append(
            Check(
                "router_model",
                ROUTER_MODEL in names,
                ROUTER_MODEL if ROUTER_MODEL in names else f"{ROUTER_MODEL} not pulled",
                remedy=f"ollama pull {ROUTER_MODEL}",
            )
        )

    checks.append(check_mps())
    if not args.skip_reranker:
        checks.append(check_reranker(settings.reranker_model))
    checks.extend(check_disk_and_memory())
    checks.append(check_corpus(settings.corpus_dir))

    # Configuration completeness — the .env problems from settings.validate().
    for problem in settings.problems:
        checks.append(Check("config", False, problem, remedy="see .env.example"))
    if not settings.problems:
        checks.append(Check("config", True, "admin credentials and session secret present"))

    if args.json:
        print(json.dumps({"checks": [asdict(c) for c in checks], "roles": roles}, indent=2))
    else:
        print(f"\n{'LGU Knowledge Base — environment probe':^64}")
        print("=" * 64)
        for check in checks:
            if check.ok:
                mark, colour = "PASS", GREEN
            elif check.required:
                mark, colour = "FAIL", RED
            else:
                mark, colour = "WARN", YELLOW
            print(f"{colour}{mark}{RESET}  {check.name:18s} {check.value}")
            if not check.ok and check.remedy:
                print(f"      {DIM}remedy: {check.remedy}{RESET}")

        if models:
            print(f"\n{'Models':^64}\n" + "-" * 64)
            for model in sorted(models, key=lambda m: m["name"]):
                caps = ",".join(model.get("capabilities") or [])
                print(
                    f"  {model['name']:28s} {model['size'] / 1e9:5.2f} GB  "
                    f"{model['details'].get('parameter_size', ''):>8s}  {caps}"
                )
            print("\n  role assignment:")
            for role, name in roles.items():
                print(f"    {role:8s} {name}")

    failed = [c for c in checks if not c.ok and c.required]
    if failed:
        print(f"\n{RED}{len(failed)} required check(s) failed{RESET}")
        return 1
    warned = [c for c in checks if not c.ok]
    print(
        f"\n{GREEN}all required checks passed{RESET}"
        + (f" ({len(warned)} warning(s))" if warned else "")
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
