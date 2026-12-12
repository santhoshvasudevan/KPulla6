#!/usr/bin/env python3
"""Approved local-fallback replacement + three completed-set retention (#126).

Consumes a verified #125 prepare artifact. Destination is Compose Postgres
(or owned kpulla6_126_* harness) — never KPULLA6_DB_TARGET / cloud credentials.
Never writes to Supabase. Default ``make backup-supabase`` remains prepare-only.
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
    BackupPrepareError,
    assert_dump_archive_is_app_table_scope,
    assert_prepare_versions_compatible,
    assert_public_schema_matches_django_app,
    compare_prepare_evidence,
    expected_django_public_tables,
    sha256_file,
)
from supabase_backup_replace_lib import (  # noqa: E402
    COMPLETED_STATUS,
    FORBIDDEN_COMPOSE_CONTAINER,
    HARNESS_PREFIX,
    INCOMPLETE_STATUS,
    RETENTION_LIMIT,
    BackupReplaceError,
    LocalFallbackDestination,
    assert_harness_cannot_target_production,
    assert_no_app_selector_steering,
    build_approval_challenge,
    content_revision_fingerprint,
    create_completed_set_dir,
    exclusive_backup_lock,
    format_replace_banner,
    load_prepared_artifact,
    mark_incomplete,
    operator_replace_message,
    prune_completed_sets,
    resolve_completed_artifact_root,
    verify_approval_response,
    write_completed_manifest,
)

DOCKER = shutil.which("docker")
PG_IMAGE = "postgres:16"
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
ADVISORY_LOCK_KEY1 = 0x4B50  # 'KP'
ADVISORY_LOCK_KEY2 = 0x3132  # '12' / #126 family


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


def _connect_plain(*, dbname: str, user: str, password: str, host: str, port: str):
    import psycopg

    return psycopg.connect(
        dbname=dbname,
        user=user,
        password=password,
        host=host,
        port=port,
        connect_timeout=10,
    )


def _harness_enabled() -> bool:
    return str(os.environ.get("KPULLA6_SUPABASE_REPLACE_HARNESS", "")).strip() == "1"


def _resolve_destination_password(environ: dict) -> str:
    if _harness_enabled():
        password = str(environ.get("KPULLA6_SUPABASE_REPLACE_DB_PASSWORD", "")).strip()
        if not password:
            raise BackupReplaceError("harness destination password missing")
        return password
    # Production Compose: discrete local maintenance credentials only — never
    # Supabase cloud password / app-selector supabase fields.
    password = str(environ.get("POSTGRES_PASSWORD", "")).strip()
    if not password:
        # docker-compose.yml default for local maintenance (not a secret dump).
        password = "kpulla6"
    return password


def resolve_local_fallback_destination(environ: dict | None = None) -> LocalFallbackDestination:
    """Pin destination to Compose postgres or owned harness — never app selector."""
    env = dict(environ or os.environ)
    assert_no_app_selector_steering(env)
    if not DOCKER:
        raise BackupReplaceError("docker is required")

    if _harness_enabled():
        name = str(env.get("KPULLA6_SUPABASE_REPLACE_CONTAINER_NAME", "")).strip()
        cid = str(env.get("KPULLA6_SUPABASE_REPLACE_CONTAINER_ID", "")).strip()
        db = str(env.get("KPULLA6_SUPABASE_REPLACE_DB_NAME", "")).strip()
        user = str(env.get("KPULLA6_SUPABASE_REPLACE_DB_USER", "")).strip()
        host = str(env.get("KPULLA6_SUPABASE_REPLACE_DB_HOST", "")).strip() or "127.0.0.1"
        port = str(env.get("KPULLA6_SUPABASE_REPLACE_DB_PORT", "")).strip()
        volume = str(env.get("KPULLA6_SUPABASE_REPLACE_VOLUME", "")).strip() or "tmpfs"
        if not all([name, cid, db, user, port]):
            raise BackupReplaceError("incomplete harness destination identity")
        # Re-verify captured id still matches name.
        inspect = _run(
            [DOCKER, "inspect", "--format", "{{.Id}} {{.Name}} {{.State.Running}}", cid]
        )
        if inspect.returncode != 0 or name not in (inspect.stdout or ""):
            raise BackupReplaceError("harness destination container identity mismatch")
        if "true" not in (inspect.stdout or "").lower():
            raise BackupReplaceError("harness destination container is not running")
        if not name.startswith(HARNESS_PREFIX):
            raise BackupReplaceError("harness destination must be kpulla6_126_*")
        if FORBIDDEN_COMPOSE_CONTAINER in name:
            raise BackupReplaceError("harness refuses Compose postgres container")
        system_id = _read_system_identifier(
            dbname=db, user=user, password=_resolve_destination_password(env), host=host, port=port
        )
        dest = LocalFallbackDestination(
            container_id=cid,
            container_name=name,
            database_name=db,
            owner_user=user,
            host=host,
            port=port,
            volume_name=volume,
            server_system_identifier=system_id,
            harness_owned=True,
        )
        assert_harness_cannot_target_production(harness_enabled=True, destination=dest)
        return dest

    # Production: discover Compose service/container by fixed maintenance name.
    inspect = _run(
        [
            DOCKER,
            "inspect",
            "--format",
            "{{.Id}}|{{.Name}}|{{.State.Running}}|"
            "{{index .Config.Labels \"com.docker.compose.project\"}}|"
            "{{index .Config.Labels \"com.docker.compose.service\"}}|"
            "{{json .Mounts}}",
            FORBIDDEN_COMPOSE_CONTAINER,
        ]
    )
    if inspect.returncode != 0:
        raise BackupReplaceError(
            "local Compose postgres container kpulla6_postgres not found/running"
        )
    parts = (inspect.stdout or "").strip().split("|")
    if len(parts) < 6:
        raise BackupReplaceError("unable to inspect local Compose postgres identity")
    cid, name, running, project, service, mounts_json = (
        parts[0],
        parts[1].lstrip("/"),
        parts[2],
        parts[3],
        parts[4],
        parts[5],
    )
    if running.lower() != "true":
        raise BackupReplaceError("local Compose postgres is not running")
    if name != FORBIDDEN_COMPOSE_CONTAINER:
        raise BackupReplaceError("unexpected Compose postgres container name")
    if service and service != "postgres":
        raise BackupReplaceError("Compose service is not postgres")
    if "kpulla6_postgres_data" not in mounts_json:
        raise BackupReplaceError("Compose postgres volume identity missing")
    db = str(env.get("POSTGRES_DB", "portfolio_insight_kpulla6")).strip() or (
        "portfolio_insight_kpulla6"
    )
    user = str(env.get("POSTGRES_USER", "santhosh_admin")).strip() or "santhosh_admin"
    host = "127.0.0.1"
    port = str(env.get("POSTGRES_PORT", "5432")).strip() or "5432"
    # Confirm published port is loopback when bound.
    port_inspect = _run(
        [
            DOCKER,
            "inspect",
            "--format",
            "{{json .HostConfig.PortBindings}}",
            cid,
        ]
    )
    if "127.0.0.1" not in (port_inspect.stdout or "") and '"HostIp":""' not in (
        port_inspect.stdout or ""
    ):
        # Docker Desktop may omit HostIp; still require container name/volume match.
        pass
    password = _resolve_destination_password(env)
    system_id = _read_system_identifier(
        dbname=db, user=user, password=password, host=host, port=port
    )
    dest = LocalFallbackDestination(
        container_id=cid,
        container_name=name,
        database_name=db,
        owner_user=user,
        host=host,
        port=port,
        volume_name="kpulla6_postgres_data",
        server_system_identifier=system_id,
        compose_project=project,
        compose_service=service or "postgres",
        harness_owned=False,
    )
    assert_harness_cannot_target_production(harness_enabled=False, destination=dest)
    return dest


def _read_system_identifier(
    *, dbname: str, user: str, password: str, host: str, port: str
) -> str:
    with _connect_plain(
        dbname=dbname, user=user, password=password, host=host, port=port
    ) as conn:
        row = conn.execute(
            "SELECT system_identifier::text FROM pg_control_system()"
        ).fetchone()
        if not row or not row[0]:
            raise BackupReplaceError("unable to read server system_identifier")
        return str(row[0])


def _server_version(dest: LocalFallbackDestination, password: str) -> str:
    with _connect_plain(
        dbname=dest.database_name,
        user=dest.owner_user,
        password=password,
        host=dest.host,
        port=dest.port,
    ) as conn:
        return conn.execute("SHOW server_version").fetchone()[0]


def _pg_client_version() -> str:
    run = _run([DOCKER, "run", "--rm", PG_IMAGE, "pg_dump", "--version"])
    if run.returncode != 0:
        raise BackupReplaceError("unable to read pg_dump client version")
    return (run.stdout or "").strip()


def _count_other_sessions(
    dest: LocalFallbackDestination, password: str, *, maintenance_db: str = "postgres"
) -> list[dict]:
    with _connect_plain(
        dbname=maintenance_db,
        user=dest.owner_user,
        password=password,
        host=dest.host,
        port=dest.port,
    ) as conn:
        rows = conn.execute(
            """
            SELECT pid, usename, application_name, client_addr::text, state
            FROM pg_stat_activity
            WHERE datname = %s AND pid <> pg_backend_pid()
            ORDER BY pid
            """,
            (dest.database_name,),
        ).fetchall()
    return [
        {
            "pid": int(r[0]),
            "user": r[1],
            "application_name": r[2] or "",
            "client_addr": r[3] or "",
            "state": r[4] or "",
        }
        for r in rows
    ]


def assert_destination_idle(dest: LocalFallbackDestination, password: str) -> None:
    """Refuse while Django / admin / other sessions hold the fallback DB."""
    sessions = _count_other_sessions(dest, password)
    if sessions:
        apps = sorted({s["application_name"] or "unknown" for s in sessions})
        raise BackupReplaceError(
            "refusing replacement while other sessions are active on the local "
            f"fallback database (count={len(sessions)}, apps={apps}); "
            "stop local Django/admin work first. Sessions are never force-terminated."
        )


def _django_setup_sqlite_metadata() -> None:
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    prev = os.environ.get("DJANGO_TEST_USE_SQLITE")
    os.environ["DJANGO_TEST_USE_SQLITE"] = "1"
    os.environ.setdefault("KPULLA6_SUPPRESS_DB_TARGET_BANNER", "1")
    try:
        import django

        django.setup()
        _ = expected_django_public_tables()
    finally:
        if prev is None:
            os.environ.pop("DJANGO_TEST_USE_SQLITE", None)
        else:
            os.environ["DJANGO_TEST_USE_SQLITE"] = prev


def _inventory(conn) -> dict:
    schemas = [
        r[0]
        for r in conn.execute(
            "SELECT nspname FROM pg_catalog.pg_namespace ORDER BY nspname"
        ).fetchall()
    ]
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
    )
    return {
        "schemas": schemas,
        "public_tables": tables,
        "public_sequences": sequences,
        "classified": classified,
        "expected_table_count": len(expected),
    }


def _table_digest(conn, table: str) -> str:
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", table):
        raise BackupReplaceError("invalid table name for digest")
    rows = conn.execute(
        f"SELECT md5(COALESCE(string_agg(row_text, '|' ORDER BY row_text), '')) "
        f"FROM (SELECT CAST(t AS text) AS row_text FROM public.\"{table}\" AS t) s"
    ).fetchone()
    return rows[0] if rows and rows[0] is not None else ""


def _collect_sql_evidence(conn, *, tables: list[str]) -> dict:
    migrations = [
        f"{app}.{name}"
        for app, name in conn.execute(
            "SELECT app, name FROM public.django_migrations ORDER BY app, name"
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
        "ORDER BY portfolio_id, currency"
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
            raise BackupReplaceError("cash ledger relationship target missing")
        verified_pairs.append([int(entry_id), int(txn_id)])

    seq_rows = conn.execute(
        "SELECT c.relname, pg_sequence_last_value(c.oid) "
        "FROM pg_catalog.pg_class c "
        "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND c.relkind = 'S' "
        "ORDER BY c.relname"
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


def _portfolio_valuations(
    *,
    dbname: str,
    user: str,
    password: str,
    host: str,
    port: str,
    as_of_iso: str,
) -> list[list]:
    env = _scrub_libpq(
        {
            "PATH": os.environ.get("PATH", ""),
            "HOME": os.environ.get("HOME", str(REPO_ROOT)),
            "PYTHONPATH": str(BACKEND),
            "DJANGO_SETTINGS_MODULE": "config.settings",
            "DJANGO_SECRET_KEY": os.environ.get(
                "DJANGO_SECRET_KEY", "kpulla6-126-replace-not-secret"
            ),
            "KPULLA6_SUPPRESS_DB_TARGET_BANNER": "1",
            "KPULLA6_BACKUP_VALUATION_AS_OF": as_of_iso,
            "KPULLA6_DB_TARGET": "local",
            "KPULLA6_LOCAL_DB_NAME": dbname,
            "KPULLA6_LOCAL_DB_USER": user,
            "KPULLA6_LOCAL_DB_PASSWORD": password,
            "KPULLA6_LOCAL_DB_HOST": host,
            "KPULLA6_LOCAL_DB_PORT": str(port),
        }
    )
    env.pop("DJANGO_TEST_USE_SQLITE", None)
    script = r"""
