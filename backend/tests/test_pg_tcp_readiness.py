"""Regression: socket pg_isready lies during official image init; TCP SELECT 1 does not.

Holds the temporary initialization server open with a gated init script, proves
``docker exec pg_isready`` (no ``-h``) reports ready while published loopback TCP
cannot authenticate, then releases the gate and asserts
``wait_for_authenticated_select1`` succeeds only on the final server.

Owned disposable ``--rm`` tmpfs fixture only — never Compose ``kpulla6_postgres``.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCKER = shutil.which("docker")
sys.path.insert(0, str(REPO_ROOT / "scripts" / "acceptance"))

from pg_tcp_readiness import (  # noqa: E402
    PgTcpReadinessError,
    docker_exec_socket_pg_isready,
    wait_for_authenticated_select1,
)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _image_present(image: str) -> bool:
    probe = subprocess.run(
        [DOCKER, "image", "inspect", image],
        capture_output=True,
        text=True,
        check=False,
    )
    return probe.returncode == 0


@pytest.mark.skipif(not DOCKER, reason="docker required for disposable readiness proof")
def test_socket_pg_isready_lies_until_final_tcp_server() -> None:
    if not _image_present("postgres:16"):
        pytest.skip("postgres:16 image required")

    token = uuid.uuid4().hex[:8]
    name = f"kpulla6_129_ready_{token}"
    assert name != "kpulla6_postgres"
    user = f"kpulla6_129_u_{token}"
    password = f"Ready!{token}"
    db = f"kpulla6_129_db_{token}"
    port = _free_port()

    # Docker Desktop on macOS does not reliably expose host /tmp; keep mounts
    # under the worktree tmp/ directory (same pattern as TLS fixtures).
    work = REPO_ROOT / "tmp" / f"pg_tcp_ready_{token}"
    gate_dir = work / "gate"
    init_dir = work / "init"
    work.mkdir(parents=True, exist_ok=False)
    gate_dir.mkdir()
    init_dir.mkdir()
    hold = init_dir / "00-hold.sh"
    hold.write_text(
        "#!/bin/sh\n"
        "set -eu\n"
        "echo 'kpulla6-129: holding temporary init server'\n"
        "while [ ! -f /gate/release ]; do sleep 0.2; done\n"
        "echo 'kpulla6-129: releasing init'\n",
        encoding="utf-8",
    )
    os.chmod(hold, 0o755)

    run = subprocess.run(
        [
            DOCKER,
            "run",
            "-d",
            "--rm",
            "--name",
            name,
            "--tmpfs",
            "/var/lib/postgresql/data",
            "-e",
            f"POSTGRES_PASSWORD={password}",
            "-e",
            f"POSTGRES_USER={user}",
            "-e",
            f"POSTGRES_DB={db}",
            "-p",
            f"127.0.0.1:{port}:5432",
            "-v",
            f"{init_dir}:/docker-entrypoint-initdb.d:ro",
            "-v",
            f"{gate_dir}:/gate",
            "postgres:16",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if run.returncode != 0:
        shutil.rmtree(work, ignore_errors=True)
        pytest.skip(f"could not start disposable postgres: {run.stderr or run.stdout}")

    try:
        # Wait until the socket-only temporary server answers pg_isready.
        socket_ready_deadline = time.monotonic() + 45.0
        while time.monotonic() < socket_ready_deadline:
            if docker_exec_socket_pg_isready(
                docker=DOCKER, container=name, user=user, dbname=db
            ):
                break
            time.sleep(0.3)
        else:
            logs = subprocess.run(
                [DOCKER, "logs", name], capture_output=True, text=True, check=False
            )
            pytest.fail(
                "socket pg_isready never became ready during held init: "
                f"{(logs.stderr or logs.stdout)[-800:]}"
            )

        # Hold the race window: socket ready must persist while TCP fails.
        assert docker_exec_socket_pg_isready(
            docker=DOCKER, container=name, user=user, dbname=db
        )

        # Published TCP must still refuse / fail while init is held.
        with pytest.raises(PgTcpReadinessError):
            wait_for_authenticated_select1(
                host="127.0.0.1",
                port=port,
                user=user,
                password=password,
                dbname=db,
                timeout=2.5,
                connect_timeout=1.0,
                statement_timeout_ms=1000,
                sleep_s=0.25,
            )

        # Release the init gate; final server must accept TCP SELECT 1.
        (gate_dir / "release").write_text("go\n", encoding="utf-8")
        wait_for_authenticated_select1(
            host="127.0.0.1",
            port=port,
            user=user,
            password=password,
            dbname=db,
            timeout=60.0,
            connect_timeout=2.0,
            statement_timeout_ms=2000,
        )
    finally:
        subprocess.run(
            [DOCKER, "rm", "-f", name],
            capture_output=True,
            text=True,
            check=False,
        )
        shutil.rmtree(work, ignore_errors=True)
