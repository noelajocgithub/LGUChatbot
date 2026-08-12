# DECISIONS

  

Running log of resolved ambiguities and discovered environment facts, per

BUILD_SPEC §0 rule 7. One dated entry per decision. Newest last.

  

---

  

## Phase 0 — environment probe (2026-08-04)

  

**2026-08-04-01 — Toolchain probed, all requirements met.**

Python 3.12.13 (Homebrew; system `python3` is 3.9.6, so the venv is mandatory),

Node v24.16.0, npm 11.13.0, `uv` 0.11.22. PostgreSQL 16.14 (Homebrew), server

reachable. Extensions available: `vector` 0.8.5 (≥ 0.7 required ✓), `pg_trgm`

1.6, `unaccent` 1.1 — none installed into a database yet. Hardware: Apple M5,

16 GB unified memory, 146 GB free. No probe failed; nothing was substituted.

  

**2026-08-04-02 — Ollama models inventoried; `bge-m3` present.**

`bge-m3:latest` is pulled — the §2.3 first preference, chosen for its

multilingual coverage of the Filipino and Bisaya passages. **Embedding

dimension = 1024**, read from the model metadata (`embedding_length`), to be

re-confirmed by embedding a probe string before the migration is written.

Other embedders: `nomic-embed-text` (768). Chat candidates: `gemma4:12b`

(7.56 GB), `qwen3.5:9b` (6.59 GB), `llama3.1:8b` (4.92 GB), `qwen3.5:4b`,

`nemotron-3-nano:4b`, `qwen3.5:2b`, `qwen3.5:0.8b` (1.04 GB), `gemma4:e4b`,

`gemma4:e2b`.

  

*Open:* chat/router role assignment is **not yet decided**. Note for that

decision: `llama3.1:8b` is the only non-thinking instruct model available;

every `qwen3.5` and `gemma4` emits reasoning tokens, which must be stripped

before the strict-JSON contracts in §7.3, §7.5 and §7.8 will parse reliably.

  

---

  

## Corpus reconnaissance (§6.1a) — 2026-08-04

  

**2026-08-04-03 — The corpus is pre-sectioned JSON, not PDFs. Structure is

trusted, not re-derived.** *(operator decision — Option 1)*

  

`/Users/noelajoc/Downloads/Cleaned Data VLM pipeline 2/` holds **19 JSON files,

524 records, 2.6 MB — all City of Butuan ordinances**. No PDF, CSV, XLSX or TXT

is present. Every record shares one schema:

  

```json

{"ordinance_no": "6815-2023", "title": "AN ORDINANCE ADOPTING ...",

"legal_title": "TITLE IX. HEALTH", "chapter": "CHAPTER I GENERAL PROVISIONS",

"article": "ARTICLE I TITLE, CREATION, COVERAGE AND SCOPE", "section": "1-4",

"part": null, "total_parts": null, "text": ["Section 1. TITLE. ...", "..."]}

```

  

**Decision:** the §7.2 ordinance regex splitter is **not** used. The section

tree is built directly from the pipeline's structural fields

(`core/chunking.py: build_sections`). Rationale: re-deriving structure the

source already states can only produce disagreement with it, and the pipeline's

version is authoritative. `metadata_source='pipeline'` for title, reference

number and heading path; the §7.3 LLM pass is reserved for the fields the

records genuinely lack (dates, doc_type).

  

Three findings that changed the design, none of which were in the spec's

assumptions:

  

1. **The hierarchy is four levels, not three.** `legal_title` is not null

padding — it holds 18 distinct real values (`TITLE IX. HEALTH`,

`TITLE III. BARANGAY AFFAIRS AND DEVELOPMENT`, …) and sits *above* `chapter`

in Philippine legal codes. `LEVELS = (legal_title, chapter, article, section)`.

2. **The hierarchy is sparse.** All 14 populated combinations of the four

fields occur: chapter without article (60 records), article without chapter

(37), section alone (12), and 14 records with every field null (preamble,

WHEREAS clauses, signature blocks). Absent levels are skipped, not assumed.

3. **`part`/`total_parts` marks VLM output-length splits, not legal divisions.**

21 records across 9 sections carry them; each run has an identical structural

key and was cut at roughly 15 000 characters. These are rejoined in `part`

order before chunking (`merge_split_parts`), because a section cut at an

arbitrary character offset means nothing legally.

  

`heading_path` uses short labels — `"CHAPTER I > ARTICLE I > Section 1-4"` — as

specified. The full name (`"CHAPTER I GENERAL PROVISIONS"`) is retained on

`Section.heading`, since the path is a breadcrumb for the citation stamp and

full chapter titles make it unreadable.

  

Result on the real corpus: 19/19 files parse to **1053 sections / 1683 chunks**,

no chunk over 592 tokens (hard max 700).

  

**2026-08-04-04 — Token counting is injected, not imported into `core`.**

`tiktoken` reads a BPE file from disk and, on a cold cache, from the network.

Importing it into `core/chunking.py` would break the §4.1 dependency rule and

make chunking untestable offline. `chunk_text` therefore takes a

`count_tokens: Callable[[str], int]`, defaulting to a pure character/word

heuristic (`estimate_tokens`, ~4.1 chars per token for legal English). The

adapter layer injects the real `cl100k_base` counter in production. Token

counts are approximate and used **only** for sizing chunks — never for

truncating against a real model's context limit.

  

---

  

## Temporal semantics

  

**2026-08-04-05 — `expiry_date == as_of` means still valid (inclusive).**

*(provisional — needs operator confirmation at GATE 0)*

  

`INCLUSIVE_VALIDITY = True` in `core/temporal.py`: validity is the closed

interval `[effective_date, expiry_date]`. An ordinance effective 24 January is

in force on 24 January; one expiring 31 December is in force through

31 December. This matches Philippine legal convention.

  

**This contradicts BUILD_SPEC §4.3 contract item 7**, which says `current` mode

excludes documents "whose `expiry_date` is on or before `as_of`". That line

needs correcting to "before `as_of`" if this decision stands. Both sides of both

boundaries are covered by tests, and the behaviour is controlled by that single

constant, so reversing the decision is a one-line change.

  

**2026-08-04-06 — Relative effectivity is derived in code; publication-anchored

dates are marked approximate.**

  

No document in this corpus states an absolute effective date. All 17 that have

an effectivity clause state an *offset*: "shall take effect ten (10) days after

its approval", "fifteen (15) days following its publication". `core/temporal.py`

parses the clause and derives the absolute date from the approval date.

  

Two honesty constraints fall out of the real data:

  

* **11 of 19 clauses anchor on publication, and no document states its

publication date.** The approval date is used as a proxy, which yields the

*earliest* the ordinance could have taken effect. Those records set

`effective_date_is_approximate = True` and carry a note saying so. They must

not be presented to users as authoritative.

* **2 clauses are genuinely indeterminate** — "shall take effect after

compliance with the required publications and posting" (7026-2023, 7259-2025).

No date is derivable, so none is invented; `offset_days` is `None` and the

document routes to `needs_review`.

* **2 documents (3707-2011, 3623-2010) have no effectivity language at all.**

  

