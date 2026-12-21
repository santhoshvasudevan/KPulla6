"""Operator command target agreement (#123).

Seams: scripts/print_db_target_banner.py and scripts/with_db_target.sh under
synthetic environ. Stub providers — no live market-data or real DB writes.
"""

from __future__ import annotations

import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from db_target_isolation import materialize_db_target_sandbox

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND = REPO_ROOT / "backend"
PYTHON = BACKEND / ".venv" / "bin" / "python3"
BANNER = REPO_ROOT / "scripts" / "print_db_target_banner.py"
WRAPPER = REPO_ROOT / "scripts" / "with_db_target.sh"


def _env(base: dict | None = None, **overrides) -> dict:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", str(REPO_ROOT)),
        "PYTHONPATH": str(BACKEND),
    }
    if base:
        env.update(base)
    env.update(overrides)
    # Prevent accidental inheritance of live selector/secrets from the agent shell.
    for key in list(env):
        if key.startswith("KPULLA6_") or key in {
            "DATABASE_URL",
            "POSTGRES_DB",
            "POSTGRES_USER",
            "POSTGRES_PASSWORD",
            "POSTGRES_HOST",
            "POSTGRES_PORT",
            "DJANGO_TEST_USE_SQLITE",
        }:
            if key not in overrides and (not base or key not in base):
                env.pop(key, None)
    return env


@pytest.fixture(autouse=True)
def _require_venv():
    if not PYTHON.exists():
        pytest.skip("backend venv required")


@pytest.fixture
def ca_file(tmp_path: Path) -> Path:
    path = tmp_path / "synthetic-ca.crt"
    path.write_text("-----BEGIN CERTIFICATE-----\nMIIBcmd\n-----END CERTIFICATE-----\n")
    return path


