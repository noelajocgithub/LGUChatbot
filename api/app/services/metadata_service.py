"""Metadata extraction — the temporal layer (§7.3).

Orchestration only: it composes the pure functions in ``core.temporal`` with a
``ChatPort``. Every decision that can be made without a model is made without
one, which is why malformed-LLM-output handling is fully testable with
``ScriptedChat``.

**Status is derived in code, never from the LLM.**
"""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import date

from app.core.corpus_checks import ordinance_no_from_body, ordinance_no_from_filename
from app.core.llm_output import extract_json
from app.core.models import ExtractedMetadata
from app.core.temporal import (
    EffectivityPolicy,
    apply_effectivity_derivation,
    extract_supersedes,
    is_plausible,
    parse_date,
)
from app.ports.services import ChatPort

logger = logging.getLogger("lgu_kb.metadata")

#: Head and tail sent to the model. The masthead carries the title, reference
#: number and session date; the tail carries approval, effectivity and repealing
#: clauses. The middle is body text and would only dilute the prompt.
HEAD_CHARS = 3000
TAIL_CHARS = 1000

#: Confidence below this routes to needs_review (§7.3).
MIN_CONFIDENCE = 0.6

#: The human-readable shape, shown in the prompt.
EXTRACTION_SHAPE = {
    "doc_type": "ordinance|resolution|service|report|announcement|other",
    "title": "string",
    "reference_no": "string or null",
    "issuing_body": "string or null",
    "enacted_date": "YYYY-MM-DD or null",
    "approved_date": "YYYY-MM-DD or null",
    "effective_date": "YYYY-MM-DD or null",
    "expiry_date": "YYYY-MM-DD or null",
    "event_date": "YYYY-MM-DD or null",
    "language": "en|fil|ceb|mixed",
    "confidence": 0.0,
}

_DATE_OR_NULL = {"type": ["string", "null"]}

#: The real JSON Schema, passed to Ollama's `format` so the enumerated fields
#: cannot come back wrong (DECISIONS 2026-08-05-09).
EXTRACTION_SCHEMA = {
    "type": "object",
    "properties": {
        "doc_type": {
            "type": "string",
            "enum": ["ordinance", "resolution", "service", "report", "announcement", "other"],
        },
        "title": {"type": "string"},
        "reference_no": {"type": ["string", "null"]},
        "issuing_body": {"type": ["string", "null"]},
        "enacted_date": _DATE_OR_NULL,
        "approved_date": _DATE_OR_NULL,
        "effective_date": _DATE_OR_NULL,
        "expiry_date": _DATE_OR_NULL,
        "event_date": _DATE_OR_NULL,
        "language": {"type": "string", "enum": ["en", "fil", "ceb", "mixed"]},
        "confidence": {"type": "number"},
    },
    "required": ["doc_type", "title", "confidence"],
}

SYSTEM_PROMPT = """You extract metadata from local government documents of \
{lgu_name}. Reply with JSON only, matching this schema exactly:

{schema}

Rules:
- Dates must be ISO format (YYYY-MM-DD). Philippine documents write dates as \
"14 March 2023", "March 14, 2023" or "03/14/2023"; convert them.
- approved_date is the date the Sanggunian approved or signed the document.
- Use null when a field is genuinely absent. Never guess a date.
- confidence is your own 0.0-1.0 estimate of the extraction.
- Do NOT infer whether the document is still in force; that is computed \
separately."""

REPAIR_INSTRUCTION = (
    "Your previous reply was not valid JSON matching the schema. "
    "Reply again with JSON only, no prose and no explanation."
)


def build_prompt(raw_text: str, *, lgu_name: str) -> tuple[str, str]:
    import json

    head = raw_text[:HEAD_CHARS]
    tail = raw_text[-TAIL_CHARS:] if len(raw_text) > HEAD_CHARS else ""
    user = f"--- document start ---\n{head}"
    if tail:
        user += f"\n--- document end ---\n{tail}"
    return (
        SYSTEM_PROMPT.format(lgu_name=lgu_name, schema=json.dumps(EXTRACTION_SHAPE, indent=2)),
        user,
    )


