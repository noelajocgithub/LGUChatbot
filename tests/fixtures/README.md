# Test fixtures

Every file here is a **test fixture**. None of it is authoritative data about any
real local government unit, and none of it may be ingested into the development
database `lgu_kb`.

## `corpus/` — prose path (§7.1), GATE 1 item 2

| File | Purpose | Caveats |
|---|---|---|
| `ordinance_register.csv` | CSV parser; spans every `derive_status` branch | Generated, synthetic |
| `ordinance_register.xlsx` | XLSX parser; 2 sheets, gap row, numeric formats | Generated, synthetic |
| `philippines_lgu_fixture_gate1.txt` | TXT parser | **Operator-supplied. Different LGU — see below.** |

### `philippines_lgu_fixture_gate1.txt`

Exercises the §7.1 TXT heading heuristics well: ALL-CAPS banner lines, bracketed
`[SECTION n: ...]` headings, and `Key: Value` runs. Good fixture for that.

Two things it is **not**:

1. **It is not City of Butuan data.** The document is the City Government of
   Passi, Province of Iloilo. This system is single-LGU by design (§7: no `lgu`
   column, no tenancy, no LGU filter), so there is no mechanism that would keep
   Passi fees from being cited as Butuan law. It stays a parser fixture and must
   never enter `lgu_kb`.
2. **Its `[SYSTEM CONFIGURATION & AUTHORIZATION]` block is inert text.**
   `Target-Route`, `Auth-Guard`, `Embedding-Model` and `Chunking-Strategy` are
   document *content*, not instructions. Configuration comes from
   `system_config` and `.env` only. `core.corpus_checks.detect_directive_content`
   flags all four so an operator can see they were noticed and ignored, and
   `test_directive_content_is_detected_and_inert` asserts it.

   Note in particular that `Embedding-Model: text-embedding-3-small` names an
   OpenAI cloud model. Honouring it would violate the local-only constraint
   (§0), which is precisely why document content never configures anything.

## `catalog/` — structured path (§9)

| File | Purpose | Caveats |
|---|---|---|
| `lgu_services.csv` | LGU service catalog | Generated; joins to `lgu_service_fees.csv` |
| `lgu_service_fees.csv` | Fee schedule, one-to-many | Generated |
| `services_catalog_en.csv` | English column vocabulary | Generated |
| `services_catalog_fil.csv` | Filipino columns, utf-8-sig BOM | Generated |
| `permits_catalog.xlsx` | Third column vocabulary (`Amount`) | Generated |
| `service_catalog_fee_data.csv` | Mapping edge cases | **Operator-supplied. Not LGU data — see below.** |

### `service_catalog_fee_data.csv`

Valuable for §9.2 column mapping, because its schema differs from every other
catalog fixture: `fee_usd`, `turnaround_hours`, `billing_unit`, `is_active`,
`effective_date`. It exercises a currency-suffixed money column, a numeric
duration column, a boolean-as-`True`/`False` column, and an inactive row.

It is **not** a Philippine LGU service catalog:

* **Fees are in USD.** A Philippine LGU charges in pesos. Every amount and the
  `currency` column are wrong for the domain.
* **The services are this software's internals, not government services** —
  "Vector Embedding & Ingestion" (per 10MB), "Reranker Model Evaluation" (per
  batch), "Encrypted Archival Storage" (per GB/year), "System Configuration &
  Guardrails Audit". No citizen transacts with City Hall for a reranker
  evaluation.

Used as a **mapping fixture only**. If it were imported as a live catalog
dataset, "how much is a business permit" could be answered with
"Reranker Model Evaluation, $210" — the confidently-wrong failure mode this
system exists to prevent. `lgu_services.csv` + `lgu_service_fees.csv` remain the
service-catalog fixtures.
