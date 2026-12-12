"""#125 Supabase backup prepare acceptance on disposable PostgreSQL.

Synthetic TLS source + independent fallback watcher + real prepare entrypoint.
Never uses Compose ``kpulla6_postgres``, never reads host ``.env``, never
contacts live Supabase or market-data providers.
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
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND = REPO_ROOT / "backend"
VENV_PYTHON = BACKEND / ".venv" / "bin" / "python3"
PREPARE = REPO_ROOT / "scripts" / "supabase_backup_prepare.py"
DOCKER = shutil.which("docker")
OPENSSL = shutil.which("openssl")

sys.path.insert(0, str(REPO_ROOT / "scripts" / "acceptance"))
from supabase_backup_prepare_lib import (  # noqa: E402
    PREPARED_STATUS,
    BackupPrepareError,
    compare_prepare_evidence,
)

ORACLE = {
    "cash_eur": Decimal("1000.00"),
    "expected_current_value_eur": Decimal("1500.00"),
    "transaction_count": 1,
    "cash_ledger_count": 2,
}


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _run(cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, check=True, capture_output=True, text=True, **kwargs)


def _wait_ready(name: str, user: str, db: str, timeout: float = 60.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        probe = subprocess.run(
            [DOCKER, "exec", name, "pg_isready", "-U", user, "-d", db],
            capture_output=True,
            text=True,
            check=False,
        )
        if probe.returncode == 0:
            return
        time.sleep(0.4)
    raise RuntimeError(f"database {name} not ready")


def _scrub(env: dict) -> dict:
    cleaned = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", str(REPO_ROOT)),
        "PYTHONPATH": str(BACKEND),
        "DJANGO_SETTINGS_MODULE": "config.settings",
        "DJANGO_SECRET_KEY": "kpulla6-125-synthetic-not-secret",
        "KPULLA6_SUPPRESS_DB_TARGET_BANNER": "1",
        "KPULLA6_SUPABASE_BACKUP_SKIP_DOTENV": "1",
    }
    cleaned.update(env)
    for key in list(os.environ):
        if key.startswith("PG") or key in {
            "DATABASE_URL",
            "POSTGRES_DB",
            "POSTGRES_USER",
            "POSTGRES_PASSWORD",
            "POSTGRES_HOST",
            "POSTGRES_PORT",
        }:
            cleaned.setdefault(key, "")
            cleaned.pop(key, None)
    return cleaned


def _start_plain(*, name: str, user: str, password: str, db: str, port: int) -> None:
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


def _start_tls_source(work: Path, *, token: str) -> dict:
    certs_ro = work / "certs-ro"
    certs_ro.mkdir(parents=True, exist_ok=True)
    ca_key = work / "ca.key"
    ca_crt = work / "ca.crt"
    server_key = work / "server.key"
    server_csr = work / "server.csr"
    server_crt = work / "server.crt"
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
            "/CN=KPulla6 125 CA",
        ]
    )
    # CN=127.0.0.1 so Django verify-full works without hostaddr.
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

    port = _free_port()
    name = f"kpulla6_125_src_{token}"
    owner = f"kpulla6_125_own_{token}"
    password = f"own_{uuid.uuid4().hex}"
    db = f"kpulla6_125_src_{token}"
    backup_user = f"kpulla6_125_bak_{token}"
    backup_password = f"bak_{uuid.uuid4().hex}"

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
            f"POSTGRES_USER={owner}",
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
        raise RuntimeError(run.stderr or run.stdout)
    _wait_ready(name, owner, db)
    return {
        "container": name,
        "owner": owner,
        "owner_password": password,
        "dbname": db,
        "host": "127.0.0.1",
        "port": str(port),
        "ca_crt": str(ca_crt),
        "backup_user": backup_user,
        "backup_password": backup_password,
    }


def _admin_sql(cfg: dict, sql: str):
    with psycopg.connect(
        dbname=cfg["dbname"],
        user=cfg["owner"],
        password=cfg["owner_password"],
        host=cfg["host"],
        port=cfg["port"],
        sslmode="verify-full",
        sslrootcert=cfg["ca_crt"],
        gssencmode="disable",
        connect_timeout=5,
    ) as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute(sql)
            if cur.description:
                return cur.fetchall()
            return None


def _local_env(cfg: dict) -> dict:
    return _scrub(
        {
            "KPULLA6_DB_TARGET": "local",
            "KPULLA6_LOCAL_DB_NAME": cfg["dbname"],
            "KPULLA6_LOCAL_DB_USER": cfg["owner"],
            "KPULLA6_LOCAL_DB_PASSWORD": cfg["owner_password"],
            "KPULLA6_LOCAL_DB_HOST": cfg["host"],
            "KPULLA6_LOCAL_DB_PORT": cfg["port"],
        }
    )


def _migrate(env: dict) -> None:
    result = subprocess.run(
        [str(VENV_PYTHON), "manage.py", "migrate", "--noinput"],
        cwd=str(BACKEND),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _seed_synthetic_book(env: dict) -> dict:
    script = textwrap.dedent(
        """\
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
            username="prepare125",
            email="prepare125@example.com",
            password="unused-synthetic",
        )
        portfolio = Portfolio.objects.create(
            user=user,
            name="Prepare Portfolio",
            base_currency="EUR",
            is_default=True,
            cash_aware_enabled=True,
        )
        CashLedgerEntry.objects.create(
            portfolio=portfolio,
            date=date(2024, 1, 1),
            currency="EUR",
            entry_type=CashEntryType.CASH_DEPOSIT,
            amount=Decimal("1500.00"),
            note="synthetic deposit",
        )
        txn = Transaction.objects.create(
            portfolio=portfolio,
            asset_symbol="AAPL",
            date=date(2024, 2, 1),
            type="BUY",
            quantity=Decimal("10"),
            price_per_share=Decimal("50.00"),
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
            close_price=Decimal("50.00"),
            currency="EUR",
            source="synthetic",
        )
        scope = resolve_portfolio_scope(user=user, portfolio_id=portfolio.id)
        summary = build_portfolio_summary(
            scope=scope, include_timeseries=False, display_currency="EUR", user=user
        )
        print(json.dumps({
            "user_id": user.id,
            "portfolio_id": portfolio.id,
            "transaction_id": txn.id,
            "cash_eur": str(sum(
                (e.amount for e in CashLedgerEntry.objects.filter(currency="EUR")),
                Decimal("0"),
            )),
            "current_value": str(summary.current_value) if summary.current_value is not None else None,
        }))
        """
    )
    result = subprocess.run(
        [str(VENV_PYTHON), "-c", script],
        cwd=str(BACKEND),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


def _setup_backup_role_and_sentinel(cfg: dict) -> None:
    backup_user = cfg["backup_user"]
    backup_password = cfg["backup_password"]
    _admin_sql(
        cfg,
        f"""
        DO $$
        BEGIN
          IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{backup_user}') THEN
            CREATE ROLE {backup_user} LOGIN PASSWORD '{backup_password}'
              NOSUPERUSER NOCREATEDB NOCREATEROLE;
          END IF;
        END$$;
        GRANT CONNECT ON DATABASE "{cfg["dbname"]}" TO "{backup_user}";
        GRANT USAGE ON SCHEMA public TO "{backup_user}";
        GRANT SELECT ON ALL TABLES IN SCHEMA public TO "{backup_user}";
        GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO "{backup_user}";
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


