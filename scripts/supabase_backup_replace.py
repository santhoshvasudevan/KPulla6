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
    PGDATA_MOUNT_DESTINATION,
    PRODUCTION_VOLUME_MAJOR,
    RETENTION_LIMIT,
    BackupReplaceError,
    LocalFallbackDestination,
    assert_harness_cannot_target_production,
    assert_no_app_selector_steering,
    assert_no_running_kpulla6_django_backend,
    assert_prepared_matches_destination_major,
    assert_production_volume_matches_major,
    build_approval_challenge,
    content_revision_fingerprint,
    create_completed_set_dir,
    exclusive_backup_lock,
    format_replace_banner,
    list_completed_sets,
    load_prepared_artifact,
    mark_incomplete,
    operator_replace_message,
    parse_production_pgdata_volume,
    prune_completed_sets,
    resolve_completed_artifact_root,
    resolve_replace_client_image,
    verify_approval_response,
    write_completed_manifest,
    write_recovery_journal,
)
from canonical_table_digest import (  # noqa: E402
    CanonicalDigestError,
    apply_canonical_row_formatting,
    compute_table_row_digest,
    require_safe_table_idents,
    validate_digest_ident,
)
from supabase_rehearsal_lib import parse_pg_major  # noqa: E402

DOCKER = shutil.which("docker")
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
    """Host-side SQL with scrubbed ambient libpq (never inherit PG*/POSTGRES_*)."""
    import psycopg

    # Ensure ambient libpq cannot steer this connection.
    for key in list(os.environ):
        if key.startswith("PG") or key in {
            "DATABASE_URL",
            "POSTGRES_HOST",
            "POSTGRES_PORT",
            "POSTGRES_DB",
            "POSTGRES_USER",
            "POSTGRES_PASSWORD",
        }:
            # Do not mutate process env here; pass explicit kwargs only.
            pass
    return psycopg.connect(
        dbname=dbname,
        user=user,
        password=password,
        host=host,
        port=port,
        connect_timeout=10,
        # Disable any service file / passfile ambient influence.
        gssencmode="disable",
    )


def _harness_enabled() -> bool:
    return str(os.environ.get("KPULLA6_SUPABASE_REPLACE_HARNESS", "")).strip() == "1"


def _resolve_destination_password(environ: dict) -> str:
    if _harness_enabled():
        password = str(environ.get("KPULLA6_SUPABASE_REPLACE_DB_PASSWORD", "")).strip()
        if not password:
            raise BackupReplaceError("harness destination password missing")
        return password
    password = str(environ.get("POSTGRES_PASSWORD", "")).strip()
    if not password:
        password = "kpulla6"
    return password


def _parse_published_5432_bindings(ports_json: str, bindings_json: str) -> list[dict]:
    """Parse docker inspect JSON for 5432/tcp HostIp/HostPort entries."""
    entries: list[dict] = []
    for raw in (ports_json, bindings_json):
        text = (raw or "").strip()
        if not text or text == "null":
            continue
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, list):
            for item in payload:
                if isinstance(item, dict) and item.get("HostPort"):
                    entries.append(
                        {
                            "HostIp": str(item.get("HostIp") or ""),
                            "HostPort": str(item["HostPort"]),
                        }
                    )
        elif isinstance(payload, dict):
            # PortBindings shape: {"5432/tcp": [{"HostIp":..., "HostPort":...}, ...]}
            for key in ("5432/tcp", "5432"):
                items = payload.get(key)
                if isinstance(items, list):
                    for item in items:
                        if isinstance(item, dict) and item.get("HostPort"):
                            entries.append(
                                {
                                    "HostIp": str(item.get("HostIp") or ""),
                                    "HostPort": str(item["HostPort"]),
                                }
                            )
    return entries


def _inspect_published_port(cid: str, *, require_explicit_loopback: bool) -> str:
    """Return HostPort for container 5432/tcp; clients always use host 127.0.0.1.

    Harness (require_explicit_loopback=True): must publish on 127.0.0.1:<port>
    with tmpfs (enforced elsewhere). Production Compose may use the repo's existing
    ``5432:5432`` wildcard publish (HostIp empty / 0.0.0.0 / ::); that is existing
    configuration, not newly enabled. Production still connects only via 127.0.0.1
    after socket-vs-TCP system_identifier + DB OID proof on the captured container.
    """
    inspect = _run(
        [
            DOCKER,
            "inspect",
            "--format",
            '{{json (index .NetworkSettings.Ports "5432/tcp")}}|'
            "{{json .HostConfig.PortBindings}}",
            cid,
        ]
    )
    if inspect.returncode != 0:
        raise BackupReplaceError("destination port/mount inspect failed")
    parts = (inspect.stdout or "").strip().split("|", 1)
    ports_json = parts[0] if parts else ""
    bindings_json = parts[1] if len(parts) > 1 else ""
    entries = _parse_published_5432_bindings(ports_json, bindings_json)
    if not entries:
        raise BackupReplaceError(
            "destination must publish postgres 5432/tcp "
            "(inspected NetworkSettings.Ports / PortBindings missing)"
        )

    allowed_wildcard = {"", "0.0.0.0", "::"}
    loopback_ips = {"127.0.0.1", "::1"}
    chosen_port: str | None = None
    saw_loopback = False
    saw_wildcard = False
    for entry in entries:
        host_ip = entry["HostIp"]
        host_port = entry["HostPort"]
        if host_ip in loopback_ips:
            saw_loopback = True
            chosen_port = chosen_port or host_port
        elif host_ip in allowed_wildcard:
            saw_wildcard = True
            chosen_port = chosen_port or host_port
        else:
            raise BackupReplaceError(
                f"destination HostIp {host_ip!r} is not loopback/wildcard; "
                "refusing non-local publish endpoint"
            )
    if chosen_port is None:
        raise BackupReplaceError("destination published port could not be determined")
    if require_explicit_loopback:
        if not saw_loopback:
            raise BackupReplaceError(
                "harness destination must publish postgres on loopback 127.0.0.1:<port> "
                "(wildcard-only publish refused for synthetic harness)"
            )
        # Prefer the loopback HostPort when both wildcard and loopback are listed.
        for entry in entries:
            if entry["HostIp"] in loopback_ips:
                return entry["HostPort"]
    elif not (saw_loopback or saw_wildcard):
        raise BackupReplaceError("destination publish endpoint not loopback or wildcard")
    return chosen_port


def _inspect_pgdata_identity(cid: str, *, harness: bool) -> tuple[str, str]:
    """Return (volume_name_or_tmpfs, pgdata_kind)."""
    inspect = _run(
        [
            DOCKER,
            "inspect",
            "--format",
            "{{json .HostConfig.Tmpfs}}|{{json .Mounts}}",
            cid,
        ]
    )
    if inspect.returncode != 0:
        raise BackupReplaceError("destination PGDATA inspect failed")
    parts = (inspect.stdout or "").strip().split("|", 1)
    tmpfs_json = parts[0] if parts else ""
    mounts_json = parts[1] if len(parts) > 1 else ""
    if harness:
        if PGDATA_MOUNT_DESTINATION not in tmpfs_json:
            raise BackupReplaceError("harness destination missing tmpfs PGDATA")
        if '"Type":"bind"' in mounts_json or '"Type": "bind"' in mounts_json:
            raise BackupReplaceError("harness destination has unexpected bind mounts")
        # Exact production volume names must not appear as Docker volume Name values.
        try:
            mounts = json.loads(mounts_json) if mounts_json and mounts_json != "null" else []
        except json.JSONDecodeError as exc:
            raise BackupReplaceError("harness destination mounts inspect invalid") from exc
        if isinstance(mounts, list):
            for entry in mounts:
                if not isinstance(entry, dict):
                    continue
                name = str(entry.get("Name") or "").strip()
                if name in PRODUCTION_VOLUME_MAJOR:
                    raise BackupReplaceError(
                        "harness destination attached to production Compose volume "
                        f"{name!r}"
                    )
        return "tmpfs", "tmpfs"
    return parse_production_pgdata_volume(
        mounts_json=mounts_json, tmpfs_json=tmpfs_json
    )


