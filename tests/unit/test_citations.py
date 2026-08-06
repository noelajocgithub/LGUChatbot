"""The citation guard (§7.8) — the primary defence against hallucinated citations."""

from __future__ import annotations

import pytest

from app.core.assembly import assemble, render_sources
from app.core.citations import (
    Claim,
    DropReason,
    grounding_text,
    guard,
    is_non_answer,
    no_answer_response,
    parse_claims,
    shares_ngram,
)
from app.ports.retriever import Candidate

FEE_TEXT = (
    "Section 12. FEES. The business permit fee for a new establishment shall be "
    "five hundred pesos (P500.00) payable upon application to the Business "
    "Permits and Licensing Office."
)
GARBAGE_TEXT = (
    "Section 30. COLLECTION. Residual waste shall be collected every Tuesday and "
    "Friday in all barangays of the city."
)


def context_with(*texts: str):
    return assemble(
        [
            Candidate(
                source_kind="chunk",
                text=text,
                score=1.0,
                rank=index,
                chunk_id=index,
                document_id=1,
                metadata={"reference_no": f"680{index}-2023", "status": "active"},
            )
            for index, text in enumerate(texts, 1)
        ]
    )


class TestSharesNgram:
    def test_a_verbatim_quote_shares_an_ngram(self):
        assert shares_ngram("The business permit fee for a new establishment", FEE_TEXT)

    def test_a_legitimate_paraphrase_sharing_a_span_survives(self):
        assert shares_ngram(
            "According to the ordinance, the business permit fee for a new establishment is P500.",
            FEE_TEXT,
        )

    def test_unrelated_text_shares_nothing(self):
        assert not shares_ngram("The mayor was elected in 2022 by a wide margin.", FEE_TEXT)

    def test_a_short_claim_requires_every_word_present(self):
        assert shares_ngram("permit fee", FEE_TEXT)
        assert not shares_ngram("helicopter landing", FEE_TEXT)


class TestGuard:
    def test_a_valid_claim_survives(self):
        context = context_with(FEE_TEXT)
        result = guard(
            [Claim("The business permit fee for a new establishment is P500.", ["S1"])], context
        )
        assert len(result.kept) == 1
        assert not result.dropped

    def test_a_claim_with_no_sources_is_dropped(self):
        result = guard([Claim("The fee is five hundred pesos.", [])], context_with(FEE_TEXT))
        assert result.dropped[0].reason is DropReason.NO_SOURCES

    def test_a_claim_citing_an_absent_id_is_dropped(self):
        """S9 when only S1–S3 exist. The most common hallucination."""
        context = context_with(FEE_TEXT, GARBAGE_TEXT)
        result = guard(
            [Claim("The business permit fee for a new establishment is P500.", ["S9"])], context
        )
        assert result.dropped[0].reason is DropReason.UNKNOWN_SOURCE
        assert "S9" in result.dropped[0].detail

    def test_a_claim_sharing_nothing_with_its_source_is_dropped(self):
        context = context_with(FEE_TEXT)
        result = guard([Claim("The city operates a fleet of eleven fire trucks.", ["S1"])], context)
        assert result.dropped[0].reason is DropReason.NO_TEXT_OVERLAP

    def test_a_claim_matching_the_second_of_two_sources_survives(self):
        context = context_with(FEE_TEXT, GARBAGE_TEXT)
        result = guard(
            [Claim("Residual waste shall be collected every Tuesday and Friday.", ["S1", "S2"])],
            context,
        )
        assert len(result.kept) == 1

    def test_an_empty_claim_is_dropped(self):
        result = guard([Claim("   ", ["S1"])], context_with(FEE_TEXT))
        assert result.dropped[0].reason is DropReason.EMPTY_TEXT

    def test_mixed_claims_are_partitioned(self):
        context = context_with(FEE_TEXT)
        result = guard(
            [
                Claim("The business permit fee for a new establishment is P500.", ["S1"]),
                Claim("The mayor personally approves each permit.", ["S1"]),
            ],
            context,
        )
        assert len(result.kept) == 1 and len(result.dropped) == 1

    def test_drop_rate_is_reported_for_tuning(self):
        context = context_with(FEE_TEXT)
        result = guard(
            [
                Claim("The business permit fee for a new establishment is P500.", ["S1"]),
                Claim("Unrelated invention about helicopters.", ["S1"]),
            ],
            context,
        )
        assert result.drop_rate == pytest.approx(0.5)

    def test_all_dropped_is_detected(self):
        result = guard([Claim("Invented entirely.", ["S9"])], context_with(FEE_TEXT))
        assert result.all_dropped

    def test_answer_text_joins_surviving_claims(self):
        context = context_with(FEE_TEXT, GARBAGE_TEXT)
        result = guard(
            [
                Claim("The business permit fee for a new establishment is P500.", ["S1"]),
                Claim("Residual waste shall be collected every Tuesday and Friday.", ["S2"]),
            ],
            context,
        )
        assert "P500" in result.answer_text()
        assert "Tuesday" in result.answer_text()


