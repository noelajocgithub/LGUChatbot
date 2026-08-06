"""Router parsing, validation and fallback (§7.5). Pure — no model involved."""

from __future__ import annotations

from datetime import date

import pytest

from app.core.routing import (
    RouterDecision,
    build_router_prompt,
    fallback_decision,
    naive_terms,
    out_of_scope_answer,
    parse_router_output,
)

TODAY = date(2026, 3, 1)
QUERY = "How much is a business permit in Butuan?"


def parse(payload, query: str = QUERY) -> RouterDecision:
    return parse_router_output(payload, query=query, today=TODAY)


VALID = {
    "intent": "factual_lookup",
    "doc_types": ["ordinance"],
    "as_of_date": "2026-03-01",
    "temporal_mode": "current",
    "date_range": {"from": None, "to": None},
    "needs_documents": True,
    "needs_catalog": False,
    "search_terms": ["business", "permit", "fee"],
    "rewritten_query": "business permit fee",
}


class TestValidOutput:
    def test_every_field_is_read(self):
        decision = parse(VALID)
        assert decision.intent == "factual_lookup"
        assert decision.doc_types == ["ordinance"]
        assert decision.as_of_date == date(2026, 3, 1)
        assert decision.temporal_mode == "current"
        assert decision.search_terms == ["business", "permit", "fee"]
        assert decision.rewritten_query == "business permit fee"
        assert not decision.fallback

    def test_needs_catalog_is_wired_even_though_phase_3_uses_it(self):
        """§7.5: populate the field now so Phase 3 is not a rewrite."""
        assert parse({**VALID, "needs_catalog": True}).needs_catalog is True

    def test_out_of_scope_is_recognised(self):
        assert parse({**VALID, "intent": "out_of_scope"}).is_out_of_scope


class TestNeedsCatalogIsNotLeftToTheModel:
    """`service_inquiry` with `needs_catalog=false` is a contradiction.

    And it is the one llama3.1:8b actually produced: asked "what is the fee for
    a sanitary permit" it classified the intent correctly and still returned
    the flag false, so the catalogue never ran.
    """

    def test_a_service_inquiry_always_consults_the_catalogue(self):
        decision = parse({**VALID, "intent": "service_inquiry", "needs_catalog": False})
        assert decision.needs_catalog is True
        assert any("service_inquiry" in note for note in decision.notes)

    def test_the_forcing_is_recorded_for_the_inspector(self):
        decision = parse({**VALID, "intent": "service_inquiry", "needs_catalog": False})
        assert any("needs_catalog forced true" in note for note in decision.notes)

    def test_no_note_when_the_model_already_agreed(self):
        decision = parse({**VALID, "intent": "service_inquiry", "needs_catalog": True})
        assert decision.needs_catalog is True
        assert not any("forced" in note for note in decision.notes)

    @pytest.mark.parametrize(
        "question",
        [
            "how do I apply for a business permit",
            "How do I get a barangay clearance?",
            "where do I get a health certificate",
            "what are the requirements for a sanitary permit",
            "how much is a mayor's permit",
            "what do I need to open a store",
            "how long does it take to process a building permit",
        ],
    )
    def test_a_how_do_i_question_reaches_the_catalogue_anyway(self, question):
        """The backstop, for when the model calls it a plain lookup."""
        decision = parse({**VALID, "intent": "factual_lookup", "needs_catalog": False}, question)
        assert decision.needs_catalog is True

    @pytest.mark.parametrize(
        "question",
        [
            "what does ordinance 6815-2023 say about waste collection",
            "which ordinance repealed the 2010 franchise code",
            "what is the penalty for illegal dumping",
            "when did the revenue code take effect",
        ],
    )
    def test_an_ordinance_question_is_not_dragged_into_the_catalogue(self, question):
        # "permit" and "fee" appear constantly in ordinance questions, so the
        # backstop keys on the *shape* of the question, not on that vocabulary.
        decision = parse({**VALID, "intent": "factual_lookup", "needs_catalog": False}, question)
        assert decision.needs_catalog is False


