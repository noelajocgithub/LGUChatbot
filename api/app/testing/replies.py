"""Canonical fake model replies (§5.2).

`ScriptedChat` needs a router decision and an answer in exactly the shape the
real models return, and four test modules were each spelling out the same ten
keys. One definition here means a new required field in `RouterDecision` breaks
one function rather than every pipeline test at once.
"""

from __future__ import annotations

import json
from typing import Any

#: Every key the router is asked for, with values a `factual_lookup` run
#: expects. Overridden per test with keyword arguments.
ROUTER_DEFAULTS: dict[str, Any] = {
    "intent": "factual_lookup",
    "doc_types": [],
    "as_of_date": "2026-03-01",
    "temporal_mode": "current",
    "date_range": {"from": None, "to": None},
    "needs_documents": True,
    "needs_catalog": False,
    "search_terms": ["business", "permit", "fee"],
    "rewritten_query": "business permit fee",
}


def router_reply(**overrides: Any) -> str:
    """A router response, as JSON text."""
    return json.dumps({**ROUTER_DEFAULTS, **overrides})


def answer_reply(*claims: tuple[str, list[str]], unsupported_note: str | None = None) -> str:
    """An answer response, as JSON text. Each claim is ``(text, source labels)``."""
    return json.dumps(
        {
            "claims": [{"text": text, "sources": sources} for text, sources in claims],
            "unsupported_note": unsupported_note,
        }
    )
