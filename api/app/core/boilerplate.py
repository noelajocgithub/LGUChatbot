"""Strip LGU document boilerplate before it reaches the model. Pure.

Every ordinance in this corpus opens with the same furniture — a masthead, a
session header, an attendance roll — and closes with a certification and a
distribution list. None of it answers anything.

It is not merely wasted budget. Parent expansion hands the model the *section*
containing a matched chunk, and for a document's first section that section is
the entire front matter: 1400 tokens of "Honorable X — Member" with the one
operative clause buried inside. A small model reading that reliably fails to
find the answer, which is exactly what was observed.

Stripping happens at **assembly** time, not ingest: the raw text stays intact in
the database, so this is reversible and needs no re-index.
"""

from __future__ import annotations

import re

#: Where the substantive document begins. Everything before the earliest of
#: these is masthead: republic heading, session number, attendance roll.
BODY_STARTS = re.compile(
    r"""(
        EXPLANATORY\s+NOTE
      | WHEREAS\b
      | NOW\s+THEREFORE
      | BE\s+IT\s+(?:ORDAINED|RESOLVED|ENACTED)
      | ^\s*(?:SECTION|SEC\.)\s*\.?\s*1\b
      | ^\s*ARTICLE\s+(?:I|1)\b
      | ^\s*CHAPTER\s+(?:I|1)\b
    )""",
    re.I | re.X | re.M,
)

#: The attendance roll and gavel line. Present in every ordinance, answers
#: nothing, and is long.
ATTENDANCE = re.compile(
    r"""\bPRESENT\s*:.*?
        (?=
            (?:EXPLANATORY\s+NOTE|WHEREAS\b|NOW\s+THEREFORE|
               BE\s+IT\s+(?:ORDAINED|RESOLVED)|CITY\s+ORDINANCE\s+NO)
          | \Z
        )""",
    re.I | re.X | re.S,
)

_GAVEL = re.compile(r"The\s+session\s+was\s+called\s+to\s+order[^.]*\.", re.I)

#: The certification / attestation / approval block that closes each ordinance.
SIGNATURE_BLOCK = re.compile(
    r"""(
        I\s+hereby\s+certify\s+to\s+the\s+correctness
      | ATTESTED\s*:
      | Unanimously\s+Approved
    ).*\Z""",
    re.I | re.X | re.S,
)

#: "Let copies of this Ordinance be furnished to ..." — a distribution list of
#: office names, frequently longer than the provision it follows.
DISTRIBUTION = re.compile(
    r"Let\s+copies\s+of\s+this\s+(?:Ordinance|Code|Resolution)\s+be\s+furnished.*?"
    r"(?=(?:SECTION|SEC\.|ARTICLE|CHAPTER)\b|\Z)",
    re.I | re.S,
)

#: The republic/office heading, when it appears mid-document.
MASTHEAD = re.compile(
    r"Republic\s+of\s+the\s+Philippines.*?(?:Lungsod\s+ng\s+\w+|City\s+of\s+\w+)",
    re.I | re.S,
)

#: Never strip so much that the source becomes useless. If less than this
#: fraction survives, the patterns matched something they should not have and
#: the original is returned untouched.
MIN_SURVIVING_FRACTION = 0.15

#: Below this length there is nothing worth stripping, and the risk of removing
#: the whole thing is highest.
MIN_LENGTH_TO_STRIP = 400


def strip_boilerplate(text: str) -> tuple[str, list[str]]:
    """Remove document furniture. Returns ``(cleaned, what_was_removed)``.

    Conservative by construction: if the result would be shorter than
    ``MIN_SURVIVING_FRACTION`` of the input, the original is returned unchanged
    with a note. Losing the answer to over-eager cleanup would be far worse than
    carrying some boilerplate.
    """
    if not text or len(text) < MIN_LENGTH_TO_STRIP:
        return text, []

    removed: list[str] = []
    cleaned = text

    for label, pattern in (
        ("attendance roll", ATTENDANCE),
        ("signature block", SIGNATURE_BLOCK),
        ("distribution list", DISTRIBUTION),
        ("masthead", MASTHEAD),
        ("session opening", _GAVEL),
    ):
        stripped = pattern.sub(" ", cleaned)
        if len(stripped) < len(cleaned):
            removed.append(label)
            cleaned = stripped

    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()

    if len(cleaned) < len(text) * MIN_SURVIVING_FRACTION:
        return text, ["boilerplate stripping skipped: would have removed too much"]
    return cleaned, removed


def leading_masthead_length(text: str) -> int:
    """How many characters precede the substantive body, or 0 if none found."""
    match = BODY_STARTS.search(text)
    return match.start() if match else 0


def trim_to_body(text: str) -> tuple[str, bool]:
    """Drop everything before the document actually starts saying something.

    Used for a document's *first* section, whose parent is the whole front
    matter. Returns ``(text, was_trimmed)``.
    """
    if not text or len(text) < MIN_LENGTH_TO_STRIP:
        return text, False
    start = leading_masthead_length(text)
    if start <= 0:
        return text, False
    trimmed = text[start:].strip()
    if len(trimmed) < len(text) * MIN_SURVIVING_FRACTION:
        return text, False
    return trimmed, True


def clean_for_context(text: str) -> tuple[str, list[str]]:
    """Full cleanup for a source about to be shown to the model."""
    trimmed, was_trimmed = trim_to_body(text)
    cleaned, removed = strip_boilerplate(trimmed)
    if was_trimmed:
        removed.insert(0, "leading masthead")
    return cleaned, removed
