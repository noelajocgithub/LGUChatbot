"""Cross-encoder reranker (§2.4). In-process, on MPS.

Ollama has no rerank endpoint, so this runs inside the FastAPI process.
`bge-reranker-v2-m3` is the correct choice for this corpus because it is
multilingual — the documents mix English, Filipino and Bisaya, frequently in the
same ordinance.

`CrossEncoderReranker` is the required Phase 1 implementation. `NullReranker` is
a **runtime resilience path only**: it engages if the model fails to load, marks
results `reranked=False`, and raises a visible warning in the inspector. It is
not an acceptable state at GATE 1.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import replace

from app.ports.retriever import Candidate

logger = logging.getLogger("lgu_kb.rerank")

DEFAULT_MODEL = "BAAI/bge-reranker-v2-m3"
FALLBACK_MODEL = "BAAI/bge-reranker-base"

#: Truncate the chunk, never the query (§7.6): a truncated query changes the
#: question being asked, while a truncated chunk only loses tail context.
MAX_LENGTH = 512


class CrossEncoderReranker:
    """Implements RerankerPort. Lazy-loads on first use, then stays resident."""

    def __init__(
        self,
        model_name: str = DEFAULT_MODEL,
        *,
        device: str = "mps",
        max_length: int = MAX_LENGTH,
        batch_size: int = 16,
        half_precision: bool = True,
    ) -> None:
        self.model_name = model_name
        self.device = device
        self.max_length = max_length
        #: Measured on this machine over 88 real pairs, **larger is slower**:
        #: 16 → 11.05s, 32 → 12.78s, 64 → 13.17s. The obvious throughput knob
        #: turns the wrong way on MPS, so 16 stays.
        self.batch_size = batch_size
        self.half_precision = half_precision
        self._model = None
        self._lock = threading.Lock()

    @property
    def name(self) -> str:
        return f"CrossEncoderReranker({self.model_name})"

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def load(self):
        """Load the model, holding a lock so two requests cannot race it in."""
        if self._model is not None:
            return self._model
        with self._lock:
            if self._model is not None:
                return self._model
            import torch
            from sentence_transformers import CrossEncoder

            # fp16 is the one large win available here that does not change what
            # the model is shown. Measured over 88 real pairs: 11.05s → 4.51s
            # (2.45x), with a **byte-identical top-5 ordering** and a maximum
            # score delta of 3.3e-05.
            #
            # It is the alternative to the obvious idea — feeding the reranker
            # fewer candidates — which measurement rejected: across 99 recorded
            # runs the median final-top-5 member sat at fusion rank 42, and
            # capping the input at 40 would have changed the top-3 of 36% of
            # queries. Reranking deeply is what this stage is *for*.
            kwargs: dict = {}
            if self.half_precision and self.device != "cpu":
                # CPU fp16 is emulated and slower, so this is MPS/CUDA only.
                kwargs["model_kwargs"] = {"torch_dtype": torch.float16}

            logger.info(
                "loading %s on %s (%s)",
                self.model_name,
                self.device,
                "fp16" if kwargs else "fp32",
            )
            self._model = CrossEncoder(
                self.model_name, max_length=self.max_length, device=self.device, **kwargs
            )
            return self._model

    def unload(self) -> None:
        """Free the model on explicit admin action (§2.4)."""
        with self._lock:
            self._model = None
        try:
            import gc

            import torch

            gc.collect()
            if torch.backends.mps.is_available():
                torch.mps.empty_cache()
        except Exception:  # pragma: no cover - best effort
            pass

    def rank(self, query: str, candidates: list[Candidate], top_k: int) -> list[Candidate]:
        if not candidates:
            return []
        model = self.load()
        pairs = [(query, candidate.text) for candidate in candidates]
        scores = model.predict(pairs, batch_size=self.batch_size)

        scored = [
            replace(candidate, rerank_score=float(score))
            for candidate, score in zip(candidates, scores, strict=True)
        ]
        # Ties broken by the incoming rank so ordering stays deterministic.
        scored.sort(key=lambda c: (-(c.rerank_score or 0.0), c.rank))
        return [replace(c, rank=index) for index, c in enumerate(scored[:top_k], 1)]


class NullReranker:
    """Resilience path only. Never an acceptable state at GATE 1 (§2.4)."""

    name = "NullReranker"

    def __init__(self, reason: str = "cross-encoder unavailable") -> None:
        self.reason = reason

    def rank(self, query: str, candidates: list[Candidate], top_k: int) -> list[Candidate]:
        logger.warning("NullReranker active: %s", self.reason)
        return [
            replace(candidate, rank=index, rerank_score=None)
            for index, candidate in enumerate(candidates[:top_k], 1)
        ]


def build_reranker(model_name: str = DEFAULT_MODEL, *, device: str = "mps"):
    """Return a working reranker, falling back only if the real one cannot load.

    The fallback is deliberate and visible: `NullReranker.reason` reaches the
    trace and the inspector, so "why are results unranked?" has an answer on
    screen rather than in a log file.
    """
    reranker = CrossEncoderReranker(model_name, device=device)
    try:
        reranker.load()
        return reranker
    except Exception as exc:
        logger.error("cross-encoder failed to load: %s", exc)
        return NullReranker(f"{type(exc).__name__}: {exc}")
