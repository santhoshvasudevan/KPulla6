"""#127 disposable PG16 → PG17 initial-migration rehearsal.

Owned tmpfs containers + owned bridge network for the PG17 dump client path.
Never uses Compose ``kpulla6_postgres``, never reads host ``.env`` / libpq
defaults for routing, never contacts live Supabase or market-data providers.

Ordinary pytest skips when Docker/venv/PG images are missing; the dedicated
acceptance runner sets ``KPULLA6_127_REQUIRE_DISPOSABLE=1`` and fails loudly.
Destination ``POSTGRES_USER`` is bootstrap-only; ``pg_restore`` runs as a
separate nonsuperuser migration-owner.

#125/#126 same-major prepare/replace gates stay unchanged; this suite opts into
``allow_initial_migration_forward`` only for the precise 16→17 path with
verified major-17 ``pg_dump`` and ``pg_restore``.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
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
DOCKER = shutil.which("docker")
OWNED_PREFIX = "kpulla6_127_"
PG16_IMAGE = "postgres:16"
PG17_IMAGE = "postgres:17"
# Regular pytest / make test-backend: skip when disposable deps missing.
# Dedicated acceptance runner sets this so missing deps fail loudly instead.
REQUIRE_DISPOSABLE = os.environ.get("KPULLA6_127_REQUIRE_DISPOSABLE") == "1"

sys.path.insert(0, str(REPO_ROOT / "scripts" / "acceptance"))

from pg_tcp_readiness import wait_for_authenticated_select1  # noqa: E402
from supabase_rehearsal_lib import (  # noqa: E402
    DisposableIdentity,
    RehearsalSafetyError,
    assert_pg_clients_compatible,
    parse_pg_major,
    runtime_grant_sql,
)

ORACLE = {
    "cash_eur": Decimal("1000.00"),
    "aapl_units": Decimal("10"),
    "aapl_price_eur": Decimal("50.00"),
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


def _wait_ready(
    *,
    host: str,
    port: int | str,
    user: str,
    password: str,
    db: str,
    timeout: float = 60.0,
) -> None:
    wait_for_authenticated_select1(
        host=host,
        port=port,
        user=user,
        password=password,
        dbname=db,
        timeout=timeout,
    )



def _start_postgres(
    *,
    name: str,
    user: str,
    password: str,
    db: str,
    port: int,
    image: str,
    network: str,
) -> None:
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


def _scrub_libpq(env: dict) -> dict:
    cleaned = dict(env)
    for key in list(cleaned):
        if key.startswith("PG") or key in {
            "DATABASE_URL",
            "POSTGRES_DB",
            "POSTGRES_USER",
            "POSTGRES_PASSWORD",
            "POSTGRES_HOST",
            "POSTGRES_PORT",
            "KPULLA6_SUPABASE_DB_HOST",
            "KPULLA6_SUPABASE_DB_PASSWORD",
            "KPULLA6_LOCAL_DB_PASSWORD",
        }:
            if key.startswith("KPULLA6_LOCAL_DB_"):
                continue
            cleaned.pop(key, None)
    cleaned.pop("DJANGO_TEST_USE_SQLITE", None)
    return cleaned


def _base_env(**extra) -> dict:
    env = _scrub_libpq(
        {
            "PATH": os.environ.get("PATH", ""),
            "HOME": os.environ.get("HOME", str(REPO_ROOT)),
            "PYTHONPATH": str(BACKEND),
            "DJANGO_SETTINGS_MODULE": "config.settings",
            "DJANGO_SECRET_KEY": "kpulla6-127-synthetic-not-secret",
            "KPULLA6_SUPPRESS_DB_TARGET_BANNER": "1",
        }
    )
    env.update(extra)
    return env


def _local_env(cfg: dict, *, user: str | None = None, password: str | None = None) -> dict:
    return _base_env(
        KPULLA6_DB_TARGET="local",
        KPULLA6_LOCAL_DB_NAME=cfg["dbname"],
        KPULLA6_LOCAL_DB_USER=user or cfg["owner"],
        KPULLA6_LOCAL_DB_PASSWORD=password or cfg["owner_password"],
        KPULLA6_LOCAL_DB_HOST=cfg["host"],
        KPULLA6_LOCAL_DB_PORT=cfg["port"],
    )


def _connect(cfg: dict, *, user: str, password: str):
    return psycopg.connect(
        dbname=cfg["dbname"],
        user=user,
        password=password,
        host=cfg["host"],
        port=cfg["port"],
        connect_timeout=5,
    )


def _privileged_login(cfg: dict) -> tuple[str, str]:
    """Bootstrap/admin when present; otherwise the single owner (source)."""
    if cfg.get("bootstrap"):
        return cfg["bootstrap"], cfg["bootstrap_password"]
    return cfg["owner"], cfg["owner_password"]


def _admin_sql(cfg: dict, sql: str, params=None):
    user, password = _privileged_login(cfg)
    with _connect(cfg, user=user, password=password) as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute(sql, params)
            if cur.description:
                return cur.fetchall()
            return None


def _server_version(cfg: dict) -> str:
    return _admin_sql(cfg, "SHOW server_version;")[0][0]


def _tool_version(image: str, tool: str) -> str:
    out = _run([DOCKER, "run", "--rm", image, tool, "--version"])
    return out.stdout.strip()


def _missing_disposable_prereqs() -> str | None:
    """Return a reason string when disposable deps are unavailable, else None."""
    if not DOCKER:
        return "docker not found on PATH"
    if not VENV_PYTHON.exists():
        return f"backend venv python missing at {VENV_PYTHON}"
    for image in (PG16_IMAGE, PG17_IMAGE):
        probe = subprocess.run(
            [DOCKER, "image", "inspect", image],
            capture_output=True,
            text=True,
            check=False,
        )
        if probe.returncode != 0:
            return f"required image missing: {image}"
    return None


def _require_or_skip_disposable() -> None:
    reason = _missing_disposable_prereqs()
    if reason is None:
        return
    if REQUIRE_DISPOSABLE:
        pytest.fail(f"disposable 16→17 prerequisites missing: {reason}")
    pytest.skip(f"disposable 16→17 prerequisites missing: {reason}")


def _source_app_counts(cfg: dict) -> dict:
    return {
        "txn": _admin_sql(cfg, "SELECT COUNT(*) FROM transactions;")[0][0],
        "cash": _admin_sql(cfg, "SELECT COUNT(*) FROM cash_ledger_entries;")[0][0],
        "sentinel": _admin_sql(
            cfg, "SELECT COUNT(*) FROM supabase_managed_sentinel.platform_marker;"
        )[0][0],
        "migrations": _admin_sql(cfg, "SELECT COUNT(*) FROM django_migrations;")[0][0],
        "aapl_price": _admin_sql(
            cfg,
            "SELECT close_price FROM historical_prices "
            "WHERE asset_symbol = 'AAPL' AND date = '2024-06-01';",
        )[0][0],
    }


def _django_migration_inventory(cfg: dict) -> list[tuple[str, str]]:
    rows = _admin_sql(
        cfg, "SELECT app, name FROM django_migrations ORDER BY app, name;"
    )
    return [(row[0], row[1]) for row in rows]


def _public_base_table_inventory(cfg: dict) -> list[str]:
    rows = _admin_sql(
        cfg,
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = 'public' AND table_type = 'BASE TABLE' "
        "ORDER BY table_name;",
    )
    return [row[0] for row in rows]


def _assert_migration_owner_is_nonsuperuser(cfg: dict) -> None:
    rows = _admin_sql(
        cfg,
        "SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolcanlogin "
        "FROM pg_roles WHERE rolname = %s;",
        (cfg["owner"],),
    )
    assert rows, f"migration owner role missing: {cfg['owner']}"
    rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolcanlogin = rows[0]
    assert rolcanlogin is True
    assert rolsuper is False
    assert rolcreatedb is False
    assert rolcreaterole is False
    assert rolreplication is False
    assert cfg["owner"] != cfg["bootstrap"]
    assert cfg["owner"] != cfg["runtime"]


def _provision_destination_roles(dst: dict) -> None:
    """Bootstrap creates nonsuperuser migration-owner + runtime; owns sentinel itself."""
    boot = dst["bootstrap"]
    mig = dst["owner"]
    mig_password = dst["owner_password"]
    runtime = dst["runtime"]
    runtime_password = dst["runtime_password"]
    _admin_sql(
        dst,
        f"""
        DO $$
        BEGIN
          IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{mig}') THEN
            CREATE ROLE {mig} LOGIN PASSWORD '{mig_password}'
              NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;
          END IF;
          IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{runtime}') THEN
            CREATE ROLE {runtime} LOGIN PASSWORD '{runtime_password}'
              NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;
          END IF;
        END$$;
        GRANT CONNECT ON DATABASE "{dst["dbname"]}" TO "{mig}";
        GRANT CONNECT ON DATABASE "{dst["dbname"]}" TO "{runtime}";
        GRANT USAGE, CREATE ON SCHEMA public TO "{mig}";
        ALTER SCHEMA public OWNER TO "{mig}";
        CREATE SCHEMA IF NOT EXISTS supabase_managed_sentinel AUTHORIZATION "{boot}";
        REVOKE ALL ON SCHEMA supabase_managed_sentinel FROM PUBLIC;
        REVOKE ALL ON SCHEMA supabase_managed_sentinel FROM "{mig}";
        REVOKE ALL ON SCHEMA supabase_managed_sentinel FROM "{runtime}";
        CREATE TABLE IF NOT EXISTS supabase_managed_sentinel.platform_marker (
            id serial PRIMARY KEY,
            marker text NOT NULL
        );
        ALTER TABLE supabase_managed_sentinel.platform_marker OWNER TO "{boot}";
        """,
    )
    _assert_migration_owner_is_nonsuperuser(dst)


@pytest.fixture
def pg16_to_17_pair(tmp_path):
    _require_or_skip_disposable()

    token = uuid.uuid4().hex[:8]
    network = f"{OWNED_PREFIX}net_{token}"
    containers: list[str] = []
    work = REPO_ROOT / "tmp" / f"rehearsal_127_{token}"
    work.mkdir(parents=True, exist_ok=False)

    try:
        _run([DOCKER, "network", "create", network])
        src = {
            "container": f"{OWNED_PREFIX}src_{token}",
            "dbname": f"{OWNED_PREFIX}src_{token}",
            "owner": f"{OWNED_PREFIX}own_{token}",
            "owner_password": f"own_{uuid.uuid4().hex}",
            "runtime": f"{OWNED_PREFIX}rt_{token}",
            "runtime_password": f"rt_{uuid.uuid4().hex}",
            "host": "127.0.0.1",
            "port": str(_free_port()),
            "label": "source-pg16",
            "image": PG16_IMAGE,
        }
        # Destination: POSTGRES_USER is bootstrap/admin only. Restore uses a separate
        # nonsuperuser migration-owner created after start (not the cluster superuser).
        dst = {
            "container": f"{OWNED_PREFIX}dst_{token}",
            "dbname": f"{OWNED_PREFIX}dst_{token}",
            "bootstrap": f"{OWNED_PREFIX}boot_{token}",
            "bootstrap_password": f"boot_{uuid.uuid4().hex}",
            "owner": f"{OWNED_PREFIX}mig_{token}",
            "owner_password": f"mig_{uuid.uuid4().hex}",
            "runtime": f"{OWNED_PREFIX}rt_{token}",
            "runtime_password": f"rt_{uuid.uuid4().hex}",
            "host": "127.0.0.1",
            "port": str(_free_port()),
            "label": "destination-pg17",
            "image": PG17_IMAGE,
        }

        for cfg, start_user, start_password in (
            (src, src["owner"], src["owner_password"]),
            (dst, dst["bootstrap"], dst["bootstrap_password"]),
        ):
            DisposableIdentity(
                container_name=cfg["container"],
                database_name=cfg["dbname"],
                owner_user=start_user,
                host=cfg["host"],
                port=cfg["port"],
                label=cfg["label"],
                owned_prefix=OWNED_PREFIX,
            ).assert_owned()
            DisposableIdentity(
                container_name=cfg["container"],
                database_name=cfg["dbname"],
                owner_user=cfg["owner"],
                host=cfg["host"],
                port=cfg["port"],
                label=f"{cfg['label']}-migration-owner",
                owned_prefix=OWNED_PREFIX,
            ).assert_owned()
            _start_postgres(
                name=cfg["container"],
                user=start_user,
                password=start_password,
                db=cfg["dbname"],
                port=int(cfg["port"]),
                image=cfg["image"],
                network=network,
            )
            containers.append(cfg["container"])
            _wait_ready(
                host=cfg["host"],
                port=cfg["port"],
                user=start_user,
                password=start_password,
                db=cfg["dbname"],
            )
            inspect = _run(
                [DOCKER, "inspect", "-f", "{{.Name}} {{.State.Running}}", cfg["container"]]
            )
            assert cfg["container"] in inspect.stdout and "true" in inspect.stdout

        _provision_destination_roles(dst)

        yield {
            "src": src,
            "dst": dst,
            "work": work,
            "network": network,
            "token": token,
        }
    finally:
        for name in containers:
            subprocess.run(
                [DOCKER, "rm", "-f", name],
                capture_output=True,
                text=True,
                check=False,
            )
        subprocess.run(
            [DOCKER, "network", "rm", network],
            capture_output=True,
            text=True,
            check=False,
        )
        shutil.rmtree(work, ignore_errors=True)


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
            username="rehearsal127",
            email="rehearsal127@example.com",
            password="unused-synthetic",
        )
        portfolio = Portfolio.objects.create(
            user=user,
            name="Rehearsal 127 Portfolio",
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
            "transaction_count": Transaction.objects.count(),
            "cash_ledger_count": CashLedgerEntry.objects.count(),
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


def _summary_snapshot(env: dict, portfolio_id: int, user_id: int) -> dict:
    script = textwrap.dedent(
        f"""\
        import json, os, django
        from decimal import Decimal
        os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
        django.setup()
        from django.contrib.auth import get_user_model
        from django.db import connection
        from cash.models import CashLedgerEntry
        from portfolios.scope import resolve_portfolio_scope
        from portfolios.summary_service import build_portfolio_summary
        from transactions.models import Transaction

        User = get_user_model()
        user = User.objects.get(pk={user_id})
        scope = resolve_portfolio_scope(user=user, portfolio_id={portfolio_id})
        summary = build_portfolio_summary(
            scope=scope, include_timeseries=False, display_currency="EUR", user=user
        )
        with connection.cursor() as cur:
            cur.execute("SELECT current_user, current_database()")
            db_user, db_name = cur.fetchone()
        print(json.dumps({{
            "transaction_count": Transaction.objects.count(),
            "cash_ledger_count": CashLedgerEntry.objects.count(),
            "cash_eur": str(sum(
                (e.amount for e in CashLedgerEntry.objects.filter(currency="EUR")),
                Decimal("0"),
            )),
            "current_value": str(summary.current_value) if summary.current_value is not None else None,
            "max_transaction_id": Transaction.objects.order_by("-id").values_list("id", flat=True).first(),
            "current_user": db_user,
            "current_database": db_name,
        }}))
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


