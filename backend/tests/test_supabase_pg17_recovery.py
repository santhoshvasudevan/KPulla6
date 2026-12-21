"""#127 disposable PostgreSQL 17→17 prepare/replace recovery rehearsal.

Owned tmpfs/TLS harness only — never Compose ``kpulla6_postgres``, never host
``.env``, never live Supabase. Ordinary pytest skips when Docker/venv/images
are missing; ``run_supabase_pg17_recovery.sh`` sets
``KPULLA6_127_REQUIRE_DISPOSABLE=1`` so skips fail loudly on the acceptance host.

Covers: same-major 17 prepare+replace, pgbouncer ownership admit/exclude,
17 archive → 16 destination refusal before writes, and three-set retention
after four successful PG17 cycles. PG16 legacy suites remain separate.
"""

from __future__ import annotations

import json
import os
import pty
import select
import shutil
import socket
import stat
import subprocess
import sys
import textwrap
import time
import uuid
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND = REPO_ROOT / "backend"
VENV_PYTHON = BACKEND / ".venv" / "bin" / "python3"
PREPARE = REPO_ROOT / "scripts" / "supabase_backup_prepare.py"
REPLACE = REPO_ROOT / "scripts" / "supabase_backup_replace.py"
REPLACE_ISOLATED = (
    REPO_ROOT / "backend" / "tests" / "replace_runserver_isolation_launcher.py"
)
DOCKER = shutil.which("docker")
OPENSSL = shutil.which("openssl")
PG16_IMAGE = "postgres:16"
PG17_IMAGE = "postgres:17"
REQUIRE_DISPOSABLE = os.environ.get("KPULLA6_127_REQUIRE_DISPOSABLE") == "1"

sys.path.insert(0, str(REPO_ROOT / "scripts" / "acceptance"))
from pg_tcp_readiness import wait_for_authenticated_select1  # noqa: E402
from supabase_backup_prepare_lib import PREPARED_STATUS  # noqa: E402
from supabase_backup_replace_lib import (  # noqa: E402
    COMPLETED_STATUS,
    LEGACY_PG16_VOLUME,
    PG17_FALLBACK_VOLUME,
    PGDATA_MOUNT_DESTINATION,
    BackupReplaceError,
    assert_production_volume_matches_major,
    list_completed_sets,
    parse_production_pgdata_volume,
)

DNS_ALIAS = "db.kpulla6-127-recovery.test"
ORACLE_CV = Decimal("1500.00")
ORACLE_CASH = Decimal("1000.00")
FALLBACK_CASH = Decimal("2000.00")
FALLBACK_CV = Decimal("3500.00")


def _fail_or_skip(reason: str) -> None:
    if REQUIRE_DISPOSABLE:
        pytest.fail(reason)
    pytest.skip(reason)


def _ensure_disposable_deps() -> None:
    if not DOCKER or not OPENSSL or not VENV_PYTHON.exists():
        _fail_or_skip("docker, openssl, and backend venv required")
    for image in (PG16_IMAGE, PG17_IMAGE):
        probe = subprocess.run(
            [DOCKER, "image", "inspect", image],
            capture_output=True,
            text=True,
            check=False,
        )
        if probe.returncode != 0:
            _fail_or_skip(f"required image missing: {image}")


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _run(cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, check=True, capture_output=True, text=True, **kwargs)


def _wait_ready_plain(
    *, host: str, port: int | str, user: str, password: str, db: str, timeout: float = 60.0
) -> None:
    wait_for_authenticated_select1(
        host=host,
        port=port,
        user=user,
        password=password,
        dbname=db,
        timeout=timeout,
    )


def _wait_ready_tls(cfg: dict, timeout: float = 60.0) -> None:
    wait_for_authenticated_select1(
        host=cfg["host"],
        hostaddr=cfg["hostaddr"],
        port=cfg["port"],
        user=cfg["owner"],
        password=cfg["owner_password"],
        dbname=cfg["dbname"],
        sslmode="verify-full",
        sslrootcert=cfg["ca_crt"],
        timeout=timeout,
    )



