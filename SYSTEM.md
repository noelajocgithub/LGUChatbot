# The system

What this application is, how it is put together, and what happens when a
document is uploaded. Written for someone who will change the code.

Companion to [PIPELINE.md](PIPELINE.md), which covers the **read** path — a
question becoming a cited answer. This covers the **write** path and everything
structural: the data model, the lifecycles, the concurrency, and every way the
system degrades rather than fails.

Written 2026-08-12 against the running system. Values were read from the live
database and the current source, not recalled.

---

## 1. What it is

A local retrieval system over the ordinances of one city. A resident asks a
question in plain language; the system answers **only** from documents the city
has uploaded, and every claim carries the source it came from.

The design commitment that shapes everything else: **it would rather say "I could
not find that" than guess.** A wrong permit fee sends a resident to City Hall
with the wrong money. That asymmetry is why the citation guard exists, why
catalogue claims may not state a figure the row does not hold, and why an
unanswerable question produces an explicit no-answer naming what *was* retrieved.

Single municipality. No tenancy, no user accounts, one admin.

---

## 2. Shape of the codebase

```
api/app/
  core/          pure logic — imports nothing below
  ports/         the interfaces core and services speak in
  adapters/      everything that touches the world
    postgres/    repositories, retrievers, models
    ollama/      embeddings
    openrouter/  chat + routing
    rerank/      the cross-encoder
    parsers/     JSON, markdown, TXT, CSV, XLSX, PDF
  services/      orchestration: ingest, query, catalog, metadata
  api/           FastAPI routes, deps, session
web/src/
  components/    shared UI
  features/
    chat/        the resident surface
    admin/       the operator surface
```

### The dependency rule, mechanically enforced

`core/` may not import adapters, services, the API layer, SQLAlchemy, Alembic,
`app.settings`, or `app.auth` — and may never call `date.today()`. A test walks
every module in `core/` and fails the build on a forbidden import:

```python
# tests/unit/test_layering.py
FORBIDDEN_IN_CORE = {"app.adapters", "app.api", "app.services", "app.main",
                     "app.settings", "app.auth", "sqlalchemy", "alembic", ...}
```

This is why the whole retrieval and grounding layer — fusion, chunking, temporal
logic, assembly, the citation guard — is testable with no database, no network
and no model. It is also why `today` is a parameter threaded from the caller
rather than read from the clock: a pure function that reads the wall clock is not
testable and not reproducible.

### Ports

Four interfaces, in `ports/`:

| Port | Implementations |
|---|---|
| `RetrieverPort` | vector, keyword, reference, catalogue |
| `EmbeddingPort` | Ollama |
| `ChatPort` | OpenRouter (chat + router roles) |
| `RerankerPort` | cross-encoder, `NullReranker` |

`RetrieverPort` earns its keep most. One shared contract suite runs against
every implementation, so adding a retriever adds **zero** new contract tests —
and a new retriever that misbehaves is caught before its results reach fusion.

---

## 3. Data model

Ten tables. The FK graph matters when deleting anything.

```mermaid
erDiagram
    documents ||--o{ sections : "cascade"
    documents ||--o{ chunks : "cascade"
    sections  ||--o{ chunks : "cascade"
    documents ||--o{ document_supersedes : "cascade"
    documents ||--o| documents : "superseded_by_id (self)"
    documents ||--o{ ingest_jobs : "set null"
    catalog_datasets ||--o{ catalog_fields : ""
    catalog_datasets ||--o{ catalog_rows : ""
```

| Table | Holds | Notes |
|---|---|---|
| `documents` | One uploaded file | `content_hash` is UNIQUE — identical bytes are refused |
| `sections` | The structural tree | Self-referencing `parent_id` |
| `chunks` | Retrieval units | `embedding vector(1024)` — **this is the vector store** |
| `document_supersedes` | Repeal edges | One row per reference; resolves lazily |
| `ingest_jobs` | Upload progress | Written outside the ingest transaction (§6) |
| `query_runs` | Every question asked | Question, answer, router output, full trace, timings |
| `catalog_datasets/fields/rows` | Imported service spreadsheets | Two-phase import |
| `system_config` | Runtime configuration | JSONB; **authoritative** over `config.py` |