def _coerce_date(value: object, *, today: date, field: str, notes: list[str]) -> date | None:
    """Parse and sanity-check one date field.

    Dates before 1900 or more than five years ahead are extraction noise, not
    facts: they are nulled and confidence drops (§7.3).
    """
    if value is None or value == "":
        return None
    parsed = parse_date(str(value), today=today)
    if parsed is None:
        notes.append(f"{field}: could not parse {value!r}; nulled")
        return None
    if not is_plausible(parsed, today):
        notes.append(f"{field}: {parsed.isoformat()} is implausible; nulled")
        return None
    return parsed


def parse_extraction(payload: object, *, today: date, notes: list[str]) -> ExtractedMetadata | None:
    """Validate the model's JSON. ``None`` means unusable."""
    if not isinstance(payload, dict):
        return None

    doc_type = payload.get("doc_type")
    valid_types = {"ordinance", "resolution", "service", "report", "announcement", "other"}
    if not isinstance(doc_type, str) or doc_type not in valid_types:
        if doc_type is not None:
            notes.append(f"unknown doc_type {doc_type!r}; used 'other'")
        doc_type = "other"

    confidence = payload.get("confidence")
    if not isinstance(confidence, (int, float)) or not 0.0 <= float(confidence) <= 1.0:
        notes.append("confidence missing or out of range; used 0.5")
        confidence = 0.5

    language = payload.get("language")
    if language not in {"en", "fil", "ceb", "mixed"}:
        language = "en"

    before = len(notes)
    metadata = ExtractedMetadata(
        doc_type=doc_type,  # type: ignore[arg-type]
        title=str(payload.get("title") or "").strip(),
        reference_no=(str(payload["reference_no"]).strip() or None)
        if payload.get("reference_no")
        else None,
        issuing_body=(str(payload["issuing_body"]).strip() or None)
        if payload.get("issuing_body")
        else None,
        enacted_date=_coerce_date(
            payload.get("enacted_date"), today=today, field="enacted_date", notes=notes
        ),
        approved_date=_coerce_date(
            payload.get("approved_date"), today=today, field="approved_date", notes=notes
        ),
        effective_date=_coerce_date(
            payload.get("effective_date"), today=today, field="effective_date", notes=notes
        ),
        expiry_date=_coerce_date(
            payload.get("expiry_date"), today=today, field="expiry_date", notes=notes
        ),
        event_date=_coerce_date(
            payload.get("event_date"), today=today, field="event_date", notes=notes
        ),
        language=language,  # type: ignore[arg-type]
        confidence=float(confidence),
        metadata_source="llm",
    )
    if len(notes) > before:
        # Rejected dates are a signal the extraction is shaky overall.
        metadata = replace(metadata, confidence=max(0.0, metadata.confidence - 0.2))
    return metadata


def filename_fallback(filename: str, *, notes: list[str]) -> ExtractedMetadata:
    """The documented terminal fallback: everything null, status unknown."""
    notes.append("metadata extraction failed; fell back to the filename")
    return ExtractedMetadata(
        doc_type="other",
        title=filename,
        reference_no=ordinance_no_from_filename(filename),
        confidence=0.0,
        metadata_source="filename",
    )


