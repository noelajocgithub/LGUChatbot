"""Parser tests (§7.1) — file in, structure out. No database, no models."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.adapters.parsers.registry import ParserRegistry
from app.adapters.parsers.text_formats import (
    CsvParser,
    MarkdownParser,
    TxtParser,
    XlsxParser,
    looks_like_heading,
    read_text,
    render_markdown_table,
)
from app.adapters.parsers.vlm_json import OverrideStore, VlmJsonParser
from app.core.models import ParsedDocument

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
CORPUS = FIXTURES / "corpus"
CATALOG = FIXTURES / "catalog"
REPO_ROOT = Path(__file__).resolve().parents[2]


class TestRegistry:
    def test_covers_every_format_the_spec_lists(self):
        supported = ParserRegistry().supported_extensions
        assert {".md", ".txt", ".json", ".pdf", ".csv", ".xlsx"} <= supported

    def test_an_unknown_extension_is_a_clear_error(self):
        with pytest.raises(ValueError, match="no parser"):
            ParserRegistry().for_path("notes.docx")

    def test_extension_matching_is_case_insensitive(self):
        assert ParserRegistry().for_path("REPORT.CSV").name == "csv"


class TestEncodingSniffing:
    def test_utf8_with_bom_is_decoded_without_the_marker(self, tmp_path):
        """§7.1 lists utf-8-sig; Excel on Windows writes it."""
        path = tmp_path / "bom.csv"
        path.write_bytes("﻿col\nvalue\n".encode())
        text, encoding = read_text(path)
        assert not text.startswith("﻿")
        assert encoding == "utf-8-sig"

    def test_latin1_never_raises(self, tmp_path):
        path = tmp_path / "legacy.csv"
        path.write_bytes(b"name\nJos\xe9\n")
        text, encoding = read_text(path)
        assert encoding == "latin-1" and "Jos" in text

    def test_plain_utf8_is_preferred(self, tmp_path):
        path = tmp_path / "plain.txt"
        path.write_text("Ordinance ñ", encoding="utf-8")
        assert read_text(path)[1] == "utf-8"


class TestMarkdown:
    def test_atx_headings_become_heading_blocks_with_depth(self, tmp_path):
        path = tmp_path / "doc.md"
        path.write_text("# Title\n\nBody text.\n\n## Section\n\nMore.\n")
        doc = MarkdownParser().parse(path)
        headings = [(b.text, b.depth) for b in doc.blocks if b.kind == "heading"]
        assert headings == [("Title", 1), ("Section", 2)]

    def test_the_first_heading_becomes_the_title(self, tmp_path):
        path = tmp_path / "doc.md"
        path.write_text("# Meat Inspection Code\n\nBody.\n")
        assert MarkdownParser().parse(path).title == "Meat Inspection Code"

    def test_pipe_tables_are_preserved_as_one_block(self, tmp_path):
        path = tmp_path / "t.md"
        path.write_text("| a | b |\n| --- | --- |\n| 1 | 2 |\n| 3 | 4 |\n")
        tables = [b for b in MarkdownParser().parse(path).blocks if b.kind == "table"]
        assert len(tables) == 1
        assert "| 1 | 2 |" in tables[0].text and "| 3 | 4 |" in tables[0].text

    def test_short_paragraphs_are_packed_into_one_block(self, tmp_path):
        """A blank line is a paragraph break, not a topic change.

        This test previously asserted the opposite — two short paragraphs, two
        blocks — and that assumption wrecked a real corpus. Documents exported
        as markdown with no headings are one blank-line-separated line each, so
        every line became its own block, its own section and its own chunk:
        median 56 tokens against a 450 target, 75.7% under 100 tokens.
        """
        path = tmp_path / "p.md"
        path.write_text("First para.\n\nSecond para.\n")
        paras = [b for b in MarkdownParser().parse(path).blocks if b.kind == "paragraph"]
        assert len(paras) == 1
        assert "First para." in paras[0].text and "Second para." in paras[0].text

    def test_paragraph_boundaries_survive_inside_the_block(self, tmp_path):
        """Packed, not concatenated — the blank line is still there to chunk on."""
        path = tmp_path / "p.md"
        path.write_text("First para.\n\nSecond para.\n")
        block = MarkdownParser().parse(path).blocks[0]
        assert "\n\n" in block.text

    def test_a_long_run_still_splits(self, tmp_path):
        """Packing must not produce one giant block for a whole document."""
        path = tmp_path / "long.md"
        path.write_text("\n\n".join(["A sentence of roughly forty characters." * 4] * 30))
        paras = [b for b in MarkdownParser().parse(path).blocks if b.kind == "paragraph"]
        assert len(paras) > 1

    def test_a_heading_still_breaks_the_run(self, tmp_path):
        """Real structure must survive; only the unstructured case is rescued."""
        path = tmp_path / "h.md"
        path.write_text("Before.\n\n## Section 1\n\nAfter.\n")
        kinds = [b.kind for b in MarkdownParser().parse(path).blocks]
        assert kinds == ["paragraph", "heading", "paragraph"]

    def test_a_table_is_never_merged_into_surrounding_prose(self, tmp_path):
        path = tmp_path / "t.md"
        path.write_text("Before.\n\n| a | b |\n| 1 | 2 |\n\nAfter.\n")
        blocks = MarkdownParser().parse(path).blocks
        table = [b for b in blocks if b.kind == "table"]
        assert len(table) == 1
        assert "Before." not in table[0].text and "After." not in table[0].text

    def test_an_empty_file_yields_no_blocks(self, tmp_path):
        path = tmp_path / "empty.md"
        path.write_text("")
        assert MarkdownParser().parse(path).blocks == []


class TestTxt:
    @pytest.mark.parametrize(
        "line",
        [
            "REPUBLIC OF THE PHILIPPINES",
            "SECTION 12. FEES",
            "[SECTION 1: OVERVIEW]",
            "1. General Provisions",
        ],
    )
    def test_heading_shapes_are_recognised(self, line):
        assert looks_like_heading(line)

    @pytest.mark.parametrize(
        "line",
        ["", "   ", "This is ordinary body text that runs on.", "A" * 120],
    )
    def test_non_headings_are_not(self, line):
        assert not looks_like_heading(line)

    def test_the_operator_fixture_yields_headings_and_prose(self):
        doc = TxtParser().parse(CORPUS / "philippines_lgu_fixture_gate1.txt")
        kinds = {b.kind for b in doc.blocks}
        assert "heading" in kinds and "paragraph" in kinds

    def test_bracketed_sections_lose_their_brackets(self):
        doc = TxtParser().parse(CORPUS / "philippines_lgu_fixture_gate1.txt")
        headings = [b.text for b in doc.blocks if b.kind == "heading"]
        assert any(h.startswith("SECTION 2") for h in headings)
        assert not any(h.startswith("[") for h in headings)

    def test_decorative_banner_rules_are_discarded(self):
        doc = TxtParser().parse(CORPUS / "philippines_lgu_fixture_gate1.txt")
        assert not any(set(b.text.strip()) == {"="} for b in doc.blocks)

    def test_key_value_runs_survive_as_prose(self):
        doc = TxtParser().parse(CORPUS / "philippines_lgu_fixture_gate1.txt")
        assert "Base Processing Fee" in doc.raw_text


class TestCsv:
    def test_rows_are_rendered_as_a_markdown_table(self):
        doc = CsvParser().parse(CORPUS / "ordinance_register.csv")
        table = next(b for b in doc.blocks if b.kind == "table")
        assert table.text.startswith("| ordinance_no |")
        assert "6815-2023" in table.text

    def test_the_header_repeats_in_every_block(self, tmp_path):
        """So a chunk always carries the column names its values belong to."""
        path = tmp_path / "big.csv"
        rows = "\n".join(f"{i},value{i}" for i in range(45))
        path.write_text(f"id,name\n{rows}\n")
        tables = [b for b in CsvParser().parse(path).blocks if b.kind == "table"]
        assert len(tables) >= 2
        assert all(t.text.startswith("| id | name |") for t in tables)

    def test_columns_are_recorded_in_source_meta(self):
        doc = CsvParser().parse(CORPUS / "ordinance_register.csv")
        assert "ordinance_no" in doc.source_meta["columns"]

    def test_a_bom_encoded_file_parses(self):
        doc = CsvParser().parse(CATALOG / "services_catalog_fil.csv")
        assert doc.source_meta["encoding"] == "utf-8-sig"
        assert "Halaga" in doc.source_meta["columns"]

    def test_semicolon_delimiters_are_sniffed(self, tmp_path):
        path = tmp_path / "semi.csv"
        path.write_text("a;b;c\n1;2;3\n4;5;6\n")
        assert CsvParser().parse(path).source_meta["delimiter"] == ";"

    def test_pipes_in_values_are_escaped(self, tmp_path):
        path = tmp_path / "pipe.csv"
        path.write_text('a,b\n"x|y",2\n')
        table = next(b for b in CsvParser().parse(path).blocks if b.kind == "table")
        assert r"x\|y" in table.text

    def test_an_empty_file_yields_no_table(self, tmp_path):
        path = tmp_path / "empty.csv"
        path.write_text("")
        assert CsvParser().parse(path).source_meta["rows"] == 0


class TestXlsx:
    def test_each_sheet_becomes_a_heading(self):
        doc = XlsxParser().parse(CORPUS / "ordinance_register.xlsx")
        headings = [b.text for b in doc.blocks if b.kind == "heading"]
        assert headings == ["Ordinance Register", "Fee Schedule"]

    def test_sheets_are_recorded_in_source_meta(self):
        doc = XlsxParser().parse(CORPUS / "ordinance_register.xlsx")
        assert doc.source_meta["sheets"] == ["Ordinance Register", "Fee Schedule"]

    def test_empty_rows_are_skipped_not_emitted(self):
        """The fixture carries a deliberate gap row between data rows.

        An *entirely* empty row must vanish. Individually empty cells must not:
        the resolution row legitimately has no effective or expiry date, and
        blanking those would misrepresent the record.
        """
        doc = XlsxParser().parse(CORPUS / "ordinance_register.xlsx")
        for block in doc.blocks:
            if block.kind != "table":
                continue
            for line in block.text.splitlines()[2:]:  # skip header and rule
                cells = [cell.strip() for cell in line.strip("|").split("|")]
                assert any(cells), f"an entirely empty row survived: {line!r}"

    def test_individually_empty_cells_are_preserved(self):
        doc = XlsxParser().parse(CORPUS / "ordinance_register.xlsx")
        register = next(b for b in doc.blocks if b.kind == "table")
        assert "9003-2025" in register.text  # the row with no dates

    def test_numeric_cells_survive_as_text(self):
        doc = XlsxParser().parse(CORPUS / "ordinance_register.xlsx")
        assert "45" in doc.raw_text

    def test_the_second_catalog_workbook_parses(self):
        doc = XlsxParser().parse(CATALOG / "permits_catalog.xlsx")
        assert doc.source_meta["sheets"] == ["Permits"]
        assert doc.source_meta["rows"] >= 5


class TestVlmJson:
    @pytest.fixture
    def parser(self):
        return VlmJsonParser(OverrideStore.from_file(REPO_ROOT / "data" / "corpus_overrides.yaml"))

    def test_returns_a_parsed_document(self, parser):
        corpus = Path("/Users/noelajoc/Downloads/Cleaned Data VLM pipeline 2")
        if not corpus.is_dir():
            pytest.skip("source corpus is not present")
        doc = parser.parse(corpus / "Ord._6815-2023-_Adopting_the_Meat_Inspection_Code.json")
        assert isinstance(doc, ParsedDocument)
        assert doc.source_meta["reference_no"] == "6815-2023"

    def test_structure_travels_on_every_block(self, parser):
        corpus = Path("/Users/noelajoc/Downloads/Cleaned Data VLM pipeline 2")
        if not corpus.is_dir():
            pytest.skip("source corpus is not present")
        doc = parser.parse(corpus / "Ord._6815-2023-_Adopting_the_Meat_Inspection_Code.json")
        assert all("chapter" in b.structure for b in doc.blocks)

    def test_the_override_is_applied_at_parse_time(self, parser):
        corpus = Path("/Users/noelajoc/Downloads/Cleaned Data VLM pipeline 2")
        if not corpus.is_dir():
            pytest.skip("source corpus is not present")
        doc = parser.parse(corpus / "Ord._7121-2024-_Franchise_Code_of_Butuan_City_3.json")
        assert doc.source_meta["reference_no"] == "7121-2024"
        assert doc.source_meta["patched"] is True
        assert doc.findings == []

    def test_a_non_array_json_file_is_rejected_clearly(self, tmp_path, parser):
        path = tmp_path / "object.json"
        path.write_text('{"not": "an array"}')
        with pytest.raises(ValueError, match="expected a JSON array"):
            parser.parse(path)


class TestRenderMarkdownTable:
    def test_short_rows_are_padded(self):
        rendered = render_markdown_table(["a", "b", "c"], [["1"]])
        assert rendered.splitlines()[-1] == "| 1 |  |  |"

    def test_long_rows_are_truncated_to_the_header(self):
        rendered = render_markdown_table(["a"], [["1", "2", "3"]])
        assert rendered.splitlines()[-1] == "| 1 |"
