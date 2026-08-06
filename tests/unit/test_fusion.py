"""Weighted RRF (§7.6). Pure, so every case here is a plain function call."""

from __future__ import annotations

import pytest

from app.core.fusion import DEFAULT_K, fuse, reciprocal_rank_score
from app.ports.retriever import Candidate, RankedList


def candidate(chunk_id: int, rank: int, *, score: float = 0.0) -> Candidate:
    return Candidate(
        source_kind="chunk",
        text=f"chunk {chunk_id}",
        score=score,
        rank=rank,
        chunk_id=chunk_id,
        document_id=1,
    )


def ranked(name: str, chunk_ids: list[int]) -> RankedList:
    return RankedList(
        retriever=name,
        candidates=[candidate(cid, rank) for rank, cid in enumerate(chunk_ids, 1)],
    )


def ids(candidates: list[Candidate]) -> list[int | None]:
    return [c.chunk_id for c in candidates]


class TestReciprocalRankScore:
    def test_rank_one_scores_highest(self):
        assert reciprocal_rank_score(1) > reciprocal_rank_score(2)

    def test_weight_scales_the_contribution(self):
        assert reciprocal_rank_score(1, weight=2.0) == 2 * reciprocal_rank_score(1)

    def test_k_flattens_the_curve(self):
        tight = reciprocal_rank_score(1, k=1) / reciprocal_rank_score(10, k=1)
        loose = reciprocal_rank_score(1, k=1000) / reciprocal_rank_score(10, k=1000)
        assert tight > loose

    def test_zero_or_negative_rank_is_rejected(self):
        with pytest.raises(ValueError):
            reciprocal_rank_score(0)


class TestSingleList:
    def test_a_single_list_preserves_its_order(self):
        """Phase 1 passes exactly one list; fusion must be a no-op on order."""
        fused = fuse([ranked("vector", [7, 3, 9])])
        assert ids(fused) == [7, 3, 9]

    def test_ranks_are_renumbered_contiguously(self):
        fused = fuse([ranked("vector", [7, 3, 9])])
        assert [c.rank for c in fused] == [1, 2, 3]

    def test_empty_list_yields_nothing(self):
        assert fuse([RankedList("vector", [])]) == []

    def test_no_lists_at_all_yields_nothing(self):
        assert fuse([]) == []


class TestMultiList:
    def test_mid_table_in_both_beats_top_in_only_one(self):
        """The entire point of RRF. If this breaks, fusion is worth nothing."""
        vector = ranked("vector", [1, 2, 3, 4, 5])
        keyword = ranked("keyword", [9, 8, 3, 7, 6])
        fused = fuse([vector, keyword], weights={"vector": 1.0, "keyword": 1.0})
        # 3 is 3rd in both; 1 is 1st in vector only.
        assert ids(fused)[0] == 3

    def test_a_candidate_in_only_one_list_still_surfaces(self):
        fused = fuse([ranked("vector", [1, 2]), ranked("keyword", [3])])
        assert 3 in ids(fused)

    def test_weights_change_the_outcome(self):
        lists = [ranked("vector", [1]), ranked("keyword", [2])]
        vector_heavy = fuse(lists, weights={"vector": 10.0, "keyword": 0.1})
        keyword_heavy = fuse(lists, weights={"vector": 0.1, "keyword": 10.0})
        assert ids(vector_heavy)[0] == 1
        assert ids(keyword_heavy)[0] == 2

    def test_reference_weight_dominates_by_default(self):
        """An exact ordinance number is an unambiguous signal of intent."""
        fused = fuse([ranked("vector", [1, 2, 3]), ranked("reference", [9])])
        assert ids(fused)[0] == 9

    def test_appearing_in_both_lists_beats_the_same_rank_in_one(self):
        both = fuse([ranked("vector", [5]), ranked("keyword", [5])])
        one = fuse([ranked("vector", [5])])
        assert both[0].fusion_score > one[0].fusion_score

    def test_an_unknown_retriever_name_gets_weight_one(self):
        fused = fuse([ranked("mystery", [1])], weights={"vector": 1.0})
        assert fused[0].fusion_score == pytest.approx(1 / (DEFAULT_K + 1))


class TestDeduplication:
    def test_the_same_chunk_from_two_lists_appears_once(self):
        fused = fuse([ranked("vector", [4]), ranked("keyword", [4])])
        assert ids(fused) == [4]

    def test_catalog_and_chunk_ids_do_not_collide(self):
        """Identity is (source_kind, id) — id 1 as a chunk is not id 1 as a row."""
        chunk = Candidate(source_kind="chunk", text="a", score=1, rank=1, chunk_id=1)
        row = Candidate(source_kind="catalog", text="b", score=1, rank=1, catalog_row_id=1)
        fused = fuse([RankedList("vector", [chunk]), RankedList("catalog", [row])])
        assert len(fused) == 2


class TestDeterminismAndBookkeeping:
    def test_identical_inputs_produce_identical_order(self):
        lists = [ranked("vector", [1, 2, 3]), ranked("keyword", [3, 2, 1])]
        assert ids(fuse(lists)) == ids(fuse(lists))

    def test_ties_are_broken_deterministically(self):
        """Symmetric input makes every score equal; order must still be stable."""
        lists = [ranked("vector", [1, 2]), ranked("keyword", [2, 1])]
        first = ids(fuse(lists))
        for _ in range(5):
            assert ids(fuse(lists)) == first

    def test_fusion_score_is_recorded_on_each_candidate(self):
        fused = fuse([ranked("vector", [1])])
        assert fused[0].fusion_score == pytest.approx(1 / (DEFAULT_K + 1))

    def test_contributing_ranks_are_recorded_for_the_inspector(self):
        """The diagnostic that reveals which retriever is earning its keep."""
        fused = fuse([ranked("vector", [5, 6]), ranked("keyword", [6, 5])])
        by_id = {c.chunk_id: c for c in fused}
        assert by_id[5].metadata["fusion_ranks"] == {"vector": 1, "keyword": 2}
        assert by_id[6].metadata["fusion_ranks"] == {"vector": 2, "keyword": 1}

    def test_original_metadata_survives_fusion(self):
        c = Candidate(
            source_kind="chunk",
            text="t",
            score=1,
            rank=1,
            chunk_id=1,
            metadata={"reference_no": "6815-2023"},
        )
        fused = fuse([RankedList("vector", [c])])
        assert fused[0].metadata["reference_no"] == "6815-2023"

    def test_limit_truncates_after_ordering(self):
        fused = fuse([ranked("vector", [1, 2, 3, 4, 5])], limit=2)
        assert ids(fused) == [1, 2]

    def test_the_retriever_native_score_is_not_overwritten(self):
        """The inspector shows retrieval and fusion scores side by side."""
        c = candidate(1, 1, score=0.87)
        fused = fuse([RankedList("vector", [c])])
        assert fused[0].score == 0.87
        assert fused[0].fusion_score != 0.87
