"""Phase 3 (§9.1): the service catalog — datasets, fields, rows.

Revision ID: 0003
Revises: 0002
Create Date: 2026-08-05
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "catalog_datasets",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("source_file", sa.Text(), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "imported_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        # Re-importing a corrected file deactivates the old dataset rather than
        # deleting it, so a bad import is reversible (GATE 3 item 6).
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.create_index("ix_catalog_datasets_active", "catalog_datasets", ["active"])

    op.create_table(
        "catalog_fields",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "dataset_id",
            sa.BigInteger(),
            sa.ForeignKey("catalog_datasets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("source_column", sa.Text(), nullable=False),
        sa.Column("field_key", sa.Text(), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("data_type", sa.Text(), nullable=False),
        sa.Column("semantic_role", sa.Text()),
        sa.Column("searchable", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("display_order", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "data_type IN ('text','number','date','boolean','money','list')",
            name="ck_catalog_fields_data_type",
        ),
        # field_key must be unique per dataset: two columns collapsing into one
        # would silently discard a column's values.
        sa.UniqueConstraint("dataset_id", "field_key", name="uq_catalog_fields_key"),
    )
    op.create_index("ix_catalog_fields_dataset", "catalog_fields", ["dataset_id"])

    op.create_table(
        "catalog_rows",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "dataset_id",
            sa.BigInteger(),
            sa.ForeignKey("catalog_datasets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("data", postgresql.JSONB(), nullable=False),
        sa.Column("search_text", sa.Text(), nullable=False),
        sa.Column("valid_from", sa.Date()),
        sa.Column("valid_until", sa.Date()),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )

    # §9.1 index set. `jsonb_path_ops` is smaller and faster than the default
    # for the containment queries the router's structured constraints produce.
    op.execute("CREATE INDEX catalog_rows_data_gin ON catalog_rows USING GIN (data jsonb_path_ops)")
    op.create_index("ix_catalog_rows_dataset", "catalog_rows", ["dataset_id"])
    op.create_index("ix_catalog_rows_active", "catalog_rows", ["active"])

    # `simple` only: a service catalogue is short labels and Filipino office
    # names, where exact token matching beats English stemming. `lgu_unaccent`
    # comes from migration 0002.
    op.execute(
        "ALTER TABLE catalog_rows "
        "ADD COLUMN fts_simple tsvector "
        "GENERATED ALWAYS AS (to_tsvector('simple', lgu_unaccent(search_text))) STORED"
    )
    op.execute("CREATE INDEX catalog_rows_fts_gin ON catalog_rows USING GIN (fts_simple)")
    op.execute(
        "CREATE INDEX catalog_rows_search_trgm ON catalog_rows "
        "USING GIN (lgu_unaccent(search_text) gin_trgm_ops)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS catalog_rows_search_trgm")
    op.execute("DROP INDEX IF EXISTS catalog_rows_fts_gin")
    op.execute("DROP INDEX IF EXISTS catalog_rows_data_gin")
    op.drop_table("catalog_rows")
    op.drop_table("catalog_fields")
    op.drop_table("catalog_datasets")
