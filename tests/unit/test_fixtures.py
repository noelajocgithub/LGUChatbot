"""The generated fixtures must be valid, complete, and cover the cases they exist for.

A fixture that is silently broken poisons every suite above it (§6.3), so the
fixtures get their own tests just as the fakes do.
"""

from __future__ import annotations

import csv
from datetime import date
from pathlib import Path

import pytest
from openpyxl import load_workbook

from app.core.corpus_checks import detect_directive_content
from app.core.temporal import derive_status, parse_date

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
CORPUS = FIXTURES / "corpus"
CATALOG = FIXTURES / "catalog"

REQUIRED_FIELDS = ("ordinance_no", "title", "approval_date", "lgu_name", "status")


def read_csv(path: Path, encoding: str = "utf-8"):
    with path.open(encoding=encoding, newline="") as fh:
        return list(csv.DictReader(fh))


class TestOrdinanceRegisterCsv:
    @pytest.fixture
    def rows(self):
        return read_csv(CORPUS / "ordinance_register.csv")

    def test_file_exists_and_is_non_empty(self, rows):
        assert len(rows) >= 5

    def test_contains_every_required_field(self, rows):
        assert REQUIRED_FIELDS[0] in rows[0]
        for field in REQUIRED_FIELDS:
            assert field in rows[0], f"missing required field {field!r}"

    def test_lgu_name_is_consistent(self, rows):
        assert {r["lgu_name"] for r in rows} == {"City of Butuan"}

    def test_every_ordinance_no_is_well_formed(self, rows):
        import re

        for row in rows:
            assert re.fullmatch(r"\d{3,4}-\d{4}", row["ordinance_no"]), row["ordinance_no"]

    def test_every_populated_date_parses(self, rows):
        today = date(2026, 3, 1)
        for row in rows:
            for field in ("approval_date", "effective_date", "expiry_date"):
                if row[field]:
                    assert parse_date(row[field], today=today) is not None, (
                        f"{row['ordinance_no']}.{field} = {row[field]!r} did not parse"
                    )

    def test_covers_every_status_branch(self, rows):
        """The fixture's job is to exercise derive_status, so it must span it."""
        assert {r["status"] for r in rows} >= {"active", "superseded", "expired", "unknown"}

    def test_declared_status_matches_derived_status(self, rows):
        """Guards against the fixture drifting away from the logic it tests.

        Checked under the ``derive`` policy: the fixture's ``status`` column
        encodes date-driven expectations, and it is the only place those stay
        exercised now that ``immediate`` is the operator default.
        """
        as_of = date(2026, 3, 1)
        for row in rows:
            if row["status"] in ("superseded", "unknown"):
                continue  # set by the supersession pass, not by dates alone
            derived = derive_status(
                as_of=as_of,
                doc_type=row["doc_type"],
                effective_date=parse_date(row["effective_date"], today=as_of),
                expiry_date=parse_date(row["expiry_date"], today=as_of),
                policy="derive",
            )
            assert derived == row["status"], (
                f"{row['ordinance_no']}: declared {row['status']!r}, derived {derived!r}"
            )

    def test_under_the_immediate_policy_the_draft_row_becomes_active(self, rows):
        """The operator default in one assertion (DECISIONS 2026-08-04-13)."""
        as_of = date(2026, 3, 1)
        future = next(r for r in rows if r["status"] == "draft")
        assert (
            derive_status(
                as_of=as_of,
                doc_type=future["doc_type"],
                effective_date=parse_date(future["effective_date"], today=as_of),
            )
            == "active"
        )

    def test_supersedes_column_carries_multiple_references(self):
        """Mirrors the list-valued schema change in Task 3.1."""
        rows = read_csv(CORPUS / "ordinance_register.csv")
        multi = [r for r in rows if ";" in r["supersedes"]]
        assert multi, "no row exercises the multi-reference case"
        assert multi[0]["supersedes"].split(";") == ["817-1990", "6332-2021"]


