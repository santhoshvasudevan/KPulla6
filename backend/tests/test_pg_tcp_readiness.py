"""Regression: socket pg_isready lies during official image init; TCP SELECT 1 does not.

Also pins owned loopback ``hostaddr`` so ambient ``PGHOSTADDR`` cannot redirect
the authenticated probe away from the disposable published port.

Owned disposable ``--rm`` tmpfs fixtures only — never Compose ``kpulla6_postgres``.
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
    build_owned_loopback_connect_kwargs,
    docker_exec_socket_pg_isready,
    resolve_owned_loopback_route,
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


def test_resolve_owned_loopback_route_plain_and_tls_alias() -> None:
    assert resolve_owned_loopback_route(host="127.0.0.1") == ("127.0.0.1", "127.0.0.1")
    assert resolve_owned_loopback_route(host="localhost") == ("127.0.0.1", "127.0.0.1")
    assert resolve_owned_loopback_route(
        host="db.kpulla6-129.test", hostaddr="127.0.0.1"
    ) == ("db.kpulla6-129.test", "127.0.0.1")
    with pytest.raises(PgTcpReadinessError, match="hostaddr"):
        resolve_owned_loopback_route(host="db.kpulla6-129.test")
    with pytest.raises(PgTcpReadinessError, match="non-loopback"):
        resolve_owned_loopback_route(host="8.8.8.8")
    with pytest.raises(PgTcpReadinessError, match="loopback"):
        resolve_owned_loopback_route(host="db.kpulla6-129.test", hostaddr="8.8.8.8")


def test_build_kwargs_pins_hostaddr_ssl_and_gss(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PGHOSTADDR", "127.0.0.2")
    monkeypatch.setenv("PGSSLMODE", "require")
    monkeypatch.setenv("PGGSSENCMODE", "prefer")
    kwargs = build_owned_loopback_connect_kwargs(
        host="127.0.0.1",
        port=15432,
        user="u",
        password="p",
        dbname="d",
    )
    assert kwargs["host"] == "127.0.0.1"
    assert kwargs["hostaddr"] == "127.0.0.1"
    assert kwargs["sslmode"] == "disable"
    assert kwargs["gssencmode"] == "disable"

    tls = build_owned_loopback_connect_kwargs(
        host="db.kpulla6-129.test",
        hostaddr="127.0.0.1",
        port=15432,
        user="u",
        password="p",
        dbname="d",
        sslmode="verify-full",
        sslrootcert="/tmp/ca.crt",
    )
    assert tls["host"] == "db.kpulla6-129.test"
    assert tls["hostaddr"] == "127.0.0.1"
    assert tls["sslmode"] == "verify-full"
    assert tls["sslrootcert"] == "/tmp/ca.crt"
    assert tls["gssencmode"] == "disable"


def test_wait_passes_pinned_kwargs_to_psycopg(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PGHOSTADDR", "127.0.0.2")
    seen: dict = {}

    class _Conn:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql):
            class _Cur:
                def fetchone(self_inner):
                    return (1,)

            return _Cur()

    def _fake_connect(**kwargs):
        seen.update(kwargs)
        return _Conn()

    monkeypatch.setattr("psycopg.connect", _fake_connect)
    wait_for_authenticated_select1(
        host="127.0.0.1",
        port=5432,
        user="u",
        password="secret-should-not-leak",
        dbname="d",
        timeout=1.0,
    )
    assert seen["hostaddr"] == "127.0.0.1"
    assert seen["sslmode"] == "disable"
    assert seen["gssencmode"] == "disable"
    assert "127.0.0.2" not in str(seen.get("hostaddr"))


def test_permanent_failure_diagnostics_omit_raw_driver_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Boom(Exception):
        sqlstate = "28P01"

        def __str__(self) -> str:
            return 'connection failed: password=super-secret host=db.evil'

    def _boom(**kwargs):
        raise Boom()

    monkeypatch.setattr("psycopg.connect", _boom)
    with pytest.raises(PgTcpReadinessError) as raised:
        wait_for_authenticated_select1(
            host="127.0.0.1",
            port=5432,
            user="u",
            password="p",
            dbname="d",
            timeout=0.5,
        )
    msg = str(raised.value)
    assert "super-secret" not in msg
    assert "password=" not in msg
    assert "db.evil" not in msg
    assert raised.value.__cause__ is None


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


@pytest.mark.skipif(not DOCKER, reason="docker required for disposable readiness proof")
def test_poisoned_pghostaddr_stays_on_owned_loopback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ambient PGHOSTADDR to another loopback must not hijack owned publish route."""
    if not _image_present("postgres:16"):
        pytest.skip("postgres:16 image required")

    token = uuid.uuid4().hex[:8]
    name = f"kpulla6_129_poison_{token}"
    assert name != "kpulla6_postgres"
    user = f"kpulla6_129_u_{token}"
    password = f"Poison!{token}"
    db = f"kpulla6_129_db_{token}"
    port = _free_port()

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
            "postgres:16",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if run.returncode != 0:
        pytest.skip(f"could not start disposable postgres: {run.stderr or run.stdout}")

    # Poison ambient routing toward another loopback that is not the owned publish.
    # No database listens there; without hostaddr pinning the probe would fail/misroute.
    monkeypatch.setenv("PGHOSTADDR", "127.0.0.2")
    monkeypatch.setenv("PGSSLMODE", "require")
    monkeypatch.setenv("PGGSSENCMODE", "prefer")

    seen_addrs: list[str] = []
    real_connect = __import__("psycopg").connect

    def _tracking_connect(**kwargs):
        seen_addrs.append(str(kwargs.get("hostaddr")))
        assert kwargs.get("hostaddr") == "127.0.0.1"
        assert kwargs.get("sslmode") == "disable"
        assert kwargs.get("gssencmode") == "disable"
        return real_connect(**kwargs)

    monkeypatch.setattr("psycopg.connect", _tracking_connect)

    try:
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
        assert seen_addrs
        assert all(addr == "127.0.0.1" for addr in seen_addrs)
        assert "127.0.0.2" not in seen_addrs
    finally:
        subprocess.run(
            [DOCKER, "rm", "-f", name],
            capture_output=True,
            text=True,
            check=False,
        )