class MetadataService:
    def __init__(
        self,
        chat: ChatPort,
        *,
        lgu_name: str,
        policy: EffectivityPolicy = "immediate",
    ) -> None:
        self.chat = chat
        self.lgu_name = lgu_name
        self.policy = policy

    def extract(
        self,
        raw_text: str,
        *,
        filename: str,
        today: date,
        pipeline_meta: dict | None = None,
    ) -> ExtractedMetadata:
        """Extract, repair once, then fall back. Never raises."""
        notes: list[str] = []
        system, user = build_prompt(raw_text, lgu_name=self.lgu_name)

        metadata: ExtractedMetadata | None = None
        try:
            reply = self.chat.complete(system, user, json_schema=EXTRACTION_SCHEMA)
            metadata = parse_extraction(extract_json(reply), today=today, notes=notes)
            if metadata is None:
                notes.append("first extraction was unparseable; retrying with a repair")
                reply = self.chat.complete(
                    system, f"{REPAIR_INSTRUCTION}\n\n{user}", json_schema=EXTRACTION_SCHEMA
                )
                metadata = parse_extraction(extract_json(reply), today=today, notes=notes)
        except Exception as exc:
            logger.warning("metadata extraction failed for %s: %s", filename, exc)
            notes.append(f"extraction error: {type(exc).__name__}: {exc}")

        if metadata is None:
            metadata = filename_fallback(filename, notes=notes)

        # -- pipeline metadata wins where it exists (§6.1a) ------------------ #
        pipeline_meta = pipeline_meta or {}
        if pipeline_meta.get("reference_no"):
            metadata = replace(
                metadata,
                reference_no=str(pipeline_meta["reference_no"]),
                metadata_source="pipeline",
            )
            notes.append("reference_no taken from the pipeline, not the LLM")
        if pipeline_meta.get("title"):
            metadata = replace(metadata, title=str(pipeline_meta["title"]))

        # -- the reference number is recovered, not left to the model -------- #
        #
        # `ordinance_no_from_filename` used to be reachable only through
        # `filename_fallback`, which runs when extraction is *unparseable*. A
        # model that parses cleanly and simply answers `reference_no: null`
        # never reached it — and that is the common case, not the rare one:
        # 22 of 30 documents in the live corpus had no reference number while
        # 18 of them carried it in the filename (`Ord._6815-2023-_...`).
        #
        # The cost was not cosmetic. `reference_no` is what the exact-reference
        # retriever matches on, and it carries the highest fusion weight (1.5),
        # so the whole retriever was dead for most of the corpus: "what does
        # ordinance 6815-2023 cover" found nothing while the document sat in
        # the index. It is also the only way an answer can name the ordinance.
        #
        # Both fallbacks read the document or its filename rather than asking a
        # model, so they are cheap and deterministic.
        # A *malformed* answer is as damaging as a missing one, and the earlier
        # version of this block only caught the missing case. The model returns
        # the whole phrase as often as the number — "City Ordinance No.
        # 6796-2022", "CITY ORDINANCE NO. 6815-2023" — which was 2 of 6
        # documents in the live corpus.
        #
        # That value is rendered as `Ordinance No. {reference_no}` in the source
        # block the model reads and in the admin library, producing
        # "Ordinance No. City Ordinance No. 6796-2022". The doubled prefix goes
        # into every prompt and onto the operator's screen.
        #
        # So the number is *extracted* from whatever the model said rather than
        # trusted whole. `RE_ORDINANCE_NO` is the same pattern the rest of the
        # app matches on, so a stored value can never be one the retriever
        # would not recognise.
        if metadata.reference_no:
            tidied = ordinance_no_from_filename(metadata.reference_no)
            if tidied and tidied != metadata.reference_no:
                metadata = replace(metadata, reference_no=tidied)
                notes.append(f"reference_no normalised to {tidied} from the model's phrasing")
            elif not tidied:
                # No ordinance number in there at all; treat it as absent so the
                # recovery below runs rather than storing prose.
                notes.append(f"discarded unusable reference_no {metadata.reference_no!r}")
                metadata = replace(metadata, reference_no=None)

        if not metadata.reference_no:
            recovered = ordinance_no_from_body(raw_text) or ordinance_no_from_filename(filename)
            if recovered:
                metadata = replace(metadata, reference_no=recovered)
                notes.append(f"reference_no {recovered} recovered from the document, not the model")

        # -- derivations that never involve the model ------------------------ #
        metadata = replace(
            metadata,
            supersedes_references=extract_supersedes(
                raw_text, self_reference=metadata.reference_no
            ),
            notes=[*notes, *metadata.notes],
        )
        return apply_effectivity_derivation(
            metadata, raw_text=raw_text, today=today, policy=self.policy
        )


def needs_review(metadata: ExtractedMetadata, *, unresolved_supersedes: bool = False) -> bool:
    """§7.3: low confidence, a null effective_date on an ordinance, or an
    unresolved supersedes reference routes to the admin queue.

    Under the ``immediate`` effectivity policy a null effective_date is no
    longer a review trigger on its own — the document is in force regardless —
    so only a genuinely failed extraction and unresolved references remain.
    """
    if metadata.metadata_source == "filename":
        return True
    if metadata.confidence < MIN_CONFIDENCE:
        return True
    return unresolved_supersedes
