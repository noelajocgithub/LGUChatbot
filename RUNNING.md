# How to Run the App

Two processes (API + frontend) on top of three local services (Postgres,
Ollama, and a cached cross-encoder) plus one hosted one.

**Chat and routing run on OpenRouter and need the internet**
(DECISIONS 2026-08-06-02). Everything else — indexing, embeddings, keyword and
reference search, reranking — is local. No Docker.

Written 2026-08-06 against the current `Makefile`, `.env.example` and
`api/scripts/probe_env.py`.

---

## 0. Quick reference

Already set up and just want it running?

```bash
brew services start postgresql@16     # if not already running
ollama serve                          # if not already running
make dev-api                          # terminal 1 — FastAPI on :8000
make dev-web                          # terminal 2 — Vite on :5173
```

Then open <http://localhost:5173/>.

| Surface | URL |
|---|---|
| User chat | <http://localhost:5173/> |
| Admin | <http://localhost:5173/admin/login> — unlinked, type it |
| Health | <http://localhost:8000/api/health> |
| API docs | <http://localhost:8000/api/docs> — development only |

Everything below is the first-time setup and the detail behind those commands.

---

## 1. Prerequisites

| Requirement | Why | Check |
|---|---|---|
| **macOS with Apple Silicon** | The reranker runs on MPS | `sysctl -n machdep.cpu.brand_string` |
| **Python 3.12** | Pinned in `pyproject.toml` | `python3.12 --version` |
| **uv** | Creates the venv, installs deps | `uv --version` |
| **Node 18+** | Vite frontend | `node --version` |
| **PostgreSQL 16+** (Homebrew) | `pgvector`, `pg_trgm`, `unaccent` | `pg_isready` |
| **Ollama** | Serves **embeddings only** | `ollama list` |
| **OpenRouter key** | Chat and routing (hosted) | key at <https://openrouter.ai/keys> |
| **Internet** | Chat and routing only | — |
| **~16 GB RAM** | See §7 on the memory budget | — |
| **~5 GB free disk** | Reranker 2.2 GB + models | `df -h .` |

Install what's missing:

```bash
brew install uv node postgresql@16 pgvector ollama
brew services start postgresql@16
```

`pgvector` must be installed against the *same* Postgres that's running.
If `CREATE EXTENSION vector` fails during migration, that's the mismatch.

### Where each model runs

Chat and routing moved to OpenRouter (DECISIONS 2026-08-06-02). Embeddings and
reranking did **not**, because OpenRouter serves no embedding models and has no
rerank endpoint. So this is a hybrid, and Ollama is still required:

| Role | Runs on | Model |
|---|---|---|
| chat | OpenRouter | `deepseek/deepseek-v4-flash-0731` |
| router | OpenRouter | `deepseek/deepseek-v4-flash-0731` |
| embed | **Ollama, locally** | `bge-m3` (1024-dim) |
| rerank | **local** cross-encoder | `BAAI/bge-reranker-v2-m3` |

```bash
ollama pull bge-m3          # embeddings — still needed
ollama serve                # leave running, or use the menu-bar app
```

`llama3.1:8b` and `llama3.2:1b` are no longer used and can be removed if you
want the disk back. Keep them if you may revert — see §8.

You can reassign roles from the admin UI without a restart (§6.3). The panel
only offers hosted models for chat and router, and only local ones for embed.

---

## 2. First-time setup

Run these in order from the project root.

### 2.1 Install dependencies

```bash
make install        # creates .venv on Python 3.12, installs API + dev deps
make install-web    # npm install in web/
```

> **`make install` fails if `.venv` already exists.** Its `venv` prerequisite
> runs `uv venv` unconditionally rather than no-opping, so re-running it after
> first setup stops with `error: A virtual environment already exists at:
> .venv`. Nothing is broken — install into the existing venv directly:
>
> ```bash
> uv pip install --python .venv/bin/python -e ".[dev]"
> ```
>
> Or `uv venv --clear --python 3.12 .venv` first if you actually want it rebuilt.

