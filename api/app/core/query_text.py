"""Query text handling for keyword search (§8.1). Pure — no database.

Two configs, because **Postgres has no Filipino or Cebuano dictionary**:

* ``english`` stems the English majority of the corpus,
* ``simple`` matches Filipino and Bisaya tokens *exactly* rather than mangling
  them — an English stemmer would turn "kabataan" and "kabataang" into unrelated
  lexemes, or worse, into English stems that collide with real English words.

Both are queried and the results merged.

**Exact reference numbers matter enormously.** "Ordinance No. 2023-14" must match
literally, so reference-number detection lives here and produces a separate,
high-weight ranked list rather than competing with prose scoring.
"""

from __future__ import annotations

import re
import unicodedata

#: **Two conventions are in use and both must work.**
#:
#: * ``6815-2023`` — sequence-year. What the actual Butuan corpus uses.
#: * ``2023-14``   — year-sequence. The form BUILD_SPEC §8.1 and §5.6 name.
#:
#: Both are ordinary Philippine LGU practice, so neither can be assumed away.
#: Guarded on digits and hyphens rather than ``\b``, because filenames and
#: citations put underscores and hyphens adjacent to them.
RE_REFERENCE = re.compile(r"(?<![\d-])(\d{1,4}-\d{1,4})(?!\d)")

#: The phrasings that introduce a reference number. Deliberately loose on the
#: keyword ("ORDINA" appears in the corpus where the VLM dropped characters).
#: When a keyword introduces the number, the shape can be permissive — the word
#: "Ordinance" is doing the disambiguating.
RE_REFERENCE_PHRASE = re.compile(
    r"""(?:SP|City|Municipal)?[\s-]*
        (?:Ordin\w*|Resolut\w*|Ord|Res)\.?
        # The separator may be whitespace *or a hyphen*: reference numbers are
        # written both as "Ordinance No. 2024-08" and as the single token
        # "ORD-2024-08", and only the latter puts a hyphen here.
        [\s.-]*
        (?:Nos?\.?|Numbers?)?[\s.-]*
        # No hyphen guard on the left: the keyword is doing the disambiguating,
        # and requiring a non-hyphen before the digits rejects "ORD-2024-08"
        # outright.
        (?P<ref>\d{1,4}-\d{1,4})(?!\d)
    """,
    re.I | re.X,
)

#: A bare number with no keyword. Strict on purpose: without the word
#: "Ordinance" to disambiguate, one side must look like a four-digit year, or
#: every date and page range in a question becomes a citation.
RE_BARE_REFERENCE = re.compile(
    r"(?<![\d-])(?:(\d{3,4})-((?:19|20)\d{2})|((?:19|20)\d{2})-(\d{1,3}))(?!\d)"
)

#: Characters that are operators inside a tsquery and must never reach it raw.
RE_TSQUERY_UNSAFE = re.compile(r"[&|!():*<>\\'\"]")

#: A quoted phrase the user wants matched as a unit.
RE_QUOTED = re.compile(r'"([^"]{2,80})"')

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
    "about",
    "with",
    "from",
    "which",
    "who",
    "when",
    "where",
}


def fold_accents(text: str) -> str:
    """Strip diacritics, mirroring what the ``unaccent`` extension does.

    Applied to the *query* so it matches an index built with ``unaccent``.
    Philippine place names are written both ways — "Poblacion" and "Población"
    — and a user should not have to guess which.
    """
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def normalize_query(text: str) -> str:
    return re.sub(r"\s+", " ", fold_accents(text)).strip()


# --------------------------------------------------------------------------- #
# Reference numbers
# --------------------------------------------------------------------------- #


def detect_reference_numbers(text: str) -> list[str]:
    """Find ordinance numbers the user is naming explicitly.

    Keyword-introduced numbers ("Ordinance No. 2023-14") are taken first and
    unconditionally. A bare "2023-14" is accepted too, but only in the
    ``NNN-YYYY`` shape — otherwise every date in a query would look like a
    citation.
    """
    haystack = normalize_query(text)
    found: list[str] = []

    for match in RE_REFERENCE_PHRASE.finditer(haystack):
        ref = match.group("ref")
        if ref not in found:
            found.append(ref)

    if not found:
        for match in RE_BARE_REFERENCE.finditer(haystack):
            # Either the sequence-year branch or the year-sequence branch fired.
            left, right = (match.group(1), match.group(2))
            if left is None:
                left, right = match.group(3), match.group(4)
            ref = f"{left}-{right}"
            if ref not in found:
                found.append(ref)
    return found


def has_reference(text: str) -> bool:
    return bool(detect_reference_numbers(text))


# --------------------------------------------------------------------------- #
# tsquery construction
# --------------------------------------------------------------------------- #


def sanitize_term(term: str) -> str:
    """Make one term safe to embed in a tsquery literal."""
    cleaned = RE_TSQUERY_UNSAFE.sub(" ", fold_accents(term)).strip()
    return re.sub(r"\s+", " ", cleaned)


def extract_phrases(text: str) -> tuple[list[str], str]:
    """Pull quoted phrases out, returning ``(phrases, remainder)``."""
    phrases = [m.group(1).strip() for m in RE_QUOTED.finditer(text) if m.group(1).strip()]
    remainder = RE_QUOTED.sub(" ", text)
    return phrases, remainder


def build_tsquery(text: str, *, terms: list[str] | None = None) -> str:
    """Build an OR-joined tsquery string, preserving quoted phrases.

    OR rather than AND: an LGU question mixes words that appear in the answer
    with words that do not ("how much is a business permit" — "much" appears
    nowhere), and AND would return nothing at all. Ranking, not filtering, is
    what separates the good matches.

    Quoted phrases become ``<->`` adjacency groups so "public market" does not
    match a document containing "public" and "market" paragraphs apart.
    """
    phrases, remainder = extract_phrases(text)

    pieces: list[str] = []
    for phrase in phrases:
        words = [sanitize_term(w) for w in phrase.split() if sanitize_term(w)]
        if words:
            pieces.append("(" + " <-> ".join(words) + ")")

    candidates = terms if terms else remainder.split()
    for term in candidates:
        safe = sanitize_term(term)
        if not safe or safe.lower() in STOPWORDS or len(safe) < 2:
            continue
        # A multi-word supplied term is an adjacency group too: the router
        # returns things like "delayed birth registration" as one term.
        words = safe.split()
        piece = "(" + " <-> ".join(words) + ")" if len(words) > 1 else words[0]
        if piece not in pieces:
            pieces.append(piece)

    return " | ".join(pieces)


def trigram_query(text: str) -> str:
    """The fuzzy-fallback string for ``pg_trgm`` similarity.

    Used when tsquery returns too few hits — LGU documents carry frequent typos
    and inconsistent place-name spellings, and trigram similarity finds
    "Bacsanova" from "Baksanova" where a lexeme match cannot.
    """
    return re.sub(r"\s+", " ", sanitize_term(text)).strip()


def is_effectively_empty(text: str, terms: list[str] | None = None) -> bool:
    """Would this query produce no usable tsquery at all?"""
    return not build_tsquery(text, terms=terms).strip()
