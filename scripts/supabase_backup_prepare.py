#!/usr/bin/env python3
"""Prepare-only Supabase recovery backup with disposable verifier (#125).

Explicit Supabase source (independent of KPULLA6_DB_TARGET / SQLite). Uses one
real ``pg_dump`` transport with an allowlisted client image chosen from the
verified source major (postgres:16 or postgres:17; ordinary DNS; optional
Docker network for synthetic harness). Exported ``REPEATABLE READ READ ONLY``
snapshot shared by dump and source evidence. Does **not** replace local fallback.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND = REPO_ROOT / "backend"
ACC_DIR = REPO_ROOT / "scripts" / "acceptance"
sys.path.insert(0, str(ACC_DIR))
sys.path.insert(0, str(BACKEND))

from supabase_backup_prepare_lib import (  # noqa: E402
    PREPARED_STATUS,
    BackupPrepareError,
    DisposableVerifierIdentity,
    assert_destination_has_no_provider_schema,
    assert_dump_archive_is_app_table_scope,
    assert_dump_excludes_provider_schemas,
    assert_prepare_versions_compatible,
    assert_public_schema_matches_django_app,
    compare_prepare_evidence,
    create_prepare_artifact_dir,
    expected_django_public_tables,
    format_backup_source_banner,
    operator_message,
    resolve_prepare_artifact_root,
    resolve_prepare_client_image,
    resolve_supabase_backup_source,
    sha256_file,
    write_prepare_manifest,
)
from canonical_table_digest import (  # noqa: E402
    CanonicalDigestError,
    apply_canonical_row_formatting,
    compute_table_row_digest,
    require_safe_table_idents,
)
from supabase_backup_replace_lib import (  # noqa: E402
    BackupReplaceError,
    exclusive_backup_lock,
    resolve_completed_artifact_root,
)

DOCKER = shutil.which("docker")
FORBIDDEN_COMPOSE = "kpulla6_postgres"
LIBPQ_AMBIENT = (
    "PGHOST",
    "PGHOSTADDR",
    "PGPORT",
    "PGDATABASE",
    "PGUSER",
    "PGPASSWORD",
    "PGPASSFILE",
    "PGSERVICE",
    "PGSERVICEFILE",
    "PGSSLMODE",
    "PGREQUIRESSL",
    "PGSSLROOTCERT",
    "PGSSLCERT",
    "PGSSLKEY",
    "PGSSLCRL",
    "PGCHANNELBINDING",
    "PGGSSENCMODE",
    "PGGSSLIB",
    "PGKRBSRVNAME",
    "PGSSPI",
)


def _run(cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, check=False, **kwargs)


def _scrub_libpq(env: dict) -> dict:
    cleaned = dict(env)
    for key in list(cleaned):
        if key.startswith("PG") or key in LIBPQ_AMBIENT or key in {
            "DATABASE_URL",
            "POSTGRES_DB",
            "POSTGRES_USER",
            "POSTGRES_PASSWORD",
            "POSTGRES_HOST",
            "POSTGRES_PORT",
        }:
            cleaned.pop(key, None)
    return cleaned


def _load_dotenv_if_allowed() -> None:
    if str(os.environ.get("KPULLA6_SUPABASE_BACKUP_SKIP_DOTENV", "")).strip() == "1":
        return
    env_path = REPO_ROOT / ".env"
    if not env_path.is_file():
        return
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv(env_path, override=False)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _connect_kwargs(source) -> dict:
    kwargs = {
        "dbname": source.name,
        "user": source.user,
        "password": source.password,
        "host": source.host,
        "port": source.port,
        "sslmode": source.options["sslmode"],
        "sslrootcert": source.options["sslrootcert"],
        "gssencmode": source.options["gssencmode"],
        "connect_timeout": 10,
    }
    # Optional explicit hostaddr for verify-full against a DNS name published on
    # loopback (synthetic harness). Never inherited from ambient libpq.
    hostaddr = str(os.environ.get("KPULLA6_SUPABASE_BACKUP_HOSTADDR", "")).strip()
    if hostaddr:
        if hostaddr not in {"127.0.0.1", "::1"}:
            raise BackupPrepareError(
                "KPULLA6_SUPABASE_BACKUP_HOSTADDR must be loopback when set"
            )
        kwargs["hostaddr"] = hostaddr
    return kwargs


def _connect_source(source):
    import psycopg

    conn = psycopg.connect(**_connect_kwargs(source))
    conn.autocommit = False
    return conn


def _connect_plain(*, dbname: str, user: str, password: str, host: str, port: str):
    """Connect to the disposable verifier on its owned loopback publish route.

    Explicit ``hostaddr`` + ``sslmode=disable`` + ``gssencmode=disable`` so ambient
    libpq env cannot redirect subsequent verifier/restore evidence connections.
    """
    import psycopg
    from pg_tcp_readiness import build_owned_loopback_connect_kwargs

    kwargs = build_owned_loopback_connect_kwargs(
        host=host,
        port=port,
        user=user,
        password=password,
        dbname=dbname,
        connect_timeout=10.0,
        statement_timeout_ms=None,
        sslmode=None,  # pins disable
        hostaddr=None,  # derived from loopback host
        gssencmode="disable",
    )
    return psycopg.connect(**kwargs)


def _begin_exported_snapshot(conn) -> str:
    conn.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
    row = conn.execute("SHOW transaction_read_only").fetchone()
    if not row or str(row[0]).lower() not in {"on", "true", "1"}:
        raise BackupPrepareError("source transaction is not read-only")
    # TLS identity: driver connected with verify-full; confirm libpq SSL is active.
    try:
        ssl_in_use = bool(conn.pgconn.ssl_in_use)
    except Exception as exc:  # noqa: BLE001
        raise BackupPrepareError("unable to verify TLS session state") from exc
    if not ssl_in_use:
        raise BackupPrepareError("source connection is not TLS-encrypted")
    snap = conn.execute("SELECT pg_export_snapshot()").fetchone()[0]
    if not snap:
        raise BackupPrepareError("failed to export source snapshot")
    return str(snap)


def _pg_dump_client_version(client_image: str) -> str:
    if not DOCKER:
        raise BackupPrepareError("docker is required for the pg_dump client image")
    if client_image not in {"postgres:16", "postgres:17"}:
        raise BackupPrepareError(
            f"refusing non-allowlisted pg_dump client image {client_image!r}"
        )
    run = _run([DOCKER, "run", "--rm", client_image, "pg_dump", "--version"])
    if run.returncode != 0:
        raise BackupPrepareError("unable to read pg_dump client version")
    return (run.stdout or "").strip()


def _server_version_source(conn) -> str:
    return conn.execute("SHOW server_version").fetchone()[0]


def _server_version_plain(cfg: dict) -> str:
    with _connect_plain(
        dbname=cfg["dbname"],
        user=cfg["owner"],
        password=cfg["owner_password"],
        host=cfg["host"],
        port=cfg["port"],
    ) as conn:
        return conn.execute("SHOW server_version").fetchone()[0]


def _inventory_on_conn(conn, *, enforce_no_provider: bool = False) -> dict:
    schema_owner_rows = conn.execute(
        "SELECT n.nspname, r.rolname "
        "FROM pg_catalog.pg_namespace n "
        "JOIN pg_catalog.pg_roles r ON r.oid = n.nspowner "
        "ORDER BY n.nspname"
    ).fetchall()
    schemas = [r[0] for r in schema_owner_rows]
    schema_owners = {str(r[0]): str(r[1]) for r in schema_owner_rows}
    tables = [
        r[0]
        for r in conn.execute(
            "SELECT tablename FROM pg_catalog.pg_tables "
            "WHERE schemaname = 'public' ORDER BY tablename"
        ).fetchall()
    ]
    sequences = [
        r[0]
        for r in conn.execute(
            "SELECT c.relname FROM pg_catalog.pg_class c "
            "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relkind = 'S' "
            "ORDER BY c.relname"
        ).fetchall()
    ]
    views = [
        r[0]
        for r in conn.execute(
            "SELECT c.relname FROM pg_catalog.pg_class c "
            "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relkind = 'v' ORDER BY c.relname"
        ).fetchall()
    ]
    matviews = [
        r[0]
        for r in conn.execute(
            "SELECT c.relname FROM pg_catalog.pg_class c "
            "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relkind = 'm' ORDER BY c.relname"
        ).fetchall()
    ]
    foreign_tables = [
        r[0]
        for r in conn.execute(
            "SELECT c.relname FROM pg_catalog.pg_class c "
            "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relkind = 'f' ORDER BY c.relname"
        ).fetchall()
    ]
    functions = [
        r[0]
        for r in conn.execute(
            "SELECT p.proname FROM pg_catalog.pg_proc p "
            "JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = 'public' AND p.prokind = 'f' "
            "ORDER BY p.proname"
        ).fetchall()
    ]
    procedures = [
        r[0]
        for r in conn.execute(
            "SELECT p.proname FROM pg_catalog.pg_proc p "
            "JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = 'public' AND p.prokind = 'p' "
            "ORDER BY p.proname"
        ).fetchall()
    ]
    expected = expected_django_public_tables()
    classified = assert_public_schema_matches_django_app(
        public_tables=tables,
        public_sequences=sequences,
        schemas=schemas,
        expected_tables=expected,
        public_views=views,
        public_matviews=matviews,
        public_foreign_tables=foreign_tables,
        public_functions=functions,
        public_procedures=procedures,
        schema_owners=schema_owners,
    )
    if enforce_no_provider:
        assert_destination_has_no_provider_schema(schemas)
    return {
        "schemas": schemas,
        "schema_owners": schema_owners,
        "public_tables": tables,
        "public_sequences": sequences,
        "classified": classified,
        "expected_table_count": len(expected),
    }


def _table_digest(conn, table: str) -> str:
    # Canonical collation-independent digest (shared with replace probes).
    try:
        return compute_table_row_digest(conn, schema="public", table=table)
    except CanonicalDigestError as exc:
        raise BackupPrepareError(str(exc)) from exc


def _collect_sql_evidence(conn, *, tables: list[str]) -> dict:
    try:
        apply_canonical_row_formatting(conn)
        require_safe_table_idents(tables)
    except CanonicalDigestError as exc:
        raise BackupPrepareError(str(exc)) from exc
    migrations = [
        f"{app}.{name}"
        for app, name in conn.execute(
            "SELECT app, name FROM public.django_migrations "
            'ORDER BY app COLLATE "C", name COLLATE "C"'
        ).fetchall()
    ]
    table_row_counts: dict[str, int] = {}
    table_row_digests: dict[str, str] = {}
    for table in tables:
        count = conn.execute(f'SELECT COUNT(*) FROM public."{table}"').fetchone()[0]
        table_row_counts[table] = int(count)
        table_row_digests[table] = _table_digest(conn, table) if count else ""

    cash_rows = conn.execute(
        "SELECT portfolio_id, currency, COALESCE(SUM(amount), 0) "
        "FROM public.cash_ledger_entries "
        "GROUP BY portfolio_id, currency "
        'ORDER BY portfolio_id, currency COLLATE "C"'
    ).fetchall()
    cash_by_portfolio_currency = [
        [int(pid), str(cur), str(Decimal(total).quantize(Decimal("0.01")))]
        for pid, cur, total in cash_rows
    ]

    fk_pairs = conn.execute(
        "SELECT id, linked_transaction_id FROM public.cash_ledger_entries "
        "WHERE linked_transaction_id IS NOT NULL "
        "ORDER BY id"
    ).fetchall()
    verified_pairs = []
    for entry_id, txn_id in fk_pairs:
        exists = conn.execute(
            "SELECT 1 FROM public.transactions WHERE id = %s", (txn_id,)
        ).fetchone()
        if not exists:
            raise BackupPrepareError("cash ledger relationship target missing")
        verified_pairs.append([int(entry_id), int(txn_id)])

    seq_rows = conn.execute(
        "SELECT c.relname, pg_sequence_last_value(c.oid) "
        "FROM pg_catalog.pg_class c "
        "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND c.relkind = 'S' "
        'ORDER BY c.relname COLLATE "C"'
    ).fetchall()
    sequence_last_values = {
        str(name): (int(val) if val is not None else None) for name, val in seq_rows
    }

    return {
        "migration_names": migrations,
        "table_row_counts": table_row_counts,
        "table_row_digests": table_row_digests,
        "cash_by_portfolio_currency": cash_by_portfolio_currency,
        "fk_linked_transaction_pairs": verified_pairs,
        "sequence_last_values": sequence_last_values,
    }


def _portfolio_valuations_via_django(
    *,
    dbname: str,
    user: str,
    password: str,
    host: str,
    port: str,
    sslrootcert: str | None,
    as_of_iso: str,
    snapshot_id: str | None = None,
    require_tls: bool = False,
) -> list[list]:
    """Django valuations under cached DB inputs.

    When ``snapshot_id`` is set, the Django DB connection begins
    ``REPEATABLE READ READ ONLY`` and imports that snapshot as its first SQL
    (exporter transaction must remain open). No market-data calls.
    """
    env = _scrub_libpq(
        {
            "PATH": os.environ.get("PATH", ""),
            "HOME": os.environ.get("HOME", str(REPO_ROOT)),
            "PYTHONPATH": str(BACKEND),
            "DJANGO_SETTINGS_MODULE": "config.settings",
            "DJANGO_SECRET_KEY": os.environ.get(
                "DJANGO_SECRET_KEY", "kpulla6-125-prepare-not-secret"
            ),
            "KPULLA6_SUPPRESS_DB_TARGET_BANNER": "1",
            "KPULLA6_BACKUP_VALUATION_AS_OF": as_of_iso,
            "KPULLA6_BACKUP_SNAPSHOT_ID": snapshot_id or "",
            "KPULLA6_BACKUP_REQUIRE_TLS": "1" if require_tls else "0",
        }
    )
    env.pop("DJANGO_TEST_USE_SQLITE", None)
    if sslrootcert:
        hostaddr = str(os.environ.get("KPULLA6_SUPABASE_BACKUP_HOSTADDR", "")).strip()
        django_host = hostaddr if hostaddr in {"127.0.0.1", "::1"} else host
        env.update(
            {
                "KPULLA6_DB_TARGET": "supabase",
                "KPULLA6_SUPABASE_DB_NAME": dbname,
                "KPULLA6_SUPABASE_DB_USER": user,
                "KPULLA6_SUPABASE_DB_PASSWORD": password,
                "KPULLA6_SUPABASE_DB_HOST": django_host,
                "KPULLA6_SUPABASE_DB_PORT": str(port),
                "KPULLA6_SUPABASE_SSL_ROOT_CERT": sslrootcert,
            }
        )
    else:
        env.update(
            {
                "KPULLA6_DB_TARGET": "local",
                "KPULLA6_LOCAL_DB_NAME": dbname,
                "KPULLA6_LOCAL_DB_USER": user,
                "KPULLA6_LOCAL_DB_PASSWORD": password,
                "KPULLA6_LOCAL_DB_HOST": host,
                "KPULLA6_LOCAL_DB_PORT": str(port),
            }
        )
    script = r"""
