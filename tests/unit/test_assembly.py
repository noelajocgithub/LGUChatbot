"""Context assembly (§7.7). Hand-built candidate lists, no database, no models."""

from __future__ import annotations

import pytest

from app.core.assembly import (
    SectionView,
    assemble,
    jaccard,
    ngrams,
    normalize_text,
    render_sources,
)
from app.ports.retriever import Candidate

WHEREAS = (
    "WHEREAS, Section 16 of Republic Act No. 7160, otherwise known as the Local "
    "Government Code of 1991, mandates all local government units to promote the "
    "general welfare of their inhabitants and provide basic services."
)


def candidate(
    chunk_id: int,
    text: str = "The business permit fee is five hundred pesos.",
    *,
    rank: int = 1,
    section_id: int | None = None,
    **metadata,
) -> Candidate:
    return Candidate(
        source_kind=metadata.pop("source_kind", "chunk"),
        text=text,
        score=1.0 / rank,
        rank=rank,
        chunk_id=chunk_id,
        document_id=metadata.pop("document_id", 1),
        section_id=section_id,
        metadata=metadata,
    )


class TestNormalisation:
    def test_case_and_punctuation_are_folded(self):
        assert normalize_text("Section 1. TITLE!") == "section 1 title"

    def test_ngrams_of_short_text_are_the_whole_string(self):
        assert ngrams("two words", n=5) == {"two words"}

    def test_empty_text_has_no_ngrams(self):
        assert ngrams("") == set()

    def test_identical_text_is_fully_similar(self):
        assert jaccard(WHEREAS, WHEREAS) == 1.0

    def test_unrelated_text_is_dissimilar(self):
        assert jaccard(WHEREAS, "Garbage collection happens on Tuesdays.") < 0.1

    def test_one_empty_side_is_dissimilar(self):
        assert jaccard(WHEREAS, "") == 0.0


class TestParentExpansion:
    def test_a_small_section_replaces_its_chunk(self):
        sections = {5: SectionView(5, "The full section text.", token_count=100)}
        context = assemble([candidate(1, section_id=5)], sections=sections)
        assert context.sources[0].text == "The full section text."
        assert context.sources[0].expanded_to_parent is True

    def test_an_oversized_section_keeps_the_chunk(self):
        sections = {5: SectionView(5, "Enormous section.", token_count=99_999)}
        context = assemble(
            [candidate(1, "chunk text", section_id=5)],
            sections=sections,
            parent_max_tokens=1200,
        )
        assert context.sources[0].expanded_to_parent is False
        assert "chunk text" in context.sources[0].text

    def test_neighbours_pad_an_unexpanded_chunk(self):
        sections = {5: SectionView(5, "huge", token_count=99_999)}
        context = assemble(
            [candidate(1, "middle", section_id=5)],
            sections=sections,
            neighbours={1: ["before", "after"]},
        )
        assert context.sources[0].text == "before\nmiddle\nafter"

    def test_a_chunk_with_no_section_is_used_as_is(self):
        context = assemble([candidate(1, "orphan chunk")])
        assert context.sources[0].text == "orphan chunk"


class TestDedupe:
    def test_two_chunks_from_one_section_collapse_to_one_source(self):
        sections = {5: SectionView(5, "Shared parent text.", token_count=50)}
        context = assemble(
            [candidate(1, section_id=5, rank=1), candidate(2, section_id=5, rank=2)],
            sections=sections,
        )
        assert len(context.sources) == 1
        assert context.deduped

    def test_near_duplicate_boilerplate_is_dropped(self):
        """LGU ordinances repeat WHEREAS clauses constantly (§7.7)."""
        context = assemble(
            [candidate(1, WHEREAS, rank=1), candidate(2, WHEREAS + " Furthermore.", rank=2)]
        )
        assert len(context.sources) == 1
        assert any("near-duplicate" in note for note in context.deduped)

    def test_genuinely_different_text_is_kept(self):
        context = assemble(
            [
                candidate(1, "The business permit fee is five hundred pesos.", rank=1),
                candidate(2, "Garbage is collected every Tuesday in Barangay Ampayon.", rank=2),
            ]
        )
        assert len(context.sources) == 2

    def test_the_threshold_is_configurable(self):
        pair = [candidate(1, WHEREAS, rank=1), candidate(2, WHEREAS + " Extra.", rank=2)]
        assert len(assemble(pair, jaccard_threshold=0.99).sources) == 2
        assert len(assemble(pair, jaccard_threshold=0.5).sources) == 1


