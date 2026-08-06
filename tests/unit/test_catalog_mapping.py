"""Column mapping inference (§9.2). Pure — and tested against the real fixtures.

§9.2 names the cases directly: "Fee"/"Amount"/"Bayad"/"Halaga" → fee; a column
of 2024-01-01-shaped strings → date; ₱-prefixed values → money; ambiguous
columns return None and defer to the LLM rather than guessing.
"""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

from app.core.catalog_mapping import (
    build_search_text,
    infer_role,
    infer_type,
    propose_field,
    propose_mapping,
    to_field_key,
)

CATALOG = Path(__file__).resolve().parents[1] / "fixtures" / "catalog"


def read_fixture(name: str, encoding: str = "utf-8"):
    with (CATALOG / name).open(encoding=encoding, newline="") as fh:
        rows = list(csv.reader(fh))
    return rows[0], rows[1:]


class TestFieldKey:
    @pytest.mark.parametrize(
        ("header", "expected"),
        [
            ("Service Name", "service_name"),
            ("service_name", "service_name"),
            ("Responsible Office", "responsible_office"),
            ("Pangalan ng Serbisyo", "pangalan_ng_serbisyo"),
            ("fee_usd", "fee_usd"),
            ("Valid Until", "valid_until"),
            ("  spaced  out  ", "spaced_out"),
        ],
    )
    def test_keys_are_snake_case(self, header, expected):
        assert to_field_key(header) == expected

    def test_a_key_never_starts_with_a_digit(self):
        assert to_field_key("2024 Fee").startswith("f_")

    def test_an_unusable_header_still_yields_a_key(self):
        assert to_field_key("***") == "field"


class TestRoleInference:
    @pytest.mark.parametrize(
        "header", ["Fee", "Fees", "Amount", "Bayad", "Halaga", "Charge", "amount_php", "fee_usd"]
    )
    def test_every_fee_vocabulary_maps_to_fee(self, header):
        """The §9.2 case, verbatim."""
        assert infer_role(header)[0] == "fee"

    @pytest.mark.parametrize(
        ("header", "role"),
        [
            ("Service Name", "name"),
            ("Pangalan ng Serbisyo", "name"),
            ("Permit Type", "name"),
            ("Responsible Office", "office"),
            ("Issuing Department", "office"),
            ("Tanggapan", "office"),
            ("Processing Time", "processing_time"),
            ("Turnaround", "processing_time"),
            ("Tagal ng Proseso", "processing_time"),
            ("Requirements", "requirements"),
            ("Documentary Requirements", "requirements"),
            ("Mga Kailangan", "requirements"),
            ("Who May Avail", "eligibility"),
            ("Eligibility", "eligibility"),
            ("Valid From", "valid_from"),
            ("Start Date", "valid_from"),
            ("Petsa ng Simula", "valid_from"),
            ("Valid Until", "valid_until"),
            ("End Date", "valid_until"),
            ("Petsa ng Katapusan", "valid_until"),
            ("Contact", "contact"),
            ("Description", "description"),
            ("Deskripsyon", "description"),
            ("legal_basis", "reference"),
            ("service_code", "code"),
            ("Category", "category"),
        ],
    )
    def test_the_real_fixture_vocabularies(self, header, role):
        assert infer_role(header)[0] == role

    def test_the_longest_matching_pattern_wins(self):
        """ "processing time" must beat "time"; "valid until" must beat "valid"."""
        assert infer_role("Processing Time")[0] == "processing_time"
        assert infer_role("Valid Until")[0] == "valid_until"

    @pytest.mark.parametrize(
        "header", ["Zone Colour", "Sector Alpha", "Notes for Internal Use Only", "xyz"]
    )
    def test_an_unrecognised_column_defers_to_the_llm(self, header):
        """§9.2: ambiguous columns return None rather than guessing."""
        role, why = infer_role(header)
        assert role is None
        assert "defer" in why

    def test_the_rationale_names_the_matched_pattern(self):
        _, why = infer_role("Responsible Office")
        assert "office" in why