def test_banner_script_local_is_credential_safe():
    env = _env(
        KPULLA6_DB_TARGET="local",
        KPULLA6_LOCAL_DB_NAME="cmd_local_db",
        KPULLA6_LOCAL_DB_USER="cmd_user",
        KPULLA6_LOCAL_DB_PASSWORD="cmd-secret-password",
        KPULLA6_LOCAL_DB_HOST="127.0.0.1",
        KPULLA6_LOCAL_DB_PORT="5432",
    )
    result = subprocess.run(
        [str(PYTHON), str(BANNER)],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "mode: local" in result.stdout
    assert "host: 127.0.0.1" in result.stdout
    assert "cmd-secret-password" not in result.stdout
    assert "postgres://" not in result.stdout


def test_banner_script_supabase_reports_verify_full(ca_file):
    env = _env(
        KPULLA6_DB_TARGET="supabase",
        KPULLA6_SUPABASE_DB_NAME="postgres",
        KPULLA6_SUPABASE_DB_USER="runtime",
        KPULLA6_SUPABASE_DB_PASSWORD="cloud-secret",
        KPULLA6_SUPABASE_DB_HOST="db.project.supabase.co",
        KPULLA6_SUPABASE_DB_PORT="5432",
        KPULLA6_SUPABASE_SSL_ROOT_CERT=str(ca_file),
    )
    result = subprocess.run(
        [str(PYTHON), str(BANNER)],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "mode: supabase" in result.stdout
    assert "sslmode: verify-full" in result.stdout
    assert "gssencmode: disable" in result.stdout
    assert "cloud-secret" not in result.stdout


def test_banner_script_fails_closed_on_incomplete_supabase(tmp_path):
    sandbox = materialize_db_target_sandbox(tmp_path)
    env = _env(KPULLA6_DB_TARGET="supabase")
    result = subprocess.run(
        [str(PYTHON), str(sandbox["banner"])],
        cwd=str(sandbox["root"]),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2
    assert "supabase" in result.stderr.lower()
    assert "postgres://" not in result.stderr


def test_needs_local_docker_flags():
    local = subprocess.run(
        [str(PYTHON), str(BANNER), "--needs-local-docker"],
        cwd=str(REPO_ROOT),
        env=_env(
            KPULLA6_DB_TARGET="local",
            KPULLA6_LOCAL_DB_NAME="db",
            KPULLA6_LOCAL_DB_USER="u",
            KPULLA6_LOCAL_DB_PASSWORD="p",
            KPULLA6_LOCAL_DB_HOST="127.0.0.1",
            KPULLA6_LOCAL_DB_PORT="5432",
        ),
        capture_output=True,
        text=True,
        check=True,
    )
    assert local.stdout.strip() == "1"

def test_needs_local_docker_cloud(ca_file):
    cloud = subprocess.run(
        [str(PYTHON), str(BANNER), "--needs-local-docker"],
        cwd=str(REPO_ROOT),
        env=_env(
            KPULLA6_DB_TARGET="supabase",
            KPULLA6_SUPABASE_DB_NAME="postgres",
            KPULLA6_SUPABASE_DB_USER="runtime",
            KPULLA6_SUPABASE_DB_PASSWORD="cloud-secret",
            KPULLA6_SUPABASE_DB_HOST="db.project.supabase.co",
            KPULLA6_SUPABASE_DB_PORT="5432",
            KPULLA6_SUPABASE_SSL_ROOT_CERT=str(ca_file),
        ),
        capture_output=True,
        text=True,
        check=True,
    )
    assert cloud.stdout.strip() == "0"


def test_wrapper_skips_local_docker_for_supabase_and_runs_command(tmp_path, ca_file):
    if not WRAPPER.exists():
        pytest.skip("wrapper script missing")
    WRAPPER.chmod(WRAPPER.stat().st_mode | stat.S_IXUSR)

    marker = tmp_path / "ran.txt"
    probe = tmp_path / "probe.sh"
    probe.write_text(
        "#!/usr/bin/env bash\n"
        f'echo "command-ran" > "{marker}"\n'
        'echo "PROBE_OK"\n'
    )
    probe.chmod(probe.stat().st_mode | stat.S_IXUSR)

    # Stub docker so a mistaken local start would be visible without touching
    # the real Compose postgres service.
    stub_docker = tmp_path / "docker"
    stub_docker.write_text(
        "#!/usr/bin/env bash\n"
        f'echo "UNEXPECTED_DOCKER $*" > "{tmp_path / "docker.log"}"\n'
        "exit 99\n"
    )
    stub_docker.chmod(stub_docker.stat().st_mode | stat.S_IXUSR)

    env = _env(
        PATH=f"{tmp_path}:{os.environ.get('PATH', '')}",
        KPULLA6_DB_TARGET="supabase",
        KPULLA6_SUPABASE_DB_NAME="postgres",
        KPULLA6_SUPABASE_DB_USER="runtime",
        KPULLA6_SUPABASE_DB_PASSWORD="cloud-secret",
        KPULLA6_SUPABASE_DB_HOST="db.project.supabase.co",
        KPULLA6_SUPABASE_DB_PORT="5432",
        KPULLA6_SUPABASE_SSL_ROOT_CERT=str(ca_file),
    )
    result = subprocess.run(
        [str(WRAPPER), "--ensure-local-db", "--", str(probe)],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "mode: supabase" in result.stdout
    assert "Skipping local Docker Postgres" in result.stdout
    assert "PROBE_OK" in result.stdout
    assert marker.exists()
    assert not (tmp_path / "docker.log").exists()


def test_wrapper_would_start_local_docker_for_local_target(tmp_path):
    WRAPPER.chmod(WRAPPER.stat().st_mode | stat.S_IXUSR)
    stub_docker = tmp_path / "docker"
    compose_log = tmp_path / "compose.log"
    stub_docker.write_text(
        "#!/usr/bin/env bash\n"
        f'echo "$*" >> "{compose_log}"\n'
        "exit 0\n"
    )
    stub_docker.chmod(stub_docker.stat().st_mode | stat.S_IXUSR)

    probe = tmp_path / "probe.sh"
    probe.write_text("#!/usr/bin/env bash\necho LOCAL_OK\n")
    probe.chmod(probe.stat().st_mode | stat.S_IXUSR)

    env = _env(
        PATH=f"{tmp_path}:{os.environ.get('PATH', '')}",
        KPULLA6_DB_TARGET="local",
        KPULLA6_LOCAL_DB_NAME="local_db",
        KPULLA6_LOCAL_DB_USER="local_user",
        KPULLA6_LOCAL_DB_PASSWORD="local-secret",
        KPULLA6_LOCAL_DB_HOST="127.0.0.1",
        KPULLA6_LOCAL_DB_PORT="5432",
    )
    result = subprocess.run(
        [str(WRAPPER), "--ensure-local-db", "--", str(probe)],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "mode: local" in result.stdout
    assert "LOCAL_OK" in result.stdout
    assert compose_log.exists()
    logged = compose_log.read_text()
    assert "compose" in logged
    assert "postgres" in logged