class TestBudget:
    def test_everything_fits_under_a_generous_budget(self):
        context = assemble([candidate(i, f"unique text {i}", rank=i) for i in range(1, 4)])
        assert len(context.sources) == 3
        assert not context.dropped_for_budget

    def test_lowest_ranked_are_dropped_first(self):
        candidates = [
            candidate(i, f"distinct sentence number {i} here", rank=i) for i in range(1, 6)
        ]
        context = assemble(candidates, budget_tokens=12)
        assert context.sources
        assert context.dropped_for_budget

    def test_drops_are_recorded_in_the_notes(self):
        candidates = [
            candidate(i, f"distinct sentence number {i} here", rank=i) for i in range(1, 6)
        ]
        context = assemble(candidates, budget_tokens=12)
        assert any("dropped for budget" in note for note in context.notes)

    def test_total_tokens_is_tracked(self):
        context = assemble([candidate(1, "one two three four five")])
        assert context.total_tokens > 0


class TestStamping:
    def test_labels_are_sequential_from_s1(self):
        context = assemble([candidate(i, f"text {i}", rank=i) for i in range(1, 4)])
        assert [s.label for s in context.sources] == ["S1", "S2", "S3"]

    def test_catalog_rows_get_c_labels(self):
        row = Candidate(
            source_kind="catalog",
            text="Business permit, 500 pesos",
            score=1.0,
            rank=1,
            catalog_row_id=7,
        )
        assert assemble([row]).sources[0].label == "C1"

    def test_metadata_is_carried_onto_the_source(self):
        context = assemble(
            [
                candidate(
                    1,
                    reference_no="6815-2023",
                    title="Meat Inspection Code",
                    status="active",
                    effective_date="2023-02-03",
                    heading_path="CHAPTER I > Section 1",
                )
            ]
        )
        source = context.sources[0]
        assert source.reference_no == "6815-2023"
        assert source.status == "active"
        assert source.heading_path == "CHAPTER I > Section 1"

    @pytest.mark.parametrize("status", ["superseded", "expired", "repealed"])
    def test_lapsed_sources_are_flagged(self, status):
        """They must reach both the generator and the UI (§7.7 step 6)."""
        context = assemble([candidate(1, status=status)])
        assert context.sources[0].is_lapsed
        assert context.has_lapsed_sources
        assert any("superseded or expired" in note for note in context.notes)

    def test_active_sources_are_not_flagged(self):
        assert not assemble([candidate(1, status="active")]).has_lapsed_sources


class TestRenderSources:
    def test_each_source_is_stamped_with_its_label(self):
        context = assemble([candidate(1, "Body text.", reference_no="6815-2023")])
        rendered = render_sources(context)
        assert "[S1]" in rendered
        assert "Ordinance No. 6815-2023" in rendered
        assert "Body text." in rendered

    def test_status_is_visible_to_the_generator(self):
        """It is asked to say when a source is superseded; it must be able to see it."""
        context = assemble([candidate(1, status="superseded", effective_date="2022-01-01")])
        assert "status: superseded" in render_sources(context)

    def test_empty_context_renders_empty(self):
        assert render_sources(assemble([])) == ""


class TestApproximateEffectiveDate:
    """DECISIONS 2026-08-04-06: the caveat must survive to the provenance rail.

    11 of 19 corpus documents have a publication-anchored effectivity clause
    with no stated publication date, so their effective_date is the *earliest
    possible* one. Presenting that as exact is the confident wrongness this
    system exists to prevent — these tests are why the flag is carried rather
    than dropped at assembly.
    """

    def test_the_flag_reaches_the_source_ref(self):
        context = assemble(
            [candidate(1, effective_date="2024-04-10", effective_date_is_approximate=True)]
        )
        assert context.sources[0].effective_date_is_approximate is True

    def test_an_exact_date_is_not_flagged(self):
        context = assemble(
            [candidate(1, effective_date="2023-02-03", effective_date_is_approximate=False)]
        )
        assert context.sources[0].effective_date_is_approximate is False

    def test_a_missing_flag_defaults_to_exact(self):
        context = assemble([candidate(1, effective_date="2023-02-03")])
        assert context.sources[0].effective_date_is_approximate is False

    def test_the_generator_is_told_the_date_is_not_exact(self):
        """It cannot caveat what it cannot see."""
        context = assemble(
            [
                candidate(
                    1,
                    status="active",
                    effective_date="2024-04-10",
                    effective_date_is_approximate=True,
                )
            ]
        )
        rendered = render_sources(context)
        assert "2024-04-10 or later, exact date not stated" in rendered

    def test_an_exact_date_renders_without_the_qualifier(self):
        context = assemble([candidate(1, status="active", effective_date="2023-02-03")])
        rendered = render_sources(context)
        assert "effective 2023-02-03)" in rendered
        assert "or later" not in rendered


