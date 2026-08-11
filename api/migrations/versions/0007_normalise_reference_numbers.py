"""Reduce stored reference numbers to the number.

The extractor accepted whatever the model returned, and the model returns the
whole phrase as often as the number: "City Ordinance No. 6796-2022",
"CITY ORDINANCE NO. 6815-2023". Found by /qa in 2 of 6 live documents.

Rendered as ``Ordinance No. {reference_no}`` in the source block the model reads
and in the admin library, that produces "Ordinance No. City Ordinance No.
6796-2022" — a doubled prefix in every prompt and on the operator's screen.

The extractor now normalises on the way in; this repairs what is already
stored. Only rows that do not already hold a bare number are touched, and a row
whose value contains no ordinance number at all is left alone rather than
nulled — losing information here would be worse than leaving it untidy, and the
retriever's ``ilike`` fallback still matches it.

Revision ID: 0007
Revises: 0006
Create Date: 2026-08-11
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Mirrors ``app.core.corpus_checks.RE_ORDINANCE_NO``, pinned at this revision
#: so the migration keeps working when the application moves on.
RE_ORDINANCE_NO = re.compile(r"(?<![\d-])(\d{3,4}-\d{4})(?!\d)")


def upgrade() -> None:
    connection = op.get_bind()
    rows = connection.execute(
        sa.text(
            "SELECT id, reference_no FROM documents "
            "WHERE reference_no IS NOT NULL AND reference_no !~ '^[0-9]{3,4}-[0-9]{4}$'"
        )
    ).all()

    for document_id, reference_no in rows:
        match = RE_ORDINANCE_NO.search(reference_no or "")
        if not match:
            continue  # no number in there; leave it rather than lose it
        connection.execute(
            sa.text("UPDATE documents SET reference_no = :ref WHERE id = :id"),
            {"ref": match.group(1), "id": document_id},
        )


def downgrade() -> None:
    """Not reversible: the discarded prefix was never worth keeping, and there
    is no record of which rows carried one."""