def _setup_roles_and_sentinel(cfg: dict, *, marker: str) -> None:
    """Source path: owner creates runtime + sentinel. Destination uses bootstrap marker seed."""
    if cfg.get("bootstrap"):
        _admin_sql(cfg, "DELETE FROM supabase_managed_sentinel.platform_marker;")
        _admin_sql(
            cfg,
            "INSERT INTO supabase_managed_sentinel.platform_marker (marker) VALUES (%s);",
            (marker,),
        )
        owner_of = _admin_sql(
            cfg,
            "SELECT pg_get_userbyid(nspowner) FROM pg_namespace "
            "WHERE nspname = 'supabase_managed_sentinel';",
        )[0][0]
        assert owner_of == cfg["bootstrap"]
        return

    runtime = cfg["runtime"]
    runtime_password = cfg["runtime_password"]
    _admin_sql(
        cfg,
        f"""
        DO $$
        BEGIN
          IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{runtime}') THEN
            CREATE ROLE {runtime} LOGIN PASSWORD '{runtime_password}'
              NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;
          END IF;
        END$$;
        CREATE SCHEMA IF NOT EXISTS supabase_managed_sentinel;
        CREATE TABLE IF NOT EXISTS supabase_managed_sentinel.platform_marker (
            id serial PRIMARY KEY,
            marker text NOT NULL
        );
        DELETE FROM supabase_managed_sentinel.platform_marker;
        INSERT INTO supabase_managed_sentinel.platform_marker (marker) VALUES ('{marker}');
        """,
    )


