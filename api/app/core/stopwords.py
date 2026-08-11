"""The one stopword list. Pure.

Both the router's fallback term extraction (§7.5) and tsquery building (§8.1)
drop the same words, and they must drop *the same* words: a term the router
keeps only to have the tsquery builder discard it is a term the trace claims
was searched for and was not.

Kept deliberately small — over-trimming costs recall, and the vector retriever
handles common words fine.
"""

from __future__ import annotations

STOPWORDS: frozenset[str] = frozenset(
    {
        "a",
        "about",
        "an",
        "and",
        "are",
        "at",
        "by",
        "can",
        "did",
        "do",
        "does",
        "for",
        "from",
        "how",
        "i",
        "in",
        "is",
        "it",
        "many",
        "me",
        "much",
        "my",
        "of",
        "on",
        "or",
        "please",
        "that",
        "the",
        "there",
        "this",
        "to",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "with",
        "you",
    }
)
