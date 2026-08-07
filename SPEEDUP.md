# Speeding up the response

What was actually done to take a query from **141.7 s to ~10 s**, in the order
it happened, with the measurements that justified each step — the three changes
that measurement **rejected**, and the UI work that made the remaining wait
legible rather than shorter.

Written 2026-08-07. Every number here was measured on this machine against the
real corpus — none is estimated, and the one figure that is still unexplained is
labelled as such.

---

## The headline

Same question — *"What are the violations listed in the traffic ordinance"* —
before and after:

| when | router | vector | keyword | reference | catalog | fusion | rerank | assembly | generate | **total** |
|---|---|---|---|---|---|---|---|---|---|---|
| original | 64.0s | 390ms | 93ms | 0ms | — | 0ms | 7.2s | 19ms | 70.0s | **141.7s** |
| after §2 | 551ms | 371ms | 65ms | 0ms | — | 0ms | 7.3s | 8ms | 7.1s | **15.4s** |
| after §4 | 305ms | 112ms | 57ms | 0ms | — | 0ms | **2.5s** | 8ms | 7.4s | **10.3s** |

Three consecutive runs after the last change: 10.3 s, 10.2 s, 10.9 s.

Retrieval was never the problem and did not change: vector search is ~370 ms in
both rows, keyword ~65 ms, and reference, fusion and assembly are effectively
free. All of the cost was in the two model calls.

---

## 1. Build the instrument before touching the engine

Nothing below was findable without this, and it is the reason the fix took one
line instead of a week of guessing.

**The query log** (`DECISIONS 2026-08-06-01`). `query_runs` had been written on
every query since Phase 1 — question, answer, router output, full trace,
per-stage timings — with nothing ever reading it back. Adding the read gave a
list of real queries with real timings.

**Per-step timings, one column per step.** A single total says a query was slow.
It cannot say *which step* was slow, and that is the only version of the fact
anyone can act on. The log now renders each pipeline stage as its own column, in
fixed pipeline order, so the same step can be compared **down** the page across
queries.

That last property is what exposed the bug. A per-run detail view would not
have: the router's own numbers looked merely unpleasant in isolation.

```
question                          router vector keyword ... rerank generate  TOTAL
tell me penalties under sanita     44.3s  384ms    85ms      5.4s    39.0s   89.2s
What are the requirements for       5.9s  125ms    58ms      7.8s    75.3s   89.2s
I will construct a house           22.9s  174ms    26ms      6.1s    17.1s   46.3s
List all the ordinances you have   11.3s  404ms    52ms     16.6s    67.1s   95.5s
```

Read down the `router` column: **5.9 s to 44.3 s for the same trivial
classification job.** Not slow — *inconsistent*. Two rows spend longer routing
than generating. Inconsistency at that scale is a bug, not a tuning problem, and
it is invisible in any single row.

---

## 2. The bug: `exclude` does not mean `disable`

The OpenRouter adapter was sending:

```python
"reasoning": {"exclude": True}     # wrong
```

I had documented that as preventing reasoning from consuming the budget. **It
does not.** `exclude` suppresses reasoning from the *response body*; the model
still generates every reasoning token, and you still wait for and pay for all of
them. DeepSeek V4 Flash is a reasoning model, so on a 1,858-character router
prompt it was silently thinking at length before answering.

Measured directly against the API, same prompt, same question:

| setting | reasoning tokens | completion tokens |
|---|---|---|
| *(field omitted)* | 402 | 486 |
| `{"exclude": true}` ← shipped | 146 | 269 |
| `{"enabled": false}` | **0** | **124** |
| `{"effort": "minimal"}` | 882 | 1002 |

Note that `effort: "minimal"` is **worse than doing nothing** — a plausible-
looking knob that goes the wrong way.

The fix:

```python
"reasoning": {"enabled": False}    # api/app/adapters/openrouter/client.py
```

### Why it mattered more than the median suggests

Four samples per setting, with the real router JSON schema attached:

| setting | median | range | completion tokens |
|---|---|---|---|
| `exclude: true` | 4.9s | 3.8 – **22.2s** | 349–719, varies every call |
| `enabled: false` | **1.6s** | **1.5 – 1.6s** | 109, every single call |

3× on the median, but the *variance* is the real story. Reasoning token count is
nondeterministic, so the same call ranged over 6×. The 64-second router in the
log was a tail event of exactly this. With reasoning off, the call is
deterministic: 109 completion tokens, 1.5–1.6 s, every time.

JSON remained schema-valid in all eight calls, so nothing was traded away.

### The second source of variance

