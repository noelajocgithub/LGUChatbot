"""Metadata extraction (§7.3), against ScriptedChat — never a real model.

§7.3 asks for exactly this: "assert that garbage JSON, a date in 1823, and a
nonsense doc_type each land in the documented fallback state."
"""

from __future__ import annotations

import json
from datetime import date

import pytest

from app.services.metadata_service import (
    MetadataService,
    build_prompt,
    filename_fallback,
    needs_review,
    parse_extraction,
)
from app.testing.fakes import ScriptedChat, ScriptedChatError

TODAY = date(2026, 3, 1)

VALID = {
    "doc_type": "ordinance",
    "title": "An Ordinance Adopting the Meat Inspection Code",
    "reference_no": "6815-2023",
    "issuing_body": "Sangguniang Panlungsod",
    "enacted_date": None,
    "approved_date": "2023-01-24",
    "effective_date": None,
    "expiry_date": None,
    "event_date": None,
    "language": "en",
    "confidence": 0.9,
}

BODY = (
    "CITY ORDINANCE NO. 6815-2023 AN ORDINANCE ADOPTING THE MEAT INSPECTION CODE. "
    "Section 2. REPEALING CLAUSE. Ordinance Nos. 817-1990 and 6332-2021 are hereby "
    "repealed. Section 3. EFFECTIVITY. This Ordinance shall take effect ten (10) "
    "days after its approval."
)


def service(reply: str, **kwargs) -> MetadataService:
    return MetadataService(
        ScriptedChat([("You extract metadata", reply)]),
        lgu_name="City of Butuan",
        **kwargs,
    )


def extract(reply: str, *, body: str = BODY, **kwargs):
    return service(reply, **kwargs).extract(body, filename="Ord._6815-2023.json", today=TODAY)


class TestParseExtraction:
    def test_a_valid_payload_is_read_in_full(self):
        notes: list[str] = []
        metadata = parse_extraction(VALID, today=TODAY, notes=notes)
        assert metadata.reference_no == "6815-2023"
        assert metadata.approved_date == date(2023, 1, 24)
        assert metadata.confidence == 0.9
        assert notes == []

    def test_a_nonsense_doc_type_becomes_other(self):
        notes: list[str] = []
        metadata = parse_extraction({**VALID, "doc_type": "prophecy"}, today=TODAY, notes=notes)
        assert metadata.doc_type == "other"
        assert any("prophecy" in note for note in notes)

    @pytest.mark.parametrize("bad", ["1823-03-14", "2099-01-01", "not a date"])
    def test_an_implausible_date_is_nulled_and_noted(self, bad):
        notes: list[str] = []
        metadata = parse_extraction({**VALID, "approved_date": bad}, today=TODAY, notes=notes)
        assert metadata.approved_date is None
        assert any("approved_date" in note for note in notes)

    def test_rejecting_a_date_lowers_confidence(self):
        """A bad date is a signal the whole extraction is shaky."""
        notes: list[str] = []
        metadata = parse_extraction(
            {**VALID, "approved_date": "1823-03-14"}, today=TODAY, notes=notes
        )
        assert metadata.confidence < VALID["confidence"]

    @pytest.mark.parametrize("bad", [None, -1, 2.0, "high"])
    def test_an_out_of_range_confidence_defaults_to_a_half(self, bad):
        notes: list[str] = []
        metadata = parse_extraction({**VALID, "confidence": bad}, today=TODAY, notes=notes)
        assert metadata.confidence == 0.5

    @pytest.mark.parametrize("payload", [None, "text", 42, [], ["a"]])
    def test_a_non_object_payload_is_unusable(self, payload):
        assert parse_extraction(payload, today=TODAY, notes=[]) is None

    def test_an_unknown_language_falls_back_to_english(self):
        metadata = parse_extraction({**VALID, "language": "klingon"}, today=TODAY, notes=[])
        assert metadata.language == "en"

    def test_status_is_never_read_from_the_payload(self):
        """§7.3: derive status in code, never from the LLM."""
        metadata = parse_extraction({**VALID, "status": "active"}, today=TODAY, notes=[])
        assert not hasattr(metadata, "status")


