"""Query text construction (§8.2). Pure — no database, no Postgres parser."""

from __future__ import annotations

import pytest

from app.core.query_text import (
    build_tsquery,
    detect_reference_numbers,
    extract_phrases,
    fold_accents,
    has_reference,
    is_effectively_empty,
    normalize_query,
    sanitize_term,
    trigram_query,
)


class TestReferenceDetection:
    @pytest.mark.parametrize(
        ("query", "expected"),
        [
            ("Ordinance No. 2023-14", ["2023-14"]),
            ("ordinance no 2023-14", ["2023-14"]),
            ("Ord. 2023-14", ["2023-14"]),
            ("ORDINANCE NUMBER 2023-14", ["2023-14"]),
            ("SP Ordinance No. 6815-2023", ["6815-2023"]),
            ("City Ordinance Nos. 6815-2023", ["6815-2023"]),
            ("Resolution No. 1234-2020", ["1234-2020"]),
            ("what does ordinance 7095-2024 say", ["7095-2024"]),
            # The VLM drops characters from "ORDINANCE"; the loose keyword
            # match means a user quoting a garbled document still works.
            ("ORDINA 7121-2024", ["7121-2024"]),
        ],
    )
    def test_reference_forms_are_recognised(self, query, expected):
        assert detect_reference_numbers(query) == expected

    def test_a_bare_number_in_the_right_shape_counts(self):
        assert detect_reference_numbers("tell me about 6815-2023") == ["6815-2023"]

    @pytest.mark.parametrize(
        "query",
        [
            "how much is a business permit",
            "the meeting on 12-30",
            "section 5 of the code",
            "",
        ],
    )
    def test_non_references_are_not_matched(self, query):
        assert detect_reference_numbers(query) == []

    def test_several_references_are_all_returned_in_order(self):
        found = detect_reference_numbers("compare Ordinance No. 6815-2023 with Ord. 7095-2024")
        assert found == ["6815-2023", "7095-2024"]

    def test_duplicates_are_collapsed(self):
        assert detect_reference_numbers("Ord. 6815-2023 and Ordinance No. 6815-2023") == [
            "6815-2023"
        ]

    def test_has_reference_is_the_boolean_form(self):
        assert has_reference("Ordinance No. 2023-14")
        assert not has_reference("how much is a permit")


class TestAccentFolding:
    def test_diacritics_are_stripped(self):
        """Mirrors `unaccent`, so the query matches the index."""
        assert fold_accents("Población") == "Poblacion"

    def test_plain_ascii_is_unchanged(self):
        assert fold_accents("Butuan") == "Butuan"

    def test_normalisation_collapses_whitespace(self):
        assert normalize_query("  business   permit \n fee ") == "business permit fee"


class TestSanitisation:
    @pytest.mark.parametrize(
        "dangerous",
        ["a & b", "a | b", "a ! b", "a : b", "a (b)", "a * b", "a'b", 'a"b', "a\\b"],
    )
    def test_tsquery_operators_are_neutralised(self, dangerous):
        """These would be operators, or a syntax error, inside a tsquery."""
        safe = sanitize_term(dangerous)
        assert not set(safe) & set("&|!():*<>\\'\"")

    def test_ordinary_words_survive(self):
        assert sanitize_term("permit") == "permit"

    def test_hyphenated_references_survive(self):
        assert sanitize_term("6815-2023") == "6815-2023"


class TestTsqueryConstruction:
    def test_terms_are_or_joined(self):
        """AND would return nothing: query words routinely do not all appear."""
        query = build_tsquery("business permit fee")
        assert query == "business | permit | fee"

    def test_stopwords_are_dropped(self):
        assert "the" not in build_tsquery("what is the business permit")

    def test_supplied_terms_take_precedence_over_the_raw_text(self):
        query = build_tsquery("ignore this text", terms=["sanitary", "permit"])
        assert query == "sanitary | permit"

    def test_a_multi_word_term_becomes_an_adjacency_group(self):
        """The router returns phrases like 'delayed birth registration'."""
        query = build_tsquery("", terms=["delayed birth registration"])
        assert query == "(delayed <-> birth <-> registration)"

    def test_quoted_phrases_are_preserved_as_adjacency(self):
        query = build_tsquery('"public market" fees')
        assert "(public <-> market)" in query
        assert "fees" in query

    def test_a_quoted_phrase_is_not_also_split_into_loose_terms(self):
        query = build_tsquery('"public market"')
        assert query == "(public <-> market)"

    def test_duplicate_terms_appear_once(self):
        assert build_tsquery("permit permit fee") == "permit | fee"

    def test_single_characters_are_dropped(self):
        assert "a" not in build_tsquery("a permit").split(" | ")

    @pytest.mark.parametrize("query", ["", "   ", "the a of and", "!!!"])
    def test_queries_with_nothing_usable_are_empty(self, query):
        assert build_tsquery(query) == ""
        assert is_effectively_empty(query)

    def test_a_reference_number_survives_into_the_query(self):
        assert "6815-2023" in build_tsquery("ordinance 6815-2023")

    def test_filipino_terms_pass_through_unmangled(self):
        """`simple` matches them exactly; nothing here may alter them."""
        query = build_tsquery("", terms=["kabataan", "barangay", "sanggunian"])
        assert query == "kabataan | barangay | sanggunian"

    def test_accented_place_names_are_folded(self):
        assert "Poblacion" in build_tsquery("", terms=["Población"])


class TestExtractPhrases:
    def test_phrases_and_remainder_are_separated(self):
        phrases, remainder = extract_phrases('"public market" and fees')
        assert phrases == ["public market"]
        assert "public market" not in remainder
        assert "fees" in remainder

    def test_no_quotes_means_no_phrases(self):
        phrases, remainder = extract_phrases("public market fees")
        assert phrases == []
        assert remainder == "public market fees"

    def test_several_phrases(self):
        phrases, _ = extract_phrases('"public market" and "business permit"')
        assert phrases == ["public market", "business permit"]


class TestTrigramQuery:
    def test_it_is_the_plain_normalised_string(self):
        assert trigram_query("  Business  Permit ") == "Business Permit"

    def test_operators_are_removed(self):
        assert "&" not in trigram_query("business & permit")

    def test_accents_are_folded(self):
        assert trigram_query("Población") == "Poblacion"


class TestHyphenatedReferenceForms:
    """`ORD-2024-08` is one token, not "keyword, space, number".

    Both spellings occur in real LGU data, and the hyphenated one defeats a
    detector that assumes whitespace after the keyword.
    """

    @pytest.mark.parametrize(
        ("query", "expected"),
        [
            ("ORD-2024-08", ["2024-08"]),
            ("ord-2024-08", ["2024-08"]),
            ("Res-2020-14", ["2020-14"]),
            ("ORD-6815-2023", ["6815-2023"]),
        ],
    )
    def test_the_single_token_form_is_detected(self, query, expected):
        assert detect_reference_numbers(query) == expected

    def test_the_spaced_form_still_works(self):
        assert detect_reference_numbers("Ordinance No. 2024-08") == ["2024-08"]

    def test_a_hyphenated_non_reference_is_still_rejected(self):
        assert detect_reference_numbers("the meeting on 12-30") == []
