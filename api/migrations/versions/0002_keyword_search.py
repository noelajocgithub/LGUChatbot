"""Phase 2 (§8.1): full-text search columns, GIN indexes, trigram fallback.

Revision ID: 0002
Revises: 0001
Create Date: 2026-08-05
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: `unaccent` is applied inside the generated column so the index and the query
#: agree on accent folding. It must be marked IMMUTABLE first — Postgres ships
#: it as STABLE, and a generated column will not accept a non-immutable
#: function. This is the standard workaround and is safe here: the `unaccent`
#: dictionary is fixed for the life of this database.
MAKE_UNACCENT_IMMUTABLE = """
CREATE OR REPLACE FUNCTION lgu_unaccent(text)
RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT AS
$$ SELECT public.unaccent('public.unaccent', $1) $$
"""


def upgrade() -> None:
    op.execute(MAKE_UNACCENT_IMMUTABLE)

    # -- generated tsvector columns ----------------------------------------- #
    #
    # Generated rather than trigger-maintained: the value cannot drift from the
    # text, and a re-index is impossible to forget. `chunks.text` is the only
    # input, so there is nothing to keep in sync.
    #
    # Two configurations because Postgres has no Filipino or Cebuano dictionary
    # (§8.1): `english` stems the English majority; `simple` matches Filipino
    # and Bisaya tokens exactly instead of mangling them.
    op.execute(
        "ALTER TABLE chunks "
        "DROP COLUMN IF EXISTS fts_en, "
        "ADD COLUMN fts_en tsvector "
        "GENERATED ALWAYS AS (to_tsvector('english', lgu_unaccent(text))) STORED"
    )
    op.execute(
        "ALTER TABLE chunks "
        "DROP COLUMN IF EXISTS fts_simple, "
        "ADD COLUMN fts_simple tsvector "
        "GENERATED ALWAYS AS (to_tsvector('simple', lgu_unaccent(text))) STORED"
    )

    op.execute("CREATE INDEX chunks_fts_en_gin ON chunks USING GIN (fts_en)")
    op.execute("CREATE INDEX chunks_fts_simple_gin ON chunks USING GIN (fts_simple)")

    # -- trigram fallback ---------------------------------------------------- #
    #
    # For when tsquery returns too few hits: LGU documents carry frequent typos
    # and inconsistent place-name spellings, and trigram similarity finds them
    # where lexeme matching cannot.
    op.execute(
        "CREATE INDEX chunks_text_trgm ON chunks USING GIN (lgu_unaccent(text) gin_trgm_ops)"
    )

    # Exact reference lookup is its own high-weight path (§8.1), so it gets its
    # own index rather than riding on the generic reference_no btree.
    op.execute(
        "CREATE INDEX documents_reference_no_trgm ON documents "
        "USING GIN (lgu_unaccent(coalesce(reference_no, '')) gin_trgm_ops)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS documents_reference_no_trgm")
    op.execute("DROP INDEX IF EXISTS chunks_text_trgm")
    op.execute("DROP INDEX IF EXISTS chunks_fts_simple_gin")
    op.execute("DROP INDEX IF EXISTS chunks_fts_en_gin")
    op.execute("ALTER TABLE chunks DROP COLUMN IF EXISTS fts_simple")
    op.execute("ALTER TABLE chunks DROP COLUMN IF EXISTS fts_en")
    # Restore the plain columns 0001 created, so a downgrade round-trips.
    op.execute("ALTER TABLE chunks ADD COLUMN fts_en tsvector")
    op.execute("ALTER TABLE chunks ADD COLUMN fts_simple tsvector")
    op.execute("DROP FUNCTION IF EXISTS lgu_unaccent(text)")
