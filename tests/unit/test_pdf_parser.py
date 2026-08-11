"""The PDF parser's block shaping, relative heading threshold and scan detection.

PyMuPDF is not installed for the automated tiers and a real PDF would make this
an L2 test, so a stub module standing in for ``pymupdf`` is injected for the
duration of each test. What is under test is entirely ours: the percentile
threshold, the page-break blocks, the title choice and the ``no_text_layer``
finding — none of which depend on the real library's rendering.
"""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from app.adapters.parsers.pdf import (
    MIN_CHARS_PER_PAGE,
    PdfParser,
    percentile,
)


def line(text: str, size: float) -> dict:
    return {"spans": [{"text": text, "size": size}]}


def page(*lines: dict) -> SimpleNamespace:
    return SimpleNamespace(get_text=lambda _kind: {"blocks": [{"lines": list(lines)}]})


class FakeDocument:
    def __init__(self, pages: list[SimpleNamespace]) -> None:
        self._pages = pages
        self.closed = False

    def __iter__(self):
        return iter(self._pages)

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def stub_pymupdf(monkeypatch):
    """Install a stub ``pymupdf`` whose ``open`` returns the pages a test sets."""
    document = FakeDocument([])
    module = SimpleNamespace(open=lambda _path: document)
    monkeypatch.setitem(sys.modules, "pymupdf", module)

    def with_pages(*pages: SimpleNamespace) -> FakeDocument:
        document._pages = list(pages)
        return document

    return with_pages


def body(text: str = "x" * MIN_CHARS_PER_PAGE) -> dict:
    """A line long enough that its page is not counted as text-free."""
    return line(text, 10.0)


#: Body text on its own page, at a size no heading test needs to reason about.
LONG_BODY = "the body of the ordinance runs for rather more than fifty characters"


class TestPercentile:
    def test_an_empty_list_has_no_threshold(self):
        assert percentile([], 0.85) == 0.0

    def test_a_single_value_is_its_own_percentile(self):
        assert percentile([12.0], 0.85) == 12.0

    def test_the_result_is_drawn_from_the_values_themselves(self):
        assert percentile([1.0, 5.0, 9.0], 1.0) == 9.0
        assert percentile([1.0, 5.0, 9.0], 0.0) == 1.0

    def test_input_order_does_not_matter(self):
        assert percentile([9.0, 1.0, 5.0], 0.5) == percentile([1.0, 5.0, 9.0], 0.5)


