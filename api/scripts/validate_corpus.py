#!/usr/bin/env python3
"""Validate the VLM corpus before ingest, and report on the override file.

Run this whenever the corpus is re-exported from the VLM pipeline::

    python api/scripts/validate_corpus.py
    python api/scripts/validate_corpus.py --corpus /path/to/dir --verbose

Exit codes: ``0`` clean, ``1`` unresolved errors, ``2`` the corpus is missing.

The report covers three things:

* **defects** the pipeline introduced, cross-checked against the filename and
  the document's own masthead,
* **stale overrides** — corrections that are no longer needed because the
  pipeline output has been fixed upstream. Leaving those in place would
  silently re-apply an obsolete patch,
* **coverage** of the temporal fields, so it is obvious how many documents will
  land in the ``needs_review`` queue and why.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "api"))

from app.adapters.parsers.vlm_json import OverrideStore  # noqa: E402
from app.config import EFFECTIVITY_POLICY  # noqa: E402
from app.core.chunking import chunk_document  # noqa: E402
from app.core.corpus_checks import apply_overrides, check_records  # noqa: E402
from app.core.models import Block, ExtractedMetadata  # noqa: E402
from app.core.temporal import (  # noqa: E402
    apply_effectivity_derivation,
    extract_supersedes,
    parse_date,
)

DEFAULT_CORPUS = Path("/Users/noelajoc/Downloads/Cleaned Data VLM pipeline 2")
DEFAULT_OVERRIDES = REPO_ROOT / "data" / "corpus_overrides.yaml"

STRUCTURE_KEYS = ("legal_title", "chapter", "article", "section", "part", "total_parts")

GREEN, YELLOW, RED, DIM, RESET = "\033[32m", "\033[33m", "\033[31m", "\033[2m", "\033[0m"


def approval_date_from(text: str, today: date) -> date | None:
    """Best-effort approval date for the report only.

    The real pipeline uses the §7.3 LLM extraction pass; this is a deliberately
    dumb stand-in so the script stays offline and dependency-free.
    """
    import re

    m = re.search(
        r"(?:Unanimously\s+Approved|Approved)\s*Date\s*:?\s*([A-Za-z]+\s+\d{1,2},?\s+\d{4})",
        text,
    )
    return parse_date(m.group(1), today=today) if m else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--overrides", type=Path, default=DEFAULT_OVERRIDES)
    parser.add_argument("--today", type=date.fromisoformat, default=date.today())
    parser.add_argument(
        "--policy",
        choices=("immediate", "derive"),
        default=EFFECTIVITY_POLICY,
        help="effectivity policy; defaults to the configured value",
    )
    parser.add_argument("--verbose", "-v", action="store_true")
    args = parser.parse_args()

    if not args.corpus.is_dir():
        print(f"{RED}corpus directory not found: {args.corpus}{RESET}", file=sys.stderr)
        return 2

    store = OverrideStore.from_file(args.overrides)
    files = sorted(args.corpus.glob("*.json"))
    if not files:
        print(f"{RED}no .json files in {args.corpus}{RESET}", file=sys.stderr)
        return 2

    print(f"Corpus:    {args.corpus}")
    print(f"Overrides: {args.overrides}")
    print(f"As of:     {args.today.isoformat()}")
    print(f"Policy:    effectivity = {args.policy}\n")

    total_errors = 0
    total_warnings = 0
    still_needed: set[str] = set()
    stats = {
        "docs": 0,
        "sections": 0,
        "chunks": 0,
        "merged": 0,
        "exact": 0,
        "approximate": 0,
        "indeterminate": 0,
        "no_clause": 0,
        "edges": 0,
        "patched": 0,
    }

    for path in files:
        raw = json.loads(path.read_text(encoding="utf-8"))
        override = store.for_file(path.name)

        # Validate the *raw* records so we can tell whether the override is
        # still earning its place.
        raw_report = check_records(path.name, raw)
        raw_codes = {f.code for f in raw_report.findings}
        if override:
            stats["patched"] += 1
            still_needed |= raw_codes & store.silenced_codes(path.name)

        records = apply_overrides(raw, override)
        report = check_records(path.name, records)
        if override:
            report.findings = [
                f for f in report.findings if f.code not in store.silenced_codes(path.name)
            ]

        errors = [f for f in report.findings if f.severity == "error"]
        warnings = [f for f in report.findings if f.severity == "warning"]
        total_errors += len(errors)
        total_warnings += len(warnings)

        blocks = [
            Block(
                kind="paragraph",
                text="\n\n".join(str(t) for t in (r.get("text") or []) if t),
                structure={k: r.get(k) for k in STRUCTURE_KEYS},
            )
            for r in records
            if any(str(t).strip() for t in (r.get("text") or []))
        ]
        sections, chunks = chunk_document(blocks)
        full_text = " ".join(b.text for b in blocks)
        ref = records[0].get("ordinance_no")

        meta = apply_effectivity_derivation(
            ExtractedMetadata(
                reference_no=ref,
                approved_date=approval_date_from(full_text, args.today),
            ),
            raw_text=full_text,
            today=args.today,
            policy=args.policy,
        )
        edges = extract_supersedes(full_text, self_reference=ref)
        rel = meta.relative_effectivity

        if args.policy == "immediate":
            # The clause is recorded but never applied, so the only question is
            # whether a passage date was found at all.
            if meta.effective_date is None:
                kind, colour = "in force (no date on record)", YELLOW
                stats["no_clause"] += 1
            else:
                kind, colour = f"in force from {meta.effective_date}", GREEN
                stats["exact"] += 1
        elif rel is None:
            kind, colour = "no effectivity clause", YELLOW
            stats["no_clause"] += 1
        elif not rel.determinate:
            kind, colour = "indeterminate", YELLOW
            stats["indeterminate"] += 1
        elif meta.effective_date_is_approximate:
            kind, colour = f"~{meta.effective_date} (approx)", DIM
            stats["approximate"] += 1
        else:
            kind, colour = f"{meta.effective_date}", GREEN
            stats["exact"] += 1

        stats["docs"] += 1
        stats["sections"] += len(sections)
        stats["chunks"] += len(chunks)
        stats["merged"] += sum(1 for b in blocks if b.structure.get("part"))
        stats["edges"] += len(edges)

        mark = (
            f"{RED}FAIL{RESET}"
            if errors
            else (f"{YELLOW}WARN{RESET}" if warnings else f"{GREEN} OK {RESET}")
        )
        patch = f" {DIM}[patched]{RESET}" if override else ""
        print(
            f"{mark} {str(ref):11s} {len(sections):4d} sec {len(chunks):4d} chk "
            f"{len(edges):3d} edges  {colour}{kind}{RESET}{patch}"
        )
        for finding in report.findings:
            print(f"       {finding}")
        if args.verbose and edges:
            print(f"       {DIM}supersedes: {', '.join(edges)}{RESET}")

    print(f"\n{'-' * 72}")
    print(
        f"{stats['docs']} documents  {stats['sections']} sections  "
        f"{stats['chunks']} chunks  {stats['edges']} supersession edges"
    )
    if args.policy == "immediate":
        print(
            f"effectivity (immediate policy): {stats['exact']} with a passage date, "
            f"{stats['no_clause']} without — all treated as in force"
        )
    else:
        print(
            f"effective dates: {stats['exact']} exact, {stats['approximate']} approximate, "
            f"{stats['indeterminate']} indeterminate, {stats['no_clause']} absent"
        )

    # Stale-override detection.
    for filename in store.filenames():
        silenced = store.silenced_codes(filename)
        if silenced and not (silenced & still_needed):
            print(
                f"{YELLOW}stale override:{RESET} {filename} silences {sorted(silenced)} "
                "but the raw pipeline output no longer trips those checks — "
                "the upstream data may have been fixed; consider removing it"
            )

    if total_errors:
        print(f"{RED}{total_errors} unresolved error(s){RESET}")
        return 1
    print(f"{GREEN}no unresolved errors{RESET}", end="")
    print(f" ({total_warnings} warning(s))" if total_warnings else "")
    return 0


if __name__ == "__main__":
    sys.exit(main())
