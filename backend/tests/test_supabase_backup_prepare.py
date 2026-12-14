"""#125 fix-1: real make backup-supabase on synthetic TLS + Docker DNS dump.

Never uses Compose ``kpulla6_postgres``, never reads host ``.env``, never
contacts live Supabase or market-data providers. Source/fallback invariance is
measured externally (no production watch modes).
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
from pg_tcp_readiness import wait_for_authenticated_select1  # noqa: E402
from supabase_backup_prepare_lib import PREPARED_STATUS, BackupPrepareError  # noqa: E402

DNS_ALIAS = "db.kpulla6-125.test"
ORACLE_CV = Decimal("1500.00")
ORACLE_CASH = Decimal("1000.00")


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
        "DJANGO_SECRET_KEY": "kpulla6-125-fix1-synthetic-not-secret",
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
    # Nontrivial CA path with spaces (acceptance requirement).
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
            "/CN=KPulla6 125 Fix1 CA",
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
    name = f"kpulla6_125_src_{token}"
    owner = f"kpulla6_125_own_{token}"
    # Nontrivial password with spaces/specials.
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


def _admin_connect(cfg: dict):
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


def _admin_sql(cfg: dict, sql: str, params=None):
    with _admin_connect(cfg) as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute(sql, params)
            if cur.description:
                return cur.fetchall()
            return None


def _migrate_and_seed(cfg: dict) -> dict:
    env = _scrub(
        {
            "KPULLA6_DB_TARGET": "local",
            "KPULLA6_LOCAL_DB_NAME": cfg["dbname"],
            "KPULLA6_LOCAL_DB_USER": cfg["owner"],
            "KPULLA6_LOCAL_DB_PASSWORD": cfg["owner_password"],
            "KPULLA6_LOCAL_DB_HOST": cfg["hostaddr"],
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
            username="prepare125fix1",
            email="prepare125fix1@example.com",
            password="unused-synthetic",
        )
        portfolio = Portfolio.objects.create(
            user=user,
            name="Prepare Fix1",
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
    _admin_sql(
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


@pytest.fixture
def prepare_world():
    if not DOCKER or not OPENSSL or not VENV_PYTHON.exists():
        pytest.skip("docker, openssl, and backend venv required")

    token = uuid.uuid4().hex[:8]
    network = f"kpulla6_125_net_{token}"
    containers: list[str] = []
    work = REPO_ROOT / "tmp" / f"prepare_125_fix1_{token}"
    work.mkdir(parents=True, exist_ok=False)
    artifact_root = REPO_ROOT / "backups" / "supabase-prepare"
    artifact_root.mkdir(parents=True, exist_ok=True)
    stamps: list[str] = []

    _run([DOCKER, "network", "create", network])
    try:
        src = _start_tls_source(work=work, token=token, network=network)
        containers.append(src["container"])

        fb_token = uuid.uuid4().hex[:8]
        fallback = {
            "container": f"kpulla6_125_fb_{fb_token}",
            "dbname": f"kpulla6_125_fb_{fb_token}",
            "owner": f"kpulla6_125_own_{fb_token}",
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
        with psycopg.connect(
            dbname=fallback["dbname"],
            user=fallback["owner"],
            password=fallback["owner_password"],
            host=fallback["host"],
            port=fallback["port"],
            connect_timeout=5,
        ) as conn:
            conn.autocommit = True
            conn.execute("CREATE TABLE public.fallback_marker (id int PRIMARY KEY, note text)")
            conn.execute("INSERT INTO public.fallback_marker (id, note) VALUES (42, 'untouched')")

        seed = _migrate_and_seed(src)
        assert Decimal(seed["cash_eur"]) == ORACLE_CASH
        assert Decimal(seed["current_value"]) == ORACLE_CV
        _setup_backup_role_and_sentinel(src)

        yield {
            "src": src,
            "fallback": fallback,
            "seed": seed,
            "work": work,
            "network": network,
            "artifact_root": artifact_root,
            "stamps": stamps,
        }
    finally:
        for name in containers:
            subprocess.run([DOCKER, "rm", "-f", name], capture_output=True, check=False)
        subprocess.run([DOCKER, "network", "rm", network], capture_output=True, check=False)
        for stamp in stamps:
            shutil.rmtree(artifact_root / stamp, ignore_errors=True)
        shutil.rmtree(work, ignore_errors=True)


def _source_fingerprint(cfg: dict) -> dict:
    return {
        "txn": _admin_sql(cfg, "SELECT COUNT(*) FROM transactions;")[0][0],
        "price": str(
            _admin_sql(
                cfg,
                "SELECT close_price FROM historical_prices "
                "WHERE asset_symbol='AAPL' ORDER BY date DESC LIMIT 1;",
            )[0][0]
        ),
        "sentinel": _admin_sql(
            cfg, "SELECT COUNT(*) FROM supabase_managed_sentinel.platform_marker;"
        )[0][0],
    }


def _fallback_fingerprint(cfg: dict) -> dict:
    with psycopg.connect(
        dbname=cfg["dbname"],
        user=cfg["owner"],
        password=cfg["owner_password"],
        host=cfg["host"],
        port=cfg["port"],
        connect_timeout=5,
    ) as conn:
        row = conn.execute("SELECT id, note FROM public.fallback_marker").fetchone()
        return {"id": row[0], "note": row[1]}


def _prepare_env(src: dict, *, stamp: str) -> dict:
    return _scrub(
        {
            # App selector deliberately unrelated.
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


def _unique_stamp(suffix_n: int = 0) -> str:
    # Must match ^[0-9]{8}_[0-9]{6}$; encode uniqueness in the 6-digit tail.
    base = int(time.time()) % 1_000_000
    return time.strftime("%Y%m%d_") + f"{(base + suffix_n) % 1_000_000:06d}"


def test_make_backup_supabase_prepare_snapshot_and_external_invariance(prepare_world):
    src = prepare_world["src"]
    fallback = prepare_world["fallback"]
    stamp = _unique_stamp(1)
    prepare_world["stamps"].append(stamp)

    src_before = _source_fingerprint(src)
    fb_before = _fallback_fingerprint(fallback)
    assert fb_before == {"id": 42, "note": "untouched"}

    env = _prepare_env(src, stamp=stamp)

    assert "supabase_backup_prepare.py" in subprocess.run(
        ["make", "-n", "backup-supabase"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert "docker compose" not in subprocess.run(
        ["make", "-n", "backup-supabase"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    ).stdout

    # Actual top-level Make target (success path).
    result = subprocess.run(
        ["make", "backup-supabase", "--no-print-directory"],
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

    manifest_path = prepare_world["artifact_root"] / stamp / "manifest.json"
    assert manifest_path.is_file()
    assert stat.S_IMODE(manifest_path.stat().st_mode) == 0o600
    manifest = json.loads(manifest_path.read_text())
    assert manifest["status"] == PREPARED_STATUS
    assert manifest["completed_backup_set"] is False
    assert manifest["ready_for_replace"] is False
    assert manifest.get("dump_sha256")
    assert manifest["evidence_summary"]["portfolio_valuation_count"] >= 1

    dump = (prepare_world["artifact_root"] / stamp / "app_public.dump.sql").read_text()
    assert "CREATE TABLE" in dump
    assert "supabase_managed_sentinel" not in dump
    assert "CREATE VIEW" not in dump.upper()
    assert "CREATE FUNCTION" not in dump.upper()

    # Concurrent write AFTER export, BEFORE Django valuation/dump — via post-export gate.
    stamp2 = _unique_stamp(3)
    prepare_world["stamps"].append(stamp2)
    gate = prepare_world["work"] / "post_export.gate"
    waiting = Path(str(gate) + ".waiting")
    if gate.exists():
        gate.unlink()
    if waiting.exists():
        waiting.unlink()
    _admin_sql(
        src,
        "UPDATE historical_prices SET close_price = 50.00 WHERE asset_symbol = 'AAPL'",
    )
    env2 = _prepare_env(src, stamp=stamp2)
    env2["KPULLA6_SUPABASE_BACKUP_POST_EXPORT_GATE"] = str(gate)

    proc = subprocess.Popen(
        [str(VENV_PYTHON), str(PREPARE)],
        cwd=str(REPO_ROOT),
        env=env2,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    deadline = time.time() + 90
    while time.time() < deadline and not waiting.is_file():
        if proc.poll() is not None:
            out, err = proc.communicate()
            raise AssertionError(f"prepare exited before gate: {out}\n{err}")
        time.sleep(0.1)
    assert waiting.is_file(), "prepare did not signal post-export waiting"
    # Committed change after export, before snapshot-tied Django valuation.
    _admin_sql(
        src,
        "UPDATE historical_prices SET close_price = 51.00 WHERE asset_symbol = 'AAPL'",
    )
    gate.write_text("go\n", encoding="utf-8")
    out, err = proc.communicate(timeout=180)
    assert proc.returncode == 0, out + err
    dump2 = (prepare_world["artifact_root"] / stamp2 / "app_public.dump.sql").read_text()
    assert "50.00" in dump2
    # Snapshot-tied valuation must keep pre-mutation oracle CV (and match dump restore).
    manifest2 = json.loads(
        (prepare_world["artifact_root"] / stamp2 / "manifest.json").read_text()
    )
    assert manifest2["status"] == PREPARED_STATUS
    assert manifest2["evidence_summary"]["portfolio_valuation_count"] >= 1
    vals = manifest2["evidence_summary"]["portfolio_valuations"]
    assert any(Decimal(str(row[2])) == ORACLE_CV for row in vals if row[2] is not None)
    live_price = _admin_sql(
        src,
        "SELECT close_price FROM historical_prices WHERE asset_symbol='AAPL' "
        "ORDER BY date DESC LIMIT 1;",
    )[0][0]
    assert Decimal(live_price) == Decimal("51.00")

    assert _fallback_fingerprint(fallback) == fb_before
    assert _source_fingerprint(src)["txn"] == src_before["txn"]
    assert _source_fingerprint(src)["sentinel"] == src_before["sentinel"]


def test_refuses_unexpected_public_view_before_dump(prepare_world):
    src = prepare_world["src"]
    stamp = _unique_stamp(20)
    prepare_world["stamps"].append(stamp)
    _admin_sql(
        src,
        "CREATE VIEW public.leak_provider_view AS SELECT 1 AS marker;",
    )
    fb_before = _fallback_fingerprint(prepare_world["fallback"])
    env = _prepare_env(src, stamp=stamp)
    result = subprocess.run(
        ["make", "backup-supabase", "--no-print-directory"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert "view" in (result.stderr + result.stdout).lower() or "ERROR" in result.stderr
    manifest = prepare_world["artifact_root"] / stamp / "manifest.json"
    if manifest.exists():
        assert json.loads(manifest.read_text())["status"] != PREPARED_STATUS
    assert _fallback_fingerprint(prepare_world["fallback"]) == fb_before
    _admin_sql(src, "DROP VIEW IF EXISTS public.leak_provider_view;")


def test_fail_closed_pg_dump_and_restore(prepare_world):
    src = prepare_world["src"]
    fallback = prepare_world["fallback"]
    artifact_root = prepare_world["artifact_root"]
    # Pre-existing prepared-looking sibling must not be pruned on failure.
    keeper = artifact_root / _unique_stamp(30)
    prepare_world["stamps"].append(keeper.name)
    keeper.mkdir(parents=True, exist_ok=False)
    (keeper / "keep.txt").write_text("do-not-prune\n", encoding="utf-8")

    stamp = _unique_stamp(31)
    prepare_world["stamps"].append(stamp)
    env = _prepare_env(src, stamp=stamp)
    # Unreachable dump endpoint (no production fault switch — harness dump override).
    env["KPULLA6_SUPABASE_BACKUP_DUMP_HOST"] = "127.0.0.1"
    env["KPULLA6_SUPABASE_BACKUP_DUMP_PORT"] = "1"
    env.pop("KPULLA6_SUPABASE_BACKUP_DOCKER_NETWORK", None)
    fb_before = _fallback_fingerprint(fallback)
    result = subprocess.run(
        ["make", "backup-supabase", "--no-print-directory"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert "pg_dump failed" in result.stderr or "ERROR" in result.stderr
    assert src["owner_password"] not in (result.stdout + result.stderr)
    assert (keeper / "keep.txt").read_text() == "do-not-prune\n"
    failed_manifest = artifact_root / stamp / "manifest.json"
    if failed_manifest.exists():
        assert json.loads(failed_manifest.read_text())["status"] != PREPARED_STATUS
    assert _fallback_fingerprint(fallback) == fb_before

    # Restore failure: archive passes coarse CREATE TABLE check then fails psql.
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    from supabase_backup_prepare import _restore_public_schema

    bad = prepare_world["work"] / "restore_fail.dump.sql"
    # Must pass coarse CREATE TABLE + size gate, then fail inside psql restore.
    bad.write_text(
        "-- padded\n"
        + ("-- x\n" * 120)
        + "CREATE TABLE public.t(id int);\n"
        + "NOT_A_VALID_SQL_STATEMENT;\n",
        encoding="utf-8",
    )
    assert "CREATE TABLE" in bad.read_text() and bad.stat().st_size >= 500
    with pytest.raises(BackupPrepareError, match="restore failed"):
        _restore_public_schema(
            {
                "container_id": fallback["container_id"],
                "dbname": fallback["dbname"],
                "owner": fallback["owner"],
                "owner_password": fallback["owner_password"],
                "host": fallback["host"],
                "port": fallback["port"],
            },
            bad,
        )
    assert _fallback_fingerprint(fallback) == fb_before


def test_fail_closed_insufficient_privilege(prepare_world):
    src = prepare_world["src"]
    stamp = _unique_stamp(10)
    prepare_world["stamps"].append(stamp)
    weak = f"kpulla6_125_weak_{uuid.uuid4().hex[:6]}"
    weak_pw = f"weak {uuid.uuid4().hex}"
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
    env = _prepare_env(src, stamp=stamp)
    env["KPULLA6_SUPABASE_BACKUP_DB_USER"] = weak
    env["KPULLA6_SUPABASE_BACKUP_DB_PASSWORD"] = weak_pw
    fb_before = _fallback_fingerprint(prepare_world["fallback"])
    src_before = _source_fingerprint(src)
    result = subprocess.run(
        ["make", "backup-supabase", "--no-print-directory"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert weak_pw not in (result.stdout + result.stderr)
    manifest = prepare_world["artifact_root"] / stamp / "manifest.json"
    if manifest.exists():
        assert json.loads(manifest.read_text())["status"] != PREPARED_STATUS
    assert _fallback_fingerprint(prepare_world["fallback"]) == fb_before
    assert _source_fingerprint(src)["txn"] == src_before["txn"]


def test_fail_closed_version_mismatch_and_malformed_archive(prepare_world):
    from supabase_backup_prepare_lib import assert_prepare_versions_compatible

    with pytest.raises(BackupPrepareError, match="mismatch|incompatible"):
        assert_prepare_versions_compatible(
            source_version="PostgreSQL 16.6",
            verifier_version="15.8",
            dump_client_version="16.6",
        )
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    from supabase_backup_prepare import _restore_public_schema

    bad = prepare_world["work"] / "bad.dump.sql"
    bad.write_text("-- not a dump\nSELECT 1;\n", encoding="utf-8")
    fb = prepare_world["fallback"]
    with pytest.raises(BackupPrepareError, match="malformed|invalid"):
        _restore_public_schema(
            {
                "container_id": fb["container_id"],
                "dbname": fb["dbname"],
                "owner": fb["owner"],
                "owner_password": fb["owner_password"],
                "host": fb["host"],
                "port": fb["port"],
            },
            bad,
        )


def test_fail_closed_verification_mismatch_unit():
    from supabase_backup_prepare_lib import compare_prepare_evidence

    source = {
        "migration_names": ["a.0001"],
        "table_row_counts": {"transactions": 1},
        "table_row_digests": {"transactions": "x"},
        "cash_by_portfolio_currency": [[1, "EUR", "1000.00"]],
        "fk_linked_transaction_pairs": [[1, 1]],
        "sequence_last_values": {"transactions_id_seq": 1},
        "portfolio_valuations": [[1, "EUR", "1500.00", "2024-06-01"]],
        "valuation_as_of": "2024-06-01",
    }
    with pytest.raises(BackupPrepareError, match="mismatch"):
        compare_prepare_evidence(source, dict(source, table_row_digests={"transactions": "y"}))


def test_make_target_has_no_compose_side_effects():
    out = subprocess.run(
        ["make", "-n", "backup-supabase"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert "supabase_backup_prepare.py" in out
    assert "docker compose" not in out
    assert "db-reset" not in out
