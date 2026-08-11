"""Persist the item counts an ingest already computes.

The embedding loop has always known both numbers — it derives progress from
``(start + len(batch)) / len(chunks)`` — but only the derived float was stored.
A percentage tells an operator that something is happening; "370 / 598 chunks
embedded" tells them how much is left and whether it is moving.

Two plain integers rather than a JSON blob: they are read on every poll while a
job runs, and the admin panel renders them directly.

Revision ID: 0006
Revises: 0005
Create Date: 2026-08-09
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("ingest_jobs", sa.Column("items_done", sa.Integer(), nullable=True))
    op.add_column("ingest_jobs", sa.Column("items_total", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("ingest_jobs", "items_total")
    op.drop_column("ingest_jobs", "items_done")
