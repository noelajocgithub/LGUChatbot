"""Query router parsing, validation and fallback (§7.5). Pure.

The adapter only makes the call; every decision about what the model said —
and what to do when it says nothing usable — lives here, where it is testable
by feeding `ScriptedChat` invalid JSON.

**Router failure must not break chat.** On any error the fallback fires:
`factual_lookup`, today, `current`, search terms from the raw query. The trace
records `"router fallback fired"` and the inspector shows it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

from app.core.temporal import parse_date

Intent = Literal[
    "factual_lookup",
    "service_inquiry",
    "status_check",
    "summarization",
    "comparison",
    "out_of_scope",
]
TemporalMode = Literal["current", "historical", "any"]

VALID_INTENTS: set[str] = {
    "factual_lookup",
    "service_inquiry",
    "status_check",
    "summarization",
    "comparison",
    "out_of_scope",
}
VALID_MODES: set[str] = {"current", "historical", "any"}
VALID_DOC_TYPES: set[str] = {
    "ordinance",
    "resolution",
    "service",
    "report",
    "announcement",
    "other",
}

#: Words carrying no retrieval signal. Kept deliberately small — over-trimming
#: costs recall, and the vector retriever handles common words fine.
STOPWORDS = {
    "a",
    "an",
    "the",
    "is",
    "are",
    "was",
    "were",
    "of",
    "for",
    "to",
    "in",
    "on",
    "at",
    "by",
    "and",
    "or",
    "what",
    "how",
    "much",
    "many",
    "does",
    "do",
    "did",
    "can",
    "i",
    "me",
    "my",
    "we",
    "you",
    "it",
    "this",
    "that",
    "there",
    "please",
}


@dataclass
class RouterDecision:
    intent: Intent = "factual_lookup"
    doc_types: list[str] = field(default_factory=list)
    as_of_date: date = date(1970, 1, 1)
    temporal_mode: TemporalMode = "current"
    date_range: dict[str, str | None] = field(default_factory=dict)
    needs_documents: bool = True
    #: §9.4: now takes effect.
    needs_catalog: bool = False
    #: Structured constraints for the catalog, e.g.
    #: ``{"catalog": {"office": "City Health Office", "fee_max": 500}}``.
    filters: dict[str, Any] = field(default_factory=dict)
    search_terms: list[str] = field(default_factory=list)
    rewritten_query: str = ""
    #: True when the fallback fired. Surfaced in the trace and the inspector.
    fallback: bool = False
    notes: list[str] = field(default_factory=list)

    @property
    def is_out_of_scope(self) -> bool:
        return self.intent == "out_of_scope"


#: Phrasings that ask how to *obtain* something, rather than what a rule says.
#: Deliberately about the shape of the question, not about service vocabulary:
#: "permit" and "fee" appear constantly in ordinance questions too, and matching
#: those would send every query to the catalogue.
SERVICE_QUESTION_PATTERNS = (
    r"\bhow (?:do|can|would) (?:i|we|you)\b",
    r"\bhow (?:to|much is|much does)\b",
    r"\bwhere (?:do|can) (?:i|we|you)\b",
    r"\bwhere is\b.*\b(?:office|desk|counter)\b",
    r"\bwhat (?:are|is) the requirements?\b",
    r"\bwhat do i need\b",
    r"\bhow long does it take\b",
    r"\bapply for\b",
    r"\bwho (?:do|should) i (?:contact|approach|see)\b",
)

_SERVICE_QUESTION_RE = re.compile("|".join(SERVICE_QUESTION_PATTERNS), re.IGNORECASE)


def looks_like_a_service_question(query: str) -> bool:
    """Is this a question about *obtaining* something from the city?

    A backstop for the router, not a replacement: it fires on the phrasing of
    the question, so it costs nothing on a model that already answered
    correctly and rescues the case where the model did not.
    """
    return bool(_SERVICE_QUESTION_RE.search(query))


def naive_terms(query: str, *, limit: int = 12) -> list[str]:
    """Search terms without a model. The fallback's term source."""
    words = re.findall(r"[\w'-]+", query.lower())
    terms = [word for word in words if word not in STOPWORDS and len(word) > 1]
    seen: list[str] = []
    for term in terms:
        if term not in seen:
            seen.append(term)
    return seen[:limit]


