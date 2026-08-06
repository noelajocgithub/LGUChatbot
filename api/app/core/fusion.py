"""Weighted reciprocal rank fusion (§7.6). Pure.

    score(d) = Σ  weight_i / (k + rank_i(d))

Built now as the real component taking ``list[RankedList]``, even though Phase 1
passes a single list. Phase 2 passes a second list rather than triggering a
rewrite (§1).

The point of RRF, and the property worth protecting: a document ranked
*mid-table in both* lists beats one ranked *top in only one*. That is what makes
fusion better than either retriever alone, and it has a dedicated test.
"""

from __future__ import annotations

from dataclasses import replace

from app.ports.retriever import Candidate, RankedList

#: §12 default. Larger k flattens the curve, reducing the advantage of rank 1.
DEFAULT_K = 60

#: §12 default weights. Reference matches outrank everything because an exact
#: ordinance number is an unambiguous signal of intent.
DEFAULT_WEIGHTS: dict[str, float] = {"vector": 1.0, "keyword": 0.8, "reference": 1.5}


def reciprocal_rank_score(rank: int, *, k: int = DEFAULT_K, weight: float = 1.0) -> float:
    """One list's contribution for a candidate at ``rank``."""
    if rank < 1:
        raise ValueError(f"rank must be 1-based, got {rank}")
    return weight / (k + rank)


def fuse(
    ranked_lists: list[RankedList],
    *,
    k: int = DEFAULT_K,
    weights: dict[str, float] | None = None,
    limit: int | None = None,
) -> list[Candidate]:
    """Fuse ranked lists into one ordering by weighted RRF.

    Ties are broken deterministically — by best single rank, then by identity —
    so the same inputs always produce the same output. Without that, a test that
    asserts on ordering becomes flaky the moment two candidates score equally,
    which for RRF is common.

    Each surviving candidate keeps a record of where it came from in
    ``metadata['fusion_ranks']``: the inspector's fusion column shows each
    candidate's rank in each input list, which is the diagnostic that reveals
    whether a retriever is earning its keep.
    """
    weights = weights or DEFAULT_WEIGHTS

    scores: dict[tuple[str, int | None], float] = {}
    best: dict[tuple[str, int | None], Candidate] = {}
    contributions: dict[tuple[str, int | None], dict[str, int]] = {}
    best_rank: dict[tuple[str, int | None], int] = {}

    for ranked in ranked_lists:
        weight = weights.get(ranked.retriever, 1.0)
        for candidate in ranked.candidates:
            key = candidate.identity
            scores[key] = scores.get(key, 0.0) + reciprocal_rank_score(
                candidate.rank, k=k, weight=weight
            )
            contributions.setdefault(key, {})[ranked.retriever] = candidate.rank
            if key not in best or candidate.rank < best_rank[key]:
                best[key] = candidate
                best_rank[key] = candidate.rank

    ordered = sorted(
        scores,
        key=lambda key: (-scores[key], best_rank[key], str(key[0]), key[1] or 0),
    )

    fused: list[Candidate] = []
    for position, key in enumerate(ordered[: limit or len(ordered)], 1):
        candidate = best[key]
        fused.append(
            replace(
                candidate,
                rank=position,
                fusion_score=scores[key],
                metadata={**candidate.metadata, "fusion_ranks": contributions[key]},
            )
        )
    return fused