Three details that surprise people:

**There is no separate vector index to purge.** Embeddings live on
`chunks.embedding`. Clearing chunks clears the vector store.

**`chunks` carries two generated tsvector columns** — `fts_en` and `fts_simple`.
The `simple` configuration does not stem, which is the only reason Filipino and
Bisaya terms (*kabataan*, *barangay*) are findable; an English stemmer mangles
them.

**`documents.superseded_by_id` is self-referential.** A naive `DELETE FROM
documents` fails on the row another surviving row points at. Anything deleting
documents must null it first — `ResetRepo.clear_documents` does.

---

## 4. The write path

`IngestService._run()`, in order. Every stage writes progress to `ingest_jobs`.

```mermaid
flowchart TD
    U["upload bytes + filename"] --> H{"content_hash<br/>already indexed?"}
    H -->|yes| DUP["DuplicateDocument<br/>job → failed"]
    H -->|no| P["**parse** 10%<br/>registry picks a parser by extension"]
    P --> M["**extract metadata** 30%<br/>LLM + repair retry + fallbacks"]
    M --> C["**chunk** 45%<br/>blocks → sections → chunks"]
    C --> D["create document row<br/>derive status from dates"]
    D --> S["store sections"]
    S --> E["**embed** 60→90%<br/>batches of 16, progress per batch"]
    E --> SU["**supersession** 92%<br/>record + resolve edges"]
    SU --> F["**done** or **needs_review** 100%<br/>link document_id last"]

    style M fill:#e8e6ff,stroke:#6b5fd6
    style E fill:#e8e6ff,stroke:#6b5fd6
```

### 4.1 Duplicate check

`content_hash` (sha256 of raw bytes) is UNIQUE. Re-uploading identical bytes
raises `DuplicateDocument` naming the existing document. Note this is *bytes*,
not content: the same ordinance exported twice by different tools produces two
documents, which is how eight ordinances once ended up indexed twice.

### 4.2 Parse

`ParserRegistry` dispatches on extension: `.json` (the VLM pipeline format),
`.md`/`.markdown`, `.txt`, `.csv`, `.xlsx`/`.xlsm`, `.pdf`. Each returns a pure
`ParsedDocument` of `Block`s, so parser tests are file-in / structure-out with no
database.

For the VLM JSON corpus the **section tree is taken from the source, not
re-derived** — the pipeline already states `legal_title / chapter / article /
section`, and re-deriving structure the source states can only disagree with it.

> **Markdown holds a trap worth knowing.** A blank line is a paragraph break, not
> a topic change. The parser once emitted a block per blank line, so a
> headingless export became one section and one chunk per line — median chunk
> **56 tokens** against a 450 target, 75.7% under 100, across 96% of the corpus.
> `pack_paragraphs` now groups paragraphs to ~300 tokens; headings and tables
> still break a block.

### 4.3 Metadata extraction

The only LLM call in the write path. `MetadataService.extract` runs: extract →
repair retry if unparseable → `filename_fallback`. It **never raises**.

Everything that can be decided without a model is:

- **Status is derived in code**, never taken from the LLM (§5.1).
- **The reference number is extracted, not trusted.** The model returns the whole
  phrase as often as the number ("City Ordinance No. 6796-2022"), so whatever it
  returns is run through the same pattern the retriever matches on. If that
  yields nothing, the document masthead is tried, then the filename. A stored
  value can never be one the app would not recognise.
- **Supersession references are parsed from the text**, because a repealing
  clause names several ordinances at once.

### 4.4 Chunk

`chunk_document` with `chunk_target_tokens=450`, `chunk_max_tokens=700`,
`chunk_overlap_tokens=60`. Chunks never cross a section boundary — which is why
a parser that invents 343 sections produces 343+ chunks regardless of the target.

### 4.5 Embed

Batches of `embed_batch_size=16` through `bge-m3` on Ollama. Progress and item
counts are written per batch, which is what the admin card renders as
"Embedding chunk 370 of 598". A failure names the chunk ordinal.

### 4.6 Supersession

Edges are stored per reference and resolve **lazily**: a reference to an
ordinance not yet uploaded is recorded now and linked when it arrives, so a later
upload can retroactively demote an earlier one. `resolve_all()` runs after every
ingest for exactly that reason.

