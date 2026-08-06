"""PDF parser (§7.1). PyMuPDF, reading-order blocks, no OCR in Phase 1.

Two decisions worth stating:

* **Headings are detected by font-size percentile within the document**, not by
  absolute size. LGU PDFs come from a dozen different templates; a 14pt heading
  in one is body text in another, so only the distribution within a single
  document is meaningful.
* **A scanned PDF is flagged, not silently empty.** If most pages yield almost
  no text there is no text layer, and the document goes to ``needs_review`` with
  that reason stated rather than ingesting as a blank record.
"""

from __future__ import annotations

from pathlib import Path

from app.core.corpus_checks import Finding
from app.core.models import Block, ParsedDocument

#: Below this many characters, a page is considered to have no text layer.
MIN_CHARS_PER_PAGE = 50

#: A heading candidate must sit at or above this percentile of span sizes.
HEADING_PERCENTILE = 0.85

#: Headings are short. Anything longer is a paragraph in a large font.
MAX_HEADING_CHARS = 120


def percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round(fraction * (len(ordered) - 1)))))
    return ordered[index]


class PdfParser:
    name = "pdf"
    extensions = (".pdf",)

    def parse(self, path: str | Path) -> ParsedDocument:
        try:
            import pymupdf  # type: ignore[import-not-found]
        except ImportError:  # pragma: no cover - dependency-gated
            try:
                import fitz as pymupdf  # type: ignore[import-not-found]
            except ImportError as exc:
                raise RuntimeError(
                    "PyMuPDF is required for PDF parsing: uv pip install pymupdf"
                ) from exc

        p = Path(path)
        document = pymupdf.open(p)
        findings: list[Finding] = []

        # First pass: collect span sizes so the heading threshold is relative
        # to this document rather than to an absolute point size.
        sizes: list[float] = []
        pages: list[list[tuple[str, float]]] = []
        empty_pages = 0

        for page in document:
            page_items: list[tuple[str, float]] = []
            data = page.get_text("dict")
            page_chars = 0
            for block in data.get("blocks", []):
                for line in block.get("lines", []):
                    text = "".join(span.get("text", "") for span in line.get("spans", []))
                    if not text.strip():
                        continue
                    size = max(
                        (float(span.get("size", 0)) for span in line.get("spans", [])),
                        default=0.0,
                    )
                    page_items.append((text.strip(), size))
                    sizes.append(size)
                    page_chars += len(text)
            if page_chars < MIN_CHARS_PER_PAGE:
                empty_pages += 1
            pages.append(page_items)

        page_count = len(pages)
        threshold = percentile(sizes, HEADING_PERCENTILE)

        blocks: list[Block] = []
        title: str | None = None
        for page_number, items in enumerate(pages, 1):
            for text, size in items:
                is_heading = size >= threshold and len(text) <= MAX_HEADING_CHARS
                if is_heading and title is None:
                    title = text
                blocks.append(
                    Block(
                        kind="heading" if is_heading else "paragraph",
                        text=text,
                        depth=1 if is_heading else 0,
                        page=page_number,
                    )
                )
            if page_number < page_count:
                # Page breaks are emitted so chunks can carry page numbers.
                blocks.append(Block(kind="page_break", text="", page=page_number))

        if page_count and empty_pages > page_count / 2:
            findings.append(
                Finding(
                    "no_text_layer",
                    "error",
                    f"{empty_pages} of {page_count} pages yielded under "
                    f"{MIN_CHARS_PER_PAGE} characters — likely scanned, no text layer. "
                    "No OCR in Phase 1.",
                    field="raw_text",
                )
            )

        raw_text = "\n".join(block.text for block in blocks if block.text)
        document.close()
        return ParsedDocument(
            title=title or p.stem,
            raw_text=raw_text,
            blocks=blocks,
            page_count=page_count,
            source_meta={
                "parser": self.name,
                "heading_size_threshold": round(threshold, 2),
                "empty_pages": empty_pages,
            },
            findings=findings,
        )