CATALOG_ROW = {
    "service_name": "New Business Permit",
    "office": "Business Permits and Licensing Office",
    "processing_time": "3 working days",
    "requirements": "DTI or SEC registration; Barangay clearance; Lease contract or land title",
    "category": "Business",
    "requires_fee": "true",
}


def catalog_context(data: dict | None = None):
    """A context whose only source is a catalog row, labelled C1."""
    row = CATALOG_ROW if data is None else data
    return assemble(
        [
            Candidate(
                source_kind="catalog",
                text=" ".join(str(v) for v in row.values()),
                score=1.0,
                rank=1,
                catalog_row_id=1,
                metadata={"data": row, "dataset": "Citizen's Charter"},
            )
        ]
    )


#: The observed case, verbatim. The body opens on the Local Government Code and
#: never names the subject; the *title* is what answers "what does it cover".
MEAT_TITLE = "AN ORDINANCE ADOPTING THE MEAT INSPECTION CODE OF BUTUAN CITY, AND FOR OTHER PURPOSES"
MEAT_BODY = (
    "EXPLANATORY NOTE WHEREAS, Section 16 of Republic Act (R. A.) No. 7160, otherwise "
    'known as the "Local Government Code of 1991" mandates all local government units '
    "(LGUs) to promote the general welfare of their inhabitants, provide basic services "
    "for their constituents, and enact ordinances which shall ensure the effective and "
    "efficient delivery of such services;"
)


def titled_context(*, title: str = MEAT_TITLE, body: str = MEAT_BODY, heading: str | None = None):
    return assemble(
        [
            Candidate(
                source_kind="chunk",
                text=body,
                score=1.0,
                rank=1,
                chunk_id=1,
                document_id=1,
                metadata={
                    "title": title,
                    "reference_no": "6815-2023",
                    "status": "active",
                    "heading_path": heading,
                },
            )
        ]
    )