class TestTypeInference:
    def test_iso_dates(self):
        assert infer_type("Valid From", ["2024-01-01", "2025-06-30"])[0] == "date"

    @pytest.mark.parametrize(
        "value", ["2024-01-01", "03/14/2023", "March 14, 2023", "14 March 2023"]
    )
    def test_every_date_shape_the_corpus_uses(self, value):
        assert infer_type("Date", [value] * 3)[0] == "date"

    def test_peso_prefixed_values_are_money(self):
        assert infer_type("Halaga", ["₱150.00", "₱2,500.00"])[0] == "money"

    def test_php_prefixed_values_are_money(self):
        assert infer_type("Fee", ["PHP 1,200.00", "PHP 900.00"])[0] == "money"

    def test_a_currency_named_column_of_bare_numbers_is_money(self):
        """ "amount_php" holding "45.00" is not a plain number."""
        assert infer_type("amount_php", ["45.00", "60.00", "1500.00"])[0] == "money"

    def test_bare_numbers_in_a_neutral_column_stay_numbers(self):
        assert infer_type("turnaround_hours", ["24", "4", "12"])[0] == "number"

    @pytest.mark.parametrize("value", ["True", "False", "yes", "no", "oo", "hindi"])
    def test_boolean_vocabularies(self, value):
        assert infer_type("Active", [value] * 3)[0] == "boolean"

    def test_semicolon_separated_values_are_a_list(self):
        samples = ["DTI registration; Barangay clearance; Lease contract"] * 3
        assert infer_type("Requirements", samples)[0] == "list"

    def test_prose_is_text(self):
        assert infer_type("Description", ["Issuance of a mayor's permit."] * 3)[0] == "text"

    def test_disagreeing_values_fall_back_to_text(self):
        """Below the confidence threshold, guessing a type is worse than not."""
        data_type, why = infer_type("Mixed", ["2024-01-01", "banana", "45", "true"])
        assert data_type == "text"
        assert "disagree" in why

    def test_an_empty_column_is_text(self):
        assert infer_type("Empty", ["", "", ""])[0] == "text"


class TestProposeField:
    def test_a_money_column_with_an_unknown_name_is_still_a_fee(self):
        proposal = propose_field("Mystery Column", ["₱150.00", "₱200.00"], 0)
        assert proposal.semantic_role == "fee"
        assert proposal.data_type == "money"

    def test_dates_and_booleans_are_not_searchable(self):
        """They add noise to the text index and are never what a citizen types."""
        assert not propose_field("Valid Until", ["2024-01-01"], 0).searchable
        assert not propose_field("Active", ["True"], 0).searchable

    def test_prose_fields_are_searchable(self):
        assert propose_field("Description", ["Issuance of a permit."], 0).searchable

    def test_the_proposal_carries_a_rationale_and_samples(self):
        proposal = propose_field("Fee", ["₱150.00", "₱200.00"], 0)
        assert proposal.rationale
        assert proposal.samples == ["₱150.00", "₱200.00"]

    def test_an_unresolved_column_is_flagged_for_the_llm(self):
        assert propose_field("Zone Colour", ["red", "blue"], 0).needs_llm


