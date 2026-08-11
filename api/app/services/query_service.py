"""The query pipeline (§7.5–§7.8). Composes core + ports. No SQL, no HTTP.

    router → retrieval → fusion → rerank → assembly → generate → citation guard

Every stage appends to the ``Trace`` unconditionally, in development and in
production, so a pipeline test reads as an assertion on the trace rather than as
log scraping.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any

from app.core.assembly import AssembledContext, SectionView, assemble, render_sources
from app.core.chunking import estimate_tokens
from app.core.citations import (
    GuardResult,
    guard,
    no_answer_response,
    parse_claims,
)
from app.core.fusion import DEFAULT_K, DEFAULT_WEIGHTS, fuse
from app.core.llm_output import extract_json
from app.core.routing import (
    ROUTER_JSON_SCHEMA,
    RouterDecision,
    build_router_prompt,
    fallback_decision,
    out_of_scope_answer,
    parse_router_output,
)
from app.core.trace import Trace
from app.ports.retriever import Candidate, RankedList, RetrievalQuery, RetrieverPort
from app.ports.services import ChatPort, EmbeddingPort, RerankerPort

logger = logging.getLogger("lgu_kb.query")

#: A real JSON Schema, passed to Ollama's `format` so generation is constrained
#: rather than merely requested. See DECISIONS 2026-08-05-09.
ANSWER_SCHEMA = {
    "type": "object",
    "properties": {
        "claims": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "sources": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["text", "sources"],
            },
        },
        "unsupported_note": {"type": "string"},
    },
    "required": ["claims"],
}

#: The human-readable shape, for the prompt. The schema constrains the output;
#: this shows the model what a *good* answer looks like.
ANSWER_SHAPE = {
    "claims": [{"text": "one sentence of the answer", "sources": ["S1", "S3"]}],
    "unsupported_note": "string or omitted",
}


def build_answer_schema(labels: list[str]) -> dict:
    """The answer schema, with `sources` restricted to the labels that exist.

    An `enum` of the real labels makes a hallucinated citation ID *impossible to
    emit* rather than merely forbidden. Without it, gemma4:e2b cites what looks
    like a source to a human — "Section G.12. PENAL CLAUSE" — which the guard
    then correctly drops, silently costing a perfectly good answer.

    The citation guard stays exactly as it is: this closes the common case at
    the source, and the guard remains the defence for everything else,
    including a model that ignores the schema entirely.
    """
    source_item: dict = {"type": "string"}
    if labels:
        source_item["enum"] = labels

    return {
        "type": "object",
        "properties": {
            "claims": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string"},
                        "sources": {"type": "array", "items": source_item},
                    },
                    "required": ["text", "sources"],
                },
            },
            "unsupported_note": {"type": "string"},
        },
        "required": ["claims"],
    }


ANSWER_SYSTEM_PROMPT = """You answer questions about the ordinances, \
resolutions and services of {lgu_name}, using only the sources provided.

Reply with JSON only:
{schema}

Rules:
- Every claim must carry at least one source ID from the provided sources.
- Split the answer into one claim per sentence.
- If the sources do not answer the question, say so plainly in a single claim \
rather than filling the gap.
- When a source is superseded or expired, state that explicitly and name the \
successor if the sources identify one.
- Never cite a source ID that does not appear below.
- `text` must be the answer itself, in your own words. Do not repeat the \
question, and do not put the answer in `unsupported_note`.
- Each claim must be a complete sentence that names the specific office, fee, \
period or requirement it refers to. A bare answer such as "No" or "The \
barangay" is not acceptable — say which barangay and under what provision.
- Every claim carries its source ID in the `sources` field. In the `text` \
itself, also name the ordinance and the provision when the source block states \
them — "Section 12 of Ordinance No. 6815-2023 requires…" — because a reader \
quoting your answer to a city officer needs the ordinance number, not "S1". \
Take the number and heading from the source block; never invent either, and \
say nothing about provenance when the block does not state it.
- Answer in full. If several provisions bear on the question, give each as its \
own claim rather than stopping at the first. A one-sentence answer to a \
question with five relevant provisions is a worse answer, not a tidier one.
- Sources labelled "C" are service catalogue entries: rows of a city service \
directory, listing the office, fee, requirements and processing time for one \
service. They answer "how do I get X" questions directly. Treat a C source as \
authoritative for those details and use it — do not say the answer is missing \
when a C source lists it.
- When you use a C source, copy its values exactly as written — the office \
name, the fee, the processing time, each requirement. Do not paraphrase them, \
round them, or merge two fields into one phrase.
- If a C source names the service but does not record the exact figure asked \
for, say what it does record and say plainly that the amount is not listed. \
Never supply a figure that appears in no source: a wrong fee is worse than an \
acknowledged gap.

