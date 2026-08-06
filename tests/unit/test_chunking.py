"""Chunking: structure trust, part reassembly, and the §7.2 chunk invariants."""

from __future__ import annotations

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.core.chunking import (
    ChunkingConfig,
    build_heading_path,
    build_sections,
    chunk_document,
    chunk_text,
    estimate_tokens,
    merge_split_parts,
    parse_heading,
    split_merged_heading,
    split_sentences,
)
from app.core.models import Block


def block(text: str = "Body text.", **structure) -> Block:
    base = {
        "legal_title": None,
        "chapter": None,
        "article": None,
        "section": None,
        "part": None,
        "total_parts": None,
    }
    return Block(kind="paragraph", text=text, structure={**base, **structure})


# --------------------------------------------------------------------------- #
# heading_path
# --------------------------------------------------------------------------- #


class TestHeadingPath:
    def test_canonical_three_level_path(self):
        """The exact shape specified by the operator."""
        path = build_heading_path(
            {
                "chapter": "CHAPTER I GENERAL PROVISIONS",
                "article": "ARTICLE I TITLE, CREATION, COVERAGE AND SCOPE",
                "section": "1-4",
            }
        )
        assert path == "CHAPTER I > ARTICLE I > Section 1-4"

    def test_legal_title_is_the_outermost_level(self):
        path = build_heading_path(
            {
                "legal_title": "TITLE IX. HEALTH",
                "chapter": "CHAPTER IV BUILDINGS AND HOUSING",
                "article": "ARTICLE I FOOD ESTABLISHMENTS",
                "section": "1-4",
            }
        )
        assert path == "TITLE IX > CHAPTER IV > ARTICLE I > Section 1-4"

    def test_absent_levels_are_skipped_not_padded(self):
        """52 corpus records have a chapter but no article."""
        assert (
            build_heading_path({"chapter": "CHAPTER II DEFINITIONS", "section": "1"})
            == "CHAPTER II > Section 1"
        )

    def test_article_without_chapter(self):
        """33 corpus records invert the usual nesting."""
        assert (
            build_heading_path({"article": "ARTICLE II RULES OF CONSTRUCTION", "section": "1-4"})
            == "ARTICLE II > Section 1-4"
        )

    def test_empty_structure_yields_empty_path(self):
        assert build_heading_path({}) == ""
        assert build_heading_path(dict.fromkeys(("chapter", "article", "section"))) == ""

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("CHAPTER IV BUILDINGS AND HOUSING", "CHAPTER IV"),
            ("TITLE IX. HEALTH", "TITLE IX"),
            ("TITLE ONE CHILDREN", "TITLE ONE"),  # spelled-out numeral
            ("ARTICLE I FOOD ESTABLISHMENTS", "ARTICLE I"),
            ("CHAPTER 3 SOMETHING", "CHAPTER 3"),  # arabic numeral
        ],
    )
    def test_label_extraction(self, raw, expected):
        heading = parse_heading(raw, level="chapter")
        assert heading is not None and heading.label == expected

    def test_full_name_is_retained_on_the_node(self):
        """The path is a breadcrumb; the readable name must not be lost."""
        heading = parse_heading("CHAPTER IV BUILDINGS AND HOUSING", level="chapter")
        assert heading is not None
        assert heading.name == "BUILDINGS AND HOUSING"
        assert heading.full == "CHAPTER IV BUILDINGS AND HOUSING"

    def test_merged_chapter_and_article_field_is_split(self):
        """The VLM emits 'CHAPTER XXII ARTICLE I ...' as one field."""
        outer, inner = split_merged_heading("CHAPTER XXII ARTICLE I MISCELLANEOUS")
        assert outer == "CHAPTER XXII"
        assert inner == "ARTICLE I MISCELLANEOUS"

    def test_unmerged_field_returns_no_inner(self):
        outer, inner = split_merged_heading("ARTICLE I FOOD ESTABLISHMENTS")
        assert outer == "ARTICLE I FOOD ESTABLISHMENTS" and inner is None

    def test_section_values_may_be_ranges_or_lists(self):
        assert build_heading_path({"section": "13-25"}) == "Section 13-25"
        assert build_heading_path({"section": "A.01, A.02"}) == "Section A.01, A.02"


# --------------------------------------------------------------------------- #
# Part reassembly
# --------------------------------------------------------------------------- #