### 2.2 Install the reranker (one-time, ~2.2 GB)

```bash
make install-reranker
```

This pulls `torch` and `sentence-transformers`, then downloads and caches
`BAAI/bge-reranker-v2-m3` from HuggingFace. This was the only setup step needing
the internet; chat and routing now need it at *query* time too.

Deliberately not in `make install` — it's a large download you should choose
knowingly, and the rest of the setup works without it.

### 2.3 Create `.env`

```bash
cp .env.example .env
```

Then fill in the blanks. **`OPENROUTER_API_KEY` is one of them** — get a key
from <https://openrouter.ai/keys>. Without it the app still boots, ingest and
keyword search still work, but chat and routing fail and `/api/health` reports
the `openrouter` component as down.

```bash
make hash-password    # prompts for a password, writes ADMIN_PASSWORD_HASH into .env
make session-secret   # prints a value — paste it as SESSION_SECRET in .env
```

`hash_password.py` has no `--password` flag on purpose: a command-line argument
is visible to `ps` and lands in your shell history. It prompts via `getpass` and
only ever writes the argon2id hash — the plaintext never touches the file.

Also confirm `CORPUS_DIR` in `.env` points at your VLM corpus. It currently
reads:

```
CORPUS_DIR=/Users/noelajoc/Downloads/Cleaned Data VLM pipeline 2
```

> `.env` holds secrets and is gitignored. Never commit it, and don't paste its
> contents into a chat or an issue.

### 2.4 Create the databases

**Development database** — this one holds your real data:

```bash
createdb lgu_kb
make migrate
```

`make migrate` runs Alembic against `DATABASE_URL`. The first migration creates
the `vector`, `pg_trgm` and `unaccent` extensions itself and seeds
`system_config` from `SYSTEM_CONFIG_DEFAULTS`, so there's nothing to set up by
hand.

**Test database** — disposable, only needed if you'll run the test suite:

```bash
make test-db        # creates lgu_kb_test, idempotent
```

`scripts/test_db.sh` refuses outright to operate on `lgu_kb`. The test database
is dropped and rebuilt freely; the development one never is.

### 2.5 Verify

```bash
make probe
```

The environment probe (§6.1) checks Python, Node, Postgres and its three
extensions, Ollama reachability and the installed models, MPS availability, the
reranker cache, disk and memory, and the corpus directory. **It exits non-zero
if any required check fails**, and prints a specific remedy for each one.

It records real values rather than plausible defaults — the embedding dimension
is obtained by actually embedding a probe string, not read from model metadata.

---

## 3. Running it

Two processes, two terminals.

```bash
make dev-api        # FastAPI + uvicorn --reload on :8000
```

```bash
make dev-web        # Vite dev server on :5173, proxying /api to :8000
```

Open <http://localhost:5173/>.

```mermaid
flowchart LR
    B["Browser<br/>localhost:5173"] -->|"/api/*"| API["FastAPI<br/>localhost:8000"]
    B -->|"/ and /admin"| VITE["Vite dev server<br/>index.html · admin.html"]

    API --> PG[("PostgreSQL<br/>lgu_kb")]
    API --> OR["OpenRouter<br/>openrouter.ai · INTERNET"]
    API --> OL["Ollama<br/>127.0.0.1:11434"]
    API --> RR["Cross-encoder<br/>in-process, MPS"]

    OR --> M1["deepseek-v4-flash-0731<br/>chat + router"]
    OL --> M3["bge-m3 · embeddings"]

    style API fill:#e8e6ff,stroke:#6b5fd6
    style VITE fill:#e8e6ff,stroke:#6b5fd6
    style OR fill:#ffe6e6,stroke:#d65f5f
    style M1 fill:#ffe6e6,stroke:#d65f5f
```

The red path is the only one that leaves this machine — and every question a
citizen types travels it.

