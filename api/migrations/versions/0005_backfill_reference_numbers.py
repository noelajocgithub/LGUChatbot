"""Recover the reference numbers the extractor never asked for.

22 of 30 documents in the live corpus had ``reference_no IS NULL`` while 18 of
them carried the number plainly in ``source_filename``
(``Ord._6815-2023-_Adopting_the_Meat_Inspection_Code.md``). The extractor only
consulted the filename when the model's output was *unparseable*, never when it
parsed cleanly and answered ``null`` — which is what actually happened.

That disabled a whole retriever. ``reference_no`` is what ``PgReferenceRetriever``
matches on, and it carries the highest fusion weight (1.5), so "what does
ordinance 6815-2023 cover" returned nothing while the document sat in the index.
It is also the only way an answer can name the ordinance it is quoting.

The extractor is fixed for future uploads; this repairs what is already stored.
Filenames are parsed with the same ``RE_ORDINANCE_NO`` the application uses, so
migration and runtime cannot disagree about what a reference number looks like.

Only rows where ``reference_no IS NULL`` are touched — an existing value is
never overwritten, whatever the filename says.

Revision ID: 0005
Revises: 0004
Create Date: 2026-08-07
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Mirrors ``app.core.corpus_checks.RE_ORDINANCE_NO``. Duplicated rather than
#: imported: a migration must keep working when the application code around it
#: moves on, and pinning the pattern at the revision that ran is the point.
RE_ORDINANCE_NO = re.compile(r"(?<![\d-])(\d{3,4}-\d{4})(?!\d)")


def upgrade() -> None:
    connection = op.get_bind()
    rows = connection.execute(
        sa.text(
            "SELECT id, source_filename FROM documents "
            "WHERE reference_no IS NULL AND source_filename IS NOT NULL"
        )
    ).all()

    for document_id, filename in rows:
        match = RE_ORDINANCE_NO.search(filename or "")
        if not match:
            continue
        connection.execute(
            sa.text("UPDATE documents SET reference_no = :ref WHERE id = :id"),
            {"ref": match.group(1), "id": document_id},
        )


def downgrade() -> None:
    """Deliberately not reversible.

    Undoing would mean nulling reference numbers that are simply *correct*, and
    there is no record of which rows this migration filled versus which were
    always populated. Losing a correct reference number is worse than leaving
    the backfill in place.
    """