class TestTheGuardReadsWhatTheGeneratorWasShown:
    """A source is the *block* the model receives, not the chunk body alone.

    The guard used to ground against ``source.text`` while ``render_sources``
    hands the model a header first: label, ordinance number, title, status and
    effective date, heading path. Any claim resting on the header was therefore
    unfalsifiable — dropped not for lacking support but because the guard could
    not see its support.

    Observed on "what does ordinance 6815-2023 cover": the model answered from
    the title, correctly, and was told nothing had been found.
    """

    def test_the_guard_and_the_generator_agree_on_where_a_source_ends(self):
        """The invariant. Add a field to the rendered block and the guard follows.

        This is the test that actually prevents the bug returning: the case
        below only covers the title, but the defect was structural — two
        functions disagreeing about what a source is.
        """
        context = titled_context(heading="ARTICLE I > Section 1")
        rendered = render_sources(context)
        for source in context.sources:
            assert grounding_text(source) in rendered

    def test_a_claim_drawn_from_the_title_survives(self):
        """The verbatim observed drop."""
        result = guard(
            [
                Claim(
                    "Ordinance No. 6815-2023 covers the Meat Inspection Code of Butuan City.",
                    ["S1"],
                )
            ],
            titled_context(),
        )
        assert result.kept, [(d.text, d.reason) for d in result.dropped]

    def test_the_same_claim_is_dropped_when_the_title_is_absent(self):
        """Proof the title is doing the work, not some incidental body overlap."""
        result = guard(
            [
                Claim(
                    "Ordinance No. 6815-2023 covers the Meat Inspection Code of Butuan City.",
                    ["S1"],
                )
            ],
            titled_context(title="AN ORDINANCE APPROPRIATING FUNDS FOR STREET LIGHTING"),
        )
        assert result.dropped[0].reason is DropReason.NO_TEXT_OVERLAP

    def test_a_claim_drawn_from_the_heading_path_survives(self):
        context = titled_context(
            heading="TITLE III > CHAPTER II > ARTICLE G BARANGAY CLEARANCE FEE"
        )
        result = guard(
            [Claim("This appears under Chapter II, Article G Barangay Clearance Fee.", ["S1"])],
            context,
        )
        assert result.kept, [(d.text, d.reason) for d in result.dropped]

    def test_a_hallucinated_figure_is_still_dropped(self):
        """The widening must not buy back the hallucinations already caught.

        Nothing in title, header or body states a fee, so the invented amount
        has nothing to anchor to — exactly as before.
        """
        result = guard(
            [Claim("The fee for a meat inspection permit is PHP 1,000.00.", ["S1"])],
            titled_context(),
        )
        assert result.dropped[0].reason is DropReason.NO_TEXT_OVERLAP

    def test_an_unrelated_claim_is_still_dropped(self):
        result = guard(
            [Claim("The city operates fourteen fire trucks across nine stations.", ["S1"])],
            titled_context(),
        )
        assert result.dropped[0].reason is DropReason.NO_TEXT_OVERLAP


#: The row behind the observed fabrication. It records that a fee exists and
#: never records an amount — there is no column an amount could have come from.
SANITARY_ROW = {
    "service_name": "Sanitary Permit",
    "office": "City Health Office",
    "category": "Health",
    "description": "Health and sanitation clearance for food-handling establishments.",
    "requirements": "Health certificates of all food handlers; Water potability test result",
    "requires_fee": "yes",
    "service_code": "SVC-003",
    "processing_time": "5 working days",
    "legal_basis": "7095-2024",
    "valid_from": "2024-04-10",
}


class TestACatalogClaimMayNotInventAFigure:
    """Quoting a field is necessary, not sufficient — the quote is usually the name.

    ``quotes_a_field`` grounds a claim that reproduces any field value of two
    words or more. A row's *name* is almost always two words, and every claim
    about a service names it, so the check degenerated to "is this claim on
    topic" for anything the row does not otherwise constrain.

    Found live, not by reading: asked the sanitary permit fee, the model
    answered "PHP 5,000.00", the guard kept it, and the row holds no amount at
    all. That is the worst output this system can produce — a resident arrives
    at City Hall with a number nobody wrote down.
    """

    def test_the_observed_fabrication_is_dropped(self):
        result = guard(
            [Claim("The fee for a sanitary permit is PHP 5,000.00.", ["C1"])],
            catalog_context(SANITARY_ROW),
        )
        assert result.dropped[0].reason is DropReason.NO_TEXT_OVERLAP

    def test_naming_the_service_no_longer_carries_an_invented_amount(self):
        """The earlier figure, from the pass before. Same hole, different number."""
        result = guard(
            [Claim("The fee for a sanitary permit is PHP 1,000.00.", ["C1"])],
            catalog_context(SANITARY_ROW),
        )
        assert result.dropped[0].reason is DropReason.NO_TEXT_OVERLAP

    def test_a_figure_the_row_does_record_survives(self):
        result = guard(
            [
                Claim(
                    "A sanitary permit is issued by the City Health Office in 5 working days.",
                    ["C1"],
                )
            ],
            catalog_context(SANITARY_ROW),
        )
        assert result.kept, [(d.text, d.reason) for d in result.dropped]

    def test_the_real_multi_field_answer_still_survives(self):
        """The live answer to "how do I apply for a business permit", verbatim."""
        claim = (
            "You can apply for a new business permit at the Business Permits and Licensing "
            "Office within 3 working days, requiring DTI or SEC registration, Barangay "
            "clearance, Lease contract or land title, and Fire safety inspection certificate."
        )
        result = guard([Claim(claim, ["C1"])], catalog_context())
        assert result.kept, [(d.text, d.reason) for d in result.dropped]

    def test_a_thousands_separator_does_not_disguise_a_figure(self):
        """ "5,000.00" and "5000" are the same number and must compare equal."""
        row = {**SANITARY_ROW, "fee": "PHP 5000"}
        kept = guard(
            [Claim("The sanitary permit fee is PHP 5,000.00.", ["C1"])], catalog_context(row)
        )
        assert kept.kept, [(d.text, d.reason) for d in kept.dropped]

    def test_a_claim_stating_no_figure_is_unaffected(self):
        result = guard(
            [Claim("A sanitary permit is issued by the City Health Office.", ["C1"])],
            catalog_context(SANITARY_ROW),
        )
        assert result.kept, [(d.text, d.reason) for d in result.dropped]

    def test_prose_sources_keep_their_own_rule(self):
        """An ordinance writes "five hundred pesos (P500.00)"; "P500" is a quote.

        Requiring digit-for-digit agreement against prose would drop honest
        answers to buy protection the n-gram rule already provides.
        """
        result = guard(
            [Claim("The business permit fee for a new establishment is P500.", ["S1"])],
            context_with(FEE_TEXT),
        )
        assert result.kept