Vite proxies `/api` to :8000, so the browser only ever talks to :5173. The API
serves no HTML.

### The two frontend bundles

The user surface and the admin surface are **separate HTML entry points**
(`index.html` and `admin.html`), not lazy chunks of one app. A lazy import would
leave a chunk path and a `modulepreload` hint in the visitor's HTML, letting
browsers prefetch the admin bundle for everyone. `test_user_bundle_purity`
builds the real frontend and greps what a visitor to `/` actually downloads.

Consequence for you: `/admin/login` is unlinked from the user UI by design. Type
the URL.

---

## 4. Loading data

An empty index answers every question with the no-answer response. Load
documents through the admin UI.

The admin UI has five tabs: **library**, **catalog**, **inspector**, **logs**,
**models**.

```mermaid
flowchart TD
    L["Log in at /admin/login"] --> D["library tab"]
    D --> U["Upload VLM JSON / PDF / TXT"]
    U --> J["Live per-file pipeline state<br/>failing stage named on error"]
    J --> R{"Any flagged<br/>needs_review?"}
    R -->|yes| REV["'Needs review only' filter auto-enables<br/>low confidence, null effective_date,<br/>unresolved supersedes"]
    R -->|no| DONE["Indexed and searchable"]
    REV --> DONE

    L --> C["catalog tab"]
    C --> CP["Upload service catalogue CSV/XLSX"]
    CP --> PROP["Review the column mapping proposal<br/>+ preview rows"]
    PROP --> COMMIT["Commit — becomes a dataset"]

    style U fill:#e8e6ff,stroke:#6b5fd6
    style CP fill:#e8e6ff,stroke:#6b5fd6
```

### Documents

1. Log in at <http://localhost:5173/admin/login>.
2. **library** → upload. The corpus is 19 JSON files of pre-sectioned records
   from the VLM pipeline; PDF and plain text also parse.
3. The same panel shows live per-file job state and names the failing stage on
   error.
4. When anything comes back `needs_review`, the **"Needs review only"** filter
   turns itself on so you see the flagged documents first.
5. Identical bytes are rejected as a duplicate rather than ingested twice.

Before uploading a fresh export, check your corrections still apply:

```bash
make validate-corpus
```

The source corpus in `~/Downloads` is **never modified**. Corrections live in
`data/corpus_overrides.yaml` and are applied at ingest, so a re-export can't
silently undo them — and `validate-corpus` reports an override once it goes
stale.

### Service catalogue

**catalog** → upload a CSV or XLSX. Header rules run first; the router model is
asked only about columns the rules couldn't resolve, and its answer is vetted
before acceptance. You get a proposal with preview rows and nothing commits
until you approve it. See [PROMPTS.md §4](PROMPTS.md) for that flow in detail.

> **Chat is refused during an ingest.** A chat request while a job is running
> returns **409** immediately — it is never queued. This is a memory constraint
> expressed as a lock (§2.6): the resident chat model plus the cross-encoder
> will not fit alongside a bulk embed job in 16 GB. Wait for the job to finish.

---

## 5. Verifying it works

```bash
curl -s localhost:8000/api/health | python3 -m json.tool
```

Health reports rather than raises — during setup, an endpoint that answers and
names the problem beats a process that won't start. Components:

| Component | Fails when |
|---|---|
| `database` | Postgres unreachable or migrations not run |
| `embed_dim` | `EMBED_DIM` in `.env` ≠ the value stored in `system_config` |
| `admin_auth` | `ADMIN_PASSWORD_HASH` or `SESSION_SECRET` missing/malformed |
| `openrouter` | `OPENROUTER_API_KEY` missing — chat and routing cannot run |

`openrouter` is deliberately its own component rather than folded into
`admin_auth`: "the admin login works but chat cannot run" is a different failure
with a different remedy.

**`embed_dim` is a hard failure, not a warning.** A dimension mismatch silently
corrupts the HNSW index, so it's surfaced as a failed component.

