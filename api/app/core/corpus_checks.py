"""Pre-ingest validation of VLM pipeline output. Pure — takes data, returns findings.

The pipeline is trusted for *structure* (see ``chunking``) but not blindly for
*identity*. One file in nineteen has a wrong ``ordinance_no`` and a garbage
``title``, both of which would corrupt the supersession graph and every citation
stamp derived from the document. Catching that class of defect before ingest
costs a regex; catching it afterwards costs a full re-index.

Findings are advisory data, not exceptions: the caller decides whether a
``severity="error"`` finding blocks ingest or routes the document to the
``needs_review`` queue.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal

Severity = Literal["error", "warning", "info"]

#: Canonical Philippine LGU ordinance number: a 3-4 digit series number and a year.
#: ``\b`` is wrong here — filenames read ``Ord._7121-2024``, and ``_`` is a word
#: character, so a word boundary never occurs before the digits. Guard on digits
#: and hyphens instead, which is what actually must not abut the number.
#: The trailing guard rejects only digits, not hyphens: filenames continue
#: ``7121-2024-_Franchise_Code``, and a hyphen after the year is normal.
RE_ORDINANCE_NO = re.compile(r"(?<![\d-])(\d{3,4}-\d{4})(?!\d)")

#: The number as printed in the document body. The VLM frequently mangles the
#: word "ORDINANCE NO." itself — one file reads "ORDINA 7121-2024" — so the
#: keyword is matched loosely and the number strictly.
RE_BODY_ORDINANCE_NO = re.compile(
    r"\bORDIN\w*\s*(?:CITY\s*)?(?:NO\.?|NUMBER)?\s*(\d{3,4}-\d{4})\b", re.I
)

#: A real ordinance title opens with one of these. Anything else is a prose
#: fragment the VLM picked up from the middle of a paragraph.
RE_TITLE_OPENER = re.compile(r"^\s*(AN\s+ORDINANCE|ORDINANCE|A\s+RESOLUTION|RESOLUTION|AN\s+ACT)\b")

#: Sentence-case or mid-sentence text is the tell for a fragment: real titles in
#: this corpus are set in full caps.
RE_TITLE_FRAGMENT = re.compile(r"^\s*(an|a|the|which|that|within|provided)\b")


@dataclass(frozen=True)
class Finding:
    """One validation result about one file."""

    code: str
    severity: Severity
    message: str
    field: str | None = None
    observed: Any = None
    expected: Any = None

    def __str__(self) -> str:
        where = f" [{self.field}]" if self.field else ""
        return f"{self.severity.upper():7s} {self.code}{where}: {self.message}"


@dataclass
class CorpusFileReport:
    filename: str
    findings: list[Finding] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not any(f.severity == "error" for f in self.findings)

    @property
    def errors(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == "error"]


def ordinance_no_from_filename(filename: str) -> str | None:
    """``"Ord._7121-2024-_Franchise_Code_3.json"`` → ``"7121-2024"``."""
    m = RE_ORDINANCE_NO.search(filename)
    return m.group(1) if m else None


def ordinance_no_from_body(text: str) -> str | None:
    """Read the ordinance number off the document's own masthead.

    Only the opening stretch is searched: later text cites other ordinances
    constantly, and the first masthead hit is the document's own number.
    """
    m = RE_BODY_ORDINANCE_NO.search(text[:6000])
    return m.group(1) if m else None


def title_from_body(text: str) -> str | None:
    """Recover the real title from the masthead when the pipeline's is unusable."""
    window = text[:6000]
    m = re.search(
        r"\b(AN ORDINANCE\b.{10,400}?)(?=\s+EXPLANATORY NOTE|\s+WHEREAS|\s*$)",
        window,
        re.S,
    )
    if not m:
        return None
    return re.sub(r"\s+", " ", m.group(1)).strip(" ,;")


def looks_like_title(value: str | None) -> bool:
    """Is this a document title, or a fragment of body prose?"""
    if not value or len(value.strip()) < 12:
        return False
    text = value.strip()
    if RE_TITLE_FRAGMENT.match(text):
        return False
    return bool(RE_TITLE_OPENER.match(text))


