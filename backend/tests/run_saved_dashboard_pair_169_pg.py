#!/usr/bin/env python3
"""Start a pinned disposable PostgreSQL harness and run #169 group savepoint tests."""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
PORT = 55478
USER = "kpulla6_168"
DATABASE = "kpulla6_168_refresh"
PASSWORD = secrets.token_urlsafe(18)
STAMP = uuid.uuid4().hex[:10]
CONTAINER = f"kpulla6_168_pg_{STAMP}"
EVIDENCE = Path(
    os.environ.get(
        "KPULLA6_169_PG_EVIDENCE",
        str(
            Path("/Users/santhosh/Documents/Projects/Ganesha/KPulla6")
            / ".orchestration"
            / "runs"
            / "kpulla6-169-fix-1"
            / "pg"
        ),
    )
)


def run(cmd, **kwargs):
    return subprocess.run(cmd, check=True, text=True, capture_output=True, **kwargs)


def main() -> int:
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    started = run(
        [
            "docker",
            "run",
            "-d",
            "--name",
            CONTAINER,
            "--tmpfs",
            "/var/lib/postgresql/data",
            "-e",
            f"POSTGRES_USER={USER}",
            "-e",
            f"POSTGRES_PASSWORD={PASSWORD}",
            "-e",
            f"POSTGRES_DB={DATABASE}",
            "-p",
            f"127.0.0.1:{PORT}:5432",
            "postgres:17",
        ]
    )
    container_id = started.stdout.strip()
    inspect = json.loads(run(["docker", "inspect", container_id]).stdout)[0]
    name = str(inspect.get("Name") or "").lstrip("/")
    if name != CONTAINER or not container_id:
        raise SystemExit("harness container identity mismatch")
    token = secrets.token_urlsafe(24)
    mounts = inspect.get("Mounts") or []
    binds = (inspect.get("HostConfig") or {}).get("Binds") or []
    tmpfs = (inspect.get("HostConfig") or {}).get("Tmpfs") or {}
    data_tmpfs = "/var/lib/postgresql/data" in tmpfs
    persistent = bool(binds) or any(
        mount.get("Type") in {"bind", "volume"} for mount in mounts
    )
    if not data_tmpfs or persistent:
        subprocess.run(["docker", "stop", container_id], check=False)
        subprocess.run(["docker", "rm", container_id], check=False)
        raise SystemExit("harness is not exact tmpfs without persistent mounts")
    harness = {
        "token": token,
        "container_id": container_id,
        "container_name": CONTAINER,
        "host": "127.0.0.1",
        "port": PORT,
        "database": DATABASE,
        "user": USER,
        "tmpfs": True,
        "persistent_mounts": False,
        "binds": [],
    }
    harness_path = EVIDENCE / "harness.json"
    harness_path.write_text(json.dumps(harness, indent=2) + "\n")
    try:
        for _ in range(40):
            probe = subprocess.run(
                ["docker", "exec", container_id, "pg_isready", "-U", USER, "-d", DATABASE],
                capture_output=True,
                text=True,
            )
            if probe.returncode == 0:
                break
            time.sleep(0.5)
        else:
            raise SystemExit("disposable postgres did not become ready")
        env = os.environ.copy()
        env.pop("DJANGO_TEST_USE_SQLITE", None)
        env["DJANGO_TEST_USE_SQLITE"] = "0"
        env["KPULLA6_SAVED_DASHBOARD_PAIR"] = "1"
        env["KPULLA6_SAVED_PAIR_PG_HARNESS_FILE"] = str(harness_path)
        env["KPULLA6_SAVED_PAIR_PG_TOKEN"] = token
        env["DATABASE_URL"] = (
            f"postgres://{USER}:{PASSWORD}@127.0.0.1:{PORT}/{DATABASE}"
        )
        env["KPULLA6_DB_TARGET"] = ""
        migrate = subprocess.run(
            [str(BACKEND / ".venv/bin/python"), "manage.py", "migrate", "--noinput"],
            cwd=BACKEND,
            env=env,
            text=True,
            capture_output=True,
        )
        (EVIDENCE / "migrate.log").write_text(migrate.stdout + migrate.stderr)
        if migrate.returncode != 0:
            raise SystemExit(f"migrate failed: {migrate.returncode}")
        pytest_run = subprocess.run(
            [
                str(BACKEND / ".venv/bin/python"),
                "-m",
                "pytest",
                "-q",
                "tests/test_saved_dashboard_pair_168_pg.py",
                "tests/test_saved_dashboard_pair_169_pg.py",
            ],
            cwd=BACKEND,
            env=env,
            text=True,
            capture_output=True,
        )
        (EVIDENCE / "pytest.log").write_text(pytest_run.stdout + pytest_run.stderr)
        public = {
            "container_name": CONTAINER,
            "host": "127.0.0.1",
            "port": PORT,
            "database": DATABASE,
            "user": USER,
            "tmpfs": True,
            "pytest_exit": pytest_run.returncode,
            "pytest_summary": pytest_run.stdout.strip().splitlines()[-1:],
        }
        (EVIDENCE / "result.json").write_text(json.dumps(public, indent=2) + "\n")
        sys.stdout.write(pytest_run.stdout)
        sys.stderr.write(pytest_run.stderr)
        return pytest_run.returncode
    finally:
        inspected = subprocess.run(
            ["docker", "inspect", "-f", "{{.Name}}", container_id],
            capture_output=True,
            text=True,
        )
        if inspected.returncode == 0 and inspected.stdout.strip().lstrip("/") == CONTAINER:
            subprocess.run(["docker", "stop", container_id], check=False)
            subprocess.run(["docker", "rm", container_id], check=False)


if __name__ == "__main__":
    raise SystemExit(main())