class TestOrdinanceRegisterXlsx:
    @pytest.fixture
    def wb(self):
        return load_workbook(CORPUS / "ordinance_register.xlsx")

    def test_has_two_sheets(self, wb):
        assert wb.sheetnames == ["Ordinance Register", "Fee Schedule"]

    def test_register_sheet_headers_match_the_csv(self, wb):
        header = [c.value for c in wb["Ordinance Register"][1]]
        for field in REQUIRED_FIELDS:
            assert field in header

    def test_fee_sheet_is_numeric_where_it_should_be(self, wb):
        ws = wb["Fee Schedule"]
        amounts = [row[3] for row in ws.iter_rows(min_row=2, values_only=True) if row[0]]
        assert amounts and all(isinstance(a, (int, float)) for a in amounts)

    def test_a_gap_row_sits_between_data_rows(self, wb):
        """§7.1 requires XLSX parsing to skip empty rows rather than emit them."""
        rows = list(wb["Ordinance Register"].iter_rows(values_only=True))
        blank = [i for i, r in enumerate(rows) if all(c is None for c in r)]
        assert blank, "no empty row to exercise the skip rule"
        assert blank[0] < len(rows) - 1, "the gap must be followed by real data"
        assert any(c is not None for c in rows[-1])


class TestServiceCatalogs:
    def test_english_catalog_loads(self):
        rows = read_csv(CATALOG / "services_catalog_en.csv")
        assert len(rows) >= 5
        assert "Fee" in rows[0] and "Valid Until" in rows[0]

    def test_filipino_catalog_has_a_bom_and_decodes(self):
        """§7.1 requires the CSV parser to sniff utf-8-sig."""
        raw = (CATALOG / "services_catalog_fil.csv").read_bytes()
        assert raw.startswith(b"\xef\xbb\xbf")
        rows = read_csv(CATALOG / "services_catalog_fil.csv", encoding="utf-8-sig")
        assert "Halaga" in rows[0]

    def test_the_two_catalogs_share_no_column_names(self):
        """GATE 3 item 1: two CSVs with entirely different columns."""
        en = set(read_csv(CATALOG / "services_catalog_en.csv")[0])
        fil = set(read_csv(CATALOG / "services_catalog_fil.csv", encoding="utf-8-sig")[0])
        assert not (en & fil), f"overlapping columns would not exercise mapping: {en & fil}"

    def test_fee_columns_span_three_vocabularies(self):
        """'Fee', 'Halaga' and 'Amount' must all map to the same semantic role."""
        en = set(read_csv(CATALOG / "services_catalog_en.csv")[0])
        fil = set(read_csv(CATALOG / "services_catalog_fil.csv", encoding="utf-8-sig")[0])
        xlsx = {c.value for c in load_workbook(CATALOG / "permits_catalog.xlsx")["Permits"][1]}
        assert "Fee" in en and "Halaga" in fil and "Amount" in xlsx

    def test_peso_prefixed_values_exist_for_money_type_sniffing(self):
        rows = read_csv(CATALOG / "services_catalog_fil.csv", encoding="utf-8-sig")
        assert any(r["Halaga"].startswith("₱") for r in rows)

    def test_a_lapsed_row_exists_for_the_valid_until_rule(self):
        """§9.2 step 5 sets active=false; §9.3 asserts it never returns as current."""
        rows = read_csv(CATALOG / "services_catalog_en.csv")
        as_of = date(2026, 3, 1)
        lapsed = [
            r
            for r in rows
            if r["Valid Until"] and parse_date(r["Valid Until"], today=as_of) < as_of
        ]
        assert lapsed, "no row is past its validity window"

    def test_a_currently_valid_row_exists(self):
        rows = read_csv(CATALOG / "services_catalog_en.csv")
        assert any(not r["Valid Until"] for r in rows)

    def test_permits_xlsx_marks_the_inactive_row(self):
        ws = load_workbook(CATALOG / "permits_catalog.xlsx")["Permits"]
        header = [c.value for c in ws[1]]
        rows = [
            dict(zip(header, r, strict=True)) for r in ws.iter_rows(min_row=2, values_only=True)
        ]
        assert any(r["Active"] is False for r in rows)
        assert any(r["Active"] is True for r in rows)