Coverage as of 2026-08-04: 4 exact, 11 approximate, 2 indeterminate, 2 absent.

  

**2026-08-04-07 — The document's *own* effectivity clause must be isolated

before parsing.** "Effectivity" and "take effect" appear repeatedly in

transitory provisions describing deadlines for *other* obligations ("within

ninety (90) days from the effectivity of this Ordinance, the CTIIPO shall…").

Reading the first match gives the wrong answer on 10 of 19 documents.

`find_effectivity_clause` prefers text following an `EFFECTIVITY` section

heading and falls back to the *last* "take effect" occurrence.

  

---

  

## Schema

  

**2026-08-04-08 — `supersedes_reference` is a list, not a string.**

*(operator decision)*

  

Renamed `supersedes_references: list[str]`. Real repealing clauses name several

ordinances at once — "including SP Ordinance Nos. 817-1990 and 6332-2021" — and

collapsing them to one silently loses supersession edges. The corpus yields

**109 edges across 19 documents**; ordinance 6796-2022 (Code of General

Ordinances) alone repeals 57. A single-valued field would have discarded 90 of

those.

  

Two implementation notes worth keeping:

  

* Extraction is scoped to **windows around repeal/amend trigger words**, not to

sentences. Sentence splitting severs "Ordinance Nos." from its numbers, and

the numbers routinely *precede* the trigger ("Ordinance Nos. X and Y, which

are inconsistent … shall be repealed"), so the window is two-sided.

Windowing also keeps the hundreds of incidental citations of national statutes

(RA 7160 etc.) out of the supersession graph.

* A document's own reference number is excluded from its edges, so a masthead

mention cannot create a one-node cycle.

  

---

  

## Data defects

  

**2026-08-04-09 — One corpus file has a wrong `ordinance_no` *and* a garbage

`title`; both patched declaratively.**

  

`Ord._7121-2024-_Franchise_Code_of_Butuan_City_3.json` reports

`ordinance_no: "6331-2021"`. Both the filename and the document's own masthead

independently read **7121-2024**; `6331-2021` is an ordinance cross-referenced

in the body that leaked into the field. The masthead is garbled as

`"ORDINA 7121-2024"` — the VLM dropped `NCE NO.` — which is the likely cause of

the extractor falling through to a stray reference.

  

The `title` field on the same file is also wrong: it holds a prose fragment

(`"an ordinance, within forty-five (45) working days from receipt of the

Indorsement…"`) rather than the masthead title. The correct title is

`"AN ORDINANCE ESTABLISHING THE FRANCHISE CODE OF BUTUAN CITY, AND FOR OTHER

PURPOSES"`.

  

**The source corpus in `~/Downloads` is not modified.** The correction lives in

`data/corpus_overrides.yaml` and is applied at ingest. Rationale: a re-export

from the VLM pipeline cannot silently undo the fix, the patch stays visible in

review, and `validate_corpus.py` reports an override as **stale** once the

upstream data no longer trips the check.

  

Scan result: **18 of 19 files are clean**; this is the only defective one.

  

---

  

## Fixtures

  

**2026-08-04-10 — Synthetic CSV/XLSX fixtures generated; all content is

invented.** *(operator request)*

  

`api/scripts/make_fixtures.py` is deterministic — no randomness, no clock — so

the outputs are committed and any diff is a deliberate change. Two families:

  

* `tests/fixtures/corpus/` — GATE 1 item 2, the **prose** path:

`ordinance_register.csv` and `ordinance_register.xlsx` (2 sheets, with a gap

row between data rows to exercise "skip empty rows"). Carry the requested

fields `ordinance_no`, `title`, `approval_date`, `lgu_name`, `status`, and

span every `derive_status` branch — active, superseded, expired, draft

(not-yet-effective), unknown.

* `tests/fixtures/catalog/` — Phase 3, the **structured** path:

`services_catalog_en.csv`, `services_catalog_fil.csv` (utf-8 **with BOM**, to

exercise the §7.1 `utf-8-sig` sniff) and `permits_catalog.xlsx`. The three

files share **no column names**, and the same semantic role appears as

`Fee` / `Halaga` / `Amount` — which is what §9.2's mapping rules must

collapse. Includes ₱-prefixed values for money-type sniffing and a row past

its `valid_until` for the `active = false` rule.

  

Ordinance numbers reuse real Butuan series so cross-referencing behaves

realistically, but **all fees, offices, requirements and processing times are

invented and must never be quoted as fact about the City of Butuan.**

  

*Still outstanding for GATE 1 item 2:* a `.txt` fixture. JSON is covered by the

real corpus; CSV and XLSX are covered here.

  

---

  

## Operator decisions — 2026-08-04 (round 2)

  

**2026-08-04-11 — LGU name is `"City of Butuan"`.** Seeded in

`app/config.py: LGU_NAME` and `SYSTEM_CONFIG_DEFAULTS["lgu_name"]`. This is the

form the ordinance bodies themselves use ("the City of Butuan", "Lungsod ng

Butuan"), and it reads correctly injected into the answer system prompt.

Resolves §14.2.

  

**2026-08-04-12 — Chat model is `gemma4:e2b`; router is `qwen3.5:0.8b`.**

  

`gemma4:e2b` — 7.16 GB on disk, 5.1B parameters — is the operator's choice.

Two consequences to keep in view:

  

* **It is a thinking model.** So is every other small model on this machine, so

this was unavoidable rather than a cost of the choice. Reasoning tokens break

`json.loads`, and §7.3 metadata extraction, §7.5 routing and §7.8 answer

generation all depend on strict JSON. `core/llm_output.py` handles it:

`extract_json()` strips `<think>` wrappers (closed *and* unclosed), unwraps

code fences, and scans for the first balanced, string-aware JSON value. Every

structured-output call must go through it. 24 unit tests cover it.

* **Memory (§2.6).** 7.16 GB chat + ~2.2 GB cross-encoder ≈ 9.4 GB resident of

16 GB. Workable, but it makes the "never run ingestion and chat concurrently"

lock load-bearing rather than merely tidy, and the embed model's

`OLLAMA_KEEP_ALIVE=0` during interactive use is not optional.

  

Router is `qwen3.5:0.8b` (1.04 GB) — the smallest instruct model available, per

§2.3's "router = smallest". Not separately specified by the operator; flag if a

different assignment is wanted. Resolves §2.3 for chat.

  

**2026-08-04-13 — All uploaded ordinances are treated as effective immediately.**

  

`EFFECTIVITY_POLICY = "immediate"` (`app/config.py`, mirrored as

`core.temporal.DEFAULT_EFFECTIVITY_POLICY`). Uploading a document asserts that

it is on the books, so effectivity is not inferred from dates:

  

* `is_effective()` returns `True` unconditionally; the not-yet-effective →

`draft` branch never fires, so `draft` is reachable only by admin action.

* `effective_date` is set to the approval date, falling back to the enactment

date, and is **never** approximate or future-dated.

* Nothing routes to `needs_review` for effectivity alone — the 2 indeterminate

clauses (7026-2023, 7259-2025) and 2 clauseless documents (3707-2011,

3623-2010) all ingest as in force.

  

**Expiry, supersession and repeal are untouched by this** and still decide

status. They carry the temporal correctness the system exists for; this policy

only removes the start-date question, which for a corpus of currently-effective

ordinances was producing review noise for no retrieval benefit. An explicit

test asserts all four of those branches still fire under the policy.

  

This **supersedes part of 2026-08-04-06**: the derivation code and its

approximate-date marking remain built and tested, and the parsed clause is still

recorded on the document so the admin inspector can show that an ordinance says

"fifteen (15) days following its publication" — the policy suppresses the

*effect*, not the *evidence*. Setting `EFFECTIVITY_POLICY = "derive"` restores

the old behaviour; both paths are covered by tests.

  

It also makes 2026-08-04-05 (the `expiry_date == as_of` boundary) narrower in

scope — the `effective_date == as_of` half no longer arises in practice. The

expiry half still stands as provisional.

  

**2026-08-04-14 — LGU services and fee schedule generated as a normalised pair.**

  

`tests/fixtures/catalog/lgu_services.csv` (15 services) and

`lgu_service_fees.csv` (22 fee lines), joined on `service_code`. Two files

rather than one wide table because that is how LGU data actually arrives — a

Citizen's Charter and a Revenue Code fee schedule — and because the

relationship is genuinely one-to-many: a building permit carries a base fee, a

per-square-metre assessment and a plan review fee, and flattening those into a

single "Fee" column would misstate the cost.

  

`requires_fee` on the service row states whether fee lines should exist.

Referential integrity is asserted in **both** directions — no orphan fee rows,

no paying service without fees, no free service carrying fees — so the two

files cannot drift apart. `fee_type` spans `base`, `processing`, `penalty`,

`surcharge`. Every `legal_basis` points at an ordinance actually in the

ingested corpus, so a service answer can cite the ordinance that authorises the

fee.

  

Includes SVC-010 (delayed birth registration) with `requires_fee = no` and

`legal_basis = 7340-2026` — the real corpus ordinance suspending those fees —

and SVC-015, lapsed in 2023, for the `valid_until` → inactive rule.

  

As with all fixtures: **fees, offices, processing times and requirements are

invented** and must never be quoted as fact about the City of Butuan.

  

---

  

## Operator decisions — 2026-08-04 (round 3)

  

**2026-08-04-15 — Router model confirmed as `qwen3.5:0.8b`.** Resolves the open

item from 2026-08-04-12. Final assignment: embed `bge-m3:latest` (1024-dim),

chat `gemma4:e2b`, router `qwen3.5:0.8b`. Both chat and router are thinking

models, so all structured-output calls route through

`core.llm_output.extract_json`.

  

**2026-08-04-16 — `expiry_date == as_of` confirmed as still valid.**

`INCLUSIVE_VALIDITY = True` stands; 2026-08-04-05 is no longer provisional.

  

*Assumption on record:* the operator answered "as of now", which was read as

"keep the current setting". If that meant something else, the behaviour is one

constant in `core/temporal.py` and both sides of the boundary are already

tested, so reversing it is a one-line change with no test rewrite.

  

**BUILD_SPEC §4.3 contract item 7 needs correcting** to match: it currently

reads "whose `expiry_date` is on or before `as_of`" and should read "before

`as_of`". Flagged here because the retriever contract suite (§5.4) will be

written against that wording in Phase 1.

  

**2026-08-04-17 — Admin credentials generated. Password is weak by policy, and

that is the operator's call.**

  

`ADMIN_USERNAME=admin` and an argon2id `ADMIN_PASSWORD_HASH` are in `.env`

(mode `600`, gitignored). Verified: the correct password authenticates; wrong,

empty, and malformed-hash inputs all fail closed.

  

`api/scripts/hash_password.py` generates the hash. Design points that matter:

  

* **No `--password` flag exists.** A password passed as a command argument is

readable by any user on the machine via `ps` and is written to the shell

history file. The script prompts with `getpass` (no echo) or reads stdin.

* The plaintext is never printed, logged, or written to disk — only the hash.

* `--write-env` rewrites the single `ADMIN_PASSWORD_HASH` line and preserves

every other line, so operator edits to `.env` are not silently discarded.

* The generated hash is verified before being emitted, so a broken hash cannot

be written and discovered later at the login screen.

  

The chosen password trips two of the advisory checks in `auth.password_warnings`

(contains "password", and the `admin`/common-string rule). The warning was

printed at generation time and the hash was written anyway — the checks are

advisory by design. The threat model here is someone with access to this

machine, not credential stuffing against an exposed endpoint: the app is

local-only, single-account, with no registration and no network exposure.

  

Two things worth knowing rather than acting on:

  

* The password was typed into a chat transcript, so it should be treated as

known outside the machine. Rotating it is

`python api/scripts/hash_password.py --write-env`, and no other file changes.

* `SESSION_SECRET` in `.env` is still empty and must be filled before the login

route exists, or sessions will be forgeable. Generate with

`python -c "import secrets; print(secrets.token_urlsafe(48))"`.

  

---

  

## Operator decisions — 2026-08-04 (round 4)

  

**2026-08-04-18 — `SESSION_SECRET` supplied.** Present in `.env`, 64 characters.

Closes the open item from 2026-08-04-17. `.env` now holds all three auth values

(`ADMIN_USERNAME`, `ADMIN_PASSWORD_HASH`, `SESSION_SECRET`) at mode `600`.

  

**2026-08-04-19 — No brand seal. §11 defaults are final.** Resolves §14.1: the

institutional palette in §11.1 plus a text wordmark, no seal or logo. All brand

values still land in `web/src/design/tokens.ts` for one-file replacement should

a seal appear later. No need to re-ask at GATE 1.

  

**2026-08-04-20 — Operator-supplied TXT fixture accepted for the parser, but

not for the corpus.**

  

`philippines_lgu_fixture_gate1.txt` → `tests/fixtures/corpus/`. Closes GATE 1

item 2's TXT gap: it exercises the §7.1 heading heuristics well (ALL-CAPS banner

lines under 80 chars, bracketed `[SECTION n: ...]` headings, `Key: Value` runs),

and its fees are correctly in pesos.

  

Two constraints are now pinned by tests:

  

1. **It is a different LGU.** The document is the City Government of **Passi,

Province of Iloilo** — not Butuan. This system is single-LGU by design (§7:

no `lgu` column, no tenancy, no LGU filter), so nothing would stop Passi

fees being cited as Butuan law. It stays a parser fixture and must never

enter `lgu_kb`. `test_it_is_a_different_lgu_and_must_stay_a_fixture` records

this next to the file rather than in someone's memory.

2. **Its `[SYSTEM CONFIGURATION & AUTHORIZATION]` block is inert.**

`Target-Route`, `Auth-Guard`, `Embedding-Model` and `Chunking-Strategy` are

document *content* shaped like instructions to the ingester. Uploaded files

are untrusted input; configuration comes from `system_config` and `.env`

only. Notably `Embedding-Model: text-embedding-3-small` names an **OpenAI

cloud model**, and honouring it would violate the local-only constraint (§0)

— which is exactly why document content configures nothing.

  

New: `core.corpus_checks.detect_directive_content` flags configuration- and

instruction-shaped lines as `info` findings, so an operator reviewing a

document can see they were noticed and ignored. Advisory, never blocking,

and tuned against real ordinance prose so it does not cry wolf on

`Office Responsible:` / `Processing Time:` lines.

  

**2026-08-04-21 — Operator-supplied catalog CSV accepted as a mapping fixture

only. It is not LGU data.**

  

`service_catalog_fee_data.csv` → `tests/fixtures/catalog/`. Genuinely useful for

§9.2 because its schema differs from every other catalog fixture — `fee_usd`,

`turnaround_hours`, `billing_unit`, `is_active`, `effective_date` — exercising a

currency-suffixed money column, a numeric duration, a `True`/`False` boolean (a

third boolean spelling after `yes`/`no` and XLSX native booleans), and an

inactive row.

  

It is **not** a Philippine LGU service catalog, on two counts:

  

* **Fees are denominated in USD.** A Philippine LGU charges in pesos. Every

amount and the `currency` column are wrong for the domain.

* **The listed "services" are this software's own internals**, not government

services: *Vector Embedding & Ingestion* (per 10MB), *Reranker Model

Evaluation* (per batch), *Encrypted Archival Storage* (per GB/year), *System

Configuration & Guardrails Audit* (per audit). No citizen transacts with City

Hall for a reranker evaluation. The file reads as a description of the

*project* rather than of the LGU.

  

If imported as a live catalog dataset, "how much is a business permit" could be

answered with "Reranker Model Evaluation, $210" — precisely the confidently-wrong

failure this system exists to prevent. `lgu_services.csv` +

`lgu_service_fees.csv` (2026-08-04-14) remain the service-catalog fixtures, and

`test_it_is_not_lgu_service_data` guards against promotion.

  

`tests/fixtures/README.md` documents every fixture's purpose and limits.

  

---

  

## Phase 0 build — 2026-08-04

  

**2026-08-04-22 — Phase 0 scaffold built. GATE 0 checklist verified.**

  

Schema, migration, auth, both UI shells and the test harness are in place.

**381 Python tests + 20 frontend tests, all green.** Four things worth recording

because they were discovered, not designed:

  

* **Alembic reads `EMBED_DIM` from settings**, so the same migration builds the

dev database at 1024 and the test database at 64. The §2.3 discovered-dimension

mechanism is therefore exercised on every test run rather than mocked.

* **`system_config` seeding was double-encoding JSON.** `json.dumps` plus JSONB

serialisation stored the *string* `'"gemma4:e2b"'` and turned every numeric

setting into text. Fixed, and `test_values_keep_their_json_types` now pins it.

* **FastAPI 0.141 wraps `include_router` in `_IncludedRouter`** instead of

flattening into `app.routes`. A naive scan finds nothing, so the admin-guard

test would have passed vacuously over an empty list. The walker handles both

shapes and cross-checks itself against the OpenAPI schema.

* **`settings_dep()` was reading the cached global**, making the `Settings`

passed to `create_app` decorative — routes authenticated against whatever was

in `.env` regardless. Now resolved from `app.state`.

  

**2026-08-04-23 — The admin UI is a separate HTML entry point, not a lazy chunk.**

  

The first attempt used `React.lazy` plus a Rollup `manualChunks` split. The built

`index.html` still carried `<link rel="modulepreload" href="/assets/admin-*.js">`

and the entry chunk still contained the string `admin` six times, from the

pathname check and the dynamic import path. Both violate §1's "no route hint,

nothing in the DOM" — and the modulepreload would have made every visitor's

browser *prefetch the admin bundle*.

  

Now `index.html` → `src/main.tsx` (chat only) and `admin.html` → `src/admin.tsx`,

with no import path between them. The user page and both chunks it loads contain

zero occurrences of `admin`. A Vite dev middleware serves `admin.html` for

`/admin*` so dev matches how a production static server must be configured.

  

---

  

## Phase 1 build — 2026-08-05

  

**2026-08-05-01 — Reasoning is disabled on every Ollama call (`think: false`).

This was the single largest defect found in Phase 1.**

  

Both configured models are thinking models, and I built `core/llm_output.py` to

strip inline `<think>` tags. **That was the wrong shape for this Ollama

version**, which returns reasoning in a *separate* `thinking` field and leaves

`content` empty. Measured on this machine with `qwen3.5:0.8b`:

  

| | with thinking | with `think: false` |

|---|---|---|

| router call | **39 s, empty content**, `done_reason=length` | **1.9 s, valid JSON** |

| metadata extraction | failed → filename fallback, `doc_type=other`, confidence 0 | `doc_type=ordinance`, `approved_date=2026-03-10`, confidence 0.98 |

| single-file ingest | 55 s | **5 s** |

| end-to-end chat | 66 s, router fallback every time | **21 s**, no fallback |

  

The model was spending its entire token budget reasoning and never answering.

`OllamaChat` now sends `think: false` by default, and raises a *specific* error

naming the model and the remedy if it ever sees reasoning-only output again —

"no message content" would have sent the next person hunting in the wrong place.

  

`extract_json` is still applied: it handles code fences, prose, and inline

`<think>` tags from models or Ollama versions that emit them that way. The

mechanism was right; the assumption about where the reasoning lands was wrong.

  

**2026-08-05-02 — Zero-result retrieval is retried without the router's filters

(§10).**

  

Found by running a real query. The router classified the question as needing

`doc_types: ["ordinance"]`; the only relevant document had been ingested while

extraction was broken and was classified `other`; the filter excluded it; the

answer became "the provided sources do not contain information about that."

  

Technically honest, and the most misleading possible output — the document was

right there. The router *guesses* doc_types from the question, so one

mis-classification silently destroys recall.

  

`QueryService.retrieve` now retries once without `doc_types` and with

`temporal_mode="any"` when the filtered pass returns nothing, and records in the

trace which filter did the excluding. A genuinely empty index is not retried and

still gets the honest no-answer.

  

**2026-08-05-03 — The admin API client lives in `web/src/lib/adminApi.ts`, not

`lib/api.ts`.**

  

Putting `adminApi` in the shared client caused Rollup to place `/api/admin/*`

strings in a chunk **both** entry points load — 8 occurrences of `admin` in a

file every visitor downloads. `test_user_bundle_purity` caught it on the first

build after the change. The two clients are now separate modules, and only

`src/admin.tsx` imports the admin one.

  

**2026-08-05-04 — Router model changed to `llama3.2:1b`.** *(operator decision)*

  

Supersedes 2026-08-04-15. `llama3.2:1b` was **not pulled** when the Phase 0

probe ran, which is why it was not among the candidates then; it has since been

added (1.32 GB, 1.2B parameters).

  

Two reasons it is the better choice, both measured rather than assumed:

  

* **It is not a thinking model** — `capabilities: completion, tools`, with no

`thinking`. Every other small model on this machine is. Structured output

therefore does not depend on `think: false` being remembered on some future

code path, which is exactly the failure that cost 39 s per query in

2026-08-05-01.

* **It classifies intent better.** On four probe questions it identified "how

much is a business permit" as `service_inquiry`, where `qwen3.5:0.8b` labelled

every question `factual_lookup`. Latency is identical — 5.5 s for the four,

~1.4 s each.

  

*Known limitation, unchanged by the switch:* neither model returns

`out_of_scope` for an off-topic question, and neither returns `historical` for

"what did ordinance X say". Both currently answer `factual_lookup`/`current`.

The consequences are contained — the citation guard turns an off-topic question

into an honest no-answer, and §10's relaxed retry recovers a wrongly filtered

one — but the §5.6 golden queries `repealed_lookup` (expects `historical`) and

the out-of-scope short-circuit will not pass on router output alone. Worth

revisiting with prompt work or a larger router at GATE 2.

  

---

  

## Phase 2 build — 2026-08-05

  

**2026-08-05-05 — Reference numbers: both Philippine conventions are supported.**

  

The real Butuan corpus writes `6815-2023` (sequence-year). BUILD_SPEC §8.1 and

the §5.6 golden queries write `2023-14` (year-sequence). Both are ordinary LGU

practice and neither can be assumed away, so `core/query_text.py` detects both,

plus the single-token hyphenated form `ORD-2024-08`.

  

Two follow-on problems this exposed, both caught by tests rather than by

reasoning:

  

* **`ORD-2024-08` is one token**, not "keyword, space, number". A detector that

assumes whitespace after the keyword rejects it outright, and the hyphen also

defeats the left-guard that stops dates being read as citations.

* **Stored reference numbers may carry a prefix while the user types only the

number.** `PgReferenceRetriever` therefore matches the bare number *or* that

number at the end of a prefixed one. A plain `IN` silently returned nothing

whenever the two conventions differed — which is the worst possible failure

for a lookup whose entire job is to be exact.

  

**2026-08-05-06 — Trigram fallback uses `word_similarity`, not `similarity`.**

  

`similarity()` compares trigram sets of the *whole* strings, so a one-word

misspelling against a 400-token chunk scores near zero however good the match

is. Measured: "Baksanova" against the chunk containing "Bacsanova" scores

**0.08** by whole-string similarity and **0.54** by word similarity, while an

unrelated chunk scores 0.10 by word. The threshold is 0.35, sitting cleanly

between. Both use the same GIN trgm index.

  

**2026-08-05-07 — `fts_en` and `fts_simple` are generated columns.**

  

Postgres computes them from `chunks.text`, so they cannot drift and a re-index

is impossible to forget. This needs an IMMUTABLE `lgu_unaccent` wrapper, because

`unaccent` ships as STABLE and a generated column will not accept a

non-immutable function. Safe here: the dictionary is fixed for the life of the

database.

  

Verified behaviour: `english` stems `permits`→`permit`; `simple` keeps

`kabataan` intact; a query for `Población` matches text containing `Poblacion`.

  

**2026-08-05-08 — The contract suite now parameterises the query, not just the

retriever.**

  

Adding keyword and reference to `RETRIEVER_IMPLEMENTATIONS` was, as designed, a

one-line change — and four assertions then failed, correctly. The contract is

universal but the *phrasing* cannot be: a reference retriever matches an

ordinance number and nothing else, so asking it for "sanitary permit" is not a

contract violation, it is the wrong question.

  

Each implementation now supplies `query_for(ref, prose)` and a `broad` query.

Every assertion is unchanged and still runs against all three. **63 contract

tests, 21 per retriever.**

  

**2026-08-05-09 — Structured calls pass a real JSON Schema, with citation IDs

as an enum.**

  

`format: "json"` constrains *syntax*, not *shape*. gemma4:e2b returned valid

JSON in a schema it invented — `{"S1": "forty-five pesos"}` where the contract

asked for `{"claims": [...]}`. That parses cleanly, yields no claims, and the

answer silently becomes a no-answer.

  

Passing a real JSON Schema as `format` fixes it at the source. `sources` is an

**enum of the labels that actually exist** for that request, so a hallucinated

citation ID is impossible to emit rather than merely forbidden. The citation

guard is unchanged and remains the defence for everything else, including a

model that ignores the schema.

  

Before the enum, the model cited `"Section G.12. PENAL CLAUSE"` — plausible to a

human, invalid as an ID, correctly dropped, and a perfectly good answer lost.

  

**2026-08-05-10 — Boilerplate is stripped at assembly, and parent expansion is

tightened to 600 tokens.** *(operator decision)*

  

Two compounding faults, one of them a plain bug:

  

* **`SectionLoader` measured sections in words; the budget measured tokens.**

Dense legal text has long words, so a 1410-token section passed a 1200-token

gate. Both now use `estimate_tokens`.

* **A document's first section *is* its front matter.** Parent expansion handed

the model 1400 tokens of masthead and attendance roll with one operative

clause buried inside. `core/boilerplate.py` removes mastheads, attendance

rolls, certification blocks and distribution lists at *assembly* time — the

raw text stays in the database, so this is reversible and needs no re-index.

  

Measured on the real problem document: **1410 → 923 tokens, 35% reduction**, the

operative clause intact. A safety valve returns the original untouched if

stripping would remove more than 85%, because losing the answer to cleanup is

worse than carrying boilerplate.

  

`parent_expansion_max_tokens` lowered 1200 → 600.

  

**2026-08-05-11 — Chat model is `llama3.1:8b`.** *(operator decision tree)*

  

The operator asked for `gemma4:e4b`, with `llama3.1:8b` as the fallback if e4b

still failed on cleaned context. It did. Measured over five real questions

against the ingested corpus, after the boilerplate work:

  

| | correct | avg | worst | memory |

|---|---|---|---|---|

| `gemma4:e4b` | 2/5 | 25.0 s | 42.8 s | 9.61 GB |

| `llama3.1:8b` | **3/5** | **20.3 s** | **23.4 s** | **4.92 GB** |

  

`llama3.1:8b` wins on every axis, and is the only non-thinking instruct model

available, so structured output does not depend on `think: false` surviving a

future refactor. `gemma4:12b` was rejected earlier at ~52 s as outside the

latency budget.

  

The prompt now forbids bare answers ("No", "The barangay") and requires each

claim to name the specific office, fee or provision.

  

**Honest limitation:** answer quality is still the weakest link. Two of the five

questions failed for *both* models, which points at retrieval composition rather

than the model — the right document is retrieved, but the chunk carrying the

answer does not always survive rerank and budget. End-to-end latency is 34-43 s,

dominated by generation. Worth revisiting at GATE 3 with `rerank_top_k` and

`context_budget_tokens` tuning before reaching for a larger model.

  

**2026-08-05-12 — Neighbour padding is conditional and capped.** *(the single

largest context win)*

  

§7.7's "chunk plus one neighbour each side" is meant for a *fragment* that

lacks context on its own. Applied to a chunk already at the 450-token target it

tripled every source — 442 tokens in, **973 out**. Measured on the solid-waste

query, **61% of a 5696-token context was neighbour text**, and it pushed 3 of 8

reranked candidates out on budget: the pipeline was discarding real rerank

results to make room for padding.

  

Padding now applies only below `neighbour_pad_below_tokens` (250) and adds at

most `neighbour_max_tokens` (200) in total, with the preceding neighbour

truncated from its *end* and the following one from its *start* — those are the

halves adjacent to the match.

  

Measured effect, same queries:

  

| query | context before | after | reranked kept |

|---|---|---|---|

| sanitary permit | 5167 | **3017** | 8/8 |

| solid waste | 5696 | **3233** | 5/8 → **8/8** |

  

Half the context, and every reranked candidate survives.

  

**2026-08-05-13 — `rerank_top_k` lowered from 8 to 5.** *(operator-approved

tuning pass)*

  

Swept against six real questions on the ingested corpus with the real model:

  

| `rerank_top_k` | budget | correct | avg context | avg time |

|---|---|---|---|---|

| **5** | 6000 | **5/6** | **1923** | **16.4 s** |

| 8 | 6000 | 5/6 | 3119 | 22.5 s |

| 12 | 6000 | **3/6** | 4609 | 12.3 s |

| 8 | 4000 | 5/6 | 3119 | 17.6 s |

  

**More context makes this model worse, not better** — 12 sources scored 3/6

against 5's 5/6. Five and eight tie on correctness, so five wins on the other

two axes: 38% less context and 27% faster.

  

`context_budget_tokens` stays at 6000. It is not the binding constraint at

`top_k=5` (contexts land near 1900), and the headroom is wanted for Phase 3,

where catalog rows join the same assembly step.

  

Combined with 2026-08-05-10 through -12, answer quality went from **3/5 at

~20 s** to **5/6 at 16.4 s**. The one remaining failure — "what are the

requirements for a sanitary permit?" — fails identically at every setting, so

it is a retrieval-composition problem for that question specifically, not a

tuning one.

  

*Method note:* a stage-by-stage loss diagnostic showed answer-bearing chunks

reaching the model in **all five** probe questions before any tuning. The

bottleneck was never retrieval recall — it was how much unrelated text arrived

alongside.

  

---

  

## Phase 3 build — 2026-08-05

  

**2026-08-05-14 — The catalog is held outside `retrievers`, not merely excluded

from fusion.**

  

§9.4 calls the fusion bypass "the one structural property of the pipeline most

likely to be quietly broken by a later refactor". A comment saying "don't add

the catalog to this list" would be exactly that kind of breakable. So

`QueryService` takes `catalog_retriever` as its own parameter: passing it to

fusion is not a discipline to maintain, it is a thing you cannot express.

  

`test_catalog_bypasses_fusion` asserts §9.4's wording directly — no catalog

candidate in fusion's input, catalog rows nonetheless in assembly's output —

plus that none reaches rerank, and that `retrievers` contains no retriever

named `catalog`.

  

**2026-08-05-15 — Mapping: the values overrule the column name.**

  

Two mis-mappings the fixtures caught, both of which would have produced exactly

the confidently-wrong service answer §9.2 warns about:

  

* **`requires_fee` claimed the `fee` role** because its name contains "fee". It

is a boolean flag, so a service card would have read "Fee: yes".

`ROLE_TYPE_COMPATIBILITY` now rejects a name-based match the data

contradicts, and the column falls to the admin instead.

* **`fee_name` beat `amount_php` to the `fee` role** because it appears first.

Contested roles now go to the best-*typed* candidate — money beats text — not

the earliest. The loser keeps its type, is told who won and why, and can be

promoted by the admin.

  

Also removed "remarks"/"notes" from the description patterns: in a service

catalogue they are annotations, and a leading "Remarks" column would have stolen

the role from the real description.

  

Verified across four vocabularies — `Fee`, `Halaga`, `fee_usd`, `amount_php` all

resolve to the same role.

  

**2026-08-05-16 — A guessed catalog filter that matches nothing is dropped.**

  

Found by running the real thing. Asked "how do I apply for a business permit",

the router proposed `catalog_filters: {"category": "business permit"}`. The real

categories are "Business" and "Health", so JSONB containment matched **zero of

nine** text matches — and the answer read as though the city offered no such

service.

  

This is the same failure class as the doc_types over-narrowing in

2026-08-05-02, and gets the same treatment: a predicate that empties the result

is dropped, the query rerun, and the relaxation recorded on the candidate. A

filter that *does* match is still applied, and a genuinely absent service still

returns nothing — both asserted.

  

**2026-08-05-17 — Catalog rows are labelled `[C1]`, `[C2]` on their own counter

and rendered as cards.**

  

A shared counter would produce "S1 S2 S3 C4", implying an ordering between two

kinds of source that does not exist. `SourceRef` now carries the structured

`data`, `dataset` and validity window so the UI can render a card — §9.4:

"structured data deserves structured presentation, not a paragraph" — and

`render_sources` gives the model labelled fields rather than a run-on line,

which it quotes far more reliably.

  

Catalog rows are kept off the provenance rail: they have their own cards, and

duplicating them would imply the rail is where to look for them.

  

**2026-08-05-18 — A role the *model* proposes is vetted exactly like a role the

rules propose.**

  

Found by reading what the live import had actually stored, not by a test. On the

real Citizen's Charter the rules correctly declined `requires_fee` — a boolean

cannot be a fee (2026-08-05-15) — so the column fell through to the LLM pass,

which answered `processing_time`. That answer went straight onto the proposal

unexamined: wrong type *and* a single-valued role the genuine `processing_time`

column already held. Both were stored, and a service card would have read

"Processing time: false".

  

The rules pass ran both checks. It just ran them before the model was consulted.

`vet_proposed_role` now applies the same two to the model's answer, and a

refused answer leaves the column unmapped with the reason on it. Re-running the

import reproduced the identical wrong guess and refused it.

  

The screen is not the boundary either: `CatalogService.commit` rejects a mapping

with two columns on one single-valued role, because it is reachable directly and

that is how this one got in.

  

**2026-08-05-19 — The §9.4 fusion guard was asserting nothing.**

  

`test_catalog_bypasses_fusion` checked `source_kind` and `catalog_row_id` on the

trace output. The trace summary emitted neither, so `.get("source_kind", "chunk")`

returned the safe default for every candidate and the assertion could not have

failed — including if a catalog row *had* reached fusion. Only the assembly-label

half of the test was doing any work.

  

The summary now carries both, plus `dataset`, `data` and `filters_relaxed` so

the inspector can render catalog rows at all. A companion test asserts the keys

exist on the stage where catalog rows do appear, so the guard cannot go quiet

again.

  

**2026-08-05-20 — The inspector gives the catalog its own section rather than a

column in the fusion table.**

  

The fusion table was being passed `catalog` in its retriever list. Since no

catalog row ever enters fusion, that rendered a column empty on every row —

which reads as "the catalog ran and lost", the exact opposite of what happens.

`CatalogColumn` sits beside the fusion table, states the bypass in words, and

shows a dropped router filter when one was relaxed.

  

---

  

## Prompt tuning after GATE 3 — 2026-08-05

  

**2026-08-05-21 — The citation guard grounds a catalog claim field-wise, not by

n-gram.**

  

The n-gram rule assumes a *prose* source: it asks whether a claim shares a run

of six words with a paragraph. A catalog row is not a paragraph — it is a

handful of short values — and a correct sentence quoting two of them

("...through the Business Permits and Licensing Office within 3 working days")

shares no six-word run with their concatenation.

  

So the guard dropped precisely the answer it should have kept, and the reader

was told the city offers no such service while a card for that service rendered

beside the sentence. `quotes_a_field` requires the claim to reproduce a value

the row actually holds; values under two words are ignored, since "Business" and

"true" prove nothing. This is a *stronger* test for structured data, not a

weaker one, and the prose path is untouched — asserted.

  

**2026-08-05-22 — `needs_catalog` is derived from intent, not asked for

separately.**

  

A `service_inquiry` that declines to consult the service catalogue is a

contradiction, and it is the one llama3.1:8b actually produced: asked "what is

the fee for a sanitary permit" it classified the intent correctly and still

returned the flag false, so the catalogue never ran. Two fields that are not

independent are no longer answered independently — intent is the

enum-constrained field, and the flag follows from it.

  

A second backstop fires on question *shape* ("how do I…", "where do I get…",

"what are the requirements for…") rather than on service vocabulary: "permit"

and "fee" are constant in ordinance questions, and keying on those would send

every query to the catalogue.

  

After sharpening the router prompt, neither override fired on any of the five

probe questions — the model now gets it right unaided, and the overrides are

the safety net they should be.

  

**2026-08-05-23 — The no-answer response names the services it found.**

  

"I could not find an answer" printed beside a rendered service card reads as a

broken system, and it understates what is known. Asked for the sanitary permit

fee, the honest position is: the Citizen's Charter records `requires_fee: yes`

with no amount and no ordinance states one, so the fee is genuinely unrecorded —

but the service exists, and the card lists its office and requirements. The

response now says that, and keeps services and documents in separate sentences

so the two source classes stay distinct even in the failure message.

  

Worth recording: before this pass the same question produced a confident "The

fee for a sanitary permit is PHP 1,000.00." That figure appears in no source.

The old answer looked better and was wrong; the new one looks worse and is

correct.

  

**2026-08-05-24 — The citation guard grounds a claim against the whole source

block, header included — and my earlier diagnosis of this bug was wrong.**

  

I previously flagged broad summarization questions ("what does ordinance

6815-2023 cover") as failing the 6-gram guard "because the model paraphrases

across a whole document", and left it on the grounds that loosening the prose

rule risks hallucinations. That reasoning was sound but the premise was false,

and it is worth recording *why* the wrong diagnosis was plausible: the symptom —

a correct-looking sentence dropped as `no_text_overlap` — is identical either

way. Only reading the dropped claim against the actual source separates them.

  

The model answered "Ordinance No. 6815-2023 covers the Meat Inspection Code of

Butuan City." That is not a paraphrase of the body. It is a near-quotation of

the **title**, `AN ORDINANCE ADOPTING THE MEAT INSPECTION CODE OF BUTUAN CITY`,

and the body it was checked against is an explanatory note reciting the Local

Government Code — it never names meat at all.

  

The defect was a seam. `render_sources` shows the generator a block: label,

ordinance number, title, status, effective date, heading path, *then* body. The

guard grounded against `source.text`, the body alone. The two functions

disagreed about where a source ends, so every claim resting on header metadata

was unfalsifiable by construction — dropped not for lacking support, but because

the guard could not see the support it had been given. For "what does X cover"

questions the answer is *usually* the title, so this class failed almost

entirely.

  

`render_source` is now the single definition of a source block, and

`citations.grounding_text` calls it. This widens what is checked, not how

loosely: the n-gram threshold is untouched, and the added text is text the model

actually received, so no claim becomes groundable that the model could not

already have grounded. Verified: the invented "meat inspection permit costs one

thousand pesos" is still dropped, and the same title claim is still dropped when

the title is swapped for an unrelated one.

  

The invariant test — every `grounding_text(source)` appears in

`render_sources(context)` — is the one that matters. The specific title case

would pass again if someone added a field to the block and forgot the guard; the

invariant would not.

  

**2026-08-05-25 — A catalog claim may not state a figure the row does not hold.

This closes a hole 2026-08-05-21 opened.**

  

Found while regression-testing the above, not by reading the code. Asked "what

is the fee for a sanitary permit", the model answered **"The fee for a sanitary

permit is PHP 5,000.00."**, cited the catalog row, and the guard **kept it**.

The row records `requires_fee: yes` and no amount — there is no column the

figure could have come from.

  

`quotes_a_field` grounds a claim that reproduces any field value of two words or

more. A service's *name* is almost always two words, and every claim about a

service names it. So for anything the row did not otherwise constrain, the check

had degenerated into "is this claim on topic". The value a claim quotes is

typically its subject; grounding must attach to what it *asserts*.

  

A catalog row is a complete enumeration of what is known about a service —

unlike a prose chunk there is no surrounding document a figure might have come

from — so a number absent from the row was invented. Every figure in a catalog

claim must now appear in the row, compared numerically so "5,000.00" and "5000"

are the same value.

  

Deliberately **not** applied to prose sources. An ordinance writes "five hundred

pesos (P500.00)" and a model answering "P500" is quoting; digit-for-digit

agreement there would drop honest answers to buy protection the n-gram rule

already gives.

  

Note what this cost: 2026-08-05-21 fixed a real defect and introduced this one

in the same edit, and the pass that shipped it recorded a fabricated PHP 1,000

fee as *caught*. It was caught in that instance only because the model happened

to cite an ordinance rather than the card. Both figures are dropped now.

  

Residual, recorded rather than hidden: a non-numeric claim can still be grounded

by naming the service — "sanitary permits are issued by the Bureau of Fisheries"

would survive. Fixing that needs the claim's content words checked against the

row, which needs calibration data I do not have. The numeric rule is the part

tied to observed failures, and a wrong office is a phone call; a wrong fee is a

wasted trip to City Hall.

  

**2026-08-06-01 — The admin gets a query log. This departs from a §13 non-goal,

at the operator's explicit request.**

  

§13 lists "a stored query-history browser" among the things not to build, and

until now that was honoured deliberately — `InspectResponse` said so in its

docstring, and the inspector's own subtitle told the admin there was no stored

history. Both have been corrected rather than left to contradict the UI.

  

The operator asked for it, and the reason it is worth having is that the

inspector answers a different question. The inspector answers "why did *this*

query behave that way" for a query an admin thought to retype; it cannot answer

"what are people actually asking, and are we answering them" — which is the

question that decides which document to ingest next. On a corpus with known

gaps (no real fee schedule), that is the more valuable of the two.

  

Nothing new is collected. `query_runs` has been written on every query since

Phase 1 — query, answer, router output, full trace, dropped claims, latency,

model — with `QueryRunRepo` holding only a `create`. This adds the read.

  

Two consequences worth stating rather than discovering later:

  

* **The log makes retention visible.** Rows accumulate with no expiry, and they

contain whatever residents typed. Nothing changed about that today, but it is

now a screen rather than a table nobody looks at, and it should get a

retention policy before this serves the public.

* **Raw model prompts are still not stored.** The log shows the question, the

router's rewrite, the assembled sources and the answer — not the literal

system+user string sent to Ollama. Storing that means persisting the full

rendered context per query, which is most of the corpus over time. Available

if wanted; not assumed.

  

**2026-08-06-02 — Chat and routing move to OpenRouter

(`deepseek/deepseek-v4-flash-0731`). Embeddings and reranking stay local.**

  

Operator instruction. It reverses §2's "local, offline, no cloud services" and

§13's "cloud model fallback" non-goal for the two generative roles, so it is

recorded rather than left as an unexplained contradiction with the spec.

  

**What could not move, and why.** OpenRouter serves *no embedding models* —

verified against its live catalogue, not assumed. `bge-m3` therefore stays on

Ollama, which means Ollama remains a required dependency and the 7,773 vectors

already indexed stay valid with no re-embed and no migration of the vector

column. The reranker is a local HuggingFace cross-encoder, was never an Ollama

model, and stays as it is (GATE 1 requires a real cross-encoder).

  

So the honest description is a **hybrid**, not a cutover:

  

| role | before | after |

|---|---|---|

| chat | `llama3.1:8b` (Ollama) | `deepseek/deepseek-v4-flash-0731` (OpenRouter) |

| router | `llama3.2:1b` (Ollama) | `deepseek/deepseek-v4-flash-0731` (OpenRouter) |

| embed | `bge-m3` (Ollama) | unchanged |

| rerank | `bge-reranker-v2-m3` (local) | unchanged |

  

**Why the ports paid off.** `OpenRouterChat` satisfies the same `ChatPort` as

`OllamaChat`, so nothing in `core/` or `services/` changed at all — the swap is

one constructor in `container.py`. The 1,179 tests that existed before this

change all still pass untouched, because they were written against fakes rather

than against Ollama.

  

**Two behaviours were carried over deliberately**, because their reasons are

about this application rather than about Ollama. Reasoning is excluded on every

call (`reasoning: {exclude: true}`), the hosted equivalent of `think: false` —

and here a model that reasons instead of answering bills for the privilege. And

a real JSON Schema is sent rather than `{"type": "json_object"}`: plain JSON mode

returns valid JSON in a schema the model invented, which parses cleanly and

yields zero claims. The model advertises `structured_outputs`, so the schema

constrains generation itself.

  

**The trap this nearly walked into.** `system_config` is authoritative for model

roles; `config.py` only supplies seeds, and the migration that seeded them ran

long ago. Editing `CHAT_MODEL` changes nothing for an existing database — the

stored row still said `llama3.1:8b`, and every query would have 400'd against

OpenRouter with a model that does not exist there. Migration `0004` is what

actually moves them, and it rewrites **only** rows still holding the superseded

local names, so a deliberate operator choice is never overwritten.

  

**Consequences to weigh, stated rather than buried:**

  

* **Resident questions now leave the machine.** Every question a citizen types

goes to a third-party API in plaintext, and the query log added in

2026-08-06-01 retains them locally as well. For a public LGU service this

deserves a privacy notice and a retention policy before launch. It is the

single largest change in the system's posture, and it is not a technical one.

* **The app is no longer offline.** Ingest, keyword search and reference lookup

still work without internet; chat and routing do not. `/api/health` reports

`openrouter` as its own component so this is legible as its own failure rather

than as a broken admin login.

* **Queries now cost money.** $0.09/M input, $0.18/M output. Negligible per

query; not zero. §5.1's "no test may call Ollama or HuggingFace" is extended

in `conftest.py` to OpenRouter, and the key set for tests is deliberately

invalid so that a test which somehow reached the network fails on a 401

instead of quietly billing.

* **Reverting is a migration, not a code change.** `downgrade()` on 0004 puts

the local model names back.

  

**2026-08-07-01 — The chat UI moves from the institutional §11 direction to a

contemporary assistant aesthetic. Operator instruction.**

  

§11 specified "institutional, quiet, document-forward… a government reference

tool. Its credibility comes from looking like a well-made public record system,

not a consumer AI product", with status as "rubber-stamped marks", hairline

rules, a serif display face and **no shadows on cards**. The operator asked for

the opposite: one sans typeface, a flat type scale, generous leading, elevated

cards with soft shadows, and pill badges. Recorded rather than left to

contradict the spec.

  

**What changed.** Inter everywhere (the IBM Plex Serif display face is gone — a

title in a different family *and* a much larger size read as a marketing page).

The type scale flattened from 12/13/14/16/20/26/34 to 12/13/15/16/18/20/24, so

hierarchy is carried by weight and spacing rather than size; body leading rose

to 1.7. Radius 4px → 12px, plus real card shadows. The provenance rail was

removed, the modal source slide-over became a non-modal right panel titled

"Referenced Ordinances & Sources", and nine checklist rows became one

"Thinking Process" accordion.

  

**What deliberately did not change, because it is substance rather than style:**

  

* **A lapsed source is still unmissable.** That was the rail's whole purpose.

It now lives in two better places — the citation chip carries the status on

its face, so it is legible without hovering, and the panel lists it in full.

Both are asserted by test, with a comment saying the rail's obligation was

carried forward rather than dropped.

* **Status still has its own colour**, four distinct families across six

statuses, asserted so two statuses can never collapse into one appearance.

* **Monospace still means "identifier"** — source IDs, reference numbers,

section paths, dates.

* **Still no progress bar.** Generation is ~69% of a query and is one step, so a

bar would race to a third and freeze, which reads as hung.

  

**Accessibility notes, since polish is where this usually goes wrong.** The

tooltip opens on focus as well as hover and closes on Escape; it uses

`aria-describedby` rather than `aria-label`, so the chip is still announced as

"S1" with the ordinance as its description. The source panel is an `aside`, not

a dialog — `aria-modal` traps focus and dims the page, and the point of the

panel is to read the answer *and* its sources at once. Every transition sits

under the existing global `prefers-reduced-motion` rule.

  

Scope was chat only (operator's choice). The admin inherits the new typography

and pill badges through shared components; its table-dense layout is untouched,

because dense is correct there.

  

---

  

## Open — awaiting operator input

  

1. **Real Butuan service and fee data** — still the one substantive gap. The

synthetic `lgu_services.csv` / `lgu_service_fees.csv` pair unblocks Phase 3

development, but GATE 3 needs the City of Butuan's actual Citizen's Charter

and Revenue Code schedule. Offered: regenerate the operator's CSV in PHP with

real Butuan services, if a source is available.

  

Nothing else is blocking. Phase 0 scaffold (FastAPI, database, migrations,

`require_admin`, web shell) is the next build step.

  

## Spec corrections to apply

  

* §4.3 contract item 7 — "on or before `as_of`" → "before `as_of`"

(2026-08-04-16).

* §7.3 schema — `supersedes_reference: string` → `supersedes_references:

list[str]` (2026-08-04-08).

* §7.2 — the ordinance regex splitter does not apply to this corpus

(2026-08-04-03).