class TestLabelsAreContiguous:
    """A gap in the source labels manufactures hallucinated citations.

    Numbering by position leaves a hole wherever a candidate was dropped for
    budget: the generator is handed "S1 S2 S3 S4 S5 S7", told those are its
    sources, and invited to cite the S6 that does not exist. The citation guard
    exists to catch invented IDs — it should not be fed them.
    """

    def test_labels_have_no_gaps_when_a_source_is_dropped(self):
        candidates = [
            candidate(1, "short one", rank=1),
            candidate(2, "an extremely long passage " * 60, rank=2),
            candidate(3, "short three", rank=3),
        ]
        context = assemble(candidates, budget_tokens=20)
        labels = [s.label for s in context.sources]
        assert labels == [f"S{i}" for i in range(1, len(labels) + 1)], labels

    def test_the_dropped_source_is_still_recorded(self):
        candidates = [
            candidate(1, "short one", rank=1),
            candidate(2, "an extremely long passage " * 60, rank=2),
            candidate(3, "short three", rank=3),
        ]
        context = assemble(candidates, budget_tokens=20)
        assert context.dropped_for_budget

    def test_no_dropped_label_collides_with_a_surviving_one(self):
        candidates = [
            candidate(1, "short one", rank=1),
            candidate(2, "an extremely long passage " * 60, rank=2),
            candidate(3, "short three", rank=3),
        ]
        context = assemble(candidates, budget_tokens=20)
        assert not (set(context.labels) & set(context.dropped_for_budget))

    def test_labels_are_contiguous_with_nothing_dropped(self):
        context = assemble([candidate(i, f"text {i}", rank=i) for i in range(1, 5)])
        assert [s.label for s in context.sources] == ["S1", "S2", "S3", "S4"]


class TestConditionalNeighbourPadding:
    """§7.7's "chunk plus one neighbour each side" is for a *fragment*.

    Applied to a chunk already at the 450-token target it tripled every source
    — 442 tokens in, 973 out — so 61% of a 6000-token context was neighbour
    text, and genuinely reranked candidates were pushed out on budget. Padding
    is now conditional and capped.
    """

    NEIGHBOURS = {1: ["before " * 200, "after " * 200]}

    def test_a_small_chunk_is_padded(self):
        context = assemble(
            [candidate(1, "tiny chunk", rank=1)],
            neighbours=self.NEIGHBOURS,
            neighbour_pad_below_tokens=250,
        )
        assert "before" in context.sources[0].text
        assert "after" in context.sources[0].text

    def test_a_full_size_chunk_is_not_padded(self):
        big = "provision text " * 300  # comfortably over the threshold
        context = assemble(
            [candidate(1, big, rank=1)],
            neighbours=self.NEIGHBOURS,
            neighbour_pad_below_tokens=250,
        )
        assert "before" not in context.sources[0].text
        assert "after" not in context.sources[0].text

    def test_padding_is_capped(self):
        """A small chunk must not inherit two full-size neighbours."""
        context = assemble(
            [candidate(1, "tiny chunk", rank=1)],
            neighbours=self.NEIGHBOURS,
            neighbour_pad_below_tokens=250,
            neighbour_max_tokens=100,
        )
        assert context.sources[0].token_count < 250

    def test_the_preceding_neighbour_keeps_its_end(self):
        """It leads into the match, so its tail is the useful part."""
        context = assemble(
            [candidate(1, "tiny", rank=1)],
            neighbours={1: ["START middle middle middle END", "after text"]},
            neighbour_pad_below_tokens=250,
            neighbour_max_tokens=4,
        )
        assert "END" in context.sources[0].text

    def test_the_following_neighbour_keeps_its_start(self):
        context = assemble(
            [candidate(1, "tiny", rank=1)],
            neighbours={1: ["before text", "START middle middle middle END"]},
            neighbour_pad_below_tokens=250,
            neighbour_max_tokens=4,
        )
        assert "START" in context.sources[0].text

    def test_a_chunk_with_no_neighbours_is_unaffected(self):
        context = assemble([candidate(1, "lonely chunk", rank=1)], neighbours={})
        assert context.sources[0].text == "lonely chunk"

    def test_not_padding_leaves_room_for_more_sources(self):
        """The point of the change: keep reranked results instead of padding."""
        candidates = [candidate(i, f"provision {i} " * 150, rank=i) for i in range(1, 7)]
        neighbours = {i: ["pad " * 200, "pad " * 200] for i in range(1, 7)}
        padded = assemble(
            candidates,
            neighbours=neighbours,
            budget_tokens=3000,
            neighbour_pad_below_tokens=100_000,  # pad everything, the old behaviour
        )
        unpadded = assemble(
            candidates,
            neighbours=neighbours,
            budget_tokens=3000,
            neighbour_pad_below_tokens=250,
        )
        assert len(unpadded.sources) > len(padded.sources)
