#!/usr/bin/env python3
"""Resolve ``VITE_API_BASE_URL`` for Make frontend startup.

Process environment wins over the project root ``.env``. Prints only that one
frontend setting (never backend secrets).

Exit codes for Make:
- 0: key is present (process or root dotenv), including an explicit empty value
- 3: key is absent — Make must not export it (preserve frontend Vite dotenv)
- other: error
"""

from __future__ import annotations

import sys
from pathlib import Path

from dotenv import dotenv_values

REPO_ROOT = Path(__file__).resolve().parents[1]


def resolve_vite_api_base_url(
    environ: dict[str, str] | None = None,
    *,
    dotenv_path: Path | None = None,
) -> tuple[bool, str]:
    """Return ``(present, value)``.

    ``present`` is True when the key exists in the process environment or in the
    root dotenv file (even when the value is empty). False means absence.
    """
    import os

    process = dict(os.environ if environ is None else environ)
    if "VITE_API_BASE_URL" in process:
        return True, str(process.get("VITE_API_BASE_URL") or "")

    path = dotenv_path
    if path is None:
        override = str(process.get("KPULLA6_DOTENV_PATH", "")).strip()
        path = Path(override) if override else REPO_ROOT / ".env"
    if path.is_file():
        file_vals = dotenv_values(path) or {}
        if "VITE_API_BASE_URL" in file_vals:
            raw = file_vals["VITE_API_BASE_URL"]
            return True, "" if raw is None else str(raw)
    return False, ""


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    dotenv_path = None
    if argv and argv[0] == "--dotenv" and len(argv) >= 2:
        dotenv_path = Path(argv[1])
    present, value = resolve_vite_api_base_url(dotenv_path=dotenv_path)
    if not present:
        return 3
    sys.stdout.write(value)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