class TestLguServicesAndFees:
    """The normalised services + fee-schedule pair (operator request)."""

    @pytest.fixture
    def services(self):
        return read_csv(CATALOG / "lgu_services.csv")

    @pytest.fixture
    def fees(self):
        return read_csv(CATALOG / "lgu_service_fees.csv")

    def test_both_files_are_non_empty(self, services, fees):
        assert len(services) >= 10 and len(fees) >= 15

    def test_service_codes_are_unique(self, services):
        codes = [r["service_code"] for r in services]
        assert len(codes) == len(set(codes))

    def test_fee_codes_are_unique(self, fees):
        codes = [r["fee_code"] for r in fees]
        assert len(codes) == len(set(codes))

    def test_every_fee_row_references_a_real_service(self, services, fees):
        known = {r["service_code"] for r in services}
        orphans = {f["service_code"] for f in fees} - known
        assert not orphans, f"fee rows reference unknown services: {orphans}"

    def test_every_paying_service_has_at_least_one_fee_row(self, services, fees):
        paying = {r["service_code"] for r in services if r["requires_fee"] == "yes"}
        billed = {f["service_code"] for f in fees}
        assert not (paying - billed), f"requires_fee=yes but no fee rows: {paying - billed}"

    def test_no_free_service_carries_a_fee_row(self, services, fees):
        free = {r["service_code"] for r in services if r["requires_fee"] == "no"}
        billed = {f["service_code"] for f in fees}
        assert not (free & billed), f"requires_fee=no but has fee rows: {free & billed}"

    def test_requires_fee_is_a_clean_boolean(self, services):
        assert {r["requires_fee"] for r in services} == {"yes", "no"}

    def test_a_service_can_carry_several_fee_components(self, fees):
        """One-to-many is the reason these are two files rather than one."""
        from collections import Counter

        counts = Counter(f["service_code"] for f in fees)
        assert max(counts.values()) >= 3

    def test_fee_types_span_the_realistic_vocabulary(self, fees):
        assert {f["fee_type"] for f in fees} == {"base", "processing", "penalty", "surcharge"}

    def test_every_amount_is_a_positive_number(self, fees):
        for row in fees:
            assert float(row["amount_php"]) > 0, row["fee_code"]

    def test_every_date_parses(self, services, fees):
        today = date(2026, 3, 1)
        for row in services:
            for field in ("valid_from", "valid_until"):
                if row[field]:
                    assert parse_date(row[field], today=today) is not None
        for row in fees:
            assert parse_date(row["effective_date"], today=today) is not None

    def test_legal_basis_points_at_real_corpus_ordinances(self, services, fees):
        """Lets a service answer cite the ordinance that authorises the fee."""
        import re

        corpus_refs = {
            "6796-2022",
            "7095-2024",
            "7038-2023",
            "6815-2023",
            "7121-2024",
            "7340-2026",
            "7341-2026",
            "7192-2024",
            "7223-2025",
        }
        for row in services + fees:
            ref = row["legal_basis"]
            assert re.fullmatch(r"\d{3,4}-\d{4}", ref), ref
            assert ref in corpus_refs, f"{ref} is not in the ingested corpus"

    def test_a_fee_suspension_is_represented(self, services):
        """Ordinance 7340-2026 suspends delayed-birth-registration fees."""
        row = next(r for r in services if r["service_code"] == "SVC-010")
        assert row["requires_fee"] == "no"
        assert row["legal_basis"] == "7340-2026"

    def test_a_lapsed_service_exists(self, services):
        as_of = date(2026, 3, 1)
        lapsed = [
            r
            for r in services
            if r["valid_until"] and parse_date(r["valid_until"], today=as_of) < as_of
        ]
        assert lapsed, "no service is past its validity window"

    def test_the_two_files_join_cleanly_into_a_total_cost(self, services, fees):
        """The join a service answer actually has to perform."""
        by_service: dict[str, float] = {}
        for row in fees:
            by_service[row["service_code"]] = by_service.get(row["service_code"], 0.0) + float(
                row["amount_php"]
            )
        permit = next(r for r in services if r["service_name"] == "New Business Permit")
        assert by_service[permit["service_code"]] == 1200.00 + 180.00 + 300.00


