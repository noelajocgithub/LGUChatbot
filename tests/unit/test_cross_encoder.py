"""The reranker adapters' loading, ordering and fallback behaviour.

No test here downloads or runs a model (§5.1): a stub ``sentence_transformers``
module is injected, so what is exercised is ours — the lazy single load, the
deterministic tie-break, the ``top_k`` truncation, and the ``NullReranker``
fallback that must stay *visible* rather than silently unranked.
"""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from app.adapters.rerank.cross_encoder import (
    DEFAULT_MODEL,
    MAX_LENGTH,
    CrossEncoderReranker,
    NullReranker,
    build_reranker,
)
from app.ports.retriever import Candidate


def candidate(text: str, rank: int, score: float = 0.5) -> Candidate:
    return Candidate(source_kind="chunk", text=text, score=score, rank=rank, chunk_id=rank)


class StubCrossEncoder:
    """Stands in for ``sentence_transformers.CrossEncoder``."""

    #: Scores handed out in call order, so a test can force an ordering.
    scores: list[float] = []

    def __init__(self, model_name, *, max_length, device) -> None:
        self.model_name = model_name
        self.max_length = max_length
        self.device = device
        self.calls: list[tuple[list[tuple[str, str]], int]] = []

    def predict(self, pairs, batch_size):
        self.calls.append((list(pairs), batch_size))
        if self.scores:
            return list(self.scores)[: len(pairs)]
        return [1.0 / (index + 1) for index in range(len(pairs))]


@pytest.fixture
def stub_sentence_transformers(monkeypatch):
    """Install a stub module and return the constructor calls it records."""
    built: list[StubCrossEncoder] = []

    def factory(model_name, **kwargs):
        encoder = StubCrossEncoder(model_name, **kwargs)
        built.append(encoder)
        return encoder

    monkeypatch.setitem(sys.modules, "sentence_transformers", SimpleNamespace(CrossEncoder=factory))
    return built


class TestLoading:
    def test_nothing_loads_until_the_first_use(self, stub_sentence_transformers):
        reranker = CrossEncoderReranker()

        assert reranker.loaded is False
        assert stub_sentence_transformers == []

    def test_the_model_loads_once_and_stays_resident(self, stub_sentence_transformers):
        reranker = CrossEncoderReranker()
        first = reranker.load()

        assert reranker.load() is first
        assert len(stub_sentence_transformers) == 1
        assert reranker.loaded is True

    def test_the_query_is_never_truncated_only_the_chunk(self, stub_sentence_transformers):
        """§7.6: a truncated query changes the question being asked."""
        CrossEncoderReranker().load()

        assert stub_sentence_transformers[0].max_length == MAX_LENGTH

    def test_the_model_and_device_reach_the_encoder(self, stub_sentence_transformers):
        CrossEncoderReranker("BAAI/bge-reranker-base", device="cpu").load()
        encoder = stub_sentence_transformers[0]

        assert (encoder.model_name, encoder.device) == ("BAAI/bge-reranker-base", "cpu")

    def test_the_name_identifies_the_model_for_the_inspector(self):
        assert CrossEncoderReranker().name == f"CrossEncoderReranker({DEFAULT_MODEL})"

    def test_unloading_frees_the_model_and_can_be_repeated(self, stub_sentence_transformers):
        reranker = CrossEncoderReranker()
        reranker.load()
        reranker.unload()

        assert reranker.loaded is False
        reranker.unload()
        assert reranker.loaded is False

    def test_a_reload_after_unloading_builds_a_new_model(self, stub_sentence_transformers):
        reranker = CrossEncoderReranker()
        reranker.load()
        reranker.unload()
        reranker.load()

        assert len(stub_sentence_transformers) == 2