class TestProposeMappingOnRealFixtures:
    """§9.2's hardest case: the same domain under three vocabularies."""

    def _roles(self, proposals):
        return {p.semantic_role: p.source_column for p in proposals if p.semantic_role}

    def test_the_english_catalogue(self):
        headers, rows = read_fixture("services_catalog_en.csv")
        roles = self._roles(propose_mapping(headers, rows))
        assert roles["name"] == "Service Name"
        assert roles["fee"] == "Fee"
        assert roles["office"] == "Responsible Office"
        assert roles["processing_time"] == "Processing Time"
        assert roles["valid_until"] == "Valid Until"

    def test_the_filipino_catalogue(self):
        headers, rows = read_fixture("services_catalog_fil.csv", encoding="utf-8-sig")
        roles = self._roles(propose_mapping(headers, rows))
        assert roles["name"] == "Pangalan ng Serbisyo"
        assert roles["fee"] == "Halaga"
        assert roles["office"] == "Tanggapan"
        assert roles["requirements"] == "Mga Kailangan"

    def test_the_normalised_services_file(self):
        headers, rows = read_fixture("lgu_services.csv")
        roles = self._roles(propose_mapping(headers, rows))
        assert roles["name"] == "service_name"
        assert roles["office"] == "office"
        assert roles["valid_from"] == "valid_from"

    def test_the_operator_supplied_file_with_a_different_schema(self):
        """`fee_usd`, `turnaround_hours`, `is_active` — a fourth vocabulary."""
        headers, rows = read_fixture("service_catalog_fee_data.csv")
        proposals = propose_mapping(headers, rows)
        by_column = {p.source_column: p for p in proposals}
        assert by_column["fee_usd"].semantic_role == "fee"
        assert by_column["fee_usd"].data_type == "money"
        assert by_column["turnaround_hours"].semantic_role == "processing_time"
        assert by_column["is_active"].data_type == "boolean"

    def test_three_files_agree_on_the_fee_column_despite_three_names(self):
        """The whole point of §9.2's mapping rules."""
        found = {}
        for name, encoding in (
            ("services_catalog_en.csv", "utf-8"),
            ("services_catalog_fil.csv", "utf-8-sig"),
            ("service_catalog_fee_data.csv", "utf-8"),
        ):
            headers, rows = read_fixture(name, encoding)
            roles = self._roles(propose_mapping(headers, rows))
            found[name] = roles.get("fee")
        assert found["services_catalog_en.csv"] == "Fee"
        assert found["services_catalog_fil.csv"] == "Halaga"
        assert found["service_catalog_fee_data.csv"] == "fee_usd"


class TestMappingHygiene:
    def test_field_keys_are_unique_even_with_duplicate_headers(self):
        proposals = propose_mapping(["Fee", "Fee", "Fee"], [["1", "2", "3"]])
        assert len({p.field_key for p in proposals}) == 3

    def test_only_one_column_keeps_a_single_valued_role(self):
        """ "Halaga" and "Bayad na Dagdag" both look like fees; only one is *the* fee."""
        headers, rows = read_fixture("services_catalog_fil.csv", encoding="utf-8-sig")
        proposals = propose_mapping(headers, rows)
        fees = [p for p in proposals if p.semantic_role == "fee"]
        assert len(fees) == 1
        assert fees[0].source_column == "Halaga"

    def test_the_demoted_column_keeps_its_type_and_is_flagged(self):
        headers, rows = read_fixture("services_catalog_fil.csv", encoding="utf-8-sig")
        proposals = propose_mapping(headers, rows)
        demoted = next(p for p in proposals if p.source_column == "Bayad na Dagdag")
        assert demoted.semantic_role is None
        assert demoted.data_type == "money"
        assert demoted.needs_llm

    def test_display_order_follows_the_file(self):
        headers, rows = read_fixture("services_catalog_en.csv")
        proposals = propose_mapping(headers, rows)
        assert [p.display_order for p in proposals] == list(range(len(headers)))

    def test_an_empty_file_yields_no_proposals(self):
        assert propose_mapping([], []) == []


class TestSearchText:
    def test_it_joins_the_searchable_fields_in_display_order(self):
        headers, rows = read_fixture("services_catalog_en.csv")
        proposals = propose_mapping(headers, rows)
        row = dict(zip([p.field_key for p in proposals], rows[0], strict=True))
        text = build_search_text(row, proposals)
        assert "New Business Permit" in text
        assert "Business Permits and Licensing Office" in text

    def test_dates_are_excluded(self):
        headers, rows = read_fixture("services_catalog_en.csv")
        proposals = propose_mapping(headers, rows)
        row = dict(zip([p.field_key for p in proposals], rows[0], strict=True))
        assert "2025-01-01" not in build_search_text(row, proposals)

    def test_empty_values_contribute_nothing(self):
        proposals = propose_mapping(["Service Name", "Description"], [["Permit", ""]])
        text = build_search_text({"service_name": "Permit", "description": ""}, proposals)
        assert text == "Permit"