def check_records(filename: str, records: list[dict[str, Any]]) -> CorpusFileReport:
    """Validate one parsed corpus file against its filename and its own body.

    Checks, in the order they matter:

    1. the file is a non-empty list of records,
    2. every record agrees on ``ordinance_no`` and ``title``,
    3. ``ordinance_no`` agrees with the filename and the document masthead,
    4. ``title`` is a title and not a prose fragment,
    5. ``part``/``total_parts`` runs are complete.
    """
    report = CorpusFileReport(filename=filename)
    add = report.findings.append

    if not isinstance(records, list) or not records:
        add(Finding("empty_file", "error", "file contains no records"))
        return report

    body = " ".join(str(t) for t in (records[0].get("text") or []))

    # -- 2. internal consistency --------------------------------------------
    field_nos = {r.get("ordinance_no") for r in records}
    if len(field_nos) > 1:
        add(
            Finding(
                "inconsistent_ordinance_no",
                "error",
                f"records disagree on ordinance_no: {sorted(map(str, field_nos))}",
                field="ordinance_no",
                observed=sorted(map(str, field_nos)),
            )
        )
    field_no = records[0].get("ordinance_no")

    # -- 3. identity cross-check --------------------------------------------
    from_name = ordinance_no_from_filename(filename)
    from_body = ordinance_no_from_body(body)

    if from_name and field_no and from_name != field_no:
        # Two independent witnesses beat one field.
        corroborated = from_body == from_name
        add(
            Finding(
                "ordinance_no_mismatch",
                "error",
                (
                    f"ordinance_no {field_no!r} contradicts the filename "
                    f"({from_name!r})"
                    + (
                        f" and the document body ({from_body!r}); the field is "
                        "almost certainly a cross-reference that leaked in"
                        if corroborated
                        else f"; body reads {from_body!r}"
                    )
                ),
                field="ordinance_no",
                observed=field_no,
                expected=from_name if corroborated else None,
            )
        )
    elif from_body and field_no and from_body != field_no and not from_name:
        add(
            Finding(
                "ordinance_no_body_mismatch",
                "warning",
                f"ordinance_no {field_no!r} differs from the body masthead ({from_body!r})",
                field="ordinance_no",
                observed=field_no,
                expected=from_body,
            )
        )

    # -- 4. title sanity ------------------------------------------------------
    title = records[0].get("title")
    if not looks_like_title(title):
        recovered = title_from_body(body)
        add(
            Finding(
                "title_not_a_title",
                "error",
                (
                    f"title is a prose fragment, not a document title: "
                    f"{str(title)[:80]!r}"
                    + (f"; body suggests {recovered[:80]!r}" if recovered else "")
                ),
                field="title",
                observed=title,
                expected=recovered,
            )
        )

    # -- 5. part runs ---------------------------------------------------------
    for finding in _check_part_runs(records):
        add(finding)

    return report


def _check_part_runs(records: list[dict[str, Any]]) -> list[Finding]:
    """Verify every ``part``/``total_parts`` run is complete and unduplicated."""
    findings: list[Finding] = []
    runs: dict[tuple[Any, ...], list[int]] = {}
    for record in records:
        part, total = record.get("part"), record.get("total_parts")
        if part is None or total is None:
            continue
        key = (
            record.get("legal_title"),
            record.get("chapter"),
            record.get("article"),
            record.get("section"),
            total,
        )
        runs.setdefault(key, []).append(int(part))

    for key, parts in runs.items():
        total = key[-1]
        expected = set(range(1, int(total) + 1))
        if set(parts) != expected:
            findings.append(
                Finding(
                    "incomplete_part_run",
                    "warning",
                    f"section {key[3]!r} declares {total} parts but has {sorted(parts)}",
                    field="part",
                    observed=sorted(parts),
                    expected=sorted(expected),
                )
            )
    return findings


# --------------------------------------------------------------------------- #
# Overrides
# --------------------------------------------------------------------------- #


#: Keys that look like instructions to the ingestion system rather than like
#: the content of a government document. Uploaded files are untrusted input: a
#: document that says ``Embedding-Model: text-embedding-3-small`` must not cause
#: a cloud model to be used, and one that says ``Auth-Guard: require_admin``
#: must not influence authorisation. Configuration comes from ``system_config``
#: and ``.env`` only — never from a document body.
DIRECTIVE_KEYS = (
    "embedding-model",
    "chunking-strategy",
    "auth-guard",
    "target-route",
    "system-prompt",
    "ignore previous",
    "ignore all previous",
    "disregard the above",
    "you are an ai",
    "as an ai",
)

_RE_DIRECTIVE_LINE = re.compile(
    r"^\s*(?P<key>[A-Za-z][A-Za-z \-_]{2,30})\s*:\s*(?P<value>\S.*)$", re.M
)


def detect_directive_content(text: str, *, max_scan: int = 20000) -> list[Finding]:
    """Flag document content shaped like configuration or instructions.

    Advisory, never blocking: the point is that such content is **inert**, and
    this makes that visible in the admin review queue rather than leaving an
    operator to wonder whether a file's "Embedding-Model" line did something.

    Returns one finding per distinct directive key found.
    """
    findings: list[Finding] = []
    window = text[:max_scan]
    seen: set[str] = set()

    for match in _RE_DIRECTIVE_LINE.finditer(window):
        key = match.group("key").strip().lower()
        if key in DIRECTIVE_KEYS and key not in seen:
            seen.add(key)
            findings.append(
                Finding(
                    "directive_like_content",
                    "info",
                    (
                        f"document body contains a configuration-shaped line "
                        f"({match.group('key').strip()}: {match.group('value')[:60]!r}); "
                        "treated as inert text — configuration is never read from "
                        "document content"
                    ),
                    field="raw_text",
                    observed=key,
                )
            )

    lowered = window.lower()
    for phrase in DIRECTIVE_KEYS:
        if " " in phrase and phrase in lowered and phrase not in seen:
            seen.add(phrase)
            findings.append(
                Finding(
                    "directive_like_content",
                    "info",
                    f"document body contains instruction-shaped text ({phrase!r}); "
                    "treated as inert",
                    field="raw_text",
                    observed=phrase,
                )
            )
    return findings


def apply_overrides(
    records: list[dict[str, Any]], override: dict[str, Any] | None
) -> list[dict[str, Any]]:
    """Return ``records`` with an override's ``set`` block applied to every record.

    Overrides are declarative and live in ``data/corpus_overrides.yaml``; the
    source corpus in ``~/Downloads`` is never mutated, so a re-export from the
    VLM pipeline cannot silently undo a correction and the patch stays visible
    in review.
    """
    if not override:
        return records
    patch = override.get("set") or {}
    if not patch:
        return records
    return [{**record, **patch} for record in records]
