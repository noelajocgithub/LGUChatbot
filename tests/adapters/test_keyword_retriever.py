"""Keyword-retriever behaviour beyond the shared contract (§8.2).

The contract suite proves it behaves like every other retriever. These prove the
things only *this* retriever does: English stemming, Filipino tokens surviving
intact, exact reference matching, the trigram fallback, and unaccent.
"""

from __future__ import annotations

from datetime import date

import pytest

from app.adapters.postgres import models as db
from app.adapters.postgres.keyword_retriever import PgKeywordRetriever, PgReferenceRetriever
from app.ports.retriever import RetrievalQuery

AS_OF = date(2026, 3, 1)

DOCS = [
    (
        "6815-2023",
        "ordinance",
        "Section 12. FEES. The City issues business permits to food establishments "
        "operating within Poblacion district.",
    ),
    (
        "7096-2024",
        "ordinance",
        "Ang kabataan ng lungsod ay may karapatan sa edukasyon at kalusugan. "
        "Ang Sangguniang Kabataan ay mangangasiwa sa mga programa.",
    ),
    (
        "7223-2025",
        "ordinance",
        "Barangay Bacsanova shall maintain the drainage easement along the "
        "national highway at all times.",
    ),
    (
        "3623-2010",
        "ordinance",
        "Sanitation inspections shall be conducted quarterly by the City Health "
        "Office in every barangay.",
    ),
]


@pytest.fixture
def corpus(db_session):
    for ref, doc_type, body in DOCS:
        document = db.Document(
            title=f"Ordinance {ref}",
            source_filename=f"{ref}.json",
            content_hash=f"kw-{ref}",
            mime_type="application/json",
            doc_type=doc_type,
            status="active",
            reference_no=ref,
            metadata_source="pipeline",
            raw_text=body,
        )
        db_session.add(document)
        db_session.flush()
        section = db.Section(
            document_id=document.id,
            heading="Section 1",
            heading_path="Section 1",
            ordinal=0,
            depth=0,
            char_start=0,
            char_end=len(body),
            text=body,
        )
        db_session.add(section)
        db_session.flush()
        db_session.add(
            db.Chunk(
                document_id=document.id,
                section_id=section.id,
                ordinal=0,
                text=body,
                token_count=len(body.split()),
                char_start=0,
                char_end=len(body),
                embed_model="test",
            )
        )
    db_session.flush()


def query(text: str, **kwargs) -> RetrievalQuery:
    return RetrievalQuery(
        text=text,
        embedding=None,
        terms=kwargs.pop("terms", []),
        as_of=kwargs.pop("as_of", AS_OF),
        **kwargs,
    )


def refs(result) -> list[str]:
    return [c.metadata["reference_no"] for c in result.candidates]


class TestEnglishStemming:
    def test_a_stemmed_form_matches(self, db_session, corpus):
        """ "permit" must find "permits" — that is what the english config is for."""
        result = PgKeywordRetriever(db_session).retrieve(query("permit"), 10)
        assert "6815-2023" in refs(result)

    def test_the_inflected_form_matches_too(self, db_session, corpus):
        result = PgKeywordRetriever(db_session).retrieve(query("permits"), 10)
        assert "6815-2023" in refs(result)

    def test_inspection_and_inspections_are_the_same_lexeme(self, db_session, corpus):
        result = PgKeywordRetriever(db_session).retrieve(query("inspection"), 10)
        assert "3623-2010" in refs(result)


class TestFilipinoTokens:
    @pytest.mark.parametrize("term", ["kabataan", "lungsod", "karapatan", "Sangguniang"])
    def test_filipino_terms_survive_the_simple_config(self, db_session, corpus, term):
        """§8.1: `simple` matches them exactly rather than mangling them.

        An English stemmer would reduce these to lexemes that either collide
        with unrelated English words or match nothing at all.
        """
        result = PgKeywordRetriever(db_session).retrieve(query(term), 10)
        assert "7096-2024" in refs(result), f"{term!r} did not match"

    def test_a_filipino_query_does_not_pull_in_english_documents(self, db_session, corpus):
        result = PgKeywordRetriever(db_session).retrieve(query("kabataan"), 10)
        assert refs(result) == ["7096-2024"]

    def test_a_mixed_language_query_finds_both(self, db_session, corpus):
        result = PgKeywordRetriever(db_session).retrieve(
            query("", terms=["kabataan", "permits"]), 10
        )
        assert {"7096-2024", "6815-2023"} <= set(refs(result))


class TestUnaccent:
    def test_an_accented_query_matches_the_unaccented_text(self, db_session, corpus):
        """A user should not have to guess how the clerk typed it."""
        result = PgKeywordRetriever(db_session).retrieve(query("Población"), 10)
        assert "6815-2023" in refs(result)

    def test_the_unaccented_query_also_matches(self, db_session, corpus):
        result = PgKeywordRetriever(db_session).retrieve(query("Poblacion"), 10)
        assert "6815-2023" in refs(result)


