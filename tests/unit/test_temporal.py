"""Temporal logic: date parsing, relative effectivity, supersession, status.

§5.5 asks for the heaviest coverage in the system here, because ``core.temporal``
is pure and this is the layer most likely to be quietly wrong in production.
"""

from __future__ import annotations

from datetime import date

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.core.models import ExtractedMetadata, RelativeEffectivity
from app.core.temporal import (
    INCLUSIVE_VALIDITY,
    apply_effectivity_derivation,
    derive_status,
    extract_supersedes,
    find_effectivity_clause,
    is_effective,
    is_expired,
    is_plausible,
    parse_date,
    parse_relative_effectivity,
    parse_supersedes_references,
    resolve_effective_date,
)

TODAY = date(2026, 3, 1)


# --------------------------------------------------------------------------- #
# Date parsing (§5.5 table)
# --------------------------------------------------------------------------- #


class TestParseDate:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("14 March 2023", date(2023, 3, 14)),
            ("March 14, 2023", date(2023, 3, 14)),
            ("March 14 2023", date(2023, 3, 14)),
            ("03/14/2023", date(2023, 3, 14)),  # dayfirst=False
            ("2023-03-14", date(2023, 3, 14)),
            ("ika-14 ng Marso 2023", date(2023, 3, 14)),  # Filipino ordinal
            ("14 Marso 2023", date(2023, 3, 14)),
            ("Enero 24, 2023", date(2023, 1, 24)),
            ("Approved Date: January 24, 2023", date(2023, 1, 24)),
            ("14th of March 2023", date(2023, 3, 14)),
        ],
    )
    def test_accepted_forms(self, raw, expected):
        assert parse_date(raw, today=TODAY) == expected

    @pytest.mark.parametrize(
        "raw",
        [
            "1823-03-14",  # before 1900
            "2099-01-01",  # more than 5 years ahead
            "not a date",
            "",
            None,
            "   ",
            "2023-02-31",  # impossible day
        ],
    )
    def test_rejected_forms(self, raw):
        assert parse_date(raw, today=TODAY) is None

    def test_plausibility_window_is_relative_to_the_supplied_today(self):
        assert is_plausible(date(2030, 1, 1), date(2026, 3, 1))
        assert not is_plausible(date(2032, 1, 1), date(2026, 3, 1))
        # ...and moving "today" moves the window, which is only testable
        # because the clock is injected.
        assert is_plausible(date(2032, 1, 1), date(2028, 3, 1))

    def test_leap_day_today_does_not_crash_the_ceiling(self):
        assert is_plausible(date(2029, 1, 1), date(2024, 2, 29))


# --------------------------------------------------------------------------- #
# Relative effectivity (Task 3.2)
# --------------------------------------------------------------------------- #


