# LGU Knowledge Base (`lgu-kb`)

Local, offline retrieval over City of Butuan ordinances. Single municipality, no
tenancy, no cloud services, no Docker. See `SYSTEM.md` for how the system is
put together and what happens on upload, `PIPELINE.md` for how a question becomes
a cited answer, `DECISIONS.md` for every resolved ambiguity, and `TESTING.md`
for the test tiers.

> **Status: all three phases built, pending GATE sign-off.** Vector, keyword and
> exact-reference retrieval fuse through weighted RRF, then cross-encoder rerank
> and a citation-guarded answer. The service catalog runs beside that pipeline —
> never through it — and renders as structured cards.

## Setup

```bash
make install        # Python 3.12 venv + dependencies
make install-web    # npm dependencies
make test-db        # create lgu_kb_test (never touches lgu_kb)
make migrate        # migrate the development database
make check          # lint + type-check + 1120 Python tests + 77 web tests
```

## Running it

```bash
make dev-api        # FastAPI on :8000
make dev-web        # Vite on :5173, proxying /api to :8000
```

* User chat — <http://localhost:5173/>
* Admin — <http://localhost:5173/admin/login> (unlinked; type the URL)
* Health — <http://localhost:8000/api/health>

## Verify the environment

```bash
make probe          # §6.1 environment probe; non-zero exit on any failure
```

It records real values and never substitutes a plausible default: the embedding
dimension is read by embedding a probe string, not taken from model metadata.

## Configuration

Secrets and infrastructure live in `.env` (see `.env.example`). Everything
tunable lives in `system_config` so the admin can change it without a restart.

| Setting | Value | Source |
|---|---|---|
| `lgu_name` | City of Butuan | operator |
| `embed_model` | `bge-m3:latest`, 1024-dim | probed |
| `chat_model` | `llama3.1:8b` | operator |
| `router_model` | `llama3.2:1b` | operator |
| `effectivity_policy` | `immediate` | operator |

Neither model is a thinking model, which is deliberate — but **every** Ollama
call still sends `think: false`, because a thinking model left unconstrained
spends its whole token budget reasoning and returns empty content (DECISIONS
2026-08-05-01). Structured calls pass a real JSON Schema as `format`, with
citation IDs constrained to an `enum` of the labels that actually exist, so a
hallucinated source ID cannot be emitted (DECISIONS 2026-08-05-09).

`effectivity_policy = "immediate"` treats every uploaded ordinance as in force —
uploading asserts the document is on the books, so start dates never suppress
retrieval. **Expiry, supersession and repeal are unaffected** and still decide
status. Set it to `"derive"` for date-driven effectivity; both paths are tested.

## Architecture (§4)

```
core/      pure logic — no I/O, no DB, no network, no framework, no clock
ports/     Protocol definitions: what core needs from the outside world
adapters/  real implementations — Postgres, Ollama, parsers
api/       FastAPI routes: wiring, validation, auth. No logic.
```

Dependencies point inward only, and `tests/unit/test_layering.py` enforces it by
walking the AST of every `core/` module. That rule is what makes chunking,
temporal reasoning, fusion and citation guarding testable with plain function
calls and no fixtures at all.

| Module | Purpose |
|---|---|
| `core/models.py` | Pure dataclasses |
| `core/chunking.py` | Blocks → sections → chunks. Trusts the VLM structure |
| `core/temporal.py` | Dates, effectivity, supersession, status derivation |
| `core/corpus_checks.py` | Pre-ingest validation and directive-content detection |
| `core/query_text.py` | tsquery building, reference detection, accent folding |
| `core/catalog_mapping.py` | Column → field inference. Rules first, LLM second |
| `core/boilerplate.py` | Strips mastheads and attendance rolls before the model |
| `core/fusion.py` | Weighted reciprocal rank fusion |
| `core/llm_output.py` | JSON recovery from thinking-model output |
| `auth.py` | argon2id password hashing |
| `settings.py` / `config.py` | Environment vs. `system_config` |

## Two audiences, two bundles

The user surface is chat only, with **no trace of the admin surface** — no link,
no route hint, nothing in the DOM. The admin UI is a *separate HTML entry point*
(`admin.html`), not a lazy chunk, because a lazy import leaves both a chunk path
and a `modulepreload` hint in the user's HTML that would let browsers prefetch
the admin bundle for every visitor.

`test_user_bundle_purity` builds the real frontend and greps what a visitor to
`/` actually downloads.

## Scripts

```bash
make probe              # environment probe
make validate-corpus    # validate the VLM corpus, report stale overrides
make fixtures           # regenerate synthetic CSV/XLSX fixtures (deterministic)
make hash-password      # write ADMIN_PASSWORD_HASH into .env (prompts, no echo)
make session-secret     # print a fresh SESSION_SECRET
make install-reranker   # one-time ~2.2 GB cross-encoder download (§2.4)
```

`hash_password.py` has no `--password` flag by design: an argument is visible via
`ps` and lands in shell history. It prompts with `getpass` or reads stdin, and
only the hash is ever written.

## Corpus

19 JSON files, 524 records, all City of Butuan ordinances, pre-sectioned by a
vision-model pipeline. Current parse: **1053 sections, 1683 chunks, 109
supersession edges, zero unresolved defects.**

The source corpus in `~/Downloads` is **never modified**. Corrections live in
`data/corpus_overrides.yaml` and apply at ingest, so a re-export cannot silently
undo them and `validate-corpus` reports an override once it goes stale.

## Fixtures

See `tests/fixtures/README.md` for each fixture's purpose and limits. Two are
operator-supplied and deliberately constrained: `philippines_lgu_fixture_gate1.txt`
is a **different LGU** (Passi, Iloilo) and is a TXT-parser fixture only, never
ingested; `service_catalog_fee_data.csv` prices in **USD** and lists this
software's internals rather than government services, so it is a column-mapping
fixture only.