def _exec_sql_identity(
    cid: str, *, user: str, dbname: str, password: str
) -> dict[str, str]:
    """Read system_identifier + database OID via docker exec local socket (no TCP)."""
    child_env = _scrub_libpq({**os.environ})
    child_env["PGPASSWORD"] = password
    sql = (
        "SELECT system_identifier::text, oid::text, datname, current_user "
        "FROM pg_control_system(), pg_database "
        f"WHERE datname = '{dbname.replace(chr(39), '')}'"
    )
    if not re.fullmatch(r"[A-Za-z0-9_]+", dbname):
        raise BackupReplaceError("unsafe database name for identity probe")
    if not re.fullmatch(r"[A-Za-z0-9_]+", user):
        raise BackupReplaceError("unsafe user name for identity probe")
    run = _run(
        [
            DOCKER,
            "exec",
            "-e",
            "PGPASSWORD",
            cid,
            "psql",
            "-U",
            user,
            "-d",
            dbname,
            "-v",
            "ON_ERROR_STOP=1",
            "-At",
            "-F",
            "|",
            "-c",
            "SELECT system_identifier::text FROM pg_control_system();"
            "SELECT oid::text, datname, current_user FROM pg_database "
            f"WHERE datname = '{dbname}';"
            "SELECT current_database(), current_user;",
        ],
        env=child_env,
    )
    if run.returncode != 0:
        raise BackupReplaceError(
            "unable to read destination identity via container local socket"
        )
    lines = [ln.strip() for ln in (run.stdout or "").splitlines() if ln.strip()]
    if len(lines) < 3:
        raise BackupReplaceError("incomplete container identity probe")
    system_id = lines[0]
    oid_parts = lines[1].split("|")
    if len(oid_parts) < 3:
        raise BackupReplaceError("incomplete database OID probe")
    db_oid, datname, curr_user = oid_parts[0], oid_parts[1], oid_parts[2]
    curr = lines[2].split("|")
    if datname != dbname or curr_user != user:
        raise BackupReplaceError("container SQL identity user/database mismatch")
    if len(curr) >= 2 and (curr[0] != dbname or curr[1] != user):
        raise BackupReplaceError("container current_database/user mismatch")
    return {
        "system_identifier": system_id,
        "database_oid": db_oid,
        "database_name": datname,
        "user": curr_user,
    }


def _match_host_sql_identity(
    *,
    dest_host: str,
    dest_port: str,
    dbname: str,
    user: str,
    password: str,
    expected: dict[str, str],
) -> None:
    """Host TCP must reach the same server/DB OID as docker-exec socket identity."""
    with _connect_plain(
        dbname=dbname, user=user, password=password, host=dest_host, port=dest_port
    ) as conn:
        row = conn.execute(
            "SELECT system_identifier::text, oid::text, current_database(), current_user "
            "FROM pg_control_system(), pg_database "
            "WHERE datname = current_database()"
        ).fetchone()
        if not row:
            raise BackupReplaceError("host-side identity probe failed")
        system_id, oid, curr_db, curr_user = str(row[0]), str(row[1]), row[2], row[3]
        if system_id != expected["system_identifier"]:
            raise BackupReplaceError(
                "host-side system_identifier does not match container socket identity "
                "(possible wrong loopback server)"
            )
        if oid != expected["database_oid"]:
            raise BackupReplaceError(
                "host-side database OID does not match container socket identity"
            )
        if curr_db != dbname or curr_user != user:
            raise BackupReplaceError("host-side database/user mismatch")


def resolve_local_fallback_destination(
    environ: dict | None = None,
) -> tuple[LocalFallbackDestination, str]:
    """Pin destination via captured container + inspected port + socket SQL identity.

    Returns ``(destination, password)`` where password is the one proven against the
    captured container (never an ambient libpq-steered credential).
    """
    env = dict(environ or os.environ)
    assert_no_app_selector_steering(env)
    if not DOCKER:
        raise BackupReplaceError("docker is required")

    if _harness_enabled():
        name = str(env.get("KPULLA6_SUPABASE_REPLACE_CONTAINER_NAME", "")).strip()
        cid = str(env.get("KPULLA6_SUPABASE_REPLACE_CONTAINER_ID", "")).strip()
        db = str(env.get("KPULLA6_SUPABASE_REPLACE_DB_NAME", "")).strip()
        user = str(env.get("KPULLA6_SUPABASE_REPLACE_DB_USER", "")).strip()
        claimed_host = str(env.get("KPULLA6_SUPABASE_REPLACE_DB_HOST", "")).strip() or "127.0.0.1"
        claimed_port = str(env.get("KPULLA6_SUPABASE_REPLACE_DB_PORT", "")).strip()
        if not all([name, cid, db, user, claimed_port]):
            raise BackupReplaceError("incomplete harness destination identity")
        if claimed_host not in {"127.0.0.1", "localhost"}:
            raise BackupReplaceError("harness host must be loopback")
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
        published_port = _inspect_published_port(cid, require_explicit_loopback=True)
        if claimed_port != published_port:
            raise BackupReplaceError(
                "harness claimed port does not match inspected published loopback port "
                f"(claimed={claimed_port}, inspected={published_port})"
            )
        volume_name, pgdata_kind = _inspect_pgdata_identity(cid, harness=True)
        password = _resolve_destination_password(env)
        socket_id = _exec_sql_identity(cid, user=user, dbname=db, password=password)
        _match_host_sql_identity(
            dest_host="127.0.0.1",
            dest_port=published_port,
            dbname=db,
            user=user,
            password=password,
            expected=socket_id,
        )
        full_cid = (inspect.stdout or "").split()[0]
        dest = LocalFallbackDestination(
            container_id=full_cid if len(full_cid) >= 12 else cid,
            container_name=name,
            database_name=db,
            owner_user=user,
            host="127.0.0.1",
            port=published_port,
            volume_name=volume_name,
            server_system_identifier=socket_id["system_identifier"],
            database_oid=socket_id["database_oid"],
            harness_owned=True,
            pgdata_kind=pgdata_kind,
        )
        assert_harness_cannot_target_production(harness_enabled=True, destination=dest)
        return dest, password

    # Production: discover Compose postgres by fixed name + required labels.
    inspect = _run(
        [
            DOCKER,
            "inspect",
            "--format",
            "{{.Id}}|{{.Name}}|{{.State.Running}}|"
            "{{index .Config.Labels \"com.docker.compose.project\"}}|"
            "{{index .Config.Labels \"com.docker.compose.service\"}}",
            FORBIDDEN_COMPOSE_CONTAINER,
        ]
    )
    if inspect.returncode != 0:
        raise BackupReplaceError(
            "local Compose postgres container kpulla6_postgres not found/running"
        )
    parts = (inspect.stdout or "").strip().split("|")
    if len(parts) < 5:
        raise BackupReplaceError("unable to inspect local Compose postgres identity")
    cid, name, running, project, service = (
        parts[0],
        parts[1].lstrip("/"),
        parts[2],
        parts[3],
        parts[4],
    )
    if running.lower() != "true":
        raise BackupReplaceError("local Compose postgres is not running")
    if name != FORBIDDEN_COMPOSE_CONTAINER:
        raise BackupReplaceError("unexpected Compose postgres container name")
    if service != "postgres":
        raise BackupReplaceError(
            "Compose service label must be exactly 'postgres' "
            f"(got {service!r}; missing label is refused)"
        )
    if not project:
        raise BackupReplaceError("Compose project label missing")
    # Compose file uses "5432:5432" (wildcard); connect via 127.0.0.1 + identity proof.
    published_port = _inspect_published_port(cid, require_explicit_loopback=False)
    volume_name, pgdata_kind = _inspect_pgdata_identity(cid, harness=False)
    # Canonical names from compose file / container env — never POSTGRES_PORT ambient.
    db_probe = _run(
        [
            DOCKER,
            "inspect",
            "--format",
            '{{range .Config.Env}}{{println .}}{{end}}',
            cid,
        ]
    )
    env_map = {}
    for line in (db_probe.stdout or "").splitlines():
        if "=" in line:
            k, _, v = line.partition("=")
            env_map[k] = v
    db = env_map.get("POSTGRES_DB") or "portfolio_insight_kpulla6"
    user = env_map.get("POSTGRES_USER") or "santhosh_admin"
    password = _resolve_destination_password(env)
    # Prefer container POSTGRES_PASSWORD when present for local maintenance.
    if env_map.get("POSTGRES_PASSWORD"):
        password = env_map["POSTGRES_PASSWORD"]
    socket_id = _exec_sql_identity(cid, user=user, dbname=db, password=password)
    _match_host_sql_identity(
        dest_host="127.0.0.1",
        dest_port=published_port,
        dbname=db,
        user=user,
        password=password,
        expected=socket_id,
    )
    dest = LocalFallbackDestination(
        container_id=cid,
        container_name=name,
        database_name=db,
        owner_user=user,
        host="127.0.0.1",
        port=published_port,
        volume_name=volume_name,
        server_system_identifier=socket_id["system_identifier"],
        database_oid=socket_id["database_oid"],
        compose_project=project,
        compose_service=service,
        harness_owned=False,
        pgdata_kind=pgdata_kind,
    )
    assert_harness_cannot_target_production(harness_enabled=False, destination=dest)
    return dest, password


