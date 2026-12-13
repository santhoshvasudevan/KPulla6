#!/usr/bin/env bash
# Run #127 disposable PostgreSQL 16 → 17 initial-migration rehearsal tests.
# Uses owned disposable Docker Postgres only — never Compose kpulla6_postgres,
# never host .env / ambient libpq defaults for routing, never live Supabase.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT/backend"
exec .venv/bin/python -m pytest \
  tests/test_supabase_rehearsal_lib.py \
  tests/test_supabase_pg16_to_17_rehearsal.py \
  "$@"
