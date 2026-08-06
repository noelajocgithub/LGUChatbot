"""Parser for the VLM pipeline's JSON output.

This is the primary ingest path for this corpus: all 19 source files are JSON
arrays of pre-sectioned records, not raw PDFs (BUILD_SPEC §6.1a reconnaissance).

The adapter is deliberately thin. It reads bytes, applies declarative
corrections, runs validation, and hands ``core`` a ``ParsedDocument`` whose
blocks carry the pipeline's own structural fields. All decisions about how that
structure becomes a section tree live in ``core.chunking``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml

from app.core.chunking import build_heading_path
from app.core.corpus_checks import apply_overrides, check_records
from app.core.models import Block, ParsedDocument

#: Record keys copied verbatim into ``Block.structure`` for the chunker.
STRUCTURE_KEYS = ("legal_title", "chapter", "article", "section", "part", "total_parts")


class OverrideStore:
    """Declarative corrections loaded from ``data/corpus_overrides.yaml``."""

    def __init__(self, overrides: dict[str, dict[str, Any]] | None = None) -> None:
        self._overrides = overrides or {}

    @classmethod
    def from_file(cls, path: str | Path) -> OverrideStore:
        p = Path(path)
        if not p.exists():
            return cls({})
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        return cls(data.get("overrides") or {})

    def for_file(self, filename: str) -> dict[str, Any] | None:
        return self._overrides.get(filename)

    def filenames(self) -> list[str]:
        """Every patched filename, for stale-override reporting."""
        return list(self._overrides)

    def silenced_codes(self, filename: str) -> set[str]:
        entry = self.for_file(filename) or {}
        return set(entry.get("silences") or [])


class VlmJsonParser:
    """Implements ``DocumentParserPort`` for VLM pipeline JSON."""

    name = "vlm_json"
    extensions = (".json",)

    def __init__(self, overrides: OverrideStore | None = None) -> None:
        self._overrides = overrides or OverrideStore()

    def parse(self, path: str | Path) -> ParsedDocument:
        """Read one file into a ``ParsedDocument``.

        Validation findings travel on ``ParsedDocument.findings`` rather than
        being raised: a file with findings still ingests, but lands in the
        ``needs_review`` queue with the reason attached.
        """
        p = Path(path)
        raw = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            raise ValueError(f"{p.name}: expected a JSON array of records")

        override = self._overrides.for_file(p.name)
        records = apply_overrides(raw, override)

        report = check_records(p.name, records)
        if override:
            silenced = self._overrides.silenced_codes(p.name)
            report.findings = [f for f in report.findings if f.code not in silenced]

        blocks: list[Block] = []
        for record in records:
            structure = {k: record.get(k) for k in STRUCTURE_KEYS}
            body = "\n\n".join(str(t) for t in (record.get("text") or []) if t)
            if not body.strip():
                continue
            blocks.append(Block(kind="paragraph", text=body, structure=structure))

        first = records[0] if records else {}
        return ParsedDocument(
            title=str(first.get("title") or p.stem),
            raw_text="\n\n".join(b.text for b in blocks),
            blocks=blocks,
            page_count=None,
            source_meta={
                # Preferred over LLM extraction per §6.1a; the ingest service
                # sets metadata_source='pipeline' when these are present.
                "reference_no": first.get("ordinance_no"),
                "title": first.get("title"),
                "record_count": len(records),
                "patched": bool(override),
                "patch_reason": (override or {}).get("reason"),
                "heading_paths": sorted(
                    {hp for b in blocks if (hp := build_heading_path(b.structure))}
                ),
            },
            findings=list(report.findings),
        )
