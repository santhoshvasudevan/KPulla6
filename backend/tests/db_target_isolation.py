"""Test-only sandbox for DB-target subprocess probes.

Django settings and ``scripts/print_db_target_banner.py`` load ``.env`` from the
project root beside the imported code. That path is absolute, so a temporary
cwd does not hide a checkout ``.env``. These helpers copy the config package
and banner script into a disposable project that has no ``.env``. Production
loaders are unchanged and still read the real project-root file.
"""

from __future__ import annotations

import shutil
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent


def materialize_db_target_sandbox(tmp_path: Path) -> dict[str, Path]:
    root = tmp_path / "db-target-sandbox"
    backend = root / "backend"
    scripts = root / "scripts"
    backend.mkdir(parents=True)
    scripts.mkdir()
    shutil.copytree(BACKEND_DIR / "config", backend / "config")
    banner = scripts / "print_db_target_banner.py"
    shutil.copy(REPO_ROOT / "scripts" / "print_db_target_banner.py", banner)
    if (root / ".env").exists():
        raise RuntimeError("sandbox must not contain a .env file")
    return {"root": root, "backend": backend, "banner": banner}


def sandbox_pythonpath(sandbox_backend: Path) -> str:
    return f"{sandbox_backend}:{BACKEND_DIR}"
