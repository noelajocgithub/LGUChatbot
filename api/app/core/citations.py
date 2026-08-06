"""The citation guard (§7.8). Pure, applied after generation.

**Hallucinated citation IDs are common, and this is the primary defence.** The
generator returns structured claims, each naming its sources; every claim that
cannot be justified against the assembled context is dropped, with a reason
recorded for the trace and for ``query_runs.dropped_claims``.

If *all* claims drop, the caller must not emit an empty answer — it returns the
explicit no-answer response listing what was retrieved, so the operator can see
what happened.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from app.core.assembly import AssembledContext, SourceRef, normalize_text, render_source

#: §12 default. Long enough that a coincidental overlap is unlikely, short
#: enough that a legitimate paraphrase still shares one.
DEFAULT_NGRAM_LENGTH = 6


class DropReason(StrEnum):
    NO_SOURCES = "no_sources"
    UNKNOWN_SOURCE = "unknown_source"
    NO_TEXT_OVERLAP = "no_text_overlap"
    EMPTY_TEXT = "empty_text"


@dataclass
class Claim:
    text: str
    sources: list[str] = field(default_factory=list)


@dataclass
class DroppedClaim:
    text: str
    sources: list[str]
    reason: DropReason
    detail: str = ""


@dataclass
class GuardResult:
    kept: list[Claim] = field(default_factory=list)
    dropped: list[DroppedClaim] = field(default_factory=list)

    @property
    def all_dropped(self) -> bool:
        return bool(self.dropped) and not self.kept

    @property
    def drop_rate(self) -> float:
        total = len(self.kept) + len(self.dropped)
        return len(self.dropped) / total if total else 0.0

    def answer_text(self) -> str:
        return " ".join(claim.text.strip() for claim in self.kept).strip()


#: Phrases marking a claim as a *stated non-answer*. These carry no factual
#: content to verify, so requiring source overlap would drop exactly the honest
#: response the system prompt asks for.
NON_ANSWER_MARKERS = (
    "do not contain",
    "does not contain",
    "no information",
    "not addressed",
    "could not find",
    "cannot answer",
    "not found in",
    "do not address",
    "does not address",
    "no provision",
    "nothing in the provided",
)


def is_non_answer(text: str) -> bool:
    lowered = text.lower()
    return any(marker in lowered for marker in NON_ANSWER_MARKERS)


def shares_ngram(claim: str, source_text: str, *, n: int = DEFAULT_NGRAM_LENGTH) -> bool:
    """Does the claim share a normalised n-gram with the source?

    A cheap grounding check. It cannot prove a claim is *correct*, only that its
    wording is anchored in the cited text — which is enough to catch a claim
    invented wholesale and attached to an unrelated citation.
    """
    claim_tokens = normalize_text(claim).split()
    source_tokens = normalize_text(source_text).split()
    if len(claim_tokens) < n:
        # Too short to n-gram; fall back to requiring every content word.
        return bool(claim_tokens) and set(claim_tokens) <= set(source_tokens)
    source_ngrams = {" ".join(source_tokens[i : i + n]) for i in range(len(source_tokens) - n + 1)}
    return any(
        " ".join(claim_tokens[i : i + n]) in source_ngrams for i in range(len(claim_tokens) - n + 1)
    )


#: A catalog field value must be at least this many words before quoting it
#: counts as grounding. "Yes", "Business" and "3" appear in half the corpus;
#: "Business Permits and Licensing Office" and "3 working days" do not.
CATALOG_MIN_VALUE_WORDS = 2


def quotes_a_field(claim: str, data: dict[str, Any]) -> bool:
    """Does the claim reproduce one of a catalog row's field values?

    The n-gram check assumes a *prose* source: it asks whether the claim shares
    a run of words with a paragraph. A catalog row is not a paragraph — it is a
    handful of short values ("Business Permits and Licensing Office", "3 working
    days", "PHP 1,200.00"), and a well-formed sentence quoting two of them
    ("...through the Business Permits and Licensing Office within 3 working
    days") shares no 6-word run with their concatenation.

    So the guard dropped precisely the answer it should have kept. Observed on
    "how do I apply for a business permit": the model produced a correct,
    fully-grounded sentence, the guard found no 6-gram, and the user was told
    the city has no such service.

    Checking field values instead is not a weakening. It is a *stronger* test
    for structured data: the claim has to reproduce a value the row actually
    holds, not merely overlap the text somewhere.
    """
    haystack = normalize_text(claim)
    if not haystack:
        return False
    for value in data.values():
        if not isinstance(value, str):
            continue
        # Multi-valued fields are stored as one string; each entry stands alone.
        for part in re.split(r"[;\n|]", value):
            needle = normalize_text(part)
            if len(needle.split()) < CATALOG_MIN_VALUE_WORDS:
                continue
            if needle in haystack:
                return True
    return False


def grounding_text(source: SourceRef) -> str:
    """Everything the generator was shown for this source — header included.

    The guard used to check ``source.text``, the chunk body alone. But the model
    is shown a *block*: the label, the ordinance number, the **title**, the
    status and effective date, and the heading path, and only then the body.
    Grounding against a smaller string than the model was given makes the guard
    disagree with the generator about where a source ends, and every claim
    resting on the header is unfalsifiable by construction — not because it is
    unsupported, but because the guard cannot see its support.

    That is not hypothetical. "What does ordinance 6815-2023 cover" is answered
    by the title, and the title is the one part of the source the guard never
    read: the model replied "Ordinance No. 6815-2023 covers the Meat Inspection
    Code of Butuan City" — correct, drawn from ``AN ORDINANCE ADOPTING THE MEAT
    INSPECTION CODE OF BUTUAN CITY`` — and the guard dropped it for sharing no
    6-gram with a body that opens on the Local Government Code. The user was
    told nothing was found about a document sitting in front of them.

    This widens *what* is checked, not how loosely. The n-gram threshold is
    untouched, and the added text is text the model actually received, so no
    claim becomes groundable that the model could not already have grounded.
    """
    return render_source(source)


#: Digits with the separators a fee, duration or reference actually uses.
_NUMBER_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _numbers(text: str) -> set[float]:
    """Numeric values stated in the text, canonicalised so "5,000.00" == "5000"."""
    found: set[float] = set()
    for raw in _NUMBER_RE.findall(text):
        try:
            found.add(float(raw.replace(",", "")))
        except ValueError:
            continue
    return found


def states_only_known_numbers(claim: str, data: dict[str, Any]) -> bool:
    """Does every figure in the claim actually appear in the row?

    Quoting a field value is necessary but nowhere near sufficient, because the
    value a claim quotes is usually the row's *name* — and the name is the
    claim's subject, not its content. "The fee for a sanitary permit is PHP
    5,000.00" contains "Sanitary Permit", so it passed :func:`quotes_a_field`
    while inventing the only fact it asserted. Observed live: that figure
    appears nowhere in the row, which records ``requires_fee: yes`` and no
    amount at all.

    A catalog row is a *complete* enumeration of what is known about a service —
    unlike a prose chunk, there is no surrounding document a figure might have
    come from. So a number the row does not contain was invented, and an
    invented fee is the single most damaging thing this system can emit: a
    resident turns up at City Hall with the wrong amount.

    Deliberately not applied to prose sources. An ordinance writes "five hundred
    pesos (P500.00)", and a model that answers "P500" is quoting, not
    fabricating; requiring digit-for-digit agreement there would drop honest
    answers to buy protection the n-gram rule already provides.
    """
    known = _numbers(" ".join(str(value) for value in data.values()))
    return _numbers(claim) <= known


def _is_grounded(text: str, source: Any, ngram_length: int) -> bool:
    """Ground a claim against one source, by the rule that source's shape needs."""
    if source.source_kind == "catalog" and source.data:
        if not states_only_known_numbers(text, source.data):
            return False
        # A catalog row also keeps the n-gram path: `search_text` is a real
        # concatenation, and a claim that does share a run with it is grounded
        # by the ordinary rule too.
        return quotes_a_field(text, source.data) or shares_ngram(
            text, grounding_text(source), n=ngram_length
        )
    return shares_ngram(text, grounding_text(source), n=ngram_length)


def guard(
    claims: list[Claim],
    context: AssembledContext,
    *,
    ngram_length: int = DEFAULT_NGRAM_LENGTH,
) -> GuardResult:
    """Drop every claim that the assembled context does not support."""
    result = GuardResult()
    known = context.labels
    by_label = {source.label: source for source in context.sources}

    for claim in claims:
        text = claim.text.strip()
        if not text:
            result.dropped.append(DroppedClaim(claim.text, claim.sources, DropReason.EMPTY_TEXT))
            continue

        if not claim.sources:
            if is_non_answer(text):
                # A stated non-answer legitimately cites nothing.
                result.kept.append(claim)
            else:
                result.dropped.append(DroppedClaim(text, claim.sources, DropReason.NO_SOURCES))
            continue

        unknown = [label for label in claim.sources if label not in known]
        if unknown:
            result.dropped.append(
                DroppedClaim(
                    text,
                    claim.sources,
                    DropReason.UNKNOWN_SOURCE,
                    f"cited {unknown} but the context has {sorted(known)}",
                )
            )
            continue

        if is_non_answer(text):
            result.kept.append(claim)
            continue

        grounded = any(_is_grounded(text, by_label[label], ngram_length) for label in claim.sources)
        if not grounded:
            result.dropped.append(
                DroppedClaim(
                    text,
                    claim.sources,
                    DropReason.NO_TEXT_OVERLAP,
                    f"shares no {ngram_length}-gram with any cited source",
                )
            )
            continue

        result.kept.append(claim)

    return result


NO_ANSWER_TEMPLATE = (
    "I could not find an answer to that in the {lgu_name} documents that are indexed. {retrieved}"
)


def no_answer_response(context: AssembledContext, *, lgu_name: str) -> str:
    """The explicit no-answer, listing what *was* retrieved (§7.8).

    Never an empty string: an empty answer is indistinguishable from a crash,
    and hides which documents the retriever actually surfaced.

    When the catalogue matched a service, that is named too. Telling a reader
    "I could not find an answer" while a card for the very service they asked
    about is rendered beside the sentence reads as a broken system, and it
    understates what is actually known: the service exists and the card lists
    its office and requirements, even if the specific figure asked for is not
    recorded anywhere.
    """
    documents = [s for s in context.sources if s.source_kind != "catalog"]
    services = [s for s in context.sources if s.source_kind == "catalog"]

    parts: list[str] = []
    if services:
        named = "; ".join(
            str(s.data.get("service_name") or s.data.get("name") or s.label) for s in services[:3]
        )
        parts.append(
            f"The service catalogue does list {named} — see the card"
            f"{'s' if len(services) > 1 else ''} below for the office and requirements."
        )
    if documents:
        listed = "; ".join(
            f"{source.reference_no or source.title or source.label}"
            + (f" ({source.status})" if source.status else "")
            for source in documents[:5]
        )
        parts.append(f"The closest documents retrieved were: {listed}.")
    if not parts:
        parts.append("Nothing in the index matched the question.")

    return NO_ANSWER_TEMPLATE.format(lgu_name=lgu_name, retrieved=" ".join(parts))


def parse_claims(payload: object) -> list[Claim]:
    """Read claims out of the generator's JSON, tolerating shape drift.

    Local models are inconsistent about whether ``sources`` holds ``"S1"``,
    ``"[S1]"`` or ``1``. Normalising here keeps that mess out of the guard,
    which is the part that has to be trustworthy.
    """
    if not isinstance(payload, dict):
        return []
    raw_claims = payload.get("claims")
    if not isinstance(raw_claims, list):
        return []

    claims: list[Claim] = []
    for entry in raw_claims:
        if not isinstance(entry, dict):
            continue
        text = entry.get("text")
        if not isinstance(text, str):
            continue
        sources: list[str] = []
        for source in entry.get("sources") or []:
            label = str(source).strip().strip("[]").upper()
            if re.fullmatch(r"\d+", label):
                label = f"S{label}"
            if re.fullmatch(r"[SC]\d+", label):
                sources.append(label)
        claims.append(Claim(text=text, sources=sources))
    return claims
