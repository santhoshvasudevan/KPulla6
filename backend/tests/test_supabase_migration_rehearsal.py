"""#124 synthetic Supabase initial-migration rehearsal on disposable PostgreSQL.

Two owned tmpfs containers (source + destination). Never uses Compose
``kpulla6_postgres``, never reads host ``.env`` / libpq defaults for routing,
never contacts live Supabase or market-data providers.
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
sys.path.insert(0, str(REPO_ROOT / "scripts" / "acceptance"))

from pg_tcp_readiness import wait_for_authenticated_select1  # noqa: E402
from supabase_rehearsal_lib import (  # noqa: E402
    DisposableIdentity,
    RehearsalSafetyError,
    assert_pg_clients_compatible,
    parse_pg_major,
    runtime_grant_sql,
)

# Independent oracle for seeded synthetic book (EUR cash + AAPL).
ORACLE = {
    "cash_eur": Decimal("1000.00"),
    "aapl_units": Decimal("10"),
    "aapl_price_eur": Decimal("50.00"),
    "aapl_market_value_eur": Decimal("500.00"),
    "expected_current_value_eur": Decimal("1500.00"),
    "transaction_count": 1,
    "cash_ledger_count": 2,  # CASH_DEPOSIT + BUY_SETTLEMENT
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



def _start_postgres(*, name: str, user: str, password: str, db: str, port: int, image: str = "postgres:16") -> None:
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


def _scrub_libpq(env: dict) -> dict:
    """Never inherit ambient libpq routing into disposable connections."""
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
            # Keep only the explicit KPULLA6_LOCAL_* we set below.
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
            "DJANGO_SECRET_KEY": "kpulla6-124-synthetic-not-secret",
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


def _admin_sql(cfg: dict, sql: str, params=None):
    with _connect(cfg, user=cfg["owner"], password=cfg["owner_password"]) as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute(sql, params)
            if cur.description:
                return cur.fetchall()
            return None


def _server_version(cfg: dict) -> str:
    rows = _admin_sql(cfg, "SHOW server_version;")
    return rows[0][0]


def _pg_dump_client_version(container: str) -> str:
    out = _run([DOCKER, "exec", container, "pg_dump", "--version"])
    return out.stdout.strip()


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


@pytest.fixture
def rehearsal_pair(tmp_path):
    if not DOCKER or not VENV_PYTHON.exists():
        pytest.skip("docker and backend venv required for disposable rehearsal")

    token = uuid.uuid4().hex[:8]
    containers: list[str] = []
    work = REPO_ROOT / "tmp" / f"rehearsal_124_{token}"
    work.mkdir(parents=True, exist_ok=False)

    try:
        src = {
            "container": f"kpulla6_124_src_{token}",
            "dbname": f"kpulla6_124_src_{token}",
            "owner": f"kpulla6_124_own_{token}",
            "owner_password": f"own_{uuid.uuid4().hex}",
            "runtime": f"kpulla6_124_rt_{token}",
            "runtime_password": f"rt_{uuid.uuid4().hex}",
            "host": "127.0.0.1",
            "port": str(_free_port()),
            "label": "source",
        }
        dst = {
            "container": f"kpulla6_124_dst_{token}",
            "dbname": f"kpulla6_124_dst_{token}",
            "owner": f"kpulla6_124_own_{token}",
            "owner_password": f"own_{uuid.uuid4().hex}",
            "runtime": f"kpulla6_124_rt_{token}",
            "runtime_password": f"rt_{uuid.uuid4().hex}",
            "host": "127.0.0.1",
            "port": str(_free_port()),
            "label": "destination",
        }

        for cfg in (src, dst):
            DisposableIdentity(
                container_name=cfg["container"],
                database_name=cfg["dbname"],
                owner_user=cfg["owner"],
                host=cfg["host"],
                port=cfg["port"],
                label=cfg["label"],
            ).assert_owned()
            _start_postgres(
                name=cfg["container"],
                user=cfg["owner"],
                password=cfg["owner_password"],
                db=cfg["dbname"],
                port=int(cfg["port"]),
            )
            containers.append(cfg["container"])
            _wait_ready(
                host=cfg["host"],
                port=cfg["port"],
                user=cfg["owner"],
                password=cfg["owner_password"],
                db=cfg["dbname"],
            )
            inspect = _run(
                [DOCKER, "inspect", "-f", "{{.Name}} {{.State.Running}}", cfg["container"]]
            )
            assert cfg["container"] in inspect.stdout and "true" in inspect.stdout

        yield {"src": src, "dst": dst, "work": work}
    finally:
        for name in containers:
            subprocess.run(
                [DOCKER, "rm", "-f", name],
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
    """Seed known cash + AAPL holdings with cached price; return ids for oracle checks."""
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
            username="rehearsal124",
            email="rehearsal124@example.com",
            password="unused-synthetic",
        )
        portfolio = Portfolio.objects.create(
            user=user,
            name="Rehearsal Portfolio",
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
            "django_migration_count": __import__("django.db.migrations.recorder", fromlist=["MigrationRecorder"]).MigrationRecorder.Migration.objects.count(),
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
    runtime = cfg["runtime"]
    runtime_password = cfg["runtime_password"]
    _admin_sql(
        cfg,
        f"""
        DO $$
        BEGIN
          IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{runtime}') THEN
            CREATE ROLE {runtime} LOGIN PASSWORD '{runtime_password}' NOSUPERUSER NOCREATEDB NOCREATEROLE;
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