class TestRanking:
    def test_no_candidates_means_no_model_load_at_all(self, stub_sentence_transformers):
        assert CrossEncoderReranker().rank("q", [], top_k=5) == []
        assert stub_sentence_transformers == []

    def test_the_model_reorders_the_candidates(self, stub_sentence_transformers, monkeypatch):
        monkeypatch.setattr(StubCrossEncoder, "scores", [0.1, 0.9, 0.5])
        candidates = [candidate("a", 1), candidate("b", 2), candidate("c", 3)]

        ranked = CrossEncoderReranker().rank("fee", candidates, top_k=3)

        assert [c.text for c in ranked] == ["b", "c", "a"]
        assert [c.rank for c in ranked] == [1, 2, 3]

    def test_the_rerank_score_is_recorded_without_losing_the_retrieval_score(
        self, stub_sentence_transformers, monkeypatch
    ):
        """The inspector shows retrieval, fusion and rerank scores side by side."""
        monkeypatch.setattr(StubCrossEncoder, "scores", [0.25])
        ranked = CrossEncoderReranker().rank("fee", [candidate("a", 1, score=0.75)], top_k=1)

        assert (ranked[0].rerank_score, ranked[0].score) == (0.25, 0.75)

    def test_ties_are_broken_by_the_incoming_rank(self, stub_sentence_transformers, monkeypatch):
        monkeypatch.setattr(StubCrossEncoder, "scores", [0.4, 0.4, 0.4])
        candidates = [candidate("c", 3), candidate("a", 1), candidate("b", 2)]

        ranked = CrossEncoderReranker().rank("fee", candidates, top_k=3)

        assert [c.text for c in ranked] == ["a", "b", "c"]

    def test_top_k_truncates_after_ranking_not_before(
        self, stub_sentence_transformers, monkeypatch
    ):
        monkeypatch.setattr(StubCrossEncoder, "scores", [0.1, 0.2, 0.9])
        candidates = [candidate("a", 1), candidate("b", 2), candidate("c", 3)]

        ranked = CrossEncoderReranker().rank("fee", candidates, top_k=1)

        assert [c.text for c in ranked] == ["c"]

    def test_the_query_is_paired_with_every_candidate(self, stub_sentence_transformers):
        reranker = CrossEncoderReranker(batch_size=4)
        reranker.rank("permit fee", [candidate("a", 1), candidate("b", 2)], top_k=2)

        pairs, batch_size = stub_sentence_transformers[0].calls[0]
        assert pairs == [("permit fee", "a"), ("permit fee", "b")]
        assert batch_size == 4

    def test_a_score_count_mismatch_is_an_error_not_a_silent_drop(
        self, stub_sentence_transformers, monkeypatch
    ):
        monkeypatch.setattr(StubCrossEncoder, "scores", [0.5])
        candidates = [candidate("a", 1), candidate("b", 2)]

        with pytest.raises(ValueError):
            CrossEncoderReranker().rank("fee", candidates, top_k=2)


class TestNullReranker:
    def test_the_incoming_order_is_preserved_and_renumbered(self):
        candidates = [candidate("a", 7), candidate("b", 9)]

        ranked = NullReranker().rank("fee", candidates, top_k=5)

        assert [(c.text, c.rank) for c in ranked] == [("a", 1), ("b", 2)]

    def test_no_rerank_score_is_invented(self):
        ranked = NullReranker().rank("fee", [candidate("a", 1)], top_k=1)

        assert ranked[0].rerank_score is None

    def test_top_k_is_honoured(self):
        ranked = NullReranker().rank("fee", [candidate("a", 1), candidate("b", 2)], top_k=1)

        assert [c.text for c in ranked] == ["a"]

    def test_the_reason_is_carried_for_the_inspector(self):
        """ "Why are results unranked?" must have an answer on screen (§2.4)."""
        assert NullReranker("MPS out of memory").reason == "MPS out of memory"
        assert NullReranker().reason == "cross-encoder unavailable"

    def test_the_warning_names_the_reason(self, caplog):
        with caplog.at_level("WARNING", logger="lgu_kb.rerank"):
            NullReranker("model missing").rank("fee", [candidate("a", 1)], top_k=1)

        assert "model missing" in caplog.text


class TestBuildReranker:
    def test_the_real_reranker_is_returned_when_it_loads(self, stub_sentence_transformers):
        reranker = build_reranker(device="cpu")

        assert isinstance(reranker, CrossEncoderReranker)
        assert reranker.loaded is True

    def test_a_load_failure_falls_back_visibly(self, monkeypatch):
        def explode(self):
            raise OSError("no such model")

        monkeypatch.setattr(CrossEncoderReranker, "load", explode)

        reranker = build_reranker()

        assert isinstance(reranker, NullReranker)
        assert reranker.reason == "OSError: no such model"