class TestParseRelativeEffectivity:
    @pytest.mark.parametrize(
        ("clause", "offset", "anchor"),
        [
            # Every one of these is real text from the Butuan corpus.
            ("This Ordinance shall take effect ten (10) days after its approval.", 10, "approval"),
            (
                "This Code shall take effect fifteen (15) days after completion of its "
                "publication in the local newspaper.",
                15,
                "publication",
            ),
            (
                "This Code shall take effect fifteen (15) days following its publication "
                "in a local newspaper.",
                15,
                "publication",
            ),
            (
                "This Code shall take effect fifteen (15) days after its posting in at "
                "least two (2) conspicuous places.",
                15,
                "publication",
            ),
            (
                "This Ordinance shall take effect after fifteen (15) days following its "
                "publication.",
                15,
                "publication",
            ),
            ("This Code shall take effect the day following its publication.", 1, "publication"),
            ("This Code shall take effect on the day following its publication.", 1, "publication"),
            ("This Ordinance shall take effect one (1) day after publication.", 1, "publication"),
            ("This Ordinance shall take effect immediately upon approval.", 0, "approval"),
            ("This Ordinance shall take effect after its approval.", 0, "approval"),
            ("This Code shall take effect upon its approval.", 0, "approval"),
            (
                "This Code shall take effect upon publication of its salient features.",
                0,
                "publication",
            ),
        ],
    )
    def test_real_corpus_phrasings(self, clause, offset, anchor):
        rel = parse_relative_effectivity(clause)
        assert rel is not None, f"failed to parse: {clause!r}"
        assert rel.offset_days == offset
        assert rel.anchor == anchor

    @pytest.mark.parametrize(
        "clause",
        [
            "This Code shall take effect after compliance of the publication and posting "
            "requirements.",
            "This Code shall take effect after compliance with the required publications "
            "and posting by the Local Government Code of 1991.",
        ],
    )
    def test_indeterminate_clauses_are_recognised_but_yield_no_offset(self, clause):
        """No date is derivable from these, and inventing one would be a lie."""
        rel = parse_relative_effectivity(clause)
        assert rel is not None
        assert rel.offset_days is None
        assert not rel.determinate

    def test_no_effectivity_language_returns_none(self):
        assert parse_relative_effectivity("An ordinance about market stalls.") is None
        assert parse_relative_effectivity("") is None
        assert parse_relative_effectivity(None) is None

    def test_parenthesised_numeral_beats_a_garbled_word(self):
        """VLM output mangles spelled-out numbers far more often than digits."""
        rel = parse_relative_effectivity("shall take effect fifteeen (15) days after approval")
        assert rel is not None and rel.offset_days == 15

    def test_the_documents_own_clause_wins_over_transitory_deadlines(self):
        """This is why 10 of 19 corpus documents parsed wrong before windowing."""
        text = (
            "Section 5. IRR. Within ninety (90) days from the effectivity of this "
            "Ordinance, the CTIIPO shall promulgate rules. "
            "Section 40. EFFECTIVITY. This Ordinance shall take effect ten (10) days "
            "after its approval."
        )
        rel = parse_relative_effectivity(text)
        assert rel is not None and rel.offset_days == 10 and rel.anchor == "approval"

    def test_clause_isolation_prefers_the_effectivity_heading(self):
        text = (
            "shall take effect within thirty (30) days after publication of the IRR. "
            "Section 3. EFFECTIVITY. This Ordinance shall take effect upon its approval."
        )
        clause = find_effectivity_clause(text)
        assert clause is not None and clause.startswith("This Ordinance")


class TestResolveEffectiveDate:
    def test_approval_anchored_offset_is_exact(self):
        rel = RelativeEffectivity(10, "approval", "take effect ten (10) days after approval")
        derived, approximate = resolve_effective_date(rel, approved_date=date(2023, 1, 24))
        assert derived == date(2023, 2, 3)
        assert approximate is False

    def test_publication_anchored_falls_back_to_approval_and_flags_it(self):
        """The publication date is never stated in this corpus."""
        rel = RelativeEffectivity(15, "publication", "fifteen (15) days after publication")
        derived, approximate = resolve_effective_date(rel, approved_date=date(2024, 3, 26))
        assert derived == date(2024, 4, 10)
        assert approximate is True, "an approval-proxied date must not look authoritative"

    def test_a_known_publication_date_is_exact(self):
        rel = RelativeEffectivity(15, "publication", "fifteen (15) days after publication")
        derived, approximate = resolve_effective_date(
            rel, approved_date=date(2024, 3, 26), publication_date=date(2024, 4, 1)
        )
        assert derived == date(2024, 4, 16) and approximate is False

    def test_enacted_date_is_used_when_approval_is_missing(self):
        rel = RelativeEffectivity(10, "approval", "x")
        derived, _ = resolve_effective_date(rel, approved_date=None, enacted_date=date(2023, 1, 24))
        assert derived == date(2023, 2, 3)

    def test_no_anchor_yields_no_date_rather_than_a_guess(self):
        rel = RelativeEffectivity(10, "approval", "x")
        assert resolve_effective_date(rel, approved_date=None, enacted_date=None) == (None, False)

    def test_indeterminate_clause_yields_no_date(self):
        rel = RelativeEffectivity(None, "compliance", "after compliance with requirements")
        assert resolve_effective_date(rel, approved_date=date(2023, 1, 1)) == (None, False)