def _psql_client_version(container: str) -> str:
    out = _run([DOCKER, "exec", container, "psql", "--version"])
    return out.stdout.strip()


def _grant_runtime_on_public(cfg: dict) -> None:
    sql = runtime_grant_sql(cfg["runtime"])
    # Also allow CONNECT/USAGE for the runtime role.
    preamble = f'GRANT CONNECT ON DATABASE "{cfg["dbname"]}" TO "{cfg["runtime"]}";\n'
    preamble += f'GRANT USAGE ON SCHEMA public TO "{cfg["runtime"]}";\n'
    _admin_sql(cfg, preamble + sql)


def _dump_public_schema(cfg: dict, dump_path: Path) -> None:
    # App-only dump: public schema. Managed sentinel schema is excluded.
    result = subprocess.run(
        [
            DOCKER,
            "exec",
            "-e",
            f"PGPASSWORD={cfg['owner_password']}",
            cfg["container"],
            "pg_dump",
            "-U",
            cfg["owner"],
            "-d",
            cfg["dbname"],
            "--schema=public",
            "--no-owner",
            "--no-acl",
            "--format=plain",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "CREATE TABLE" in result.stdout
    assert "supabase_managed_sentinel" not in result.stdout
    # Validate artifact is non-empty SQL before writing.
    assert len(result.stdout) > 1000
    # Destination already has schema public; drop redundant CREATE SCHEMA lines.
    filtered = "\n".join(
        line
        for line in result.stdout.splitlines()
        if line.strip() not in {"CREATE SCHEMA public;", "CREATE SCHEMA public"}
    )
    dump_path.write_text(filtered + "\n")


def _restore_public_schema(cfg: dict, dump_path: Path) -> None:
    # Feed dump via docker exec stdin; do not print contents.
    result = subprocess.run(
        [
            DOCKER,
            "exec",
            "-i",
            "-e",
            f"PGPASSWORD={cfg['owner_password']}",
            cfg["container"],
            "psql",
            "-U",
            cfg["owner"],
            "-d",
            cfg["dbname"],
            "-v",
            "ON_ERROR_STOP=1",
        ],
        input=dump_path.read_text(),
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_version_mismatch_stops_before_restore_mutation(rehearsal_pair):
    """Incompatible destination major must abort before dump restore."""
    src = rehearsal_pair["src"]
    # Start a disposable PG15 destination solely for the version gate (owned id).
    token = uuid.uuid4().hex[:8]
    bad = {
        "container": f"kpulla6_124_bad_{token}",
        "dbname": f"kpulla6_124_bad_{token}",
        "owner": f"kpulla6_124_own_{token}",
        "owner_password": f"own_{uuid.uuid4().hex}",
        "host": "127.0.0.1",
        "port": str(_free_port()),
        "label": "bad-destination",
    }
    DisposableIdentity(
        container_name=bad["container"],
        database_name=bad["dbname"],
        owner_user=bad["owner"],
        host=bad["host"],
        port=bad["port"],
        label=bad["label"],
    ).assert_owned()
    try:
        _start_postgres(
            name=bad["container"],
            user=bad["owner"],
            password=bad["owner_password"],
            db=bad["dbname"],
            port=int(bad["port"]),
            image="postgres:15",
        )
        _wait_ready(
            host=bad["host"],
            port=bad["port"],
            user=bad["owner"],
            password=bad["owner_password"],
            db=bad["dbname"],
        )
        src_ver = _server_version(src)
        bad_ver = _server_version(bad)
        client_ver = _pg_dump_client_version(src["container"])
        with pytest.raises(RehearsalSafetyError, match="mismatch|incompatible"):
            assert_pg_clients_compatible(
                source_version=src_ver,
                destination_version=bad_ver,
                dump_client_version=client_ver,
            )
        # Destination remains empty (no restore mutation).
        rows = _admin_sql(
            bad,
            "SELECT COUNT(*) FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_name = 'django_migrations';",
        )
        assert rows[0][0] == 0
    finally:
        subprocess.run(
            [DOCKER, "rm", "-f", bad["container"]],
            capture_output=True,
            text=True,
            check=False,
        )


def test_synthetic_app_schema_dump_restore_roles_and_oracle(rehearsal_pair):
    src = rehearsal_pair["src"]
    dst = rehearsal_pair["dst"]
    work = rehearsal_pair["work"]
    src_marker = f"src-do-not-restore-{uuid.uuid4().hex[:8]}"
    dst_marker = f"dst-pre-restore-{uuid.uuid4().hex[:8]}"
    assert src_marker != dst_marker

    src_ver = _server_version(src)
    dst_ver = _server_version(dst)
    dump_client_ver = _pg_dump_client_version(src["container"])
    restore_client_ver = _psql_client_version(dst["container"])
    compat = assert_pg_clients_compatible(
        source_version=src_ver,
        destination_version=dst_ver,
        dump_client_version=dump_client_ver,
    )
    assert compat["source_major"] == 16
    # Compare dump and restore client majors before any restore writes.
    assert parse_pg_major(dump_client_ver) == parse_pg_major(restore_client_ver)
    assert_pg_clients_compatible(
        source_version=src_ver,
        destination_version=dst_ver,
        dump_client_version=restore_client_ver,
    )

    src_env = _local_env(src)  # owner/migration identity for schema + seed only
    _migrate(src_env)
    _setup_roles_and_sentinel(src, marker=src_marker)
    seed = _seed_synthetic_book(src_env)
    assert Decimal(seed["cash_eur"]) == ORACLE["cash_eur"]
    assert seed["transaction_count"] == ORACLE["transaction_count"]
    assert seed["cash_ledger_count"] == ORACLE["cash_ledger_count"]
    assert Decimal(seed["current_value"]) == ORACLE["expected_current_value_eur"]

    _grant_runtime_on_public(src)

    # Archive invariance anchors: capture before dump, recheck immediately after dump
    # (before any deliberate post-dump runtime DML probe).
    source_before_dump = _source_app_counts(src)
    assert source_before_dump["sentinel"] == 1
    assert Decimal(source_before_dump["aapl_price"]) == ORACLE["aapl_price_eur"]

    dump_path = work / "app_public.dump.sql"
    _dump_public_schema(src, dump_path)

    source_after_dump = _source_app_counts(src)
    assert source_after_dump == source_before_dump

    # Deliberate synthetic runtime DML probe on source — separate from archive invariance.
    with _connect(src, user=src["runtime"], password=src["runtime_password"]) as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("SELECT current_user, current_database()")
            assert cur.fetchone() == (src["runtime"], src["dbname"])
            cur.execute("SELECT COUNT(*) FROM transactions;")
            assert cur.fetchone()[0] == 1
            cur.execute(
                "UPDATE historical_prices SET close_price = 51.00, source = 'runtime-dml' "
                "WHERE asset_symbol = 'AAPL' AND date = '2024-06-01';"
            )
            assert cur.rowcount == 1
            cur.execute("SELECT nextval(pg_get_serial_sequence('transactions', 'id'));")
            next_id = cur.fetchone()[0]
            assert next_id > seed["transaction_id"]
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                cur.execute("CREATE TABLE runtime_forbidden (id int);")
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                cur.execute("CREATE ROLE runtime_escalation;")
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                cur.execute("SELECT * FROM supabase_managed_sentinel.platform_marker;")

    # Destination managed-schema sentinel exists before restore and must stay untouched.
    _setup_roles_and_sentinel(dst, marker=dst_marker)
    pre_restore_marker = _admin_sql(
        dst, "SELECT marker FROM supabase_managed_sentinel.platform_marker;"
    )[0][0]
    assert pre_restore_marker == dst_marker

    # Destination restore uses the pre-DML dump (consistent snapshot).
    _restore_public_schema(dst, dump_path)
    _grant_runtime_on_public(dst)

    post_restore_markers = _admin_sql(
        dst, "SELECT marker FROM supabase_managed_sentinel.platform_marker ORDER BY id;"
    )
    assert [row[0] for row in post_restore_markers] == [dst_marker]
    assert src_marker not in {row[0] for row in post_restore_markers}

    # Representative Django read under restored runtime credentials (not owner).
    runtime_env = _local_env(dst, user=dst["runtime"], password=dst["runtime_password"])
    restored = _summary_snapshot(runtime_env, seed["portfolio_id"], seed["user_id"])
    assert restored["current_user"] == dst["runtime"]
    assert restored["current_database"] == dst["dbname"]
    assert restored["current_user"] != dst["owner"]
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
            cur.execute("SELECT nextval(pg_get_serial_sequence('transactions', 'id'));")
            assert cur.fetchone()[0] > seed["transaction_id"]
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                cur.execute("CREATE TABLE runtime_forbidden_dst (id int);")
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                cur.execute("CREATE ROLE runtime_escalation_dst;")
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                cur.execute("SELECT * FROM supabase_managed_sentinel.platform_marker;")

    # New object created by migration owner. Default privileges from an earlier grant
    # pass may already apply; revoke then prove denial, then re-apply bounded grants.
    _admin_sql(dst, "CREATE TABLE public.rehearsal_new_object (id serial PRIMARY KEY, note text);")
    _admin_sql(
        dst,
        f'REVOKE ALL ON TABLE public.rehearsal_new_object FROM "{dst["runtime"]}"; '
        f'REVOKE ALL ON SEQUENCE public.rehearsal_new_object_id_seq FROM "{dst["runtime"]}";',
    )
    with _connect(dst, user=dst["runtime"], password=dst["runtime_password"]) as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                cur.execute("INSERT INTO rehearsal_new_object (note) VALUES ('denied');")
    _grant_runtime_on_public(dst)
    with _connect(dst, user=dst["runtime"], password=dst["runtime_password"]) as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute(
                "SELECT has_table_privilege(current_user, 'rehearsal_new_object', 'INSERT')"
            )
            assert cur.fetchone()[0] is True
            cur.execute("INSERT INTO rehearsal_new_object (note) VALUES ('ok');")
            cur.execute("SELECT note FROM rehearsal_new_object;")
            assert cur.fetchone()[0] == "ok"

    # Destination managed marker remains untouched after restore + grant work.
    final_markers = _admin_sql(
        dst, "SELECT marker FROM supabase_managed_sentinel.platform_marker ORDER BY id;"
    )
    assert [row[0] for row in final_markers] == [dst_marker]

    # Source archive invariance (pre/post dump) already asserted. Post-dump runtime DML
    # may change price; app row counts / migrations / sentinel stay stable.
    source_after_probe = _source_app_counts(src)
    assert source_after_probe["txn"] == source_before_dump["txn"]
    assert source_after_probe["cash"] == source_before_dump["cash"]
    assert source_after_probe["sentinel"] == source_before_dump["sentinel"]
    assert source_after_probe["migrations"] == source_before_dump["migrations"]
    assert Decimal(source_after_probe["aapl_price"]) == Decimal("51.00")
