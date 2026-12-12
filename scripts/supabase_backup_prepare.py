#!/usr/bin/env python3
"""Prepare-only Supabase recovery backup with disposable verifier (#125).

Reads an explicit Supabase source (independent of KPULLA6_DB_TARGET / SQLite),
creates a private prepare artifact, restores into an owned temporary PostgreSQL
verifier, compares evidence, and exits. Does **not** replace the local fallback,
prune retention sets, or publish a completed backup set (#126).

Never prints passwords or connection URLs. Does not start or mutate Compose
``kpulla6_postgres``.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import time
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
    assert_prepare_versions_compatible,
    assert_public_schema_is_app_only,
    create_prepare_artifact_dir,
    format_backup_source_banner,
    redact_secrets,
    resolve_supabase_backup_source,
    write_prepare_manifest,
)

DOCKER = shutil.which("docker")
FORBIDDEN_COMPOSE = "kpulla6_postgres"
DEFAULT_ARTIFACT_ROOT = REPO_ROOT / "backups" / "supabase-prepare"


def _die(message: str, *, code: int = 2) -> None:
    print(f"ERROR: {message}", file=sys.stderr)
    raise SystemExit(code)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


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
    # Process environment wins over .env (same rule as Django / with_db_target).
    load_dotenv(env_path, override=False)


def _scrub_libpq_env(env: dict) -> dict:
    cleaned = dict(env)
    for key in list(cleaned):
        if key.startswith("PG") or key in {
            "DATABASE_URL",
            "POSTGRES_DB",
            "POSTGRES_USER",
            "POSTGRES_PASSWORD",
            "POSTGRES_HOST",
            "POSTGRES_PORT",
        }:
            cleaned.pop(key, None)
    return cleaned


def _connect_source(source, *, read_only: bool = True):
    import psycopg

    conninfo = (
        f"dbname={source.name} user={source.user} password={source.password} "
        f"host={source.host} port={source.port} "
        f"sslmode={source.options['sslmode']} "
        f"sslrootcert={source.options['sslrootcert']} "
        f"gssencmode={source.options['gssencmode']} "
        f"connect_timeout=10"
    )
    conn = psycopg.connect(conninfo)
    if read_only:
        conn.execute("SET default_transaction_read_only = on")
        conn.execute("SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY")
    return conn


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


def _run(cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, check=False, **kwargs)


def _start_verifier(*, name: str, user: str, password: str, db: str, port: int) -> None:
    if not DOCKER:
        raise BackupPrepareError("docker is required to start the disposable verifier")
    if FORBIDDEN_COMPOSE in name:
        raise BackupPrepareError("refuses Compose maintenance container name")
    # Ensure we never attach to existing app volumes.
    probe = _run([DOCKER, "inspect", "-f", "{{.Name}}", FORBIDDEN_COMPOSE])
    # Existence of compose postgres is fine; we just must not use it.
    _ = probe.returncode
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
            "postgres:16",
        ]
    )
    if run.returncode != 0:
        raise BackupPrepareError(
            redact_secrets(
                f"failed to start verifier container: {run.stderr or run.stdout}",
                [password],
            )
        )


def _wait_ready(name: str, user: str, db: str, timeout: float = 60.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        probe = _run([DOCKER, "exec", name, "pg_isready", "-U", user, "-d", db])
        if probe.returncode == 0:
            return
        time.sleep(0.4)
    raise BackupPrepareError(f"verifier database {name} not ready")


def _rm_container(name: str) -> None:
    if not name or not DOCKER:
        return
    if not name.startswith("kpulla6_125_"):
        return
    _run([DOCKER, "rm", "-f", name])


def _server_version_plain(cfg: dict) -> str:
    with _connect_plain(
        dbname=cfg["dbname"],
        user=cfg["owner"],
        password=cfg["owner_password"],
        host=cfg["host"],
        port=cfg["port"],
    ) as conn:
        row = conn.execute("SHOW server_version").fetchone()
        return row[0]


def _server_version_source(source) -> str:
    with _connect_source(source, read_only=True) as conn:
        row = conn.execute("SHOW server_version").fetchone()
        return row[0]


def _pg_dump_client_version() -> str:
    if not DOCKER:
        raise BackupPrepareError("docker is required for pg_dump client")
    run = _run([DOCKER, "run", "--rm", "postgres:16", "pg_dump", "--version"])
    if run.returncode != 0:
        raise BackupPrepareError("unable to read pg_dump client version")
    return run.stdout.strip()


def _inventory_source(source) -> dict:
    with _connect_source(source, read_only=True) as conn:
        # Snapshot-consistent inventory under a single REPEATABLE READ transaction.
        conn.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
        schemas = [
            r[0]
            for r in conn.execute(
                "SELECT nspname FROM pg_namespace ORDER BY nspname"
            ).fetchall()
        ]
        tables = [
            r[0]
            for r in conn.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public' "
                "ORDER BY tablename"
            ).fetchall()
        ]
        conn.execute("COMMIT")
    classified = assert_public_schema_is_app_only(public_tables=tables, schemas=schemas)
    return {"schemas": schemas, "public_tables": tables, "classified": classified}


def _collect_sql_evidence(conn) -> dict:
    txn = conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
    cash = conn.execute("SELECT COUNT(*) FROM cash_ledger_entries").fetchone()[0]
    migrations = [
        f"{app}.{name}"
        for app, name in conn.execute(
            "SELECT app, name FROM django_migrations ORDER BY app, name"
        ).fetchall()
    ]
    cash_eur = conn.execute(
        "SELECT COALESCE(SUM(amount), 0) FROM cash_ledger_entries WHERE currency = 'EUR'"
    ).fetchone()[0]
    fk = conn.execute(
        "SELECT linked_transaction_id FROM cash_ledger_entries "
        "WHERE entry_type = 'BUY_SETTLEMENT' ORDER BY id LIMIT 1"
    ).fetchone()
    seq = conn.execute(
        "SELECT COALESCE(last_value, 0) FROM transactions_id_seq"
    ).fetchone()[0]
    price = conn.execute(
        "SELECT close_price FROM historical_prices "
        "WHERE asset_symbol = 'AAPL' ORDER BY date DESC LIMIT 1"
    ).fetchone()
    return {
        "transaction_count": int(txn),
        "cash_ledger_count": int(cash),
        "migration_names": migrations,
        "cash_eur": str(Decimal(cash_eur).quantize(Decimal("0.01"))),
        "fk_buy_settlement_txn_id": int(fk[0]) if fk and fk[0] is not None else None,
        "transactions_seq_last": int(seq),
        "aapl_price": str(Decimal(price[0]).quantize(Decimal("0.01"))) if price else None,
    }


def _django_current_value(
    *,
    dbname: str,
    user: str,
    password: str,
    host: str,
    port: str,
    portfolio_id: int,
    user_id: int,
    ssl_options: dict | None = None,
) -> str | None:
    env = _scrub_libpq_env(
        {
            "PATH": os.environ.get("PATH", ""),
            "HOME": os.environ.get("HOME", str(REPO_ROOT)),
            "PYTHONPATH": str(BACKEND),
            "DJANGO_SETTINGS_MODULE": "config.settings",
            "DJANGO_SECRET_KEY": os.environ.get(
                "DJANGO_SECRET_KEY", "kpulla6-125-prepare-not-secret"
            ),
            "KPULLA6_SUPPRESS_DB_TARGET_BANNER": "1",
            "KPULLA6_DB_TARGET": "local",
            "KPULLA6_LOCAL_DB_NAME": dbname,
            "KPULLA6_LOCAL_DB_USER": user,
            "KPULLA6_LOCAL_DB_PASSWORD": password,
            "KPULLA6_LOCAL_DB_HOST": host,
            "KPULLA6_LOCAL_DB_PORT": str(port),
        }
    )
    # For Supabase TLS source oracle, use supabase target instead of local.
    if ssl_options:
        env.pop("KPULLA6_DB_TARGET", None)
        env["KPULLA6_DB_TARGET"] = "supabase"
        for key in list(env):
            if key.startswith("KPULLA6_LOCAL_DB_"):
                env.pop(key, None)
        env.update(
            {
                "KPULLA6_SUPABASE_DB_NAME": dbname,
                "KPULLA6_SUPABASE_DB_USER": user,
                "KPULLA6_SUPABASE_DB_PASSWORD": password,
                "KPULLA6_SUPABASE_DB_HOST": host,
                "KPULLA6_SUPABASE_DB_PORT": str(port),
                "KPULLA6_SUPABASE_SSL_ROOT_CERT": ssl_options["sslrootcert"],
            }
        )
    script = f"""\