class TestBlocks:
    def test_the_largest_font_becomes_a_heading_and_the_title(self, stub_pymupdf):
        stub_pymupdf(page(line("AN ORDINANCE", 20.0), body(LONG_BODY)))
        parsed = PdfParser().parse("ordinance.pdf")

        heading = next(block for block in parsed.blocks if block.kind == "heading")
        assert heading.text == "AN ORDINANCE"
        assert heading.depth == 1
        assert parsed.title == "AN ORDINANCE"

    def test_the_threshold_is_relative_to_this_document(self, stub_pymupdf):
        """14pt is a heading here and body text in the next document (§7.1).

        Absolute point sizes are meaningless across LGU templates, so the same
        size must be classified differently depending on its own distribution.
        """
        stub_pymupdf(page(line("SECTION 1", 14.0), body(LONG_BODY)))
        small = PdfParser().parse("a.pdf")

        stub_pymupdf(page(line("TITLE", 40.0), line("SECTION 1", 14.0), body(LONG_BODY)))
        large = PdfParser().parse("b.pdf")

        assert [b.kind for b in small.blocks if b.text == "SECTION 1"] == ["heading"]
        assert [b.kind for b in large.blocks if b.text == "SECTION 1"] == ["paragraph"]

    def test_a_long_line_in_a_large_font_stays_a_paragraph(self, stub_pymupdf):
        stub_pymupdf(page(line(("word " * 40).strip(), 20.0), body()))
        parsed = PdfParser().parse("verbose.pdf")

        assert [block.kind for block in parsed.blocks] == ["paragraph", "paragraph"]
        assert parsed.title == "verbose"

    def test_blank_lines_are_dropped_and_text_is_stripped(self, stub_pymupdf):
        stub_pymupdf(page(line("   ", 10.0), body(f"  {LONG_BODY}  ")))
        parsed = PdfParser().parse("padded.pdf")

        assert [block.text for block in parsed.blocks] == [LONG_BODY]

    def test_a_line_takes_the_largest_span_size_it_contains(self, stub_pymupdf):
        mixed = {"spans": [{"text": "SEC. ", "size": 9.0}, {"text": "1", "size": 22.0}]}
        stub_pymupdf(page(mixed, body(LONG_BODY)))
        parsed = PdfParser().parse("mixed.pdf")

        assert parsed.title == "SEC. 1"

    def test_page_numbers_are_recorded_and_breaks_separate_pages(self, stub_pymupdf):
        stub_pymupdf(page(body(f"first page: {LONG_BODY}")), page(body(f"second: {LONG_BODY}")))
        parsed = PdfParser().parse("two.pdf")

        assert [(block.kind, block.page) for block in parsed.blocks] == [
            ("heading", 1),
            ("page_break", 1),
            ("heading", 2),
        ]
        assert parsed.page_count == 2

    def test_no_trailing_page_break_after_the_last_page(self, stub_pymupdf):
        stub_pymupdf(page(body(LONG_BODY)))
        parsed = PdfParser().parse("one.pdf")

        assert [block.kind for block in parsed.blocks] == ["heading"]

    def test_raw_text_joins_the_blocks_and_skips_the_breaks(self, stub_pymupdf):
        first, second = f"first: {LONG_BODY}", f"second: {LONG_BODY}"
        stub_pymupdf(page(body(first)), page(body(second)))
        parsed = PdfParser().parse("two.pdf")

        assert parsed.raw_text == f"{first}\n{second}"

    def test_an_empty_pdf_yields_an_empty_document_not_an_error(self, stub_pymupdf):
        stub_pymupdf()
        parsed = PdfParser().parse("empty.pdf")

        assert (parsed.blocks, parsed.raw_text, parsed.page_count) == ([], "", 0)
        assert parsed.findings == []

    def test_the_document_is_closed(self, stub_pymupdf):
        document = stub_pymupdf(page(body()))
        PdfParser().parse("closed.pdf")

        assert document.closed


class TestSourceMeta:
    def test_the_parser_reports_what_it_decided(self, stub_pymupdf):
        stub_pymupdf(page(line("TITLE", 20.0), body(LONG_BODY)))
        parsed = PdfParser().parse("meta.pdf")

        assert parsed.source_meta["parser"] == "pdf"
        assert parsed.source_meta["heading_size_threshold"] == 20.0
        assert parsed.source_meta["empty_pages"] == 0


class TestScannedDocuments:
    def test_a_text_free_majority_is_flagged_rather_than_ingested_blank(self, stub_pymupdf):
        stub_pymupdf(page(line("scan", 10.0)), page(line("scan", 10.0)), page(body()))
        parsed = PdfParser().parse("scanned.pdf")

        assert [finding.code for finding in parsed.findings] == ["no_text_layer"]
        finding = parsed.findings[0]
        assert finding.severity == "error"
        assert finding.field == "raw_text"
        assert "2 of 3 pages" in finding.message
        assert parsed.source_meta["empty_pages"] == 2

    def test_exactly_half_the_pages_being_thin_is_not_enough(self, stub_pymupdf):
        stub_pymupdf(page(line("thin", 10.0)), page(body()))
        parsed = PdfParser().parse("half.pdf")

        assert parsed.findings == []

    def test_a_flagged_document_still_returns_the_text_it_found(self, stub_pymupdf):
        stub_pymupdf(page(line("a stray caption", 10.0)))
        parsed = PdfParser().parse("caption.pdf")

        assert parsed.raw_text == "a stray caption"
        assert parsed.findings