def _grant_runtime_on_public(cfg: dict) -> None:
    sql = runtime_grant_sql(cfg["runtime"])
    if cfg.get("bootstrap"):
        # Bootstrap grants CONNECT/USAGE; migration-owner grants table DML (owns restored objects).
        _admin_sql(
            cfg,
            f'GRANT CONNECT ON DATABASE "{cfg["dbname"]}" TO "{cfg["runtime"]}"; '
            f'GRANT USAGE ON SCHEMA public TO "{cfg["runtime"]}";',
        )
        with _connect(cfg, user=cfg["owner"], password=cfg["owner_password"]) as conn:
            conn.autocommit = True
            with conn.cursor() as cur:
                cur.execute(sql)
        return
    preamble = f'GRANT CONNECT ON DATABASE "{cfg["dbname"]}" TO "{cfg["runtime"]}";\n'
    preamble += f'GRANT USAGE ON SCHEMA public TO "{cfg["runtime"]}";\n'
    _admin_sql(cfg, preamble + sql)


def _dump_public_schema_with_pg17(
    src: dict, *, network: str, dump_path: Path
) -> str:
    """Dump application public schema using major-17 pg_dump over the owned network."""
    result = subprocess.run(
        [
            DOCKER,
            "run",
            "--rm",
            "--network",
            network,
            "-e",
            f"PGPASSWORD={src['owner_password']}",
            PG17_IMAGE,
            "pg_dump",
            "-h",
            src["container"],
            "-p",
            "5432",
            "-U",
            src["owner"],
            "-d",
            src["dbname"],
            "--schema=public",
            "--no-owner",
            "--no-acl",
            "--format=custom",
        ],
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, (result.stderr or b"").decode("utf-8", errors="replace")
    assert len(result.stdout) > 1000
    dump_path.write_bytes(result.stdout)
    # Application-only archive: managed sentinel must not appear in the custom TOC.
    toc = subprocess.run(
        [
            DOCKER,
            "run",
            "--rm",
            "-v",
            f"{dump_path.resolve()}:/tmp/app_public.dump:ro",
            PG17_IMAGE,
            "pg_restore",
            "-l",
            "/tmp/app_public.dump",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert toc.returncode == 0, toc.stderr
    assert "supabase_managed_sentinel" not in toc.stdout
    assert "TABLE" in toc.stdout
    # Confirm the client binary major from the same image used for the dump.
    return _tool_version(PG17_IMAGE, "pg_dump")


def _restore_public_schema_with_pg17(
    dst: dict, *, network: str, dump_path: Path
) -> str:
    """Restore with major-17 pg_restore as the nonsuperuser migration-owner (not bootstrap)."""
    _assert_migration_owner_is_nonsuperuser(dst)
    # Build a TOC that skips CREATE SCHEMA public (destination already has it).
    list_run = subprocess.run(
        [
            DOCKER,
            "run",
            "--rm",
            "-v",
            f"{dump_path.resolve()}:/tmp/app_public.dump:ro",
            PG17_IMAGE,
            "pg_restore",
            "-l",
            "/tmp/app_public.dump",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert list_run.returncode == 0, list_run.stderr or list_run.stdout
    toc_lines = [
        line
        for line in list_run.stdout.splitlines()
        if "SCHEMA - public" not in line and line.strip()
    ]
    toc_path = dump_path.parent / "app_public.toc"
    toc_path.write_text("\n".join(toc_lines) + "\n")

    # Mount dump + filtered TOC into an ephemeral client on the owned network.
    result = subprocess.run(
        [
            DOCKER,
            "run",
            "--rm",
            "--network",
            network,
            "-e",
            f"PGPASSWORD={dst['owner_password']}",
            "-v",
            f"{dump_path.resolve()}:/tmp/app_public.dump:ro",
            "-v",
            f"{toc_path.resolve()}:/tmp/app_public.toc:ro",
            PG17_IMAGE,
            "pg_restore",
            "-h",
            dst["container"],
            "-p",
            "5432",
            "-U",
            dst["owner"],
            "-d",
            dst["dbname"],
            "--no-owner",
            "--no-acl",
            "--exit-on-error",
            "-L",
            "/tmp/app_public.toc",
            "/tmp/app_public.dump",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    return _tool_version(PG17_IMAGE, "pg_restore")


def test_reverse_and_wrong_clients_still_blocked_on_live_versions(pg16_to_17_pair):
    src = pg16_to_17_pair["src"]
    dst = pg16_to_17_pair["dst"]
    src_ver = _server_version(src)
    dst_ver = _server_version(dst)
    dump_ver = _tool_version(PG17_IMAGE, "pg_dump")
    restore_ver = _tool_version(PG17_IMAGE, "pg_restore")
    assert parse_pg_major(src_ver) == 16
    assert parse_pg_major(dst_ver) == 17
    assert parse_pg_major(dump_ver) == 17
    assert parse_pg_major(restore_ver) == 17

    with pytest.raises(RehearsalSafetyError, match="mismatch"):
        assert_pg_clients_compatible(
            source_version=src_ver,
            destination_version=dst_ver,
            dump_client_version=dump_ver,
            restore_client_version=restore_ver,
        )
    with pytest.raises(RehearsalSafetyError, match="only allows|initial migration"):
        assert_pg_clients_compatible(
            source_version=dst_ver,
            destination_version=src_ver,
            dump_client_version=dump_ver,
            restore_client_version=restore_ver,
            allow_initial_migration_forward=True,
        )
    # Destination stays empty (no restore attempted).
    rows = _admin_sql(
        dst,
        "SELECT COUNT(*) FROM information_schema.tables "
        "WHERE table_schema = 'public' AND table_name = 'django_migrations';",
    )
    assert rows[0][0] == 0


def test_pg16_to_17_dump_restore_roles_oracle_and_source_preserved(pg16_to_17_pair):
    src = pg16_to_17_pair["src"]
    dst = pg16_to_17_pair["dst"]
    work = pg16_to_17_pair["work"]
    network = pg16_to_17_pair["network"]
    src_marker = f"src-do-not-restore-{uuid.uuid4().hex[:8]}"
    dst_marker = f"dst-pre-restore-{uuid.uuid4().hex[:8]}"

    src_ver = _server_version(src)
    dst_ver = _server_version(dst)
    dump_client_ver = _tool_version(PG17_IMAGE, "pg_dump")
    restore_client_ver = _tool_version(PG17_IMAGE, "pg_restore")
    assert parse_pg_major(dump_client_ver) == 17
    assert parse_pg_major(restore_client_ver) == 17

    compat = assert_pg_clients_compatible(
        source_version=src_ver,
        destination_version=dst_ver,
        dump_client_version=dump_client_ver,
        restore_client_version=restore_client_ver,
        allow_initial_migration_forward=True,
    )
    assert compat == {
        "source_major": 16,
        "destination_major": 17,
        "client_major": 17,
        "dump_client_major": 17,
        "restore_client_major": 17,
        "initial_migration_forward": True,
    }

    src_env = _local_env(src)
    _migrate(src_env)
    _setup_roles_and_sentinel(src, marker=src_marker)
    seed = _seed_synthetic_book(src_env)
    assert Decimal(seed["cash_eur"]) == ORACLE["cash_eur"]
    assert seed["transaction_count"] == ORACLE["transaction_count"]
    assert seed["cash_ledger_count"] == ORACLE["cash_ledger_count"]
    assert Decimal(seed["current_value"]) == ORACLE["expected_current_value_eur"]
    _grant_runtime_on_public(src)

    source_before_dump = _source_app_counts(src)
    assert source_before_dump["sentinel"] == 1
    assert Decimal(source_before_dump["aapl_price"]) == ORACLE["aapl_price_eur"]
    source_migrations = _django_migration_inventory(src)
    source_tables = _public_base_table_inventory(src)
    assert "django_migrations" in source_tables
    assert "transactions" in source_tables
    assert len(source_migrations) == source_before_dump["migrations"]

    dump_path = work / "app_public.dump"
    observed_dump_ver = _dump_public_schema_with_pg17(src, network=network, dump_path=dump_path)
    assert parse_pg_major(observed_dump_ver) == 17
    source_after_dump = _source_app_counts(src)
    assert source_after_dump == source_before_dump

    # Runtime DML allowed; DDL/admin and managed sentinel denied on synthetic source.
    with _connect(src, user=src["runtime"], password=src["runtime_password"]) as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("SELECT current_user, current_database()")
            assert cur.fetchone() == (src["runtime"], src["dbname"])
            cur.execute(
                "UPDATE historical_prices SET close_price = 51.00, source = 'runtime-dml' "
                "WHERE asset_symbol = 'AAPL' AND date = '2024-06-01';"
            )
            assert cur.rowcount == 1
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                cur.execute("CREATE TABLE runtime_forbidden (id int);")
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                cur.execute("CREATE ROLE runtime_escalation;")
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                cur.execute("SELECT * FROM supabase_managed_sentinel.platform_marker;")

    _setup_roles_and_sentinel(dst, marker=dst_marker)
    pre_restore_marker = _admin_sql(
        dst, "SELECT marker FROM supabase_managed_sentinel.platform_marker;"
    )[0][0]
    assert pre_restore_marker == dst_marker
    _assert_migration_owner_is_nonsuperuser(dst)
    # Migration-owner cannot touch provider sentinel or escalate before restore.
    with _connect(dst, user=dst["owner"], password=dst["owner_password"]) as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("SELECT current_user")
            assert cur.fetchone()[0] == dst["owner"]
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                cur.execute("SELECT * FROM supabase_managed_sentinel.platform_marker;")
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                cur.execute("CREATE ROLE mig_escalation;")
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                cur.execute("CREATE DATABASE mig_forbidden;")

    observed_restore_ver = _restore_public_schema_with_pg17(
        dst, network=network, dump_path=dump_path
    )
    assert parse_pg_major(observed_restore_ver) == 17
    assert dst["owner"].startswith(f"{OWNED_PREFIX}mig_")
    assert dst["owner"] != dst["runtime"]
    assert dst["owner"] != dst["bootstrap"]
    _assert_migration_owner_is_nonsuperuser(dst)

    dest_migrations = _django_migration_inventory(dst)
    dest_tables = _public_base_table_inventory(dst)
    assert dest_migrations == source_migrations
    assert dest_tables == source_tables

    _grant_runtime_on_public(dst)

    post_restore_markers = _admin_sql(
        dst, "SELECT marker FROM supabase_managed_sentinel.platform_marker ORDER BY id;"
    )
    assert [row[0] for row in post_restore_markers] == [dst_marker]
    assert src_marker not in {row[0] for row in post_restore_markers}
    sentinel_owner = _admin_sql(
        dst,
        "SELECT pg_get_userbyid(nspowner) FROM pg_namespace "
        "WHERE nspname = 'supabase_managed_sentinel';",
    )[0][0]
    assert sentinel_owner == dst["bootstrap"]

    runtime_env = _local_env(dst, user=dst["runtime"], password=dst["runtime_password"])
    restored = _summary_snapshot(runtime_env, seed["portfolio_id"], seed["user_id"])
    assert restored["current_user"] == dst["runtime"]
    assert restored["current_database"] == dst["dbname"]
    assert restored["current_user"] != dst["owner"]
    assert restored["current_user"] != dst["bootstrap"]
    assert restored["transaction_count"] == ORACLE["transaction_count"]
    assert restored["cash_ledger_count"] == ORACLE["cash_ledger_count"]
    assert Decimal(restored["cash_eur"]) == ORACLE["cash_eur"]
    assert Decimal(restored["current_value"]) == ORACLE["expected_current_value_eur"]
    assert restored["max_transaction_id"] == seed["transaction_id"]

    fk_rows = _admin_sql(
        dst,
        "SELECT linked_transaction_id FROM cash_ledger_entries "
        "WHERE entry_type = 'BUY_SETTLEMENT';",
    )
    assert fk_rows[0][0] == seed["transaction_id"]

    with _connect(dst, user=dst["runtime"], password=dst["runtime_password"]) as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("SELECT current_user, current_database()")
            assert cur.fetchone() == (dst["runtime"], dst["dbname"])
            cur.execute(
                "UPDATE historical_prices SET close_price = 50.00, source = 'runtime-dst' "
                "WHERE asset_symbol = 'AAPL' AND date = '2024-06-01';"
            )
            assert cur.rowcount == 1
            cur.execute("SELECT nextval(pg_get_serial_sequence('transactions', 'id'));")
            assert cur.fetchone()[0] > seed["transaction_id"]
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                cur.execute("CREATE TABLE runtime_forbidden_dst (id int);")
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                cur.execute("CREATE ROLE runtime_escalation_dst;")
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                cur.execute("SELECT * FROM supabase_managed_sentinel.platform_marker;")

    # Migration-owner still cannot read bootstrap-owned sentinel after restore.
    with _connect(dst, user=dst["owner"], password=dst["owner_password"]) as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                cur.execute("SELECT * FROM supabase_managed_sentinel.platform_marker;")

    source_final = _source_app_counts(src)
    assert source_final["txn"] == source_before_dump["txn"]
    assert source_final["cash"] == source_before_dump["cash"]
    assert source_final["sentinel"] == source_before_dump["sentinel"]
    assert source_final["migrations"] == source_before_dump["migrations"]
    assert Decimal(source_final["aapl_price"]) == Decimal("51.00")