class TestApplyEffectivityDerivation:
    """The ``derive`` path. Not the default — see TestImmediateEffectivityPolicy."""

    def derive(self, meta, raw_text):
        return apply_effectivity_derivation(meta, raw_text=raw_text, today=TODAY, policy="derive")

    def test_derives_and_records_the_arithmetic(self):
        out = self.derive(
            ExtractedMetadata(approved_date=date(2023, 1, 24)),
            "Section 3. EFFECTIVITY. This Ordinance shall take effect ten (10) "
            "days after its approval.",
        )
        assert out.effective_date == date(2023, 2, 3)
        assert not out.effective_date_is_approximate
        assert any("2023-01-24 + 10d = 2023-02-03" in n for n in out.notes)

    def test_approximate_derivation_is_labelled_in_the_notes(self):
        out = self.derive(
            ExtractedMetadata(approved_date=date(2024, 3, 26)),
            "EFFECTIVITY. This Code shall take effect fifteen (15) days following its publication.",
        )
        assert out.effective_date_is_approximate
        assert any("APPROXIMATE" in n for n in out.notes)

    def test_an_explicit_effective_date_is_never_overwritten(self):
        out = self.derive(
            ExtractedMetadata(approved_date=date(2023, 1, 24), effective_date=date(2023, 5, 1)),
            "shall take effect ten (10) days after its approval.",
        )
        assert out.effective_date == date(2023, 5, 1)
        assert any("kept the explicit date" in n for n in out.notes)

    def test_indeterminate_clause_routes_to_review_without_a_date(self):
        out = self.derive(
            ExtractedMetadata(approved_date=date(2023, 11, 21)),
            "EFFECTIVITY. This Code shall take effect after compliance of the "
            "publication and posting requirements.",
        )
        assert out.effective_date is None
        assert any("needs review" in n for n in out.notes)

    def test_missing_anchor_is_reported_not_guessed(self):
        out = self.derive(
            ExtractedMetadata(), "shall take effect ten (10) days after its approval."
        )
        assert out.effective_date is None
        assert any("no anchor date available" in n for n in out.notes)


class TestImmediateEffectivityPolicy:
    """The operator default: uploaded ordinances are in force (DECISIONS 2026-08-04-13)."""

    def apply(self, meta, raw_text=""):
        return apply_effectivity_derivation(
            meta, raw_text=raw_text, today=TODAY, policy="immediate"
        )

    def test_effective_date_is_the_date_the_ordinance_was_passed(self):
        out = self.apply(
            ExtractedMetadata(approved_date=date(2023, 1, 24)),
            "EFFECTIVITY. This Ordinance shall take effect ten (10) days after its approval.",
        )
        assert out.effective_date == date(2023, 1, 24), "not the +10d derived date"

    def test_no_date_is_ever_marked_approximate(self):
        out = self.apply(
            ExtractedMetadata(approved_date=date(2024, 3, 26)),
            "EFFECTIVITY. This Code shall take effect fifteen (15) days following its publication.",
        )
        assert out.effective_date == date(2024, 3, 26)
        assert not out.effective_date_is_approximate

    def test_the_clause_is_still_recorded_for_the_inspector(self):
        """Policy suppresses the effect, not the evidence."""
        out = self.apply(
            ExtractedMetadata(approved_date=date(2024, 3, 26)),
            "EFFECTIVITY. This Code shall take effect fifteen (15) days following its publication.",
        )
        assert out.relative_effectivity is not None
        assert out.relative_effectivity.offset_days == 15
        assert any("recorded but not applied" in n for n in out.notes)

    def test_indeterminate_clause_no_longer_needs_review(self):
        out = self.apply(
            ExtractedMetadata(approved_date=date(2023, 11, 21)),
            "EFFECTIVITY. This Code shall take effect after compliance of the "
            "publication and posting requirements.",
        )
        assert out.effective_date == date(2023, 11, 21)
        assert not any("needs review" in n for n in out.notes)

    def test_enacted_date_is_the_fallback_anchor(self):
        out = self.apply(ExtractedMetadata(enacted_date=date(2022, 5, 4)))
        assert out.effective_date == date(2022, 5, 4)

    def test_no_dates_at_all_still_counts_as_in_force(self):
        out = self.apply(ExtractedMetadata())
        assert out.effective_date is None
        assert is_effective(None, TODAY, policy="immediate")
        assert any("treated as in force regardless" in n for n in out.notes)

    def test_a_future_effective_date_does_not_suppress_the_document(self):
        assert is_effective(date(2099, 1, 1), TODAY, policy="immediate")
        assert (
            derive_status(as_of=TODAY, doc_type="ordinance", effective_date=date(2099, 1, 1))
            == "active"
        )

    def test_expiry_and_supersession_still_apply(self):
        """The policy relaxes effectivity only; it must not weaken the rest."""
        assert (
            derive_status(as_of=TODAY, doc_type="ordinance", expiry_date=date(2025, 1, 1))
            == "expired"
        )
        assert (
            derive_status(as_of=TODAY, doc_type="ordinance", superseded_by="7095-2024")
            == "superseded"
        )
        assert derive_status(as_of=TODAY, doc_type="ordinance", repealed=True) == "repealed"
        assert (
            derive_status(as_of=TODAY, doc_type="announcement", event_date=date(2025, 6, 1))
            == "expired"
        )

    def test_document_without_effectivity_language_still_gets_its_passage_date(self):
        out = self.apply(ExtractedMetadata(approved_date=date(2023, 1, 24)), "No such clause.")
        assert out.effective_date == date(2023, 1, 24)
        assert out.relative_effectivity is None

    def test_derive_policy_leaves_a_clauseless_document_untouched(self):
        meta = ExtractedMetadata(approved_date=date(2023, 1, 24))
        assert (
            apply_effectivity_derivation(
                meta, raw_text="No such clause.", today=TODAY, policy="derive"
            )
            == meta
        )


