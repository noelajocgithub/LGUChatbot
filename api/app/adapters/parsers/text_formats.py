"""Markdown, TXT, CSV and XLSX parsers (§7.1).

Adapters, but each returns a pure ``ParsedDocument``, so parser tests are
file-in / structure-out against committed fixtures with no database.

CSV and XLSX are treated as **prose** here. Phase 3 adds the structured catalog
path, and the same file may be re-imported as a dataset — the two paths coexist
rather than replacing one another.
"""

from __future__ import annotations

import csv
import io
import re
from pathlib import Path

from app.core.models import Block, ParsedDocument

#: Encodings to try, in order (§7.1). Excel on Windows writes utf-8-sig; older
#: municipal exports are frequently latin-1.
ENCODINGS = ("utf-8", "utf-8-sig", "latin-1")


def read_text(path: Path) -> tuple[str, str]:
    """Return ``(text, encoding)``, sniffing the encodings §7.1 lists.

    The BOM is checked **explicitly rather than by decode order**: plain
    ``utf-8`` decodes a BOM successfully, as the character ``\\ufeff``, so a
    try-utf-8-first loop silently leaves the marker glued to the first column
    name — every header lookup for that column then misses.

    latin-1 is the terminal fallback because it never raises: any byte sequence
    decodes, which is preferable to failing an ingest over one stray character.
    """
    raw = path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig"), "utf-8-sig"
    for encoding in ENCODINGS:
        if encoding == "utf-8-sig":
            continue  # handled above; only meaningful when a BOM is present
        try:
            return raw.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace"), "latin-1"


# --------------------------------------------------------------------------- #
# Markdown
# --------------------------------------------------------------------------- #

_RE_ATX = re.compile(r"^(#{1,6})\s+(.*)$")
_RE_TABLE_ROW = re.compile(r"^\s*\|.*\|\s*$")

#: Approximate characters per token for legal English (`core.chunking`). Used
#: only to decide when a paragraph run is long enough to stand as a block.
_CHARS_PER_TOKEN = 4
#: Pack paragraphs up to roughly this many tokens before starting a new block.
#: Comfortably under ``chunk_target_tokens`` (450) so the chunker still decides
#: the final boundaries; this only stops blocks being *absurdly* small.
_BLOCK_SOFT_TOKENS = 300
_BLOCK_SOFT_CHARS = _BLOCK_SOFT_TOKENS * _CHARS_PER_TOKEN


def pack_paragraphs(paragraphs: list[str], *, soft_chars: int = _BLOCK_SOFT_CHARS) -> list[str]:
    """Group consecutive paragraphs into blocks of a usable size.

    A blank line is a paragraph break, not a topic change, and treating it as
    one is what wrecked this corpus. Documents exported as "markdown" with no
    headings at all are one blank-line-separated line each, so every line became
    its own block, its own section, and its own chunk:

        9 tokens | 'Honorable Cromwell P. Nortega\\n- Member'

    Measured on the live index before this change: the JSON-ingested documents
    had a **median chunk of 426 tokens** against a 450 target, while the
    markdown-ingested ones had a **median of 56**, with 75.7% under 100 tokens —
    and those were 96% of the corpus. Retrieval then hands the model five
    fragments instead of five provisions, which is why answers were short and
    thin however the prompt was worded.

    Headings and tables still break a block, so a structured document is
    unaffected. This only rescues the unstructured case.
    """
    blocks: list[str] = []
    current: list[str] = []
    size = 0
    for paragraph in paragraphs:
        current.append(paragraph)
        size += len(paragraph)
        if size >= soft_chars:
            blocks.append("\n\n".join(current))
            current, size = [], 0
    if current:
        blocks.append("\n\n".join(current))
    return blocks