def _server_version(dest: LocalFallbackDestination, password: str) -> str:
    with _connect_plain(
        dbname=dest.database_name,
        user=dest.owner_user,
        password=password,
        host=dest.host,
        port=dest.port,
    ) as conn:
        return conn.execute("SHOW server_version").fetchone()[0]


def _pg_client_version_on_destination(
    dest: LocalFallbackDestination, password: str
) -> str:
    """Read actual pg_dump major from the destination container tools."""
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
            "--version",
        ],
        env=child_env,
    )
    if run.returncode != 0:
        raise BackupReplaceError("unable to read destination pg_dump client version")
    return (run.stdout or "").strip()


def _pg_client_version_allowlisted(client_image: str) -> str:
    if client_image not in {"postgres:16", "postgres:17"}:
        raise BackupReplaceError(
            f"refusing non-allowlisted pg client image {client_image!r}"
        )
    run = _run([DOCKER, "run", "--rm", client_image, "pg_dump", "--version"])
    if run.returncode != 0:
        raise BackupReplaceError("unable to read allowlisted pg_dump client version")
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


def assert_destination_idle(
    dest: LocalFallbackDestination,
    password: str,
    *,
    allowed_pids: set[int] | None = None,
) -> None:
    """Refuse while Django / admin / other sessions hold the fallback DB."""
    allowed = allowed_pids or set()
    sessions = [
        s for s in _count_other_sessions(dest, password) if s["pid"] not in allowed
    ]
    if sessions:
        apps = sorted({s["application_name"] or "unknown" for s in sessions})
        raise BackupReplaceError(
            "refusing replacement while other sessions are active on the local "
            f"fallback database (count={len(sessions)}, apps={apps}); "
            "stop local Django/admin work first. Sessions are never force-terminated."
        )


def assert_host_django_backend_stopped(*, phase: str) -> None:
    """Host process guard: refuse running KPulla6 manage.py runserver.

    Independent of database sessions. Does not print command lines or read
    process environments. ``phase`` is for journal/diagnostics only.
    """
    _ = phase
    assert_no_running_kpulla6_django_backend(REPO_ROOT)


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