### 4.7 Completion

State becomes `done`, or `needs_review` when confidence is low or a supersedes
reference is unresolved.

> **`document_id` is linked last, and the ordering is load-bearing.** It is
> written on the ingest's own session (the document it references is not
> committed yet, so no other connection could satisfy the FK), which takes a row
> lock on `ingest_jobs`. Any progress update after that point comes from the
> progress session and blocks on the lock — while the ingest waits for that
> update to return. That deadlock froze an ingest at 45% permanently. **Nothing
> may touch the job row after that line.**

---

## 5. Lifecycles

### 5.1 Document status

```mermaid
stateDiagram-v2
    [*] --> active: derive_status()
    [*] --> expired: expiry_date passed
    [*] --> draft: not yet effective
    [*] --> unknown: extraction failed
    active --> superseded: a later ordinance repeals it
    active --> expired: expiry_date passes
```

Derived in `core/temporal.py` from dates, doc type and the effectivity policy —
**never from the LLM**. Under the operator's `immediate` policy (DECISIONS
2026-08-04-13) an uploaded ordinance is treated as in force: uploading it asserts
it is on the books, so the not-yet-effective state is not inferred from dates.

Validity is a **closed** interval: an ordinance expiring 31 December is in force
*through* 31 December, matching Philippine convention. One constant,
`INCLUSIVE_VALIDITY`, controls it.

### 5.2 Ingest job

```
queued → parsing → extracting_metadata → chunking → embedding → done
                                                             ↘ needs_review
   (any stage) ────────────────────────────────────────────→ failed
```

`needs_review` means low extraction confidence or an unresolved supersedes
reference. The Library tab turns on its "needs review only" filter automatically
when that queue is non-empty.

### 5.3 Temporal mode

`current` (default) filters to what is in force at `as_of`; `historical` looks at
what applied then; `any` disables the filter. Chosen by the router, applied as
SQL predicates **before** the ANN scan — over-fetching and filtering afterwards
would either miss results or read most of the index.

---

## 6. Concurrency and transactions

Three things share the process, and the interactions are where the sharp edges
are.

**The ingest lock.** `IngestLock` serialises ingest against chat. It is a memory
constraint expressed as a lock, not fastidiousness: the resident chat model plus
the 2.2 GB cross-encoder will not fit alongside a bulk embed job in 16 GB. It is
non-blocking on purpose — a chat request during an ingest is refused immediately
with 409, never queued behind a job that may run for minutes.

**Consequence worth internalising: any ingest hang takes chat down with it.**

**The progress side-channel.** Ingest runs in one transaction that commits at the
end, so a progress update written on that session is invisible to every other
connection until the upload has already finished — the admin card would sit empty
and jump to done. `JobRepo` therefore takes a `progress_factory` and writes
progress on its **own** committed session, outside the ingest transaction.

Two consequences, both deliberate:

- The job row is created outside the transaction too. It must be: a separate
  session cannot see a row the ingest has not committed, so `session.get` returns
  `None` and every update silently no-ops. That happened — the job sat at
  `queued / 0%` through a successful ingest.
- A failed ingest leaves a job row explaining how far it got, instead of rolling
  the evidence back with the work.

**Request sessions** are opened per request and committed once at the end
(`api/deps.py`). Tests run inside a transaction that is rolled back, and
`progress_factory` is `None` there so nothing escapes it.

---

## 7. How it degrades

Nothing here is an outage. Each is a path the system takes to keep answering.

| Failure | What happens | How you see it |
|---|---|---|
| Router model fails or returns junk | Deterministic heuristic takes over | `router fallback fired` in the trace |
| Cross-encoder unavailable | `NullReranker`, fusion order preserved | `NullReranker active` note |
| Every claim fails the guard | Explicit no-answer naming what *was* retrieved | `all claims dropped` note |
| Ingest running | Chat refused with 409 | Indexing banner, a product state not an error |
| OpenRouter slow or hanging | Abandoned at 90s | `did not respond within 90s` |
| Ollama down | Embedding fails; keyword + reference still work | `openrouter`/health component |
| Duplicate upload | Refused, naming the existing document | Per-file error in the upload result |
| Retrieval filtered to nothing | Retried with filters relaxed | `retrieval_relaxed` stage in the trace |