class TestExtractionFlow:
    def test_the_happy_path(self):
        metadata = extract(json.dumps(VALID))
        assert metadata.reference_no == "6815-2023"
        assert metadata.metadata_source == "llm"

    def test_reasoning_tokens_are_stripped_before_parsing(self):
        """Both configured models are thinking models (DECISIONS 2026-08-04-12)."""
        reply = f"<think>Let me read the masthead.</think>{json.dumps(VALID)}"
        assert extract(reply).reference_no == "6815-2023"

    def test_a_code_fence_is_unwrapped(self):
        assert extract(f"```json\n{json.dumps(VALID)}\n```").reference_no == "6815-2023"

    def test_garbage_json_retries_then_falls_back_to_the_filename(self):
        chat = ScriptedChat([("You extract metadata", "I cannot comply.")])
        metadata = MetadataService(chat, lgu_name="City of Butuan").extract(
            BODY, filename="Ord._6815-2023.json", today=TODAY
        )
        assert metadata.metadata_source in {"filename", "pipeline"}
        assert len(chat.calls) == 2, "the repair retry did not fire"
        assert any("repair" in note for note in metadata.notes)

    def test_the_filename_fallback_still_recovers_the_reference_number(self):
        metadata = extract("not json at all")
        assert metadata.reference_no == "6815-2023"

    def test_a_chat_exception_does_not_propagate(self):
        class Exploding:
            model = "boom"

            def complete(self, *a, **k):
                raise RuntimeError("ollama died")

        metadata = MetadataService(Exploding(), lgu_name="City of Butuan").extract(
            BODY, filename="Ord._6815-2023.json", today=TODAY
        )
        assert metadata.metadata_source == "filename"
        assert any("ollama died" in note for note in metadata.notes)

    def test_an_unscripted_prompt_raises_loudly(self):
        """Proof the fake is not silently absorbing a broken prompt."""
        chat = ScriptedChat([("something else entirely", "{}")])
        with pytest.raises(ScriptedChatError):
            chat.complete("You extract metadata", "x")


class TestTheReferenceNumberIsRecoveredNotGuessed:
    """A model that parses cleanly and answers `reference_no: null`.

    This was the live failure, and it is the *common* case rather than the rare
    one: 22 of 30 documents in the real corpus had no reference number while 18
    carried it plainly in the filename. `ordinance_no_from_filename` existed the
    whole time but was reachable only through `filename_fallback`, which fires
    when extraction is **unparseable** — never when it merely returns null.

    The cost was not cosmetic. `reference_no` is what the exact-reference
    retriever matches on, and it carries the highest fusion weight, so the
    retriever was dead for most of the corpus.
    """

    def test_a_null_reference_is_recovered_from_the_filename(self):
        metadata = service(json.dumps({**VALID, "reference_no": None})).extract(
            "a document body that names no ordinance number",
            filename="Ord._7121-2024-_Franchise_Code_of_Butuan_City_3.md",
            today=TODAY,
        )
        assert metadata.reference_no == "7121-2024"
        assert any("recovered from the document" in note for note in metadata.notes)

    def test_the_body_masthead_is_preferred_over_the_filename(self):
        """The document's own masthead outranks whatever the file was named."""
        metadata = service(json.dumps({**VALID, "reference_no": None})).extract(
            BODY, filename="scan_0042_final_v2.md", today=TODAY
        )
        assert metadata.reference_no == "6815-2023"

    def test_a_reference_the_model_did_find_is_left_alone(self):
        metadata = service(json.dumps({**VALID, "reference_no": "1234-2020"})).extract(
            BODY, filename="Ord._9999-9999-_something.md", today=TODAY
        )
        assert metadata.reference_no == "1234-2020"
        assert not any("recovered from" in note for note in metadata.notes)

    def test_a_filename_carrying_no_number_recovers_nothing(self):
        """Absence must stay absent rather than become an invented number."""
        metadata = service(json.dumps({**VALID, "reference_no": None})).extract(
            "no masthead here", filename="minutes_of_the_meeting.md", today=TODAY
        )
        assert metadata.reference_no is None


class TestAMalformedReferenceIsNormalised:
    """The model returns the phrase as often as the number.

    Found by /qa: 2 of 6 live documents stored "City Ordinance No. 6796-2022"
    and "CITY ORDINANCE NO. 6815-2023". Rendered as `Ordinance No. {ref}` in
    the source block and the admin library, that reads "Ordinance No. City
    Ordinance No. 6796-2022" — a doubled prefix in every prompt and on screen.

    The earlier version of this code only handled a *missing* reference, so a
    malformed one passed straight through.
    """

    @pytest.mark.parametrize(
        "given",
        [
            "City Ordinance No. 6796-2022",
            "CITY ORDINANCE NO. 6796-2022",
            "Ordinance 6796-2022",
            "SP Ordinance No. 6796-2022",
            "  6796-2022  ",
        ],
    )
    def test_the_number_is_extracted_from_the_model_s_phrasing(self, given):
        metadata = service(json.dumps({**VALID, "reference_no": given})).extract(
            "body with no masthead", filename="unnamed.md", today=TODAY
        )
        assert metadata.reference_no == "6796-2022"

    def test_a_clean_number_is_left_alone_without_a_note(self):
        metadata = service(json.dumps({**VALID, "reference_no": "6796-2022"})).extract(
            "body", filename="unnamed.md", today=TODAY
        )
        assert metadata.reference_no == "6796-2022"
        assert not any("normalised" in note for note in metadata.notes)

    def test_prose_with_no_number_falls_back_rather_than_being_stored(self):
        """Storing "the ordinance" would be worse than storing nothing."""
        metadata = service(json.dumps({**VALID, "reference_no": "the ordinance"})).extract(
            "body", filename="Ord._7121-2024-_Franchise.md", today=TODAY
        )
        assert metadata.reference_no == "7121-2024"
        assert any("discarded unusable" in note for note in metadata.notes)

    def test_what_is_stored_is_always_what_the_retriever_matches(self):
        """The invariant behind the fix: never store a value the app's own
        reference pattern would not recognise."""
        from app.core.corpus_checks import RE_ORDINANCE_NO

        metadata = service(
            json.dumps({**VALID, "reference_no": "City Ordinance No. 6815-2023"})
        ).extract("body", filename="x.md", today=TODAY)
        assert RE_ORDINANCE_NO.fullmatch(metadata.reference_no)


