#!/usr/bin/env python3
"""Test-only launcher for disposable replace CLIs.

Runs only this checkout's ``scripts/supabase_backup_replace.py``, and only
after explicit disposable harness identity is present and the production
command's existing destination validation proves an owned tmpfs
``kpulla6_126_*`` target. The process-table filter is installed only after
those checks. Missing or conflicting inputs refuse before the CLI starts.
Production operators still invoke the replace script directly. A runserver
started after a successful launcher start remains visible to the unchanged
guard.
"""

from __future__ import annotations

import importlib.util
import os
import runpy
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
BACKEND = HERE.parents[1]
REPO_ROOT = HERE.parents[2]
VENV_PYTHON = BACKEND / ".venv" / "bin" / "python3"
REPLACE_SCRIPT = (REPO_ROOT / "scripts" / "supabase_backup_replace.py").resolve()
HARNESS_PREFIX = "kpulla6_126_"
FORBIDDEN_COMPOSE = "kpulla6_postgres"


def _reexec_venv() -> None:
    if not VENV_PYTHON.exists():
        return
    # Compare the active environment, not the resolved interpreter binary.
    # A POSIX venv python3 often symlinks to the same base executable that
    # `/usr/bin/env python3` starts, so a binary comparison can skip re-exec.
    if Path(sys.prefix).resolve() == (BACKEND / ".venv").resolve():
        return
    os.execv(str(VENV_PYTHON), [str(VENV_PYTHON), str(HERE), *sys.argv[1:]])


def _refuse(message: str) -> None:
    print(f"test launcher refused: {message}", file=sys.stderr)
    raise SystemExit(2)


def _require_checkout_replace_script(script: Path) -> None:
    try:
        resolved = script.resolve()
    except OSError:
        _refuse("replace script path could not be resolved")
    if resolved != REPLACE_SCRIPT:
        _refuse("only this checkout's scripts/supabase_backup_replace.py may run")
    if not resolved.is_file():
        _refuse("checkout replace script is missing")


def _require_disposable_harness_identity() -> None:
    env = os.environ
    if str(env.get("KPULLA6_SUPABASE_REPLACE_HARNESS", "")).strip() != "1":
        _refuse("KPULLA6_SUPABASE_REPLACE_HARNESS=1 is required")
    name = str(env.get("KPULLA6_SUPABASE_REPLACE_CONTAINER_NAME", "")).strip()
    cid = str(env.get("KPULLA6_SUPABASE_REPLACE_CONTAINER_ID", "")).strip()
    db = str(env.get("KPULLA6_SUPABASE_REPLACE_DB_NAME", "")).strip()
    user = str(env.get("KPULLA6_SUPABASE_REPLACE_DB_USER", "")).strip()
    host = str(env.get("KPULLA6_SUPABASE_REPLACE_DB_HOST", "")).strip()
    port = str(env.get("KPULLA6_SUPABASE_REPLACE_DB_PORT", "")).strip()
    volume = str(env.get("KPULLA6_SUPABASE_REPLACE_VOLUME", "")).strip()
    if not name.startswith(HARNESS_PREFIX):
        _refuse("disposable container name must be kpulla6_126_*")
    if FORBIDDEN_COMPOSE in name:
        _refuse("Compose destination is not allowed")
    if not cid:
        _refuse("disposable container id is required")
    if not db.startswith(HARNESS_PREFIX) or not user.startswith(HARNESS_PREFIX):
        _refuse("disposable database and owner must be kpulla6_126_*")
    if host not in {"127.0.0.1", "localhost"}:
        _refuse("harness host must be loopback")
    try:
        port_num = int(port)
    except ValueError:
        _refuse("harness port must be a valid integer")
    if not (1 <= port_num <= 65535):
        _refuse("harness port is out of range")
    if volume != "tmpfs":
        _refuse("harness volume must be tmpfs")


def _prove_owned_tmpfs_destination() -> None:
    """Use the production command's existing harness destination checks."""
    spec = importlib.util.spec_from_file_location(
        "kpulla6_checkout_supabase_backup_replace",
        REPLACE_SCRIPT,
    )
    if spec is None or spec.loader is None:
        _refuse("checkout replace script could not be loaded for destination proof")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    try:
        dest, _password = module.resolve_local_fallback_destination(os.environ)
    except Exception as exc:
        _refuse(f"disposable destination proof failed: {exc}")
    if not getattr(dest, "harness_owned", False):
        _refuse("destination is not an owned harness")
    if getattr(dest, "pgdata_kind", "") != "tmpfs":
        _refuse("destination PGDATA is not tmpfs")
    if not str(getattr(dest, "container_name", "")).startswith(HARNESS_PREFIX):
        _refuse("proven destination is not kpulla6_126_*")
    if FORBIDDEN_COMPOSE in str(getattr(dest, "container_name", "")):
        _refuse("proven destination is the Compose container")


def main() -> None:
    _reexec_venv()
    if len(sys.argv) < 2:
        _refuse("usage: replace_runserver_isolation_launcher.py REPLACE_SCRIPT [args...]")
    script = Path(sys.argv[1])
    _require_checkout_replace_script(script)
    _require_disposable_harness_identity()
    _prove_owned_tmpfs_destination()

    sys.path.insert(0, str(HERE.parent))
    from replace_runserver_isolation import install_preexisting_runserver_filter

    install_preexisting_runserver_filter()
    sys.argv = [str(REPLACE_SCRIPT), *sys.argv[2:]]
    runpy.run_path(str(REPLACE_SCRIPT), run_name="__main__")


if __name__ == "__main__":
    main()