def _scrub(env: dict) -> dict:
    cleaned = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", str(REPO_ROOT)),
        "PYTHONPATH": str(BACKEND),
        "DJANGO_SETTINGS_MODULE": "config.settings",
        "DJANGO_SECRET_KEY": "kpulla6-127-recovery-synthetic-not-secret",
        "KPULLA6_SUPPRESS_DB_TARGET_BANNER": "1",
        "KPULLA6_SUPABASE_BACKUP_SKIP_DOTENV": "1",
    }
    cleaned.update(env)
    for key in (
        "DATABASE_URL",
        "POSTGRES_DB",
        "POSTGRES_USER",
        "POSTGRES_PASSWORD",
        "POSTGRES_HOST",
        "POSTGRES_PORT",
        "PGHOST",
        "PGHOSTADDR",
        "PGPASSWORD",
        "PGSSLMODE",
    ):
        cleaned.pop(key, None)
    return cleaned


def _make_tls_certs(work: Path) -> dict:
    certs_ro = work / "certs-ro"
    certs_ro.mkdir(parents=True, exist_ok=True)
    ca_dir = work / "trusted ca files"
    ca_dir.mkdir(parents=True, exist_ok=True)
    ca_key = ca_dir / "ca.key"
    ca_crt = ca_dir / "root ca.crt"
    server_key = work / "server.key"
    server_csr = work / "server.csr"
    server_crt = work / "server.crt"
    ext = work / "san.ext"
    ext.write_text(
        f"subjectAltName=DNS:{DNS_ALIAS},IP:127.0.0.1\nbasicConstraints=CA:FALSE\n"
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
            str(ca_key),
            "-out",
            str(ca_crt),
            "-days",
            "1",
            "-subj",
            "/CN=KPulla6 127 Recovery CA",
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
            f"/CN={DNS_ALIAS}",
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
            "-extfile",
            str(ext),
        ]
    )
    shutil.copy(server_crt, certs_ro / "server.crt")
    shutil.copy(server_key, certs_ro / "server.key")
    os.chmod(certs_ro / "server.key", 0o644)
    return {"ca_crt": ca_crt, "certs_ro": certs_ro}


def _start_tls_source(*, work: Path, token: str, network: str, image: str) -> dict:
    certs = _make_tls_certs(work)
    port = _free_port()
    name = f"kpulla6_125_src_{token}"
    owner = f"kpulla6_125_own_{token}"
    password = f"Ow n!{uuid.uuid4().hex[:8]} pass"
    db = f"kpulla6_125_src_{token}"
    backup_user = f"kpulla6_125_bak_{token}"
    backup_password = f"Bak! {uuid.uuid4().hex[:8]}"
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
            "--network",
            network,
            "--network-alias",
            DNS_ALIAS,
            "--tmpfs",
            "/var/lib/postgresql/data",
            "-e",
            f"POSTGRES_PASSWORD={password}",
            "-e",
            f"POSTGRES_USER={owner}",
            "-e",
            f"POSTGRES_DB={db}",
            "-p",
            f"127.0.0.1:{port}:5432",
            "-v",
            f"{certs['certs_ro']}:/certs-ro:ro",
            "--entrypoint",
            "bash",
            image,
            "-c",
            entrypoint,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if run.returncode != 0:
        raise RuntimeError(run.stderr or run.stdout)
    cfg = {
        "container": name,
        "container_id": run.stdout.strip(),
        "owner": owner,
        "owner_password": password,
        "dbname": db,
        "host": DNS_ALIAS,
        "hostaddr": "127.0.0.1",
        "port": str(port),
        "dump_port": "5432",
        "ca_crt": str(certs["ca_crt"]),
        "backup_user": backup_user,
        "backup_password": backup_password,
        "network": network,
        "image": image,
    }
    _wait_ready_tls(cfg)
    return cfg


def _start_plain(
    *, name: str, user: str, password: str, db: str, port: int, image: str
) -> str:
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
            image,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if run.returncode != 0:
        raise RuntimeError(run.stderr or run.stdout)
    return run.stdout.strip()


def _admin_connect_tls(cfg: dict):
    return psycopg.connect(
        dbname=cfg["dbname"],
        user=cfg["owner"],
        password=cfg["owner_password"],
        host=cfg["host"],
        hostaddr=cfg["hostaddr"],
        port=cfg["port"],
        sslmode="verify-full",
        sslrootcert=cfg["ca_crt"],
        gssencmode="disable",
        connect_timeout=5,
    )


def _admin_sql_tls(cfg: dict, sql: str, params=None):
    with _admin_connect_tls(cfg) as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute(sql, params)
            if cur.description:
                return cur.fetchall()
            return None


def _admin_sql_plain(cfg: dict, sql: str, params=None):
    with psycopg.connect(
        dbname=cfg["dbname"],
        user=cfg["owner"],
        password=cfg["owner_password"],
        host=cfg["host"],
        port=cfg["port"],
        connect_timeout=5,
    ) as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute(sql, params)
            if cur.description:
                return cur.fetchall()
            return None