class TestPartialValidation:
    """One bad field must not discard an otherwise usable decision."""

    def test_an_unknown_intent_falls_back_to_factual_lookup_only(self):
        decision = parse({**VALID, "intent": "telepathy"})
        assert decision.intent == "factual_lookup"
        assert decision.search_terms == ["business", "permit", "fee"]
        assert not decision.fallback
        assert any("telepathy" in note for note in decision.notes)

    def test_an_unknown_temporal_mode_defaults_to_current(self):
        decision = parse({**VALID, "temporal_mode": "eventually"})
        assert decision.temporal_mode == "current"

    def test_unknown_doc_types_are_dropped_and_valid_ones_kept(self):
        decision = parse({**VALID, "doc_types": ["ordinance", "prophecy"]})
        assert decision.doc_types == ["ordinance"]
        assert any("prophecy" in note for note in decision.notes)

    @pytest.mark.parametrize("bad", ["not a date", "1823-01-01", "2099-01-01", ""])
    def test_an_implausible_as_of_date_falls_back_to_today(self, bad):
        decision = parse({**VALID, "as_of_date": bad})
        assert decision.as_of_date == TODAY

    def test_a_named_date_in_range_is_honoured(self):
        assert parse({**VALID, "as_of_date": "2024-06-01"}).as_of_date == date(2024, 6, 1)

    def test_missing_search_terms_are_derived_from_the_query(self):
        decision = parse({**VALID, "search_terms": []})
        assert "business" in decision.search_terms
        assert "permit" in decision.search_terms

    def test_non_boolean_flags_keep_their_defaults(self):
        decision = parse({**VALID, "needs_documents": "yes"})
        assert decision.needs_documents is True

    def test_a_blank_rewritten_query_falls_back_to_the_raw_query(self):
        assert parse({**VALID, "rewritten_query": "  "}).rewritten_query == QUERY


class TestFallback:
    @pytest.mark.parametrize("payload", [None, "not json", 42, [], ["a"]])
    def test_unusable_payloads_trigger_the_full_fallback(self, payload):
        decision = parse(payload)
        assert decision.fallback
        assert decision.intent == "factual_lookup"
        assert decision.temporal_mode == "current"
        assert decision.as_of_date == TODAY

    def test_the_fallback_is_marked_for_the_trace(self):
        """§7.5: the inspector must show that it fired."""
        assert "router fallback fired" in parse(None).notes

    def test_the_fallback_still_produces_usable_search_terms(self):
        assert parse(None).search_terms

    def test_the_fallback_helper_is_explicit_about_why(self):
        decision = fallback_decision(QUERY, today=TODAY, reason="model timed out")
        assert "model timed out" in decision.notes

    def test_an_empty_object_is_not_a_fallback(self):
        """An empty object is valid JSON; defaults apply, but nothing failed."""
        assert not parse({}).fallback


class TestNaiveTerms:
    def test_stopwords_are_removed(self):
        assert "the" not in naive_terms("what is the business permit fee")

    def test_content_words_are_kept(self):
        terms = naive_terms("what is the business permit fee")
        assert {"business", "permit", "fee"} <= set(terms)

    def test_duplicates_are_collapsed_preserving_order(self):
        assert naive_terms("permit permit fee") == ["permit", "fee"]

    def test_ordinance_numbers_survive(self):
        assert "6815-2023" in naive_terms("what does ordinance 6815-2023 say")

    def test_an_empty_query_yields_no_terms(self):
        assert naive_terms("") == []

    def test_the_list_is_capped(self):
        assert len(naive_terms(" ".join(f"word{i}" for i in range(50)))) <= 12


class TestPrompt:
    def test_the_prompt_names_the_lgu_and_the_date(self):
        system, user = build_router_prompt(QUERY, lgu_name="City of Butuan", today=TODAY)
        assert "City of Butuan" in system
        assert "2026-03-01" in system
        assert user == QUERY

    def test_the_out_of_scope_answer_names_the_lgu(self):
        assert "City of Butuan" in out_of_scope_answer("City of Butuan")


class TestPromptFormatting:
    """The prompt is a `.format()` template, and a stray `{}` silently breaks it.

    Adding `"catalog_filters": {}` to the schema example made every router call
    raise `IndexError: Replacement index 0 out of range` — caught, turned into a
    fallback, and therefore invisible except as *every query* suddenly routing
    with default settings. Cheap to test, expensive to miss.
    """

    def test_the_router_prompt_formats(self):
        system, _ = build_router_prompt("q", lgu_name="City of Butuan", today=TODAY)
        assert "City of Butuan" in system

    def test_every_brace_in_the_prompt_is_balanced_after_formatting(self):
        system, _ = build_router_prompt("q", lgu_name="City of Butuan", today=TODAY)
        assert system.count("{") == system.count("}")

    def test_the_json_example_survives_formatting(self):
        system, _ = build_router_prompt("q", lgu_name="City of Butuan", today=TODAY)
        for key in ("intent", "temporal_mode", "search_terms", "catalog_filters"):
            assert f'"{key}"' in system

    def test_the_answer_prompt_formats(self):
        import json as _json

        from app.services.query_service import ANSWER_SHAPE, ANSWER_SYSTEM_PROMPT

        system = ANSWER_SYSTEM_PROMPT.format(
            lgu_name="City of Butuan",
            schema=_json.dumps(ANSWER_SHAPE, indent=2),
            labels="S1, S2",
        )
        assert "S1, S2" in system

    def test_the_extraction_prompt_formats(self):
        from app.services.metadata_service import build_prompt

        system, _ = build_prompt("body text", lgu_name="City of Butuan")
        assert "City of Butuan" in system