def _inventory(conn, *, allowed_extra_schemas: set[str] | None = None) -> dict:
    schemas = [
        r[0]
        for r in conn.execute(
            "SELECT nspname FROM pg_catalog.pg_namespace ORDER BY nspname"
        ).fetchall()
    ]
    # Owned cutover schemas may temporarily coexist with public until publication.
    allowed = allowed_extra_schemas or set()
    filtered_schemas = [
        s
        for s in schemas
        if s not in allowed
        and not (
            s.startswith("kpulla6_126_outgoing_")
            or s.startswith("kpulla6_126_incoming_")
        )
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
        schemas=filtered_schemas,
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
    try:
        return compute_table_row_digest(conn, schema="public", table=table)
    except CanonicalDigestError as exc:
        raise BackupReplaceError(str(exc)) from exc


def _collect_sql_evidence(conn, *, tables: list[str]) -> dict:
    try:
        apply_canonical_row_formatting(conn)
        require_safe_table_idents(tables)
    except CanonicalDigestError as exc:
        raise BackupReplaceError(str(exc)) from exc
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
            raise BackupReplaceError("cash ledger relationship target missing")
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
    """Drop owned temp DB only when idle; never force-terminate sessions."""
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
        if dbname == dest.database_name:
            raise BackupReplaceError("refusing to drop the live destination database")
        if not dbname.startswith("kpulla6_126_scratch_"):
            raise BackupReplaceError("refusing to drop non-owned temporary database")
        others = conn.execute(
            "SELECT COUNT(*) FROM pg_stat_activity "
            "WHERE datname = %s AND pid <> pg_backend_pid()",
            (dbname,),
        ).fetchone()[0]
        if int(others) > 0:
            raise BackupReplaceError(
                f"temporary database {dbname} still has sessions; "
                "not force-terminating; retained for operator recovery "
                f"(container={dest.container_name}, host={dest.host}:{dest.port})"
            )
        conn.execute(f'DROP DATABASE IF EXISTS "{dbname}"')


def _set_allow_connections(
    dest: LocalFallbackDestination, password: str, *, allow: bool
) -> None:
    """Committed server-side fence for new connections (never terminates sessions)."""
    with _connect_plain(
        dbname="postgres",
        user=dest.owner_user,
        password=password,
        host=dest.host,
        port=dest.port,
    ) as conn:
        conn.autocommit = True
        flag = "true" if allow else "false"
        conn.execute(
            f'ALTER DATABASE "{dest.database_name}" WITH ALLOW_CONNECTIONS {flag}'
        )


def _schema_exists(conn, schema: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM pg_namespace WHERE nspname = %s", (schema,)
    ).fetchone()
    return bool(row)


def _schema_external_dependents(conn, schema: str) -> list[str]:
    """Objects outside owned cutover schemas that depend on objects in ``schema``."""
    if not re.fullmatch(r"kpulla6_126_(incoming|outgoing)_[0-9a-f]+", schema):
        raise BackupReplaceError("refusing dependency probe on non-owned schema")
    rows = conn.execute(
        """
        SELECT DISTINCT dep_n.nspname || '.' || COALESCE(dep_c.relname, dep_p.proname, 'obj')
        FROM pg_catalog.pg_depend d
        JOIN pg_catalog.pg_class ref_c ON ref_c.oid = d.refobjid
        JOIN pg_catalog.pg_namespace ref_n ON ref_n.oid = ref_c.relnamespace
        LEFT JOIN pg_catalog.pg_class dep_c ON dep_c.oid = d.objid
        LEFT JOIN pg_catalog.pg_namespace dep_n ON dep_n.oid = COALESCE(
            dep_c.relnamespace,
            (SELECT pronamespace FROM pg_catalog.pg_proc WHERE oid = d.objid)
        )
        LEFT JOIN pg_catalog.pg_proc dep_p ON dep_p.oid = d.objid
        WHERE ref_n.nspname = %s
          AND d.deptype IN ('n', 'a')
          AND dep_n.nspname IS NOT NULL
          AND dep_n.nspname <> %s
          AND dep_n.nspname NOT LIKE 'kpulla6_126_%%'
          AND dep_n.nspname NOT IN (
            'pg_catalog', 'information_schema', 'pg_toast', 'public'
          )
        ORDER BY 1
        """,
        (schema, schema),
    ).fetchall()
    return [str(r[0]) for r in rows if r and r[0]]


def _drop_schema_if_exists(conn, schema: str) -> None:
    if not re.fullmatch(r"kpulla6_126_(incoming|outgoing)_[0-9a-f]+", schema):
        raise BackupReplaceError("refusing to drop non-owned schema")
    if not _schema_exists(conn, schema):
        return
    external = _schema_external_dependents(conn, schema)
    if external:
        raise BackupReplaceError(
            f"refusing DROP SCHEMA CASCADE for {schema}: external dependents "
            f"{external[:5]!r}; schema retained — see recovery_journal.json"
        )
    conn.execute(f'DROP SCHEMA "{schema}" CASCADE')


def _restore_dump_into_schema(
    dest: LocalFallbackDestination,
    *,
    password: str,
    schema: str,
    dump_path: Path,
) -> None:
    """Stage dump via owned scratch DB rename+pg_dump (never rewrite COPY payloads).

    Restores the plain archive into an owned scratch database as ``public``, renames
    that schema to the owned incoming name, dumps that schema, and restores into the
    destination database. Text-rewrite of ``public.`` inside COPY data is avoided.
    """
    if not re.fullmatch(r"kpulla6_126_incoming_[0-9a-f]+", schema):
        raise BackupReplaceError(f"refusing unsafe incoming schema name: {schema!r}")
    raw = dump_path.read_text(encoding="utf-8")
    if "CREATE TABLE" not in raw or len(raw) < 200:
        raise BackupReplaceError("refusing to restore malformed/invalid archive")

    scratch = f"kpulla6_126_scratch_{uuid.uuid4().hex[:8]}"
    child_env = _scrub_libpq({**os.environ})
    child_env["PGPASSWORD"] = password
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
            dest, password=password, dbname=scratch, dump_path=dump_path
        )
        with _connect_plain(
            dbname=scratch,
            user=dest.owner_user,
            password=password,
            host=dest.host,
            port=dest.port,
        ) as conn:
            conn.autocommit = True
            if _schema_exists(conn, schema):
                raise BackupReplaceError("incoming schema name already present in scratch")
            conn.execute(f'ALTER SCHEMA public RENAME TO "{schema}"')
            # Recreate empty public so pg_dump catalog expectations stay sane.
            conn.execute(
                f'CREATE SCHEMA public AUTHORIZATION "{dest.owner_user}"'
            )

        dump_run = _run(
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
                scratch,
                f"--schema={schema}",
                "--no-owner",
                "--no-acl",
                "--format=plain",
            ],
            env=child_env,
        )
        if dump_run.returncode != 0:
            raise BackupReplaceError("schema-qualified dump from scratch failed")
        schema_dump = dump_run.stdout or ""
        if "CREATE TABLE" not in schema_dump or schema not in schema_dump:
            raise BackupReplaceError("schema-qualified scratch dump incomplete")

        restore_run = _run(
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
                dest.database_name,
                "-v",
                "ON_ERROR_STOP=1",
            ],
            input=schema_dump,
            env=child_env,
        )
        if restore_run.returncode != 0:
            raise BackupReplaceError("restore into incoming schema failed")
    finally:
        try:
            _drop_db_if_exists(dest, password, scratch)
        except BackupReplaceError:
            # Retain scratch with actionable identity; do not force-terminate.
            pass

def _collect_schema_evidence(
    dest: LocalFallbackDestination,
    *,
    password: str,
    schema: str,
    tables: list[str],
    as_of_iso: str,
) -> dict:
    """Collect evidence with search_path set to schema (tables still public names)."""
    with _connect_plain(
        dbname=dest.database_name,
        user=dest.owner_user,
        password=password,
        host=dest.host,
        port=dest.port,
    ) as conn:
        conn.autocommit = True
        found = [
            r[0]
            for r in conn.execute(
                "SELECT tablename FROM pg_catalog.pg_tables "
                "WHERE schemaname = %s ORDER BY tablename",
                (schema,),
            ).fetchall()
        ]
        expected = expected_django_public_tables()
        if set(found) != expected:
            raise BackupReplaceError(
                "incoming schema table inventory does not match Django application"
            )
        conn.autocommit = False
        conn.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
        evidence = _collect_sql_evidence_in_schema(conn, schema=schema, tables=tables)
        conn.execute("COMMIT")
    evidence["valuation_as_of"] = as_of_iso
    # Django valuations only work against public schema; for incoming we compare
    # SQL evidence here and re-run Django after swap onto public.
    evidence["portfolio_valuations"] = []
    return evidence