> **The degradation is quiet by design, which is its own hazard.** A degraded
> router still answers. Check the query log's `router fallback` and the per-step
> timings rather than waiting for an outage.

### The bounded-request rule

`urlopen(timeout=...)` bounds each socket operation, **not** the request. A
server that trickles keepalive bytes resets that clock on every read, so a call
can hang indefinitely without breaching the socket timeout. One did: a 6 KB
document sat in metadata extraction for over ten minutes holding the ingest lock
and an open transaction.

Every outbound client now routes through `adapters/deadline.py`, and
`tests/adapters/test_network_deadlines.py` hangs a fake socket and requires each
client to give up. Adding a client without a hang test fails the build.

---

## 8. Configuration

Two stores, and which is authoritative matters.

| | `.env` | `system_config` |
|---|---|---|
| Holds | Secrets, infrastructure: DB URL, API keys, hosts, admin hash | Everything tunable: model roles, chunk sizes, RRF weights, thresholds |
| Changed by | Editing the file, then restarting | Admin UI or API; applied live |
| Authoritative | Yes, for what it holds | **Yes — over `config.py`** |

> **`config.py` holds seeds, not settings.** The migration writes them once;
> after that the stored row wins. Editing `CHAT_MODEL` in `config.py` changes
> nothing for an existing database — which is why moving the chat role to
> OpenRouter needed migration `0004`, not an edit.

---

## 9. Security model

- **One admin.** Username plus argon2id hash in `.env`. The plaintext never
  touches the file — `make hash-password` prompts via `getpass` and takes no
  `--password` flag, because an argument is visible to `ps` and lands in shell
  history.
- **Sliding 8-hour session cookie**, re-issued on every authenticated request.
- **Every admin route depends on `require_admin`.** A test walks the route table
  and fails on any that does not, so a new route cannot be added unguarded.
- **Login is timing-safe about usernames** — the password is verified even when
  the username is wrong, so response timing does not reveal which accounts exist.
- **The user and admin bundles are separate HTML entry points**, not lazy chunks.
  A lazy import would leave a chunk path and a `modulepreload` hint in every
  visitor's HTML. `test_user_bundle_purity` builds the real frontend and greps
  what a visitor to `/` actually downloads.

**Not hardened for public exposure.** Binds localhost, no TLS, no rate limiting,
one account. See `RUNNING.md` §9.

---

## 10. What this system is not

Stating these because each is a reasonable thing to assume:

- **No conversation memory.** Each question is independent.
- **No agent loop.** One router call, one generation call. No tool use.
- **No query cache.** Every question runs the whole pipeline.
- **No fine-tuning.** Every model is used as published.
- **No web access.** It answers from the uploaded corpus only.
- **Not fully offline.** Chat and routing are hosted; ingest, keyword and
  reference search are not.

---

## 11. Where to look

| Concern | File |
|---|---|
| Ingest orchestration | `api/app/services/ingest_service.py` |
| Query orchestration | `api/app/services/query_service.py` |
| Metadata extraction | `api/app/services/metadata_service.py` |
| Chunking, sections | `api/app/core/chunking.py` |
| Status, dates, supersession | `api/app/core/temporal.py` |
| Citation guard | `api/app/core/citations.py` |
| Fusion | `api/app/core/fusion.py` |
| Request deadlines | `api/app/adapters/deadline.py` |
| Repositories, reset | `api/app/adapters/postgres/repositories.py` |
| Schema | `api/app/adapters/postgres/models.py` |
| The dependency rule | `tests/unit/test_layering.py` |

---

## See also

- [PIPELINE.md](PIPELINE.md) — the read path, retrievers, fusion, the guard
- [SPEEDUP.md](SPEEDUP.md) — where the time goes, and what was tried and rejected
- [PROMPTS.md](PROMPTS.md) — every prompt and where it fires
- [RUNNING.md](RUNNING.md) — setup, operation, troubleshooting
- [DECISIONS.md](DECISIONS.md) — every resolved ambiguity, with reasons
- [TESTING.md](TESTING.md) — the four test tiers