class TestOperatorSuppliedTxtFixture:
    """`philippines_lgu_fixture_gate1.txt` — GATE 1 item 2, TXT parser.

    Operator-supplied, so these tests pin down both what it is good for and the
    two things it must never be used for. See tests/fixtures/README.md.
    """

    @pytest.fixture
    def text(self):
        return (CORPUS / "philippines_lgu_fixture_gate1.txt").read_text(encoding="utf-8")

    def test_exists_and_is_utf8(self, text):
        assert len(text) > 500

    def test_has_the_heading_shapes_the_txt_parser_must_handle(self, text):
        """§7.1: ALL-CAPS lines under 80 chars, plus bracketed section headings."""
        lines = [line.strip() for line in text.splitlines()]
        caps = [
            line
            for line in lines
            if line and line.isupper() and len(line) < 80 and any(c.isalpha() for c in line)
        ]
        bracketed = [line for line in lines if line.startswith("[") and line.endswith("]")]
        assert len(caps) >= 3, "no ALL-CAPS heading candidates"
        assert len(bracketed) >= 4, "no bracketed section headings"

    def test_has_key_value_runs(self, text):
        for key in ("Service Code:", "Office Responsible:", "Processing Time:"):
            assert key in text

    def test_fees_are_in_pesos(self, text):
        """Unlike the operator's CSV, this file gets the currency right."""
        assert "₱" in text
        assert "USD" not in text

    def test_it_is_a_different_lgu_and_must_stay_a_fixture(self, text):
        """Single-LGU by design (§7) — there is no filter to separate these.

        This assertion exists so that if someone ever points the dev ingest at
        this file, the reason it must not be ingested is written down next to a
        failing test rather than discovered through a wrong answer.
        """
        assert "Passi" in text
        assert "Butuan" not in text, (
            "if this fixture is ever rewritten for Butuan, update "
            "tests/fixtures/README.md and this test together"
        )

    def test_directive_content_is_detected_and_inert(self, text):
        """A document that looks like config must not be able to act like config."""
        findings = detect_directive_content(text)
        observed = {f.observed for f in findings}
        assert {"embedding-model", "chunking-strategy", "auth-guard", "target-route"} <= observed
        assert all(f.severity == "info" for f in findings), "must be advisory, never blocking"

    def test_the_cloud_model_it_names_is_not_our_configured_model(self, text):
        """`text-embedding-3-small` is OpenAI; honouring it would break §0."""
        from app.config import EMBED_MODEL

        assert "text-embedding-3-small" in text
        assert EMBED_MODEL == "bge-m3:latest"


class TestOperatorSuppliedCatalogCsv:
    """`service_catalog_fee_data.csv` — §9.2 column-mapping edge cases only."""

    @pytest.fixture
    def rows(self):
        return read_csv(CATALOG / "service_catalog_fee_data.csv")

    def test_loads_with_a_distinct_schema(self, rows):
        assert len(rows) >= 5
        assert set(rows[0]) >= {
            "fee_usd",
            "turnaround_hours",
            "billing_unit",
            "is_active",
            "effective_date",
        }

    def test_its_columns_do_not_collide_with_the_other_catalogs(self, rows):
        """Its value is being a *different* vocabulary to map."""
        others = set(read_csv(CATALOG / "lgu_services.csv")[0])
        assert "fee_usd" not in others and "turnaround_hours" not in others

    def test_exercises_a_currency_suffixed_money_column(self, rows):
        for row in rows:
            assert float(row["fee_usd"]) > 0

    def test_exercises_a_numeric_duration_column(self, rows):
        for row in rows:
            assert int(row["turnaround_hours"]) > 0

    def test_exercises_a_python_style_boolean_column(self, rows):
        """`True`/`False`, not `yes`/`no` — a third boolean spelling to map."""
        assert {r["is_active"] for r in rows} == {"True", "False"}

    def test_contains_an_inactive_row(self, rows):
        assert any(r["is_active"] == "False" for r in rows)

    def test_it_is_not_lgu_service_data(self, rows):
        """Guards against it being promoted to a live catalog dataset.

        Fees are USD and the "services" are this system's own internals. If it
        were imported as a catalog, "how much is a business permit" could be
        answered with "Reranker Model Evaluation, $210".
        """
        assert {r["currency"] for r in rows} == {"USD"}, "still USD; see fixtures/README.md"
        names = " ".join(r["service_name"] for r in rows).lower()
        assert "reranker" in names or "vector embedding" in names
        assert "business permit" not in names


def test_fixture_generation_is_deterministic(tmp_path, monkeypatch):
    """Re-running the generator must not produce a spurious diff."""
    import importlib

    module = importlib.import_module("scripts.make_fixtures")
    before = (CORPUS / "ordinance_register.csv").read_bytes()
    monkeypatch.setattr(module, "CORPUS_DIR", tmp_path / "corpus")
    monkeypatch.setattr(module, "CATALOG_DIR", tmp_path / "catalog")
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    module.main()
    assert (tmp_path / "corpus" / "ordinance_register.csv").read_bytes() == before
