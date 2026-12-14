#!/usr/bin/env bash
# Run #127 disposable PostgreSQL 17→17 prepare/replace recovery tests.
# Also runs same-major unit gates and focused PG16 lib regressions.
# Fails loudly when docker, backend venv, or postgres:16/17 images are missing.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT/backend"

if ! command -v docker >/dev/null 2>&1; then
  echo "error: docker is required for disposable PG17 recovery rehearsal" >&2
  exit 1
fi
if [[ ! -x .venv/bin/python3 ]]; then
  echo "error: backend/.venv/bin/python3 is required" >&2
  exit 1
fi
for image in postgres:16 postgres:17; do
  if ! docker image inspect "$image" >/dev/null 2>&1; then
    echo "error: required image missing: $image (docker pull $image)" >&2
    exit 1
  fi
done

export KPULLA6_127_REQUIRE_DISPOSABLE=1
export DJANGO_TEST_USE_SQLITE=1

exec .venv/bin/python -m pytest \
  tests/test_supabase_rehearsal_lib.py \
  tests/test_supabase_backup_prepare_lib.py \
  tests/test_supabase_backup_replace_lib.py \
  tests/test_supabase_pg17_recovery.py \
  "$@"