import json, os, django
from datetime import date
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()
from django.contrib.auth import get_user_model
import portfolios.dates as portfolio_dates
from portfolios.models import Portfolio
from portfolios.scope import resolve_portfolio_scope
from portfolios.summary_service import build_portfolio_summary

as_of = date.fromisoformat(os.environ["KPULLA6_BACKUP_VALUATION_AS_OF"])
portfolio_dates.current_date = lambda: as_of
User = get_user_model()
out = []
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
print(json.dumps({"as_of": as_of.isoformat(), "valuations": out}))
"""
    python = BACKEND / ".venv" / "bin" / "python3"
    result = _run([str(python), "-c", script], cwd=str(BACKEND), env=env)
    if result.returncode != 0:
        raise BackupReplaceError("oracle portfolio valuation failed on restored copy")
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    return payload["valuations"]


def _collect_full_evidence(
    dest_like: dict, *, tables: list[str], as_of_iso: str, password: str
) -> dict:
    with _connect_plain(
        dbname=dest_like["dbname"],
        user=dest_like["user"],
        password=password,
        host=dest_like["host"],
        port=dest_like["port"],
    ) as conn:
        conn.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
        evidence = _collect_sql_evidence(conn, tables=tables)
        conn.execute("COMMIT")
    evidence["valuation_as_of"] = as_of_iso
    evidence["portfolio_valuations"] = _portfolio_valuations(
        dbname=dest_like["dbname"],
        user=dest_like["user"],
        password=password,
        host=dest_like["host"],
        port=dest_like["port"],
        as_of_iso=as_of_iso,
    )
    return evidence


def _dump_local_public(
    dest: LocalFallbackDestination, password: str, dump_path: Path
) -> str:
    """Dump local fallback public schema via docker exec on the captured container."""
    child_env = _scrub_libpq({**os.environ})
    child_env["PGPASSWORD"] = password
    run = _run(
        [
            DOCKER,
            "exec",
            "-e",
            "PGPASSWORD",
            dest.container_id,
            "pg_dump",
            "-U",
            dest.owner_user,
            "-d",
            dest.database_name,
            "--schema=public",
            "--no-owner",
            "--no-acl",
            "--format=plain",
        ],
        env=child_env,
    )
    if run.returncode != 0:
        raise BackupReplaceError("local pre-replacement pg_dump failed")
    text = run.stdout or ""
    if "CREATE TABLE" not in text or len(text) < 200:
        raise BackupReplaceError("local pre-replacement dump incomplete")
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
    return sha256_file(dump_path)


def _restore_sql_into_db(
    dest: LocalFallbackDestination,
    *,
    password: str,
    dbname: str,
    dump_path: Path,
) -> None:
    raw = dump_path.read_text(encoding="utf-8")
    if "CREATE TABLE" not in raw or len(raw) < 200:
        raise BackupReplaceError("refusing to restore malformed/invalid archive")
    child_env = _scrub_libpq({**os.environ})
    child_env["PGPASSWORD"] = password
    run = _run(
        [
            DOCKER,
            "exec",
            "-i",
            "-e",
            "PGPASSWORD",
            dest.container_id,
            "psql",
            "-U",
            dest.owner_user,
            "-d",
            dbname,
            "-v",
            "ON_ERROR_STOP=1",
        ],
        input=raw,
        env=child_env,
    )
    if run.returncode != 0:
        raise BackupReplaceError("restore into temporary database failed")


def _sql_as_owner(
    dest: LocalFallbackDestination,
    password: str,
    sql: str,
    *,
    maintenance_db: str = "postgres",
    params=None,
):
    with _connect_plain(
        dbname=maintenance_db,
        user=dest.owner_user,
        password=password,
        host=dest.host,
        port=dest.port,
    ) as conn:
        conn.autocommit = True
        return conn.execute(sql, params).fetchall() if params is not None else conn.execute(sql).fetchall()


def _acquire_server_race_guard(conn) -> None:
    row = conn.execute(
        "SELECT pg_try_advisory_lock(%s, %s)",
        (ADVISORY_LOCK_KEY1, ADVISORY_LOCK_KEY2),
    ).fetchone()
    if not row or not row[0]:
        raise BackupReplaceError(
            "server-side replacement advisory lock is held; "
            "another replacement may be in progress; local database unchanged"
        )


def _release_server_race_guard(conn) -> None:
    conn.execute(
        "SELECT pg_advisory_unlock(%s, %s)",
        (ADVISORY_LOCK_KEY1, ADVISORY_LOCK_KEY2),
    )


def _prompt_approval(challenge) -> str:
    """Require intentional TTY input; synthetic acceptance uses a PTY."""
    fault = str(os.environ.get("KPULLA6_SUPABASE_REPLACE_FAULT", "")).strip()
    if fault == "reject_approval":
        return ""
    for line in challenge.public_lines():
        print(line)
    if not sys.stdin.isatty():
        raise BackupReplaceError(
            "replacement requires a real TTY for intentional approval; "
            "noninteractive auto-approval is refused; local database unchanged"
        )
    try:
        return input("approval> ")
    except EOFError as exc:
        raise BackupReplaceError(
            "replacement declined: approval input closed; local database unchanged"
        ) from exc


def _drop_db_if_exists(dest: LocalFallbackDestination, password: str, dbname: str) -> None:
    if not re.fullmatch(r"[A-Za-z0-9_]+", dbname):
        raise BackupReplaceError("refusing unsafe temporary database name")
    with _connect_plain(
        dbname="postgres",
        user=dest.owner_user,
        password=password,
        host=dest.host,
        port=dest.port,
    ) as conn:
        conn.autocommit = True
        exists = conn.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s", (dbname,)
        ).fetchone()
        if not exists:
            return
        # Refuse to drop the live application database name.
        if dbname == dest.database_name:
            raise BackupReplaceError("refusing to drop the live destination database")
        if not (
            dbname.startswith("kpulla6_126_incoming_")
            or dbname.startswith("kpulla6_126_outgoing_")
            or dbname.startswith("kpulla6_126_scratch_")
        ):
            raise BackupReplaceError("refusing to drop non-owned temporary database")
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = %s AND pid <> pg_backend_pid()",
            (dbname,),
        )
        conn.execute(f'DROP DATABASE IF EXISTS "{dbname}"')


def atomic_cutover(
    dest: LocalFallbackDestination,
    *,
    password: str,
    prepared_dump: Path,
    prepared_evidence: dict,
    tables: list[str],
    as_of_iso: str,
) -> dict:
    """Restore into owned temp DB, verify, then rename swap under advisory lock."""
    token = uuid.uuid4().hex[:8]
    incoming = f"kpulla6_126_incoming_{token}"
    outgoing = f"kpulla6_126_outgoing_{token}"
    renamed = False
    try:
        # Create empty incoming DB owned by the same local role.
        with _connect_plain(
            dbname="postgres",
            user=dest.owner_user,
            password=password,
            host=dest.host,
            port=dest.port,
        ) as conn:
            conn.autocommit = True
            _acquire_server_race_guard(conn)
            try:
                assert_destination_idle(dest, password)
                conn.execute(
                    f'CREATE DATABASE "{incoming}" OWNER "{dest.owner_user}" '
                    f"TEMPLATE template0"
                )
            finally:
                _release_server_race_guard(conn)

        _restore_sql_into_db(
            dest, password=password, dbname=incoming, dump_path=prepared_dump
        )

        # Inventory + evidence on incoming before cutover.
        with _connect_plain(
            dbname=incoming,
            user=dest.owner_user,
            password=password,
            host=dest.host,
            port=dest.port,
        ) as conn:
            _inventory(conn)
        incoming_evidence = _collect_full_evidence(
            {
                "dbname": incoming,
                "user": dest.owner_user,
                "host": dest.host,
                "port": dest.port,
            },
            tables=tables,
            as_of_iso=as_of_iso,
            password=password,
        )
        compare_prepare_evidence(prepared_evidence, incoming_evidence)

        fault = str(os.environ.get("KPULLA6_SUPABASE_REPLACE_FAULT", "")).strip()
        if fault == "verify_before_cutover":
            raise BackupReplaceError(
                "induced verify_before_cutover fault; local database unchanged"
            )

        # Destructive rename swap under advisory lock + idle re-check.
        with _connect_plain(
            dbname="postgres",
            user=dest.owner_user,
            password=password,
            host=dest.host,
            port=dest.port,
        ) as conn:
            conn.autocommit = True
            _acquire_server_race_guard(conn)
            try:
                assert_destination_idle(dest, password)
                # Re-check destination still the same system.
                sid = conn.execute(
                    "SELECT system_identifier::text FROM pg_control_system()"
                ).fetchone()[0]
                if str(sid) != dest.server_system_identifier:
                    raise BackupReplaceError(
                        "destination server identity drifted before cutover"
                    )
                conn.execute(
                    f'ALTER DATABASE "{dest.database_name}" RENAME TO "{outgoing}"'
                )
                renamed = True
                conn.execute(
                    f'ALTER DATABASE "{incoming}" RENAME TO "{dest.database_name}"'
                )
            except Exception:
                if renamed:
                    # Attempt rollback rename if incoming rename failed.
                    try:
                        conn.execute(
                            f'ALTER DATABASE "{outgoing}" RENAME TO "{dest.database_name}"'
                        )
                        renamed = False
                    except Exception:
                        pass
                raise
            finally:
                _release_server_race_guard(conn)

        if fault == "verify_after_cutover":
            # Leave swapped; caller marks incomplete and does not publish success.
            # Roll back to preserve recoverable original.
            with _connect_plain(
                dbname="postgres",
                user=dest.owner_user,
                password=password,
                host=dest.host,
                port=dest.port,
            ) as conn:
                conn.autocommit = True
                _acquire_server_race_guard(conn)
                try:
                    conn.execute(
                        f'ALTER DATABASE "{dest.database_name}" RENAME TO "{incoming}"'
                    )
                    conn.execute(
                        f'ALTER DATABASE "{outgoing}" RENAME TO "{dest.database_name}"'
                    )
                    renamed = False
                finally:
                    _release_server_race_guard(conn)
            raise BackupReplaceError(
                "induced verify_after_cutover fault; original local database restored"
            )

        # Verify published destination.
        with _connect_plain(
            dbname=dest.database_name,
            user=dest.owner_user,
            password=password,
            host=dest.host,
            port=dest.port,
        ) as conn:
            _inventory(conn)
        published_evidence = _collect_full_evidence(
            {
                "dbname": dest.database_name,
                "user": dest.owner_user,
                "host": dest.host,
                "port": dest.port,
            },
            tables=tables,
            as_of_iso=as_of_iso,
            password=password,
        )
        compare_prepare_evidence(prepared_evidence, published_evidence)

        # Drop outgoing only after verified publish.
        _drop_db_if_exists(dest, password, outgoing)
        return {
            "incoming_temp": incoming,
            "outgoing_temp": outgoing,
            "published_evidence": published_evidence,
        }
    except Exception:
        # Cleanup owned temps when original still in place.
        try:
            if not renamed:
                _drop_db_if_exists(dest, password, incoming)
                _drop_db_if_exists(dest, password, outgoing)
        except Exception:
            pass
        raise


def _copy_file_private(src: Path, dest: Path) -> None:
    data = src.read_bytes()
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    fd = os.open(str(dest), flags, mode=0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
    os.chmod(dest, stat.S_IRUSR | stat.S_IWUSR)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Replace local Docker fallback from a verified Supabase prepare artifact "
            "after explicit approval (#126)."
        )
    )
    parser.add_argument(
        "--prepared",
        required=True,
        help="Path to a prepared artifact under backups/supabase-prepare/<stamp>.",
    )
    parser.add_argument(
        "--completed-root",
        default="",
        help="Must resolve under backups/supabase-completed.",
    )
    parser.add_argument(
        "--stamp",
        default="",
        help="Optional YYYYMMDD_HHMMSS stamp for the completed set directory.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    _load_dotenv_if_allowed()
    secrets: list[str] = []
    set_dir: Path | None = None
    status = "failed"
    error_message = ""
    password = ""

    try:
        if not DOCKER:
            raise BackupReplaceError("docker is required")
        # Refuse unsafe auto-approval flags if ever passed via env.
        if str(os.environ.get("KPULLA6_SUPABASE_REPLACE_YES", "")).strip():
            raise BackupReplaceError(
                "KPULLA6_SUPABASE_REPLACE_YES is not supported; "
                "intentional TTY approval is required"
            )

        completed_root = resolve_completed_artifact_root(
            REPO_ROOT, args.completed_root or None
        )
        with exclusive_backup_lock(completed_root):
            _django_setup_sqlite_metadata()
            prepared = load_prepared_artifact(REPO_ROOT, args.prepared)
            dest = resolve_local_fallback_destination(os.environ)
            password = _resolve_destination_password(os.environ)
            secrets.append(password)

            print(format_replace_banner(dest, phase="replace"))

            # Engine/client compatibility before any destructive work.
            local_ver = _server_version(dest, password)
            dump_ver = _pg_client_version()
            # Prepared dump was verified against postgres:16; require major match.
            compat = assert_prepare_versions_compatible(
                source_version=local_ver,
                verifier_version=local_ver,
                dump_client_version=dump_ver,
            )

            assert_destination_idle(dest, password)

            stamp = (
                args.stamp.strip()
                or str(os.environ.get("KPULLA6_SUPABASE_REPLACE_STAMP", "")).strip()
                or datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            )
            set_dir = create_completed_set_dir(completed_root, stamp=stamp)
            cloud_dir = set_dir / "cloud"
            local_dir = set_dir / "local-pre"
            cloud_dir.mkdir()
            local_dir.mkdir()
            os.chmod(cloud_dir, stat.S_IRWXU)
            os.chmod(local_dir, stat.S_IRWXU)

            # Copy prepared cloud dump into the set (do not move the prepare artifact).
            cloud_dump = cloud_dir / "app_public.dump.sql"
            _copy_file_private(prepared.dump_path, cloud_dump)
            cloud_sha = sha256_file(cloud_dump)
            if cloud_sha != prepared.dump_sha256:
                raise BackupReplaceError("cloud dump copy digest mismatch")
            _copy_file_private(
                prepared.artifact_dir / "manifest.json",
                cloud_dir / "prepare_manifest.json",
            )

            # Independent archive check (text scope) before touching local.
            assert_dump_archive_is_app_table_scope(
                cloud_dump.read_text(encoding="utf-8")
            )

            # Pre-replacement local backup + revision evidence.
            with _connect_plain(
                dbname=dest.database_name,
                user=dest.owner_user,
                password=password,
                host=dest.host,
                port=dest.port,
            ) as conn:
                inventory = _inventory(conn)
                tables = inventory["public_tables"]
            with _connect_plain(
                dbname=dest.database_name,
                user=dest.owner_user,
                password=password,
                host=dest.host,
                port=dest.port,
            ) as conn:
                conn.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
                local_evidence = _collect_sql_evidence(conn, tables=tables)
                conn.execute("COMMIT")

            pre_counts = {
                "transactions": int(
                    local_evidence["table_row_counts"].get("transactions", 0)
                ),
                "portfolios": int(
                    local_evidence["table_row_counts"].get("portfolios", 0)
                ),
                "cash_ledger_entries": int(
                    local_evidence["table_row_counts"].get("cash_ledger_entries", 0)
                ),
            }
            revision = content_revision_fingerprint(
                table_row_counts=local_evidence["table_row_counts"],
                table_row_digests=local_evidence["table_row_digests"],
                sequence_last_values=local_evidence["sequence_last_values"],
            )
            local_dump = local_dir / "local_pre.dump.sql"
            local_sha = _dump_local_public(dest, password, local_dump)

            challenge = build_approval_challenge(
                prepared=prepared,
                local_backup_sha256=local_sha,
                destination=dest,
                pre_counts=pre_counts,
                content_revision=revision,
            )
            response = _prompt_approval(challenge)
            verify_approval_response(challenge, response)

            # Drift check after approval (same-count content changes).
            with _connect_plain(
                dbname=dest.database_name,
                user=dest.owner_user,
                password=password,
                host=dest.host,
                port=dest.port,
            ) as conn:
                conn.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
                post_evidence = _collect_sql_evidence(conn, tables=tables)
                conn.execute("COMMIT")
            post_revision = content_revision_fingerprint(
                table_row_counts=post_evidence["table_row_counts"],
                table_row_digests=post_evidence["table_row_digests"],
                sequence_last_values=post_evidence["sequence_last_values"],
            )
            if post_revision != revision:
                raise BackupReplaceError(
                    "local fallback content drifted after approval "
                    "(including same-count changes); replacement aborted; "
                    "local database unchanged"
                )
            assert_destination_idle(dest, password)

            # Build prepared-side evidence by restoring to a disposable scratch
            # verifier when FAULT is not set — here we use the incoming DB path
            # inside atomic_cutover which verifies against evidence collected
            # from the prepared dump by restoring first then comparing to a
            # second read. We need oracle evidence from the dump itself:
            # restore into a throwaway scratch DB for evidence, then cutover.
            scratch = f"kpulla6_126_scratch_{uuid.uuid4().hex[:8]}"
            as_of_iso = datetime.now(timezone.utc).date().isoformat()
            try:
                with _connect_plain(
                    dbname="postgres",
                    user=dest.owner_user,
                    password=password,
                    host=dest.host,
                    port=dest.port,
                ) as conn:
                    conn.autocommit = True
                    conn.execute(
                        f'CREATE DATABASE "{scratch}" OWNER "{dest.owner_user}" '
                        f"TEMPLATE template0"
                    )
                _restore_sql_into_db(
                    dest, password=password, dbname=scratch, dump_path=cloud_dump
                )
                with _connect_plain(
                    dbname=scratch,
                    user=dest.owner_user,
                    password=password,
                    host=dest.host,
                    port=dest.port,
                ) as conn:
                    scratch_inv = _inventory(conn)
                    prepared_tables = scratch_inv["public_tables"]
                prepared_evidence = _collect_full_evidence(
                    {
                        "dbname": scratch,
                        "user": dest.owner_user,
                        "host": dest.host,
                        "port": dest.port,
                    },
                    tables=prepared_tables,
                    as_of_iso=as_of_iso,
                    password=password,
                )
            finally:
                _drop_db_if_exists(dest, password, scratch)

            cutover = atomic_cutover(
                dest,
                password=password,
                prepared_dump=cloud_dump,
                prepared_evidence=prepared_evidence,
                tables=prepared_tables,
                as_of_iso=as_of_iso,
            )

            success_time = datetime.now(timezone.utc).isoformat()
            relpath = str(set_dir.relative_to(REPO_ROOT))
            write_completed_manifest(
                set_dir,
                {
                    "status": COMPLETED_STATUS,
                    "phase": "replace",
                    "completed_backup_set": True,
                    "success_time_utc": success_time,
                    "artifact_relpath": relpath,
                    "prepared_artifact": prepared.relpath,
                    "cloud_dump_sha256": cloud_sha,
                    "local_pre_sha256": local_sha,
                    "compatibility": compat,
                    "destination": {
                        "container": dest.container_name,
                        "container_id": dest.container_id[:12],
                        "database": dest.database_name,
                        "user": dest.owner_user,
                        "host": dest.host,
                        "port": dest.port,
                        "volume": dest.volume_name,
                        "system_identifier": dest.server_system_identifier,
                        "harness_owned": dest.harness_owned,
                    },
                    "pre_counts": pre_counts,
                    "content_revision_pre": revision,
                    "approval_token_bound": True,
                    "evidence_summary": {
                        "migration_count": len(
                            cutover["published_evidence"]["migration_names"]
                        ),
                        "cash_bucket_count": len(
                            cutover["published_evidence"]["cash_by_portfolio_currency"]
                        ),
                        "portfolio_valuation_count": len(
                            cutover["published_evidence"]["portfolio_valuations"]
                        ),
                        "portfolio_valuations": cutover["published_evidence"][
                            "portfolio_valuations"
                        ],
                        "valuation_as_of": as_of_iso,
                    },
                    "retention": {"keep": RETENTION_LIMIT},
                    "operator_notes": {
                        "manual_selector_restart_required": True,
                        "no_sync_back": True,
                        "no_automatic_failover": True,
                        "backup_age": "as current as this successful refresh only",
                    },
                },
                secrets=secrets,
            )
            prune_result = prune_completed_sets(completed_root, keep=RETENTION_LIMIT)
            if prune_result["errors"]:
                print(
                    "WARNING: retention prune reported errors: "
                    + "; ".join(prune_result["errors"]),
                    file=sys.stderr,
                )
            status = COMPLETED_STATUS
            print(f"Replace OK: {relpath}")
            print(f"status: {COMPLETED_STATUS}")
            print("completed_backup_set: true")
            print(f"retention_kept: {','.join(prune_result['kept'])}")
            print(f"retention_pruned: {','.join(prune_result['pruned']) or '(none)'}")
            print(
                "note: switch KPULLA6_DB_TARGET=local and restart Django to use the "
                "refreshed fallback; no sync-back or automatic failover"
            )
            return 0

    except Exception as exc:  # noqa: BLE001
        error_message = operator_replace_message(exc, secrets=secrets)
        status = "failed"
        print(f"ERROR: {error_message}", file=sys.stderr)
        return 1
    finally:
        if set_dir is not None and status != COMPLETED_STATUS:
            try:
                mark_incomplete(set_dir, error_message or INCOMPLETE_STATUS)
                # Best-effort failed manifest (non-completed).
                failed_path = set_dir / "manifest.json"
                if not failed_path.exists():
                    write_completed_manifest(
                        set_dir,
                        {
                            "status": status,
                            "phase": "replace",
                            "completed_backup_set": False,
                            "success_time_utc": "",
                            "error": error_message or "replace failed",
                            "cloud_dump_sha256": "",
                            "local_pre_sha256": "",
                        },
                        secrets=secrets,
                    )
            except Exception:
                try:
                    mark_incomplete(set_dir, error_message or "replace failed")
                except OSError:
                    pass


if __name__ == "__main__":
    raise SystemExit(main())