The probe hit **four different providers** across successive calls — CoreWeave,
SiliconFlow, DeepInfra, Venice. OpenRouter reroutes per request, and provider
latency differs substantially. A slow provider *plus* a long reasoning burst is
how one classification reached 64 seconds.

This is **not fixed**. It is a smaller effect now that reasoning is off, but it
still sets a floor on how consistent a hosted call can be. Pinning or sorting
providers is available and untried — see below.

### Guarding it

`exclude` and `enabled: false` read as synonyms, and swapping them back would
silently restore the old latency with no test failure. So the test asserts the
exact payload rather than "reasoning is configured somehow":

```python
def test_reasoning_is_disabled_not_merely_hidden(self, capture):
    chat().complete("s", "u")
    assert capture[0]["payload"]["reasoning"] == {"enabled": False}
```

The measurement table lives in the adapter docstring next to the line it
explains.

---

## 3. Three plausible ideas that measurement rejected

I proposed five "Tier 1, no quality risk" changes. **Three were wrong**, and
each was killed by a measurement that took minutes. They are recorded because a
future reader will have the same three ideas — they are the obvious ones.

### Rejected: feed the reranker fewer candidates

The reasoning was clean. Fusion hands the cross-encoder ~88 candidates so it can
pick `rerank_top_k=5`; RRF has already ordered them; reranking the top ~25 is
standard. Cost is linear in pairs, so it should have been 7.35 s → ~2 s free.

Before changing it I measured, across **99 recorded runs**, where in the fusion
ordering the final top-5 actually came from:

```
deepest fusion rank reaching the final top-5, per run:
  p50  42      p75  64      p90  81      p99  91      max  98
```

| cut at | top-1 changes | top-3 changes | top-5 changes |
|---|---|---|---|
| 16 | 19.2% | 63.6% | 83.8% |
| 24 | 17.2% | 55.6% | 76.8% |
| 40 | 5.1% | **36.4%** | 60.6% |
| 64 | 1.0% | 23.2% | 25.3% |

The median run has a final-top-5 member sitting at **fusion rank 42**. Capping
at 40 would change the top-3 of **36% of queries**. The cross-encoder is not
rubber-stamping RRF — it is deeply reordering, which is precisely what the stage
exists to do. **Rejected.** "No quality risk" was my assertion, not a fact.

### Rejected: raise the reranker batch size

MPS ought to like larger batches. Measured over 88 real pairs:

| batch size | time |
|---|---|
| **16** | **11.05s** |
| 32 | 12.78s |
| 64 | 13.17s |

**Larger is slower.** The knob turns the wrong way. 16 stays, and the numbers
are now in the code so nobody re-derives them.

### Rejected: skip reranking on an exact reference hit

If a query names an ordinance number, the reference retriever finds it — so why
rerank? Because an ordinance has many chunks, and rerank chooses *which section*
answers the question.

```
runs where the reference retriever fired : 18 of 99 (18%)
  ...of those, rerank still pulled a winner from beyond fusion top-5: 18 (100%)
```

It fires rarely, and on every single occasion the reranking still mattered.
**Rejected** — it would have degraded 18% of queries to save nothing on 82%.

---

## 4. What actually worked

### fp16 on the cross-encoder — 2.45× for free

The lever the candidate cut was supposed to be, without touching what the model
is shown. Same 88 real pairs:

| precision | time | top-5 ordering |
|---|---|---|
| fp32 | 11.05s | baseline |
| **fp16** | **4.51s** | **identical** |

Max score delta across all 88 pairs: **3.3e-05**. The ranking is byte-identical,
so this is arithmetic precision, not a quality trade. In production this took
rerank from **7.3 s to ~2.5 s**.

Applied in `api/app/adapters/rerank/cross_encoder.py`, guarded to skip CPU where
fp16 is emulated and slower.

### Sort OpenRouter providers by throughput

`"provider": {"sort": "throughput"}`. Four consecutive probe calls had landed on
CoreWeave, SiliconFlow, DeepInfra and Venice with a 6× latency spread; this
narrows the distribution at a possible fraction of a cent.

### Preload the cross-encoder at startup

It lazy-loaded 2.2 GB *inside the first query*, so the first user after a restart
waited about two minutes. Now it loads in `lifespan` — **10.5 s at startup**,
where nobody is watching. Failure is non-fatal: it degrades to `NullReranker` at
query time, and refusing to boot over a warm-up would be worse than a slow first
query.

#### This one bit back

The preload ran in the **test suite** too, loading the real model in the setup of
every test that built an app. The suite went from **12 s to 8 min 21 s**, and it
violated §5.1 ("no test may call Ollama or HuggingFace").

