"""Temporal reasoning. Pure — every function takes the dates it needs as arguments.

Nothing here calls ``date.today()``. That is not a style preference: temporal
validity is the feature most likely to be wrong in production, and a module that
reads the wall clock can only be tested by waiting for the calendar
(BUILD_SPEC §4.4).

Three responsibilities:

* parsing the date forms that actually appear in Philippine LGU documents,
* deriving an absolute effective date from a *relative* effectivity clause,
* deriving document status as of a given date.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import replace
from datetime import date, timedelta
from typing import Literal

from .models import DocStatus, ExtractedMetadata, RelativeEffectivity

# --------------------------------------------------------------------------- #
# Boundary semantics
# --------------------------------------------------------------------------- #

#: Whether a document is still valid *on* its ``expiry_date`` / *on* its
#: ``effective_date``. ``True`` = inclusive validity, the closed interval
#: ``[effective_date, expiry_date]``.
#:
#: Philippine legal convention is inclusive: an ordinance that "shall take
#: effect on January 24" is in force on January 24, and one expiring
#: December 31 is in force through December 31. See DECISIONS.md
#: (2026-08-04-05) — this is provisional pending operator confirmation at
#: GATE 0, and both sides of each boundary are covered by tests, so flipping
#: this constant flips the behaviour with no other edit.
INCLUSIVE_VALIDITY = True

EffectivityPolicy = Literal["immediate", "derive"]

#: Operator policy (DECISIONS.md 2026-08-04-13). ``"immediate"`` treats every
#: uploaded ordinance as already in force: uploading a document asserts it is on
#: the books, so a future or underivable effective date never suppresses it from
#: retrieval, and no document lands in ``needs_review`` for effectivity alone.
#:
#: ``"derive"`` restores date-driven effectivity, where ``effective_date`` is
#: computed from the document's own clause and a not-yet-effective document is
#: excluded from ``current`` mode.
#:
#: Expiry, supersession and repeal are **unaffected by this setting** — those
#: still decide status in both modes, and they carry the temporal correctness
#: the system exists for.
DEFAULT_EFFECTIVITY_POLICY: EffectivityPolicy = "immediate"

#: Dates outside this window are rejected as extraction noise and nulled.
MIN_PLAUSIBLE_YEAR = 1900
MAX_YEARS_AHEAD = 5

# --------------------------------------------------------------------------- #
# Date parsing
# --------------------------------------------------------------------------- #

_MONTHS: dict[str, int] = {
    # English
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "sept": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
    # Filipino
    "enero": 1,
    "pebrero": 2,
    "marso": 3,
    "abril": 4,
    "mayo": 5,
    "hunyo": 6,
    "hulyo": 7,
    "agosto": 8,
    "setyembre": 9,
    "septiyembre": 9,
    "oktubre": 10,
    "nobyembre": 11,
    "disyembre": 12,
}

_MONTH_ALT = "|".join(sorted(_MONTHS, key=len, reverse=True))

# "March 14, 2023" / "Marso 14, 2023"
_RE_MDY = re.compile(rf"\b({_MONTH_ALT})\s+(\d{{1,2}})\s*,?\s+(\d{{4}})\b", re.I)
# "14 March 2023" and the Filipino ordinal form "ika-14 ng Marso 2023"
_RE_DMY = re.compile(
    rf"\b(?:ika-)?(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:ng\s+|of\s+)?({_MONTH_ALT})\s+(\d{{4}})\b",
    re.I,
)
# "2023-03-14"
_RE_ISO = re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")
# "03/14/2023" — month first, per the spec's dayfirst=False instruction
_RE_SLASH = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")


def _normalize(text: str) -> str:
    """Fold accents and collapse whitespace so one regex set covers all inputs."""
    folded = unicodedata.normalize("NFKD", text)
    folded = "".join(c for c in folded if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", folded)


def _build(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:  # e.g. 31 February — a real VLM misread, not a crash
        return None


def is_plausible(value: date, today: date) -> bool:
    """Reject dates that are almost certainly extraction noise.

    ``today`` is passed in rather than read from the clock so that "more than
    five years ahead" is a testable statement instead of a moving target.
    """
    if value.year < MIN_PLAUSIBLE_YEAR:
        return False
    try:
        ceiling = today.replace(year=today.year + MAX_YEARS_AHEAD)
    except ValueError:  # 29 February
        ceiling = today.replace(year=today.year + MAX_YEARS_AHEAD, day=28)
    return value <= ceiling


def parse_date(text: str | None, *, today: date) -> date | None:
    """Parse the first plausible date in ``text``. Returns ``None`` on failure.

    Handles the forms observed in the corpus and in the §5.5 test table:
    ``"14 March 2023"``, ``"March 14, 2023"``, ``"03/14/2023"``,
    ``"2023-03-14"``, ``"ika-14 ng Marso 2023"``. Implausible values
    (``"1823-03-14"``, ``"2099-01-01"``) and non-dates return ``None`` so the
    caller can null the field and drop confidence.
    """
    if not text or not text.strip():
        return None

    haystack = _normalize(text)
    candidates: list[date] = []

    for m in _RE_ISO.finditer(haystack):
        if (d := _build(int(m[1]), int(m[2]), int(m[3]))) is not None:
            candidates.append(d)
    for m in _RE_MDY.finditer(haystack):
        if (d := _build(int(m[3]), _MONTHS[m[1].lower()], int(m[2]))) is not None:
            candidates.append(d)
    for m in _RE_DMY.finditer(haystack):
        if (d := _build(int(m[3]), _MONTHS[m[2].lower()], int(m[1]))) is not None:
            candidates.append(d)
    for m in _RE_SLASH.finditer(haystack):
        if (d := _build(int(m[3]), int(m[1]), int(m[2]))) is not None:
            candidates.append(d)

    for candidate in candidates:
        if is_plausible(candidate, today):
            return candidate
    return None


# --------------------------------------------------------------------------- #
# Relative effectivity  ("shall take effect ten (10) days after its approval")
# --------------------------------------------------------------------------- #

_NUMBER_WORDS: dict[str, int] = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
    "twenty": 20,
    "thirty": 30,
    "sixty": 60,
    "ninety": 90,
}
_WORD_ALT = "|".join(sorted(_NUMBER_WORDS, key=len, reverse=True))

_ANCHOR_ALT = r"approval|publication[s]?|posting|passage|adoption|effectivity"

_ANCHOR_MAP: dict[str, str] = {
    "approval": "approval",
    "passage": "approval",
    "adoption": "approval",
    "publication": "publication",
    "publications": "publication",
    "posting": "publication",
}

#: Ordered patterns, most specific first. Every one of these is a phrasing that
#: actually occurs in this corpus; none is speculative. Each yields
#: ``(offset_days, anchor)`` where ``offset_days`` may be ``None`` for
#: indeterminate clauses.
_EFFECTIVITY_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # "ten (10) days after its approval", "fifteen (15) days following its
    # publication", "after fifteen (15) days following its publication",
    # "fifteen (15) days after completion of its publication"
    (
        re.compile(
            rf"""take[s]?\s+effect\s+
                (?:after\s+|on\s+|upon\s+)?
                # Any word may sit here, not only a recognised number word: the
                # count is read from the parenthesised numeral when present, so
                # a garbled spelling ("fifteeen (15)") still resolves correctly.
                (?:(?P<word>[A-Za-z-]+)\s*)?
                (?:\(\s*(?P<paren>\d{{1,3}})\s*\)\s*)?
                (?:(?P<bare>\d{{1,3}})\s+)?
                (?:calendar\s+|working\s+)?days?\s+
                (?:after|from|following)\s+
                (?:the\s+)?(?:completion\s+of\s+)?(?:its\s+|the\s+)?
                (?P<anchor>{_ANCHOR_ALT})
            """,
            re.I | re.X,
        ),
        "counted",
    ),
    # "the day following its publication", "on the day following its publication"
    (
        re.compile(
            rf"""take[s]?\s+effect\s+(?:on\s+)?the\s+day\s+
                (?:after|following)\s+(?:its\s+|the\s+)?(?P<anchor>{_ANCHOR_ALT})""",
            re.I | re.X,
        ),
        "next_day",
    ),
    # "immediately upon approval"
    (
        re.compile(
            rf"""take[s]?\s+effect\s+immediately\s*
                (?:(?:upon|after|following)\s+(?:its\s+|the\s+)?(?P<anchor>{_ANCHOR_ALT}))?""",
            re.I | re.X,
        ),
        "immediate",
    ),
    # "after compliance with the required publications and posting" — real
    # language, and genuinely indeterminate: no date is stated or derivable.
    (
        re.compile(
            r"""take[s]?\s+effect\s+(?:after|upon)\s+compliance\s+
                (?:of|with)\s+(?:the\s+)?(?P<anchor>[\w\s]{0,60})""",
            re.I | re.X,
        ),
        "indeterminate",
    ),
    # "upon its approval", "after its approval", "upon publication of its
    # salient features" — same day as the anchor.
    (
        re.compile(
            rf"""take[s]?\s+effect\s+(?:upon|after|following)\s+
                (?:its\s+|the\s+)?(?P<anchor>{_ANCHOR_ALT})""",
            re.I | re.X,
        ),
        "immediate",
    ),
]

#: Matches the EFFECTIVITY clause heading, so the document's *own* effectivity
#: rule is preferred over the many incidental mentions of "effectivity" in
#: transitory provisions and IRR deadlines.
_RE_EFFECTIVITY_HEADING = re.compile(
    r"(?:Section|Sec\.?)\s*\d*\s*[.:]?\s*EFFECTIVITY[\s.:—-]*(?:CLAUSE[\s.:—-]*)?", re.I
)
_RE_TAKE_EFFECT = re.compile(r"(?:shall\s+|will\s+)?take[s]?\s+effect", re.I)


def find_effectivity_clause(text: str | None) -> str | None:
    """Isolate the clause that states when *this* document takes effect.

    Necessary because "take effect" and "effectivity" appear repeatedly in
    transitory provisions ("within ninety (90) days from the effectivity of
    this Ordinance, the CTIIPO shall...") that describe deadlines for *other*
    obligations. Reading the first match gives the wrong answer on 10 of the 19
    corpus documents.

    Strategy: prefer the text following an ``EFFECTIVITY`` section heading;
    otherwise fall back to the *last* "take effect" in the document, which in
    this corpus is the final-provisions clause.
    """
    if not text:
        return None
    normalized = _normalize(text)

    headings = list(_RE_EFFECTIVITY_HEADING.finditer(normalized))
    if headings:
        start = headings[-1].end()
        return normalized[start : start + 400]

    hits = list(_RE_TAKE_EFFECT.finditer(normalized))
    if not hits:
        return None
    return normalized[hits[-1].start() : hits[-1].start() + 400]


def parse_relative_effectivity(text: str | None) -> RelativeEffectivity | None:
    """Extract the document's own effectivity rule, if it states one.

    Returns ``None`` when no effectivity language exists at all. Returns a
    ``RelativeEffectivity`` with ``offset_days=None`` when the clause exists but
    is indeterminate — the caller must route those to ``needs_review`` rather
    than treat them as undated.
    """
    clause = find_effectivity_clause(text)
    if clause is None:
        return None

    for pattern, kind in _EFFECTIVITY_PATTERNS:
        m = pattern.search(clause)
        if not m:
            continue
        groups = m.groupdict()
        raw_anchor = (groups.get("anchor") or "").strip().lower()
        anchor = _ANCHOR_MAP.get(raw_anchor, "unspecified")

        if kind == "counted":
            word = (groups.get("word") or "").lower()
            if groups.get("paren") is not None:
                offset = int(groups["paren"])
            elif groups.get("bare") is not None:
                offset = int(groups["bare"])
            elif word in _NUMBER_WORDS:
                offset = _NUMBER_WORDS[word]
            else:
                # "the day following ..." and friends carry no count. Fall
                # through to the next, more specific pattern rather than
                # guessing a number.
                continue
        elif kind == "next_day":
            offset = 1
        elif kind == "immediate":
            offset = 0
        else:  # indeterminate
            offset = None  # type: ignore[assignment]
            anchor = "compliance"

        return RelativeEffectivity(
            offset_days=offset,
            anchor=anchor,  # type: ignore[arg-type]
            source_text=re.sub(r"\s+", " ", m.group(0)).strip(),
        )
    return None


def resolve_effective_date(
    relative: RelativeEffectivity | None,
    *,
    approved_date: date | None,
    enacted_date: date | None = None,
    publication_date: date | None = None,
) -> tuple[date | None, bool]:
    """Turn a relative clause into ``(absolute_date, is_approximate)``.

    ``is_approximate`` is ``True`` when a publication-anchored clause had to
    fall back to the approval date. That substitution is unavoidable — no
    document in this corpus states its publication date — but it is not
    harmless: publication follows approval by days or weeks, so the derived
    date is the *earliest* the ordinance could have taken effect. Marking it
    keeps that caveat attached to the value instead of losing it.
    """
    if relative is None or not relative.determinate:
        return None, False

    approximate = False
    if relative.anchor == "publication":
        anchor_date = publication_date
        if anchor_date is None:
            anchor_date = approved_date or enacted_date
            approximate = anchor_date is not None
    else:
        anchor_date = approved_date or enacted_date

    if anchor_date is None:
        return None, False
    assert relative.offset_days is not None
    return anchor_date + timedelta(days=relative.offset_days), approximate


def apply_effectivity_derivation(
    meta: ExtractedMetadata,
    *,
    raw_text: str,
    today: date,
    publication_date: date | None = None,
    policy: EffectivityPolicy = DEFAULT_EFFECTIVITY_POLICY,
) -> ExtractedMetadata:
    """Fill ``effective_date`` from a relative clause when it is missing.

    An explicit absolute ``effective_date`` from the LLM pass always wins; this
    only runs when that field is empty, which is the case for every document in
    this corpus. Every derivation appends a note recording the arithmetic, so
    the admin sees why a date holds the value it does.

    Under the ``"immediate"`` policy the clause is still parsed and recorded —
    the admin inspector should be able to show that a document says "fifteen
    (15) days following its publication" — but ``effective_date`` is set to the
    date the ordinance was passed, never to a future or approximate value.
    """
    relative = meta.relative_effectivity or parse_relative_effectivity(raw_text)

    if policy == "immediate":
        return _apply_immediate_policy(meta, relative)

    if relative is None:
        return meta

    notes = list(meta.notes)
    updated = replace(meta, relative_effectivity=relative)

    if meta.effective_date is not None:
        notes.append(
            f"relative effectivity present ({relative.source_text!r}) but an explicit "
            "effective_date was extracted; kept the explicit date"
        )
        return replace(updated, notes=notes)

    if not relative.determinate:
        notes.append(
            f"effectivity clause is indeterminate ({relative.source_text!r}); "
            "no date derivable — needs review"
        )
        return replace(updated, notes=notes)

    derived, approximate = resolve_effective_date(
        relative,
        approved_date=meta.approved_date,
        enacted_date=meta.enacted_date,
        publication_date=publication_date,
    )
    if derived is None:
        notes.append(f"cannot resolve {relative.source_text!r}: no anchor date available")
        return replace(updated, notes=notes)

    if not is_plausible(derived, today):
        notes.append(f"derived effective_date {derived.isoformat()} implausible; discarded")
        return replace(updated, notes=notes)

    anchor_date = publication_date if not approximate else None
    anchor_date = anchor_date or meta.approved_date or meta.enacted_date
    assert anchor_date is not None
    notes.append(
        f"effective_date derived: {anchor_date.isoformat()} + {relative.offset_days}d "
        f"= {derived.isoformat()} (from {relative.source_text!r})"
        + (
            "; APPROXIMATE — clause anchors on publication, whose date is not "
            "stated in the document, so the approval date was used as a proxy "
            "and the true effective date is this or later"
            if approximate
            else ""
        )
    )
    return replace(
        updated,
        effective_date=derived,
        effective_date_is_approximate=approximate,
        notes=notes,
    )


def _apply_immediate_policy(
    meta: ExtractedMetadata, relative: RelativeEffectivity | None
) -> ExtractedMetadata:
    """Treat the document as in force from the date it was passed.

    No date is ever approximate under this policy and nothing is routed to
    review for effectivity, because the effective date is not being inferred —
    it is being asserted by the act of upload.
    """
    notes = list(meta.notes)
    effective = meta.effective_date or meta.approved_date or meta.enacted_date

    if relative is not None:
        notes.append(
            f"effectivity clause recorded but not applied: {relative.source_text!r} "
            "— operator policy treats uploaded ordinances as effective immediately"
        )
    if effective is None:
        notes.append(
            "no approval or enactment date; effective_date left null and the "
            "document is treated as in force regardless"
        )

    return replace(
        meta,
        relative_effectivity=relative,
        effective_date=effective,
        effective_date_is_approximate=False,
        notes=notes,
    )


# --------------------------------------------------------------------------- #
# Supersession references
# --------------------------------------------------------------------------- #

#: ``Nos\.?`` must precede ``No\.?`` in the alternation: Python's ``|`` is
#: first-match-wins, so the shorter form would match "No" inside "Nos." and
#: leave a stray "s" that fails the rest of the pattern.
_RE_REF_RUN = re.compile(
    r"""(?:SP|City|Municipal)?\s*
        Ordinance[s]?\s+
        (?:Nos\.?|No\.?|Numbers?)\s*
        (?P<run>\d{3,4}-\d{4}
                (?:\s*(?:,|and|&|;)\s*\d{3,4}-\d{4})*)
    """,
    re.I | re.X,
)
_RE_REF_TOKEN = re.compile(r"(?<![\d-])(\d{3,4}-\d{4})(?!\d)")

#: Words that mark a clause as changing the status of another ordinance.
_RE_REPEAL_TRIGGER = re.compile(
    r"\b(repeal(?:s|ed|ing)?|amend(?:s|ed|ing|atory)?|supersed(?:e|es|ed|ing)|"
    r"revok(?:e|es|ed)|rescind(?:s|ed)?|modif(?:y|ies|ied))\b",
    re.I,
)

#: How far either side of a repeal trigger to look for ordinance numbers. The
#: numbers routinely *precede* the trigger — "Ordinance Nos. 817-1990 and
#: 6332-2021, which are inconsistent ... shall be repealed" — so the window is
#: deliberately two-sided.
REPEAL_WINDOW_CHARS = 400


def parse_supersedes_references(text: str | None) -> list[str]:
    """Pull every ordinance number out of an ``Ordinance No(s). ...`` run.

    Returns a de-duplicated list in order of first appearance. A clause such as
    ``"including SP Ordinance Nos. 817-1990 and 6332-2021"`` yields
    ``["817-1990", "6332-2021"]`` — both edges, not just the first.
    """
    if not text:
        return []
    found: list[str] = []
    for m in _RE_REF_RUN.finditer(_normalize(text)):
        for token in _RE_REF_TOKEN.findall(m.group("run")):
            if token not in found:
                found.append(token)
    return found


def find_repealing_windows(text: str | None) -> list[str]:
    """Return text windows around repeal / amend triggers.

    Sentence splitting is the wrong tool here: legal citations are full of
    abbreviations ("Ordinance Nos."), and a naive split on ``.`` severs the
    numbers from the phrase that identifies them. A character window keeps the
    reference and its trigger together regardless of punctuation.

    Windowing also keeps the hundreds of incidental citations of *national*
    statutes out of the supersession graph, since those sit far from any
    repealing language.
    """
    if not text:
        return []
    normalized = _normalize(text)
    windows: list[str] = []
    for m in _RE_REPEAL_TRIGGER.finditer(normalized):
        lo = max(0, m.start() - REPEAL_WINDOW_CHARS)
        hi = min(len(normalized), m.end() + REPEAL_WINDOW_CHARS)
        windows.append(normalized[lo:hi])
    return windows


def extract_supersedes(raw_text: str | None, *, self_reference: str | None = None) -> list[str]:
    """Repealing clauses → ordinance numbers, in document order.

    ``self_reference`` is dropped from the result: an ordinance's own number
    appears in its masthead, and a document that supersedes itself would create
    a one-node cycle in the supersession graph.
    """
    refs: list[str] = []
    for window in find_repealing_windows(raw_text):
        for ref in parse_supersedes_references(window):
            if ref != self_reference and ref not in refs:
                refs.append(ref)
    return refs


# --------------------------------------------------------------------------- #
# Status derivation
# --------------------------------------------------------------------------- #


def is_effective(
    effective_date: date | None,
    as_of: date,
    *,
    policy: EffectivityPolicy = DEFAULT_EFFECTIVITY_POLICY,
) -> bool:
    """Has the document come into force by ``as_of``?

    Under the ``"immediate"`` policy this is unconditionally ``True``: the act
    of uploading an ordinance asserts that it is in force.
    """
    if policy == "immediate":
        return True
    if effective_date is None:
        return True  # unknown start is treated as already in force
    return effective_date <= as_of if INCLUSIVE_VALIDITY else effective_date < as_of


def is_expired(expiry_date: date | None, as_of: date) -> bool:
    """Has the document lapsed by ``as_of``?"""
    if expiry_date is None:
        return False
    return expiry_date < as_of if INCLUSIVE_VALIDITY else expiry_date <= as_of


def derive_status(
    *,
    as_of: date,
    doc_type: str,
    effective_date: date | None = None,
    expiry_date: date | None = None,
    event_date: date | None = None,
    superseded_by: str | None = None,
    repealed: bool = False,
    extraction_failed: bool = False,
    policy: EffectivityPolicy = DEFAULT_EFFECTIVITY_POLICY,
) -> DocStatus:
    """Derive document status. Never ask the LLM for this (BUILD_SPEC §7.3).

    Precedence, highest first: failed extraction → repealed → superseded →
    expired → not-yet-effective → active.

    Under the ``"immediate"`` policy the not-yet-effective branch never fires,
    so ``draft`` is reachable only by explicit admin action.
    """
    if extraction_failed:
        return "unknown"
    if repealed:
        return "repealed"
    if superseded_by:
        return "superseded"
    if is_expired(expiry_date, as_of):
        return "expired"
    # A past event date expires announcements only — an ordinance that mentions
    # a hearing date has not thereby lapsed.
    if doc_type == "announcement" and event_date is not None and event_date < as_of:
        return "expired"
    if not is_effective(effective_date, as_of, policy=policy):
        return "draft"
    return "active"