def fallback_decision(query: str, *, today: date, reason: str) -> RouterDecision:
    """The documented failure state (§7.5). Chat continues; the trace records it."""
    return RouterDecision(
        intent="factual_lookup",
        as_of_date=today,
        temporal_mode="current",
        search_terms=naive_terms(query),
        rewritten_query=query.strip(),
        fallback=True,
        notes=["router fallback fired", reason],
    )


def parse_router_output(payload: Any, *, query: str, today: date) -> RouterDecision:
    """Validate the model's JSON into a RouterDecision, or fall back.

    Every field is validated independently: a model that gets ``temporal_mode``
    wrong but ``intent`` right should not lose the whole decision. Only an
    unusable payload triggers the full fallback.
    """
    if not isinstance(payload, dict):
        return fallback_decision(query, today=today, reason="router output was not an object")

    decision = RouterDecision(as_of_date=today, rewritten_query=query.strip())
    notes: list[str] = []

    intent = payload.get("intent")
    if isinstance(intent, str) and intent in VALID_INTENTS:
        decision.intent = intent  # type: ignore[assignment]
    elif intent is not None:
        notes.append(f"unknown intent {intent!r}; used factual_lookup")

    mode = payload.get("temporal_mode")
    if isinstance(mode, str) and mode in VALID_MODES:
        decision.temporal_mode = mode  # type: ignore[assignment]
    elif mode is not None:
        notes.append(f"unknown temporal_mode {mode!r}; used current")

    doc_types = payload.get("doc_types")
    if isinstance(doc_types, list):
        valid = [d for d in doc_types if isinstance(d, str) and d in VALID_DOC_TYPES]
        rejected = [d for d in doc_types if d not in valid]
        decision.doc_types = valid
        if rejected:
            notes.append(f"dropped unknown doc_types {rejected}")

    # as_of_date defaults to the injected clock's today unless the query names
    # a date. A date outside the plausible window is noise, not an instruction.
    as_of = payload.get("as_of_date")
    if isinstance(as_of, str):
        parsed = parse_date(as_of, today=today)
        if parsed is not None:
            decision.as_of_date = parsed
        else:
            notes.append(f"unusable as_of_date {as_of!r}; used today")

    date_range = payload.get("date_range")
    if isinstance(date_range, dict):
        decision.date_range = {
            "from": date_range.get("from") if isinstance(date_range.get("from"), str) else None,
            "to": date_range.get("to") if isinstance(date_range.get("to"), str) else None,
        }

    for field_name in ("needs_documents", "needs_catalog"):
        value = payload.get(field_name)
        if isinstance(value, bool):
            setattr(decision, field_name, value)

    # A `service_inquiry` that does not consult the service catalogue is a
    # contradiction, and it is the one the model actually produces: asked "what
    # is the fee for a sanitary permit" it classified the intent correctly and
    # still returned needs_catalog=false, so the catalogue never ran.
    #
    # The two fields are not independent, so they are not left to be answered
    # independently. Intent is the enum-constrained field — the schema makes it
    # nearly impossible to get wrong — and the flag is derived from it.
    if decision.intent == "service_inquiry" and not decision.needs_catalog:
        decision.needs_catalog = True
        notes.append("needs_catalog forced true: the intent is service_inquiry")

    # The reverse also holds, and is cheap: the catalogue can answer a question
    # the model labelled a plain lookup ("how much is a barangay clearance"),
    # and consulting it costs one indexed query against a table of tens of rows.
    if not decision.needs_catalog and looks_like_a_service_question(query):
        decision.needs_catalog = True
        notes.append("needs_catalog forced true: the question asks how to obtain something")

    catalog_filters = payload.get("catalog_filters")
    if isinstance(catalog_filters, dict) and catalog_filters:
        decision.filters = {"catalog": catalog_filters}

    terms = payload.get("search_terms")
    if isinstance(terms, list):
        decision.search_terms = [t.strip() for t in terms if isinstance(t, str) and t.strip()]
    if not decision.search_terms:
        decision.search_terms = naive_terms(query)
        if terms is not None:
            notes.append("router returned no usable search_terms; derived them from the query")

    rewritten = payload.get("rewritten_query")
    if isinstance(rewritten, str) and rewritten.strip():
        decision.rewritten_query = rewritten.strip()

    decision.notes = notes
    return decision