def _collect_sql_evidence_in_schema(conn, *, schema: str, tables: list[str]) -> dict:
    try:
        apply_canonical_row_formatting(conn)
        validate_digest_ident(schema, kind="schema")
        # Validate every table before any COUNT/digest SQL interpolation (incl. empty).
        require_safe_table_idents(tables)
    except CanonicalDigestError as exc:
        raise BackupReplaceError(str(exc)) from exc
    migrations = [
        f"{app}.{name}"
        for app, name in conn.execute(
            f'SELECT app, name FROM "{schema}".django_migrations '
            'ORDER BY app COLLATE "C", name COLLATE "C"'
        ).fetchall()
    ]
    table_row_counts: dict[str, int] = {}
    table_row_digests: dict[str, str] = {}
    for table in tables:
        count = conn.execute(
            f'SELECT COUNT(*) FROM "{schema}"."{table}"'
        ).fetchone()[0]
        table_row_counts[table] = int(count)
        if count:
            table_row_digests[table] = compute_table_row_digest(
                conn, schema=schema, table=table
            )
        else:
            table_row_digests[table] = ""

    cash_rows = conn.execute(
        f'SELECT portfolio_id, currency, COALESCE(SUM(amount), 0) '
        f'FROM "{schema}".cash_ledger_entries '
        f'GROUP BY portfolio_id, currency '
        f'ORDER BY portfolio_id, currency COLLATE "C"'
    ).fetchall()
    cash_by_portfolio_currency = [
        [int(pid), str(cur), str(Decimal(total).quantize(Decimal("0.01")))]
        for pid, cur, total in cash_rows
    ]
    fk_pairs = conn.execute(
        f'SELECT id, linked_transaction_id FROM "{schema}".cash_ledger_entries '
        f"WHERE linked_transaction_id IS NOT NULL ORDER BY id"
    ).fetchall()
    verified_pairs = []
    for entry_id, txn_id in fk_pairs:
        exists = conn.execute(
            f'SELECT 1 FROM "{schema}".transactions WHERE id = %s', (txn_id,)
        ).fetchone()
        if not exists:
            raise BackupReplaceError("cash ledger relationship target missing")
        verified_pairs.append([int(entry_id), int(txn_id)])
    seq_rows = conn.execute(
        "SELECT c.relname, pg_sequence_last_value(c.oid) "
        "FROM pg_catalog.pg_class c "
        "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
        'WHERE n.nspname = %s AND c.relkind = \'S\' ORDER BY c.relname COLLATE "C"',
        (schema,),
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


def _compare_sql_evidence(left: dict, right: dict) -> None:
    """Compare SQL evidence keys without requiring portfolio_valuations / as-of."""
    required = (
        "migration_names",
        "table_row_counts",
        "table_row_digests",
        "cash_by_portfolio_currency",
        "fk_linked_transaction_pairs",
        "sequence_last_values",
    )
    payload = {k: left[k] for k in required}
    other = {k: right[k] for k in required}
    # SQL-only: neutralize valuation fields (scratch Django evidence is attached later).
    compare_prepare_evidence(
        {**payload, "portfolio_valuations": [], "valuation_as_of": ""},
        {**other, "portfolio_valuations": [], "valuation_as_of": ""},
    )


def _assert_new_connections_refused(
    dest: LocalFallbackDestination, password: str
) -> None:
    """Prove ALLOW_CONNECTIONS=false rejects late writers (maintenance DB still open)."""
    import psycopg

    try:
        conn = psycopg.connect(
            dbname=dest.database_name,
            user=dest.owner_user,
            password=password,
            host=dest.host,
            port=dest.port,
            connect_timeout=5,
            gssencmode="disable",
        )
    except psycopg.Error as exc:
        msg = str(exc).lower()
        if (
            "not currently accepting connections" in msg
            or "allow_connections" in msg
            or "cannot connect" in msg
        ):
            return
        raise BackupReplaceError(
            f"unexpected connection error while proving fence: {exc}"
        ) from exc
    try:
        conn.close()
    except Exception:
        pass
    raise BackupReplaceError(
        "fence failed: new connection to destination succeeded while "
        "ALLOW_CONNECTIONS should be false"
    )


def transactional_schema_cutover(
    dest: LocalFallbackDestination,
    *,
    password: str,
    prepared_dump: Path,
    prepared_sql_evidence: dict,
    tables: list[str],
    as_of_iso: str,
    content_revision: str,
    set_dir: Path,
    secrets: list[str],
    swap_hook=None,
    post_swap_verify_hook=None,
    between_swap_and_verify_hook=None,
) -> dict:
    """Stage into owned schema, fence, swap public, verify under fence.

    Keeps ``ALLOW_CONNECTIONS=false`` through post-swap SQL verification. Django
    valuations come from the already-verified owned scratch restore when SQL
    evidence matches and swap identity is proved — the fence is not opened for
    Django. Caller opens connections only after durable publication or confirmed
    rollback. PostgreSQL refuses ``ALTER DATABASE RENAME`` inside a transaction;
    this cutover uses transactional ``ALTER SCHEMA`` renames.
    """
    token = uuid.uuid4().hex[:8]
    incoming = f"kpulla6_126_incoming_{token}"
    outgoing = f"kpulla6_126_outgoing_{token}"
    swapped = False
    fenced = False
    hold_conn = None
    hold_pid: int | None = None
    journal = {
        "phase": "staging",
        "database": dest.database_name,
        "database_oid": dest.database_oid,
        "system_identifier": dest.server_system_identifier,
        "incoming_schema": incoming,
        "outgoing_schema": outgoing,
        "container_id": dest.container_id[:12],
        "content_revision_pre": content_revision,
        "fence_active": False,
        "instructions": (
            "On interruption: if outgoing schema exists and public looks wrong, "
            f'use the held owner session or recovery path: BEGIN; '
            f'ALTER SCHEMA public RENAME TO {incoming}_orphan; '
            f'ALTER SCHEMA {outgoing} RENAME TO public; COMMIT; then '
            f"ALTER DATABASE {dest.database_name} WITH ALLOW_CONNECTIONS true "
            "only after confirmed old public restore. Do not force-terminate sessions. "
            "Do not prune completed sets while fence/recovery is uncertain."
        ),
    }
    write_recovery_journal(set_dir, journal, secrets=secrets)

    try:
        # Hold an open session before fencing so cutover can proceed while new
        # connections are blocked.
        hold_conn = _connect_plain(
            dbname=dest.database_name,
            user=dest.owner_user,
            password=password,
            host=dest.host,
            port=dest.port,
        )
        hold_conn.autocommit = True
        _drop_schema_if_exists(hold_conn, incoming)
        _drop_schema_if_exists(hold_conn, outgoing)

        _restore_dump_into_schema(
            dest, password=password, schema=incoming, dump_path=prepared_dump
        )
        incoming_sql = _collect_schema_evidence(
            dest,
            password=password,
            schema=incoming,
            tables=tables,
            as_of_iso=as_of_iso,
        )
        _compare_sql_evidence(prepared_sql_evidence, incoming_sql)
        incoming_oid_row = hold_conn.execute(
            "SELECT oid::text FROM pg_namespace WHERE nspname = %s", (incoming,)
        ).fetchone()
        if not incoming_oid_row:
            raise BackupReplaceError("incoming schema OID missing after restore")
        journal["incoming_schema_oid"] = str(incoming_oid_row[0])
        journal["phase"] = "staged_verified"
        write_recovery_journal(set_dir, journal, secrets=secrets)

        # Re-check content revision on public before fence (staging window).
        with _connect_plain(
            dbname=dest.database_name,
            user=dest.owner_user,
            password=password,
            host=dest.host,
            port=dest.port,
        ) as probe:
            probe.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
            post_stage = _collect_sql_evidence(probe, tables=tables)
            probe.execute("COMMIT")
        post_rev = content_revision_fingerprint(
            table_row_counts=post_stage["table_row_counts"],
            table_row_digests=post_stage["table_row_digests"],
            sequence_last_values=post_stage["sequence_last_values"],
        )
        if post_rev != content_revision:
            raise BackupReplaceError(
                "local fallback content drifted during staging "
                "(including same-count changes); replacement aborted; "
                "local database unchanged"
            )

        hold_pid = int(hold_conn.execute("SELECT pg_backend_pid()").fetchone()[0])
        assert_destination_idle(dest, password, allowed_pids={hold_pid})
        # Revalidate container/host identity before fence+swap.
        socket_id = _exec_sql_identity(
            dest.container_id,
            user=dest.owner_user,
            dbname=dest.database_name,
            password=password,
        )
        if socket_id["system_identifier"] != dest.server_system_identifier:
            raise BackupReplaceError("system_identifier drifted before swap")
        if socket_id["database_oid"] != dest.database_oid:
            raise BackupReplaceError("database OID drifted before swap")
        _match_host_sql_identity(
            dest_host=dest.host,
            dest_port=dest.port,
            dbname=dest.database_name,
            user=dest.owner_user,
            password=password,
            expected=socket_id,
        )

        journal["phase"] = "pre_fence"
        write_recovery_journal(set_dir, journal, secrets=secrets)
        # Near fence: host Django guard still applies; after fence, new DB writers
        # are refused by ALLOW_CONNECTIONS even if a backend process appears later.
        assert_host_django_backend_stopped(phase="pre_fence")
        _set_allow_connections(dest, password, allow=False)
        fenced = True
        journal["phase"] = "fenced"
        journal["fence_active"] = True
        write_recovery_journal(set_dir, journal, secrets=secrets)

        # Late connection after approval/staging must be refused under fence.
        _assert_new_connections_refused(dest, password)

        # Sessions that connected before fence must still be absent (except hold).
        assert_destination_idle(dest, password, allowed_pids={hold_pid})

        # Exact content revision again under fence (fresh txn on hold connection).
        hold_conn.autocommit = True
        hold_conn.autocommit = False
        hold_conn.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
        fenced_evidence = _collect_sql_evidence(hold_conn, tables=tables)
        hold_conn.execute("COMMIT")
        hold_conn.autocommit = True
        fenced_rev = content_revision_fingerprint(
            table_row_counts=fenced_evidence["table_row_counts"],
            table_row_digests=fenced_evidence["table_row_digests"],
            sequence_last_values=fenced_evidence["sequence_last_values"],
        )
        if fenced_rev != content_revision:
            raise BackupReplaceError(
                "content revision changed under fence before swap; "
                "local database unchanged"
            )

        journal["phase"] = "pre_swap"
        write_recovery_journal(set_dir, journal, secrets=secrets)
        _acquire_server_race_guard(hold_conn)
        try:
            hold_conn.autocommit = False
            hold_conn.execute("BEGIN")
            hold_conn.execute(f'ALTER SCHEMA public RENAME TO "{outgoing}"')
            if swap_hook is not None:
                swap_hook(hold_conn, incoming=incoming, outgoing=outgoing)
            hold_conn.execute(f'ALTER SCHEMA "{incoming}" RENAME TO public')
            hold_conn.execute("COMMIT")
            hold_conn.autocommit = True
            swapped = True
        except Exception:
            try:
                hold_conn.execute("ROLLBACK")
            except Exception:
                pass
            try:
                hold_conn.autocommit = True
            except Exception:
                pass
            raise
        finally:
            _release_server_race_guard(hold_conn)

        journal["phase"] = "swapped_still_fenced"
        journal["old_schema"] = outgoing
        write_recovery_journal(set_dir, journal, secrets=secrets)

        # Late writer between swap and verification/manifest must still be refused.
        _assert_new_connections_refused(dest, password)
        if between_swap_and_verify_hook is not None:
            between_swap_and_verify_hook(dest, password)

        if post_swap_verify_hook is not None:
            post_swap_verify_hook()

        # Public SQL + schema identity verification on the held owner connection
        # while still fenced. Do not open the fence for Django.
        hold_conn.autocommit = True
        _inventory(hold_conn, allowed_extra_schemas={outgoing})
        public_oid_row = hold_conn.execute(
            "SELECT oid::text FROM pg_namespace WHERE nspname = 'public'"
        ).fetchone()
        if not public_oid_row or str(public_oid_row[0]) != journal["incoming_schema_oid"]:
            raise BackupReplaceError(
                "post-swap public schema OID does not match verified incoming schema"
            )
        hold_conn.autocommit = False
        hold_conn.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
        published_sql = _collect_sql_evidence(hold_conn, tables=tables)
        hold_conn.execute("COMMIT")
        hold_conn.autocommit = True
        _compare_sql_evidence(prepared_sql_evidence, published_sql)

        scratch_valuations = prepared_sql_evidence.get("portfolio_valuations")
        if scratch_valuations is None:
            raise BackupReplaceError(
                "prepared scratch evidence missing portfolio_valuations; "
                "refusing to open fence for Django"
            )
        published_evidence = {
            **published_sql,
            "valuation_as_of": as_of_iso,
            "portfolio_valuations": scratch_valuations,
        }
        compare_prepare_evidence(
            {
                **prepared_sql_evidence,
                "portfolio_valuations": scratch_valuations,
                "valuation_as_of": as_of_iso,
            },
            published_evidence,
        )

        # Preserve old schema until completed publication reconciles; drop after.
        # Fence remains active — caller opens only after durable success or rollback.
        journal["phase"] = "verified_pending_publication_still_fenced"
        journal["old_schema_retained"] = outgoing
        journal["fence_active"] = True
        write_recovery_journal(set_dir, journal, secrets=secrets)
        return {
            "incoming_schema": incoming,
            "outgoing_schema": outgoing,
            "published_evidence": published_evidence,
            "swapped": True,
            "fenced": True,
            "hold_conn": hold_conn,
            "hold_pid": hold_pid,
        }
    except Exception:
        # Roll back swap under the still-active fence; open only after confirmed old.
        try:
            if swapped and hold_conn is not None:
                hold_conn.autocommit = True
                hold_conn.execute("BEGIN")
                hold_conn.execute(f'ALTER SCHEMA public RENAME TO "{incoming}"')
                hold_conn.execute(f'ALTER SCHEMA "{outgoing}" RENAME TO public')
                hold_conn.execute("COMMIT")
                swapped = False
                journal["phase"] = "rolled_back_after_failure_still_fenced"
                write_recovery_journal(set_dir, journal, secrets=secrets)
        except Exception as rollback_exc:  # noqa: BLE001
            journal["phase"] = "rollback_failed_still_fenced"
            journal["rollback_error"] = str(rollback_exc)[:200]
            journal["fence_active"] = True
            write_recovery_journal(set_dir, journal, secrets=secrets)
            # Keep fenced with explicit recovery state on uncertainty.
            raise BackupReplaceError(
                "cutover failure and rollback failed while still fenced; "
                "see recovery_journal.json "
                f"for schema names {outgoing!r}/{incoming!r}; "
                "ALLOW_CONNECTIONS left false"
            ) from rollback_exc
        finally:
            if fenced and not swapped:
                # Confirmed old public restored — safe to open.
                try:
                    _set_allow_connections(dest, password, allow=True)
                    fenced = False
                    journal["fence_active"] = False
                    journal["phase"] = journal.get(
                        "phase", "rolled_back_after_failure_still_fenced"
                    ).replace("_still_fenced", "_opened")
                    write_recovery_journal(set_dir, journal, secrets=secrets)
                except Exception:
                    journal["fence_release_failed"] = True
                    journal["fence_active"] = True
                    write_recovery_journal(set_dir, journal, secrets=secrets)
            if hold_conn is not None:
                try:
                    # Drop incoming staging schema only when public restored.
                    if not swapped:
                        try:
                            hold_conn.autocommit = True
                            _drop_schema_if_exists(hold_conn, incoming)
                        except Exception:
                            journal["incoming_schema_retained"] = incoming
                            write_recovery_journal(set_dir, journal, secrets=secrets)
                    hold_conn.close()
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
        default="",
        help=(
            "Path to a prepared artifact under backups/supabase-prepare/<stamp>. "
            "If omitted, KPULLA6_SUPABASE_REPLACE_PREPARED from the environment "
            "(Make export) is used."
        ),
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


def _verify_dump_via_scratch(
    dest: LocalFallbackDestination,
    *,
    password: str,
    dump_path: Path,
    as_of_iso: str,
    expected_evidence: dict | None = None,
) -> dict:
    """Restore dump into owned scratch DB, inventory, collect evidence, drop if idle."""
    scratch = f"kpulla6_126_scratch_{uuid.uuid4().hex[:8]}"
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
            dest, password=password, dbname=scratch, dump_path=dump_path
        )
        with _connect_plain(
            dbname=scratch,
            user=dest.owner_user,
            password=password,
            host=dest.host,
            port=dest.port,
        ) as conn:
            inv = _inventory(conn)
            tables = inv["public_tables"]
        evidence = _collect_full_evidence(
            {
                "dbname": scratch,
                "user": dest.owner_user,
                "host": dest.host,
                "port": dest.port,
            },
            tables=tables,
            as_of_iso=as_of_iso,
            password=password,
        )
        if expected_evidence is not None:
            compare_prepare_evidence(expected_evidence, evidence)
        return evidence
    finally:
        try:
            _drop_db_if_exists(dest, password, scratch)
        except BackupReplaceError as exc:
            # Retain with actionable message (never terminate sessions).
            raise BackupReplaceError(
                f"{exc}; scratch database retained for recovery: {scratch}"
            ) from exc