class TestMergeSplitParts:
    def test_parts_of_one_section_are_rejoined(self):
        blocks = [
            block("First half.", chapter="CHAPTER I X", section="6", part=1, total_parts=2),
            block("Second half.", chapter="CHAPTER I X", section="6", part=2, total_parts=2),
        ]
        merged = merge_split_parts(blocks)
        assert len(merged) == 1
        assert merged[0].text == "First half.\n\nSecond half."
        assert merged[0].structure["merged_parts"] == 2

    def test_parts_are_ordered_by_part_number_not_file_order(self):
        blocks = [
            block("Third.", section="2", part=3, total_parts=3),
            block("First.", section="2", part=1, total_parts=3),
            block("Second.", section="2", part=2, total_parts=3),
        ]
        assert merge_split_parts(blocks)[0].text == "First.\n\nSecond.\n\nThird."

    def test_different_sections_are_not_merged_together(self):
        blocks = [
            block("A1", section="6", part=1, total_parts=2),
            block("A2", section="6", part=2, total_parts=2),
            block("B1", section="7", part=1, total_parts=2),
            block("B2", section="7", part=2, total_parts=2),
        ]
        merged = merge_split_parts(blocks)
        assert len(merged) == 2
        assert merged[0].text == "A1\n\nA2" and merged[1].text == "B1\n\nB2"

    def test_unparted_blocks_pass_through_untouched(self):
        blocks = [block("Standalone.", section="1")]
        merged = merge_split_parts(blocks)
        assert len(merged) == 1 and merged[0].text == "Standalone."
        assert "merged_parts" not in merged[0].structure

    def test_parted_and_unparted_blocks_interleave_correctly(self):
        blocks = [
            block("Intro."),
            block("P1", section="6", part=1, total_parts=2),
            block("P2", section="6", part=2, total_parts=2),
            block("Outro."),
        ]
        assert [b.text for b in merge_split_parts(blocks)] == ["Intro.", "P1\n\nP2", "Outro."]


# --------------------------------------------------------------------------- #
# Section tree
# --------------------------------------------------------------------------- #


class TestBuildSections:
    def test_ancestors_are_reused_across_sibling_sections(self):
        blocks = [
            block("First.", chapter="CHAPTER I GENERAL", article="ARTICLE I A", section="1"),
            block("Second.", chapter="CHAPTER I GENERAL", article="ARTICLE II B", section="2"),
        ]
        sections = build_sections(blocks)
        chapters = [s for s in sections if s.heading_path == "CHAPTER I"]
        assert len(chapters) == 1, "the shared chapter must be one node, not two"

    def test_leaf_carries_the_text_and_parents_do_not(self):
        sections = build_sections([block("The body.", chapter="CHAPTER I GENERAL", section="1")])
        by_path = {s.heading_path: s for s in sections}
        assert by_path["CHAPTER I"].text == ""
        assert by_path["CHAPTER I > Section 1"].text == "The body."

    def test_depth_increases_with_nesting(self):
        sections = build_sections(
            [
                block(
                    "x",
                    legal_title="TITLE I A",
                    chapter="CHAPTER I B",
                    article="ARTICLE I C",
                    section="1",
                )
            ]
        )
        assert [s.depth for s in sections] == [0, 1, 2, 3]

    def test_parent_ordinals_form_a_chain(self):
        sections = build_sections(
            [block("x", chapter="CHAPTER I B", article="ARTICLE I C", section="1")]
        )
        assert sections[0].parent_ordinal is None
        assert sections[1].parent_ordinal == sections[0].ordinal
        assert sections[2].parent_ordinal == sections[1].ordinal

    def test_front_matter_without_structure_is_kept(self):
        """14 corpus records are preamble with every structural field null."""
        sections = build_sections([block("WHEREAS, the Sanggunian resolves...")])
        assert len(sections) == 1
        assert sections[0].heading_path is None
        assert "WHEREAS" in sections[0].text

    def test_ordinals_are_contiguous(self):
        blocks = [
            block("a", chapter="CHAPTER I A", section="1"),
            block("b", chapter="CHAPTER II B", section="2"),
        ]
        sections = build_sections(blocks)
        assert [s.ordinal for s in sections] == list(range(len(sections)))


# --------------------------------------------------------------------------- #
# Chunk invariants (§7.2)
# --------------------------------------------------------------------------- #


