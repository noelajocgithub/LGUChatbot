# The retrieval pipeline

How a question becomes a cited answer, which models do what, and why each step
exists.

Written 2026-08-07 against the running system. Every configuration value here was
read from the live `system_config` table, not from the defaults in `config.py` —
those are seeds, and the stored row is what the app actually uses.

---

## Short answers first

**Do we use both Reciprocal Rank Fusion and dense vector search?**

Yes, and they are not alternatives. Dense vector search is **one of three inputs
to** RRF. RRF is the combiner, not a competing search method.

```
dense vector search ─┐
keyword search       ├─→ Reciprocal Rank Fusion ─→ rerank ─→ answer
exact reference      ─┘
service catalogue ─────────────────────────────────────────┘  (bypasses both)
```

**Which models?** Four, on three different runtimes:

| Role | Model | Where it runs | Notes |
|---|---|---|---|
| Embeddings | `bge-m3` | **Ollama, local** | 1024-dim, multilingual — chosen for the Filipino and Bisaya passages |
| Reranking | `BAAI/bge-reranker-v2-m3` | **local, in-process, MPS** | 568M cross-encoder, fp16 |
| Routing | `deepseek/deepseek-v4-flash-0731` | OpenRouter | Same model as answering — see the note below |
| Answering | `deepseek/deepseek-v4-flash-0731` | OpenRouter | 1M context, structured outputs |

Nothing else is a model. Fusion, temporal filtering, chunking, deduplication and
the citation guard are all deterministic code.

> ### Note: not every model can take the router role
>
> The router briefly ran on `rekaai/reka-flash-3` and failed on every call:
>
> ```
> HTTP 400: "Reasoning is mandatory for this endpoint and cannot be disabled."
> ```
>
> The OpenRouter adapter sends `reasoning: {"enabled": false}` on every request —
> the change that made generation 3× faster and, more importantly, deterministic
> (`SPEEDUP.md` §2). Reka Flash 3 is a reasoning-only endpoint and rejects it.
>
> The app kept answering throughout, because the router falls back to a
> deterministic heuristic, but routing was degraded: intent, temporal mode and
> catalogue selection were guessed rather than classified, and every trace
> carried `router fallback fired`.
>
> **Resolved** by moving the router role back to `deepseek-v4-flash-0731`, which
> permits disabling reasoning. Verified: 2.39s, no fallback, correct intent.
>
> The general lesson, if you change the router in the admin **Models** tab:
> a reasoning-only model will not work until the `reasoning` parameter is made
> per-model rather than global. The failure is loud (400 on every call) and the
> fallback keeps the app answering, so watch for `router fallback fired` in the
> trace rather than for an outage.

---

## The pipeline, end to end

```mermaid
flowchart TD
    Q["User question"] --> R["**1. Router** · LLM<br/>intent · filters · as-of date"]

    R --> V["**2a. Vector search**<br/>pgvector HNSW · cosine<br/>top 50"]
    R --> K["**2b. Keyword search**<br/>Postgres FTS + trigram<br/>top 50"]
    R --> X["**2c. Reference lookup**<br/>exact ordinance number"]
    R --> C["**2d. Service catalogue**<br/>structured SQL rows · top 5"]

    V --> F["**3. Reciprocal Rank Fusion**<br/>weighted · k = 60"]
    K --> F
    X --> F

    F --> RR["**4. Cross-encoder rerank**<br/>~88 candidates → top 5"]
    RR --> A["**5. Context assembly**<br/>parent expansion · dedupe · budget"]
    C -.->|bypasses fusion and rerank| A

    A --> G["**6. Generation** · LLM<br/>structured claims + citations"]
    G --> CG["**7. Citation guard**<br/>drops unsupported claims"]
    CG --> ANS["Cited answer"]

    style R fill:#e8e6ff,stroke:#6b5fd6
    style G fill:#e8e6ff,stroke:#6b5fd6
    style F fill:#e8f5e9,stroke:#4a7c59
    style CG fill:#ffe6e6,stroke:#d65f5f
```

Typical timings on this machine (median of recent real queries, total ~10 s):

| Step | Time | Share |
|---|---|---|
| 1. Router | 0.40s | 3.7% |
| 2. Retrieval (all four) | 0.18s | 1.7% |
| 3. Fusion | 0.00s | 0.0% |
| 4. Rerank | 2.74s | 25.6% |
| 5. Assembly | 0.01s | 0.1% |
| 6–7. Generation + guard | 7.40s | **69.0%** |

Retrieval — the part that looks like the hard work — is under 2% of the cost.
The two model calls are everything.

---

## 1. Router (LLM)

Turns free text into a structured retrieval plan, returned as JSON constrained by
a real JSON Schema:

```json
{"intent": "factual_lookup", "doc_types": ["ordinance"],
 "as_of_date": "2026-08-07", "temporal_mode": "current",
 "needs_documents": true, "needs_catalog": false,
 "search_terms": ["violations", "traffic ordinance"],
 "rewritten_query": "..."}
```

Two fields are not left to the model:

* **`needs_catalog` is derived from intent, not asked for separately.** A
  `service_inquiry` that declines the service catalogue is a contradiction. A
  second backstop keys on question *shape* ("how do I…", "where do I get…")
  rather than on service vocabulary, because "permit" and "fee" saturate
  ordinance questions too.
* **The as-of date** comes from the caller's clock, never from the model.

If the model fails or returns unusable output, a deterministic heuristic takes
over and the trace records `router fallback fired`. Worth watching for: the app
keeps answering, so a degraded router looks like nothing at all until you read
the trace or the query log.

---

## 2. Retrieval — four independent retrievers

All four implement the **same `RetrieverPort` interface** and are validated by
one shared contract suite. Adding a retriever adds zero new contract tests; that
is the point of the port.

### 2a. Dense vector search

pgvector HNSW over 1024-dimensional `bge-m3` embeddings, **cosine distance**,
`hnsw.ef_search = 100`, top 50.

Temporal filters are applied as SQL predicates **before** the ANN scan rather
than by over-fetching and filtering afterwards — in `current` mode a large
fraction of the corpus can be excluded, and over-fetching would either miss
results or read most of the index.

Finds meaning: *"what does it cost to open a food stall"* matches a business
permit fee schedule that shares no words with the question.

### 2b. Keyword search

Postgres full-text search over two generated tsvector columns — `english` and
`simple` — scored with `ts_rank_cd`, plus a **trigram fallback** for
misspellings using `word_similarity` over `lgu_unaccent(text)`. Top 50.

Two deliberate details:

* **Two FTS configurations.** `english` stems English; `simple` does not, which
  is what makes Filipino and Bisaya terms (*kabataan*, *barangay*) findable at
  all — an English stemmer mangles them.
* **`word_similarity`, not `similarity`.** The latter compares trigram sets over
  the *whole* chunk, so a 450-token chunk scores near zero however good the
  match. `word_similarity` scores the best matching window.

Finds what vector search is vague about: rare proper nouns, exact phrases,
misspelled names.

### 2c. Exact reference lookup

Matches ordinance numbers directly — `6815-2023`, `Ord. 2024-08`, `Ordinance
No. 2024-08`. Carries the **highest fusion weight (1.5)**, because someone who
names a document by number wants that document, not something semantically
adjacent.

> **Currently degraded by data, not code:** 22 of 30 indexed documents have no
> `reference_no` extracted, so this retriever returns nothing for most of the
> corpus. Any question naming an ordinance by number will miss.

### 2d. Service catalogue

Structured SQL over imported CSV/XLSX rows — offices, fees, requirements,
processing times. Top 5. Runs **only** when `needs_catalog` is true.

---

## 3. Reciprocal Rank Fusion

```
score(d) = Σ  weight_i / (k + rank_i(d))
```

with `k = 60` and live weights:

| Retriever | Weight | Why |
|---|---|---|
| reference | **1.5** | An exact number match is an explicit instruction |
| vector | 1.0 | Baseline |
| keyword | 0.8 | Slightly discounted; lexical matches are noisier |

RRF combines **rankings**, not scores, which is the property that makes it work
here: cosine distance and `ts_rank_cd` are not comparable quantities and cannot
be averaged. Ranks are.

Its characteristic behaviour: **a document ranked mid-table by both retrievers
beats one ranked first by only one.** Agreement across independent methods is
evidence; a single strong signal may be an artefact.

### The catalogue deliberately does not enter fusion

Service rows **bypass fusion and rerank entirely** and are appended directly at
assembly, keeping their own `[C1]`, `[C2]` labels. A structured row and a prose
chunk are not comparable objects — fusing them would rank a fee table against a
paragraph as though the comparison meant something.

This is enforced structurally, not by convention: the catalogue retriever is
held in a **separate field** from the fused retriever list, so it cannot reach
fusion by accident.

---

## 4. Cross-encoder rerank

`BAAI/bge-reranker-v2-m3`, 568M parameters, running **locally in-process on
MPS** in fp16. Takes the ~88 fused candidates and scores each *against the
query* as a pair, returning the top 5.

Unlike embeddings, which are computed independently and compared afterwards, a
cross-encoder reads the query and the passage together. It is much more accurate
and much more expensive — hence 25% of the query.

**It does substantial work.** Measured over 99 recorded runs, the median run has
a final top-5 member sitting at **fusion rank 42**, and capping the input at 40
would change the top-3 of 36% of queries. This is why the obvious optimisation —
rerank fewer candidates — was measured and rejected (`SPEEDUP.md` §3).

fp16 rather than fp32 is a 2.45× speed-up with byte-identical output ordering.

---

## 5. Context assembly

Deterministic, no model. Five steps:

1. Take the reranked chunks
2. **Parent expansion** — replace a chunk with its whole section when the
   section is small enough, otherwise pad with one neighbour each side
3. **Deduplicate** — LGU ordinances repeat boilerplate constantly, and without
   near-duplicate detection the context fills with identical WHEREAS clauses
   that crowd out the answer