@pytest.fixture
def prepare_harness(tmp_path):
    if not DOCKER or not OPENSSL or not VENV_PYTHON.exists():
        pytest.skip("docker, openssl, and backend venv required")

    token = uuid.uuid4().hex[:8]
    containers: list[str] = []
    work = REPO_ROOT / "tmp" / f"prepare_125_{token}"
    work.mkdir(parents=True, exist_ok=False)
    artifacts = work / "artifacts"
    artifacts.mkdir()

    try:
        src = _start_tls_source(work, token=token)
        containers.append(src["container"])

        # Independent fallback watcher (must remain unchanged).
        fb_token = uuid.uuid4().hex[:8]
        fallback = {
            "container": f"kpulla6_125_fb_{fb_token}",
            "dbname": f"kpulla6_125_fb_{fb_token}",
            "owner": f"kpulla6_125_own_{fb_token}",
            "owner_password": f"fb_{uuid.uuid4().hex}",
            "host": "127.0.0.1",
            "port": str(_free_port()),
        }
        _start_plain(
            name=fallback["container"],
            user=fallback["owner"],
            password=fallback["owner_password"],
            db=fallback["dbname"],
            port=int(fallback["port"]),
        )
        containers.append(fallback["container"])
        _wait_ready(fallback["container"], fallback["owner"], fallback["dbname"])
        with psycopg.connect(
            dbname=fallback["dbname"],
            user=fallback["owner"],
            password=fallback["owner_password"],
            host=fallback["host"],
            port=fallback["port"],
            connect_timeout=5,
        ) as conn:
            conn.autocommit = True
            conn.execute("CREATE TABLE public.fallback_marker (id int PRIMARY KEY)")
            conn.execute("INSERT INTO public.fallback_marker (id) VALUES (42)")

        # Migrate/seed over non-SSL is easier via local target pointing at published port.
        # Django local target does not use SSL — use a parallel plain admin channel:
        # re-open as local by temporarily connecting without SSL for migrate.
        # Our TLS server still accepts non-SSL locally; from host, force prefer?
        # Host connections with sslmode=disable may work when server has ssl=on.
        migrate_env = _scrub(
            {
                "KPULLA6_DB_TARGET": "local",
                "KPULLA6_LOCAL_DB_NAME": src["dbname"],
                "KPULLA6_LOCAL_DB_USER": src["owner"],
                "KPULLA6_LOCAL_DB_PASSWORD": src["owner_password"],
                "KPULLA6_LOCAL_DB_HOST": src["host"],
                "KPULLA6_LOCAL_DB_PORT": src["port"],
            }
        )
        _migrate(migrate_env)
        seed = _seed_synthetic_book(migrate_env)
        assert Decimal(seed["cash_eur"]) == ORACLE["cash_eur"]
        assert Decimal(seed["current_value"]) == ORACLE["expected_current_value_eur"]
        _setup_backup_role_and_sentinel(src)

        yield {
            "src": src,
            "fallback": fallback,
            "artifacts": artifacts,
            "seed": seed,
            "work": work,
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


def test_prepare_happy_path_make_entry_source_and_fallback_unchanged(prepare_harness):
    src = prepare_harness["src"]
    fallback = prepare_harness["fallback"]
    artifacts = prepare_harness["artifacts"]
    stamp = "20261212_220000"

    source_before = _admin_sql(src, "SELECT COUNT(*) FROM transactions;")[0][0]
    with psycopg.connect(
        dbname=fallback["dbname"],
        user=fallback["owner"],
        password=fallback["owner_password"],
        host=fallback["host"],
        port=fallback["port"],
        connect_timeout=5,
    ) as conn:
        fb_before = conn.execute("SELECT id FROM public.fallback_marker").fetchone()[0]

    env = _scrub(
        {
            # App selector deliberately local / sqlite-ish — prepare must ignore it.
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
            "KPULLA6_SUPABASE_BACKUP_SOURCE_CONTAINER": src["container"],
            "KPULLA6_BACKUP_FALLBACK_WATCH_CONTAINER": fallback["container"],
            "KPULLA6_BACKUP_FALLBACK_WATCH_USER": fallback["owner"],
            "KPULLA6_BACKUP_FALLBACK_WATCH_DB": fallback["dbname"],
            "KPULLA6_BACKUP_FALLBACK_WATCH_PASSWORD": fallback["owner_password"],
            "KPULLA6_BACKUP_FALLBACK_WATCH_HOST": fallback["host"],
            "KPULLA6_BACKUP_FALLBACK_WATCH_PORT": fallback["port"],
        }
    )

    # Operator seam: Make target (no compose side effects).
    result = subprocess.run(
        [
            "make",
            "backup-supabase",
            "--no-print-directory",
        ],
        cwd=str(REPO_ROOT),
        env={
            **env,
            # make invokes python script; forward stamp/root via wrapping python instead
            # when make has no knobs — call script equivalently under make's setup.
        },
        capture_output=True,
        text=True,
        check=False,
    )
    # Make without stamp would use wall clock; invoke script with explicit root/stamp
    # while still proving the Make target exists and does not start compose.
    make_n = subprocess.run(
        ["make", "-n", "backup-supabase"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert make_n.returncode == 0
    assert "supabase_backup_prepare.py" in make_n.stdout
    assert "docker compose up" not in make_n.stdout
    assert "kpulla6_postgres" not in make_n.stdout

    result = subprocess.run(
        [
            str(VENV_PYTHON),
            str(PREPARE),
            "--artifact-root",
            str(artifacts),
            "--stamp",
            stamp,
        ],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    combined = result.stdout + result.stderr
    assert result.returncode == 0, combined
    assert PREPARED_STATUS in combined
    assert "completed_backup_set: false" in combined
    assert src["backup_password"] not in combined
    assert src["owner_password"] not in combined
    assert "postgres://" not in combined

    manifest_path = artifacts / stamp / "manifest.json"
    assert manifest_path.is_file()
    assert stat.S_IMODE(manifest_path.stat().st_mode) == 0o600
    assert stat.S_IMODE((artifacts / stamp).stat().st_mode) == 0o700
    manifest = json.loads(manifest_path.read_text())
    assert manifest["status"] == PREPARED_STATUS
    assert manifest["completed_backup_set"] is False
    assert manifest["ready_for_replace"] is False
    assert manifest["source_unchanged"] is True
    assert Decimal(manifest["evidence_source"]["cash_eur"]) == ORACLE["cash_eur"]
    assert (
        Decimal(manifest["evidence_source"]["current_value"])
        == ORACLE["expected_current_value_eur"]
    )
    assert manifest["evidence_source"]["transaction_count"] == ORACLE["transaction_count"]
    assert (
        manifest["evidence_verifier"]["fk_buy_settlement_txn_id"]
        == prepare_harness["seed"]["transaction_id"]
    )
    dump = artifacts / stamp / "app_public.dump.sql"
    assert dump.is_file()
    dump_text = dump.read_text()
    assert "CREATE TABLE" in dump_text
    assert "supabase_managed_sentinel" not in dump_text

    source_after = _admin_sql(src, "SELECT COUNT(*) FROM transactions;")[0][0]
    assert source_after == source_before
    with psycopg.connect(
        dbname=fallback["dbname"],
        user=fallback["owner"],
        password=fallback["owner_password"],
        host=fallback["host"],
        port=fallback["port"],
        connect_timeout=5,
    ) as conn:
        fb_after = conn.execute("SELECT id FROM public.fallback_marker").fetchone()[0]
    assert fb_after == fb_before == 42


def test_verification_mismatch_does_not_publish_prepared(tmp_path):
    source = {
        "transaction_count": 1,
        "cash_ledger_count": 2,
        "migration_names": ["a.0001"],
        "cash_eur": "1000.00",
        "current_value": "1500.00",
        "fk_buy_settlement_txn_id": 1,
        "transactions_seq_last": 1,
        "aapl_price": "50.00",
    }
    bad = dict(source, aapl_price="49.00")
    with pytest.raises(BackupPrepareError, match="mismatch"):
        compare_prepare_evidence(source, bad)


def test_malformed_archive_restore_refused(prepare_harness):
    """Narrow seam: restore rejects incomplete archives before prepared status."""
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    from supabase_backup_prepare import _restore_public_schema

    fallback = prepare_harness["fallback"]
    bad = prepare_harness["work"] / "bad.dump.sql"
    bad.write_text("-- not a real dump\nSELECT 1;\n", encoding="utf-8")
    cfg = {
        "container": fallback["container"],
        "dbname": fallback["dbname"],
        "owner": fallback["owner"],
        "owner_password": fallback["owner_password"],
        "host": fallback["host"],
        "port": fallback["port"],
    }
    with pytest.raises(BackupPrepareError, match="malformed|invalid"):
        _restore_public_schema(cfg, bad, secrets=[])


def test_insufficient_privilege_dump_fails_closed(prepare_harness):
    src = prepare_harness["src"]
    artifacts = prepare_harness["artifacts"]
    # Create a login role with CONNECT but no SELECT.
    weak = f"kpulla6_125_weak_{uuid.uuid4().hex[:6]}"
    weak_pw = f"weak_{uuid.uuid4().hex}"
    _admin_sql(
        src,
        f"""
        DO $$
        BEGIN
          IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{weak}') THEN
            CREATE ROLE {weak} LOGIN PASSWORD '{weak_pw}' NOSUPERUSER NOCREATEDB NOCREATEROLE;
          END IF;
        END$$;
        GRANT CONNECT ON DATABASE "{src["dbname"]}" TO "{weak}";
        GRANT USAGE ON SCHEMA public TO "{weak}";
        """,
    )
    stamp = "20261212_230000"
    env = _scrub(
        {
            "KPULLA6_SUPABASE_DB_NAME": src["dbname"],
            "KPULLA6_SUPABASE_DB_USER": src["owner"],
            "KPULLA6_SUPABASE_DB_PASSWORD": src["owner_password"],
            "KPULLA6_SUPABASE_DB_HOST": src["host"],
            "KPULLA6_SUPABASE_DB_PORT": src["port"],
            "KPULLA6_SUPABASE_SSL_ROOT_CERT": src["ca_crt"],
            "KPULLA6_SUPABASE_BACKUP_DB_USER": weak,
            "KPULLA6_SUPABASE_BACKUP_DB_PASSWORD": weak_pw,
            "KPULLA6_SUPABASE_BACKUP_SOURCE_CONTAINER": src["container"],
        }
    )
    result = subprocess.run(
        [
            str(VENV_PYTHON),
            str(PREPARE),
            "--artifact-root",
            str(artifacts),
            "--stamp",
            stamp,
        ],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    combined = result.stdout + result.stderr
    assert weak_pw not in combined
    assert PREPARED_STATUS not in combined or "ERROR" in combined
    manifest = artifacts / stamp / "manifest.json"
    if manifest.exists():
        payload = json.loads(manifest.read_text())
        assert payload["status"] != PREPARED_STATUS
        assert payload.get("completed_backup_set") is False


def test_version_mismatch_stops_before_prepared(prepare_harness):
    from supabase_backup_prepare_lib import assert_prepare_versions_compatible

    with pytest.raises(BackupPrepareError, match="mismatch|incompatible"):
        assert_prepare_versions_compatible(
            source_version="PostgreSQL 16.6",
            verifier_version="15.8",
            dump_client_version="16.6",
        )


def test_make_backup_supabase_target_is_prepare_only():
    result = subprocess.run(
        ["make", "-n", "backup-supabase"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert "supabase_backup_prepare.py" in result.stdout
    assert "docker compose" not in result.stdout
    assert "db-reset" not in result.stdout