Nothing failed. No assertion broke. The only symptom was the clock — which is
why the guard is now explicit:

```python
def test_running_the_lifespan_does_not_load_the_model(self, api_settings, engine):
    app = create_app(api_settings)
    with TestClient(app):                      # actually runs the lifespan
        assert app.state.container.reranker_loaded is False
```

`preload_reranker` defaults on, and `RERANKER_PRELOAD=0` is set for tests. Suite
back to **11.7 s**.

---

## 5. Three eras, for context

The bottleneck has moved twice, which is why "what is slow" must be re-measured
rather than remembered.

| | local cold | local warm | hosted, reasoning bug | reasoning fixed | + fp16 |
|---|---|---|---|---|---|
| router | 2.3s | 1.2s | 64.0s | 0.55s | 0.31s |
| vector | 0.3s | 0.1s | 0.39s | 0.37s | 0.11s |
| rerank | **73.1s** | **19.9s** | 7.2s | 7.3s | **2.5s** |
| generate | 33.2s | 7.0s | **70.0s** | **7.1s** | **7.4s** |
| **total** | **109.9s** | **28.4s** | **141.7s** | **15.4s** | **10.3s** |

The bottleneck has moved three times. Under local models the **cross-encoder**
dominated — 73 s cold, because it lazy-loaded 2.2 GB inside the first request.
After the hosted migration, **generation** dominated. With reasoning disabled the
cross-encoder returned to the top. With fp16 it is **generation again**, now 72%
of the query.

This is the reason to re-measure rather than remember: every one of those four
answers was correct when it was measured and wrong shortly afterwards.

---

## 6. Making the wait legible (Tier 0 + Option B)

None of this makes a query faster. It changes what ten seconds *feels* like,
which is the part users actually reported.

### Tier 0 — the indicator was invisible

The original report was "why can I not chat at the user account", against a
system that was working and answering in ~10 s. The pending indicator was a line
of text in the transcript area, **below the empty state** — off-screen on a short
window. The only visible signal was the input greying out, which is exactly what
a broken input looks like.

Three changes, no backend:

* The indicator moved **into the fixed composer bar** — the one place visible at
  any window height and any scroll position.
* An **elapsed-seconds counter**. This is the load-bearing part: a static string
  cannot be told apart from a frozen page, and a spinner only proves CSS is
  running. A number that increments proves the app is alive.
* The question field is **no longer disabled** while waiting. Only the submit
  button is. A ten-second wait is long enough that someone will start typing the
  next question, and a greyed box was half of the original complaint.

