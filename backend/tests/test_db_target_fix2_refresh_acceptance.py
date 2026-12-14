"""#123 fix-2/fix-3: top-level make refresh writes only to the selected DB.

Exercises top-level ``make refresh`` (migrate + with_db_target + sync_market_data)
with stubbed providers (no provider network). Two isolated PostgreSQL containers
(plain local + TLS supabase). Never uses Compose ``postgres`` / ``kpulla6_postgres``.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import textwrap
import time
import uuid
from pathlib import Path

import psycopg
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND = REPO_ROOT / "backend"
VENV_PYTHON = BACKEND / ".venv" / "bin" / "python3"
WRAPPER = REPO_ROOT / "scripts" / "with_db_target.sh"
DOCKER = shutil.which("docker")
OPENSSL = shutil.which("openssl")

sys.path.insert(0, str(REPO_ROOT / "scripts" / "acceptance"))
from pg_tcp_readiness import wait_for_authenticated_select1  # noqa: E402


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _run(cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, check=True, capture_output=True, text=True, **kwargs)


def _wait_ready(
    *,
    host: str,
    port: int | str,
    user: str,
    password: str,
    db: str,
    timeout: float = 60.0,
    sslmode: str | None = None,
    sslrootcert: str | None = None,
) -> None:
    wait_for_authenticated_select1(
        host=host,
        port=port,
        user=user,
        password=password,
        dbname=db,
        timeout=timeout,
        sslmode=sslmode,
        sslrootcert=sslrootcert,
    )


def _start_plain_postgres(*, name: str, user: str, password: str, db: str, port: int) -> None:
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
        raise RuntimeError(run.stderr)


def _start_tls_postgres(
    *,
    name: str,
    user: str,
    password: str,
    db: str,
    port: int,
    certs_ro: Path,
) -> None:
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
            f"POSTGRES_USER={user}",
            "-e",
            f"POSTGRES_DB={db}",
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
        raise RuntimeError(run.stderr)


def _make_localhost_tls_material(work: Path) -> tuple[Path, Path]:
    """CA + server cert with CN=127.0.0.1 for Django verify-full on loopback."""
    ca_key, ca_crt = work / "ca.key", work / "ca.crt"
    server_key, server_csr, server_crt = work / "server.key", work / "server.csr", work / "server.crt"
    certs_ro = work / "certs-ro"
    certs_ro.mkdir()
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
            "/CN=KPulla6 Fix2 CA",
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
            "/CN=127.0.0.1",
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
    shutil.copy(server_crt, certs_ro / "server.crt")
    shutil.copy(server_key, certs_ro / "server.key")
    os.chmod(certs_ro / "server.key", 0o644)
    return ca_crt, certs_ro


@pytest.fixture(scope="module")
def two_disposable_databases():
    if not DOCKER or not OPENSSL or not VENV_PYTHON.exists():
        pytest.skip("docker, openssl, and backend venv required")

    work = REPO_ROOT / "tmp" / f"fix2_refresh_{uuid.uuid4().hex[:10]}"
    work.mkdir(parents=True, exist_ok=False)
    containers: list[str] = []

    try:
        local_name = f"kpulla6_fix2_local_{uuid.uuid4().hex[:8]}"
        local_pass = f"loc_{uuid.uuid4().hex}"
        local_port = _free_port()
        local_db = f"kpulla6_fix2_l_{uuid.uuid4().hex[:6]}"
        assert "kpulla6_postgres" not in local_name
        _start_plain_postgres(
            name=local_name,
            user="fix2_local",
            password=local_pass,
            db=local_db,
            port=local_port,
        )
        containers.append(local_name)
        _wait_ready(
            host="127.0.0.1",
            port=local_port,
            user="fix2_local",
            password=local_pass,
            db=local_db,
        )

        ca_crt, certs_ro = _make_localhost_tls_material(work)
        cloud_name = f"kpulla6_fix2_cloud_{uuid.uuid4().hex[:8]}"
        cloud_pass = f"cld_{uuid.uuid4().hex}"
        cloud_port = _free_port()
        cloud_db = f"kpulla6_fix2_c_{uuid.uuid4().hex[:6]}"
        assert "kpulla6_postgres" not in cloud_name
        _start_tls_postgres(
            name=cloud_name,
            user="fix2_cloud",
            password=cloud_pass,
            db=cloud_db,
            port=cloud_port,
            certs_ro=certs_ro,
        )
        containers.append(cloud_name)
        _wait_ready(
            host="127.0.0.1",
            port=cloud_port,
            user="fix2_cloud",
            password=cloud_pass,
            db=cloud_db,
            sslmode="verify-full",
            sslrootcert=str(ca_crt),
        )

        for name in containers:
            inspect = _run([DOCKER, "inspect", "-f", "{{.Name}} {{.State.Running}}", name])
            assert name in inspect.stdout and "true" in inspect.stdout

        yield {
            "local": {
                "container": local_name,
                "host": "127.0.0.1",
                "port": str(local_port),
                "user": "fix2_local",
                "password": local_pass,
                "name": local_db,
            },
            "cloud": {
                "container": cloud_name,
                "host": "127.0.0.1",
                "port": str(cloud_port),
                "user": "fix2_cloud",
                "password": cloud_pass,
                "name": cloud_db,
                "ca": str(ca_crt),
            },
        }
    finally:
        for name in containers:
            subprocess.run(
                [DOCKER, "rm", "-f", name],
                capture_output=True,
                text=True,
                check=False,
            )
        shutil.rmtree(work, ignore_errors=True)


def _connect(cfg: dict, *, tls: bool = False):
    kwargs = {
        "dbname": cfg["name"],
        "user": cfg["user"],
        "password": cfg["password"],
        "host": cfg["host"],
        "port": cfg["port"],
        "connect_timeout": 5,
    }
    if tls:
        kwargs.update(
            {
                "sslmode": "verify-full",
                "sslrootcert": cfg["ca"],
                "gssencmode": "disable",
            }
        )
    return psycopg.connect(**kwargs)


def _price_count(conn) -> int:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) FROM historical_prices WHERE asset_symbol = %s",
            ("AAPL",),
        )
        return int(cur.fetchone()[0])


def _base_env(**extra) -> dict:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", str(REPO_ROOT)),
        "PYTHONPATH": str(BACKEND),
        "DJANGO_SETTINGS_MODULE": "config.settings",
        "DJANGO_SECRET_KEY": "fix2-synthetic-not-secret",
        "KPULLA6_SUPPRESS_DB_TARGET_BANNER": "0",
    }
    env.update(extra)
    return env


def _local_env(local: dict) -> dict:
    return _base_env(
        KPULLA6_DB_TARGET="local",
        KPULLA6_LOCAL_DB_NAME=local["name"],
        KPULLA6_LOCAL_DB_USER=local["user"],
        KPULLA6_LOCAL_DB_PASSWORD=local["password"],
        KPULLA6_LOCAL_DB_HOST=local["host"],
        KPULLA6_LOCAL_DB_PORT=local["port"],
    )


def _cloud_env(cloud: dict) -> dict:
    return _base_env(
        KPULLA6_DB_TARGET="supabase",
        KPULLA6_SUPABASE_DB_NAME=cloud["name"],
        KPULLA6_SUPABASE_DB_USER=cloud["user"],
        KPULLA6_SUPABASE_DB_PASSWORD=cloud["password"],
        KPULLA6_SUPABASE_DB_HOST=cloud["host"],
        KPULLA6_SUPABASE_DB_PORT=cloud["port"],
        KPULLA6_SUPABASE_SSL_ROOT_CERT=cloud["ca"],
    )


def _write_stub_python(path: Path, evidence: Path) -> None:
    path.write_text(
        textwrap.dedent(
            f"""\
            #!{VENV_PYTHON}
            import os, sys
            from datetime import date, timedelta
            from decimal import Decimal

            REAL = {str(VENV_PYTHON)!r}
            args = sys.argv[1:]

            def _delegate():
                os.execv(REAL, [REAL, *args])

            if not args or not str(args[0]).endswith("manage.py"):
                _delegate()
            if "sync_market_data" not in args:
                _delegate()

            backend = {str(BACKEND)!r}
            if backend not in sys.path:
                sys.path.insert(0, backend)
            os.chdir(backend)
            os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

            import django
            django.setup()

            from market_data.providers.base import DailyPrice
            from market_data.providers import yfinance_provider as yfp

            today = date.today()
            rows = [
                DailyPrice(today - timedelta(days=2), Decimal("101.25"), "USD"),
                DailyPrice(today - timedelta(days=1), Decimal("102.50"), "USD"),
            ]

            class _Mock:
                def fetch_history(self, symbol, start, end):
                    open({str(evidence)!r}, "a").write(
                        f"fetch:{{symbol}}:{{start}}:{{end}}\\n"
                    )
                    filtered = [r for r in rows if start <= r.date <= end]
                    return filtered, "USD"

            mock = _Mock()
            yfp.default_stock_price_provider = lambda: mock
            yfp.default_price_provider = lambda: mock

            import fx.services as fx_services

            class _Fx:
                success = True
                partial = False

            fx_services.sync_fx_rates = lambda: _Fx()

            import market_data.services.mutual_fund_nav_sync as mf_sync

            class _Mf:
                synced = 0
                skipped = 0
                failed = 0
                category_counts = {{}}

            mf_sync.sync_mutual_fund_navs = lambda: _Mf()

            from django.conf import settings
            open({str(evidence)!r}, "a").write(
                "target:%s:%s:%s\\n"
                % (
                    settings.KPULLA6_DB_TARGET_MODE,
                    settings.DATABASES["default"].get("HOST"),
                    settings.DATABASES["default"].get("NAME"),
                )
            )

            from django.core.management import execute_from_command_line
            execute_from_command_line(args)
            """
        )
    )
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def _bootstrap_database(env: dict) -> None:
    migrate = subprocess.run(
        [str(VENV_PYTHON), "manage.py", "migrate"],
        cwd=str(BACKEND),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert migrate.returncode == 0, migrate.stdout + migrate.stderr

    seed = subprocess.run(
        [
            str(VENV_PYTHON),
            "-c",
            textwrap.dedent(
                """\
                import os, django
                os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
                django.setup()
                from datetime import date, timedelta
                from decimal import Decimal
                from django.contrib.auth import get_user_model
                from portfolios.seed import ensure_default_portfolio
                from settings_app.seed import ensure_app_settings
                from transactions.models import Transaction, TransactionType
                User = get_user_model()
                user, _ = User.objects.get_or_create(
                    username="fix2_refresh",
                    defaults={"email": "fix2@example.com"},
                )
                if not user.has_usable_password():
                    user.set_password("fix2-pass")
                    user.save()
                ensure_app_settings(user)
                portfolio = ensure_default_portfolio(user)
                Transaction.objects.get_or_create(
                    portfolio=portfolio,
                    asset_symbol="AAPL",
                    date=date.today() - timedelta(days=5),
                    type=TransactionType.BUY,
                    defaults={
                        "quantity": Decimal("10"),
                        "price_per_share": Decimal("100"),
                        "currency": "USD",
                        "fees": Decimal("0"),
                    },
                )
                print("SEED_OK")
                """
            ),
        ],
        cwd=str(BACKEND),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert seed.returncode == 0, seed.stdout + seed.stderr
    assert "SEED_OK" in seed.stdout


def _operator_refresh(
    env: dict,
    stub_python: Path,
    stub_docker_dir: Path,
    *,
    command_log: Path,
) -> subprocess.CompletedProcess:
    """Top-level ``make refresh`` with stub PYTHON/docker; skips setup-backend install."""
    WRAPPER.chmod(WRAPPER.stat().st_mode | stat.S_IXUSR)
    cmd = [
        "make",
        "--no-print-directory",
        "-C",
        str(REPO_ROOT),
        "-o",
        "setup-backend",
        "refresh",
        f"PYTHON={stub_python}",
        "BACKEND_DIR=backend",
    ]
    command_log.write_text(" ".join(cmd) + "\n")
    return subprocess.run(
        cmd,
        cwd=str(REPO_ROOT),
        env={**env, "PATH": f"{stub_docker_dir}:{env.get('PATH', '')}"},
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.fixture
def stub_docker(tmp_path_factory):
    root = tmp_path_factory.mktemp("fix2_docker")
    docker = root / "docker"
    log = root / "docker.log"
    docker.write_text(
        textwrap.dedent(
            f"""\
            #!/usr/bin/env bash
            echo "$*" >> "{log}"
            exit 0
            """
        )
    )
    docker.chmod(docker.stat().st_mode | stat.S_IXUSR)
    return root


def test_make_refresh_writes_only_selected_database(two_disposable_databases, stub_docker, tmp_path):
    local = two_disposable_databases["local"]
    cloud = two_disposable_databases["cloud"]

    evidence = tmp_path / "provider_evidence.log"
    stub_py = tmp_path / "stub_python"
    _write_stub_python(stub_py, evidence)

    local_env = _local_env(local)
    cloud_env = _cloud_env(cloud)

    with _connect(local) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT current_database(), current_user")
            assert cur.fetchone() == (local["name"], local["user"])
    with _connect(cloud, tls=True) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT current_database(), current_user")
            assert cur.fetchone() == (cloud["name"], cloud["user"])

    _bootstrap_database(local_env)
    _bootstrap_database(cloud_env)

    with _connect(local) as conn:
        local_before = _price_count(conn)
    with _connect(cloud, tls=True) as conn:
        cloud_before = _price_count(conn)
    assert local_before == 0
    assert cloud_before == 0

    cmd_log_local = tmp_path / "make_refresh_local.cmd"
    cmd_log_cloud = tmp_path / "make_refresh_cloud.cmd"

    # Direction 1: selected local via top-level make refresh
    result_local = _operator_refresh(local_env, stub_py, stub_docker, command_log=cmd_log_local)
    assert result_local.returncode == 0, result_local.stdout + result_local.stderr
    assert "mode: local" in result_local.stdout
    assert "Refresh complete" in result_local.stdout
    assert "make" in cmd_log_local.read_text() and "refresh" in cmd_log_local.read_text()
    with _connect(local) as conn:
        local_after_1 = _price_count(conn)
    with _connect(cloud, tls=True) as conn:
        cloud_after_1 = _price_count(conn)
    assert local_after_1 > local_before
    assert cloud_after_1 == cloud_before == 0

    # Direction 2: selected supabase (TLS) via top-level make refresh
    result_cloud = _operator_refresh(cloud_env, stub_py, stub_docker, command_log=cmd_log_cloud)
    assert result_cloud.returncode == 0, result_cloud.stdout + result_cloud.stderr
    assert "mode: supabase" in result_cloud.stdout
    assert "sslmode: verify-full" in result_cloud.stdout
    assert "Refresh complete" in result_cloud.stdout
    with _connect(local) as conn:
        local_after_2 = _price_count(conn)
    with _connect(cloud, tls=True) as conn:
        cloud_after_2 = _price_count(conn)
    assert local_after_2 == local_after_1
    assert cloud_after_2 > cloud_after_1

    evidence_text = evidence.read_text()
    assert "fetch:AAPL:" in evidence_text
    assert f"target:local:{local['host']}:{local['name']}" in evidence_text
    assert f"target:supabase:{cloud['host']}:{cloud['name']}" in evidence_text

    combined = result_local.stdout + result_local.stderr + result_cloud.stdout + result_cloud.stderr
    assert local["password"] not in combined
    assert cloud["password"] not in combined
    assert "postgres://" not in combined

    summary = {
        "local_container": local["container"],
        "cloud_container": cloud["container"],
        "local_db": local["name"],
        "cloud_db": cloud["name"],
        "local_user": local["user"],
        "cloud_user": cloud["user"],
        "local_counts_before_after": {
            "before": local_before,
            "after_local_refresh": local_after_1,
            "after_cloud_refresh": local_after_2,
        },
        "cloud_counts_before_after": {
            "before": cloud_before,
            "after_local_refresh": cloud_after_1,
            "after_cloud_refresh": cloud_after_2,
        },
        "commands": [
            cmd_log_local.read_text().strip(),
            cmd_log_cloud.read_text().strip(),
        ],
        "invocation": "make -o setup-backend refresh PYTHON=<stub> (top-level)",
    }
    (tmp_path / "fix3_refresh_evidence.json").write_text(json.dumps(summary, indent=2) + "\n")
    print("FIX3_REFRESH_EVIDENCE", json.dumps(summary))