# --------------------------------------------------------------------------- #
# Supersession references (Task 3.1)
# --------------------------------------------------------------------------- #


class TestSupersedesReferences:
    def test_multiple_references_in_one_clause_are_all_captured(self):
        """The whole point of the list-valued schema change."""
        clause = (
            "Any ordinance, or any provision thereof including SP Ordinance Nos. "
            "817-1990 and 6332-2021, which are inconsistent with any of the provisions "
            "of this Ordinance shall be repealed, amended and/or modified accordingly."
        )
        assert parse_supersedes_references(clause) == ["817-1990", "6332-2021"]

    @pytest.mark.parametrize(
        ("clause", "expected"),
        [
            ("Ordinance No. 1234-2020 is hereby repealed.", ["1234-2020"]),
            (
                "City Ordinance Nos. 111-1990, 222-1991 and 333-1992 are repealed.",
                ["111-1990", "222-1991", "333-1992"],
            ),
            ("SP Ordinance Numbers 444-1993 & 555-1994 are amended.", ["444-1993", "555-1994"]),
            ("Municipal Ordinance No. 666-1995 is superseded.", ["666-1995"]),
        ],
    )
    def test_reference_run_forms(self, clause, expected):
        assert parse_supersedes_references(clause) == expected

    def test_nos_is_not_mis_matched_as_no(self):
        """'No.?|Nos.?' in the wrong order silently drops every plural clause."""
        assert parse_supersedes_references("Ordinance Nos. 817-1990") == ["817-1990"]

    def test_duplicates_are_collapsed_preserving_first_order(self):
        clause = "Ordinance Nos. 222-2001, 111-2000 and 222-2001 are repealed."
        assert parse_supersedes_references(clause) == ["222-2001", "111-2000"]

    def test_extraction_is_scoped_to_repealing_language(self):
        """Incidental citations of national law must not become supersession edges."""
        text = (
            "WHEREAS, Section 16 of Republic Act No. 7160 mandates local government "
            "units to promote the general welfare. "
            + "Filler sentence. " * 60
            + "Section 2. REPEALING CLAUSE. Ordinance No. 5555-2015 is hereby repealed."
        )
        assert extract_supersedes(text) == ["5555-2015"]

    def test_a_document_never_supersedes_itself(self):
        text = (
            "CITY ORDINANCE NO. 7121-2024. Section 2. REPEALING CLAUSE. Ordinance "
            "Nos. 7121-2024 and 6331-2021 are repealed."
        )
        assert extract_supersedes(text, self_reference="7121-2024") == ["6331-2021"]

    def test_no_repealing_clause_yields_an_empty_list(self):
        assert extract_supersedes("An ordinance with no repealing clause.") == []
        assert extract_supersedes(None) == []

    def test_references_preceding_the_trigger_word_are_found(self):
        """The numbers come *before* 'repealed' in the corpus's own phrasing."""
        clause = "Any provision including Ordinance Nos. 817-1990 and 6332-2021 shall be repealed."
        assert extract_supersedes(clause) == ["817-1990", "6332-2021"]


