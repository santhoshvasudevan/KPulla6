"""#123 fix-2/fix-3: VITE_API_BASE_URL for make dev without leaking backend secrets.

fix-3: preserve absence when unset so frontend Vite dotenv is not masked.
"""

from __future__ import annotations

import os
import stat
import subprocess
import textwrap
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND = REPO_ROOT / "backend"
PYTHON = BACKEND / ".venv" / "bin" / "python3"
READER = REPO_ROOT / "scripts" / "read_vite_api_base_url.py"


def _base_env(**overrides) -> dict:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", str(REPO_ROOT)),
        "PYTHONPATH": str(BACKEND),
    }
    env.update(overrides)
    return env


def test_reader_process_override_wins_over_dotenv_file(tmp_path):
    dotenv = tmp_path / ".env"
    dotenv.write_text(
        "VITE_API_BASE_URL=http://from-file:5173\n"
        "DJANGO_SECRET_KEY=backend-secret-from-file\n"
        "POSTGRES_PASSWORD=db-secret-from-file\n"
    )
    env = _base_env(VITE_API_BASE_URL="http://from-process:5999")
    result = subprocess.run(
        [str(PYTHON), str(READER), "--dotenv", str(dotenv)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == "http://from-process:5999"
    assert "backend-secret" not in result.stdout
    assert "db-secret" not in result.stdout


def test_reader_fills_vite_from_dotenv_when_unset(tmp_path):
    dotenv = tmp_path / ".env"
    dotenv.write_text(
        "VITE_API_BASE_URL=http://custom-api.example:8000\n"
        "DJANGO_SECRET_KEY=backend-secret-from-file\n"
    )
    env = _base_env()
    env.pop("VITE_API_BASE_URL", None)
    result = subprocess.run(
        [str(PYTHON), str(READER), "--dotenv", str(dotenv)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == "http://custom-api.example:8000"
    assert "backend-secret" not in result.stdout


def test_reader_absent_when_unset_in_process_and_dotenv(tmp_path):
    dotenv = tmp_path / ".env"
    dotenv.write_text("DJANGO_SECRET_KEY=backend-secret-from-file\n")
    env = _base_env()
    env.pop("VITE_API_BASE_URL", None)
    result = subprocess.run(
        [str(PYTHON), str(READER), "--dotenv", str(dotenv)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 3
    assert result.stdout == ""


def test_reader_explicit_empty_root_value_is_present(tmp_path):
    dotenv = tmp_path / ".env"
    dotenv.write_text("VITE_API_BASE_URL=\n")
    env = _base_env()
    env.pop("VITE_API_BASE_URL", None)
    result = subprocess.run(
        [str(PYTHON), str(READER), "--dotenv", str(dotenv)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert result.stdout == ""


def test_make_dev_preserves_vite_absence_when_unset(tmp_path):
    """When root/process omit VITE_API_BASE_URL, npm must not receive an empty export."""
    if not PYTHON.exists():
        pytest.skip("backend venv required")

    dotenv = tmp_path / ".env"
    dotenv.write_text("DJANGO_SECRET_KEY=backend-secret-must-not-reach-npm\n")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    env_log = tmp_path / "npm_env.log"
    stub_python = bin_dir / "python3"
    stub_python.write_text(
        textwrap.dedent(
            f"""\
            #!/usr/bin/env bash
            set -euo pipefail
            for arg in "$@"; do
              if [[ "$$arg" == *read_vite_api_base_url.py ]]; then
                exec "{PYTHON}" "$@"
              fi
            done
            exit 0
            """
        ).replace("$$arg", "$arg")
    )
    stub_python.chmod(stub_python.stat().st_mode | stat.S_IXUSR)

    npm = bin_dir / "npm"
    npm.write_text(
        textwrap.dedent(
            f"""\
            #!/usr/bin/env bash
            set -euo pipefail
            env | sort > "{env_log}"
            echo "NPM_OK"
            """
        )
    )
    npm.chmod(npm.stat().st_mode | stat.S_IXUSR)

    backend = tmp_path / "backend"
    backend.mkdir()
    (backend / "manage.py").write_text("# stub\n")
    frontend = tmp_path / "frontend"
    frontend.mkdir()

    env = _base_env(
        PATH=f"{bin_dir}:{os.environ.get('PATH', '')}",
        KPULLA6_DOTENV_PATH=str(dotenv),
        KPULLA6_SUPPRESS_DB_TARGET_BANNER="1",
    )
    env.pop("VITE_API_BASE_URL", None)

    result = subprocess.run(
        [
            "make",
            "--no-print-directory",
            "-C",
            str(REPO_ROOT),
            "_dev_run",
            f"BACKEND_DIR={backend}",
            f"FRONTEND_DIR={frontend}",
            f"PYTHON={stub_python}",
            "BACKEND_PORT=18011",
            "DOCS_PORT=18013",
            "FRONTEND_PORT=15184",
        ],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert env_log.exists(), result.stdout + result.stderr
    dumped = env_log.read_text()
    assert "VITE_API_BASE_URL=" not in dumped
    assert "backend-secret-must-not-reach-npm" not in dumped


def test_make_dev_frontend_gets_vite_url_not_backend_secrets(tmp_path):
    """Operator-facing _dev_run: npm sees VITE_API_BASE_URL; secrets stay in dotenv only."""
    if not PYTHON.exists():
        pytest.skip("backend venv required")

    dotenv = tmp_path / ".env"
    dotenv.write_text(
        "VITE_API_BASE_URL=http://fixture-api.example:8111\n"
        "DJANGO_SECRET_KEY=backend-secret-must-not-reach-npm\n"
        "POSTGRES_PASSWORD=db-secret-must-not-reach-npm\n"
        "DATABASE_URL=postgres://u:db-secret-must-not-reach-npm@127.0.0.1:5432/db\n"
    )

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    env_log = tmp_path / "npm_env.log"
    stub_python = bin_dir / "python3"
    stub_python.write_text(
        textwrap.dedent(
            f"""\
            #!/usr/bin/env bash
            set -euo pipefail
            for arg in "$@"; do
              if [[ "$$arg" == *read_vite_api_base_url.py ]]; then
                exec "{PYTHON}" "$@"
              fi
            done
            exit 0
            """
        ).replace("$$arg", "$arg")
    )
    stub_python.chmod(stub_python.stat().st_mode | stat.S_IXUSR)

    npm = bin_dir / "npm"
    npm.write_text(
        textwrap.dedent(
            f"""\
            #!/usr/bin/env bash
            set -euo pipefail
            env | sort > "{env_log}"
            echo "NPM_OK"
            """
        )
    )
    npm.chmod(npm.stat().st_mode | stat.S_IXUSR)

    backend = tmp_path / "backend"
    backend.mkdir()
    (backend / "manage.py").write_text("# stub\n")
    frontend = tmp_path / "frontend"
    frontend.mkdir()

    env = _base_env(
        PATH=f"{bin_dir}:{os.environ.get('PATH', '')}",
        KPULLA6_DOTENV_PATH=str(dotenv),
        KPULLA6_SUPPRESS_DB_TARGET_BANNER="1",
    )
    env.pop("VITE_API_BASE_URL", None)
    env.pop("DJANGO_SECRET_KEY", None)
    env.pop("POSTGRES_PASSWORD", None)

    result = subprocess.run(
        [
            "make",
            "--no-print-directory",
            "-C",
            str(REPO_ROOT),
            "_dev_run",
            f"BACKEND_DIR={backend}",
            f"FRONTEND_DIR={frontend}",
            f"PYTHON={stub_python}",
            "BACKEND_PORT=18010",
            "DOCS_PORT=18012",
            "FRONTEND_PORT=15183",
        ],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "NPM_OK" in result.stdout or env_log.exists()
    assert env_log.exists(), result.stdout + result.stderr
    dumped = env_log.read_text()
    assert "VITE_API_BASE_URL=http://fixture-api.example:8111" in dumped
    assert "backend-secret-must-not-reach-npm" not in dumped
    assert "db-secret-must-not-reach-npm" not in dumped
    assert "DJANGO_SECRET_KEY=" not in dumped
    assert "POSTGRES_PASSWORD=" not in dumped
    assert "DATABASE_URL=" not in dumped