class TestPipelineMetadataWins:
    def test_the_pipeline_reference_number_overrides_the_llm(self):
        metadata = service(json.dumps({**VALID, "reference_no": "9999-9999"})).extract(
            BODY,
            filename="a.json",
            today=TODAY,
            pipeline_meta={"reference_no": "6815-2023"},
        )
        assert metadata.reference_no == "6815-2023"
        assert metadata.metadata_source == "pipeline"
        assert any("from the pipeline" in note for note in metadata.notes)

    def test_the_pipeline_title_is_preferred(self):
        metadata = service(json.dumps(VALID)).extract(
            BODY,
            filename="a.json",
            today=TODAY,
            pipeline_meta={"title": "THE REAL TITLE"},
        )
        assert metadata.title == "THE REAL TITLE"

    def test_absent_pipeline_metadata_leaves_the_llm_result(self):
        metadata = service(json.dumps(VALID)).extract(
            BODY, filename="a.json", today=TODAY, pipeline_meta={}
        )
        assert metadata.reference_no == "6815-2023"
        assert metadata.metadata_source == "llm"


class TestDerivationsThatNeverUseTheModel:
    def test_supersedes_references_are_extracted_from_the_text(self):
        metadata = extract(json.dumps(VALID))
        assert metadata.supersedes_references == ["817-1990", "6332-2021"]

    def test_the_document_does_not_supersede_itself(self):
        body = BODY.replace("817-1990 and 6332-2021", "6815-2023 and 6332-2021")
        metadata = extract(json.dumps(VALID), body=body)
        assert "6815-2023" not in metadata.supersedes_references

    def test_the_effectivity_clause_is_recorded(self):
        metadata = extract(json.dumps(VALID))
        assert metadata.relative_effectivity is not None
        assert metadata.relative_effectivity.offset_days == 10

    def test_the_immediate_policy_uses_the_approval_date(self):
        metadata = extract(json.dumps(VALID))
        assert metadata.effective_date == date(2023, 1, 24)
        assert not metadata.effective_date_is_approximate

    def test_the_derive_policy_applies_the_offset(self):
        metadata = extract(json.dumps(VALID), policy="derive")
        assert metadata.effective_date == date(2023, 2, 3)


class TestNeedsReview:
    def test_a_filename_fallback_needs_review(self):
        assert needs_review(filename_fallback("a.json", notes=[]))

    def test_low_confidence_needs_review(self):
        metadata = parse_extraction({**VALID, "confidence": 0.3}, today=TODAY, notes=[])
        assert needs_review(metadata)

    def test_an_unresolved_supersedes_reference_needs_review(self):
        metadata = parse_extraction(VALID, today=TODAY, notes=[])
        assert needs_review(metadata, unresolved_supersedes=True)

    def test_a_clean_extraction_does_not(self):
        metadata = parse_extraction(VALID, today=TODAY, notes=[])
        assert not needs_review(metadata)


class TestPrompt:
    def test_the_prompt_names_the_lgu_and_carries_the_schema(self):
        system, user = build_prompt(BODY, lgu_name="City of Butuan")
        assert "City of Butuan" in system
        assert "reference_no" in system
        assert BODY[:50] in user

    def test_only_the_head_and_tail_are_sent(self):
        """The middle is body text and would only dilute the prompt."""
        long_body = "HEAD" + ("x" * 20000) + "TAIL"
        _, user = build_prompt(long_body, lgu_name="City of Butuan")
        assert "HEAD" in user and "TAIL" in user
        assert len(user) < len(long_body)
