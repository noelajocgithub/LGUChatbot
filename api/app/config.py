"""Seed values for ``system_config`` and the operator's locked-in choices.

Every key here is admin-editable at runtime once the database exists (§12); this
module is the source of the seeded defaults and the single place to read them
from before then. Values recorded as operator decisions carry a DECISIONS.md
reference so the reason survives the person.
"""

from __future__ import annotations

from typing import Any, Literal

# --------------------------------------------------------------------------- #
# Identity
# --------------------------------------------------------------------------- #

#: Display name used in page chrome and injected into the answer system prompt
#: so the model knows whose ordinances it is reading. One value, not tenancy.
#: Operator decision, DECISIONS.md 2026-08-04-11.
LGU_NAME = "City of Butuan"

# --------------------------------------------------------------------------- #
# Model roles (§2.3)
# --------------------------------------------------------------------------- #

#: Probed present with 1024 dimensions. First preference in §2.3, and the right
#: choice for a corpus carrying Filipino and Bisaya passages.
EMBED_MODEL = "bge-m3:latest"
EMBED_DIM = 1024

#: Operator decision, DECISIONS.md 2026-08-05-11. Chosen on measured answer
#: quality against the real corpus, not on size: it scored 3/5 against
#: gemma4:e4b's 2/5, is faster (20.3 s vs 25.0 s average, 23 s vs 43 s worst
#: case), and uses half the memory (4.92 GB vs 9.61 GB).
#:
#: It is also the only non-thinking instruct model on this machine, so
#: structured output does not depend on ``think: false`` surviving a future
#: refactor.
CHAT_MODEL = "llama3.1:8b"

#: Operator decision, DECISIONS.md 2026-08-05-04. 1.32 GB, 1.2B parameters.
#: Unlike every other small model on this machine it is **not** a thinking
#: model (`capabilities: completion, tools`), so structured output does not
#: depend on `think: false` being remembered. It also classifies intent better:
#: it recognises "how much is a business permit" as a service_inquiry where
#: qwen3.5:0.8b labelled everything factual_lookup.
ROUTER_MODEL = "llama3.2:1b"

#: §2.6 keep-alive policy. Embed unloads immediately during interactive use and
#: is held only for the duration of a bulk ingest job.
KEEP_ALIVE = {"embed_interactive": "0", "embed_ingest": "10m", "chat": "5m", "router": "2m"}

# --------------------------------------------------------------------------- #
# Temporal policy
# --------------------------------------------------------------------------- #

EffectivityPolicy = Literal["immediate", "derive"]

#: Operator decision, DECISIONS.md 2026-08-04-13: every uploaded ordinance is
#: treated as already in force. Uploading a document asserts that it is on the
#: books, so the not-yet-effective state is not modelled from dates.
#:
#: Effectivity clauses are still parsed and displayed — the admin can see that a
#: document says "fifteen (15) days following publication" — but that never
#: suppresses a document from retrieval. Set to ``"derive"`` to restore
#: date-driven effectivity; both paths are tested.
EFFECTIVITY_POLICY: EffectivityPolicy = "immediate"

# --------------------------------------------------------------------------- #
# §12 configuration table
# --------------------------------------------------------------------------- #

SYSTEM_CONFIG_DEFAULTS: dict[str, Any] = {
    "lgu_name": LGU_NAME,
    "embed_model": EMBED_MODEL,
    "embed_dim": EMBED_DIM,
    "chat_model": CHAT_MODEL,
    "router_model": ROUTER_MODEL,
    "effectivity_policy": EFFECTIVITY_POLICY,
    "chunk_target_tokens": 450,
    "chunk_max_tokens": 700,
    "chunk_overlap_tokens": 60,
    "vector_top_n": 50,
    "keyword_top_n": 50,
    "catalog_top_n": 5,
    "rrf_k": 60,
    "rrf_weights": {"vector": 1.0, "keyword": 0.8, "reference": 1.5},
    # §12 says 8. Lowered to 5 on measured answer quality against the real
    # corpus (DECISIONS 2026-08-05-13): 5 and 8 both scored 5/6, but 5 used 38%
    # less context and was 27% faster. 12 scored *3/6* — past a point, more
    # context makes this model worse at finding the answer, not better.
    "rerank_top_k": 5,
    "hnsw_ef_search": 100,
    "context_budget_tokens": 6000,
    "parent_expansion_max_tokens": 600,
    "neighbour_pad_below_tokens": 250,
    "neighbour_max_tokens": 200,
    "embed_batch_size": 16,
    "answer_temperature": 0.2,
    "citation_ngram_length": 6,
    "dedupe_jaccard_threshold": 0.85,
}
