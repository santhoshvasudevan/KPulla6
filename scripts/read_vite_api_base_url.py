#!/usr/bin/env python3
"""Resolve ``VITE_API_BASE_URL`` for Make frontend startup.

Uses the same dotenv precedence as Django: values already present in the
process environment win; the project ``.env`` only fills missing keys.
Prints only that one frontend setting (never backend secrets).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[1]


def resolve_vite_api_base_url(
    environ: dict[str, str] | None = None,
    *,
    dotenv_path: Path | None = None,
) -> str:
    env = dict(os.environ if environ is None else environ)
    path = dotenv_path
    if path is None:
        override = str(env.get("KPULLA6_DOTENV_PATH", "")).strip()
        path = Path(override) if override else REPO_ROOT / ".env"
    # load_dotenv does not override existing keys when override=False (default).
    if path.is_file():
        # Apply into a copy first so callers can pass synthetic environ.
        from dotenv import dotenv_values

        file_vals = dotenv_values(path) or {}
        for key, value in file_vals.items():
            if key and key not in env and value is not None:
                env[key] = value
    return str(env.get("VITE_API_BASE_URL", "") or "")


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    dotenv_path = None
    if argv and argv[0] == "--dotenv" and len(argv) >= 2:
        dotenv_path = Path(argv[1])
    value = resolve_vite_api_base_url(dotenv_path=dotenv_path)
    # Exact value only — no quotes, no other keys.
    sys.stdout.write(value)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
