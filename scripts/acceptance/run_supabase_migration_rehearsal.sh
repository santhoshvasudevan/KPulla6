#!/usr/bin/env bash
# Run #124 synthetic Supabase migration rehearsal tests.
# Uses owned disposable Docker Postgres only — never Compose kpulla6_postgres,
# never host .env / ambient libpq defaults for routing, never live Supabase.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT/backend"
exec .venv/bin/python -m pytest \
  tests/test_supabase_rehearsal_lib.py \
  tests/test_supabase_migration_rehearsal.py \
  "$@"