class TestChunkInvariants:
    def test_short_section_becomes_exactly_one_chunk(self):
        chunks = chunk_text("A single short sentence.", section_ordinal=0)
        assert len(chunks) == 1

    def test_empty_and_whitespace_yield_no_chunks(self):
        assert chunk_text("", section_ordinal=0) == []
        assert chunk_text("   \n  ", section_ordinal=0) == []

    def test_char_offsets_index_into_the_parent(self):
        text = " ".join(f"Sentence number {i} of the section." for i in range(200))
        for chunk in chunk_text(text, section_ordinal=0):
            assert text[chunk.char_start : chunk.char_end] == chunk.text

    def test_no_chunk_exceeds_the_hard_maximum(self):
        text = " ".join(f"Clause {i} establishes a requirement." for i in range(400))
        cfg = ChunkingConfig(target_tokens=100, max_tokens=160, overlap_tokens=20)
        for chunk in chunk_text(text, section_ordinal=0, config=cfg):
            assert chunk.token_count <= cfg.max_tokens

    def test_legal_abbreviations_do_not_end_a_sentence(self):
        """'Ordinance Nos. 817-1990' must not be cut after 'Nos.'"""
        text = "Repealing SP Ordinance Nos. 817-1990 and 6332-2021. The next sentence follows."
        spans = split_sentences(text)
        first = text[spans[0][0] : spans[0][1]]
        assert "817-1990" in first and "6332-2021" in first

    def test_a_single_oversized_sentence_is_split_on_word_boundaries(self):
        text = "word " * 2000  # no terminal punctuation at all
        cfg = ChunkingConfig(target_tokens=100, max_tokens=160, overlap_tokens=0)
        chunks = chunk_text(text, section_ordinal=0, config=cfg)
        assert chunks and all(c.token_count <= cfg.max_tokens for c in chunks)
        assert all("wor d" not in c.text for c in chunks), "words must not be broken"

    def test_ordinals_start_at_the_requested_offset(self):
        chunks = chunk_text("One. Two. Three.", section_ordinal=7, start_ordinal=5)
        assert chunks[0].ordinal == 5
        assert all(c.section_ordinal == 7 for c in chunks)

    def test_chunking_is_deterministic(self):
        text = " ".join(f"Provision {i} applies." for i in range(300))
        first = chunk_text(text, section_ordinal=0)
        second = chunk_text(text, section_ordinal=0)
        assert [(c.char_start, c.char_end) for c in first] == [
            (c.char_start, c.char_end) for c in second
        ]

    @given(
        sentences=st.lists(
            st.text(
                alphabet=st.characters(whitelist_categories=("Ll", "Lu", "Nd", "Zs")),
                min_size=3,
                max_size=60,
            ),
            min_size=1,
            max_size=60,
        )
    )
    @settings(max_examples=60, deadline=None)
    def test_property_offsets_and_size_hold_for_arbitrary_text(self, sentences):
        text = ". ".join(s.strip() or "x" for s in sentences) + "."
        cfg = ChunkingConfig(target_tokens=40, max_tokens=80, overlap_tokens=8)
        chunks = chunk_text(text, section_ordinal=0, config=cfg)
        for chunk in chunks:
            assert text[chunk.char_start : chunk.char_end] == chunk.text
            assert chunk.token_count <= cfg.max_tokens
        assert [c.ordinal for c in chunks] == list(range(len(chunks)))

    @given(
        target=st.integers(min_value=10, max_value=200),
        headroom=st.integers(min_value=1, max_value=200),
    )
    @settings(max_examples=40, deadline=None)
    def test_property_max_is_never_breached_for_any_config(self, target, headroom):
        text = " ".join(f"Section {i} of the ordinance provides as follows." for i in range(150))
        cfg = ChunkingConfig(
            target_tokens=target, max_tokens=target + headroom, overlap_tokens=target // 4
        )
        for chunk in chunk_text(text, section_ordinal=0, config=cfg):
            assert chunk.token_count <= cfg.max_tokens


class TestChunkingConfig:
    @pytest.mark.parametrize(
        "kwargs",
        [
            {"target_tokens": 0},
            {"target_tokens": 800, "max_tokens": 700},
            {"overlap_tokens": 450},
            {"overlap_tokens": -1},
        ],
    )
    def test_invalid_configs_are_rejected_at_construction(self, kwargs):
        with pytest.raises(ValueError):
            ChunkingConfig(**kwargs)


class TestChunkDocument:
    def test_end_to_end_merges_builds_and_chunks(self):
        blocks = [
            block("Preamble text."),
            block("Part one. ", chapter="CHAPTER I A", section="1", part=1, total_parts=2),
            block("Part two.", chapter="CHAPTER I A", section="1", part=2, total_parts=2),
        ]
        sections, chunks = chunk_document(blocks)
        leaf = next(s for s in sections if s.heading_path == "CHAPTER I > Section 1")
        assert "Part one." in leaf.text and "Part two." in leaf.text
        assert [c.ordinal for c in chunks] == list(range(len(chunks)))
        assert all(c.section_ordinal in {s.ordinal for s in sections} for c in chunks)

    def test_structural_parents_produce_no_chunks(self):
        sections, chunks = chunk_document([block("Body.", chapter="CHAPTER I A", section="1")])
        parent = next(s for s in sections if s.heading_path == "CHAPTER I")
        assert all(c.section_ordinal != parent.ordinal for c in chunks)


def test_estimate_tokens_is_monotonic_and_needs_no_network():
    assert estimate_tokens("") == 0
    assert estimate_tokens("one") >= 1
    assert estimate_tokens("a b c d e f g h") > estimate_tokens("a b c")