Then ask a question in the chat UI. A grounded answer cites sources by ID; if
nothing supports it, you get the explicit no-answer response naming what the
retriever *did* find.

### How long a question should take

**The first question after starting the API takes around two minutes.** The
cross-encoder lazy-loads on first use, *inside* that request. It is not hung.
Subsequent questions settle around 30 seconds. Measured on this machine:

| Stage | First query | Warm |
|---|---|---|
| router | 2.3 s | 1.2 s |
| vector | 0.3 s | 0.1 s |
| **rerank** | **73.1 s** | **19.9 s** |
| generate | 33.2 s | 7.0 s |
| **total** | **109.9 s** | **28.4 s** |

While it runs, the composer disables itself and the only feedback is a quiet
"Searching the record…" line in the transcript — on a short window that sits
below the fold, which makes a working system look like a dead one.

Firing one throwaway query straight after `make dev-api` spares the first real
user the wait:

```bash
curl -s -X POST localhost:8000/api/chat \
  -H 'Content-Type: application/json' \
  -d '{"message":"warm up"}' -o /dev/null
```

---

## 6. Common operations

### 6.1 Tests and linting

```bash
make test-unit       # L1 — pure logic, no I/O, no database
make test-adapters   # L2 — needs lgu_kb_test
make test-pipeline   # L3 — full service flow against fakes
make test            # all three Python tiers
make test-web        # Vitest + RTL + MSW
make lint            # ruff check + format check
make lint-web        # tsc --noEmit
make check           # everything: lint + type-check + all tests, both sides
```

`make check` is what to run before you consider a change done. See `TESTING.md`
for what belongs in each tier.

### 6.2 Utilities

```bash
make probe              # environment probe, non-zero exit on failure
make validate-corpus    # validate the VLM corpus, report stale overrides
make fixtures           # regenerate synthetic CSV/XLSX fixtures (deterministic)
make hash-password      # rotate the admin password
make session-secret     # print a new SESSION_SECRET — changing it logs everyone out
make clean              # remove caches and web/dist
make help               # list every target
```

### 6.3 Changing settings without a restart

Two separate places, and the split matters:

| Lives in | Holds | Changed by |
|---|---|---|
| `.env` | Secrets and infrastructure — DB URL, Ollama host, admin hash, paths | Editing the file, then restarting |
| `system_config` table | Everything tunable — model roles, chunk sizes, RRF weights and `k`, rerank top-k, context budget, temperature, thresholds | See below; applied live, no restart |

**Model roles have a UI.** The admin **models** tab lists what Ollama actually
has installed and lets you reassign chat/router/embed against it.

**The other `system_config` values do not.** `GET`/`PUT /api/admin/config`
exist and work, but nothing in the frontend calls them — so retuning RRF
weights or the context budget means hitting the API directly with an admin
session cookie, or updating the `system_config` table. The values still apply
without a restart either way.

### 6.4 Freeing memory

```bash
curl -X POST localhost:8000/api/admin/reranker/unload   # needs an admin session
```

Releases the cross-encoder's ~2.2 GB. It reloads on next use.

---

## 7. The memory budget

This is why several things behave the way they do on a 16 GB machine:

| Resident | Size |
|---|---|
| `llama3.1:8b` (chat) | ~4.9 GB |
| `llama3.2:1b` (router) | ~1.3 GB |
| `bge-m3` (embeddings) | ~1.2 GB during ingest |
| Cross-encoder reranker | ~2.2 GB |

Keep-alive policy in [config.py](api/app/config.py) manages the churn: the
embedding model unloads **immediately** after interactive use (`"0"`) and is
held only for the length of a bulk ingest (`"10m"`); chat holds 5m, the router
2m. That plus the ingest lock is what keeps the whole thing inside 16 GB.

---

