#!/usr/bin/env bash
# Run #127 disposable PostgreSQL 16 → 17 initial-migration rehearsal tests.
# Uses owned disposable Docker Postgres only — never Compose kpulla6_postgres,
# never host .env / ambient libpq defaults for routing, never live Supabase.
#
# Fails loudly when docker, backend venv, or postgres:16/17 images are missing.
# Regular make test-backend skips this disposable suite when deps are absent.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT/backend"

if [[ ! -x .venv/bin/python ]]; then
  echo "error: backend/.venv missing — run make setup-backend with Python 3.11+" >&2
  exit 1
fi
if ! command -v docker >/dev/null 2>&1; then
  echo "error: docker is required for disposable 16→17 rehearsal" >&2
  exit 1
fi
for image in postgres:16 postgres:17; do
  if ! docker image inspect "$image" >/dev/null 2>&1; then
    echo "error: required image missing: $image (docker pull $image)" >&2
    exit 1
  fi
done

export KPULLA6_127_REQUIRE_DISPOSABLE=1
exec .venv/bin/python -m pytest \
  tests/test_supabase_rehearsal_lib.py \
  tests/test_supabase_pg16_to_17_rehearsal.py \
  "$@"