import json, os, django
from datetime import date
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()
from django.db import connection
from django.contrib.auth import get_user_model
import portfolios.dates as portfolio_dates
from portfolios.models import Portfolio
from portfolios.scope import resolve_portfolio_scope
from portfolios.summary_service import build_portfolio_summary

as_of = date.fromisoformat(os.environ["KPULLA6_BACKUP_VALUATION_AS_OF"])
portfolio_dates.current_date = lambda: as_of

snapshot_id = (os.environ.get("KPULLA6_BACKUP_SNAPSHOT_ID") or "").strip()
require_tls = os.environ.get("KPULLA6_BACKUP_REQUIRE_TLS", "") == "1"

connection.ensure_connection()
raw = connection.connection
if require_tls:
    if not bool(raw.pgconn.ssl_in_use):
        raise SystemExit("django source connection is not TLS-encrypted")
# Clear any ambient txn, then open the snapshot txn on the same libpq connection
# Django will reuse (autocommit off).
raw.rollback()
connection.set_autocommit(False)
raw.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
if snapshot_id:
    # Must be the first command after BEGIN (before any query).
    raw.execute("SET TRANSACTION SNAPSHOT %s", [snapshot_id])
row = raw.execute("SHOW transaction_read_only").fetchone()
if not row or str(row[0]).lower() not in {"on", "true", "1"}:
    raise SystemExit("django transaction is not read-only")

