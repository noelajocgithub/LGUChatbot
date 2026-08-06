# Prompt Inventory

Every prompt sent to a language model in this application, what it does, which
model runs it, and where it sits in the pipeline.

Generated 2026-08-05 from the source. Line references are to the files as they
stand today — if a prompt is edited, update this file with it.

---

## 1. At a glance

There are **five** prompts in the whole system. Four are model-facing; one
(§1.5) is a one-line repair instruction prepended to an existing prompt.

| # | Prompt | Constant | File | Model role | Pipeline |
|---|--------|----------|------|-----------|----------|
| 1 | Query router | `ROUTER_SYSTEM_PROMPT` | [routing.py:260](api/app/core/routing.py#L260) | router | Query |
| 2 | Answer generation | `ANSWER_SYSTEM_PROMPT` | [query_service.py:108](api/app/services/query_service.py#L108) | chat | Query |
| 3 | Metadata extraction | `SYSTEM_PROMPT` | [metadata_service.py:79](api/app/services/metadata_service.py#L79) | router | Ingest |
| 4 | Catalogue column mapping | `LLM_MAPPING_PROMPT` | [catalog_mapping.py:584](api/app/core/catalog_mapping.py#L584) | router | Catalogue import |
| 5 | Extraction repair | `REPAIR_INSTRUCTION` | [metadata_service.py:93](api/app/services/metadata_service.py#L93) | router | Ingest (retry) |

Two further user-facing strings look like prompts but are **not** — no model is
involved. They are covered in §5.

### Models behind the roles

Set in [config.py](api/app/config.py), overridable at runtime through
`system_config`:

| Role | Model | Used by |
|------|-------|---------|
| `chat` | `llama3.1:8b` | Prompt 2 only |
| `router` | `llama3.2:1b` | Prompts 1, 3, 4, 5 |
| `embed` | `bge-m3:latest` (1024-dim) | No prompt — vectors only |

> **Note.** The small router model does four jobs, not one. Metadata extraction
> and catalogue mapping are wired to `router_chat()` in
> [container.py:206](api/app/container.py#L206) and
> [container.py:196](api/app/container.py#L196), even though the §7.3 spec
> language describes extraction as a chat-model task. That is a real choice with
> real consequences — a 1.2B model is doing the date parsing — and it is not
> recorded in `DECISIONS.md`. Worth confirming it was deliberate.

---

## 2. Query pipeline

```mermaid
flowchart TD
    Q[User query] --> R

    R["<b>Query router</b><br/>PROMPT 1 · router model<br/>intent, filters, as-of date"]

    R -->|out_of_scope| OOS["Canned refusal<br/>no model call"]

    R --> KW["Keyword search<br/>Postgres FTS, GIN"]
    R --> VEC["Vector search<br/>pgvector HNSW"]
    R --> CAT["Service catalog<br/>structured SQL rows"]

    KW --> RRF["Reciprocal rank fusion<br/>weighted RRF, k = 60"]
    VEC --> RRF

    RRF --> RER["Cross-encoder rerank<br/>top 50 to top 8"]
    RER --> ASM["Context assembly<br/>parent sections, dedupe"]
    CAT --> ASM

    ASM --> GEN["<b>Citation-guarded answer</b><br/>PROMPT 2 · chat model<br/>unsupported claims dropped"]

    GEN --> OUT[Answer]
    GEN -->|no claims survive| NOANS["No-answer template<br/>no model call"]

    style R fill:#e8e6ff,stroke:#6b5fd6
    style GEN fill:#e8e6ff,stroke:#6b5fd6
    style OOS fill:#f5f5f0,stroke:#999
    style NOANS fill:#f5f5f0,stroke:#999
```

Only the two shaded boxes call a model. Everything between them — fusion,
reranking, assembly — is deterministic code.

---

### 2.1 Prompt 1 — Query router (§7.5)

**Where:** [`ROUTER_SYSTEM_PROMPT`, routing.py:260](api/app/core/routing.py#L260)
**Called from:** [`QueryService.route`, query_service.py:245](api/app/services/query_service.py#L245)
**Model:** router (`llama3.2:1b`), keep-alive 2m
**Position:** first thing that happens to a question, before any retrieval

**What it does.** Turns free text into a retrieval plan. The model receives the
LGU name and today's date, and returns JSON describing what kind of question
this is and how to search for it.

**System message** (`{lgu_name}` and `{today}` interpolated):

```
You classify questions about the ordinances, resolutions and services of {lgu_name}.

Reply with JSON only, matching this schema exactly:
{"intent": "factual_lookup|service_inquiry|status_check|summarization|comparison|out_of_scope",
  "doc_types": ["ordinance"],
  "as_of_date": "YYYY-MM-DD",
  "temporal_mode": "current|historical|any",
  "date_range": {"from": null, "to": null},
  "needs_documents": true,
  "needs_catalog": false,
  "catalog_filters": {},
  "search_terms": ["..."],
  "rewritten_query": "..."}

Rules:
- as_of_date is {today} unless the question names a different date.
- temporal_mode "current" for questions about what applies now; "historical" when the
  question asks what a superseded or repealed document used to say; "any" when time
  does not matter.
- out_of_scope for questions unrelated to this local government unit.
- intent is "service_inquiry" whenever the reader wants to *obtain* something from the
  city — how to apply, what the requirements are, what it costs, how long it takes,
  which office to go to. Use "factual_lookup" only when they are asking what a rule says.
- needs_catalog MUST be true whenever intent is "service_inquiry". These two always
  agree. Examples that are all service_inquiry with needs_catalog true: "how do I apply
  for a business permit"; "what is the fee for a sanitary permit"; "where do I get a
  barangay clearance"; "what are the requirements for a health certificate".
- catalog_filters must only ever use words the question itself contains, and only for a
  named office — e.g. {"office": "City Health Office"}. Do not invent a category. Leave
  it empty when in doubt; an empty filter searches everything, a wrong one finds nothing.
- search_terms are the words worth matching literally, including any ordinance number.
- rewritten_query is a self-contained restatement suitable for search.
```

**User message:** the raw query, whitespace-trimmed. Nothing else.

**What each field steers downstream:**

| Field | Consumed by |
|-------|-------------|
| `intent` | out-of-scope short-circuit; answer framing |
| `needs_catalog` | whether `PgCatalogRetriever` runs at all ([query_service.py:347](api/app/services/query_service.py#L347)) |
| `catalog_filters` | office filter on the catalogue query |
| `search_terms` | keyword search + reference-number lookup |
| `rewritten_query` | vector search text |
| `as_of_date` / `temporal_mode` | status stamping and effectivity filtering |
| `doc_types` | document-type filter |

**Three guards wrap this prompt.** They exist because a 1.2B model is being
asked to fill in nine fields:

1. **Schema-constrained generation.** `ROUTER_JSON_SCHEMA`
   ([routing.py:319](api/app/core/routing.py#L319)) is passed as Ollama's
   `format`, so `intent`, `temporal_mode` and `doc_types` are enumerated at the
   sampler. A bad value is not merely forbidden, it is unemittable.
2. **Field-by-field repair.** `parse_router_output`
   ([routing.py:166](api/app/core/routing.py#L166)) validates each field
   independently — a wrong `temporal_mode` does not cost you a correct `intent`.
   Two deterministic overrides run here: `needs_catalog` is forced true when
   intent is `service_inquiry`, and again when
   `looks_like_a_service_question()` matches the phrasing
   ([routing.py:229-238](api/app/core/routing.py#L229-L238)). The router is
   allowed to be wrong about this; the catalogue still runs.
3. **Total fallback.** If everything fails, `fallback_decision`
   ([routing.py:153](api/app/core/routing.py#L153)) supplies `factual_lookup`,
   today, `current`, and stopword-stripped terms from the raw query. The trace
   records `"router fallback fired"`. **Router failure never breaks chat.**

---

### 2.2 Prompt 2 — Answer generation (§7.8)

**Where:** [`ANSWER_SYSTEM_PROMPT`, query_service.py:108](api/app/services/query_service.py#L108)
**Called from:** [`QueryService.generate`, query_service.py:468](api/app/services/query_service.py#L468)
**Model:** chat (`llama3.1:8b`), keep-alive 5m, temperature 0.2
**Position:** last stage, after assembly

**What it does.** The only prompt that writes prose for a reader. It receives
the assembled sources and the question, and must return claims — one sentence
each, every one carrying at least one source ID.

**System message** (`{lgu_name}`, `{schema}`, `{labels}` interpolated):

```
You answer questions about the ordinances, resolutions and services of {lgu_name},
using only the sources provided.

Reply with JSON only:
{schema}

Rules:
- Every claim must carry at least one source ID from the provided sources.
- Split the answer into one claim per sentence.
- If the sources do not answer the question, say so plainly in a single claim rather
  than filling the gap.
- When a source is superseded or expired, state that explicitly and name the successor
  if the sources identify one.
- Never cite a source ID that does not appear below.
- `text` must be the answer itself, in your own words. Do not repeat the question, and
  do not put the answer in `unsupported_note`.
- Each claim must be a complete sentence that names the specific office, fee, period or
  requirement it refers to. A bare answer such as "No" or "The barangay" is not
  acceptable — say which barangay and under what provision.
- Cite by source ID only — "S1", "S2" — never by section name or heading.
- Sources labelled "C" are service catalogue entries: rows of a city service directory,
  listing the office, fee, requirements and processing time for one service. They answer
  "how do I get X" questions directly. Treat a C source as authoritative for those
  details and use it — do not say the answer is missing when a C source lists it.
- When you use a C source, copy its values exactly as written — the office name, the
  fee, the processing time, each requirement. Do not paraphrase them, round them, or
  merge two fields into one phrase.
- If a C source names the service but does not record the exact figure asked for, say
  what it does record and say plainly that the amount is not listed. Never supply a
  figure that appears in no source: a wrong fee is worse than an acknowledged gap.

The available source IDs are: {labels}.
```

**User message:**

```
Sources:

<render_sources(context)>

Question: <question>
```

**Source rendering matters as much as the prompt.** `render_source`
([assembly.py:310](api/app/core/assembly.py#L310)) stamps status and dates
*inline* in each source header, because the prompt asks the model to flag
superseded documents and it can only comply if the fact is in front of it:

- Document source: `[S1] Ordinance No. 6815-2023 — <title> (status: superseded, effective 2023-03-14)` then heading path, then text.
- Catalogue source: `[C1] Service record`, then one `Field: Value` line per column — deliberately not a sentence, because the model quotes `Fee: PHP 1,200.00` reliably and extracts it from prose badly.

**Three guards wrap this prompt too:**

1. **Label-enumerated schema.** `build_answer_schema(labels)`
   ([query_service.py:72](api/app/services/query_service.py#L72)) restricts
   `sources` to an `enum` of the labels that actually exist. A hallucinated
   citation ID becomes impossible to emit rather than merely forbidden.
2. **Citation guard.** `guard()` grounds every claim's text against its cited
   source by n-gram overlap (`citation_ngram_length`, default 6). Unsupported
   claims are **dropped**, not corrected. Drop rate is recorded in the trace.
3. **No-answer template.** If nothing survives, §5.2 fires.

---

## 3. Ingest pipeline

```mermaid
flowchart TD
    F[Uploaded file] --> P["Parse<br/>VLM JSON / PDF / text<br/>no model"]
    P --> M["<b>Metadata extraction</b><br/>PROMPT 3 · router model<br/>doc_type, title, dates, language"]

    M --> OK{Valid JSON?}
    OK -->|yes| DERIVE
    OK -->|no, first try| RETRY["<b>Repair retry</b><br/>PROMPT 5 prepended<br/>one attempt only"]
    RETRY --> OK2{Valid JSON?}
    OK2 -->|yes| DERIVE
    OK2 -->|no| FB["Filename fallback<br/>doc_type=other, confidence 0<br/>no model call"]
    FB --> DERIVE

    DERIVE["Deterministic derivations<br/>supersedes refs, effectivity,<br/>date plausibility · no model"]
    DERIVE --> CHUNK["Chunk sections"]
    CHUNK --> EMB["Embed · bge-m3<br/>vectors, no prompt"]
    EMB --> DB[(Postgres)]

    DERIVE --> REVIEW{needs_review?}
    REVIEW -->|low confidence, null<br/>effective_date, unresolved<br/>supersedes| ADMIN["Admin review queue"]

    style M fill:#e8e6ff,stroke:#6b5fd6
    style RETRY fill:#e8e6ff,stroke:#6b5fd6
    style FB fill:#f5f5f0,stroke:#999
```

---

### 3.1 Prompt 3 — Metadata extraction (§7.3)

**Where:** [`SYSTEM_PROMPT`, metadata_service.py:79](api/app/services/metadata_service.py#L79)
**Called from:** [`MetadataService.extract`, metadata_service.py:213](api/app/services/metadata_service.py#L213)
**Model:** router (`llama3.2:1b`)
**Position:** once per document at ingest, after parsing, before chunking

**What it does.** Reads the head and tail of a document and returns its
bibliographic metadata: type, title, reference number, dates, language,
self-assessed confidence.

**System message** (`{lgu_name}`, `{schema}` interpolated):

```
You extract metadata from local government documents of {lgu_name}. Reply with JSON
only, matching this schema exactly:

{schema}

Rules:
- Dates must be ISO format (YYYY-MM-DD). Philippine documents write dates as
  "14 March 2023", "March 14, 2023" or "03/14/2023"; convert them.
- approved_date is the date the Sanggunian approved or signed the document.
- Use null when a field is genuinely absent. Never guess a date.
- confidence is your own 0.0-1.0 estimate of the extraction.
- Do NOT infer whether the document is still in force; that is computed separately.
```

**User message** — head and tail only, never the whole document
([metadata_service.py:99](api/app/services/metadata_service.py#L99)):

```
--- document start ---
<first HEAD_CHARS characters>
--- document end ---
<last TAIL_CHARS characters>
```

The tail is omitted for short documents. This keeps a long ordinance inside the
context window, and the fields being extracted live at the two ends anyway.

**The last rule is the important one.** The model is explicitly forbidden from
judging whether a document is in force. That is
`apply_effectivity_derivation`'s job, governed by `EFFECTIVITY_POLICY`
(currently `"immediate"`). Similarly, `supersedes_references` is extracted by
regex from the raw text, never by the model, and pipeline-supplied
`reference_no` overrides the model's answer outright
([metadata_service.py:247](api/app/services/metadata_service.py#L247)).

**Guards:**

1. `EXTRACTION_SCHEMA` constrains generation; `doc_type` and `language` are enumerated.
2. Every date passes `_coerce_date` — anything before 1900 or more than five years ahead is nulled with a note, because that is extraction noise, not a fact.
3. One repair retry (§3.2), then `filename_fallback` — `doc_type=other`, confidence 0. Ingest never fails on a bad extraction; it degrades and flags for review.
4. `needs_review()` routes low confidence, a null `effective_date` on an ordinance, or an unresolved supersedes reference to the admin queue.

---

### 3.2 Prompt 5 — Extraction repair

**Where:** [`REPAIR_INSTRUCTION`, metadata_service.py:93](api/app/services/metadata_service.py#L93)
**Position:** second and final extraction attempt

Prepended to the *same* user message and re-sent with the same system prompt:

```
Your previous reply was not valid JSON matching the schema. Reply again with JSON
only, no prose and no explanation.
```

Fires exactly once. If the second attempt also fails to parse, the filename
fallback takes over. This is the only retry prompt in the codebase — the router
and the answer generator both fall back immediately rather than re-asking.

---

## 4. Catalogue import pipeline

### 4.1 Prompt 4 — Column semantic-role mapping (§9.2)

**Where:** [`LLM_MAPPING_PROMPT`, catalog_mapping.py:584](api/app/core/catalog_mapping.py#L584)
**Called from:** [`CatalogService._ask_llm_for_unresolved`, catalog_service.py:149](api/app/services/catalog_service.py#L149)
**Model:** router (`llama3.2:1b`)
**Position:** admin uploads a service-catalogue CSV; rules run first, the model
only sees columns the rules could not resolve

```mermaid
flowchart TD
    CSV[Admin uploads catalogue CSV] --> RULES["Rule-based header matching<br/>no model"]
    RULES --> UNRES{Any column<br/>unresolved?}
    UNRES -->|no| PROP
    UNRES -->|yes| LLM["<b>Column mapping</b><br/>PROMPT 4 · router model<br/>one call per column"]
    LLM --> VET["vet_proposed_role<br/>model answer scrutinised<br/>as a weaker signal than rules"]
    VET -->|rejected| UNMAPPED["Left unmapped<br/>flagged for review"]
    VET -->|accepted| PROP
    UNMAPPED --> PROP
    PROP["MappingProposal + preview rows"] --> ADMIN{Admin approves?}
    ADMIN -->|yes| COMMIT[(service_catalog rows)]

    style LLM fill:#e8e6ff,stroke:#6b5fd6
```

**System message** (inline, one line):

```
You classify columns from a local government service catalogue.
```

**User message** (`{header}`, `{samples}` interpolated):

```
You classify a column from a local government service catalogue.

Column name: {header}
Example values: {samples}

Reply with JSON only, choosing the single best semantic_role. Use "none" if the column
does not correspond to any of them.
```

The candidate roles are not in the prompt text — they arrive as an `enum` in
`LLM_MAPPING_SCHEMA` (`service_name`, `office`, `fee`, `requirements`,
`processing_time`, `contact`, `valid_from`, `valid_until`, `reference`, `code`,
`category`, `active`, `none`).

**Guards:**

1. **Rules first.** The model is never asked about a column a header rule already matched.
2. **`vet_proposed_role`** re-checks the model's answer against the sample values and the other columns' assignments. A rejected role leaves the column unmapped with the reason appended to its rationale — *the model's answer is treated as a weaker signal than a name match, not a stronger one.*
3. **`"none"` is an accepted answer**, so the model has an exit that is not a guess.
4. **Nothing commits without the admin.** The output is a `MappingProposal` with preview rows, reviewed before import.
5. Any exception is logged and the column is simply left unresolved.

---

## 5. Canned strings — no model involved

These produce user-visible text but are pure templates. Listed here so they are
not mistaken for prompts.

### 5.1 Out-of-scope refusal

[`OUT_OF_SCOPE_RESPONSE`, routing.py:306](api/app/core/routing.py#L306) — returned
directly when the router sets `intent: "out_of_scope"`, short-circuiting the
entire pipeline ([query_service.py:523](api/app/services/query_service.py#L523)).
No retrieval, no generation.

```
I can only answer questions about the ordinances, resolutions, services and public
notices of {lgu_name}.
```

### 5.2 No-answer response

[`no_answer_response`, citations.py:249](api/app/core/citations.py#L249) — fires
when generation produced no claims, or the citation guard dropped all of them.
Assembled from `NO_ANSWER_TEMPLATE`:

```
I could not find an answer to that in the {lgu_name} documents that are indexed.
{retrieved}
```

`{retrieved}` names what the retriever actually surfaced — matched service
catalogue entries first, then up to five documents with their status. It is
never empty: an empty answer is indistinguishable from a crash, and hides which
documents were found.

---

## 6. Cross-cutting mechanics

### 6.1 Reasoning is disabled everywhere

Every call sets `think: false`
([client.py:120](api/app/adapters/ollama/client.py#L120)). Ollama returns a
thinking model's reasoning in a separate `thinking` field, and left enabled it
burns the token budget before the answer starts. When `content` comes back empty
with `thinking` populated, the client raises a specific error naming the remedy
rather than a generic "no content".

`llama3.1:8b` and `llama3.2:1b` are both non-thinking models, so this is now
belt-and-braces — but it was load-bearing under the previous assignment and
should stay.

### 6.2 Every reply goes through `extract_json`

[`core/llm_output.py`](api/app/core/llm_output.py) — all four model-facing
prompts pass their reply through `extract_json()` before parsing. It strips
`<think>` blocks (including unclosed ones), unwraps ``` fences, and falls back
to scanning for the first balanced `{...}` that parses. The brace scanner is
string-aware, so an ordinance title containing a brace does not truncate the
object. Small models fence and preface JSON regardless of instructions; this is
the single choke point that absorbs it.

### 6.3 Schemas do the work the prompt text cannot

Each prompt has a matching JSON Schema passed as Ollama's `format`, which
constrains *generation* rather than merely validating output. This is why the
prompts do not repeat their field lists as prose. The comment at
[client.py:155](api/app/adapters/ollama/client.py#L155) records why: with plain
`format: "json"` the model returned valid JSON in a schema it invented —
`{"S1": "forty-five pesos"}` where the contract asked for `{"claims": [...]}` —
which parses fine and yields nothing.

| Prompt | Schema | Enumerated fields |
|--------|--------|-------------------|
| 1 Router | `ROUTER_JSON_SCHEMA` | `intent`, `temporal_mode`, `doc_types` |
| 2 Answer | `build_answer_schema(labels)` | `sources` — the real labels only |
| 3 Metadata | `EXTRACTION_SCHEMA` | `doc_type`, `language` |
| 4 Mapping | `LLM_MAPPING_SCHEMA` | `semantic_role` |

### 6.4 Every model call is traced

Stages recorded in [`core/trace.py`](api/app/core/trace.py): `router | vector |
keyword | catalog | fusion | rerank | assembly | generate`. The router's decision
is persisted per query in the non-nullable `router_output` JSONB column, and the
generate stage records kept claims, dropped claims with reasons, and the drop
rate. The admin inspector renders all of it — including `"router fallback
fired"` when it happens.

### 6.5 Where prompts do *not* exist

- **Embedding** (`bge-m3:latest`) takes no prompt and no instruction prefix.
- **Reranking** (`BAAI/bge-reranker-v2-m3`) is a cross-encoder — query/passage pairs, no prompt.
- **Parsing** ([`adapters/parsers/`](api/app/adapters/parsers/)) is entirely deterministic, including the VLM JSON path. The vision-language work happened upstream, outside this application; `vlm_json.py` only reads its output.
- **The web frontend** contains no prompts. Every model call originates in the API.

---

## 7. If you change a prompt

1. The prompt and its schema are a pair. Adding a field to one without the other means the field is either unconstrained or unemittable.
2. Check the parser. `parse_router_output`, `parse_extraction` and `parse_claims` each validate field by field, and each has unit tests feeding them deliberately malformed JSON via `ScriptedChat`.
3. Prompt 2's rules were each written in response to an observed failure — bare "No" answers, citations by heading name, paraphrased fees. Deleting a rule reopens a specific bug.
4. `tests/unit/test_llm_output.py` covers the JSON recovery layer with 24 cases and needs no running model. Run it after touching anything in the output path.

---

## 8. Standing caution on fixture data

Per `DECISIONS.md`: in all test and demonstration fixtures, **fees, offices,
processing times and requirements are invented**. They exercise the pipeline;
they must never be quoted as fact about the City of Butuan.
