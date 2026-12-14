#!/usr/bin/env bash
# Resolve KPULLA6_DB_TARGET, print a credential-safe banner, and optionally
# ensure local Docker Postgres is up only when the selected target needs it.
#
# Dotenv is loaded only via Python (load_dotenv), matching Django settings:
# existing process environment overrides win over values in ``.env``.
# Do not shell-source ``.env`` here — that would overwrite explicit overrides.
#
# Usage: scripts/with_db_target.sh [--ensure-local-db] -- <command...>
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PYTHON="${ROOT}/backend/.venv/bin/python3"
BANNER="${ROOT}/scripts/print_db_target_banner.py"

ENSURE_LOCAL=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --ensure-local-db)
      ENSURE_LOCAL=1
      shift
      ;;
    --)
      shift
      break
      ;;
    *)
      echo "Usage: $0 [--ensure-local-db] -- <command...>" >&2
      exit 64
      ;;
  esac
done

if [[ ! -x "$PYTHON" ]]; then
  echo "ERROR: backend venv missing; run make setup-backend first" >&2
  exit 1
fi

"$PYTHON" "$BANNER"
NEED_LOCAL="$("$PYTHON" "$BANNER" --needs-local-docker)"

if [[ "$ENSURE_LOCAL" -eq 1 ]]; then
  if [[ "$NEED_LOCAL" == "1" ]]; then
    (cd "$ROOT" && docker compose up -d postgres)
  else
    echo "Skipping local Docker Postgres (selected target does not use it)."
  fi
fi

if [[ $# -eq 0 ]]; then
  exit 0
fi

# Wrapper already printed the banner; avoid a duplicate from manage.py.
export KPULLA6_SUPPRESS_DB_TARGET_BANNER=1
exec "$@"