class MarkdownParser:
    name = "markdown"
    extensions = (".md", ".markdown")

    def parse(self, path: str | Path) -> ParsedDocument:
        p = Path(path)
        text, encoding = read_text(p)
        blocks: list[Block] = []
        buffer: list[str] = []
        # Paragraphs accumulate here and are packed into usable blocks at the
        # next structural break. Without this a blank-line-separated document
        # with no headings becomes one block per line — see `pack_paragraphs`.
        pending: list[str] = []
        in_table = False
        title: str | None = None

        def emit_pending() -> None:
            nonlocal pending
            for body in pack_paragraphs(pending):
                blocks.append(Block(kind="paragraph", text=body))
            pending = []

        def flush(kind: str = "paragraph") -> None:
            nonlocal buffer, in_table
            if buffer:
                body = "\n".join(buffer).strip()
                if body:
                    if kind == "paragraph":
                        pending.append(body)
                    else:
                        # A table is a record; it must never be merged with
                        # surrounding prose or split across blocks.
                        emit_pending()
                        blocks.append(Block(kind=kind, text=body))  # type: ignore[arg-type]
            buffer = []
            in_table = False

        for line in text.splitlines():
            heading = _RE_ATX.match(line)
            if heading:
                flush("table" if in_table else "paragraph")
                emit_pending()
                depth = len(heading.group(1))
                label = heading.group(2).strip()
                if title is None:
                    title = label
                blocks.append(Block(kind="heading", text=label, depth=depth))
                continue

            if _RE_TABLE_ROW.match(line):
                # Tables are preserved as pipe tables so a row is never split
                # mid-record by the chunker.
                if not in_table:
                    flush()
                    in_table = True
                buffer.append(line.rstrip())
                continue

            if in_table:
                flush("table")
            if not line.strip():
                flush()
            else:
                buffer.append(line.rstrip())

        flush("table" if in_table else "paragraph")
        emit_pending()
        return ParsedDocument(
            title=title or p.stem,
            raw_text=text,
            blocks=blocks,
            source_meta={"encoding": encoding, "parser": self.name},
        )


# --------------------------------------------------------------------------- #
# Plain text
# --------------------------------------------------------------------------- #

#: §7.1 heuristics, plus the bracketed form the operator's TXT fixture uses.
_RE_SECTION = re.compile(r"^\s*(SECTION|SEC\.)\s*\.?\s*\d+", re.I)
_RE_NUMBERED = re.compile(r"^\s*\d+(\.\d+)*[.)]\s+\S")
_RE_BRACKETED = re.compile(r"^\s*\[(.+)\]\s*$")
_RE_BANNER = re.compile(r"^\s*[=*_-]{5,}\s*$")


def looks_like_heading(line: str) -> bool:
    stripped = line.strip()
    if not stripped or len(stripped) > 80:
        return False
    if _RE_BRACKETED.match(stripped) or _RE_SECTION.match(stripped):
        return True
    if _RE_NUMBERED.match(stripped):
        return True
    # ALL-CAPS lines under 80 chars, with at least one letter.
    return stripped.isupper() and any(c.isalpha() for c in stripped)


class TxtParser:
    name = "txt"
    extensions = (".txt",)

    def parse(self, path: str | Path) -> ParsedDocument:
        p = Path(path)
        text, encoding = read_text(p)
        blocks: list[Block] = []
        buffer: list[str] = []
        title: str | None = None

        def flush() -> None:
            nonlocal buffer
            body = "\n".join(buffer).strip()
            if body:
                blocks.append(Block(kind="paragraph", text=body))
            buffer = []

        for line in text.splitlines():
            if _RE_BANNER.match(line):
                # Decorative rules carry no content and would otherwise become
                # spurious ALL-CAPS-adjacent headings.
                flush()
                continue
            if looks_like_heading(line):
                flush()
                label = line.strip()
                bracketed = _RE_BRACKETED.match(label)
                if bracketed:
                    label = bracketed.group(1).strip()
                if title is None:
                    title = label
                blocks.append(Block(kind="heading", text=label, depth=1))
                continue
            buffer.append(line.rstrip())
        flush()

        return ParsedDocument(
            title=title or p.stem,
            raw_text=text,
            blocks=blocks,
            source_meta={"encoding": encoding, "parser": self.name},
        )