4. **Budget** — cap total tokens, dropping lowest-ranked first
5. **Stamp** each source `[S1]`, `[S2]`… with title, reference number, status,
   effective date and heading path

Catalogue rows are appended here as `[C1]`, `[C2]`, rendered as labelled fields
rather than prose — a model is far more reliable quoting `Fee: PHP 1,200.00`
than extracting it from a run-on line.

Status and dates are stamped inline so the model can *see* that a document is
superseded. It is asked to say so, and it can only comply if the information is
in front of it.

---

## 6. Generation (LLM)

`deepseek/deepseek-v4-flash-0731` receives the stamped sources and returns
**structured claims**, each naming its sources:

```json
{"claims": [{"text": "The business permit fee is …", "sources": ["S1"]}]}
```

A real JSON Schema constrains generation, not merely the syntax. With plain JSON
mode a model returns valid JSON in a schema it invented — `{"S1": "forty-five
pesos"}` where the contract asked for `{"claims": [...]}` — which parses cleanly
and yields no claims at all.

Reasoning is disabled (`reasoning: {"enabled": false}`), which is **the same
setting that breaks the current router model**.

---

## 7. Citation guard

The primary defence against hallucinated citations, and pure code — no model.
Every claim must survive all of:

| Check | Drops a claim when |
|---|---|
| `NO_SOURCES` | It cites nothing and is not a stated non-answer |
| `UNKNOWN_SOURCE` | It cites `S9` when only `S1`–`S5` exist |
| `NO_TEXT_OVERLAP` | It shares no 6-gram with any cited source |
| `EMPTY_TEXT` | It is blank |

Two refinements that came from real failures:

* **Grounding checks the whole source block, header included** — label,
  ordinance number, **title**, status, heading path, then body. The guard used
  to read only the chunk body while the model was shown the header, so "what
  does ordinance 6815-2023 cover" — whose answer *is* the title — produced a
  correct sentence that was dropped as unsupported.
* **A catalogue claim may not state a figure the row does not hold.** Quoting a
  field is necessary but not sufficient, because the quoted value is usually the
  row's *name*. Observed live: the model answered "the fee is PHP 5,000.00"
  against a row recording `requires_fee: yes` and no amount, and the guard kept
  it.

If every claim drops, the answer is never empty — the system returns an explicit
no-answer naming what *was* retrieved, so the reader can see the difference
between "nothing matched" and "matched but unsupported".

---

## Ingestion (the other half)

Retrieval only works over what was indexed. Documents enter through the admin
library:

```mermaid
flowchart LR
    U["Upload<br/>JSON · PDF · TXT · CSV · XLSX"] --> P["Parse<br/>structure preserved"]
    P --> M["Metadata extraction<br/>title · reference no · dates"]
    M --> S["Section tree"]
    S --> CH["Chunk<br/>~450 tokens, 60 overlap"]
    CH --> E["Embed<br/>bge-m3 · 1024-dim"]
    E --> IDX["Postgres<br/>vector + FTS + trigram indexes"]
```

For this corpus the section tree is **taken from the source, not re-derived**:
the VLM pipeline JSON already states `legal_title / chapter / article / section`,
and re-deriving structure the source already gives can only produce disagreement
with it.

**Chat is refused during an ingest** (HTTP 409, never queued). It is a memory
constraint expressed as a lock: the embedding model plus the cross-encoder will
not fit alongside a bulk job in 16 GB.

---

## What is *not* in the pipeline

Worth stating, because each is a reasonable thing to assume:

* **No query cache.** Every question runs the whole pipeline.
* **No conversation memory.** Each question is independent; earlier turns are
  not context.
* **No agent loop.** One router call, one generation call, no tool use, no
  iteration.
* **No fine-tuning.** Every model is used as published.
* **No cloud embeddings.** OpenRouter serves no embedding models, which is why
  Ollama is still required (`DECISIONS.md` 2026-08-06-02).

---

## Where to look in the code

| Concern | File |
|---|---|
| Router prompt and parsing | `api/app/core/routing.py` |
| Fusion | `api/app/core/fusion.py` |
| Vector search | `api/app/adapters/postgres/vector_retriever.py` |
| Keyword + reference | `api/app/adapters/postgres/keyword_retriever.py` |
| Catalogue | `api/app/adapters/postgres/catalog_retriever.py` |
| Reranker | `api/app/adapters/rerank/cross_encoder.py` |
| Assembly | `api/app/core/assembly.py` |
| Citation guard | `api/app/core/citations.py` |
| Orchestration | `api/app/services/query_service.py` |

`core/` is pure — it imports nothing from adapters, the API layer, SQLAlchemy or
the network, and never calls `date.today()`. That rule is enforced by a test, and
it is why the whole retrieval and grounding logic is testable without a database
or a model.

---

## See also

* `SPEEDUP.md` — why each step costs what it costs, and what was tried
* `DECISIONS.md` — every resolved ambiguity, with reasons
* `RUNNING.md` — how to run it
* `TESTING.md` — the four test tiers
