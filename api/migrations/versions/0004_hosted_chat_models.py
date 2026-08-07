"""Point the chat and router roles at OpenRouter (DECISIONS 2026-08-06-02).

``system_config`` is the authoritative store for model roles — ``config.py``
only supplies seeds, and the migration that seeded them ran long ago. So editing
``CHAT_MODEL`` there changes nothing for an existing database: the stored row
still says ``llama3.1:8b``, the container reads it, and every query 400s because
OpenRouter has no such model. This migration is what actually moves them.

Only rows still holding the superseded *local* names are rewritten. An operator
who has deliberately chosen something else keeps it — a data migration that
overwrites a considered choice is worse than one that does nothing.

``embed_model`` is untouched. OpenRouter serves no embedding models, bge-m3
stays on Ollama, and the 1024-dim vectors already indexed remain valid.

Revision ID: 0004
Revises: 0003
Create Date: 2026-08-06
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

HOSTED_MODEL = "deepseek/deepseek-v4-flash-0731"

#: What each role held before this change, from DECISIONS 2026-08-05-11 (chat)
#: and 2026-08-05-04 (router). Matching on these rather than replacing
#: unconditionally is what protects a deliberate operator choice.
SUPERSEDED = {"chat_model": "llama3.1:8b", "router_model": "llama3.2:1b"}


#: ``value`` is JSONB, so a bare string has to be cast. ``#>> '{}'`` extracts the
#: scalar as text, which keeps the comparison readable and avoids quoting the
#: literal on both sides.
_UPDATE = sa.text(
    "UPDATE system_config SET value = to_jsonb(CAST(:new AS text)), updated_at = now() "
    "WHERE key = :key AND value #>> '{}' = :expected"
)


def upgrade() -> None:
    connection = op.get_bind()
    for key, previous in SUPERSEDED.items():
        connection.execute(_UPDATE, {"new": HOSTED_MODEL, "key": key, "expected": previous})


def downgrade() -> None:
    connection = op.get_bind()
    for key, previous in SUPERSEDED.items():
        connection.execute(_UPDATE, {"new": previous, "key": key, "expected": HOSTED_MODEL})