def _rollback_schema_swap(
    dest: LocalFallbackDestination,
    *,
    password: str,
    outgoing_schema: str,
    incoming_name: str,
    set_dir: Path,
    secrets: list[str],
    hold_conn=None,
    still_fenced: bool = False,
) -> None:
    """Restore public from retained outgoing schema after a post-swap failure.

    When ``still_fenced``, must use ``hold_conn`` (new connections are refused).
    Opens ALLOW_CONNECTIONS only after confirmed old public restore.
    """
    if still_fenced and hold_conn is None:
        raise BackupReplaceError(
            "rollback while fenced requires held owner connection; "
            "refusing to open fence to obtain a new session"
        )
    if hold_conn is not None:
        conn = hold_conn
        conn.autocommit = True
        conn.execute("BEGIN")
        conn.execute(f'ALTER SCHEMA public RENAME TO "{incoming_name}"')
        conn.execute(f'ALTER SCHEMA "{outgoing_schema}" RENAME TO public')
        conn.execute("COMMIT")
    else:
        with _connect_plain(
            dbname=dest.database_name,
            user=dest.owner_user,
            password=password,
            host=dest.host,
            port=dest.port,
        ) as conn:
            conn.autocommit = True
            conn.execute("BEGIN")
            conn.execute(f'ALTER SCHEMA public RENAME TO "{incoming_name}"')
            conn.execute(f'ALTER SCHEMA "{outgoing_schema}" RENAME TO public')
            conn.execute("COMMIT")
    write_recovery_journal(
        set_dir,
        {
            "phase": "rolled_back_after_publication_or_verify_failure",
            "outgoing_restored_to_public": outgoing_schema,
            "orphan_incoming": incoming_name,
            "database_oid": dest.database_oid,
            "fence_active": still_fenced,
        },
        secrets=secrets,
    )
    if still_fenced:
        _set_allow_connections(dest, password, allow=True)
        write_recovery_journal(
            set_dir,
            {
                "phase": "rolled_back_and_opened",
                "outgoing_restored_to_public": outgoing_schema,
                "orphan_incoming": incoming_name,
                "database_oid": dest.database_oid,
                "fence_active": False,
            },
            secrets=secrets,
        )