ROUTER_SYSTEM_PROMPT = """You classify questions about the ordinances, \
resolutions and services of {lgu_name}.

Reply with JSON only, matching this schema exactly:
{{"intent": "factual_lookup|service_inquiry|status_check|summarization|comparison|out_of_scope",
  "doc_types": ["ordinance"],
  "as_of_date": "YYYY-MM-DD",
  "temporal_mode": "current|historical|any",
  "date_range": {{"from": null, "to": null}},
  "needs_documents": true,
  "needs_catalog": false,
  "catalog_filters": {{}},
  "search_terms": ["..."],
  "rewritten_query": "..."}}

Rules:
- as_of_date is {today} unless the question names a different date.
- temporal_mode "current" for questions about what applies now; "historical" \
when the question asks what a superseded or repealed document used to say; \
"any" when time does not matter.
- out_of_scope for questions unrelated to this local government unit.
- intent is "service_inquiry" whenever the reader wants to *obtain* something \
from the city — how to apply, what the requirements are, what it costs, how \
long it takes, which office to go to. Use "factual_lookup" only when they are \
asking what a rule says.
- needs_catalog MUST be true whenever intent is "service_inquiry". These two \
always agree. Examples that are all service_inquiry with needs_catalog true: \
"how do I apply for a business permit"; "what is the fee for a sanitary \
permit"; "where do I get a barangay clearance"; "what are the requirements for \
a health certificate".
- catalog_filters must only ever use words the question itself contains, and \
only for a named office — e.g. {{"office": "City Health Office"}}. Do not \
invent a category. Leave it empty when in doubt; an empty filter searches \
everything, a wrong one finds nothing.
- search_terms are the words worth matching literally, including any ordinance \
number.
- rewritten_query is a self-contained restatement suitable for search."""


def build_router_prompt(query: str, *, lgu_name: str, today: date) -> tuple[str, str]:
    return (
        ROUTER_SYSTEM_PROMPT.format(lgu_name=lgu_name, today=today.isoformat()),
        query.strip(),
    )


OUT_OF_SCOPE_RESPONSE = (
    "I can only answer questions about the ordinances, resolutions, services and "
    "public notices of {lgu_name}."
)


def out_of_scope_answer(lgu_name: str) -> str:
    return OUT_OF_SCOPE_RESPONSE.format(lgu_name=lgu_name)


#: A real JSON Schema for Ollama's `format`, so the router's output is
#: *constrained* rather than requested. Enumerated fields become impossible to
#: get wrong, which removes most of what `parse_router_output` has to repair.
ROUTER_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "intent": {"type": "string", "enum": sorted(VALID_INTENTS)},
        "doc_types": {
            "type": "array",
            "items": {"type": "string", "enum": sorted(VALID_DOC_TYPES)},
        },
        "as_of_date": {"type": "string"},
        "temporal_mode": {"type": "string", "enum": sorted(VALID_MODES)},
        "needs_documents": {"type": "boolean"},
        "needs_catalog": {"type": "boolean"},
        "catalog_filters": {"type": "object"},
        "search_terms": {"type": "array", "items": {"type": "string"}},
        "rewritten_query": {"type": "string"},
    },
    "required": ["intent", "temporal_mode", "search_terms", "rewritten_query"],
}