def _migrate_and_seed(cfg: dict, *, username: str, cash: Decimal, price: Decimal) -> dict:
    env = _scrub(
        {
            "KPULLA6_DB_TARGET": "local",
            "KPULLA6_LOCAL_DB_NAME": cfg["dbname"],
            "KPULLA6_LOCAL_DB_USER": cfg["owner"],
            "KPULLA6_LOCAL_DB_PASSWORD": cfg["owner_password"],
            "KPULLA6_LOCAL_DB_HOST": cfg.get("hostaddr", cfg["host"]),
            "KPULLA6_LOCAL_DB_PORT": cfg["port"],
        }
    )
    result = subprocess.run(
        [str(VENV_PYTHON), "manage.py", "migrate", "--noinput"],
        cwd=str(BACKEND),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    script = textwrap.dedent(
        f"""\
        import json, os, django
        from datetime import date
        from decimal import Decimal
        os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
        django.setup()
        from django.contrib.auth import get_user_model
        from cash.models import CashEntryType, CashLedgerEntry
        from market_data.models import AssetType, HistoricalPrice
        from portfolios.models import Portfolio
        from portfolios.scope import resolve_portfolio_scope
        from portfolios.summary_service import build_portfolio_summary
        from transactions.models import Transaction
        User = get_user_model()
        user = User.objects.create_user(
            username={username!r},
            email={username!r} + "@example.com",
            password="unused-synthetic",
        )
        portfolio = Portfolio.objects.create(
            user=user,
            name="Replace {username}",
            base_currency="EUR",
            is_default=True,
            cash_aware_enabled=True,
        )
        CashLedgerEntry.objects.create(
            portfolio=portfolio,
            date=date(2024, 1, 1),
            currency="EUR",
            entry_type=CashEntryType.CASH_DEPOSIT,
            amount=Decimal("{cash}") + Decimal("500.00"),
            note="synthetic deposit",
        )
        txn = Transaction.objects.create(
            portfolio=portfolio,
            asset_symbol="AAPL",
            date=date(2024, 2, 1),
            type="BUY",
            quantity=Decimal("10"),
            price_per_share=Decimal("{price}"),
            currency="EUR",
            fees=Decimal("0"),
        )
        CashLedgerEntry.objects.create(
            portfolio=portfolio,
            date=date(2024, 2, 1),
            currency="EUR",
            entry_type=CashEntryType.BUY_SETTLEMENT,
            amount=Decimal("-500.00"),
            linked_transaction=txn,
            note="synthetic buy settlement",
        )
        HistoricalPrice.objects.create(
            asset_symbol="AAPL",
            asset_type=AssetType.STOCK,
            date=date(2024, 6, 1),
            close_price=Decimal("{price}"),
            currency="EUR",
            source="synthetic",
        )
        scope = resolve_portfolio_scope(user=user, portfolio_id=portfolio.id)
        summary = build_portfolio_summary(
            scope=scope, include_timeseries=False, display_currency="EUR", user=user
        )
        print(json.dumps({{
            "username": user.username,
            "cash_eur": str(sum(
                (e.amount for e in CashLedgerEntry.objects.filter(currency="EUR")),
                Decimal("0"),
            )),
            "current_value": str(summary.current_value) if summary.current_value is not None else None,
        }}))
        """
    )
    seeded = subprocess.run(
        [str(VENV_PYTHON), "-c", script],
        cwd=str(BACKEND),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert seeded.returncode == 0, seeded.stdout + seeded.stderr
    return json.loads(seeded.stdout.strip().splitlines()[-1])


def _setup_backup_role_and_sentinel(cfg: dict, *, with_pgbouncer: bool = True) -> None:
    sql = f"""
        CREATE ROLE "{cfg["backup_user"]}" LOGIN PASSWORD '{cfg["backup_password"]}';
        GRANT CONNECT ON DATABASE "{cfg["dbname"]}" TO "{cfg["backup_user"]}";
        GRANT USAGE ON SCHEMA public TO "{cfg["backup_user"]}";
        GRANT SELECT ON ALL TABLES IN SCHEMA public TO "{cfg["backup_user"]}";
        GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO "{cfg["backup_user"]}";
        CREATE SCHEMA IF NOT EXISTS supabase_managed_sentinel;
        CREATE TABLE IF NOT EXISTS supabase_managed_sentinel.platform_marker (
            id serial PRIMARY KEY,
            marker text NOT NULL
        );
        DELETE FROM supabase_managed_sentinel.platform_marker;
        INSERT INTO supabase_managed_sentinel.platform_marker (marker)
        VALUES ('src-do-not-dump');
    """
    _admin_sql_tls(cfg, sql)
    if with_pgbouncer:
        _admin_sql_tls(
            cfg,
            """
            DO $$
            BEGIN
              IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pgbouncer') THEN
                CREATE ROLE pgbouncer NOLOGIN;
              END IF;
            END$$;
            CREATE SCHEMA IF NOT EXISTS pgbouncer AUTHORIZATION pgbouncer;
            """,
        )


def _unique_stamp(suffix_n: int = 0) -> str:
    base = int(time.time()) % 1_000_000
    return time.strftime("%Y%m%d_") + f"{(base + suffix_n) % 1_000_000:06d}"


def _prepare_env(src: dict, *, stamp: str) -> dict:
    return _scrub(
        {
            "KPULLA6_DB_TARGET": "local",
            "DJANGO_TEST_USE_SQLITE": "1",
            "KPULLA6_LOCAL_DB_NAME": "should-not-be-used",
            "KPULLA6_LOCAL_DB_USER": "should-not-be-used",
            "KPULLA6_LOCAL_DB_PASSWORD": "local-secret-ignored",
            "KPULLA6_LOCAL_DB_HOST": "127.0.0.1",
            "KPULLA6_LOCAL_DB_PORT": "1",
            "KPULLA6_SUPABASE_DB_NAME": src["dbname"],
            "KPULLA6_SUPABASE_DB_USER": src["owner"],
            "KPULLA6_SUPABASE_DB_PASSWORD": src["owner_password"],
            "KPULLA6_SUPABASE_DB_HOST": src["host"],
            "KPULLA6_SUPABASE_DB_PORT": src["port"],
            "KPULLA6_SUPABASE_SSL_ROOT_CERT": src["ca_crt"],
            "KPULLA6_SUPABASE_BACKUP_DB_USER": src["backup_user"],
            "KPULLA6_SUPABASE_BACKUP_DB_PASSWORD": src["backup_password"],
            "KPULLA6_SUPABASE_BACKUP_HOSTADDR": src["hostaddr"],
            "KPULLA6_SUPABASE_BACKUP_DUMP_HOST": src["host"],
            "KPULLA6_SUPABASE_BACKUP_DUMP_PORT": src["dump_port"],
            "KPULLA6_SUPABASE_BACKUP_DOCKER_NETWORK": src["network"],
            "KPULLA6_SUPABASE_BACKUP_STAMP": stamp,
        }
    )


def _replace_env(fallback: dict, *, stamp: str = "") -> dict:
    env = _scrub(
        {
            "KPULLA6_DB_TARGET": "supabase",
            "DJANGO_TEST_USE_SQLITE": "1",
            "KPULLA6_SUPABASE_DB_HOST": "db.should-never-be-used.test",
            "KPULLA6_SUPABASE_DB_PORT": "1",
            "KPULLA6_SUPABASE_DB_NAME": "unused",
            "KPULLA6_SUPABASE_DB_USER": "unused",
            "KPULLA6_SUPABASE_DB_PASSWORD": "cloud-secret-ignored",
            "KPULLA6_SUPABASE_SSL_ROOT_CERT": "/tmp/unused.crt",
            "KPULLA6_SUPABASE_REPLACE_HARNESS": "1",
            "KPULLA6_SUPABASE_REPLACE_CONTAINER_NAME": fallback["container"],
            "KPULLA6_SUPABASE_REPLACE_CONTAINER_ID": fallback["container_id"],
            "KPULLA6_SUPABASE_REPLACE_DB_NAME": fallback["dbname"],
            "KPULLA6_SUPABASE_REPLACE_DB_USER": fallback["owner"],
            "KPULLA6_SUPABASE_REPLACE_DB_PASSWORD": fallback["owner_password"],
            "KPULLA6_SUPABASE_REPLACE_DB_HOST": fallback["host"],
            "KPULLA6_SUPABASE_REPLACE_DB_PORT": fallback["port"],
            "KPULLA6_SUPABASE_REPLACE_VOLUME": "tmpfs",
        }
    )
    if stamp:
        env["KPULLA6_SUPABASE_REPLACE_STAMP"] = stamp
    return env


def _fingerprint(cfg: dict, *, tls: bool) -> dict:
    sql_fn = _admin_sql_tls if tls else _admin_sql_plain
    return {
        "txn": sql_fn(cfg, "SELECT COUNT(*) FROM transactions;")[0][0],
        "users": sql_fn(cfg, "SELECT username FROM auth_user ORDER BY id;"),
        "cash": str(
            sql_fn(
                cfg,
                "SELECT COALESCE(SUM(amount),0) FROM cash_ledger_entries WHERE currency='EUR';",
            )[0][0]
        ),
        "price": str(
            sql_fn(
                cfg,
                "SELECT close_price FROM historical_prices "
                "WHERE asset_symbol='AAPL' ORDER BY date DESC LIMIT 1;",
            )[0][0]
        ),
        "schemas": [
            r[0]
            for r in sql_fn(
                cfg, "SELECT nspname FROM pg_catalog.pg_namespace ORDER BY 1;"
            )
        ],
    }


def _run_replace_with_pty(
    *,
    prepared: Path,
    env: dict,
    approve: bool = True,
    timeout: float = 300.0,
    isolate_preexisting_runservers: bool = False,
) -> subprocess.CompletedProcess:
    master, slave = pty.openpty()
    if isolate_preexisting_runservers:
        cmd = [
            str(VENV_PYTHON),
            str(REPLACE_ISOLATED),
            str(REPLACE),
            "--prepared",
            str(prepared),
        ]
    else:
        cmd = [str(VENV_PYTHON), str(REPLACE), "--prepared", str(prepared)]
    proc = subprocess.Popen(
        cmd,
        cwd=str(REPO_ROOT),
        env=env,
        stdin=slave,
        stdout=slave,
        stderr=slave,
        text=False,
        close_fds=True,
    )
    os.close(slave)
    buf = b""
    deadline = time.time() + timeout
    approved = False
    try:
        while time.time() < deadline:
            if proc.poll() is not None:
                while True:
                    r, _, _ = select.select([master], [], [], 0.1)
                    if not r:
                        break
                    try:
                        chunk = os.read(master, 4096)
                    except OSError:
                        chunk = b""
                    if not chunk:
                        break
                    buf += chunk
                break
            r, _, _ = select.select([master], [], [], 0.2)
            if r:
                try:
                    chunk = os.read(master, 4096)
                except OSError:
                    chunk = b""
                if chunk:
                    buf += chunk
                    text = buf.decode("utf-8", errors="replace")
                    if (not approved) and "approval>" in text:
                        if approve:
                            expected = None
                            for line in text.splitlines():
                                stripped = line.strip()
                                if stripped.startswith("REPLACE "):
                                    expected = stripped
                            os.write(master, ((expected or "") + "\n").encode("utf-8"))
                        else:
                            os.write(master, b"\n")
                        approved = True
        else:
            proc.kill()
            raise TimeoutError("replace PTY timed out")
        proc.wait(timeout=30)
    finally:
        try:
            os.close(master)
        except OSError:
            pass
    out = buf.decode("utf-8", errors="replace")
    return subprocess.CompletedProcess(
        args=cmd, returncode=proc.returncode, stdout=out, stderr=out
    )


@pytest.fixture
def recovery17_world():
    _ensure_disposable_deps()
    token = uuid.uuid4().hex[:8]
    network = f"kpulla6_125_net_127_{token}"
    containers: list[str] = []
    work = REPO_ROOT / "tmp" / f"recovery_127_{token}"
    work.mkdir(parents=True, exist_ok=False)
    prepare_root = REPO_ROOT / "backups" / "supabase-prepare"
    completed_root = REPO_ROOT / "backups" / "supabase-completed"
    prepare_root.mkdir(parents=True, exist_ok=True)
    completed_root.mkdir(parents=True, exist_ok=True)
    prepare_stamps: list[str] = []
    completed_stamps: list[str] = []

    _run([DOCKER, "network", "create", network])
    try:
        src = _start_tls_source(
            work=work, token=token, network=network, image=PG17_IMAGE
        )
        containers.append(src["container"])

        fb_token = uuid.uuid4().hex[:8]
        fallback = {
            "container": f"kpulla6_126_fb_{fb_token}",
            "dbname": f"kpulla6_126_fb_{fb_token}",
            "owner": f"kpulla6_126_own_{fb_token}",
            "owner_password": f"fb_{uuid.uuid4().hex}",
            "host": "127.0.0.1",
            "port": str(_free_port()),
        }
        fallback["container_id"] = _start_plain(
            name=fallback["container"],
            user=fallback["owner"],
            password=fallback["owner_password"],
            db=fallback["dbname"],
            port=int(fallback["port"]),
            image=PG17_IMAGE,
        )
        containers.append(fallback["container"])
        _wait_ready_plain(
            host=fallback["host"],
            port=fallback["port"],
            user=fallback["owner"],
            password=fallback["owner_password"],
            db=fallback["dbname"],
        )

        src_seed = _migrate_and_seed(
            {**src, "host": src["hostaddr"]},
            username="cloud127",
            cash=ORACLE_CASH,
            price=Decimal("50.00"),
        )
        assert Decimal(src_seed["cash_eur"]) == ORACLE_CASH
        assert Decimal(src_seed["current_value"]) == ORACLE_CV
        _setup_backup_role_and_sentinel(src, with_pgbouncer=True)

        fb_seed = _migrate_and_seed(
            fallback,
            username="local127",
            cash=FALLBACK_CASH,
            price=Decimal("150.00"),
        )
        assert Decimal(fb_seed["cash_eur"]) == FALLBACK_CASH
        assert Decimal(fb_seed["current_value"]) == FALLBACK_CV

        yield {
            "src": src,
            "fallback": fallback,
            "src_seed": src_seed,
            "fb_seed": fb_seed,
            "work": work,
            "network": network,
            "prepare_root": prepare_root,
            "completed_root": completed_root,
            "prepare_stamps": prepare_stamps,
            "completed_stamps": completed_stamps,
        }
    finally:
        for name in containers:
            subprocess.run([DOCKER, "rm", "-f", name], capture_output=True, check=False)
        subprocess.run([DOCKER, "network", "rm", network], capture_output=True, check=False)
        for stamp in prepare_stamps:
            shutil.rmtree(prepare_root / stamp, ignore_errors=True)
        for stamp in completed_stamps:
            shutil.rmtree(completed_root / stamp, ignore_errors=True)
        shutil.rmtree(work, ignore_errors=True)


def _run_prepare(world, *, stamp: str) -> Path:
    world["prepare_stamps"].append(stamp)
    env = _prepare_env(world["src"], stamp=stamp)
    result = subprocess.run(
        [str(VENV_PYTHON), str(PREPARE)],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert PREPARED_STATUS in (result.stdout + result.stderr)
    artifact = world["prepare_root"] / stamp
    assert (artifact / "manifest.json").is_file()
    return artifact


def test_pg17_prepare_replace_happy_path_and_pgbouncer_excluded(recovery17_world):
    world = recovery17_world
    src = world["src"]
    # Prove provider sentinel + exact pgbouncer ownership on source.
    owners = dict(
        _admin_sql_tls(
            src,
            "SELECT n.nspname, r.rolname FROM pg_namespace n "
            "JOIN pg_roles r ON r.oid = n.nspowner "
            "WHERE n.nspname IN ('pgbouncer', 'supabase_managed_sentinel')",
        )
    )
    assert owners.get("pgbouncer") == "pgbouncer"
    sentinel_before = _admin_sql_tls(
        src, "SELECT marker FROM supabase_managed_sentinel.platform_marker ORDER BY id"
    )

    stamp = _unique_stamp(1)
    artifact = _run_prepare(world, stamp=stamp)
    manifest = json.loads((artifact / "manifest.json").read_text())
    assert manifest["compatibility"]["source_major"] == 17
    assert manifest["compatibility"]["client_image"] == PG17_IMAGE
    assert "pgbouncer" in manifest["inventory"]["excluded_provider"]

    dump = (artifact / "app_public.dump.sql").read_text()
    assert "CREATE TABLE" in dump
    assert "pgbouncer" not in dump.lower()
    assert "supabase_managed_sentinel" not in dump

    fb_before = _fingerprint(world["fallback"], tls=False)
    cstamp = _unique_stamp(11)
    world["completed_stamps"].append(cstamp)
    result = _run_replace_with_pty(
        prepared=artifact,
        env=_replace_env(world["fallback"], stamp=cstamp),
        approve=True,
        isolate_preexisting_runservers=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert COMPLETED_STATUS in (result.stdout + result.stderr)

    fb_after = _fingerprint(world["fallback"], tls=False)
    assert fb_after != fb_before
    assert "cloud127" in [r[0] for r in fb_after["users"]]
    assert "local127" not in [r[0] for r in fb_after["users"]]
    assert "pgbouncer" not in fb_after["schemas"]
    assert Decimal(fb_after["cash"]) == ORACLE_CASH
    assert Decimal(fb_after["price"]) == Decimal("50.00")

    # Source provider sentinel unchanged; pgbouncer still present/owned.
    assert (
        _admin_sql_tls(
            src, "SELECT marker FROM supabase_managed_sentinel.platform_marker ORDER BY id"
        )
        == sentinel_before
    )
    assert (
        dict(
            _admin_sql_tls(
                src,
                "SELECT n.nspname, r.rolname FROM pg_namespace n "
                "JOIN pg_roles r ON r.oid = n.nspowner WHERE n.nspname='pgbouncer'",
            )
        ).get("pgbouncer")
        == "pgbouncer"
    )


def test_pgbouncer_wrong_ownership_refuses_prepare(recovery17_world):
    world = recovery17_world
    src = world["src"]
    _admin_sql_tls(src, "ALTER SCHEMA pgbouncer OWNER TO CURRENT_USER;")
    stamp = _unique_stamp(2)
    world["prepare_stamps"].append(stamp)
    result = subprocess.run(
        [str(VENV_PYTHON), str(PREPARE)],
        cwd=str(REPO_ROOT),
        env=_prepare_env(src, stamp=stamp),
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    combined = (result.stdout + result.stderr).lower()
    assert "pgbouncer" in combined or "owner" in combined
    manifest = world["prepare_root"] / stamp / "manifest.json"
    if manifest.exists():
        assert json.loads(manifest.read_text())["status"] != PREPARED_STATUS


def test_pg17_archive_refuses_pg16_destination_before_writes(recovery17_world):
    world = recovery17_world
    stamp = _unique_stamp(3)
    artifact = _run_prepare(world, stamp=stamp)

    # Distinct prior PG16 destination with different contents.
    token = uuid.uuid4().hex[:8]
    pg16 = {
        "container": f"kpulla6_126_fb16_{token}",
        "dbname": f"kpulla6_126_fb16_{token}",
        "owner": f"kpulla6_126_own16_{token}",
        "owner_password": f"fb16_{uuid.uuid4().hex}",
        "host": "127.0.0.1",
        "port": str(_free_port()),
    }
    pg16["container_id"] = _start_plain(
        name=pg16["container"],
        user=pg16["owner"],
        password=pg16["owner_password"],
        db=pg16["dbname"],
        port=int(pg16["port"]),
        image=PG16_IMAGE,
    )
    try:
        _wait_ready_plain(
            host=pg16["host"],
            port=pg16["port"],
            user=pg16["owner"],
            password=pg16["owner_password"],
            db=pg16["dbname"],
        )
        _migrate_and_seed(
            pg16, username="local16", cash=FALLBACK_CASH, price=Decimal("150.00")
        )
        before = _fingerprint(pg16, tls=False)
        cstamp = _unique_stamp(13)
        world["completed_stamps"].append(cstamp)
        result = _run_replace_with_pty(
            prepared=artifact,
            env=_replace_env(pg16, stamp=cstamp),
            approve=True,
        )
        assert result.returncode != 0
        combined = (result.stdout + result.stderr).lower()
        assert "incompatible" in combined or "major" in combined
        assert "approval>" not in combined  # refused before TTY approval writes path
        assert _fingerprint(pg16, tls=False) == before
    finally:
        subprocess.run(
            [DOCKER, "rm", "-f", pg16["container"]], capture_output=True, check=False
        )


def test_pg17_retention_keeps_latest_three_after_four_successes(recovery17_world):
    world = recovery17_world
    for i in range(4):
        pstamp = _unique_stamp(20 + i)
        artifact = _run_prepare(world, stamp=pstamp)
        cstamp = _unique_stamp(40 + i)
        world["completed_stamps"].append(cstamp)
        if i > 0:
            _admin_sql_plain(
                world["fallback"],
                "UPDATE historical_prices SET close_price = close_price "
                "WHERE asset_symbol='AAPL'",
            )
        time.sleep(1.1)
        result = _run_replace_with_pty(
            prepared=artifact,
            env=_replace_env(world["fallback"], stamp=cstamp),
            approve=True,
            isolate_preexisting_runservers=True,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert COMPLETED_STATUS in (result.stdout + result.stderr)

    sets = list_completed_sets(world["completed_root"])
    ours = [s for s in sets if s["stamp"] in world["completed_stamps"]]
    assert len(ours) == 3
    assert world["completed_stamps"][0] not in {s["stamp"] for s in ours}
    for stamp in world["completed_stamps"][1:]:
        assert stamp in {s["stamp"] for s in ours}
        set_dir = world["completed_root"] / stamp
        assert (set_dir / "cloud" / "app_public.dump.sql").is_file()
        assert (set_dir / "local-pre" / "local_pre.dump.sql").is_file()
        assert stat.S_IMODE((set_dir / "manifest.json").stat().st_mode) == 0o600


def test_owned_named_volume_mount_shape_and_production_volume_class_gate():
    """Disposable Compose-shaped named volume without production names/containers."""
    _ensure_disposable_deps()
    token = uuid.uuid4().hex[:8]
    # Owned labels only — never kpulla6_postgres / kpulla6_postgres_data.
    volume = f"kpulla6_126_named_{token}"
    lookalike = f"kpulla6_126_prefix_{LEGACY_PG16_VOLUME}_{token}"
    container = f"kpulla6_126_namedctr_{token}"
    user = f"kpulla6_126_own_{token}"
    db = f"kpulla6_126_db_{token}"
    password = f"named_{uuid.uuid4().hex}"
    port = _free_port()
    created_volumes: list[str] = []
    try:
        _run(
            [
                DOCKER,
                "volume",
                "create",
                "--label",
                "kpulla6.ticket=127",
                "--label",
                f"kpulla6.owned={volume}",
                volume,
            ]
        )
        created_volumes.append(volume)
        _run(
            [
                DOCKER,
                "volume",
                "create",
                "--label",
                "kpulla6.ticket=127",
                "--label",
                f"kpulla6.owned={lookalike}",
                lookalike,
            ]
        )
        created_volumes.append(lookalike)

        run = subprocess.run(
            [
                DOCKER,
                "run",
                "-d",
                "--rm",
                "--name",
                container,
                "--label",
                "kpulla6.ticket=127",
                "-e",
                f"POSTGRES_PASSWORD={password}",
                "-e",
                f"POSTGRES_USER={user}",
                "-e",
                f"POSTGRES_DB={db}",
                "-p",
                f"127.0.0.1:{port}:5432",
                "-v",
                f"{volume}:{PGDATA_MOUNT_DESTINATION}",
                PG17_IMAGE,
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert run.returncode == 0, run.stderr or run.stdout
        _wait_ready_plain(
            host="127.0.0.1",
            port=port,
            user=user,
            password=password,
            db=db,
        )

        inspect = subprocess.run(
            [
                DOCKER,
                "inspect",
                "--format",
                "{{json .HostConfig.Tmpfs}}|{{json .Mounts}}",
                container,
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        tmpfs_json, mounts_json = inspect.stdout.strip().split("|", 1)
        mounts = json.loads(mounts_json)
        assert isinstance(mounts, list)
        owned = [
            m
            for m in mounts
            if str(m.get("Destination") or "").rstrip("/")
            == PGDATA_MOUNT_DESTINATION.rstrip("/")
        ]
        assert len(owned) == 1
        assert owned[0].get("Type") == "volume"
        assert owned[0].get("Name") == volume

        # Owned disposable volume is not a production class — refuse as production target.
        with pytest.raises(BackupReplaceError, match="exactly"):
            parse_production_pgdata_volume(
                mounts_json=mounts_json, tmpfs_json=tmpfs_json
            )

        # Real Docker mount shape with rewritten exact PG17 volume Name is accepted;
        # major mismatch against PG16 class still refuses (upgrade protection).
        shaped = dict(owned[0])
        shaped["Name"] = PG17_FALLBACK_VOLUME
        parsed, kind = parse_production_pgdata_volume(mounts_json=[shaped], tmpfs_json={})
        assert parsed == PG17_FALLBACK_VOLUME
        assert kind == "named_volume"
        assert_production_volume_matches_major(volume_name=parsed, server_major=17)
        with pytest.raises(BackupReplaceError, match="mismatch|PostgreSQL 17 class"):
            assert_production_volume_matches_major(volume_name=parsed, server_major=16)

        # Lookalike volume Name embedding the legacy PG16 volume string still refuses.
        evil = dict(owned[0])
        evil["Name"] = lookalike
        with pytest.raises(BackupReplaceError, match="exactly"):
            parse_production_pgdata_volume(mounts_json=[evil], tmpfs_json={})
    finally:
        subprocess.run(
            [DOCKER, "rm", "-f", container], capture_output=True, check=False
        )
        for vol in created_volumes:
            subprocess.run(
                [DOCKER, "volume", "rm", "-f", vol], capture_output=True, check=False
            )
