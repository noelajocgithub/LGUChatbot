"""Boilerplate stripping (DECISIONS 2026-08-05-10). Pure — real corpus text."""

from __future__ import annotations

import pytest

from app.core.boilerplate import (
    clean_for_context,
    leading_masthead_length,
    strip_boilerplate,
    trim_to_body,
)

#: Condensed from a real Butuan ordinance. Every element here appears in all 19.
FRONT_MATTER = (
    "Republic of the Philippines TANGGAPAN NG SANGGUNIANG PANLUNGSOD Lungsod ng "
    "Butuan 16th Sangguniang Panlungsod 4th Regular Session Series of 2023 AN "
    "ORDINANCE ADOPTED BY THE HONORABLE SANGGUNIANG PANLUNGSOD OF THE CITY OF "
    "BUTUAN IN ITS REGULAR SESSION HELD AT THE SP SESSION HALL ON JANUARY 24, 2023 "
    "PRESENT: Honorable Lawrence Lemuel H. Fortun - City Vice Mayor - Presiding "
    "Officer Honorable Joseph Omar O. Andaya - Member Honorable Cromwell P. Nortega "
    "- Member Honorable Cherry May G. Busa - Member Honorable Ernest John C. Sanchez "
    "- Member ON OFFICIAL BUSINESS: Honorable Reynante B. Desiata - Member ABSENT: "
    "Honorable John Gil S. Unay, Sr. - Member (On Leave) The session was called to "
    "order at exactly 10:58 in the morning. "
)

BODY = (
    "EXPLANATORY NOTE WHEREAS, Section 16 of Republic Act No. 7160 mandates all "
    "local government units to promote the general welfare of their inhabitants. "
    "Section 1. TITLE. This Ordinance shall be known as the Butuan City Meat "
    "Inspection Code. Section 2. COVERAGE. This Ordinance shall cover public "
    "slaughterhouses and other Locally Registered Meat Establishments operating in "
    "the City of Butuan. "
)

TAIL = (
    "Let copies of this Ordinance be furnished to the Office of the City Mayor, the "
    "City Legal Office, the City Budget Office, and the Office of the City Treasurer, "
    "for information and appropriate action. Unanimously Approved Date: January 24, "
    "2023 I hereby certify to the correctness of the foregoing Ordinance. ATTY. PEARL "
    "JOY M. SALAS City Secretary ATTESTED: ATTY. LAWRENCE LEMUEL H. FORTUN City Vice "
    "Mayor APPROVED: RONNIE VICENTE C. LAGNADA City Mayor"
)

FULL = FRONT_MATTER + BODY + TAIL


class TestTrimToBody:
    def test_the_masthead_and_roll_are_dropped(self):
        trimmed, was_trimmed = trim_to_body(FULL)
        assert was_trimmed
        assert trimmed.startswith("EXPLANATORY NOTE")
        assert "Honorable Cromwell" not in trimmed

    def test_the_body_survives_intact(self):
        trimmed, _ = trim_to_body(FULL)
        assert "Butuan City Meat Inspection Code" in trimmed
        assert "Locally Registered Meat Establishments" in trimmed

    def test_the_masthead_length_is_reported(self):
        assert leading_masthead_length(FULL) > 500

    def test_text_already_starting_at_the_body_is_untouched(self):
        trimmed, was_trimmed = trim_to_body(BODY + TAIL)
        assert not was_trimmed or trimmed.startswith("EXPLANATORY")

    def test_short_text_is_never_trimmed(self):
        """Below the threshold the risk of removing everything is highest."""
        assert trim_to_body("Section 1. Short.") == ("Section 1. Short.", False)

    def test_text_with_no_recognisable_body_start_is_left_alone(self):
        text = "Some prose with no ordinance structure at all. " * 20
        assert trim_to_body(text)[1] is False


class TestStripBoilerplate:
    def test_the_attendance_roll_goes(self):
        cleaned, removed = strip_boilerplate(FULL)
        assert "Honorable Cherry May G. Busa" not in cleaned
        assert "attendance roll" in removed

    def test_the_signature_block_goes(self):
        cleaned, removed = strip_boilerplate(FULL)
        assert "I hereby certify" not in cleaned
        assert "RONNIE VICENTE" not in cleaned
        assert "signature block" in removed

    def test_the_distribution_list_goes(self):
        cleaned, removed = strip_boilerplate(FULL)
        assert "Let copies of this Ordinance be furnished" not in cleaned
        assert "distribution list" in removed

    def test_the_gavel_line_goes(self):
        cleaned, _ = strip_boilerplate(FULL)
        assert "called to order" not in cleaned

    def test_the_operative_provisions_survive(self):
        """The only thing that actually matters."""
        cleaned, _ = strip_boilerplate(FULL)
        assert "Meat Inspection Code" in cleaned
        assert "COVERAGE" in cleaned

    def test_short_text_is_returned_unchanged(self):
        assert strip_boilerplate("Section 1. Fees are 500 pesos.") == (
            "Section 1. Fees are 500 pesos.",
            [],
        )

    def test_text_with_no_boilerplate_is_unchanged(self):
        text = (
            "Section 5. SANITARY PERMIT. Every food establishment shall secure a "
            "sanitary permit from the City Health Office before commencing "
            "operations, renewable annually upon payment of the prescribed fee. " * 3
        )
        cleaned, removed = strip_boilerplate(text)
        assert removed == []
        assert cleaned.strip() == text.strip().replace("  ", " ")

    def test_a_document_that_is_all_boilerplate_is_still_stripped(self):
        """Removing most of it is correct when most of it really is furniture."""
        cleaned, removed = strip_boilerplate(FRONT_MATTER + TAIL)
        assert removed
        assert "Honorable Cherry" not in cleaned

    def test_over_eager_stripping_is_refused(self):
        """Losing the answer to cleanup is worse than carrying boilerplate.

        Here a pattern would consume almost the entire input, which means it
        has matched something it should not have. The original is returned.
        """
        roll = "PRESENT: " + ("Honorable Someone A. Person - Member " * 60)
        text = roll + "Section 1. Fees are 500 pesos."
        cleaned, removed = strip_boilerplate(text)
        assert cleaned == text
        assert any("skipped" in note for note in removed)


class TestCleanForContext:
    def test_it_does_both_passes(self):
        cleaned, removed = clean_for_context(FULL)
        assert "leading masthead" in removed
        assert "Honorable" not in cleaned
        assert "I hereby certify" not in cleaned
        assert "Meat Inspection Code" in cleaned

    def test_it_meaningfully_shrinks_a_real_front_matter_section(self):
        cleaned, _ = clean_for_context(FULL)
        assert len(cleaned) < len(FULL) * 0.6

    @pytest.mark.parametrize("text", ["", "   ", "Section 1. Short."])
    def test_trivial_input_is_safe(self, text):
        cleaned, _ = clean_for_context(text)
        assert cleaned == text

    def test_it_is_idempotent(self):
        once, _ = clean_for_context(FULL)
        twice, _ = clean_for_context(once)
        assert once == twice
