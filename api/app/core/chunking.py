"""Blocks → sections → chunks. Pure — no I/O, no tokenizer download, no clock.

**Structure is trusted, not re-derived.** The VLM pipeline already emitted the
legal hierarchy for every record, so this module builds the section tree from
those fields directly. The BUILD_SPEC §7.2 ordinance regex splitter is
deliberately *not* used: re-deriving structure that the source already states
only creates opportunities to disagree with it (DECISIONS.md 2026-08-04-03).

The observed hierarchy is four levels deep, not three::

    TITLE IX. HEALTH                  <- legal_title
      CHAPTER IV BUILDINGS AND HOUSING  <- chapter
        ARTICLE I FOOD ESTABLISHMENTS     <- article
          Section 1-4                       <- section  (leaf; carries the text)

Every level is optional and they appear in all 14 populated combinations, so the
tree builder skips absent levels rather than assuming a fixed depth.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass

from .models import Block, Chunk, Section

# --------------------------------------------------------------------------- #
# Token counting
# --------------------------------------------------------------------------- #

TokenCounter = Callable[[str], int]

#: Empirical ratio for this corpus: legal English averages ~4.1 characters per
#: cl100k token. Used only for *sizing* chunks, never for billing or truncation
#: against a real model limit.
_CHARS_PER_TOKEN = 4.1


def estimate_tokens(text: str) -> int:
    """Deterministic, dependency-free token estimate.

    ``core`` must not load ``tiktoken`` — it reads a BPE file from disk and, on
    a cold cache, from the network, which would make this module untestable
    offline and would break the layering rule. Callers that want exact counts
    inject a ``tiktoken``-backed counter from the adapter layer; the default
    keeps unit tests instant and hermetic.
    """
    if not text:
        return 0
    words = len(text.split())
    return max(words, int(len(text) / _CHARS_PER_TOKEN + 0.5))


# --------------------------------------------------------------------------- #
# Chunking configuration
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class ChunkingConfig:
    """Mirrors the §12 ``chunk_*`` keys in ``system_config``."""

    target_tokens: int = 450
    max_tokens: int = 700
    overlap_tokens: int = 60

    def __post_init__(self) -> None:
        if not 0 < self.target_tokens <= self.max_tokens:
            raise ValueError("target_tokens must be positive and <= max_tokens")
        if not 0 <= self.overlap_tokens < self.target_tokens:
            raise ValueError("overlap_tokens must be non-negative and < target_tokens")


# --------------------------------------------------------------------------- #
# Structural labels
# --------------------------------------------------------------------------- #

#: The four hierarchy levels, outermost first. Order defines nesting depth.
LEVELS: tuple[str, ...] = ("legal_title", "chapter", "article", "section")

_ROMAN = r"[IVXLCDM]+"
_WORD_NUM = (
    r"ONE|TWO|THREE|FOUR|FIVE|SIX|SEVEN|EIGHT|NINE|TEN|ELEVEN|TWELVE|"
    r"THIRTEEN|FOURTEEN|FIFTEEN|SIXTEEN|SEVENTEEN|EIGHTEEN|NINETEEN|TWENTY"
)
_KEYWORDS = r"TITLE|CHAPTER|ARTICLE|RULE|PART|BOOK|KABANATA|ARTIKULO"

#: Matches the label prefix of a heading: "CHAPTER IV", "TITLE IX.",
#: "TITLE ONE", "ARTICLE I". The remainder is the human-readable name.
_RE_LABEL = re.compile(
    rf"^\s*(?P<kw>{_KEYWORDS})\s+(?P<num>{_ROMAN}|\d+|{_WORD_NUM})\s*[.:\-]?\s*",
    re.I,
)

#: The VLM occasionally merges two levels into one field, e.g.
#: ``"CHAPTER XXII ARTICLE I MISCELLANEOUS"``. Detects the embedded second label.
_RE_EMBEDDED = re.compile(rf"\b(?P<kw>ARTICLE|ARTIKULO|RULE)\s+(?P<num>{_ROMAN}|\d+)\b", re.I)


@dataclass(frozen=True)
class Heading:
    """A parsed structural heading: its short label and its full name."""

    label: str  #: "CHAPTER IV"
    name: str  #: "BUILDINGS AND HOUSING"

    @property
    def full(self) -> str:
        return f"{self.label} {self.name}".strip() if self.name else self.label


def parse_heading(raw: str | None, *, level: str) -> Heading | None:
    """Split a raw structural field into ``label`` + ``name``.

    ``"CHAPTER IV BUILDINGS AND HOUSING"`` → ``Heading("CHAPTER IV",
    "BUILDINGS AND HOUSING")``. Unlabelled values are returned whole as the
    label so nothing is silently dropped.
    """
    if raw is None:
        return None
    text = re.sub(r"\s+", " ", raw).strip()
    if not text:
        return None

    if level == "section":
        # Section values are bare identifiers: "1", "1-4", "A.01, A.02".
        return Heading(label=f"Section {text}", name="")

    if m := _RE_LABEL.match(text):
        label = f"{m.group('kw').upper()} {m.group('num').upper()}"
        return Heading(label=label, name=text[m.end() :].strip())
    return Heading(label=text, name="")


def split_merged_heading(raw: str | None) -> tuple[str | None, str | None]:
    """Separate a field that merged two levels, e.g. chapter + article.

    Returns ``(outer, inner)``. When nothing is merged, ``inner`` is ``None``
    and ``outer`` is the input unchanged.
    """
    if raw is None:
        return None, None
    text = re.sub(r"\s+", " ", raw).strip()
    if not text:
        return None, None

    # Only treat it as merged when the embedded keyword is not at the start.
    for m in _RE_EMBEDDED.finditer(text):
        if m.start() > 0:
            return text[: m.start()].strip(), text[m.start() :].strip()
    return text, None


def build_heading_path(structure: dict[str, object]) -> str:
    """Join the populated levels into the canonical ``heading_path``.

    ``{"chapter": "CHAPTER I GENERAL PROVISIONS",
       "article": "ARTICLE I TITLE, CREATION...", "section": "1-4"}``
    → ``"CHAPTER I > ARTICLE I > Section 1-4"``

    Short labels, not full names: the path is a breadcrumb for the UI and the
    citation stamp, and full chapter titles make it unreadable. The full name
    stays on ``Section.heading``.
    """
    parts: list[str] = []
    for level in LEVELS:
        raw = structure.get(level)
        if raw is None:
            continue
        outer, inner = split_merged_heading(str(raw)) if level != "section" else (str(raw), None)
        for piece, lv in ((outer, level), (inner, "article")):
            if piece and (h := parse_heading(piece, level=lv)):
                if h.label not in parts:
                    parts.append(h.label)
    return " > ".join(parts)


# --------------------------------------------------------------------------- #
# Part reassembly
# --------------------------------------------------------------------------- #


def _structural_key(structure: dict[str, object]) -> tuple[object, ...]:
    return tuple(structure.get(level) for level in LEVELS)


def merge_split_parts(blocks: Sequence[Block]) -> list[Block]:
    """Rejoin records the VLM split purely for output-length reasons.

    A section longer than roughly 15k characters was emitted as several records
    carrying ``part``/``total_parts`` and an otherwise identical structural key.
    Those are one section, and leaving them apart would cut a section at an
    arbitrary character offset that means nothing legally.

    Blocks without ``part`` pass through untouched, and parts are emitted in
    ``part`` order regardless of their order in the source file.
    """
    merged: list[Block] = []
    buffer: list[Block] = []

    def flush() -> None:
        if not buffer:
            return
        ordered = sorted(buffer, key=lambda b: int(b.structure.get("part") or 0))
        head = ordered[0]
        joined = "\n\n".join(b.text for b in ordered if b.text)
        structure = {k: v for k, v in head.structure.items() if k not in ("part", "total_parts")}
        structure["merged_parts"] = len(ordered)
        merged.append(
            Block(
                kind=head.kind,
                text=joined,
                depth=head.depth,
                page=head.page,
                structure=structure,
            )
        )
        buffer.clear()

    for block in blocks:
        part = block.structure.get("part")
        if part is None:
            flush()
            merged.append(block)
            continue
        if buffer and _structural_key(buffer[-1].structure) != _structural_key(block.structure):
            flush()
        buffer.append(block)
    flush()
    return merged


# --------------------------------------------------------------------------- #
# Sentence splitting
# --------------------------------------------------------------------------- #

#: Abbreviations whose trailing period does not end a sentence. Legal prose is
#: dense with these, and splitting on them shreds citations mid-reference.
_ABBREVIATIONS = {
    "sec",
    "secs",
    "art",
    "arts",
    "no",
    "nos",
    "p.d",
    "r.a",
    "e.o",
    "b.p",
    "atty",
    "hon",
    "gov",
    "mr",
    "mrs",
    "ms",
    "dr",
    "jr",
    "sr",
    "inc",
    "co",
    "vs",
    "etc",
    "i.e",
    "e.g",
    "approx",
    "brgy",
    "sgd",
}

_RE_SENTENCE_END = re.compile(r"[.!?;][\"')\]]*\s+")


def split_sentences(text: str) -> list[tuple[int, int]]:
    """Return ``(start, end)`` character spans of sentences in ``text``.

    Offsets are preserved rather than returning strings, because chunks must
    carry ``char_start``/``char_end`` that index correctly back into the parent
    section text.
    """
    if not text.strip():
        return []

    spans: list[tuple[int, int]] = []
    start = 0
    for m in _RE_SENTENCE_END.finditer(text):
        end = m.start() + 1
        head = text[start:end].rstrip(".!?;\"')]").strip()
        last_word = head.rsplit(None, 1)[-1].lower() if head else ""
        if last_word.rstrip(".") in _ABBREVIATIONS:
            continue
        # A lone initial or an enumerator such as "(a)" is not a boundary.
        if len(last_word) == 1 and last_word.isalpha():
            continue
        spans.append((start, end))
        start = m.end()
    if start < len(text):
        spans.append((start, len(text)))
    return [(s, e) for s, e in spans if text[s:e].strip()]


def _hard_split(text: str, offset: int, budget: int, count: TokenCounter) -> list[tuple[int, int]]:
    """Last resort for a single sentence longer than ``max_tokens``.

    Splits on whitespace so no word is broken. Only reached by pathological
    input such as a 900-token enumerated list with no terminal punctuation.
    """
    spans: list[tuple[int, int]] = []
    start = 0
    while start < len(text):
        lo, hi = start + 1, len(text)
        best = hi
        while lo <= hi:
            mid = (lo + hi) // 2
            if count(text[start:mid]) <= budget:
                best, lo = mid, mid + 1
            else:
                hi = mid - 1
        if best < len(text):
            cut = text.rfind(" ", start + 1, best)
            if cut > start:
                best = cut
        spans.append((offset + start, offset + best))
        start = best
        while start < len(text) and text[start] == " ":
            start += 1
    return spans


# --------------------------------------------------------------------------- #
# Chunking
# --------------------------------------------------------------------------- #


def chunk_text(
    text: str,
    *,
    section_ordinal: int,
    start_ordinal: int = 0,
    config: ChunkingConfig | None = None,
    count_tokens: TokenCounter = estimate_tokens,
) -> list[Chunk]:
    """Split one section's text into overlapping child chunks.

    Guarantees, all covered by property tests:

    * no chunk exceeds ``config.max_tokens``,
    * chunks never split mid-sentence (except the ``_hard_split`` fallback),
    * ``char_start``/``char_end`` index correctly into ``text``,
    * a section under ``target_tokens`` becomes exactly one chunk.
    """
    cfg = config or ChunkingConfig()
    if not text.strip():
        return []

    sentences = split_sentences(text)
    if not sentences:
        return []

    # Expand any sentence that alone blows the hard maximum.
    units: list[tuple[int, int]] = []
    for s, e in sentences:
        if count_tokens(text[s:e]) > cfg.max_tokens:
            units.extend(_hard_split(text[s:e], s, cfg.target_tokens, count_tokens))
        else:
            units.append((s, e))

    chunks: list[Chunk] = []
    current: list[tuple[int, int]] = []
    ordinal = start_ordinal

    def flush() -> None:
        nonlocal ordinal, current
        if not current:
            return
        cs, ce = current[0][0], current[-1][1]
        body = text[cs:ce]
        chunks.append(
            Chunk(
                ordinal=ordinal,
                section_ordinal=section_ordinal,
                text=body,
                token_count=count_tokens(body),
                char_start=cs,
                char_end=ce,
            )
        )
        ordinal += 1

    for span in units:
        candidate = current + [span]
        size = count_tokens(text[candidate[0][0] : candidate[-1][1]])
        if current and size > cfg.target_tokens:
            flush()
            # Carry back trailing sentences worth up to overlap_tokens.
            carry: list[tuple[int, int]] = []
            for prev in reversed(current):
                trial = [prev, *carry]
                if count_tokens(text[trial[0][0] : trial[-1][1]]) > cfg.overlap_tokens:
                    break
                carry = trial
            current = [*carry, span]
            if count_tokens(text[current[0][0] : current[-1][1]]) > cfg.max_tokens:
                current = [span]
        else:
            current = candidate
    flush()
    return chunks


# --------------------------------------------------------------------------- #
# Tree assembly
# --------------------------------------------------------------------------- #


def build_sections(blocks: Iterable[Block]) -> list[Section]:
    """Build the section tree from parser-supplied structure.

    Levels absent from a record are skipped, so a record with a chapter but no
    article nests its section directly under the chapter. Ancestors are reused
    while their label is unchanged, which is what turns a flat list of 524
    records back into a tree.
    """
    sections: list[Section] = []
    #: level name → (ordinal, label) of the currently open node at that level
    open_nodes: dict[str, tuple[int, str]] = {}
    cursor = 0

    for block in blocks:
        structure = block.structure
        path_labels: list[str] = []
        parent_ordinal: int | None = None
        depth = 0

        for level in LEVELS:
            raw = structure.get(level)
            if raw is None:
                continue

            outer, inner = (
                split_merged_heading(str(raw)) if level != "section" else (str(raw), None)
            )
            for piece, lv in ((outer, level), (inner, "article")):
                if not piece:
                    continue
                heading = parse_heading(piece, level=lv)
                if heading is None or heading.label in path_labels:
                    continue
                path_labels.append(heading.label)

                is_leaf = level == "section" and piece is outer and inner is None
                existing = open_nodes.get(lv)
                if existing is not None and existing[1] == heading.label and not is_leaf:
                    parent_ordinal, depth = existing[0], depth + 1
                    continue

                ordinal = len(sections)
                body = block.text if is_leaf else ""
                sections.append(
                    Section(
                        ordinal=ordinal,
                        depth=depth,
                        text=body,
                        char_start=cursor,
                        char_end=cursor + len(body),
                        heading=heading.full,
                        heading_path=" > ".join(path_labels),
                        parent_ordinal=parent_ordinal,
                        page_from=block.page,
                        page_to=block.page,
                    )
                )
                cursor += len(body)
                open_nodes[lv] = (ordinal, heading.label)
                # Any deeper level is now stale.
                for deeper in LEVELS[LEVELS.index(lv) + 1 :]:
                    open_nodes.pop(deeper, None)
                parent_ordinal, depth = ordinal, depth + 1

        if not path_labels:
            # Front matter: the preamble, WHEREAS clauses and signature block
            # arrive with every structural field null. They are still content.
            ordinal = len(sections)
            sections.append(
                Section(
                    ordinal=ordinal,
                    depth=0,
                    text=block.text,
                    char_start=cursor,
                    char_end=cursor + len(block.text),
                    heading=None,
                    heading_path=None,
                    parent_ordinal=None,
                    page_from=block.page,
                    page_to=block.page,
                )
            )
            cursor += len(block.text)
            open_nodes.clear()

    return sections


def chunk_document(
    blocks: Sequence[Block],
    *,
    config: ChunkingConfig | None = None,
    count_tokens: TokenCounter = estimate_tokens,
) -> tuple[list[Section], list[Chunk]]:
    """Full pipeline: merge split parts → build the tree → chunk the leaves.

    This is the single entry point the ingest service calls.
    """
    cfg = config or ChunkingConfig()
    merged = merge_split_parts(blocks)
    sections = build_sections(merged)

    chunks: list[Chunk] = []
    for section in sections:
        if not section.text.strip():
            continue  # structural parents carry no text of their own
        chunks.extend(
            chunk_text(
                section.text,
                section_ordinal=section.ordinal,
                start_ordinal=len(chunks),
                config=cfg,
                count_tokens=count_tokens,
            )
        )
    return sections, chunks