class TestGroundingACatalogClaim:
    """The n-gram rule assumes prose; a catalog row is a bag of short values.

    A correct sentence quoting two fields shares no 6-word run with their
    concatenation, so the guard dropped exactly the answer it should have kept
    and the user was told the city offers no such service.
    """

    #: The real dropped claim, verbatim.
    OBSERVED = (
        "You can also obtain a mayor's permit for your newly registered business "
        "through the Business Permits and Licensing Office within 3 working days."
    )

    def test_the_observed_claim_is_kept(self):
        result = guard([Claim(self.OBSERVED, ["C1"])], catalog_context())
        assert result.kept, [(d.reason, d.detail) for d in result.dropped]
        assert not result.dropped

    def test_quoting_a_single_field_is_enough(self):
        claim = Claim("Apply at the Business Permits and Licensing Office.", ["C1"])
        assert guard([claim], catalog_context()).kept

    def test_an_entry_from_a_multi_valued_field_grounds_a_claim(self):
        # `requirements` is one stored string; each entry has to stand alone.
        claim = Claim("You will need a barangay clearance to apply.", ["C1"])
        assert guard([claim], catalog_context()).kept

    def test_a_claim_quoting_nothing_from_the_row_is_still_dropped(self):
        """The relaxation must not become a licence to invent."""
        claim = Claim("The permit costs two thousand pesos and takes a year.", ["C1"])
        result = guard([claim], catalog_context())
        assert not result.kept
        assert result.dropped[0].reason is DropReason.NO_TEXT_OVERLAP

    def test_a_one_word_value_does_not_ground_a_claim(self):
        """ "Business" is in half the corpus; quoting it proves nothing."""
        claim = Claim("This is a Business matter for the city.", ["C1"])
        assert not guard([claim], catalog_context()).kept

    def test_a_boolean_flag_does_not_ground_a_claim(self):
        claim = Claim("The answer is true.", ["C1"])
        assert not guard([claim], catalog_context()).kept

    def test_prose_sources_are_unaffected(self):
        """The ordinance path keeps the strict rule."""
        claim = Claim("The fee is one million pesos payable to the treasurer.", ["S1"])
        result = guard([claim], context_with(FEE_TEXT))
        assert not result.kept
        assert result.dropped[0].reason is DropReason.NO_TEXT_OVERLAP


