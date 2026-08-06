"""Context assembly (§7.7). Pure — takes already-fetched sections.

Five steps, all unit-tested with hand-built candidate lists and no database:

1. take the top reranked chunks,
2. **parent expansion** — replace a chunk with its section when the section is
   small enough, otherwise keep the chunk plus one neighbour each side,
3. **dedupe** — collapse same-section expansions, then near-duplicates,
4. **budget** — cap total tokens, dropping lowest-ranked first,
5. **stamp** each source `[S1]`, `[S2]`… with the metadata the generator and the
   UI both need.

Step 3 matters more than it looks: LGU ordinances repeat boilerplate constantly,
and without near-duplicate detection the context fills with identical WHEREAS
clauses that crowd out the answer.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.core.boilerplate import clean_for_context
from app.core.chunking import TokenCounter, estimate_tokens
from app.ports.retriever import Candidate

#: §12 defaults.
DEFAULT_CONTEXT_BUDGET_TOKENS = 6000
#: Lowered from 1200. A section at the old limit consumed most of the budget on
#: its own, and for a document's first section that section *is* the front
#: matter — 1400 tokens of attendance roll around one operative clause. A small
#: chat model reading that reliably fails to find the answer.
DEFAULT_PARENT_EXPANSION_MAX_TOKENS = 600
DEFAULT_JACCARD_THRESHOLD = 0.85
NGRAM_SIZE = 5

#: Only pad a chunk with its neighbours when it is *small enough to lack
#: context on its own*. §7.7's "chunk plus one neighbour each side" is meant for
#: a fragment, not for a chunk already at the 450-token target — padding those
#: tripled every source (442 tokens in, 973 out) and made 61% of a 6000-token
#: context neighbour text, pushing genuinely reranked candidates out on budget.
DEFAULT_NEIGHBOUR_PAD_BELOW_TOKENS = 250

#: How much neighbour text may be added in total. Neighbours are truncated to
#: fit rather than dropped, so a small chunk still gains surrounding context
#: without inheriting two full-size chunks.
DEFAULT_NEIGHBOUR_MAX_TOKENS = 200


@dataclass
class SourceRef:
    """One stamped source in the assembled context."""

    label: str  #: "S1", "C1"
    text: str
    document_id: int | None = None
    section_id: int | None = None
    chunk_id: int | None = None
    title: str | None = None
    reference_no: str | None = None
    status: str | None = None
    effective_date: str | None = None
    #: True when ``effective_date`` was derived against a proxy anchor because
    #: the real one is unknown (DECISIONS 2026-08-04-06). 11 of 19 corpus
    #: documents are in this state, so the caveat must survive all the way to
    #: the provenance rail — a date presented as exact when it is the *earliest
    #: possible* date is precisely the confident wrongness this system exists
    #: to avoid.
    effective_date_is_approximate: bool = False
    heading_path: str | None = None
    page: int | None = None
    token_count: int = 0
    expanded_to_parent: bool = False
    source_kind: str = "chunk"
    #: The structured row behind a catalog source. §9.4: "structured data
    #: deserves structured presentation" — the UI renders a card from this
    #: rather than an excerpt, so the fields must survive assembly.
    data: dict[str, Any] = field(default_factory=dict)
    dataset: str | None = None
    #: A catalog row's own validity window, the structured analogue of a
    #: document's effective/expiry dates. Shown on the card so a reader can see
    #: a service is time-limited.
    valid_from: str | None = None
    valid_until: str | None = None

    @property
    def is_lapsed(self) -> bool:
        """Superseded or expired sources must reach the generator *and* the UI."""
        return self.status in {"superseded", "expired", "repealed"}


@dataclass
class AssembledContext:
    sources: list[SourceRef] = field(default_factory=list)
    dropped_for_budget: list[str] = field(default_factory=list)
    deduped: list[str] = field(default_factory=list)
    total_tokens: int = 0
    notes: list[str] = field(default_factory=list)

    @property
    def labels(self) -> set[str]:
        return {source.label for source in self.sources}

    @property
    def has_lapsed_sources(self) -> bool:
        return any(source.is_lapsed for source in self.sources)


# --------------------------------------------------------------------------- #
# Near-duplicate detection
# --------------------------------------------------------------------------- #


def normalize_text(text: str) -> str:
    """Lowercase, strip punctuation, collapse whitespace."""
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", text.lower())).strip()


def ngrams(text: str, n: int = NGRAM_SIZE) -> set[str]:
    tokens = normalize_text(text).split()
    if len(tokens) < n:
        return {" ".join(tokens)} if tokens else set()
    return {" ".join(tokens[i : i + n]) for i in range(len(tokens) - n + 1)}


def jaccard(a: str, b: str, *, n: int = NGRAM_SIZE) -> float:
    """Set overlap of n-grams. 1.0 means identical after normalisation."""
    left, right = ngrams(a, n), ngrams(b, n)
    if not left and not right:
        return 1.0
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


# --------------------------------------------------------------------------- #
# Assembly
# --------------------------------------------------------------------------- #


def _clip(text: str, max_tokens: int, count_tokens: TokenCounter, *, tail: bool = False) -> str:
    """Trim ``text`` to roughly ``max_tokens``, keeping the end when ``tail``.

    The neighbour *before* a chunk is most useful at its end (it leads into the
    match); the neighbour *after* is most useful at its start.
    """
    if not text or count_tokens(text) <= max_tokens:
        return text
    words = text.split()
    keep = max(1, int(len(words) * max_tokens / max(1, count_tokens(text))))
    return " ".join(words[-keep:] if tail else words[:keep])


@dataclass(frozen=True)
class SectionView:
    """The parent section of a chunk, already fetched by the caller."""

    section_id: int
    text: str
    token_count: int
    heading_path: str | None = None


def assemble(
    candidates: list[Candidate],
    *,
    sections: dict[int, SectionView] | None = None,
    neighbours: dict[int, list[str]] | None = None,
    budget_tokens: int = DEFAULT_CONTEXT_BUDGET_TOKENS,
    parent_max_tokens: int = DEFAULT_PARENT_EXPANSION_MAX_TOKENS,
    jaccard_threshold: float = DEFAULT_JACCARD_THRESHOLD,
    neighbour_pad_below_tokens: int = DEFAULT_NEIGHBOUR_PAD_BELOW_TOKENS,
    neighbour_max_tokens: int = DEFAULT_NEIGHBOUR_MAX_TOKENS,
    count_tokens: TokenCounter = estimate_tokens,
) -> AssembledContext:
    """Build the context block handed to the generator.

    ``sections`` maps ``section_id`` to its parent text; ``neighbours`` maps a
    chunk id to adjacent chunk texts. Both are supplied by the caller, keeping
    this function free of I/O.
    """
    sections = sections or {}
    neighbours = neighbours or {}
    context = AssembledContext()

    expanded: list[tuple[Candidate, str, bool]] = []
    seen_sections: set[int] = set()

    for candidate in candidates:
        if candidate.source_kind == "catalog":
            # A structured row has no parent section and no neighbours; it is
            # already exactly what it is.
            expanded.append((candidate, candidate.text, False))
            continue
        section = sections.get(candidate.section_id) if candidate.section_id else None

        # -- 2. parent expansion ------------------------------------------- #
        if section is not None and section.token_count <= parent_max_tokens:
            if section.section_id in seen_sections:
                # -- 3a. collapse results expanding to the same section ----- #
                context.deduped.append(
                    f"chunk {candidate.chunk_id} collapsed into section {section.section_id}"
                )
                continue
            seen_sections.add(section.section_id)
            expanded.append((candidate, section.text, True))
        else:
            body = candidate.text
            # Pad only a chunk small enough to lack context on its own, and cap
            # how much is added. A full-size chunk padded with two more is three
            # times the tokens for no more answer.
            if count_tokens(body) < neighbour_pad_below_tokens:
                around = neighbours.get(candidate.chunk_id or -1, [])
                if around:
                    budget_each = max(1, neighbour_max_tokens // 2)
                    before = _clip(around[0], budget_each, count_tokens, tail=True)
                    after = _clip(around[1], budget_each, count_tokens) if len(around) > 1 else ""
                    body = "\n".join(part for part in (before, candidate.text, after) if part)
            body, removed = clean_for_context(body)
            if removed:
                context.notes.append(f"chunk {candidate.chunk_id}: removed {', '.join(removed)}")
            expanded.append((candidate, body, False))

    # -- 3b. near-duplicate detection --------------------------------------- #
    kept: list[tuple[Candidate, str, bool]] = []
    for candidate, text, was_expanded in expanded:
        duplicate_of = next(
            (
                other
                for other, other_text, _ in kept
                if jaccard(text, other_text) > jaccard_threshold
            ),
            None,
        )
        if duplicate_of is not None:
            context.deduped.append(
                f"chunk {candidate.chunk_id} is a near-duplicate of chunk {duplicate_of.chunk_id}"
            )
            continue
        kept.append((candidate, text, was_expanded))

    # -- 4 & 5. budget, then stamp ------------------------------------------ #
    running = 0
    # Labels are assigned only to sources that actually survive. Numbering by
    # position in `kept` leaves a hole wherever a candidate was dropped for
    # budget — the generator is then handed "S1 S2 S3 S4 S5 S7" and told those
    # are its sources, which is a direct invitation to cite the S6 that does
    # not exist. Hallucinated citation IDs are the thing the guard exists to
    # catch; handing the model a gap manufactures them.
    # Separate counters per prefix: catalog rows are cited as [C1], [C2] (§9.4),
    # so a shared counter would produce "S1 S2 S3 C4" — a citation scheme where
    # the numbers imply an ordering that does not exist between the two kinds.
    next_label = {"S": 1, "C": 1}
    for candidate, text, was_expanded in kept:
        tokens = count_tokens(text)
        prefix = "C" if candidate.source_kind == "catalog" else "S"

        if running + tokens > budget_tokens:
            context.dropped_for_budget.append(f"{prefix}?({candidate.chunk_id})")
            continue

        label = f"{prefix}{next_label[prefix]}"
        next_label[prefix] += 1
        running += tokens
        meta: dict[str, Any] = candidate.metadata
        context.sources.append(
            SourceRef(
                label=label,
                text=text,
                document_id=candidate.document_id,
                section_id=candidate.section_id,
                chunk_id=candidate.chunk_id,
                title=meta.get("title"),
                reference_no=meta.get("reference_no"),
                status=meta.get("status"),
                effective_date=meta.get("effective_date"),
                effective_date_is_approximate=bool(
                    meta.get("effective_date_is_approximate", False)
                ),
                heading_path=meta.get("heading_path"),
                page=meta.get("page"),
                token_count=tokens,
                expanded_to_parent=was_expanded,
                source_kind=candidate.source_kind,
                data=meta.get("data") or {},
                dataset=meta.get("dataset"),
                valid_from=meta.get("valid_from"),
                valid_until=meta.get("valid_until"),
            )
        )

    context.total_tokens = running
    if context.dropped_for_budget:
        context.notes.append(
            f"{len(context.dropped_for_budget)} dropped for budget "
            f"({running}/{budget_tokens} tokens used)"
        )
    if context.deduped:
        context.notes.append(f"{len(context.deduped)} deduped")
    if context.has_lapsed_sources:
        context.notes.append("context contains superseded or expired sources")
    return context


def render_source(source: SourceRef) -> str:
    """Render one stamped source exactly as the generator receives it.

    Split out from :func:`render_sources` because the citation guard needs the
    *same* string. The guard grounds a claim against "the source", and for that
    phrase to mean anything the two must agree on where a source ends — see
    ``citations.grounding_text``.
    """
    if source.source_kind == "catalog":
        # Rendered as labelled fields rather than a sentence: the model is far
        # more reliable quoting "Fee: PHP 1,200.00" than extracting it from a
        # run-on line.
        lines = [f"[{source.label}] Service record"]
        if source.dataset:
            lines.append(f"(from {source.dataset})")
        for key, value in source.data.items():
            if value not in (None, ""):
                lines.append(f"{key.replace('_', ' ').title()}: {value}")
        if source.valid_until:
            lines.append(f"Valid until: {source.valid_until}")
        return "\n".join(lines)

    header = f"[{source.label}]"
    if source.reference_no:
        header += f" Ordinance No. {source.reference_no}"
    if source.title:
        header += f" — {source.title}"
    if source.status:
        header += f" (status: {source.status}"
        if source.effective_date:
            qualifier = (
                " or later, exact date not stated" if source.effective_date_is_approximate else ""
            )
            header += f", effective {source.effective_date}{qualifier})"
        else:
            header += ")"
    if source.heading_path:
        header += f"\n{source.heading_path}"
    return f"{header}\n{source.text}"


def render_sources(context: AssembledContext) -> str:
    """Render the stamped sources as the text block the generator receives.

    Status and dates are stamped inline so the model can see that a source is
    superseded without being told separately — it is asked to say so, and it can
    only comply if the information is in front of it.
    """
    return "\n\n".join(render_source(source) for source in context.sources)