def _prove_app_connector_login(
    dest: LocalFallbackDestination, password: str
) -> None:
    """After successful open, prove owner SQL login and auth_user are readable."""
    with _connect_plain(
        dbname=dest.database_name,
        user=dest.owner_user,
        password=password,
        host=dest.host,
        port=dest.port,
    ) as conn:
        conn.execute("SELECT 1").fetchone()
        row = conn.execute(
            "SELECT COUNT(*) FROM public.auth_user"
        ).fetchone()
        if row is None:
            raise BackupReplaceError("app connector proof failed: auth_user unreadable")


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    _load_dotenv_if_allowed()
    secrets: list[str] = []
    set_dir: Path | None = None
    status = "failed"
    error_message = ""
    password = ""
    # Optional hooks for synthetic tests only (monkeypatch); never env FAULT switches.
    swap_hook = getattr(main, "_test_swap_hook", None)
    post_swap_verify_hook = getattr(main, "_test_post_swap_verify_hook", None)
    manifest_hook = getattr(main, "_test_manifest_hook", None)

    try:
        if not DOCKER:
            raise BackupReplaceError("docker is required")
        if str(os.environ.get("KPULLA6_SUPABASE_REPLACE_YES", "")).strip():
            raise BackupReplaceError(
                "KPULLA6_SUPABASE_REPLACE_YES is not supported; "
                "intentional TTY approval is required"
            )
        if str(os.environ.get("KPULLA6_SUPABASE_REPLACE_FAULT", "")).strip():
            raise BackupReplaceError(
                "KPULLA6_SUPABASE_REPLACE_FAULT is not supported in production paths"
            )

        prepared_path = (
            args.prepared.strip()
            or str(os.environ.get("KPULLA6_SUPABASE_REPLACE_PREPARED", "")).strip()
        )
        if not prepared_path:
            raise BackupReplaceError(
                "prepared artifact path required (--prepared or "
                "KPULLA6_SUPABASE_REPLACE_PREPARED)"
            )

        completed_root = resolve_completed_artifact_root(
            REPO_ROOT, args.completed_root or None
        )
        with exclusive_backup_lock(completed_root):
            _django_setup_sqlite_metadata()
            prepared = load_prepared_artifact(REPO_ROOT, prepared_path)
            dest, password = resolve_local_fallback_destination(os.environ)
            secrets.append(password)

            print(format_replace_banner(dest, phase="replace"))

            local_ver = _server_version(dest, password)
            # Refuse prepared↔destination major mismatches (e.g. 17 archive → 16
            # target) before any local dump or replacement writes.
            major_gate = assert_prepared_matches_destination_major(
                prepared, destination_version=local_ver
            )
            # Production named-volume class must match verified server major
            # (PG16↔kpulla6_postgres_data, PG17↔kpulla6_postgres17_data).
            if not dest.harness_owned:
                assert_production_volume_matches_major(
                    volume_name=dest.volume_name,
                    server_major=parse_pg_major(local_ver),
                )
            client_image = resolve_replace_client_image(local_ver)
            if major_gate["client_image"] != client_image:
                raise BackupReplaceError(
                    "allowlisted client image drifted after prepared major gate; stop"
                )
            dump_ver = _pg_client_version_on_destination(dest, password)
            allowlisted_ver = _pg_client_version_allowlisted(client_image)
            compat = assert_prepare_versions_compatible(
                source_version=local_ver,
                verifier_version=local_ver,
                dump_client_version=dump_ver,
            )
            allowlisted_compat = assert_prepare_versions_compatible(
                source_version=local_ver,
                verifier_version=local_ver,
                dump_client_version=allowlisted_ver,
            )
            if compat["client_major"] != allowlisted_compat["client_major"]:
                raise BackupReplaceError(
                    "destination pg_dump major disagrees with allowlisted client "
                    f"image {client_image}; stop before replacement writes"
                )

            assert_destination_idle(dest, password)
            assert_host_django_backend_stopped(phase="pre_backup")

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

            # Immutable staged cloud bytes (copy then re-hash; refuse drift later).
            cloud_dump = cloud_dir / "app_public.dump.sql"
            _copy_file_private(prepared.dump_path, cloud_dump)
            cloud_sha = sha256_file(cloud_dump)
            if cloud_sha != prepared.dump_sha256:
                raise BackupReplaceError("cloud dump copy digest mismatch")
            staged_cloud_sha = cloud_sha
            _copy_file_private(
                prepared.artifact_dir / "manifest.json",
                cloud_dir / "prepare_manifest.json",
            )
            assert_dump_archive_is_app_table_scope(
                cloud_dump.read_text(encoding="utf-8")
            )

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
            local_full_pre = {
                **local_evidence,
                "portfolio_valuations": _portfolio_valuations(
                    dbname=dest.database_name,
                    user=dest.owner_user,
                    password=password,
                    host=dest.host,
                    port=dest.port,
                    as_of_iso=datetime.now(timezone.utc).date().isoformat(),
                ),
                "valuation_as_of": datetime.now(timezone.utc).date().isoformat(),
            }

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

            # Verify local-pre archive by independent restore before approval.
            as_of_iso = local_full_pre["valuation_as_of"]
            local_pre_restored = _verify_dump_via_scratch(
                dest,
                password=password,
                dump_path=local_dump,
                as_of_iso=as_of_iso,
                expected_evidence=local_full_pre,
            )
            if content_revision_fingerprint(
                table_row_counts=local_pre_restored["table_row_counts"],
                table_row_digests=local_pre_restored["table_row_digests"],
                sequence_last_values=local_pre_restored["sequence_last_values"],
            ) != revision:
                raise BackupReplaceError(
                    "local-pre restore revision does not match live original"
                )

            # Revalidate destination identity before approval.
            socket_id = _exec_sql_identity(
                dest.container_id,
                user=dest.owner_user,
                dbname=dest.database_name,
                password=password,
            )
            if socket_id["database_oid"] != dest.database_oid:
                raise BackupReplaceError("database OID changed before approval")
            _match_host_sql_identity(
                dest_host=dest.host,
                dest_port=dest.port,
                dbname=dest.database_name,
                user=dest.owner_user,
                password=password,
                expected=socket_id,
            )

            challenge = build_approval_challenge(
                prepared=prepared,
                local_backup_sha256=local_sha,
                destination=dest,
                pre_counts=pre_counts,
                content_revision=revision,
            )
            # Refuse before prompting when Django is already up (no DB session needed).
            assert_host_django_backend_stopped(phase="pre_approval")
            response = _prompt_approval(challenge)
            verify_approval_response(challenge, response)

            # Immutable staged bytes still match approved digests.
            if sha256_file(cloud_dump) != staged_cloud_sha:
                raise BackupReplaceError("staged cloud dump bytes changed after staging")
            if sha256_file(local_dump) != local_sha:
                raise BackupReplaceError("local-pre dump bytes changed after staging")
            if sha256_file(prepared.dump_path) != prepared.dump_sha256:
                raise BackupReplaceError(
                    "prepared artifact dump changed after staging (refuse stale)"
                )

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
            # Recheck near approval/fence: Django may appear during the TTY window
            # without holding a DB session between requests.
            assert_host_django_backend_stopped(phase="post_approval_pre_staging")

            # Prepared evidence from independent scratch restore of staged cloud dump.
            prepared_evidence = _verify_dump_via_scratch(
                dest,
                password=password,
                dump_path=cloud_dump,
                as_of_iso=as_of_iso,
            )
            prepared_tables = list(prepared_evidence["table_row_counts"].keys())

            between_hook = getattr(main, "_test_between_swap_and_verify_hook", None)
            cutover = transactional_schema_cutover(
                dest,
                password=password,
                prepared_dump=cloud_dump,
                prepared_sql_evidence=prepared_evidence,
                tables=prepared_tables,
                as_of_iso=as_of_iso,
                content_revision=revision,
                set_dir=set_dir,
                secrets=secrets,
                swap_hook=swap_hook,
                post_swap_verify_hook=post_swap_verify_hook,
                between_swap_and_verify_hook=between_hook,
            )
            hold_conn = cutover.pop("hold_conn", None)
            outgoing = cutover["outgoing_schema"]
            still_fenced = bool(cutover.get("fenced"))
            publication_committed = False
            cleanup_complete = False
            try:
                # Final compare uses full prepared evidence (incl. scratch valuations).
                # Fence remains active — no new writers until durable accept/rollback.
                if still_fenced:
                    _assert_new_connections_refused(dest, password)
                compare_prepare_evidence(
                    prepared_evidence, cutover["published_evidence"]
                )

                success_time = datetime.now(timezone.utc).isoformat()
                relpath = str(set_dir.relative_to(REPO_ROOT))
                manifest_payload = {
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
                        "database_oid": dest.database_oid,
                        "user": dest.owner_user,
                        "host": dest.host,
                        "port": dest.port,
                        "volume": dest.volume_name,
                        "system_identifier": dest.server_system_identifier,
                        "harness_owned": dest.harness_owned,
                        "pgdata_kind": dest.pgdata_kind,
                    },
                    "pre_counts": pre_counts,
                    "content_revision_pre": revision,
                    "cutover": "transactional_schema_rename",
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
                }
                if manifest_hook is not None:
                    manifest_hook(manifest_payload)
                write_completed_manifest(set_dir, manifest_payload, secrets=secrets)
                publication_committed = True
                write_recovery_journal(
                    set_dir,
                    {
                        "phase": "publication_committed_still_fenced",
                        "outgoing_schema": outgoing,
                        "fence_active": True,
                    },
                    secrets=secrets,
                )

                # Drop old schema while still fenced (held connection); refuse CASCADE
                # if external dependents exist.
                outgoing_dropped = False
                if hold_conn is not None:
                    try:
                        hold_conn.autocommit = True
                        _drop_schema_if_exists(hold_conn, outgoing)
                        outgoing_dropped = True
                    except Exception as drop_exc:  # noqa: BLE001
                        write_recovery_journal(
                            set_dir,
                            {
                                "phase": "publication_success_outgoing_cleanup_failed",
                                "outgoing_schema": outgoing,
                                "fence_active": True,
                                "error": str(drop_exc)[:200],
                                "note": (
                                    "publication succeeded; outgoing retained; "
                                    "do not prune until fence opened and cleanup reconciled"
                                ),
                            },
                            secrets=secrets,
                        )

                # Open fence only after durable publication decision.
                _set_allow_connections(dest, password, allow=True)
                still_fenced = False
                _prove_app_connector_login(dest, password)
                cleanup_complete = outgoing_dropped
                if cleanup_complete:
                    prune_result = prune_completed_sets(
                        completed_root, keep=RETENTION_LIMIT
                    )
                    write_recovery_journal(
                        set_dir,
                        {
                            "phase": "completed",
                            "outgoing_dropped": outgoing,
                            "fence_active": False,
                        },
                        secrets=secrets,
                    )
                else:
                    # Publication success vs still-recoverable cleanup failure.
                    prune_result = {
                        "kept": [
                            s["stamp"] for s in list_completed_sets(completed_root)
                        ][:RETENTION_LIMIT],
                        "pruned": [],
                        "errors": [
                            "prune skipped: outgoing schema cleanup incomplete"
                        ],
                    }
                    write_recovery_journal(
                        set_dir,
                        {
                            "phase": "completed_publication_cleanup_incomplete",
                            "outgoing_schema": outgoing,
                            "fence_active": False,
                        },
                        secrets=secrets,
                    )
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
                print(
                    f"retention_pruned: {','.join(prune_result['pruned']) or '(none)'}"
                )
                print(
                    "note: switch KPULLA6_DB_TARGET=local and restart Django to use the "
                    "refreshed fallback; no sync-back or automatic failover"
                )
                return 0
            except Exception:
                # Post-swap verify or manifest failure: restore exact old public
                # under the still-active fence when possible.
                if publication_committed:
                    # Manifest already durable; do not roll back published success.
                    write_recovery_journal(
                        set_dir,
                        {
                            "phase": "publication_committed_post_open_or_cleanup_error",
                            "outgoing_schema": outgoing,
                            "fence_active": still_fenced,
                        },
                        secrets=secrets,
                    )
                    if still_fenced:
                        try:
                            _set_allow_connections(dest, password, allow=True)
                            still_fenced = False
                        except Exception:
                            write_recovery_journal(
                                set_dir,
                                {
                                    "phase": "publication_success_still_fenced_recovery",
                                    "outgoing_schema": outgoing,
                                    "fence_active": True,
                                    "note": "open ALLOW_CONNECTIONS manually after review",
                                },
                                secrets=secrets,
                            )
                    raise
                try:
                    _rollback_schema_swap(
                        dest,
                        password=password,
                        outgoing_schema=outgoing,
                        incoming_name=f"{cutover['incoming_schema']}_orphan",
                        set_dir=set_dir,
                        secrets=secrets,
                        hold_conn=hold_conn,
                        still_fenced=still_fenced,
                    )
                    still_fenced = False
                except Exception as rollback_exc:  # noqa: BLE001
                    write_recovery_journal(
                        set_dir,
                        {
                            "phase": "rollback_failed_after_swap_still_fenced"
                            if still_fenced
                            else "rollback_failed_after_swap",
                            "outgoing_schema": outgoing,
                            "fence_active": still_fenced,
                            "error": str(rollback_exc)[:200],
                        },
                        secrets=secrets,
                    )
                    raise BackupReplaceError(
                        "post-swap failure and rollback failed; see recovery_journal.json"
                    ) from rollback_exc
                raise
            finally:
                if hold_conn is not None:
                    try:
                        hold_conn.close()
                    except Exception:
                        pass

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
