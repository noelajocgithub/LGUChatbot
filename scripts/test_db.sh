#!/usr/bin/env bash
# Create the disposable test database on Homebrew Postgres. Idempotent (§5.3).
#
# The dev database lgu_kb is NEVER touched by this script — §0 rule 6.
set -euo pipefail

DB="${1:-lgu_kb_test}"

if [ "$DB" = "lgu_kb" ]; then
  echo "refusing to operate on the development database" >&2
  exit 1
fi

if ! pg_isready -q; then
  echo "Postgres is not accepting connections. Start it with:" >&2
  echo "  brew services start postgresql@16" >&2
  exit 1
fi

if psql -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='$DB'" | grep -q 1; then
  echo "database $DB already exists"
else
  createdb "$DB"
  echo "created database $DB"
fi

for ext in vector pg_trgm unaccent; do
  psql -d "$DB" -qc "CREATE EXTENSION IF NOT EXISTS $ext" >/dev/null
done
echo "extensions ready: $(psql -d "$DB" -tAc "SELECT string_agg(extname||' '||extversion, ', ' ORDER BY extname) FROM pg_extension WHERE extname IN ('vector','pg_trgm','unaccent')")"