## 8. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `pg_isready` fails / connection refused | Postgres not running | `brew services start postgresql@16` |
| `CREATE EXTENSION vector` fails on migrate | `pgvector` built against a different Postgres | `brew install pgvector`, then restart Postgres |
| Health shows `embed_dim` failed | `.env` and `system_config` disagree | Set `EMBED_DIM=1024` in `.env`; if the index was built at another dimension, re-migrate and re-ingest |
| Health shows `admin_auth` failed | Missing hash or secret | `make hash-password`, `make session-secret` |
| Probe: `ollama unreachable` | Daemon not running | `ollama serve` — still needed for embeddings |
| Chat fails, `401` in the log | Bad or missing OpenRouter key | Check `OPENROUTER_API_KEY` in `.env` |
| Chat fails, `402` in the log | OpenRouter account out of credit | Top up the account |
| Chat fails, `429` in the log | Rate-limited | Retry, or raise the account limit |
| Chat fails offline, search still works | Expected — chat and routing are hosted | Restore internet |
| Empty or nonsense answers | Model role points at a model that isn't installed | `ollama list`, then fix roles in admin → **models** |
| Chat returns **409** | An ingest job is running | Wait — this is deliberate, see §4 |
| Reranker step errors | `torch`/`sentence-transformers` missing, or model not cached | `make install-reranker` |
| Every answer is the no-answer response | Nothing ingested yet | Upload documents (§4) |
| Frontend loads, API calls 404 | API isn't running on :8000 | Start `make dev-api` — Vite proxies to it |
| `/api/docs` is 404 | `APP_ENV=production` | Set `APP_ENV=development` in `.env` |
| First question takes ~2 minutes | Reranker loading inside the request | Normal — see §5. Warm it with one throwaway query |
| Port 8000 listens but every request times out, process at 0% CPU | `--reload` restarted the worker mid-reranker-load and wedged it | `pkill -f "uvicorn app.main:app"`, then restart |

`make dev-api` passes `--reload`, which is what makes that last row possible: a
Python file changing while the 2.2 GB cross-encoder is loading can leave a
process holding the port and answering nothing. When you are not editing Python,
run it without the flag:

```bash
.venv/bin/python -m uvicorn app.main:app --app-dir api --port 8000
```

For anything model-shaped, the admin **inspector** tab replays a query and shows
every pipeline stage with timings — router decision (including whether the
fallback fired), each retriever's hits, fusion, rerank, assembly, and which
claims the citation guard dropped and why.

The **logs** tab answers the other half: what real users actually asked and what
they got back, including the claims the citation guard refused. The inspector
only ever shows a query you thought to retype.

---

## 9. Two cautions

**Fixture data is invented.** Per `DECISIONS.md`, all fees, offices, processing
times and requirements in test and demonstration fixtures are fabricated. They
exercise the pipeline. Never quote them as fact about the City of Butuan.

Two fixtures are deliberately constrained and must not be ingested:
`philippines_lgu_fixture_gate1.txt` is a **different LGU** (Passi, Iloilo) and is
a TXT-parser fixture only; `service_catalog_fee_data.csv` prices in **USD** and
lists this software's internals, so it is a column-mapping fixture only.

**Resident questions leave this machine.** Chat and routing are hosted, so
every question typed into the chat box is sent to OpenRouter in plaintext, and
the admin query log retains them locally as well. For a public LGU service that
needs a privacy notice and a retention policy. Reverting is possible —
`alembic downgrade` on migration `0004` restores the local model names, and
`llama3.1:8b` / `llama3.2:1b` would need to be pulled again.

**This is not hardened for public exposure.** It binds to localhost, has a
single hardcoded admin account, and serves the OpenAPI schema in development.
Putting it on a network is a separate piece of work — TLS, a real reverse proxy,
rate limiting, and `APP_ENV=production` at minimum.

---

## See also

- [README.md](README.md) — what the system is and how it's laid out
- [PROMPTS.md](PROMPTS.md) — every prompt, and where it fires
- `TESTING.md` — the three test tiers
- `DECISIONS.md` — every resolved ambiguity, with reasons
