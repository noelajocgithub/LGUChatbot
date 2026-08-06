"""Self-tests for the shipped fakes (§6.3).

A fake that is silently broken poisons every suite above it, so they get the
same scrutiny as production code.
"""

from __future__ import annotations

import re
from datetime import date

import pytest

from app.testing.builders import make_block, make_chunk, make_metadata, make_vlm_record
from app.testing.fakes import (
    DeterministicEmbedding,
    FixedClock,
    IdentityReranker,
    InMemoryConfigRepo,
    ScriptedChat,
    ScriptedChatError,
    ScriptedReranker,
    cosine,
)


class TestDeterministicEmbedding:
    @pytest.fixture
    def embedder(self):
        return DeterministicEmbedding(dim=64)

    def test_dimension_is_respected(self, embedder):
        assert len(embedder.embed(["hello"])[0]) == 64

    def test_is_deterministic(self, embedder):
        assert embedder.embed(["business permit"]) == embedder.embed(["business permit"])

    def test_vectors_are_unit_length(self, embedder):
        vector = embedder.embed(["business permit fee schedule"])[0]
        assert cosine(vector, vector) == pytest.approx(1.0)

    def test_similarity_is_lexically_meaningful(self, embedder):
        """The whole point: random vectors would make ranking assertions vacuous."""
        query = embedder.embed_one("business permit fee")
        relevant = embedder.embed_one(
            "The business permit fee for a new establishment is five hundred pesos."
        )
        irrelevant = embedder.embed_one(
            "Garbage collection schedules for residential barangays are posted weekly."
        )
        assert cosine(query, relevant) > cosine(query, irrelevant)

    def test_identical_text_scores_highest(self, embedder):
        text = "sanitary permit for food establishments"
        other = "building permit for residential structures"
        assert cosine(embedder.embed_one(text), embedder.embed_one(text)) > cosine(
            embedder.embed_one(text), embedder.embed_one(other)
        )

    def test_case_and_punctuation_are_ignored(self, embedder):
        assert embedder.embed_one("Business Permit!") == embedder.embed_one("business permit")

    def test_empty_text_is_the_zero_vector_not_a_crash(self, embedder):
        assert embedder.embed_one("") == [0.0] * 64

    def test_calls_are_recorded(self, embedder):
        embedder.embed(["a", "b"])
        assert embedder.calls == [["a", "b"]]

    def test_zero_dimension_is_rejected(self):
        with pytest.raises(ValueError):
            DeterministicEmbedding(dim=0)


class TestScriptedChat:
    def test_substring_matching(self):
        chat = ScriptedChat([("business permit", '{"intent":"factual_lookup"}')])
        assert chat.complete("sys", "what is the business permit fee") == (
            '{"intent":"factual_lookup"}'
        )

    def test_regex_matching(self):
        chat = ScriptedChat([(re.compile(r"ordinance \d{4}-\d{4}", re.I), "matched")])
        assert chat.complete("sys", "about Ordinance 6815-2023") == "matched"

    def test_unmatched_prompts_raise_loudly(self):
        """A silent default would let a broken prompt pass every test."""
        with pytest.raises(ScriptedChatError, match="no entry matching"):
            ScriptedChat([("permit", "x")]).complete("sys", "something else entirely")

    def test_the_first_matching_entry_wins(self):
        chat = ScriptedChat([("permit", "first"), ("permit", "second")])
        assert chat.complete("", "permit") == "first"

    def test_calls_are_recorded_for_assertion(self):
        chat = ScriptedChat([("x", "y")])
        chat.complete("system prompt", "x", temperature=0.2)
        assert len(chat.calls) == 1
        assert chat.calls[0].system == "system prompt"
        assert chat.calls[0].temperature == 0.2

    def test_matching_considers_the_system_prompt(self):
        chat = ScriptedChat([("City of Butuan", "ok")])
        assert chat.complete("You answer for the City of Butuan.", "hello") == "ok"

    def test_add_is_chainable(self):
        chat = ScriptedChat().add("a", "1").add("b", "2")
        assert chat.complete("", "b") == "2"


class TestRerankers:
    def test_scripted_reranker_applies_the_given_order(self):
        candidates = [make_chunk(ordinal=i) for i in range(3)]
        for index, candidate in enumerate(candidates):
            candidate.chunk_id = index  # type: ignore[attr-defined]
        reranked = ScriptedReranker([2, 0, 1]).rank("q", candidates, top_k=3)
        assert [c.chunk_id for c in reranked] == [2, 0, 1]  # type: ignore[attr-defined]

    def test_scripted_reranker_respects_top_k(self):
        candidates = [make_chunk(ordinal=i) for i in range(5)]
        for index, candidate in enumerate(candidates):
            candidate.chunk_id = index  # type: ignore[attr-defined]
        assert len(ScriptedReranker([4, 3, 2, 1, 0]).rank("q", candidates, top_k=2)) == 2

    def test_identity_reranker_preserves_order_and_truncates(self):
        candidates = [make_chunk(ordinal=i) for i in range(5)]
        result = IdentityReranker().rank("q", candidates, top_k=3)
        assert [c.ordinal for c in result] == [0, 1, 2]


class TestFixedClock:
    def test_today_is_what_was_stated(self):
        assert FixedClock(date(2026, 3, 1)).today() == date(2026, 3, 1)

    def test_now_combines_date_and_time(self):
        assert FixedClock(date(2026, 3, 1)).now().date() == date(2026, 3, 1)

    def test_it_does_not_move_on_its_own(self):
        clock = FixedClock(date(2026, 3, 1))
        assert clock.today() == clock.today()

    def test_advance_moves_it_deliberately(self):
        clock = FixedClock(date(2026, 3, 1))
        clock.advance(31)
        assert clock.today() == date(2026, 4, 1)


class TestInMemoryConfigRepo:
    def test_seeds_from_the_documented_defaults(self):
        repo = InMemoryConfigRepo()
        assert repo.get("lgu_name") == "City of Butuan"
        assert repo.get("rrf_k") == 60

    def test_set_and_get_round_trip(self):
        repo = InMemoryConfigRepo()
        repo.set("rrf_k", 30)
        assert repo.get("rrf_k") == 30

    def test_missing_keys_return_the_default(self):
        assert InMemoryConfigRepo().get("nonexistent", "fallback") == "fallback"


class TestBuilders:
    def test_block_defaults_are_usable_without_arguments(self):
        block = make_block()
        assert block.text and block.structure["section"] == "1"

    def test_block_accepts_the_structure_a_test_cares_about(self):
        block = make_block(chapter="CHAPTER I GENERAL", part=1, total_parts=2)
        assert block.structure["chapter"] == "CHAPTER I GENERAL"
        assert block.structure["part"] == 1

    def test_chunk_token_count_defaults_sensibly(self):
        assert make_chunk(text="one two three").token_count == 3

    def test_chunk_char_offsets_are_consistent(self):
        chunk = make_chunk(text="abcdef", char_start=10)
        assert chunk.char_end - chunk.char_start == 6

    def test_metadata_supersedes_is_a_list(self):
        assert make_metadata(supersedes=["817-1990", "6332-2021"]).supersedes_references == [
            "817-1990",
            "6332-2021",
        ]

    def test_metadata_defaults_to_no_supersession(self):
        assert make_metadata().supersedes_references == []

    def test_vlm_record_matches_the_real_pipeline_shape(self):
        record = make_vlm_record()
        assert set(record) == {
            "ordinance_no",
            "title",
            "legal_title",
            "chapter",
            "article",
            "section",
            "part",
            "total_parts",
            "text",
        }
        assert isinstance(record["text"], list)