class TestRoleTypeCompatibility:
    """The values overrule the name.

    `requires_fee` is a boolean flag whose *name* contains "fee". Unchecked it
    claims the fee role and a service card shows "Fee: yes" — precisely the
    confidently-wrong service answer §9.2 warns a bad mapping produces.
    """

    def test_a_boolean_named_fee_does_not_take_the_fee_role(self):
        proposal = propose_field("requires_fee", ["yes", "no", "yes"], 0)
        assert proposal.data_type == "boolean"
        assert proposal.semantic_role != "fee"
        assert proposal.needs_llm

    def test_the_rationale_explains_the_conflict(self):
        proposal = propose_field("requires_fee", ["yes", "no"], 0)
        assert "values are boolean" in proposal.rationale

    def test_a_money_column_named_fee_keeps_the_role(self):
        assert propose_field("Fee", ["PHP 1,200.00"], 0).semantic_role == "fee"

    def test_a_text_fee_column_keeps_the_role(self):
        """ "Free" is a legitimate fee value."""
        assert propose_field("Fee", ["Free", "PHP 350.00", "Free"], 0).semantic_role == "fee"

    def test_a_numeric_valid_until_is_rejected(self):
        proposal = propose_field("Valid Until", ["123", "456", "789"], 0)
        assert proposal.semantic_role is None

    def test_a_date_valid_until_is_accepted(self):
        assert propose_field("Valid Until", ["2024-01-01"], 0).semantic_role == "valid_until"

    def test_the_real_services_file_no_longer_mismaps_requires_fee(self):
        headers, rows = read_fixture("lgu_services.csv")
        proposals = propose_mapping(headers, rows)
        by_column = {p.source_column: p for p in proposals}
        assert by_column["requires_fee"].semantic_role != "fee"

    def test_the_fee_file_still_maps_its_amount_column(self):
        headers, rows = read_fixture("lgu_service_fees.csv")
        proposals = propose_mapping(headers, rows)
        roles = {p.semantic_role: p.source_column for p in proposals if p.semantic_role}
        assert roles.get("fee") == "amount_php"


class TestContestedRolesGoToTheBestType:
    """Position is the wrong tiebreaker for a contested role."""

    def test_the_money_column_beats_the_text_column_for_fee(self):
        headers, rows = read_fixture("lgu_service_fees.csv")
        proposals = propose_mapping(headers, rows)
        roles = {p.semantic_role: p.source_column for p in proposals if p.semantic_role}
        assert roles["fee"] == "amount_php", "fee_name took the role from amount_php"

    def test_the_loser_is_told_who_won_and_why(self):
        headers, rows = read_fixture("lgu_service_fees.csv")
        proposals = propose_mapping(headers, rows)
        loser = next(p for p in proposals if p.source_column == "fee_name")
        assert "amount_php" in loser.rationale
        assert loser.semantic_role is None

    def test_the_loser_keeps_its_data_type(self):
        headers, rows = read_fixture("lgu_service_fees.csv")
        proposals = propose_mapping(headers, rows)
        loser = next(p for p in proposals if p.source_column == "fee_name")
        assert loser.data_type == "text"

    def test_a_date_column_beats_a_text_one_for_validity(self):
        proposals = propose_mapping(["Valid From", "Start Date"], [["sometime", "2024-01-01"]] * 3)
        roles = {p.semantic_role: p.source_column for p in proposals if p.semantic_role}
        assert roles["valid_from"] == "Start Date"

    def test_position_still_decides_when_types_are_equal(self):
        proposals = propose_mapping(["Office", "Department"], [["A", "B"]] * 3)
        roles = {p.semantic_role: p.source_column for p in proposals if p.semantic_role}
        assert roles["office"] == "Office"
