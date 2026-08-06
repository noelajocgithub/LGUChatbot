# Testing

Four tiers (§5.1). L1–L3 are automated and must be green at every GATE. L4 is
the manual checklist a human walks at each GATE.

| Tier | Location | Dependencies | Speed | Command |
|---|---|---|---|---|
| **L1 pure unit** | `tests/unit/` | none | < 1 s | `make test-unit` |
| **L2 adapter** | `tests/adapters/` | test Postgres, fakes | seconds | `make test-adapters` |
| **L3 pipeline** | `tests/pipeline/` | test Postgres, fakes | seconds | `make test-pipeline` |
| **L4 manual smoke** | GATE checklists | real Ollama, real corpus | minutes | by hand |
| **Frontend** | `web/src/**/*.test.tsx` | jsdom, MSW | ~1 s | `make test-web` |

`make check` runs lint, type-check, every Python tier and the frontend suite.

**No test at any tier may call Ollama or HuggingFace.** Real-model behaviour is
verified only by the L4 checklists, where a human is watching.

## First-time setup

```bash
make install         # Python deps into .venv
make install-web     # npm deps
make test-db         # create lgu_kb_test with extensions (idempotent)
make test
```

The test database is created and migrated automatically by the session fixture,
so `make test-db` is only needed if you want to inspect it by hand. The
**development** database `lgu_kb` is never touched by tests.

## How the database fixtures work (§5.3)

* A **session-scoped** fixture runs Alembic once against `lgu_kb_test` with
  `EMBED_DIM=64`. Small vectors keep HNSW builds instant, and this exercises the
  §2.3 discovered-dimension mechanism as a feature rather than mocking it.
* A **function-scoped** `db_session` opens a connection, begins a transaction,
  and **rolls back** afterwards. Tests never see each other's data and no
  cleanup code is needed. Code under test may call `commit()` freely — the
  session joins the outer transaction with a savepoint.
* `test_migrations_run_cleanly_from_empty_to_head` creates a throwaway database
  and migrates it up and back down, because the rollback fixture would otherwise
  hide migration breakage.

Seeding goes through `app/testing/builders.py`, never raw SQL, so a schema change
surfaces at the builder rather than in fifty test functions.

## The fakes (§5.2)

They live in `api/app/testing/`, not in `tests/`, so the admin UI can run against
them to answer "is retrieval broken, or is Ollama broken?", and so they stay
under the same lint and type-check as production code.

* **`DeterministicEmbedding`** — a hashing bag-of-tokens embedder, *not* random
  noise. Random vectors make ranking arbitrary, so ordering assertions would
  assert nothing. This gives real lexical similarity: "business permit fee"
  genuinely scores closer to a permit-fee chunk than to a garbage-collection
  chunk. Default `dim=64`.
* **`ScriptedChat`** — `(matcher, response)` pairs. **Raises on no match.** A
  silent default would let a broken prompt pass every test in the suite.
* **`ScriptedReranker`** / **`IdentityReranker`** — force rerank order without a
  model.
* **`FixedClock`** — every temporal test states its own "today".

The fakes have their own tests in `tests/unit/test_fakes.py`: a fake that is
silently broken poisons every suite above it.

## Adding a golden query

Append one entry to `tests/fixtures/golden_queries.yaml`; a single parameterised
test walks the file. Capturing a bad answer found during real use as a permanent
regression test should take a minute, not a new test function.

```yaml
- id: permit_fee_current
  query: "how much is a business permit"
  as_of: 2026-03-01
  expect_top_k_contains: [ORD-2024-08]
  expect_absent: [ORD-2022-11]        # superseded — must not surface as current
  expect_answer_mentions_status: false
```

## Adding a retriever to the contract suite (§5.4)

`tests/adapters/test_retriever_contract.py` is parameterised over
`RETRIEVER_IMPLEMENTATIONS`. Adding a retriever means implementing
`RetrieverPort` and appending it to that list — **no new contract test code**.
The whole suite then runs against it: limit, monotonic scores, contiguous ranks,
no duplicates, empty query, temporal filtering, doc-type filtering, determinism.

Implementation-specific behaviour goes in a sibling file
(`test_vector_retriever.py`, `test_keyword_retriever.py`, …).

## Structural tests (§5.7)

Cheap, and they stop the architecture decaying:

* **Layering** (`tests/unit/test_layering.py`) — walks the AST of every module
  under `core/` and asserts none imports `adapters`, `api`, SQLAlchemy, httpx,
  FastAPI, `os`, or `pathlib`; that none calls `date.today()`; and that none
  performs file I/O.
* **Admin route coverage** (`tests/adapters/test_admin_routes_guarded.py`) —
  enumerates the router and asserts every `/api/admin` path depends on
  `require_admin`, then confirms each really returns 401 anonymously. It also
  cross-checks its own route walk against the OpenAPI schema, so a FastAPI
  upgrade that changes router nesting fails loudly instead of making every
  assertion pass over an empty list.
* **User bundle purity** (`tests/adapters/test_user_bundle_purity.py`) — builds
  the real frontend and greps what a visitor to `/` downloads for the string
  `admin`. Marked `slow`; skipped when `web/node_modules` is absent.
* **Config completeness** — every §12 key exists in `system_config` after
  migration, with the documented default and the right JSON type.

## Running a subset

```bash
.venv/bin/python -m pytest tests/unit/test_temporal.py -q
.venv/bin/python -m pytest -k "supersede" -q
.venv/bin/python -m pytest -m "not slow" -q     # skip the frontend build
npm --prefix web run test:watch
```

## What is deliberately not tested (§5.9)

No snapshot tests of whole pages — they break on every design tweak and assert
nothing meaningful. No coverage percentage target — an arbitrary number invites
tests written to satisfy the number. No mocking of `core/` functions; they are
pure, so call them. No end-to-end browser automation; that is what the L4
checklists are for.