class TestTheNoAnswerNamesTheServicesItFound:
    """ "I could not find an answer" beside a rendered card reads as broken.

    And it understates what is known: the service exists and the card lists its
    office and requirements, even when the specific figure asked for is recorded
    nowhere. Observed on "what is the fee for a sanitary permit" — the Citizen's
    Charter records `requires_fee: yes` with no amount, and no ordinance states
    one, so the honest answer is a gap, not a silence.
    """

    def test_a_matched_service_is_named(self):
        response = no_answer_response(catalog_context(), lgu_name="City of Butuan")
        assert "New Business Permit" in response
        assert "card" in response

    def test_documents_are_still_listed(self):
        response = no_answer_response(context_with(FEE_TEXT), lgu_name="City of Butuan")
        assert "closest documents" in response

    def test_a_service_and_a_document_are_both_reported(self):
        context = assemble(
            [
                Candidate(
                    source_kind="chunk",
                    text=FEE_TEXT,
                    score=1.0,
                    rank=1,
                    chunk_id=1,
                    document_id=1,
                    metadata={"reference_no": "6815-2023", "status": "active"},
                ),
                Candidate(
                    source_kind="catalog",
                    text=" ".join(CATALOG_ROW.values()),
                    score=0.9,
                    rank=2,
                    catalog_row_id=1,
                    metadata={"data": CATALOG_ROW, "dataset": "Citizen's Charter"},
                ),
            ]
        )
        response = no_answer_response(context, lgu_name="City of Butuan")
        assert "New Business Permit" in response
        assert "6815-2023" in response

    def test_a_service_is_never_listed_as_a_document(self):
        """The two source classes stay distinct even in the failure message."""
        response = no_answer_response(catalog_context(), lgu_name="City of Butuan")
        assert "closest documents" not in response

    def test_nothing_retrieved_still_says_something(self):
        response = no_answer_response(context_with(), lgu_name="City of Butuan")
        assert "Nothing in the index" in response
        assert "City of Butuan" in response


class TestNonAnswers:
    @pytest.mark.parametrize(
        "text",
        [
            "The provided sources do not contain information about that.",
            "I could not find an answer in the indexed documents.",
            "Nothing in the provided ordinances addresses parking permits.",
        ],
    )
    def test_recognised_as_non_answers(self, text):
        assert is_non_answer(text)

    def test_a_stated_non_answer_survives_without_sources(self):
        """The system prompt asks for exactly this; the guard must not punish it."""
        result = guard(
            [Claim("The sources do not contain that information.", [])], context_with(FEE_TEXT)
        )
        assert len(result.kept) == 1

    def test_a_stated_non_answer_is_exempt_from_overlap(self):
        result = guard(
            [Claim("The sources do not contain that information.", ["S1"])], context_with(FEE_TEXT)
        )
        assert len(result.kept) == 1

    def test_a_factual_claim_is_not_treated_as_a_non_answer(self):
        assert not is_non_answer("The business permit fee is five hundred pesos.")


class TestNoAnswerResponse:
    def test_it_names_the_lgu_and_is_never_empty(self):
        response = no_answer_response(context_with(FEE_TEXT), lgu_name="City of Butuan")
        assert "City of Butuan" in response
        assert response.strip()

    def test_it_lists_what_was_retrieved(self):
        """So the operator can see what happened (§7.8)."""
        response = no_answer_response(context_with(FEE_TEXT), lgu_name="City of Butuan")
        assert "6801-2023" in response

    def test_an_empty_context_says_nothing_matched(self):
        response = no_answer_response(assemble([]), lgu_name="City of Butuan")
        assert "Nothing in the index matched" in response


class TestParseClaims:
    def test_the_documented_shape(self):
        claims = parse_claims({"claims": [{"text": "The fee is P500.", "sources": ["S1", "S3"]}]})
        assert claims[0].text == "The fee is P500."
        assert claims[0].sources == ["S1", "S3"]

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            (["[S1]"], ["S1"]),
            (["s1"], ["S1"]),
            ([1], ["S1"]),
            (["C2"], ["C2"]),
            ([" S1 "], ["S1"]),
        ],
    )
    def test_source_label_shapes_are_normalised(self, raw, expected):
        """Local models are inconsistent; the guard must not inherit the mess."""
        assert parse_claims({"claims": [{"text": "x", "sources": raw}]})[0].sources == expected

    def test_unparseable_source_labels_are_discarded(self):
        claims = parse_claims({"claims": [{"text": "x", "sources": ["banana", None]}]})
        assert claims[0].sources == []

    @pytest.mark.parametrize("payload", [None, [], "text", {}, {"claims": "not a list"}])
    def test_malformed_payloads_yield_no_claims(self, payload):
        assert parse_claims(payload) == []

    def test_entries_without_text_are_skipped(self):
        assert parse_claims({"claims": [{"sources": ["S1"]}, {"text": "ok"}]}) == [Claim("ok", [])]
