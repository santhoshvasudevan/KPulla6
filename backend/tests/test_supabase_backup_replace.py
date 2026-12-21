"""#126 approved local-fallback replacement on disposable PostgreSQL.

Never uses Compose ``kpulla6_postgres``, never reads host ``.env``, never
contacts live Supabase or market-data providers. Harness destinations are
owned ``kpulla6_126_*`` only.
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

sys.path.insert(0, str(REPO_ROOT / "scripts" / "acceptance"))
from pg_tcp_readiness import wait_for_authenticated_select1  # noqa: E402
from supabase_backup_prepare_lib import PREPARED_STATUS  # noqa: E402
from supabase_backup_replace_lib import (  # noqa: E402
    COMPLETED_STATUS,
    content_revision_fingerprint,
    exclusive_backup_lock,
    list_completed_sets,
    resolve_completed_artifact_root,
)

DNS_ALIAS = "db.kpulla6-126.test"
ORACLE_CV = Decimal("1500.00")
ORACLE_CASH = Decimal("1000.00")
FALLBACK_CASH = Decimal("2000.00")
FALLBACK_CV = Decimal("3500.00")  # 10 * 150 + 2000 cash


@pytest.fixture
def hide_preexisting_runservers_for_synthetic_cutover(monkeypatch):
    """Hide preexisting runserver PIDs only for in-process synthetic cutover.

    Subprocess tests keep the real host table unless they explicitly launch
    the disposable harness launcher. This fixture is not autouse.
    """
    sys.path.insert(0, str(REPO_ROOT / "backend" / "tests"))
    import replace_runserver_isolation as isolation

    isolation.install_preexisting_runserver_filter_for_synthetic_fixture(monkeypatch)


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
        "DJANGO_SECRET_KEY": "kpulla6-126-replace-synthetic-not-secret",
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
            "/CN=KPulla6 126 CA",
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


def _start_tls_source(*, work: Path, token: str, network: str) -> dict:
    certs = _make_tls_certs(work)
    port = _free_port()
    name = f"kpulla6_126_src_{token}"
    owner = f"kpulla6_126_own_{token}"
    password = f"Ow n!{uuid.uuid4().hex[:8]} pass"
    db = f"kpulla6_126_src_{token}"
    backup_user = f"kpulla6_126_bak_{token}"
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
            "postgres:16",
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
    }
    _wait_ready_tls(cfg)
    return cfg


def _start_plain(*, name: str, user: str, password: str, db: str, port: int) -> str:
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


def _plain_connect(cfg: dict):
    return psycopg.connect(
        dbname=cfg["dbname"],
        user=cfg["owner"],
        password=cfg["owner_password"],
        host=cfg["host"],
        port=cfg["port"],
        connect_timeout=5,
    )


def _admin_sql_plain(cfg: dict, sql: str, params=None):
    with _plain_connect(cfg) as conn:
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
            note="synthetic deposit public. schema and COPY public.foo; SELECT 1",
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
            "portfolio_id": portfolio.id,
            "transaction_id": txn.id,
            "cash_eur": str(sum(
                (e.amount for e in CashLedgerEntry.objects.filter(currency="EUR")),
                Decimal("0"),
            )),
            "current_value": str(summary.current_value) if summary.current_value is not None else None,
            "username": user.username,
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


def _setup_backup_role_and_sentinel(cfg: dict) -> None:
    _admin_sql_tls(
        cfg,
        f"""
        DO $$
        BEGIN
          IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{cfg["backup_user"]}') THEN
            CREATE ROLE {cfg["backup_user"]} LOGIN PASSWORD '{cfg["backup_password"]}'
              NOSUPERUSER NOCREATEDB NOCREATEROLE;
          END IF;
        END$$;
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
            "KPULLA6_DB_TARGET": "supabase",  # unrelated selector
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
        "users": sql_fn(cfg, "SELECT username FROM auth_user ORDER BY id;") ,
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
    }