# --------------------------------------------------------------------------- #
# CSV
# --------------------------------------------------------------------------- #

#: Rows per rendered table block. The header repeats on each, so a chunk always
#: carries the column names its values belong to.
CSV_ROWS_PER_BLOCK = 20


def render_markdown_table(header: list[str], rows: list[list[str]]) -> str:
    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join("---" for _ in header) + " |",
    ]
    for row in rows:
        padded = list(row) + [""] * (len(header) - len(row))
        cells = [str(cell).replace("|", "\\|") for cell in padded[: len(header)]]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


class CsvParser:
    """Phase 1 prose path. Phase 3 re-imports the same file as a dataset."""

    name = "csv"
    extensions = (".csv",)

    def parse(self, path: str | Path) -> ParsedDocument:
        p = Path(path)
        text, encoding = read_text(p)

        try:
            dialect = csv.Sniffer().sniff(text[:8192], delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel  # single-column files defeat the sniffer

        reader = csv.reader(io.StringIO(text), dialect)
        rows = [row for row in reader if any(str(cell).strip() for cell in row)]
        if not rows:
            return ParsedDocument(
                title=p.stem,
                raw_text=text,
                blocks=[],
                source_meta={"encoding": encoding, "parser": self.name, "rows": 0},
            )

        header, body = rows[0], rows[1:]
        blocks = [Block(kind="heading", text=p.stem, depth=1)]
        for start in range(0, len(body), CSV_ROWS_PER_BLOCK):
            blocks.append(
                Block(
                    kind="table",
                    text=render_markdown_table(header, body[start : start + CSV_ROWS_PER_BLOCK]),
                )
            )

        return ParsedDocument(
            title=p.stem,
            raw_text=text,
            blocks=blocks,
            source_meta={
                "encoding": encoding,
                "parser": self.name,
                "delimiter": getattr(dialect, "delimiter", ","),
                "columns": header,
                "rows": len(body),
            },
        )


# --------------------------------------------------------------------------- #
# XLSX
# --------------------------------------------------------------------------- #


class XlsxParser:
    """One logical document per sheet; the sheet name is the top heading."""

    name = "xlsx"
    extensions = (".xlsx", ".xlsm")

    def parse(self, path: str | Path) -> ParsedDocument:
        from openpyxl import load_workbook

        p = Path(path)
        workbook = load_workbook(p, read_only=True, data_only=True)
        blocks: list[Block] = []
        sheet_names: list[str] = []
        total_rows = 0

        for sheet in workbook.worksheets:
            rows = [
                ["" if cell is None else str(cell) for cell in row]
                for row in sheet.iter_rows(values_only=True)
            ]
            # Skip empty rows and columns (§7.1).
            rows = [row for row in rows if any(cell.strip() for cell in row)]
            if not rows:
                continue

            keep = [
                index
                for index in range(max(len(row) for row in rows))
                if any(index < len(row) and row[index].strip() for row in rows)
            ]
            rows = [[row[i] if i < len(row) else "" for i in keep] for row in rows]

            sheet_names.append(sheet.title)
            blocks.append(Block(kind="heading", text=sheet.title, depth=1))
            header, body = rows[0], rows[1:]
            total_rows += len(body)
            for start in range(0, len(body), CSV_ROWS_PER_BLOCK):
                blocks.append(
                    Block(
                        kind="table",
                        text=render_markdown_table(
                            header, body[start : start + CSV_ROWS_PER_BLOCK]
                        ),
                    )
                )

        workbook.close()
        return ParsedDocument(
            title=p.stem,
            raw_text="\n\n".join(block.text for block in blocks),
            blocks=blocks,
            source_meta={
                "parser": self.name,
                "sheets": sheet_names,
                "rows": total_rows,
            },
        )