class TestTrigramFallback:
    def test_a_misspelling_is_still_found(self, db_session, corpus):
        """LGU documents carry typos and inconsistent place-name spellings."""
        retriever = PgKeywordRetriever(db_session)
        result = retriever.retrieve(query("Baksanova drainage easement"), 10)
        assert "7223-2025" in refs(result)

    def test_the_fallback_is_labelled_in_the_metadata(self, db_session, corpus):
        retriever = PgKeywordRetriever(db_session)
        result = retriever.retrieve(query("Baksanova"), 10)
        matched = [c for c in result.candidates if c.metadata["match"] == "trigram"]
        assert matched, "no trigram match was recorded"
        assert matched[0].metadata["similarity"] > 0

    def test_a_fuzzy_match_never_outranks_a_real_lexeme_hit(self, db_session, corpus):
        retriever = PgKeywordRetriever(db_session)
        result = retriever.retrieve(query("sanitation barangay"), 10)
        assert result.candidates[0].metadata["match"] == "fts"

    def test_the_fallback_does_not_run_when_full_text_suffices(self, db_session, corpus):
        retriever = PgKeywordRetriever(db_session, trigram_threshold=0)
        result = retriever.retrieve(query("barangay"), 10)
        assert all(c.metadata["match"] == "fts" for c in result.candidates)


class TestReferenceRetriever:
    def test_an_exact_reference_returns_that_document(self, db_session, corpus):
        result = PgReferenceRetriever(db_session).retrieve(
            query("what does Ordinance No. 6815-2023 say"), 10
        )
        assert refs(result) == ["6815-2023"]

    @pytest.mark.parametrize(
        "phrasing",
        [
            "Ordinance No. 6815-2023",
            "Ord. 6815-2023",
            "ORDINANCE NUMBER 6815-2023",
            "SP Ordinance No. 6815-2023",
            "tell me about 6815-2023",
        ],
    )
    def test_every_phrasing_finds_it(self, db_session, corpus, phrasing):
        result = PgReferenceRetriever(db_session).retrieve(query(phrasing), 10)
        assert "6815-2023" in refs(result)

    def test_a_query_with_no_reference_returns_nothing(self, db_session, corpus):
        """It is a targeted lookup, not a general retriever."""
        result = PgReferenceRetriever(db_session).retrieve(query("business permit fee"), 10)
        assert result.candidates == []

    def test_several_references_return_several_documents(self, db_session, corpus):
        result = PgReferenceRetriever(db_session).retrieve(
            query("compare Ordinance No. 6815-2023 with Ord. 3623-2010"), 10
        )
        assert set(refs(result)) == {"6815-2023", "3623-2010"}

    def test_an_explicit_filter_reference_is_honoured(self, db_session, corpus):
        result = PgReferenceRetriever(db_session).retrieve(
            query("anything", reference_no="7096-2024"), 10
        )
        assert refs(result) == ["7096-2024"]

    def test_an_unknown_reference_returns_nothing_rather_than_guessing(self, db_session, corpus):
        result = PgReferenceRetriever(db_session).retrieve(query("Ordinance No. 9999-1999"), 10)
        assert result.candidates == []


class TestRobustness:
    @pytest.mark.parametrize(
        "hostile",
        ["a & b", "!!!", "permit & | fee", "'; DROP TABLE chunks; --", "(((", "a:*"],
    )
    def test_hostile_query_text_never_raises(self, db_session, corpus, hostile):
        """Contract rule 6, exercised with input that would break a raw tsquery."""
        result = PgKeywordRetriever(db_session).retrieve(query(hostile), 10)
        assert isinstance(result.candidates, list)

    def test_the_chunks_table_survived_that(self, db_session, corpus):
        assert PgKeywordRetriever(db_session).retrieve(query("barangay"), 10).candidates

    def test_a_very_long_query_is_handled(self, db_session, corpus):
        result = PgKeywordRetriever(db_session).retrieve(query("permit " * 500), 10)
        assert isinstance(result.candidates, list)


class TestReferencePrefixTolerance:
    """Stored reference numbers carry a prefix in some corpora and not others.

    The real Butuan corpus stores `6815-2023`; the §5.6 examples use
    `ORD-2023-14`. A user types only the number in either case, so an exact
    `IN` match silently returns nothing whenever the conventions differ.
    """

    @pytest.fixture
    def prefixed(self, db_session):
        body = "Section 1. This ordinance concerns market stall rentals."
        document = db.Document(
            title="Prefixed ordinance",
            source_filename="p.json",
            content_hash="prefixed-1",
            mime_type="application/json",
            doc_type="ordinance",
            status="active",
            reference_no="ORD-2024-08",
            metadata_source="pipeline",
            raw_text=body,
        )
        db_session.add(document)
        db_session.flush()
        section = db.Section(
            document_id=document.id,
            heading="S1",
            heading_path="S1",
            ordinal=0,
            depth=0,
            char_start=0,
            char_end=len(body),
            text=body,
        )
        db_session.add(section)
        db_session.flush()
        db_session.add(
            db.Chunk(
                document_id=document.id,
                section_id=section.id,
                ordinal=0,
                text=body,
                token_count=9,
                char_start=0,
                char_end=len(body),
                embed_model="test",
            )
        )
        db_session.flush()
        return document

    def test_a_bare_number_finds_a_prefixed_reference(self, db_session, prefixed):
        result = PgReferenceRetriever(db_session).retrieve(
            query("what does Ordinance No. 2024-08 say"), 10
        )
        assert refs(result) == ["ORD-2024-08"]

    def test_the_full_prefixed_form_also_works(self, db_session, prefixed):
        result = PgReferenceRetriever(db_session).retrieve(query("ORD-2024-08"), 10)
        assert refs(result) == ["ORD-2024-08"]

    def test_an_unprefixed_corpus_still_matches_exactly(self, db_session, corpus):
        result = PgReferenceRetriever(db_session).retrieve(query("Ordinance No. 6815-2023"), 10)
        assert refs(result) == ["6815-2023"]

    def test_a_partial_number_does_not_match_a_different_ordinance(self, db_session, prefixed):
        result = PgReferenceRetriever(db_session).retrieve(query("Ordinance No. 9999-99"), 10)
        assert result.candidates == []
