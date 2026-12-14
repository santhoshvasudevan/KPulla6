"""Driver-effective TLS verification for Supabase-mode connections (#123).

Uses a disposable loopback PostgreSQL container with a synthetic CA/server
certificate. Never touches Compose service ``postgres`` / ``kpulla6_postgres``.

Cert material for Docker volume mounts lives under the worktree ``tmp/`` directory
because Docker Desktop on macOS does not reliably expose host ``/tmp`` mounts.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import time
import uuid
from pathlib import Path

import sys

import psycopg
import pytest

from config.db_target import resolve_database_target

DOCKER = shutil.which("docker")
OPENSSL = shutil.which("openssl")
REPO_ROOT = Path(__file__).resolve().parents[2]

sys.path.insert(0, str(REPO_ROOT / "scripts" / "acceptance"))
from pg_tcp_readiness import wait_for_authenticated_select1  # noqa: E402


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _run(cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, check=True, capture_output=True, text=True, **kwargs)


@pytest.fixture(scope="module")
def tls_postgres():
    if not DOCKER or not OPENSSL:
        pytest.skip("docker and openssl are required for disposable TLS fixtures")

    root = REPO_ROOT / "tmp" / f"tls_fixture_{uuid.uuid4().hex[:10]}"
    certs_ro = root / "certs-ro"
    root.mkdir(parents=True, exist_ok=False)
    certs_ro.mkdir()
    ca_key = root / "ca.key"
    ca_crt = root / "ca.crt"
    server_key = root / "server.key"
    server_csr = root / "server.csr"
    server_crt = root / "server.crt"
    wrong_ca_key = root / "wrong-ca.key"
    wrong_ca_crt = root / "wrong-ca.crt"

    hostname = "db.kpulla6-tls.test"
    try:
        _run(
            [
                OPENSSL,
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-keyout",
                str(ca_key),
                "-out",
                str(ca_crt),
                "-days",
                "1",
                "-subj",
                "/CN=KPulla6 TLS Test CA",
            ]
        )
        _run(
            [
                OPENSSL,
                "req",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-keyout",
                str(server_key),
                "-out",
                str(server_csr),
                "-subj",
                f"/CN={hostname}",
            ]
        )
        _run(
            [
                OPENSSL,
                "x509",
                "-req",
                "-in",
                str(server_csr),
                "-CA",
                str(ca_crt),
                "-CAkey",
                str(ca_key),
                "-CAcreateserial",
                "-out",
                str(server_crt),
                "-days",
                "1",
            ]
        )
        _run(
            [
                OPENSSL,
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-keyout",
                str(wrong_ca_key),
                "-out",
                str(wrong_ca_crt),
                "-days",
                "1",
                "-subj",
                "/CN=KPulla6 Wrong CA",
            ]
        )

        shutil.copy(server_crt, certs_ro / "server.crt")
        shutil.copy(server_key, certs_ro / "server.key")
        os.chmod(certs_ro / "server.key", 0o644)

        port = _free_port()
        name = f"kpulla6_tls_{uuid.uuid4().hex[:10]}"
        password = f"tls_{uuid.uuid4().hex}"
        assert name.startswith("kpulla6_tls_")
        assert name != "kpulla6_postgres"

        entrypoint = (
            "cp /certs-ro/server.crt /var/lib/postgresql/server.crt && "
            "cp /certs-ro/server.key /var/lib/postgresql/server.key && "
            "chown postgres:postgres /var/lib/postgresql/server.crt "
            "/var/lib/postgresql/server.key && "
            "chmod 600 /var/lib/postgresql/server.key && "
            "chmod 644 /var/lib/postgresql/server.crt && "
            "exec /usr/local/bin/docker-entrypoint.sh postgres "
            "-c ssl=on "
            "-c ssl_cert_file=/var/lib/postgresql/server.crt "
            "-c ssl_key_file=/var/lib/postgresql/server.key"
        )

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
                "POSTGRES_USER=tls_user",
                "-e",
                "POSTGRES_DB=tls_db",
                "-p",
                f"127.0.0.1:{port}:5432",
                "-v",
                f"{certs_ro}:/certs-ro:ro",
                "--entrypoint",
                "bash",
                "postgres:16",
                "-c",
                entrypoint,
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if run.returncode != 0:
            pytest.skip(f"could not start disposable TLS postgres: {run.stderr}")

        try:
            try:
                wait_for_authenticated_select1(
                    host=hostname,
                    hostaddr="127.0.0.1",
                    port=port,
                    user="tls_user",
                    password=password,
                    dbname="tls_db",
                    sslmode="verify-full",
                    sslrootcert=str(ca_crt),
                    timeout=60.0,
                )
            except Exception as exc:  # noqa: BLE001
                logs = subprocess.run(
                    [DOCKER, "logs", name], capture_output=True, text=True, check=False
                )
                pytest.skip(
                    f"disposable TLS postgres not ready: {exc}; "
                    f"{logs.stderr or logs.stdout}"
                )

            ssl_probe = subprocess.run(
                [
                    DOCKER,
                    "exec",
                    "-e",
                    f"PGPASSWORD={password}",
                    name,
                    "psql",
                    "-U",
                    "tls_user",
                    "-d",
                    "tls_db",
                    "-Atc",
                    "SHOW ssl;",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            if ssl_probe.returncode != 0 or ssl_probe.stdout.strip() != "on":
                logs = subprocess.run(
                    [DOCKER, "logs", name], capture_output=True, text=True, check=False
                )
                pytest.skip(
                    "disposable TLS postgres SSL not enabled: "
                    f"{ssl_probe.stdout!r} {logs.stdout[-500:]}"
                )

            inspect = _run([DOCKER, "inspect", "-f", "{{.Name}} {{.State.Running}}", name])
            assert name in inspect.stdout and "true" in inspect.stdout

            yield {
                "container": name,
                "host": "127.0.0.1",
                "port": str(port),
                "user": "tls_user",
                "password": password,
                "dbname": "tls_db",
                "server_hostname": hostname,
                "ca_crt": str(ca_crt),
                "wrong_ca_crt": str(wrong_ca_crt),
            }
        finally:
            subprocess.run(
                [DOCKER, "rm", "-f", name],
                capture_output=True,
                text=True,
                check=False,
            )
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _connect(kwargs):
    return psycopg.connect(**kwargs)


def test_verify_full_accepts_trusted_ca_with_matching_hostname(tls_postgres):
    fixture = tls_postgres
    conn = _connect(
        {
            "dbname": fixture["dbname"],
            "user": fixture["user"],
            "password": fixture["password"],
            "host": fixture["server_hostname"],
            "hostaddr": fixture["host"],
            "port": fixture["port"],
            "sslmode": "verify-full",
            "sslrootcert": fixture["ca_crt"],
            "connect_timeout": 5,
        }
    )
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT current_database(), current_user")
            assert cur.fetchone() == (fixture["dbname"], fixture["user"])
    finally:
        conn.close()


def test_verify_full_rejects_untrusted_ca(tls_postgres):
    fixture = tls_postgres
    with pytest.raises(psycopg.Error) as excinfo:
        _connect(
            {
                "dbname": fixture["dbname"],
                "user": fixture["user"],
                "password": fixture["password"],
                "host": fixture["server_hostname"],
                "hostaddr": fixture["host"],
                "port": fixture["port"],
                "sslmode": "verify-full",
                "sslrootcert": fixture["wrong_ca_crt"],
                "connect_timeout": 5,
            }
        )
    message = str(excinfo.value).lower()
    assert fixture["password"] not in str(excinfo.value)
    assert "certificate" in message or "ssl" in message or "verify" in message


def test_verify_full_rejects_hostname_mismatch(tls_postgres):
    fixture = tls_postgres
    with pytest.raises(psycopg.Error) as excinfo:
        _connect(
            {
                "dbname": fixture["dbname"],
                "user": fixture["user"],
                "password": fixture["password"],
                "host": fixture["host"],
                "port": fixture["port"],
                "sslmode": "verify-full",
                "sslrootcert": fixture["ca_crt"],
                "connect_timeout": 5,
            }
        )
    message = str(excinfo.value).lower()
    assert fixture["password"] not in str(excinfo.value)
    assert "certificate" in message or "ssl" in message or "verify" in message


def test_supabase_django_options_reach_psycopg_kwargs(tls_postgres):
    """Resolved OPTIONS must be the values psycopg would receive (no URL downgrade)."""
    fixture = tls_postgres
    target = resolve_database_target(
        {
            "KPULLA6_DB_TARGET": "supabase",
            "KPULLA6_SUPABASE_DB_NAME": fixture["dbname"],
            "KPULLA6_SUPABASE_DB_USER": fixture["user"],
            "KPULLA6_SUPABASE_DB_PASSWORD": fixture["password"],
            "KPULLA6_SUPABASE_DB_HOST": fixture["server_hostname"],
            "KPULLA6_SUPABASE_DB_PORT": fixture["port"],
            "KPULLA6_SUPABASE_SSL_ROOT_CERT": fixture["ca_crt"],
        }
    )
    assert target.options == {
        "sslmode": "verify-full",
        "sslrootcert": fixture["ca_crt"],
        "gssencmode": "disable",
    }
    conn = _connect(
        {
            "dbname": target.name,
            "user": target.user,
            "password": target.password,
            "host": target.host,
            "hostaddr": fixture["host"],
            "port": target.port,
            **target.options,
            "connect_timeout": 5,
        }
    )
    conn.close()