# --------------------------------------------------------------------------- #
# Status derivation and boundaries
# --------------------------------------------------------------------------- #


class TestDeriveStatus:
    def test_plain_active(self):
        assert (
            derive_status(as_of=TODAY, doc_type="ordinance", effective_date=date(2024, 1, 1))
            == "active"
        )

    def test_superseded_beats_expired(self):
        assert (
            derive_status(
                as_of=TODAY,
                doc_type="ordinance",
                expiry_date=date(2020, 1, 1),
                superseded_by="7095-2024",
            )
            == "superseded"
        )

    def test_repealed_beats_superseded(self):
        assert (
            derive_status(as_of=TODAY, doc_type="ordinance", superseded_by="x", repealed=True)
            == "repealed"
        )

    def test_failed_extraction_is_unknown(self):
        assert derive_status(as_of=TODAY, doc_type="ordinance", extraction_failed=True) == "unknown"

    def test_expired_by_expiry_date(self):
        assert (
            derive_status(as_of=TODAY, doc_type="ordinance", expiry_date=date(2025, 1, 1))
            == "expired"
        )

    def test_not_yet_effective_is_draft_only_under_the_derive_policy(self):
        assert (
            derive_status(
                as_of=TODAY,
                doc_type="ordinance",
                effective_date=date(2026, 12, 1),
                policy="derive",
            )
            == "draft"
        )

    def test_past_event_expires_announcements_only(self):
        past = date(2025, 6, 1)
        assert derive_status(as_of=TODAY, doc_type="announcement", event_date=past) == "expired"
        assert derive_status(as_of=TODAY, doc_type="ordinance", event_date=past) == "active"

    def test_missing_effective_date_is_treated_as_in_force(self):
        assert derive_status(as_of=TODAY, doc_type="ordinance") == "active"


class TestBoundaries:
    """§5.5: the off-by-one most likely to be a real bug. Both sides tested."""

    def test_day_before_expiry_is_never_expired(self):
        assert not is_expired(date(2026, 3, 2), TODAY)

    def test_day_after_expiry_is_always_expired(self):
        assert is_expired(date(2026, 2, 28), TODAY)

    def test_expiry_equal_to_as_of_follows_the_documented_constant(self):
        assert is_expired(TODAY, TODAY) is (not INCLUSIVE_VALIDITY)

    def test_effective_equal_to_as_of_follows_the_documented_constant(self):
        status = derive_status(
            as_of=TODAY, doc_type="ordinance", effective_date=TODAY, policy="derive"
        )
        assert status == ("active" if INCLUSIVE_VALIDITY else "draft")

    def test_null_expiry_never_expires(self):
        assert not is_expired(None, TODAY)

    @given(
        expiry=st.dates(min_value=date(2000, 1, 1), max_value=date(2040, 1, 1)),
        d1=st.dates(min_value=date(2000, 1, 1), max_value=date(2040, 1, 1)),
        gap=st.integers(min_value=1, max_value=3650),
    )
    @settings(max_examples=200, deadline=None)
    def test_property_expiry_is_monotonic(self, expiry, d1, gap):
        """Expired at d1 implies expired at every later date. Never breaks."""
        from datetime import timedelta

        d2 = d1 + timedelta(days=gap)
        if is_expired(expiry, d1):
            assert is_expired(expiry, d2)
