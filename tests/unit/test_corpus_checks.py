"""Corpus validation and the declarative override mechanism (Task 3.3)."""

from __future__ import annotations

import pytest

from app.core.corpus_checks import (
    apply_overrides,
    check_records,
    looks_like_title,
    ordinance_no_from_body,
    ordinance_no_from_filename,
    title_from_body,
)

GOOD_BODY = (
    "Republic of the Philippines TANGGAPAN NG SANGGUNIANG PANLUNGSOD Lungsod ng Butuan "
    "CITY ORDINANCE NO. 6815-2023 AN ORDINANCE ADOPTING THE MEAT INSPECTION CODE OF "
    "BUTUAN CITY, AND FOR OTHER PURPOSES EXPLANATORY NOTE WHEREAS, Section 16..."
)


def record(**kwargs):
    base = {
        "ordinance_no": "6815-2023",
        "title": "AN ORDINANCE ADOPTING THE MEAT INSPECTION CODE OF BUTUAN CITY",
        "legal_title": None,
        "chapter": None,
        "article": None,
        "section": "1",
        "part": None,
        "total_parts": None,
        "text": [GOOD_BODY],
    }
    return {**base, **kwargs}


def codes(report):
    return {f.code for f in report.findings}


class TestFilenameParsing:
    @pytest.mark.parametrize(
        ("filename", "expected"),
        [
            # The underscore before the digits is why \b is the wrong guard.
            ("Ord._7121-2024-_Franchise_Code_of_Butuan_City_3.json", "7121-2024"),
            ("3707-2011.json", "3707-2011"),
            ("Ord._6796-2022-_Code_of_General_Ordinances_7.json", "6796-2022"),
            ("no_number_here.json", None),
        ],
    )
    def test_ordinance_no_from_filename(self, filename, expected):
        assert ordinance_no_from_filename(filename) == expected

    def test_trailing_hyphen_does_not_defeat_the_match(self):
        assert ordinance_no_from_filename("x_7121-2024-_more.json") == "7121-2024"


class TestBodyParsing:
    def test_reads_the_masthead_number(self):
        assert ordinance_no_from_body(GOOD_BODY) == "6815-2023"

    def test_tolerates_the_vlm_garbling_ordinance_no(self):
        """The real defect: 'ORDINANCE NO.' came out as 'ORDINA'."""
        body = (
            "The session was called to order. ORDINA 7121-2024 AN ORDINANCE "
            "ESTABLISHING THE FRANCHISE CODE OF BUTUAN CITY, AND FOR OTHER PURPOSES"
        )
        assert ordinance_no_from_body(body) == "7121-2024"

    def test_recovers_the_title_from_the_masthead(self):
        body = (
            "ORDINA 7121-2024 AN ORDINANCE ESTABLISHING THE FRANCHISE CODE OF "
            "BUTUAN CITY, AND FOR OTHER PURPOSES EXPLANATORY NOTE WHEREAS, Section 16"
        )
        assert title_from_body(body) == (
            "AN ORDINANCE ESTABLISHING THE FRANCHISE CODE OF BUTUAN CITY, AND FOR OTHER PURPOSES"
        )


class TestTitleSanity:
    @pytest.mark.parametrize(
        "title",
        [
            "AN ORDINANCE ADOPTING THE MEAT INSPECTION CODE OF BUTUAN CITY",
            "A RESOLUTION CONFIRMING THE ANNUAL BUDGET CALENDAR",
        ],
    )
    def test_real_titles_pass(self, title):
        assert looks_like_title(title)

    @pytest.mark.parametrize(
        "title",
        [
            # The actual bad value in the corpus.
            "an ordinance, within forty-five (45) working days from receipt of the "
            "Indorsement signed by the City Mayor",
            "which are inconsistent with any of the provisions",
            "",
            None,
            "short",
        ],
    )
    def test_prose_fragments_are_rejected(self, title):
        assert not looks_like_title(title)


class TestCheckRecords:
    def test_a_clean_file_produces_no_findings(self):
        report = check_records("Ord._6815-2023-_Meat.json", [record()])
        assert report.findings == [] and report.ok

    def test_the_real_defect_is_caught_with_both_witnesses(self):
        """Filename and body agree on 7121-2024; the field says 6331-2021."""
        body = (
            "ORDINA 7121-2024 AN ORDINANCE ESTABLISHING THE FRANCHISE CODE OF "
            "BUTUAN CITY, AND FOR OTHER PURPOSES EXPLANATORY NOTE WHEREAS"
        )
        records = [
            record(
                ordinance_no="6331-2021",
                title="an ordinance, within forty-five (45) working days from receipt",
                text=[body],
            )
        ]
        report = check_records("Ord._7121-2024-_Franchise_Code_3.json", records)
        assert codes(report) == {"ordinance_no_mismatch", "title_not_a_title"}
        assert not report.ok

        mismatch = next(f for f in report.findings if f.code == "ordinance_no_mismatch")
        assert mismatch.observed == "6331-2021"
        assert mismatch.expected == "7121-2024", "corroborated fix should be proposed"

        bad_title = next(f for f in report.findings if f.code == "title_not_a_title")
        assert bad_title.expected == (
            "AN ORDINANCE ESTABLISHING THE FRANCHISE CODE OF BUTUAN CITY, AND FOR OTHER PURPOSES"
        )

    def test_records_disagreeing_internally_are_an_error(self):
        report = check_records("Ord._6815-2023.json", [record(), record(ordinance_no="9999-2099")])
        assert "inconsistent_ordinance_no" in codes(report)

    def test_empty_file_is_an_error(self):
        assert "empty_file" in codes(check_records("x.json", []))

    def test_incomplete_part_run_is_a_warning_not_an_error(self):
        records = [record(section="6", part=1, total_parts=3)]
        report = check_records("Ord._6815-2023.json", records)
        assert "incomplete_part_run" in codes(report)
        assert report.ok, "a missing part should not block ingest on its own"

    def test_complete_part_run_is_silent(self):
        records = [record(section="6", part=n, total_parts=3) for n in (1, 2, 3)]
        assert "incomplete_part_run" not in codes(check_records("Ord._6815-2023.json", records))


class TestOverrides:
    def test_patch_is_applied_to_every_record(self):
        records = [record(ordinance_no="6331-2021"), record(ordinance_no="6331-2021")]
        patched = apply_overrides(records, {"set": {"ordinance_no": "7121-2024"}})
        assert [r["ordinance_no"] for r in patched] == ["7121-2024", "7121-2024"]

    def test_other_fields_survive_the_patch(self):
        patched = apply_overrides([record(section="9")], {"set": {"ordinance_no": "7121-2024"}})
        assert patched[0]["section"] == "9" and patched[0]["text"] == [GOOD_BODY]

    def test_source_records_are_not_mutated(self):
        """Overrides must not write back into the corpus data in memory either."""
        records = [record(ordinance_no="6331-2021")]
        apply_overrides(records, {"set": {"ordinance_no": "7121-2024"}})
        assert records[0]["ordinance_no"] == "6331-2021"

    @pytest.mark.parametrize("override", [None, {}, {"set": {}}])
    def test_absent_override_is_a_no_op(self, override):
        records = [record()]
        assert apply_overrides(records, override) == records