import json, os, django
from decimal import Decimal
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()
from django.contrib.auth import get_user_model
from portfolios.scope import resolve_portfolio_scope
from portfolios.summary_service import build_portfolio_summary
User = get_user_model()
user = User.objects.get(pk={int(user_id)})
scope = resolve_portfolio_scope(user=user, portfolio_id={int(portfolio_id)})
summary = build_portfolio_summary(
    scope=scope, include_timeseries=False, display_currency="EUR", user=user
)
print(json.dumps({{
    "current_value": str(summary.current_value) if summary.current_value is not None else None
}}))
"""
    python = BACKEND / ".venv" / "bin" / "python3"
    result = _run([str(python), "-c", script], cwd=str(BACKEND), env=env)
    if result.returncode != 0:
        raise BackupPrepareError(
            redact_secrets(
                f"oracle summary failed: {result.stderr or result.stdout}",
                [password],
            )
        )
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    return payload.get("current_value")


def _resolve_seed_ids(conn) -> tuple[int, int]:
    row = conn.execute("SELECT id, user_id FROM portfolios ORDER BY id LIMIT 1").fetchone()
    if not row:
        raise BackupPrepareError("source has no portfolio rows for oracle evidence")
    return int(row[0]), int(row[1])


def _collect_full_evidence(source_or_cfg, *, kind: str, ssl_options: dict | None = None) -> dict:
    if kind == "source":
        with _connect_source(source_or_cfg, read_only=True) as conn:
            conn.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
            evidence = _collect_sql_evidence(conn)
            portfolio_id, user_id = _resolve_seed_ids(conn)
            conn.execute("COMMIT")
        evidence["current_value"] = _django_current_value(
            dbname=source_or_cfg.name,
            user=source_or_cfg.user,
            password=source_or_cfg.password,
            host=source_or_cfg.host,
            port=source_or_cfg.port,
            portfolio_id=portfolio_id,
            user_id=user_id,
            ssl_options=source_or_cfg.options,
        )
        evidence["portfolio_id"] = portfolio_id
        evidence["user_id"] = user_id
        return evidence

    cfg = source_or_cfg
    with _connect_plain(
        dbname=cfg["dbname"],
        user=cfg["owner"],
        password=cfg["owner_password"],
        host=cfg["host"],
        port=cfg["port"],
    ) as conn:
        conn.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
        evidence = _collect_sql_evidence(conn)
        portfolio_id, user_id = _resolve_seed_ids(conn)
        conn.execute("COMMIT")
    evidence["current_value"] = _django_current_value(
        dbname=cfg["dbname"],
        user=cfg["owner"],
        password=cfg["owner_password"],
        host=cfg["host"],
        port=cfg["port"],
        portfolio_id=portfolio_id,
        user_id=user_id,
        ssl_options=None,
    )
    evidence["portfolio_id"] = portfolio_id
    evidence["user_id"] = user_id
    return evidence


def _dump_public_schema(source, dump_path: Path, *, secrets: list[str]) -> None:
    if not DOCKER:
        raise BackupPrepareError("docker is required for pg_dump")
    # Never put password on argv — only in child env.
    source_container = str(
        os.environ.get("KPULLA6_SUPABASE_BACKUP_SOURCE_CONTAINER", "")
    ).strip()
    if source_container:
        # Synthetic owned container: dump via docker exec on loopback TLS/plain.
        if FORBIDDEN_COMPOSE in source_container or source_container == FORBIDDEN_COMPOSE:
            raise BackupPrepareError("refuses dump via Compose maintenance container")
        if not (
            source_container.startswith("kpulla6_125_")
            or source_container.startswith("kpulla6_tls_")
        ):
            raise BackupPrepareError(
                "source container seam only allows owned kpulla6_125_* / kpulla6_tls_* names"
            )
        # Local dump inside the owned source container (loopback). Host-side
        # inventory/evidence still use driver verify-full against the published port.
        run = _run(
            [
                DOCKER,
                "exec",
                "-e",
                "PGPASSWORD",
                source_container,
                "pg_dump",
                "-U",
                source.user,
                "-d",
                source.name,
                "--schema=public",
                "--no-owner",
                "--no-acl",
                "--format=plain",
            ],
            env={**os.environ, "PGPASSWORD": source.password},
        )
    else:
        # Remote Supabase (or resolvable hostname): disposable pg_dump client.
        cert_dir = Path(source.options["sslrootcert"]).resolve().parent
        cert_name = Path(source.options["sslrootcert"]).name
        run = _run(
            [
                DOCKER,
                "run",
                "--rm",
                "--add-host",
                f"{source.host}:host-gateway",
                "-e",
                "PGPASSWORD",
                "-e",
                "PGSSLMODE=verify-full",
                "-e",
                f"PGSSLROOTCERT=/certs/{cert_name}",
                "-e",
                "PGGSSENCMODE=disable",
                "-v",
                f"{cert_dir}:/certs:ro",
                "postgres:16",
                "pg_dump",
                "-h",
                source.host,
                "-p",
                str(source.port),
                "-U",
                source.user,
                "-d",
                source.name,
                "--schema=public",
                "--no-owner",
                "--no-acl",
                "--format=plain",
            ],
            env={**os.environ, "PGPASSWORD": source.password},
        )
    if run.returncode != 0:
        raise BackupPrepareError(
            redact_secrets(
                f"pg_dump failed (exit {run.returncode})",
                secrets,
            )
        )
    text = run.stdout or ""
    if "CREATE TABLE" not in text or len(text) < 500:
        raise BackupPrepareError("pg_dump produced an incomplete or empty archive")
    if "supabase_managed_sentinel" in text:
        raise BackupPrepareError("dump unexpectedly includes managed sentinel schema")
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


def _restore_public_schema(cfg: dict, dump_path: Path, *, secrets: list[str]) -> None:
    raw = dump_path.read_text(encoding="utf-8")
    if "CREATE TABLE" not in raw:
        raise BackupPrepareError("refusing to restore malformed/invalid archive")
    run = _run(
        [
            DOCKER,
            "exec",
            "-i",
            "-e",
            "PGPASSWORD",
            cfg["container"],
            "psql",
            "-U",
            cfg["owner"],
            "-d",
            cfg["dbname"],
            "-v",
            "ON_ERROR_STOP=1",
        ],
        input=raw,
        env={**os.environ, "PGPASSWORD": cfg["owner_password"]},
    )
    if run.returncode != 0:
        raise BackupPrepareError(
            redact_secrets(
                f"verifier restore failed (exit {run.returncode})",
                secrets + [cfg["owner_password"]],
            )
        )


def _fallback_fingerprint() -> dict | None:
    """Optional independent local-fallback watch (read-only; never mutates)."""
    if not DOCKER:
        return None
    # Only observe when explicitly requested via env (acceptance sets this).
    watch_name = str(os.environ.get("KPULLA6_BACKUP_FALLBACK_WATCH_CONTAINER", "")).strip()
    if not watch_name:
        # Soft observation: if compose postgres exists, record identity only.
        inspect = _run(
            [
                DOCKER,
                "inspect",
                "-f",
                "{{.Id}} {{.Name}} {{.State.Running}}",
                FORBIDDEN_COMPOSE,
            ]
        )
        if inspect.returncode != 0:
            return {"compose_present": False, "mutated": False}
        return {
            "compose_present": True,
            "compose_identity": inspect.stdout.strip().split()[0][:12],
            "mutated": False,
            "note": "observed only; prepare never targets compose postgres",
        }

    user = str(os.environ.get("KPULLA6_BACKUP_FALLBACK_WATCH_USER", "")).strip()
    db = str(os.environ.get("KPULLA6_BACKUP_FALLBACK_WATCH_DB", "")).strip()
    password = str(os.environ.get("KPULLA6_BACKUP_FALLBACK_WATCH_PASSWORD", "")).strip()
    host = str(os.environ.get("KPULLA6_BACKUP_FALLBACK_WATCH_HOST", "127.0.0.1")).strip()
    port = str(os.environ.get("KPULLA6_BACKUP_FALLBACK_WATCH_PORT", "")).strip()
    if not all([user, db, password, port]):
        raise BackupPrepareError("incomplete fallback watch configuration")
    with _connect_plain(
        dbname=db, user=user, password=password, host=host, port=port
    ) as conn:
        marker = conn.execute(
            "SELECT COUNT(*) FROM information_schema.tables "
            "WHERE table_schema='public'"
        ).fetchone()[0]
        txn = 0
        try:
            txn = conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
        except Exception:
            txn = -1
    return {
        "container": watch_name,
        "public_table_count": int(marker),
        "transaction_count": int(txn),
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Prepare and verify a private Supabase recovery backup (no local replace)."
    )
    parser.add_argument(
        "--artifact-root",
        default=str(DEFAULT_ARTIFACT_ROOT),
        help="Private directory for prepare artifacts (gitignored).",
    )
    parser.add_argument(
        "--stamp",
        default="",
        help="Optional YYYYMMDD_HHMMSS stamp (tests).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    _load_dotenv_if_allowed()
    secrets: list[str] = []
    verifier_cfg: dict | None = None
    artifact_dir: Path | None = None
    status = "failed"
    error_message = ""
    source_before = None
    source_after = None
    fallback_before = None
    fallback_after = None

    try:
        source = resolve_supabase_backup_source(os.environ)
        secrets.extend(
            [
                source.password,
                str(os.environ.get("KPULLA6_SUPABASE_DB_PASSWORD", "")),
                str(os.environ.get("KPULLA6_SUPABASE_BACKUP_DB_PASSWORD", "")),
            ]
        )
        print(format_backup_source_banner(source))

        stamp = args.stamp.strip() or datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        root = Path(args.artifact_root)
        root.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(root, stat.S_IRWXU)
        except OSError:
            pass
        artifact_dir = create_prepare_artifact_dir(root, stamp=stamp)
        relpath = str(artifact_dir.relative_to(REPO_ROOT)) if artifact_dir.is_relative_to(REPO_ROOT) else str(artifact_dir)

        fallback_before = _fallback_fingerprint()

        token = uuid.uuid4().hex[:8]
        verifier_cfg = {
            "container": f"kpulla6_125_verify_{token}",
            "dbname": f"kpulla6_125_verify_{token}",
            "owner": f"kpulla6_125_own_{token}",
            "owner_password": f"own_{uuid.uuid4().hex}",
            "host": "127.0.0.1",
            "port": str(_free_port()),
        }
        secrets.append(verifier_cfg["owner_password"])
        DisposableVerifierIdentity(
            container_name=verifier_cfg["container"],
            database_name=verifier_cfg["dbname"],
            owner_user=verifier_cfg["owner"],
            host=verifier_cfg["host"],
            port=verifier_cfg["port"],
            label="verifier",
        ).assert_owned()

        _start_verifier(
            name=verifier_cfg["container"],
            user=verifier_cfg["owner"],
            password=verifier_cfg["owner_password"],
            db=verifier_cfg["dbname"],
            port=int(verifier_cfg["port"]),
        )
        _wait_ready(
            verifier_cfg["container"], verifier_cfg["owner"], verifier_cfg["dbname"]
        )
        inspect = _run(
            [
                DOCKER,
                "inspect",
                "--format",
                "{{.Id}} {{.Name}} {{.State.Running}}",
                verifier_cfg["container"],
            ]
        )
        if inspect.returncode != 0 or verifier_cfg["container"] not in (inspect.stdout or ""):
            raise BackupPrepareError(
                redact_secrets(
                    f"verifier identity inspect failed: {inspect.stderr or inspect.stdout}",
                    secrets,
                )
            )
        if "true" not in (inspect.stdout or ""):
            raise BackupPrepareError("verifier container is not running")
        mounts = _run(
            [DOCKER, "inspect", "--format", "{{range .Mounts}}{{.Name}} {{.Source}} {{end}}", verifier_cfg["container"]]
        )
        mounts_out = mounts.stdout or ""
        if "postgres_data" in mounts_out or "kpulla6_pgdata" in mounts_out:
            raise BackupPrepareError("verifier unexpectedly attached to app volume")

        src_ver = _server_version_source(source)
        ver_ver = _server_version_plain(verifier_cfg)
        dump_ver = _pg_dump_client_version()
        compat = assert_prepare_versions_compatible(
            source_version=src_ver,
            verifier_version=ver_ver,
            dump_client_version=dump_ver,
        )

        inventory = _inventory_source(source)
        source_before = _collect_full_evidence(source, kind="source")

        dump_path = artifact_dir / "app_public.dump.sql"
        _dump_public_schema(source, dump_path, secrets=secrets)

        source_after = _collect_full_evidence(source, kind="source")
        if source_after != source_before:
            raise BackupPrepareError(
                "source mutated during prepare dump; refusing prepared status"
            )

        _restore_public_schema(verifier_cfg, dump_path, secrets=secrets)
        verifier_evidence = _collect_full_evidence(verifier_cfg, kind="verifier")

        from supabase_backup_prepare_lib import compare_prepare_evidence

        compare_prepare_evidence(
            {
                k: source_before[k]
                for k in (
                    "transaction_count",
                    "cash_ledger_count",
                    "migration_names",
                    "cash_eur",
                    "current_value",
                    "fk_buy_settlement_txn_id",
                    "transactions_seq_last",
                    "aapl_price",
                )
            },
            {
                k: verifier_evidence[k]
                for k in (
                    "transaction_count",
                    "cash_ledger_count",
                    "migration_names",
                    "cash_eur",
                    "current_value",
                    "fk_buy_settlement_txn_id",
                    "transactions_seq_last",
                    "aapl_price",
                )
            },
        )

        fallback_after = _fallback_fingerprint()
        if fallback_before is not None and fallback_after != fallback_before:
            raise BackupPrepareError(
                "watched local fallback fingerprint changed during prepare"
            )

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
                "dump_relpath": str(Path(relpath) / "app_public.dump.sql"),
                "dump_bytes": dump_path.stat().st_size,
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
                    "container": verifier_cfg["container"],
                    "database": verifier_cfg["dbname"],
                    "user": verifier_cfg["owner"],
                    "host": verifier_cfg["host"],
                    "port": verifier_cfg["port"],
                },
                "compatibility": compat,
                "inventory": inventory["classified"],
                "evidence_source": {
                    k: source_before[k]
                    for k in source_before
                    if k not in {"user_id"}  # ids ok; no secrets
                },
                "evidence_verifier": verifier_evidence,
                "source_unchanged": True,
                "fallback_watch": fallback_after,
                "handoff_for_126": {
                    "prepared_artifact": relpath,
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

    except BackupPrepareError as exc:
        error_message = redact_secrets(str(exc), secrets)
        status = "failed"
        print(f"ERROR: {error_message}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 — operator boundary
        error_message = redact_secrets(f"prepare aborted: {exc}", secrets)
        status = "failed"
        print(f"ERROR: {error_message}", file=sys.stderr)
        return 1
    finally:
        if verifier_cfg:
            _rm_container(verifier_cfg["container"])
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
                        "source_before": source_before,
                        "source_after": source_after,
                        "fallback_before": fallback_before,
                        "fallback_after": fallback_after,
                    },
                    secrets=secrets,
                )
            except Exception:
                # Last resort: mark incomplete without leaking secrets.
                marker = artifact_dir / "INCOMPLETE"
                try:
                    marker.write_text("prepare failed\n", encoding="utf-8")
                    os.chmod(marker, stat.S_IRUSR | stat.S_IWUSR)
                except OSError:
                    pass


if __name__ == "__main__":
    raise SystemExit(main())