def _run_replace_with_pty(
    *,
    prepared: Path,
    env: dict,
    approve: bool = True,
    extra_input: str | None = None,
    timeout: float = 300.0,
    via_make: bool = False,
    on_approval_prompt=None,
    isolate_preexisting_runservers: bool = False,
) -> subprocess.CompletedProcess:
    """Drive replace on a PTY so intentional approval can be typed.

    ``isolate_preexisting_runservers`` is test-only: the launcher hides
    ``manage.py runserver`` PIDs that were already visible at start so a
    maintainer dev server does not block disposable restore. The production
    script and guard are unchanged. Negative tests that start their own
    runserver before launch leave this false and use the real process table.
    """
    master, slave = pty.openpty()
    run_env = dict(env)
    if via_make:
        cmd = [
            "make",
            "backup-supabase",
            f"REPLACE_PREPARED={prepared}",
            "--no-print-directory",
        ]
        if isolate_preexisting_runservers:
            cmd.append(f"PYTHON={REPLACE_ISOLATED}")
    elif isolate_preexisting_runservers:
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
        env=run_env,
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
                # Drain remaining.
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
                        if on_approval_prompt is not None:
                            on_approval_prompt()
                        if approve:
                            # Parse expected token from challenge lines.
                            expected = None
                            for line in text.splitlines():
                                stripped = line.strip()
                                if stripped.startswith("REPLACE "):
                                    expected = stripped
                            token = extra_input if extra_input is not None else expected
                            if not token:
                                token = ""
                            os.write(master, (token + "\n").encode("utf-8"))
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
def replace_world():
    if not DOCKER or not OPENSSL or not VENV_PYTHON.exists():
        pytest.skip("docker, openssl, and backend venv required")

    token = uuid.uuid4().hex[:8]
    # Prepare dump transport still requires owned kpulla6_125_* networks (#125).
    network = f"kpulla6_125_net_126_{token}"
    containers: list[str] = []
    work = REPO_ROOT / "tmp" / f"replace_126_{token}"
    work.mkdir(parents=True, exist_ok=False)
    prepare_root = REPO_ROOT / "backups" / "supabase-prepare"
    completed_root = REPO_ROOT / "backups" / "supabase-completed"
    prepare_root.mkdir(parents=True, exist_ok=True)
    completed_root.mkdir(parents=True, exist_ok=True)
    prepare_stamps: list[str] = []
    completed_stamps: list[str] = []

    _run([DOCKER, "network", "create", network])
    try:
        src = _start_tls_source(work=work, token=token, network=network)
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
            {
                **src,
                "host": src["hostaddr"],
            },
            username="cloud126",
            cash=ORACLE_CASH,
            price=Decimal("50.00"),
        )
        # migrate_and_seed used hostaddr via override — fix connect host for TLS admin
        assert Decimal(src_seed["cash_eur"]) == ORACLE_CASH
        assert Decimal(src_seed["current_value"]) == ORACLE_CV
        _setup_backup_role_and_sentinel(src)

        fb_seed = _migrate_and_seed(
            fallback,
            username="local126",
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
        ["make", "backup-supabase", "--no-print-directory"],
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


def test_make_default_remains_prepare_only():
    dry = subprocess.run(
        ["make", "-n", "backup-supabase"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert "supabase_backup_prepare.py" in dry
    assert "supabase_backup_replace.py" not in dry
    assert "docker compose" not in dry

    dry_replace = subprocess.run(
        ["make", "-n", "backup-supabase", "REPLACE_PREPARED=backups/supabase-prepare/x"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert "supabase_backup_replace.py" in dry_replace
    # Path must not be shell-interpolated into a quoted argv word.
    assert '--prepared "' not in dry_replace
    assert "KPULLA6_SUPABASE_REPLACE_PREPARED" in dry_replace or "_backup-supabase-replace" in dry_replace


def test_make_hostile_path_does_not_inject_shell(tmp_path):
    """Real Make with a literal hostile REPLACE_PREPARED must not execute metacharacters."""
    marker = tmp_path / "pwned"
    hostile = f"backups/supabase-prepare/nope; touch {marker}"
    result = subprocess.run(
        ["make", "backup-supabase", f"REPLACE_PREPARED={hostile}", "--no-print-directory"],
        cwd=str(REPO_ROOT),
        env=_scrub(
            {
                "KPULLA6_SUPABASE_BACKUP_SKIP_DOTENV": "1",
                "KPULLA6_SUPABASE_REPLACE_HARNESS": "1",
                # Incomplete harness so replace fails closed after Make handoff.
                "KPULLA6_SUPABASE_REPLACE_CONTAINER_NAME": "kpulla6_126_missing",
            }
        ),
        capture_output=True,
        text=True,
        check=False,
    )
    assert not marker.exists(), "Make must not shell-evaluate REPLACE_PREPARED"
    assert result.returncode != 0
    combined = result.stdout + result.stderr
    assert "touch" not in combined.lower() or "pwned" not in combined


def test_make_value_export_does_not_expand_shell_function(tmp_path):
    """Env-imported REPLACE_PREPARED with $(shell …) must not run via $(value)."""
    marker = tmp_path / "make_shell_sentinel"
    # Import via environment so Make stores the raw $(shell …) text; $(value …)
    # must export without recursive expansion (no sentinel created).
    env = _scrub(
        {
            "KPULLA6_SUPABASE_BACKUP_SKIP_DOTENV": "1",
            "KPULLA6_SUPABASE_REPLACE_HARNESS": "1",
            "KPULLA6_SUPABASE_REPLACE_CONTAINER_NAME": "kpulla6_126_missing",
            "REPLACE_PREPARED": (
                f"backups/supabase-prepare/nope$(shell touch {marker})"
            ),
        }
    )
    result = subprocess.run(
        ["make", "backup-supabase", "--no-print-directory"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert not marker.exists(), "Make must not expand $(shell) in REPLACE_PREPARED"
    assert result.returncode != 0


def test_replace_happy_path_and_source_unchanged(replace_world):
    world = replace_world
    src_before = _fingerprint(world["src"], tls=True)
    fb_before = _fingerprint(world["fallback"], tls=False)
    assert "local126" in [r[0] for r in fb_before["users"]]

    stamp = _unique_stamp(1)
    artifact = _run_prepare(world, stamp=stamp)
    completed_stamp = _unique_stamp(11)
    world["completed_stamps"].append(completed_stamp)

    env = _replace_env(world["fallback"], stamp=completed_stamp)
    result = _run_replace_with_pty(
        prepared=artifact,
        env=env,
        approve=True,
        isolate_preexisting_runservers=True,
    )
    combined = result.stdout + result.stderr
    assert result.returncode == 0, combined
    assert COMPLETED_STATUS in combined
    assert "completed_backup_set: true" in combined
    assert world["fallback"]["owner_password"] not in combined
    assert "postgres://" not in combined

    set_dir = world["completed_root"] / completed_stamp
    manifest = json.loads((set_dir / "manifest.json").read_text())
    assert manifest["status"] == COMPLETED_STATUS
    assert manifest["completed_backup_set"] is True
    assert manifest["cloud_dump_sha256"]
    assert manifest["local_pre_sha256"]
    assert (set_dir / "cloud" / "app_public.dump.sql").is_file()
    assert (set_dir / "local-pre" / "local_pre.dump.sql").is_file()
    assert stat.S_IMODE((set_dir / "manifest.json").stat().st_mode) == 0o600

    fb_after = _fingerprint(world["fallback"], tls=False)
    assert Decimal(fb_after["cash"]) == ORACLE_CASH
    assert Decimal(fb_after["price"]) == Decimal("50.00")
    usernames = [r[0] for r in fb_after["users"]]
    assert "cloud126" in usernames
    assert "local126" not in usernames
    # COPY payload text containing "public." must survive restore unchanged.
    notes = _admin_sql_plain(
        world["fallback"],
        "SELECT note FROM cash_ledger_entries WHERE note LIKE '%public.%' ORDER BY id",
    )
    assert notes and "public. schema" in notes[0][0]
    assert "COPY public.foo" in notes[0][0]
    # App connector/login works after durable open.
    with _plain_connect(world["fallback"]) as conn:
        assert conn.execute("SELECT COUNT(*) FROM auth_user").fetchone()[0] >= 1

    assert _fingerprint(world["src"], tls=True)["txn"] == src_before["txn"]
    assert _fingerprint(world["src"], tls=True)["cash"] == src_before["cash"]


def test_rejected_approval_leaves_fallback_unchanged(replace_world):
    world = replace_world
    fb_before = _fingerprint(world["fallback"], tls=False)
    stamp = _unique_stamp(2)
    artifact = _run_prepare(world, stamp=stamp)
    completed_stamp = _unique_stamp(12)
    world["completed_stamps"].append(completed_stamp)
    env = _replace_env(world["fallback"], stamp=completed_stamp)
    result = _run_replace_with_pty(
        prepared=artifact,
        env=env,
        approve=False,
        isolate_preexisting_runservers=True,
    )
    assert result.returncode != 0
    assert "unchanged" in (result.stdout + result.stderr).lower()
    assert _fingerprint(world["fallback"], tls=False) == fb_before
    # Incomplete marker; not a completed set.
    sets = list_completed_sets(world["completed_root"])
    assert all(s["stamp"] != completed_stamp for s in sets)
    assert (world["completed_root"] / completed_stamp / "INCOMPLETE").exists()


def test_active_session_refuses_replacement(replace_world):
    world = replace_world
    fb_before = _fingerprint(world["fallback"], tls=False)
    stamp = _unique_stamp(3)
    artifact = _run_prepare(world, stamp=stamp)
    completed_stamp = _unique_stamp(13)
    world["completed_stamps"].append(completed_stamp)
    env = _replace_env(world["fallback"], stamp=completed_stamp)

    # Hold an open session simulating local Django/admin work.
    blocker = _plain_connect(world["fallback"])
    blocker.execute("SELECT 1")
    try:
        result = _run_replace_with_pty(
            prepared=artifact,
            env=env,
            approve=True,
            isolate_preexisting_runservers=True,
        )
        combined = (result.stdout + result.stderr).lower()
        assert result.returncode != 0
        assert "other sessions are active" in combined
        assert _fingerprint(world["fallback"], tls=False) == fb_before
    finally:
        blocker.close()


def _start_synthetic_django_runserver(
    *, port: int, manage_py: Path | None = None, cwd: Path | None = None
) -> subprocess.Popen:
    """Owned runserver with SQLite only (no destination DB session / no live .env)."""
    env = _scrub(
        {
            "DJANGO_TEST_USE_SQLITE": "1",
            "DJANGO_SETTINGS_MODULE": "config.settings",
            "DJANGO_SECRET_KEY": "kpulla6-126-django-guard-synthetic",
            "KPULLA6_SUPPRESS_DB_TARGET_BANNER": "1",
            "KPULLA6_DB_TARGET": "local",
            "PYTHONPATH": str(BACKEND),
        }
    )
    manage = manage_py or (BACKEND / "manage.py")
    workdir = cwd or BACKEND
    proc = subprocess.Popen(
        [
            str(VENV_PYTHON),
            str(manage),
            "runserver",
            f"127.0.0.1:{port}",
            "--noreload",
        ],
        cwd=str(workdir),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.time() + 30.0
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError("synthetic Django runserver exited early")
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.2)
            try:
                sock.connect(("127.0.0.1", port))
                return proc
            except OSError:
                time.sleep(0.2)
    proc.kill()
    raise RuntimeError("synthetic Django runserver failed to listen")


def _stop_synthetic_django(proc: subprocess.Popen | None) -> None:
    if proc is None:
        return
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


def test_running_django_without_db_session_refuses_before_prompt(replace_world):
    """Real manage.py runserver on a custom port (SQLite) must refuse before approval."""
    world = replace_world
    fb_before = _fingerprint(world["fallback"], tls=False)
    stamp = _unique_stamp(7)
    artifact = _run_prepare(world, stamp=stamp)
    completed_stamp = _unique_stamp(17)
    world["completed_stamps"].append(completed_stamp)
    env = _replace_env(world["fallback"], stamp=completed_stamp)
    port = _free_port()
    django_proc = None
    try:
        django_proc = _start_synthetic_django_runserver(port=port)
        # No destination DB session from this backend (SQLite-only).
        sessions = _admin_sql_plain(
            world["fallback"],
            "SELECT COUNT(*) FROM pg_stat_activity "
            "WHERE datname = current_database() AND pid <> pg_backend_pid()",
        )[0][0]
        assert int(sessions) == 0
        result = _run_replace_with_pty(prepared=artifact, env=env, approve=True)
        combined = (result.stdout + result.stderr).lower()
        assert result.returncode != 0
        assert "django" in combined
        assert "approval>" not in combined
        # Must not dump raw process argv / secrets (generic stop guidance is OK).
        assert "django_secret" not in combined
        assert str(port) not in (result.stdout + result.stderr)
        assert _fingerprint(world["fallback"], tls=False) == fb_before
    finally:
        _stop_synthetic_django(django_proc)


def test_django_appearing_during_approval_refuses_before_writes(replace_world):
    """Django started in the approval window is caught before staging/cutover."""
    world = replace_world
    fb_before = _fingerprint(world["fallback"], tls=False)
    stamp = _unique_stamp(8)
    artifact = _run_prepare(world, stamp=stamp)
    completed_stamp = _unique_stamp(18)
    world["completed_stamps"].append(completed_stamp)
    env = _replace_env(world["fallback"], stamp=completed_stamp)
    port = _free_port()
    django_proc = {"proc": None}

    def start_during_approval():
        django_proc["proc"] = _start_synthetic_django_runserver(port=port)

    try:
        result = _run_replace_with_pty(
            prepared=artifact,
            env=env,
            approve=True,
            on_approval_prompt=start_during_approval,
            isolate_preexisting_runservers=True,
        )
        combined = (result.stdout + result.stderr).lower()
        assert result.returncode != 0
        assert "django" in combined
        assert COMPLETED_STATUS not in (result.stdout + result.stderr)
        assert _fingerprint(world["fallback"], tls=False) == fb_before
    finally:
        _stop_synthetic_django(django_proc["proc"])


def test_django_from_other_worktree_path_refuses_replacement(replace_world, tmp_path):
    """manage.py runserver from a different temp path must refuse (shared Compose DB)."""
    world = replace_world
    fb_before = _fingerprint(world["fallback"], tls=False)
    stamp = _unique_stamp(9)
    artifact = _run_prepare(world, stamp=stamp)
    completed_stamp = _unique_stamp(19)
    world["completed_stamps"].append(completed_stamp)
    env = _replace_env(world["fallback"], stamp=completed_stamp)

    other_backend = tmp_path / "kpulla6-other-worktree" / "backend"
    other_backend.mkdir(parents=True)
    other_manage = other_backend / "manage.py"
    # Genuine different path: copy manage.py bytes; no live .env in this tree.
    shutil.copy(BACKEND / "manage.py", other_manage)
    assert other_manage.resolve() != (BACKEND / "manage.py").resolve()
    assert REPO_ROOT.resolve() not in other_manage.resolve().parents

    port = _free_port()
    django_proc = None
    try:
        django_proc = _start_synthetic_django_runserver(
            port=port, manage_py=other_manage, cwd=other_backend
        )
        result = _run_replace_with_pty(prepared=artifact, env=env, approve=True)
        combined = (result.stdout + result.stderr).lower()
        assert result.returncode != 0
        assert "django" in combined or "runserver" in combined
        assert "approval>" not in combined
        assert str(other_manage) not in (result.stdout + result.stderr)
        assert _fingerprint(world["fallback"], tls=False) == fb_before
    finally:
        _stop_synthetic_django(django_proc)


def test_concurrent_lock_refuses_second_operation(replace_world):
    world = replace_world
    completed_root = resolve_completed_artifact_root(REPO_ROOT, None)
    stamp = _unique_stamp(4)
    artifact = _run_prepare(world, stamp=stamp)
    completed_stamp = _unique_stamp(14)
    world["completed_stamps"].append(completed_stamp)
    env = _replace_env(world["fallback"], stamp=completed_stamp)
    fb_before = _fingerprint(world["fallback"], tls=False)

    with exclusive_backup_lock(completed_root):
        result = _run_replace_with_pty(
            prepared=artifact, env=env, approve=True, timeout=60.0
        )
        assert result.returncode != 0
        assert "exclusive lock" in (result.stdout + result.stderr).lower()
    assert _fingerprint(world["fallback"], tls=False) == fb_before


def test_retention_keeps_latest_three_after_four_successes(replace_world):
    world = replace_world
    # Four successful prepare+replace cycles; only latest three completed sets remain.
    for i in range(4):
        pstamp = _unique_stamp(20 + i)
        artifact = _run_prepare(world, stamp=pstamp)
        cstamp = _unique_stamp(40 + i)
        world["completed_stamps"].append(cstamp)
        # Mutate fallback between cycles so local-pre differs; source stays oracle.
        if i > 0:
            _admin_sql_plain(
                world["fallback"],
                "UPDATE historical_prices SET close_price = close_price WHERE asset_symbol='AAPL'",
            )
        env = _replace_env(world["fallback"], stamp=cstamp)
        # Slight delay so success_time_utc ordering is stable.
        time.sleep(1.1)
        result = _run_replace_with_pty(
            prepared=artifact,
            env=env,
            approve=True,
            isolate_preexisting_runservers=True,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert COMPLETED_STATUS in (result.stdout + result.stderr)

    sets = list_completed_sets(world["completed_root"])
    # Only count sets created in this test (filter by our stamps).
    ours = [s for s in sets if s["stamp"] in world["completed_stamps"]]
    assert len(ours) == 3
    # Oldest of the four must be pruned.
    assert world["completed_stamps"][0] not in {s["stamp"] for s in ours}
    for stamp in world["completed_stamps"][1:]:
        assert stamp in {s["stamp"] for s in ours}
        set_dir = world["completed_root"] / stamp
        assert (set_dir / "cloud" / "app_public.dump.sql").is_file()
        assert (set_dir / "local-pre" / "local_pre.dump.sql").is_file()

    # Failed attempt must not evict last good sets.
    pstamp = _unique_stamp(30)
    artifact = _run_prepare(world, stamp=pstamp)
    cstamp = _unique_stamp(50)
    world["completed_stamps"].append(cstamp)
    env = _replace_env(world["fallback"], stamp=cstamp)
    fail = _run_replace_with_pty(
        prepared=artifact,
        env=env,
        approve=False,
        isolate_preexisting_runservers=True,
    )
    assert fail.returncode != 0
    ours_after = [
        s
        for s in list_completed_sets(world["completed_root"])
        if s["stamp"] in world["completed_stamps"]
    ]
    assert len(ours_after) == 3


def test_stale_approval_token_leaves_fallback_unchanged(replace_world):
    world = replace_world
    fb_before = _fingerprint(world["fallback"], tls=False)
    stamp = _unique_stamp(5)
    artifact = _run_prepare(world, stamp=stamp)
    completed_stamp = _unique_stamp(15)
    world["completed_stamps"].append(completed_stamp)
    env = _replace_env(world["fallback"], stamp=completed_stamp)
    result = _run_replace_with_pty(
        prepared=artifact,
        env=env,
        approve=True,
        extra_input=f"REPLACE {world['fallback']['dbname']} {'0' * 12}",
        isolate_preexisting_runservers=True,
    )
    assert result.returncode != 0
    assert "unchanged" in (result.stdout + result.stderr).lower()
    assert _fingerprint(world["fallback"], tls=False) == fb_before


def test_mismatched_harness_port_refuses_before_write(replace_world):
    world = replace_world
    fb_before = _fingerprint(world["fallback"], tls=False)
    stamp = _unique_stamp(6)
    artifact = _run_prepare(world, stamp=stamp)
    completed_stamp = _unique_stamp(16)
    world["completed_stamps"].append(completed_stamp)
    env = _replace_env(world["fallback"], stamp=completed_stamp)
    # Adversarial: claim a different loopback port than the inspected publish.
    env["KPULLA6_SUPABASE_REPLACE_DB_PORT"] = "1"
    result = _run_replace_with_pty(prepared=artifact, env=env, approve=True)
    assert result.returncode != 0
    assert "port" in (result.stdout + result.stderr).lower()
    assert _fingerprint(world["fallback"], tls=False) == fb_before


def _cutover_fixtures(world, *, stamp_suffix: int):
    """Prepare artifact + completed set dir + dest identity for in-process cutover seams."""
    import importlib

    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    replace_mod = importlib.import_module("supabase_backup_replace")
    pstamp = _unique_stamp(stamp_suffix)
    artifact = _run_prepare(world, stamp=pstamp)
    cstamp = _unique_stamp(stamp_suffix + 10)
    world["completed_stamps"].append(cstamp)
    set_dir = world["completed_root"] / cstamp
    set_dir.mkdir(parents=True, exist_ok=False)
    os.chmod(set_dir, 0o700)
    cloud = set_dir / "cloud"
    cloud.mkdir()
    dump = cloud / "app_public.dump.sql"
    shutil.copy(artifact / "app_public.dump.sql", dump)
    os.chmod(dump, 0o600)

    prev = {k: os.environ.get(k) for k in _replace_env(world["fallback"])}
    for k, v in _replace_env(world["fallback"], stamp=cstamp).items():
        os.environ[k] = v
    try:
        dest, password = replace_mod.resolve_local_fallback_destination(os.environ)
        as_of = time.strftime("%Y-%m-%d")
        prepared_evidence = replace_mod._verify_dump_via_scratch(
            dest, password=password, dump_path=dump, as_of_iso=as_of
        )
        tables = list(prepared_evidence["table_row_counts"].keys())
        with replace_mod._connect_plain(
            dbname=dest.database_name,
            user=dest.owner_user,
            password=password,
            host=dest.host,
            port=dest.port,
        ) as conn:
            conn.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
            local_ev = replace_mod._collect_sql_evidence(conn, tables=tables)
            conn.execute("COMMIT")
        revision = content_revision_fingerprint(
            table_row_counts=local_ev["table_row_counts"],
            table_row_digests=local_ev["table_row_digests"],
            sequence_last_values=local_ev["sequence_last_values"],
        )
        return {
            "replace_mod": replace_mod,
            "dest": dest,
            "password": password,
            "dump": dump,
            "prepared_evidence": prepared_evidence,
            "tables": tables,
            "as_of": prepared_evidence.get("valuation_as_of") or as_of,
            "revision": revision,
            "set_dir": set_dir,
            "cstamp": cstamp,
        }
    finally:
        for k, v in prev.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def test_second_schema_rename_failure_rolls_back(
    replace_world, hide_preexisting_runservers_for_synthetic_cutover
):
    """Prove transactional schema swap rolls back when the second rename fails."""
    world = replace_world
    fb_before = _fingerprint(world["fallback"], tls=False)
    for k, v in _replace_env(world["fallback"]).items():
        os.environ[k] = v
    fx = _cutover_fixtures(world, stamp_suffix=70)
    replace_mod = fx["replace_mod"]

    def boom(conn, *, incoming, outgoing):
        raise RuntimeError("induced second-rename failure")

    with pytest.raises(Exception):
        replace_mod.transactional_schema_cutover(
            fx["dest"],
            password=fx["password"],
            prepared_dump=fx["dump"],
            prepared_sql_evidence=fx["prepared_evidence"],
            tables=fx["tables"],
            as_of_iso=fx["as_of"],
            content_revision=fx["revision"],
            set_dir=fx["set_dir"],
            secrets=[fx["password"]],
            swap_hook=boom,
        )
    assert _fingerprint(world["fallback"], tls=False) == fb_before
    assert (fx["set_dir"] / "recovery_journal.json").is_file()


def test_post_swap_verify_failure_restores_old_and_no_completed_set(
    replace_world, hide_preexisting_runservers_for_synthetic_cutover
):
    world = replace_world
    fb_before = _fingerprint(world["fallback"], tls=False)
    for k, v in _replace_env(world["fallback"]).items():
        os.environ[k] = v
    fx = _cutover_fixtures(world, stamp_suffix=80)
    replace_mod = fx["replace_mod"]

    def boom():
        raise RuntimeError("induced post-swap verify failure")

    with pytest.raises(Exception):
        replace_mod.transactional_schema_cutover(
            fx["dest"],
            password=fx["password"],
            prepared_dump=fx["dump"],
            prepared_sql_evidence=fx["prepared_evidence"],
            tables=fx["tables"],
            as_of_iso=fx["as_of"],
            content_revision=fx["revision"],
            set_dir=fx["set_dir"],
            secrets=[fx["password"]],
            post_swap_verify_hook=boom,
        )
    assert _fingerprint(world["fallback"], tls=False) == fb_before
    assert all(
        s["stamp"] != fx["cstamp"] for s in list_completed_sets(world["completed_root"])
    )


def test_manifest_publish_failure_restores_old(
    replace_world, hide_preexisting_runservers_for_synthetic_cutover
):
    """After successful swap, failed completed publication must restore old public."""
    world = replace_world
    fb_before = _fingerprint(world["fallback"], tls=False)
    for k, v in _replace_env(world["fallback"]).items():
        os.environ[k] = v
    fx = _cutover_fixtures(world, stamp_suffix=90)
    replace_mod = fx["replace_mod"]
    # Pin as_of to the scratch evidence date (UTC may differ from local strftime).
    fx["as_of"] = fx["prepared_evidence"]["valuation_as_of"]
    cutover = replace_mod.transactional_schema_cutover(
        fx["dest"],
        password=fx["password"],
        prepared_dump=fx["dump"],
        prepared_sql_evidence=fx["prepared_evidence"],
        tables=fx["tables"],
        as_of_iso=fx["as_of"],
        content_revision=fx["revision"],
        set_dir=fx["set_dir"],
        secrets=[fx["password"]],
    )
    hold = cutover.pop("hold_conn", None)
    assert cutover.get("fenced") is True
    # While still fenced, late writers must be refused (between swap and open).
    replace_mod._assert_new_connections_refused(fx["dest"], fx["password"])
    try:
        replace_mod._rollback_schema_swap(
            fx["dest"],
            password=fx["password"],
            outgoing_schema=cutover["outgoing_schema"],
            incoming_name=f"{cutover['incoming_schema']}_orphan",
            set_dir=fx["set_dir"],
            secrets=[fx["password"]],
            hold_conn=hold,
            still_fenced=True,
        )
    finally:
        if hold is not None:
            hold.close()
    assert _fingerprint(world["fallback"], tls=False) == fb_before
    assert all(
        s["stamp"] != fx["cstamp"] for s in list_completed_sets(world["completed_root"])
    )
    # After confirmed rollback, connections must work again.
    with _plain_connect(world["fallback"]) as conn:
        conn.execute("SELECT 1")


def test_late_writer_refused_between_swap_and_verify(
    replace_world, hide_preexisting_runservers_for_synthetic_cutover
):
    """Real late connection after swap (still fenced) must fail closed."""
    world = replace_world
    fb_before = _fingerprint(world["fallback"], tls=False)
    for k, v in _replace_env(world["fallback"]).items():
        os.environ[k] = v
    fx = _cutover_fixtures(world, stamp_suffix=95)
    replace_mod = fx["replace_mod"]
    fx["as_of"] = fx["prepared_evidence"]["valuation_as_of"]
    seen = {"refused": False}

    def between(dest, password):
        replace_mod._assert_new_connections_refused(dest, password)
        seen["refused"] = True

    cutover = replace_mod.transactional_schema_cutover(
        fx["dest"],
        password=fx["password"],
        prepared_dump=fx["dump"],
        prepared_sql_evidence=fx["prepared_evidence"],
        tables=fx["tables"],
        as_of_iso=fx["as_of"],
        content_revision=fx["revision"],
        set_dir=fx["set_dir"],
        secrets=[fx["password"]],
        between_swap_and_verify_hook=between,
    )
    hold = cutover.pop("hold_conn", None)
    try:
        assert seen["refused"] is True
        assert cutover.get("fenced") is True
        journal = json.loads((fx["set_dir"] / "recovery_journal.json").read_text())
        assert journal.get("fence_active") is True
        # Roll back under fence to leave destination clean for other tests.
        replace_mod._rollback_schema_swap(
            fx["dest"],
            password=fx["password"],
            outgoing_schema=cutover["outgoing_schema"],
            incoming_name=f"{cutover['incoming_schema']}_orphan",
            set_dir=fx["set_dir"],
            secrets=[fx["password"]],
            hold_conn=hold,
            still_fenced=True,
        )
    finally:
        if hold is not None:
            hold.close()
    assert _fingerprint(world["fallback"], tls=False) == fb_before


def test_wildcard_publish_accepted_for_compose_shape_and_harness_refuses(replace_world):
    """Compose-like 0.0.0.0 publish is OK for production inspect; harness still needs loopback."""
    import importlib

    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    replace_mod = importlib.import_module("supabase_backup_replace")
    token = uuid.uuid4().hex[:8]
    name = f"kpulla6_126_wild_{token}"
    port = _free_port()
    user = f"kpulla6_126_own_{token}"
    password = f"Wild!{token}"
    db = f"kpulla6_126_wild_{token}"
    containers = []
    try:
        # Mimic docker-compose.yml `5432:5432` wildcard HostIp (not 127.0.0.1-only).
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
                f"{port}:5432",
                "postgres:16",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert run.returncode == 0, run.stderr
        cid = run.stdout.strip()
        containers.append(name)
        _wait_ready_plain(
            host="127.0.0.1",
            port=port,
            user=user,
            password=password,
            db=db,
        )
        # Production-shaped inspect: wildcard allowed; client still uses 127.0.0.1.
        published = replace_mod._inspect_published_port(
            cid, require_explicit_loopback=False
        )
        assert published == str(port)
        replace_mod._match_host_sql_identity(
            dest_host="127.0.0.1",
            dest_port=published,
            dbname=db,
            user=user,
            password=password,
            expected=replace_mod._exec_sql_identity(
                cid, user=user, dbname=db, password=password
            ),
        )
        # Harness must refuse wildcard-only publish.
        with pytest.raises(Exception, match="loopback"):
            replace_mod._inspect_published_port(cid, require_explicit_loopback=True)
        # Default Compose-shaped inspect JSON (empty HostIp + 0.0.0.0) parses cleanly.
        entries = replace_mod._parse_published_5432_bindings(
            json.dumps(
                [
                    {"HostIp": "0.0.0.0", "HostPort": str(port)},
                    {"HostIp": "::", "HostPort": str(port)},
                ]
            ),
            json.dumps({"5432/tcp": [{"HostIp": "", "HostPort": str(port)}]}),
        )
        assert entries and {e["HostPort"] for e in entries} == {str(port)}
    finally:
        for cname in containers:
            subprocess.run([DOCKER, "rm", "-f", cname], capture_output=True, check=False)


def test_non_local_hostip_publish_refused(monkeypatch):
    """Specific non-loopback HostIp must be refused (mismatched endpoint)."""
    import importlib
    from types import SimpleNamespace

    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    replace_mod = importlib.import_module("supabase_backup_replace")

    def fake_run(cmd, **kwargs):
        ports = json.dumps([{"HostIp": "192.168.1.9", "HostPort": "5432"}])
        return SimpleNamespace(returncode=0, stdout=f"{ports}|null", stderr="")

    monkeypatch.setattr(replace_mod, "_run", fake_run)
    with pytest.raises(replace_mod.BackupReplaceError, match="not loopback/wildcard"):
        replace_mod._inspect_published_port("deadbeef", require_explicit_loopback=False)


def test_happy_path_via_make_export(replace_world):
    world = replace_world
    stamp = _unique_stamp(10)
    artifact = _run_prepare(world, stamp=stamp)
    completed_stamp = _unique_stamp(20)
    world["completed_stamps"].append(completed_stamp)
    env = _replace_env(world["fallback"], stamp=completed_stamp)
    result = _run_replace_with_pty(
        prepared=artifact,
        env=env,
        approve=True,
        via_make=True,
        isolate_preexisting_runservers=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert COMPLETED_STATUS in (result.stdout + result.stderr)
    fb_after = _fingerprint(world["fallback"], tls=False)
    assert Decimal(fb_after["cash"]) == ORACLE_CASH
