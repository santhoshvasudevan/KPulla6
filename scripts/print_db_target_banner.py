#!/usr/bin/env python3
"""Print a credential-safe database target banner for Make / operator commands.

Loads the project ``.env`` the same way Django settings do, then resolves
``KPULLA6_DB_TARGET`` without connecting. Never prints passwords or URLs.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
sys.path.insert(0, str(BACKEND_DIR))

from dotenv import load_dotenv  # noqa: E402

from config.db_target import (  # noqa: E402
    DatabaseTargetError,
    format_target_banner,
    needs_local_docker,
    resolve_database_target,
)


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    load_dotenv(REPO_ROOT / ".env")
    try:
        target = resolve_database_target(os.environ)
    except DatabaseTargetError as exc:
        print(f"ERROR: database target configuration failed: {exc}", file=sys.stderr)
        return 2

    if argv and argv[0] == "--needs-local-docker":
        print("1" if needs_local_docker(target) else "0")
        return 0

    if argv and argv[0] == "--mode":
        print(target.mode)
        return 0

    print(format_target_banner(target))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