User = get_user_model()
out = []
try:
    for portfolio in Portfolio.objects.order_by("id"):
        user = User.objects.get(pk=portfolio.user_id)
        scope = resolve_portfolio_scope(user=user, portfolio_id=portfolio.id)
        summary = build_portfolio_summary(
            scope=scope,
            include_timeseries=False,
            display_currency=portfolio.base_currency,
            user=user,
        )
        out.append([
            portfolio.id,
            portfolio.base_currency,
            str(summary.current_value) if summary.current_value is not None else None,
            as_of.isoformat(),
        ])
finally:
    connection.rollback()
    connection.set_autocommit(True)
print(json.dumps({"as_of": as_of.isoformat(), "valuations": out}))
"""
    python = BACKEND / ".venv" / "bin" / "python3"
    result = _run([str(python), "-c", script], cwd=str(BACKEND), env=env)
    if result.returncode != 0:
        raise BackupPrepareError("oracle portfolio valuation failed")
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    if payload.get("as_of") != as_of_iso:
        raise BackupPrepareError("valuation as-of date mismatch")
    return payload["valuations"]


def _wait_post_export_gate() -> None:
    """Optional harness gate: pause after snapshot export until a file appears.

    Production leaves ``KPULLA6_SUPABASE_BACKUP_POST_EXPORT_GATE`` unset.
    """
    import time

    gate = str(os.environ.get("KPULLA6_SUPABASE_BACKUP_POST_EXPORT_GATE", "")).strip()
    if not gate:
        return
    gate_path = Path(gate)
    waiting = Path(str(gate_path) + ".waiting")
    waiting.parent.mkdir(parents=True, exist_ok=True)
    waiting.write_text("exported\n", encoding="utf-8")
    deadline = time.time() + 120.0
    while time.time() < deadline:
        if gate_path.is_file():
            return
        time.sleep(0.1)
    raise BackupPrepareError("post-export harness gate timed out")


def _collect_full_evidence_on_source_conn(
    conn,
    source,
    *,
    tables: list[str],
    snapshot_id: str,
    as_of_iso: str,
) -> dict:
    evidence = _collect_sql_evidence(conn, tables=tables)
    evidence["valuation_as_of"] = as_of_iso
    evidence["portfolio_valuations"] = _portfolio_valuations_via_django(
        dbname=source.name,
        user=source.user,
        password=source.password,
        host=source.host,
        port=source.port,
        sslrootcert=source.options["sslrootcert"],
        as_of_iso=as_of_iso,
        snapshot_id=snapshot_id,
        require_tls=True,
    )
    return evidence


def _collect_verifier_evidence(
    cfg: dict, *, tables: list[str], as_of_iso: str
) -> dict:
    with _connect_plain(
        dbname=cfg["dbname"],
        user=cfg["owner"],
        password=cfg["owner_password"],
        host=cfg["host"],
        port=cfg["port"],
    ) as conn:
        conn.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
        evidence = _collect_sql_evidence(conn, tables=tables)
        conn.execute("COMMIT")
    evidence["valuation_as_of"] = as_of_iso
    evidence["portfolio_valuations"] = _portfolio_valuations_via_django(
        dbname=cfg["dbname"],
        user=cfg["owner"],
        password=cfg["owner_password"],
        host=cfg["host"],
        port=cfg["port"],
        sslrootcert=None,
        as_of_iso=as_of_iso,
        snapshot_id=None,
        require_tls=False,
    )
    return evidence


def _dump_public_schema_with_snapshot(
    source,
    dump_path: Path,
    *,
    snapshot_id: str,
    secrets: list[str],
    client_image: str,
) -> None:
    if not DOCKER:
        raise BackupPrepareError("docker is required for the pg_dump client image")
    if client_image not in {"postgres:16", "postgres:17"}:
        raise BackupPrepareError(
            f"refusing non-allowlisted pg_dump client image {client_image!r}"
        )
    ca_file = Path(source.options["sslrootcert"]).resolve()
    if not ca_file.is_file() or ca_file.is_symlink():
        raise BackupPrepareError("CA path must be a normal file for dump client mount")

    # Mount only the CA file (not its parent directory).
    cmd = [
        DOCKER,
        "run",
        "--rm",
        "-e",
        "PGPASSWORD",
        "-e",
        "PGSSLMODE=verify-full",
        "-e",
        "PGSSLROOTCERT=/ca/root.crt",
        "-e",
        "PGGSSENCMODE=disable",
        "-v",
        f"{ca_file}:/ca/root.crt:ro",
    ]
    # Optional synthetic harness network (ordinary Docker DNS). Empty in production.
    docker_network = str(os.environ.get("KPULLA6_SUPABASE_BACKUP_DOCKER_NETWORK", "")).strip()
    if docker_network:
        if not docker_network.startswith("kpulla6_125_"):
            raise BackupPrepareError(
                "docker network must be an owned kpulla6_125_* synthetic/harness network"
            )
        cmd.extend(["--network", docker_network])
    # Dump host/port default to source; synthetic harness may use Docker DNS
    # alias on port 5432 while host-side driver uses published loopback port.
    dump_host = str(os.environ.get("KPULLA6_SUPABASE_BACKUP_DUMP_HOST", "")).strip() or source.host
    dump_port = str(os.environ.get("KPULLA6_SUPABASE_BACKUP_DUMP_PORT", "")).strip() or str(
        source.port
    )
    if not re.fullmatch(r"[0-9]{1,5}", dump_port) or not (1 <= int(dump_port) <= 65535):
        raise BackupPrepareError("invalid dump port")
    cmd.extend(
        [
            client_image,
            "pg_dump",
            "-h",
            dump_host,
            "-p",
            dump_port,
            "-U",
            source.user,
            "-d",
            source.name,
            "--schema=public",
            "--no-owner",
            "--no-acl",
            "--format=plain",
            f"--snapshot={snapshot_id}",
        ]
    )
    child_env = _scrub_libpq({**os.environ})
    child_env["PGPASSWORD"] = source.password
    run = _run(cmd, env=child_env)
    if run.returncode != 0:
        raise BackupPrepareError("pg_dump failed")
    text = run.stdout or ""
    if "CREATE TABLE" not in text or len(text) < 500:
        raise BackupPrepareError("pg_dump produced an incomplete or empty archive")
    if "supabase_managed_sentinel" in text:
        raise BackupPrepareError("dump unexpectedly includes managed sentinel schema")
    assert_dump_excludes_provider_schemas(text)
    assert_dump_archive_is_app_table_scope(text)
    filtered = "\n".join(
        line
        for line in text.splitlines()
        if line.strip() not in {"CREATE SCHEMA public;", "CREATE SCHEMA public"}
    )
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    fd = os.open(str(dump_path), flags, mode=0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(filtered + "\n")
    os.chmod(dump_path, stat.S_IRUSR | stat.S_IWUSR)


def _start_verifier(
    *, name: str, user: str, password: str, db: str, port: int, client_image: str
) -> str:
    if not DOCKER:
        raise BackupPrepareError("docker is required to start the disposable verifier")
    if FORBIDDEN_COMPOSE in name:
        raise BackupPrepareError("refuses Compose maintenance container name")
    if client_image not in {"postgres:16", "postgres:17"}:
        raise BackupPrepareError(
            f"refusing non-allowlisted verifier image {client_image!r}"
        )
    run = _run(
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
            client_image,
        ]
    )
    if run.returncode != 0:
        raise BackupPrepareError("failed to start verifier container")
    cid = (run.stdout or "").strip()
    if len(cid) < 12:
        raise BackupPrepareError("verifier container id missing after start")
    return cid


def _wait_ready_verifier(cfg: dict, timeout: float = 60.0) -> None:
    """Wait for authenticated SELECT 1 on the verifier's published loopback TCP.

    Socket-only ``pg_isready`` inside the container can pass against the official
    image's temporary init server while the host port still refuses connections.
    """
    from pg_tcp_readiness import PgTcpReadinessError, wait_for_authenticated_select1

    try:
        wait_for_authenticated_select1(
            host=cfg["host"],
            port=cfg["port"],
            user=cfg["owner"],
            password=cfg["owner_password"],
            dbname=cfg["dbname"],
            timeout=timeout,
            connect_timeout=2.0,
            statement_timeout_ms=2000,
        )
    except PgTcpReadinessError:
        # No exception chaining — keep diagnostics credential-safe.
        raise BackupPrepareError("verifier database not ready") from None


def _assert_verifier_publish_identity(cfg: dict) -> None:
    """Validate name/port/loopback/tmpfs via inspect only (no SQL login)."""
    cid = cfg["container_id"]
    inspect = _run(
        [
            DOCKER,
            "inspect",
            "--format",
            "{{json .HostConfig.PortBindings}}|{{json .HostConfig.Tmpfs}}|{{json .Mounts}}|{{.Name}}",
            cid,
        ]
    )
    if inspect.returncode != 0:
        raise BackupPrepareError("verifier identity inspect failed")
    out = inspect.stdout or ""
    if cfg["container_name"] not in out:
        raise BackupPrepareError("verifier name mismatch for captured id")
    # Loopback mapping for the planned host port.
    if f'"HostPort":"{cfg["port"]}"' not in out and f'"HostPort": "{cfg["port"]}"' not in out:
        raise BackupPrepareError("verifier is not published on the expected host port")
    if "127.0.0.1" not in out:
        raise BackupPrepareError("verifier port binding is not loopback")
    # Prefer explicit tmpfs for PGDATA; refuse named/bind mounts.
    parts = out.split("|")
    mounts_json = parts[-1] if parts else out
    tmpfs_json = parts[1] if len(parts) > 1 else ""
    if "postgres_data" in mounts_json or "kpulla6_pgdata" in mounts_json:
        raise BackupPrepareError("verifier unexpectedly attached to app volume")
    if '"Type":"bind"' in mounts_json or '"Type": "bind"' in mounts_json:
        raise BackupPrepareError("verifier has unexpected bind mounts")
    if "/var/lib/postgresql/data" not in tmpfs_json and "/var/lib/postgresql/data" not in out:
        raise BackupPrepareError("verifier tmpfs/PGDATA identity missing")
    if cfg["host"] not in {"127.0.0.1", "localhost"}:
        raise BackupPrepareError("verifier host must remain loopback")


def _assert_verifier_sql_identity(cfg: dict) -> None:
    """Positively validate SQL identity after TCP readiness on the owned route."""
    with _connect_plain(
        dbname=cfg["dbname"],
        user=cfg["owner"],
        password=cfg["owner_password"],
        host=cfg["host"],
        port=cfg["port"],
    ) as conn:
        row = conn.execute("SELECT current_database(), current_user").fetchone()
        if row[0] != cfg["dbname"] or row[1] != cfg["owner"]:
            raise BackupPrepareError("verifier SQL identity mismatch")


def _assert_verifier_runtime_identity(cfg: dict) -> None:
    """Positively validate loopback publish, tmpfs, and SQL identity."""
    _assert_verifier_publish_identity(cfg)
    _assert_verifier_sql_identity(cfg)


def _rm_verifier_by_id(cid: str, *, expected_name: str) -> None:
    if not cid or not DOCKER:
        return
    inspect = _run(
        [DOCKER, "inspect", "--format", "{{.Id}} {{.Name}}", cid]
    )
    out = inspect.stdout or ""
    if inspect.returncode != 0:
        return
    if expected_name not in out or not expected_name.startswith("kpulla6_125_"):
        return
    if cid[:12] not in out and cid not in out:
        return
    _run([DOCKER, "rm", "-f", cid])


def _restore_public_schema(cfg: dict, dump_path: Path) -> None:
    raw = dump_path.read_text(encoding="utf-8")
    if "CREATE TABLE" not in raw or len(raw) < 500:
        raise BackupPrepareError("refusing to restore malformed/invalid archive")
    child_env = _scrub_libpq({**os.environ})
    child_env["PGPASSWORD"] = cfg["owner_password"]
    run = _run(
        [
            DOCKER,
            "exec",
            "-i",
            "-e",
            "PGPASSWORD",
            cfg["container_id"],
            "psql",
            "-U",
            cfg["owner"],
            "-d",
            cfg["dbname"],
            "-v",
            "ON_ERROR_STOP=1",
        ],
        input=raw,
        env=child_env,
    )
    if run.returncode != 0:
        raise BackupPrepareError("verifier restore failed")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Prepare and verify a private Supabase recovery backup (no local replace)."
    )
    parser.add_argument(
        "--artifact-root",
        default="",
        help="Must resolve under backups/supabase-prepare (private ignored root).",
    )
    parser.add_argument(
        "--stamp",
        default="",
        help="Optional YYYYMMDD_HHMMSS stamp.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    _load_dotenv_if_allowed()
    # Prefer env stamp for real `make backup-supabase` acceptance injection.
    stamp_env = str(os.environ.get("KPULLA6_SUPABASE_BACKUP_STAMP", "")).strip()
    secrets: list[str] = []
    verifier_cfg: dict | None = None
    artifact_dir: Path | None = None
    status = "failed"
    error_message = ""
    source_conn = None

    try:
        if not DOCKER:
            raise BackupPrepareError("docker is required")
        # Shared exclusive lock with #126 replace (under completed-set root).
        completed_root = resolve_completed_artifact_root(REPO_ROOT, None)
        with exclusive_backup_lock(completed_root):
            source = resolve_supabase_backup_source(os.environ)
            secrets.extend(
                [
                    source.password,
                    str(os.environ.get("KPULLA6_SUPABASE_DB_PASSWORD", "")),
                    str(os.environ.get("KPULLA6_SUPABASE_BACKUP_DB_PASSWORD", "")),
                ]
            )
            print(format_backup_source_banner(source))

            # Load Django app registry for exact public-table inventory (SQLite settings
            # only for model metadata — never for the backup source connection).
            os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
            prev_sqlite = os.environ.get("DJANGO_TEST_USE_SQLITE")
            os.environ["DJANGO_TEST_USE_SQLITE"] = "1"
            os.environ.setdefault("KPULLA6_SUPPRESS_DB_TARGET_BANNER", "1")
            try:
                import django

                django.setup()
                _ = expected_django_public_tables()
            finally:
                if prev_sqlite is None:
                    os.environ.pop("DJANGO_TEST_USE_SQLITE", None)
                else:
                    os.environ["DJANGO_TEST_USE_SQLITE"] = prev_sqlite

            stamp = (
                args.stamp.strip()
                or stamp_env
                or datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            )
            root = resolve_prepare_artifact_root(
                REPO_ROOT, args.artifact_root or None
            )
            artifact_dir = create_prepare_artifact_dir(root, stamp=stamp)
            relpath = str(artifact_dir.relative_to(REPO_ROOT))

            # Probe source major before starting the verifier so the allowlisted
            # client/verifier image matches (16→16 or 17→17; no free-form override).
            source_conn = _connect_source(source)
            src_ver = _server_version_source(source_conn)
            client_image = resolve_prepare_client_image(src_ver)

            token = uuid.uuid4().hex[:8]
            planned_name = f"kpulla6_125_verify_{token}"
            verifier_cfg = {
                "container_name": planned_name,
                "dbname": f"kpulla6_125_verify_{token}",
                "owner": f"kpulla6_125_own_{token}",
                "owner_password": f"own_{uuid.uuid4().hex}",
                "host": "127.0.0.1",
                "port": str(_free_port()),
                "container_id": "",
                "client_image": client_image,
            }
            secrets.append(verifier_cfg["owner_password"])

            cid = _start_verifier(
                name=verifier_cfg["container_name"],
                user=verifier_cfg["owner"],
                password=verifier_cfg["owner_password"],
                db=verifier_cfg["dbname"],
                port=int(verifier_cfg["port"]),
                client_image=client_image,
            )
            verifier_cfg["container_id"] = cid
            identity = DisposableVerifierIdentity(
                container_id=cid,
                container_name=verifier_cfg["container_name"],
                database_name=verifier_cfg["dbname"],
                owner_user=verifier_cfg["owner"],
                host=verifier_cfg["host"],
                port=verifier_cfg["port"],
            )
            identity.assert_owned()
            # Inspect-only publish/tmpfs checks before any readiness login.
            _assert_verifier_publish_identity(verifier_cfg)
            running = _run(
                [
                    DOCKER,
                    "inspect",
                    "--format",
                    "{{.Id}} {{.Name}} {{.State.Running}}",
                    cid,
                ]
            )
            if running.returncode != 0 or verifier_cfg["container_name"] not in (
                running.stdout or ""
            ) or "true" not in (running.stdout or ""):
                raise BackupPrepareError("verifier identity inspect failed")
            _wait_ready_verifier(verifier_cfg)
            # SQL identity on the same owned loopback route after TCP readiness.
            _assert_verifier_sql_identity(verifier_cfg)

            snapshot_id = _begin_exported_snapshot(source_conn)
            # Optional harness coordination after export (unset in production).
            _wait_post_export_gate()
            ver_ver = _server_version_plain(verifier_cfg)
            dump_ver = _pg_dump_client_version(client_image)
            compat = assert_prepare_versions_compatible(
                source_version=src_ver,
                verifier_version=ver_ver,
                dump_client_version=dump_ver,
            )
            if compat.get("client_image") != client_image:
                raise BackupPrepareError(
                    "allowlisted client image drifted after version checks; stop"
                )

            inventory = _inventory_on_conn(source_conn)
            tables = inventory["public_tables"]
            as_of_iso = datetime.now(timezone.utc).date().isoformat()
            # SQL evidence + Django valuation (SET TRANSACTION SNAPSHOT) while exporter open.
            source_evidence = _collect_full_evidence_on_source_conn(
                source_conn,
                source,
                tables=tables,
                snapshot_id=snapshot_id,
                as_of_iso=as_of_iso,
            )

            dump_path = artifact_dir / "app_public.dump.sql"
            _dump_public_schema_with_snapshot(
                source,
                dump_path,
                snapshot_id=snapshot_id,
                secrets=secrets,
                client_image=client_image,
            )
            # Keep exporter open until dump returns; then close snapshot txn.
            source_conn.execute("COMMIT")
            source_conn.close()
            source_conn = None

            _restore_public_schema(verifier_cfg, dump_path)
            # Restored public object scope must still match Django inventory;
            # provider schemas (e.g. pgbouncer) must not appear on the verifier.
            with _connect_plain(
                dbname=verifier_cfg["dbname"],
                user=verifier_cfg["owner"],
                password=verifier_cfg["owner_password"],
                host=verifier_cfg["host"],
                port=verifier_cfg["port"],
            ) as vconn:
                _inventory_on_conn(vconn, enforce_no_provider=True)
            verifier_evidence = _collect_verifier_evidence(
                verifier_cfg, tables=tables, as_of_iso=as_of_iso
            )

            # Sequence non-MVCC: compare verifier sequences to values encoded by restore
            # (collected on verifier), against source evidence captured on the snapshot
            # session before dump. If dump/restore sequence state diverges from that
            # session observation, fail closed.
            compare_prepare_evidence(source_evidence, verifier_evidence)

            dump_hash = sha256_file(dump_path)
            status = PREPARED_STATUS
            write_prepare_manifest(
                artifact_dir,
                {
                    "status": PREPARED_STATUS,
                    "phase": "prepare",
                    "completed_backup_set": False,
                    "ready_for_replace": False,
                    "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                    "artifact_relpath": relpath,
                    "dump_relpath": f"{relpath}/app_public.dump.sql",
                    "dump_bytes": dump_path.stat().st_size,
                    "dump_sha256": dump_hash,
                    "source": {
                        "mode": source.mode,
                        "host": source.host,
                        "port": source.port,
                        "name": source.name,
                        "user": source.user,
                        "sslmode": source.options.get("sslmode"),
                        "dedicated_backup_role": source.read_only_role,
                    },
                    "verifier": {
                        "container_id": cid[:12],
                        "container": verifier_cfg["container_name"],
                        "database": verifier_cfg["dbname"],
                        "user": verifier_cfg["owner"],
                        "host": verifier_cfg["host"],
                        "port": verifier_cfg["port"],
                    },
                    "compatibility": compat,
                    "inventory": {
                        "excluded_provider": inventory["classified"]["excluded_provider"],
                        "expected_table_count": inventory["expected_table_count"],
                        "public_table_count": len(tables),
                    },
                    "evidence_summary": {
                        "migration_count": len(source_evidence["migration_names"]),
                        "cash_bucket_count": len(
                            source_evidence["cash_by_portfolio_currency"]
                        ),
                        "portfolio_valuation_count": len(
                            source_evidence["portfolio_valuations"]
                        ),
                        "portfolio_valuations": source_evidence["portfolio_valuations"],
                        "valuation_as_of": source_evidence["valuation_as_of"],
                        "fk_pair_count": len(
                            source_evidence["fk_linked_transaction_pairs"]
                        ),
                    },
                    "handoff_for_126": {
                        "prepared_artifact": relpath,
                        "dump_sha256": dump_hash,
                        "requires_explicit_approval_to_replace_local": True,
                        "retention_prune": False,
                    },
                },
                secrets=secrets,
            )
            print(f"Prepare OK: {relpath}")
            print(f"status: {PREPARED_STATUS}")
            print("completed_backup_set: false")
            print("ready_for_replace: false")
            return 0

    except (BackupPrepareError, BackupReplaceError) as exc:
        error_message = operator_message(exc, secrets=secrets)
        status = "failed"
        print(f"ERROR: {error_message}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001
        error_message = operator_message(exc, secrets=secrets)
        status = "failed"
        print(f"ERROR: {error_message}", file=sys.stderr)
        return 1
    finally:
        if source_conn is not None:
            try:
                source_conn.close()
            except Exception:
                pass
        if verifier_cfg and verifier_cfg.get("container_id"):
            _rm_verifier_by_id(
                verifier_cfg["container_id"],
                expected_name=verifier_cfg["container_name"],
            )
        if artifact_dir is not None and status != PREPARED_STATUS:
            try:
                write_prepare_manifest(
                    artifact_dir,
                    {
                        "status": status,
                        "phase": "prepare",
                        "completed_backup_set": False,
                        "ready_for_replace": False,
                        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                        "error": error_message or "prepare failed",
                    },
                    secrets=secrets,
                )
            except Exception:
                marker = artifact_dir / "INCOMPLETE"
                try:
                    marker.write_text("prepare failed\n", encoding="utf-8")
                    os.chmod(marker, stat.S_IRUSR | stat.S_IWUSR)
                except OSError:
                    pass


if __name__ == "__main__":
    raise SystemExit(main())