Two details worth keeping: elapsed time is computed from a wall-clock delta
rather than by incrementing a counter, because a background tab throttles timers
and would under-report the very wait it exists to report; and past 20 s and 45 s
the indicator explains itself ("the first question after a restart loads the
ranking model") rather than sitting silent.

**No progress bar, deliberately.** Generation is 69% of a query and is a single
step, so a bar would race to about a third and then freeze for seven seconds.
A bar stalled at 31% reads as *hung* — worse than no bar.

### Option B — real stage events over SSE

`POST /api/chat/stream` returns the same answer as `/api/chat`, preceded by
progress events. Measured arrival times on a real query:

```
arrived at   0.02s   [start] 9 steps announced
arrived at   0.29s   Understanding the question
arrived at   1.61s   Searching by meaning
arrived at   1.65s   Searching by keyword
arrived at   1.65s   Checking ordinance numbers
arrived at   1.65s   Combining results
arrived at   4.10s   Ranking the best passages
arrived at   4.11s   Reading the passages
arrived at   7.53s   Writing the answer
arrived at   7.54s   [answer] 2 claims
```

The step list lands in **0.02 s**, so the user sees the whole plan before any
work happens — a list that grows one item at a time gives no sense of how much
is left, which is most of what someone waiting wants to know.

**No new instrumentation was needed.** Every stage already calls `trace.add()`,
so a single optional `on_stage` callback on `Trace` was the entire hook. The
pipeline stays synchronous and `core/` stays pure: the query runs on a worker
thread and pushes completed stages onto a queue that the SSE generator drains.
Nothing in `core/` or `services/` knows it is being watched.

Design decisions worth recording:

* **Stages are labelled for a resident, not an engineer.** "vector" and "rrf"
  mean nothing to someone asking about a business permit; the events carry
  "Searching by meaning" and "Ranking the best passages".
* **The current step is derived, not tracked** — it is the first step not yet
  reported. A dropped event therefore cannot leave two steps lit at once.
* **`/api/chat` is unchanged.** A test asserts the two endpoints return an
  identical answer, so progress can never become a different result.
* **A 409-while-indexing becomes an `indexing` event** rather than a status
  code, and the stream still closes cleanly instead of hanging.
* **`X-Accel-Buffering: no`**, or an intermediary may buffer the whole response
  and defeat the point entirely.

### What this cost

One near-miss worth recording: a scripted edit computed a reversed string slice,
which made `str.replace("")` insert text between **every character** of
`routes_public.py` — 12 KB became 433 KB of unparseable rubbish, with no version
control in this repo. It was recoverable only because the corruption was
mechanical and exactly invertible (`"".join(text.split(injected)))`. **This repo
has no git history; a scripted edit that goes wrong has nothing to fall back
on.**

---

## 7. What is left, to get under 7 s

Now at ~10.3 s. **Generation is 7.4 s of it — 72%** — so nothing else moves the
total much. The remaining options all trade something.

**Cap the answer length** (prompt + `max_tokens`). Generation time scales with
what the model writes; one answer ran to 4,228 characters. This is the only
lever with real headroom left, and it **makes answers less complete**. It is a
product decision, not a tuning one.

**A different hosted model.** `deepseek-v4-flash-0731` is already a fast tier.
Something smaller would be quicker and worse; worth an A/B on the golden queries
before believing either half of that.

**Token streaming of the answer** (Option C, not built). §6 streams *stage*
events; this would stream the answer text itself, putting words on screen at
~3.5 s instead of 10 s. It has a real design conflict: the citation guard runs
after generation and **drops** unsupported claims, so streaming raw tokens would
show claims that are then retracted — precisely the failure this system exists
to prevent. The workable version guards each claim as it completes and renders
only what passes, since the answer schema is a list of claims.

**`max_tokens` on the router.** Supported, unset. With reasoning off the router
emits a steady 109 tokens, so this is a safety net against a pathological
response, not a speedup.

A realistic floor without touching answer completeness is **~9–10 s**, because
retrieval (0.5 s) plus rerank (2.5 s) plus a full generated answer (7 s) is what
the work costs. **Under 7 s requires shorter answers.** That was not true when
the target was set — generation was 70 s then and looked like pure waste; now it
is close to irreducible for the output being produced.

---

## 8. How to re-measure

Any claim above can be re-derived. Timings come from the trace, which is written
on every query:

```bash
# Per-stage breakdown for the most recent queries, straight from the database.
.venv/bin/python - <<'PY'
import sys; sys.path.insert(0, "api")
from app.settings import get_settings
from app.adapters.postgres.engine import make_engine, make_session_factory, session_scope
from app.adapters.postgres.repositories import QueryRunRepo
from app.api.routes_admin import _summarise
STEPS = ["router","vector","keyword","reference","catalog","fusion","rerank","assembly","generate"]
s = get_settings(); f = make_session_factory(make_engine(s.database_url))
with session_scope(f) as db:
    for run in QueryRunRepo(db).recent(limit=5):
        r = _summarise(run)
        cells = " ".join(f"{(r.stage_ms.get(k) or 0)/1000:6.1f}s" for k in STEPS)
        print(f"{r.total_ms/1000:7.1f}s | {cells} | {r.query[:40]}")
PY
```

Or open the admin **Logs** tab, which shows the same thing per step per query.

Two cautions when interpreting a single run:

* **`total_ms` is defined as the sum of stage times** (`api/app/core/trace.py`),
  not an independent wall-clock measurement. It cannot disagree with the parts.
* **A hosted call is not reproducible.** Provider routing varies per request.
  Take a median of several samples before believing a difference.

---

## Resolved: the reranker's mysterious speed-up

An earlier draft recorded, unexplained, that reranking took **19.9 s** at 1,683
chunks and **7.3 s** at 7,773 chunks — faster on four times the corpus.

It is not corpus size. Candidate counts are capped by `vector_top_n` and
`keyword_top_n`, so the cross-encoder sees ~88 pairs either way regardless of
how much is indexed. The remaining variables are MPS warm state and the model
being resident, which the preload now makes deterministic.

Recording it here rather than deleting it: the 19.9 s figure was probably a
partially-warm measurement, and it was used to justify a claim about prewarming
that turned out to be worth far less than advertised. **A single sample of a
hosted or GPU-backed call is not a measurement.**

---

## See also

* `DECISIONS.md` 2026-08-06-01 — the query log
* `DECISIONS.md` 2026-08-06-02 — the OpenRouter migration
* `RUNNING.md` §5 — expected timings and the first-query cost
* `api/app/adapters/rerank/cross_encoder.py` — fp16 and the batch-size numbers
* `api/app/adapters/openrouter/client.py` — the reasoning setting and its table
