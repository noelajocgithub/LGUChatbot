"""Recover JSON from chat-model output. Pure — no I/O, no model, no network.

Required because the selected chat model (``gemma4:e2b``) is a *thinking*
model: it can emit reasoning before the answer, and it wraps JSON in code
fences or prose. Feeding that straight to ``json.loads`` fails, and the §7.3 /
§7.5 / §7.8 contracts all depend on strict JSON parsing.

The router (``llama3.2:1b``) is not a thinking model, but the same guard
applies to it: small models fence and preface JSON regardless.

Kept in ``core`` rather than the Ollama adapter because it is deterministic
string handling with a lot of edge cases, and it earns thorough unit tests that
must not need a running model.
"""

from __future__ import annotations

import json
import re
from typing import Any

#: Reasoning wrappers emitted by current local models. Matched non-greedily and
#: case-insensitively; an unclosed opener is handled separately below.
_RE_THINK_BLOCK = re.compile(
    r"<\s*(think|thinking|reasoning|scratchpad)\s*>.*?<\s*/\s*\1\s*>",
    re.I | re.S,
)

#: An opener with no closer — the model was cut off mid-reasoning, or the
#: closing tag was dropped. Everything from the opener on is discarded.
_RE_THINK_UNCLOSED = re.compile(r"<\s*(think|thinking|reasoning|scratchpad)\s*>.*", re.I | re.S)

#: ```json ... ``` or bare ``` ... ``` fences.
_RE_FENCE = re.compile(r"```(?:json|JSON)?\s*(?P<body>.*?)```", re.S)

_OPENERS = {"{": "}", "[": "]"}


def strip_reasoning(text: str) -> str:
    """Remove ``<think>`` style blocks from model output."""
    if not text:
        return ""
    cleaned = _RE_THINK_BLOCK.sub("", text)
    cleaned = _RE_THINK_UNCLOSED.sub("", cleaned)
    return cleaned.strip()


def _scan_balanced(text: str, start: int) -> str | None:
    """Return the balanced JSON value beginning at ``text[start]``.

    String-aware: braces and brackets inside string literals do not affect the
    depth count, and escaped quotes do not end a string. Without that, any
    ordinance title containing a brace would truncate the object.
    """
    opener = text[start]
    closer = _OPENERS[opener]
    depth = 0
    in_string = False
    escaped = False

    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == opener:
            depth += 1
        elif char == closer:
            depth -= 1
            if depth == 0:
                return text[start : index + 1]
    return None


def extract_json_text(raw: str) -> str | None:
    """Find the JSON payload in model output, or ``None`` if there is none.

    Tries, in order: the whole cleaned string, the contents of a code fence,
    and the first balanced ``{...}`` or ``[...]`` that parses. Returning
    ``None`` rather than raising lets the caller run the §7.3 repair retry
    before falling back.
    """
    cleaned = strip_reasoning(raw)
    if not cleaned:
        return None

    candidates: list[str] = [cleaned]
    candidates.extend(m.group("body").strip() for m in _RE_FENCE.finditer(cleaned))

    for candidate in candidates:
        if _parses(candidate):
            return candidate

    for candidate in candidates:
        for index, char in enumerate(candidate):
            if char in _OPENERS:
                scanned = _scan_balanced(candidate, index)
                if scanned and _parses(scanned):
                    return scanned
    return None


def _parses(text: str) -> bool:
    try:
        json.loads(text)
    except (ValueError, TypeError):
        return False
    return True


def extract_json(raw: str) -> Any | None:
    """Parse the JSON payload out of model output, or return ``None``.

    This is the single entry point every structured-output call should use.
    ``None`` means "no JSON here" — the caller decides whether that triggers a
    repair retry (§7.3) or the documented fallback (§7.5 router fallback).
    """
    payload = extract_json_text(raw)
    if payload is None:
        return None
    try:
        return json.loads(payload)
    except (ValueError, TypeError):
        return None