The available source IDs are: {labels}."""


@dataclass
class AnswerResult:
    answer: str
    trace: Trace
    decision: RouterDecision
    context: AssembledContext
    guard_result: GuardResult | None = None
    chat_model: str | None = None
    sources: list = field(default_factory=list)

    @property
    def dropped_claims(self) -> list[dict]:
        if self.guard_result is None:
            return []
        return [
            {"text": d.text, "sources": d.sources, "reason": d.reason.value, "detail": d.detail}
            for d in self.guard_result.dropped
        ]


class SectionLoader:
    """What ``assemble`` needs from the database, kept behind one seam."""

    def __init__(self, section_repo, chunk_repo) -> None:
        self.section_repo = section_repo
        self.chunk_repo = chunk_repo

    def views(self, candidates: list[Candidate]) -> dict[int, SectionView]:
        ids = [c.section_id for c in candidates if c.section_id is not None]
        views: dict[int, SectionView] = {}
        for section_id, row in self.section_repo.by_ids(ids).items():
            views[section_id] = SectionView(
                section_id=section_id,
                text=row.text,
                # The same estimator assembly's budget uses. Counting words here
                # while the budget counts tokens let a 1410-token section pass a
                # 1200-token gate, because dense legal text has long words.
                token_count=estimate_tokens(row.text),
                heading_path=row.heading_path,
            )
        return views

    def neighbours(self, candidates: list[Candidate]) -> dict[int, list[str]]:
        """Adjacent chunk texts for every candidate, in one query.

        Was one round-trip per candidate; with a top-8 rerank that is eight
        queries per answer for what is a single indexed lookup.
        """
        ids = [c.chunk_id for c in candidates if c.chunk_id is not None]
        return self.chunk_repo.neighbours_bulk(ids)


class QueryService:
    def __init__(
        self,
        *,
        embedding: EmbeddingPort,
        chat: ChatPort,
        router_chat: ChatPort,
        reranker: RerankerPort,
        retrievers: list[RetrieverPort],
        catalog_retriever: RetrieverPort | None = None,
        section_loader: SectionLoader,
        lgu_name: str,
        config: dict | None = None,
        query_run_repo=None,
        ingest_lock=None,
    ) -> None:
        #: §9.4: the catalog runs **beside** the document pipeline, never
        #: through it. Held separately from `retrievers` so it is structurally
        #: impossible to pass it to fusion by accident.
        self.catalog_retriever = catalog_retriever
        #: Optional so unit tests can run the pipeline without a database.
        self.query_run_repo = query_run_repo
        #: §2.6: chat is refused while an ingest holds the lock.
        self.ingest_lock = ingest_lock
        self.embedding = embedding
        self.chat = chat
        self.router_chat = router_chat
        self.reranker = reranker
        self.retrievers = retrievers
        self.section_loader = section_loader
        self.lgu_name = lgu_name
        self.config = config or {}

    def _cfg(self, key: str, default):
        value = self.config.get(key, default)
        return value if value is not None else default

    #: retriever name → the §12 key holding its result limit.
    LIMIT_KEYS = {
        "vector": "vector_top_n",
        "keyword": "keyword_top_n",
        "reference": "keyword_top_n",
        "catalog": "catalog_top_n",
    }

    def _limit_for(self, retriever_name: str) -> int:
        return self._cfg(self.LIMIT_KEYS.get(retriever_name, "vector_top_n"), 50)

    # -- stages ------------------------------------------------------------- #

    def route(self, query: str, *, today: date, trace: Trace) -> RouterDecision:
        started = time.monotonic()
        try:
            system, user = build_router_prompt(query, lgu_name=self.lgu_name, today=today)
            reply = self.router_chat.complete(system, user, json_schema=ROUTER_JSON_SCHEMA)
            decision = parse_router_output(extract_json(reply), query=query, today=today)
        except Exception as exc:
            # Router failure must not break chat (§7.5).
            logger.warning("router failed: %s", exc)
            decision = fallback_decision(query, today=today, reason=f"{type(exc).__name__}: {exc}")

        trace.add(
            "router",
            took_ms=(time.monotonic() - started) * 1000,
            input_summary={"query": query, "today": today.isoformat()},
            output={
                "intent": decision.intent,
                "temporal_mode": decision.temporal_mode,
                "as_of_date": decision.as_of_date.isoformat(),
                "doc_types": decision.doc_types,
                "search_terms": decision.search_terms,
                "rewritten_query": decision.rewritten_query,
                "needs_catalog": decision.needs_catalog,
            },
            notes=decision.notes,
        )
        return decision

    def retrieve(self, decision: RouterDecision, *, trace: Trace) -> list[RankedList]:
        embedding = self.embedding.embed([decision.rewritten_query])[0]
        query = RetrievalQuery(
            text=decision.rewritten_query,
            embedding=embedding,
            terms=decision.search_terms,
            as_of=decision.as_of_date,
            temporal_mode=decision.temporal_mode,
            doc_types=decision.doc_types,
        )

        lists = self._run_retrievers(query, trace=trace)

        # §10: an empty result must distinguish "nothing matched" from "matched
        # but filtered out". The router guesses doc_types from the question, and
        # one mis-classified document is enough to filter away the only relevant
        # match — which then reads to the user as "we have no information",
        # the most misleading possible answer.
        if not any(ranked.candidates for ranked in lists) and (
            query.doc_types or query.temporal_mode == "current"
        ):
            relaxed = replace(query, doc_types=[], temporal_mode="any")
            retried = self._run_retrievers(relaxed, trace=trace, suffix=":relaxed")
            if any(ranked.candidates for ranked in retried):
                excluded_by = []
                if query.doc_types:
                    excluded_by.append(f"doc_types={query.doc_types}")
                if query.temporal_mode == "current":
                    excluded_by.append(f"temporal_mode=current as of {query.as_of}")
                trace.add(
                    "retrieval_relaxed",
                    input_summary={"original_filters": excluded_by},
                    output={"recovered": sum(len(r) for r in retried)},
                    notes=[
                        "no results under the router's filters; retried without them",
                        f"documents existed but were excluded by {', '.join(excluded_by)}",
                    ],
                )
                return retried
        return lists

    def _run_retrievers(
        self, query: RetrievalQuery, *, trace: Trace, suffix: str = ""
    ) -> list[RankedList]:
        lists: list[RankedList] = []
        for retriever in self.retrievers:
            started = time.monotonic()
            # Each retriever gets its own §12 limit. Using vector_top_n for all
            # of them would make keyword_top_n and catalog_top_n dead config the
            # moment Phase 2 lands.
            limit = self._limit_for(retriever.name)
            ranked = retriever.retrieve(query, limit)
            lists.append(ranked)
            trace.add(
                retriever.name + suffix,
                took_ms=(time.monotonic() - started) * 1000,
                input_summary={
                    "limit": limit,
                    "temporal_mode": query.temporal_mode,
                    "doc_types": query.doc_types,
                },
                output=[_candidate_summary(c) for c in ranked.candidates],
            )
        return lists

    def retrieve_catalog(self, decision: RouterDecision, *, trace: Trace) -> list[Candidate]:
        """Structured service rows, in parallel with document retrieval (§9.4).

        These results **bypass fusion and rerank entirely**. Structured rows are
        selected by SQL predicates, not scored against prose chunks, so fusing
        them would compare incomparable scores and reranking them would ask a
        cross-encoder to judge a table row as if it were a passage.
        """
        if self.catalog_retriever is None or not decision.needs_catalog:
            return []

        started = time.monotonic()
        query = RetrievalQuery(
            text=decision.rewritten_query,
            embedding=None,
            terms=decision.search_terms,
            as_of=decision.as_of_date,
            temporal_mode=decision.temporal_mode,
            doc_types=decision.doc_types,
            filters=decision.filters,
        )
        ranked = self.catalog_retriever.retrieve(query, self._cfg("catalog_top_n", 5))
        trace.add(
            "catalog",
            took_ms=(time.monotonic() - started) * 1000,
            input_summary={
                "limit": self._cfg("catalog_top_n", 5),
                "needs_catalog": decision.needs_catalog,
                "filters": decision.filters.get("catalog") or {},
            },
            output=[_candidate_summary(c) for c in ranked.candidates],
            notes=["catalog bypasses fusion and rerank (§9.4)"],
        )
        return list(ranked.candidates)

    def fuse(self, lists: list[RankedList], *, trace: Trace) -> list[Candidate]:
        started = time.monotonic()
        fused = fuse(
            lists,
            k=self._cfg("rrf_k", DEFAULT_K),
            weights=self._cfg("rrf_weights", DEFAULT_WEIGHTS),
        )
        notes = []
        contributing = [ranked for ranked in lists if ranked.candidates]
        if len(contributing) <= 1:
            # Be honest in the inspector: one list is not fusion, it is just
            # that list's ordering wearing a different name.
            only = contributing[0].retriever if contributing else "none"
            notes.append(f"degenerate fusion — only {only} contributed candidates")
        else:
            notes.append("fused " + ", ".join(f"{r.retriever}({len(r)})" for r in contributing))
        trace.add(
            "fusion",
            took_ms=(time.monotonic() - started) * 1000,
            input_summary={"lists": [{"retriever": rl.retriever, "n": len(rl)} for rl in lists]},
            output=[_candidate_summary(c) for c in fused],
            notes=notes,
        )
        return fused

    def rerank(self, query: str, candidates: list[Candidate], *, trace: Trace) -> list[Candidate]:
        started = time.monotonic()
        top_k = self._cfg("rerank_top_k", 8)
        notes: list[str] = []
        try:
            reranked = self.reranker.rank(query, candidates, top_k)
        except Exception as exc:
            logger.error("reranker failed: %s", exc)
            notes.append(f"reranker raised {type(exc).__name__}; passed through unranked")
            reranked = candidates[:top_k]

        if "Null" in getattr(self.reranker, "name", ""):
            notes.append("NullReranker active")
        trace.add(
            "rerank",
            took_ms=(time.monotonic() - started) * 1000,
            input_summary={
                "in": len(candidates),
                "top_k": top_k,
                "reranker": getattr(self.reranker, "name", "unknown"),
            },
            output=[_candidate_summary(c) for c in reranked],
            notes=notes,
        )
        return reranked

    def assemble(
        self,
        candidates: list[Candidate],
        *,
        trace: Trace,
        catalog: list[Candidate] | None = None,
    ) -> AssembledContext:
        started = time.monotonic()
        # Catalog rows are appended *after* the reranked chunks, so they keep
        # their own ordering and get their own [C1], [C2] labels.
        context = assemble(
            [*candidates, *(catalog or [])],
            sections=self.section_loader.views(candidates),
            neighbours=self.section_loader.neighbours(candidates),
            budget_tokens=self._cfg("context_budget_tokens", 6000),
            parent_max_tokens=self._cfg("parent_expansion_max_tokens", 1200),
            jaccard_threshold=self._cfg("dedupe_jaccard_threshold", 0.85),
            neighbour_pad_below_tokens=self._cfg("neighbour_pad_below_tokens", 250),
            neighbour_max_tokens=self._cfg("neighbour_max_tokens", 200),
        )
        trace.add(
            "assembly",
            took_ms=(time.monotonic() - started) * 1000,
            input_summary={"candidates": len(candidates), "catalog_rows": len(catalog or [])},
            output={
                "sources": [
                    {
                        "label": s.label,
                        "reference_no": s.reference_no,
                        "status": s.status,
                        "expanded": s.expanded_to_parent,
                        "tokens": s.token_count,
                    }
                    for s in context.sources
                ],
                "dropped_for_budget": context.dropped_for_budget,
                "deduped": context.deduped,
                "total_tokens": context.total_tokens,
            },
            notes=context.notes,
        )
        return context

    def generate(self, question: str, context: AssembledContext, *, trace: Trace):
        started = time.monotonic()
        labels = [source.label for source in context.sources]
        system = ANSWER_SYSTEM_PROMPT.format(
            lgu_name=self.lgu_name,
            schema=json.dumps(ANSWER_SHAPE, indent=2),
            labels=", ".join(labels) or "none",
        )
        user = f"Sources:\n\n{render_sources(context)}\n\nQuestion: {question}"
        notes: list[str] = []
        claims = []
        try:
            reply = self.chat.complete(
                system,
                user,
                json_schema=build_answer_schema(labels),
                temperature=self._cfg("answer_temperature", 0.2),
            )
            claims = parse_claims(extract_json(reply))
            if not claims:
                notes.append("generator returned no parseable claims")
        except Exception as exc:
            logger.error("generation failed: %s", exc)
            notes.append(f"generation error: {type(exc).__name__}: {exc}")

        result = guard(claims, context, ngram_length=self._cfg("citation_ngram_length", 6))
        if result.dropped:
            notes.append(f"citation guard dropped {len(result.dropped)} of {len(claims)}")
        trace.add(
            "generate",
            took_ms=(time.monotonic() - started) * 1000,
            input_summary={"sources": len(context.sources), "question": question},
            output={
                "kept": [{"text": c.text, "sources": c.sources} for c in result.kept],
                "dropped": [
                    {"text": d.text, "sources": d.sources, "reason": d.reason.value}
                    for d in result.dropped
                ],
                "drop_rate": round(result.drop_rate, 3),
            },
            notes=notes,
        )
        return result

    # -- entry point --------------------------------------------------------- #

    def answer(
        self,
        question: str,
        *,
        today: date,
        on_stage: Callable[[Any], None] | None = None,
    ) -> AnswerResult:
        """Answer a question.

        ``on_stage`` is called as each pipeline stage completes, which is how
        the streaming endpoint reports progress. It changes nothing about the
        result — a caller that passes nothing gets exactly the previous
        behaviour, and every existing caller does.
        """
        # Refuse before doing any work: loading an embedding model alongside a
        # running ingest is exactly what the lock exists to prevent (§2.6).
        if self.ingest_lock is not None:
            self.ingest_lock.guard()

        trace = Trace(query_id=uuid.uuid4().hex[:12], on_stage=on_stage)
        decision = self.route(question, today=today, trace=trace)

        if decision.is_out_of_scope:
            trace.add("generate", notes=["out of scope; retrieval skipped"])
            empty = assemble([])
            result = AnswerResult(
                answer=out_of_scope_answer(self.lgu_name),
                trace=trace,
                decision=decision,
                context=empty,
                chat_model=getattr(self.chat, "model", None),
            )
            self._persist(question, result)
            return result

        lists = self.retrieve(decision, trace=trace)
        # Runs in parallel with the document path and joins only at assembly.
        catalog_rows = self.retrieve_catalog(decision, trace=trace)

        fused = self.fuse(lists, trace=trace)
        reranked = self.rerank(decision.rewritten_query, fused, trace=trace)
        context = self.assemble(reranked, catalog=catalog_rows, trace=trace)
        result = self.generate(question, context, trace=trace)

        answer = result.answer_text()
        if not answer:
            # Never emit an empty answer (§7.8).
            answer = no_answer_response(context, lgu_name=self.lgu_name)
            stage = trace.stage("generate")
            if stage is not None:
                stage.note("all claims dropped; returned the explicit no-answer response")

        answer_result = AnswerResult(
            answer=answer,
            trace=trace,
            decision=decision,
            context=context,
            guard_result=result,
            chat_model=getattr(self.chat, "model", None),
            sources=context.sources,
        )
        self._persist(question, answer_result)
        return answer_result

    def _persist(self, question: str, result: AnswerResult) -> None:
        """Record the run for the inspector and for `dropped_claims` (§3, §7.8).

        Never allowed to fail the request: a bookkeeping error must not lose an
        answer the user already has.
        """
        if self.query_run_repo is None:
            return
        try:
            self.query_run_repo.create(
                query=question,
                as_of_date=result.decision.as_of_date,
                router_output=result.trace.stage("router").output
                if result.trace.stage("router")
                else {},
                trace=result.trace.to_dict(),
                answer=result.answer,
                dropped_claims=result.dropped_claims or None,
                latency_ms=result.trace.latency_ms,
                chat_model=result.chat_model,
            )
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("could not persist query run: %s", exc)


def _candidate_summary(candidate: Candidate) -> dict:
    """Compact form for the trace. The inspector needs all three scores.

    ``catalog_row_id`` and ``source_kind`` are carried so the inspector can tell
    a catalog row from a chunk — and so that asserting "no catalog row reached
    fusion" is a real check rather than a vacuous one against a key that the
    summary never emitted.
    """
    return {
        "chunk_id": candidate.chunk_id,
        "document_id": candidate.document_id,
        "catalog_row_id": candidate.catalog_row_id,
        "source_kind": candidate.source_kind,
        "rank": candidate.rank,
        "score": round(candidate.score, 4),
        "fusion_score": round(candidate.fusion_score, 6) if candidate.fusion_score else None,
        "rerank_score": round(candidate.rerank_score, 4) if candidate.rerank_score else None,
        "reference_no": candidate.metadata.get("reference_no"),
        "status": candidate.metadata.get("status"),
        "heading_path": candidate.metadata.get("heading_path"),
        "dataset": candidate.metadata.get("dataset"),
        "data": candidate.metadata.get("data"),
        "match": candidate.metadata.get("match"),
        "filters_relaxed": candidate.metadata.get("filters_relaxed"),
        "preview": candidate.text[:160],
        "fusion_ranks": candidate.metadata.get("fusion_ranks"),
    }
