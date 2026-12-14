"""Pure helpers for #125 Supabase recovery-backup prepare (verify only).

Never prints passwords or connection strings. Callers must pass positively
identified targets. Does not replace the local fallback or publish a completed
backup set — that belongs to #126.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from supabase_rehearsal_lib import (
    RehearsalSafetyError,
    allowlisted_pg_client_image,
    assert_pg_clients_compatible,
    assert_supported_same_major,
    parse_pg_major,
)

PREPARED_STATUS = "prepared_not_completed_set"

_PROVIDER_SCHEMAS = frozenset(
    {
        "auth",
        "storage",
        "realtime",
        "supabase_functions",
        "supabase_migrations",
        "graphql",
        "graphql_public",
        "extensions",
        "vault",
        "pgsodium",
        "pgsodium_masks",
        "net",
        "_realtime",
        "supabase_managed_sentinel",
    }
)

# Exact non-public provider schemas admitted only with validated ownership.
# Live Supabase catalogs may include ``pgbouncer`` owned by role ``pgbouncer``.
# Lookalikes or wrong owners are refused; these schemas are never dumped.
_ADMITTED_PROVIDER_SCHEMA_OWNERS = {
    "pgbouncer": "pgbouncer",
}

_SAFE_SYSTEM_SCHEMAS = frozenset(
    {
        "public",
        "pg_catalog",
        "information_schema",
        "pg_toast",
    }
)

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_STAMP_RE = re.compile(r"^[0-9]{8}_[0-9]{6}$")


class BackupPrepareError(ValueError):
    """Refuse an unsafe, incomplete, or failed prepare step."""


@dataclass(frozen=True)
class SupabaseBackupSource:
    """Explicit Supabase source for prepare — independent of app selector."""

    mode: str
    name: str
    user: str
    password: str
    host: str
    port: str
    options: dict = field(default_factory=dict)
    read_only_role: bool = False


@dataclass(frozen=True)
class DisposableVerifierIdentity:
    """Positively identified disposable verifier owned by this prepare invocation."""

    container_id: str
    container_name: str
    database_name: str
    owner_user: str
    host: str
    port: str
    label: str = "verifier"

    def assert_owned(self, *, forbidden_container: str = "kpulla6_postgres") -> None:
        cid = (self.container_id or "").strip()
        if len(cid) < 12:
            raise BackupPrepareError(f"{self.label}: missing captured container id")
        if not self.container_name.startswith("kpulla6_125_"):
            raise BackupPrepareError(
                f"{self.label}: container must be owned kpulla6_125_* "
                f"(got {self.container_name!r})"
            )
        if (
            self.container_name == forbidden_container
            or forbidden_container in self.container_name
        ):
            raise BackupPrepareError(
                f"{self.label}: refuses Compose maintenance container {forbidden_container!r}"
            )
        if self.host not in {"127.0.0.1", "localhost"}:
            raise BackupPrepareError(
                f"{self.label}: host must be loopback (got {self.host!r})"
            )
        if not self.database_name.startswith("kpulla6_125_"):
            raise BackupPrepareError(
                f"{self.label}: database name must be owned kpulla6_125_* "
                f"(got {self.database_name!r})"
            )
        if not self.owner_user.startswith("kpulla6_125_"):
            raise BackupPrepareError(
                f"{self.label}: owner user must be owned kpulla6_125_* "
                f"(got {self.owner_user!r})"
            )
        try:
            port_num = int(self.port)
        except ValueError as exc:
            raise BackupPrepareError(f"{self.label}: invalid port {self.port!r}") from exc
        if not (1 <= port_num <= 65535):
            raise BackupPrepareError(f"{self.label}: port out of range {self.port!r}")


def _require_supabase_fields(environ: Mapping[str, str]) -> dict[str, str]:
    required = (
        "KPULLA6_SUPABASE_DB_NAME",
        "KPULLA6_SUPABASE_DB_USER",
        "KPULLA6_SUPABASE_DB_PASSWORD",
        "KPULLA6_SUPABASE_DB_HOST",
        "KPULLA6_SUPABASE_DB_PORT",
        "KPULLA6_SUPABASE_SSL_ROOT_CERT",
    )
    missing = [key for key in required if not str(environ.get(key, "")).strip()]
    if missing:
        raise BackupPrepareError(
            f"Incomplete Supabase backup source configuration; missing: {', '.join(missing)}. "
            "No automatic fallback to local or app selector."
        )
    return {key: str(environ[key]).strip() for key in required}


def _looks_like_url_or_credential(value: str) -> bool:
    lowered = value.lower()
    if "://" in lowered:
        return True
    if "@" in value:
        return True
    if lowered.startswith("postgres") and "/" in value:
        return True
    return False


def _validate_discrete(kind: str, value: str) -> str:
    text = value.strip()
    if not text:
        raise BackupPrepareError(
            f"Incomplete Supabase backup source; {kind} is empty. "
            "No automatic fallback to another target."
        )
    if _looks_like_url_or_credential(text):
        raise BackupPrepareError(
            f"Invalid Supabase backup {kind}: URLs and credential-bearing strings "
            "are not allowed. Use discrete host/name/user/port fields only."
        )
    if kind == "port":
        if not re.fullmatch(r"[0-9]{1,5}", text) or not (1 <= int(text) <= 65535):
            raise BackupPrepareError(
                "Invalid Supabase backup port: expected an integer TCP port. "
                "No automatic fallback to another target."
            )
    if kind in {"host", "name"} and ("/" in text or " " in text):
        raise BackupPrepareError(
            f"Invalid Supabase backup {kind}. No automatic fallback to another target."
        )
    if kind == "user":
        # Session-pooler usernames are ``role.<project-ref>`` (dotted). Reject
        # spaces/slashes/URLs; allow a single dotted Postgres identifier form.
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)?", text):
            raise BackupPrepareError(
                "Invalid Supabase backup user: expected a simple identifier or "
                "session-pooler form role.projectref. "
                "No automatic fallback to another target."
            )
    return text


def _is_supabase_session_pooler_host(host: str) -> bool:
    """True for managed Supabase session-pooler hostnames only."""
    text = (host or "").strip().lower()
    return text.endswith(".pooler.supabase.com")


def _direct_project_ref_from_host(host: str) -> str | None:
    """Extract project ref from ``db.<ref>.supabase.co`` when present."""
    match = re.fullmatch(
        r"db\.([a-z0-9]+)\.supabase\.co",
        (host or "").strip(),
        flags=re.IGNORECASE,
    )
    return match.group(1).lower() if match else None


def _pooler_username_project_ref(user: str) -> str | None:
    """Return project-ref suffix from ``role.<project-ref>`` pooler usernames."""
    text = (user or "").strip()
    if "." not in text:
        return None
    role, _, ref = text.partition(".")
    if not role or not ref or "." in ref:
        return None
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", role):
        return None
    if not re.fullmatch(r"[A-Za-z0-9_]+", ref):
        return None
    return ref.lower()


def _optional_backup_endpoint_override(
    environ: Mapping[str, str],
) -> dict[str, str] | None:
    """All-or-none backup-only host/port/CA override (session pooler path).

    When Django keeps Direct credentials in ``KPULLA6_SUPABASE_DB_*``, prepare
    may use these fields for the dump/exporter/valuation endpoint only. Partial
    sets fail closed. Credentials still pair with the dedicated backup role or
    the configured Supabase user — never mixed across endpoints in one run.

    Managed ``*.pooler.supabase.com`` hosts additionally require port 5432 and
    an explicit paired backup username/password in ``role.project-ref`` form.
    When the configured Direct host is ``db.<ref>.supabase.co``, the pooler
    username suffix must match that ref (cross-project mismatches refuse before
    credentials are used). Synthetic non-pooler aliases stay unrestricted here.
    """
    host = str(environ.get("KPULLA6_SUPABASE_BACKUP_DB_HOST", "")).strip()
    port = str(environ.get("KPULLA6_SUPABASE_BACKUP_DB_PORT", "")).strip()
    cert = str(environ.get("KPULLA6_SUPABASE_BACKUP_SSL_ROOT_CERT", "")).strip()
    present = [bool(host), bool(port), bool(cert)]
    if not any(present):
        return None
    if not all(present):
        raise BackupPrepareError(
            "Incomplete backup endpoint override: set all of "
            "KPULLA6_SUPABASE_BACKUP_DB_HOST, KPULLA6_SUPABASE_BACKUP_DB_PORT, and "
            "KPULLA6_SUPABASE_BACKUP_SSL_ROOT_CERT, or omit all three. "
            "No automatic fallback to Direct/app selector fields."
        )
    host_v = _validate_discrete("host", host)
    port_v = _validate_discrete("port", port)
    cert_v = _validate_ssl_root_cert(cert)
    pooler = _is_supabase_session_pooler_host(host_v)
    return {
        "host": host_v,
        "port": port_v,
        "sslrootcert": cert_v,
        "managed_session_pooler": pooler,
    }


def _validate_ssl_root_cert(path_text: str) -> str:
    path = Path(path_text).expanduser()
    try:
        resolved = path.resolve(strict=True)
    except OSError as exc:
        raise BackupPrepareError(
            "Invalid Supabase SSL root certificate: path must be a readable normal file. "
            "No automatic fallback to local."
        ) from exc
    if not resolved.is_file() or resolved.is_symlink():
        # is_symlink on the final path after resolve is rare; also reject if original was symlink
        pass
    if path.is_symlink():
        raise BackupPrepareError(
            "Invalid Supabase SSL root certificate: symlinked CA paths are rejected."
        )
    if not resolved.is_file() or resolved.is_dir():
        raise BackupPrepareError(
            "Invalid Supabase SSL root certificate: path must be a readable normal file. "
            "No automatic fallback to local."
        )
    if not os.access(resolved, os.R_OK):
        raise BackupPrepareError(
            "Invalid Supabase SSL root certificate: path must be a readable normal file. "
            "No automatic fallback to local."
        )
    return str(resolved)


def resolve_supabase_backup_source(environ: Mapping[str, str] | None = None) -> SupabaseBackupSource:
    """Resolve Supabase dump source independently of KPULLA6_DB_TARGET / SQLite."""
    env = environ if environ is not None else {}
    values = _require_supabase_fields(env)
    sslmode_override = str(env.get("KPULLA6_SUPABASE_SSLMODE", "")).strip().lower()
    if sslmode_override and sslmode_override != "verify-full":
        raise BackupPrepareError(
            "Supabase backup connections require sslmode verify-full; "
            "insecure override is rejected. No automatic fallback to local."
        )
    endpoint = _optional_backup_endpoint_override(env)
    if endpoint is not None:
        host = endpoint["host"]
        port = endpoint["port"]
        cert = endpoint["sslrootcert"]
        endpoint_override = True
        managed_pooler = bool(endpoint.get("managed_session_pooler"))
    else:
        host = _validate_discrete("host", values["KPULLA6_SUPABASE_DB_HOST"])
        port = _validate_discrete("port", values["KPULLA6_SUPABASE_DB_PORT"])
        cert = _validate_ssl_root_cert(values["KPULLA6_SUPABASE_SSL_ROOT_CERT"])
        endpoint_override = False
        managed_pooler = False

    backup_user = str(env.get("KPULLA6_SUPABASE_BACKUP_DB_USER", "")).strip()
    backup_password = str(env.get("KPULLA6_SUPABASE_BACKUP_DB_PASSWORD", "")).strip()
    if backup_user or backup_password:
        if not backup_user or not backup_password:
            raise BackupPrepareError(
                "Incomplete dedicated backup role: set both "
                "KPULLA6_SUPABASE_BACKUP_DB_USER and KPULLA6_SUPABASE_BACKUP_DB_PASSWORD, "
                "or omit both to use the configured Supabase user under a read-only session."
            )
        user = _validate_discrete("user", backup_user)
        password = backup_password
        read_only_role = True
    else:
        user = _validate_discrete("user", values["KPULLA6_SUPABASE_DB_USER"])
        password = values["KPULLA6_SUPABASE_DB_PASSWORD"]
        read_only_role = False

    if managed_pooler:
        # Fail closed before any connection attempt with mismatched credentials.
        if port != "5432":
            raise BackupPrepareError(
                "Managed Supabase session pooler backup endpoint requires port 5432 "
                f"(got {port!r}); transaction pooler / other ports are refused."
            )
        if not read_only_role:
            raise BackupPrepareError(
                "Managed Supabase session pooler backup endpoint requires explicit "
                "paired KPULLA6_SUPABASE_BACKUP_DB_USER and "
                "KPULLA6_SUPABASE_BACKUP_DB_PASSWORD in role.project-ref form; "
                "refusing to send Direct runtime credentials to the pooler."
            )
        pooler_ref = _pooler_username_project_ref(user)
        if pooler_ref is None:
            raise BackupPrepareError(
                "Managed Supabase session pooler backup username must be "
                "role.project-ref form; refusing before connect."
            )
        direct_ref = _direct_project_ref_from_host(values["KPULLA6_SUPABASE_DB_HOST"])
        if direct_ref is not None and pooler_ref != direct_ref:
            raise BackupPrepareError(
                "Managed session pooler backup username project-ref does not match "
                "configured Direct db.<project-ref>.supabase.co host; "
                "refusing cross-project credential use before connect."
            )

    return SupabaseBackupSource(
        mode="supabase_backup",
        name=_validate_discrete("name", values["KPULLA6_SUPABASE_DB_NAME"]),
        user=user,
        password=password,
        host=host,
        port=port,
        options={
            "sslmode": "verify-full",
            "sslrootcert": cert,
            "gssencmode": "disable",
            "backup_endpoint_override": endpoint_override,
            "managed_session_pooler": managed_pooler,
        },
        read_only_role=read_only_role,
    )


def format_backup_source_banner(source: SupabaseBackupSource) -> str:
    """Credential-safe banner for the prepare source (never password/URL)."""
    return "\n".join(
        [
            "=== KPulla6 Supabase backup prepare ===",
            "phase: prepare (not a completed backup set; does not replace local)",
            f"source_mode: {source.mode}",
            f"name: {source.name}",
            f"host: {source.host}",
            f"port: {source.port}",
            f"user: {source.user}",
            f"sslmode: {source.options.get('sslmode')}",
            f"gssencmode: {source.options.get('gssencmode')}",
            f"sslrootcert: {source.options.get('sslrootcert')}",
            f"dedicated_backup_role: {str(source.read_only_role).lower()}",
            "backup_endpoint_override: "
            f"{str(bool(source.options.get('backup_endpoint_override'))).lower()}",
            "=======================================",
        ]
    )


def expected_django_public_tables() -> set[str]:
    """Exact managed Django application / framework public tables (incl. auto-M2M)."""
    import django
    from django.apps import apps

    if not apps.ready:
        django.setup()
    tables: set[str] = set()
    for model in apps.get_models():
        if model._meta.proxy or not model._meta.managed:
            continue
        tables.add(model._meta.db_table)
        for field in model._meta.many_to_many:
            through = field.remote_field.through
            if through is not None and through._meta.auto_created:
                tables.add(through._meta.db_table)
    tables.add("django_migrations")
    return tables


def classify_source_schemas(
    schemas: list[str],
    *,
    schema_owners: Mapping[str, str] | None = None,
) -> dict[str, list[str]]:
    """Classify schemas; admit exact provider exceptions only with validated owners."""
    owners = {str(k).strip(): str(v).strip() for k, v in (schema_owners or {}).items()}
    public: list[str] = []
    excluded_provider: list[str] = []
    other: list[str] = []
    for schema in schemas:
        name = (schema or "").strip()
        if not name:
            continue
        if name == "public":
            public.append(name)
            continue
        if name in _SAFE_SYSTEM_SCHEMAS or name.startswith("pg_temp") or name.startswith(
            "pg_toast_temp"
        ):
            continue
        if name in _ADMITTED_PROVIDER_SCHEMA_OWNERS:
            expected_owner = _ADMITTED_PROVIDER_SCHEMA_OWNERS[name]
            actual_owner = owners.get(name, "")
            if actual_owner != expected_owner:
                raise BackupPrepareError(
                    f"Provider schema {name!r} requires owner {expected_owner!r} "
                    f"(got {actual_owner or 'unknown'!r}); refusing lookalike/wrong "
                    "ownership. Stop before dump."
                )
            excluded_provider.append(name)
            continue
        if name in _PROVIDER_SCHEMAS or name.startswith("supabase_"):
            excluded_provider.append(name)
            continue
        # Refuse lookalikes of admitted provider schemas (e.g. pgbouncer_evil).
        for admitted in _ADMITTED_PROVIDER_SCHEMA_OWNERS:
            if name.startswith(admitted) or admitted in name:
                raise BackupPrepareError(
                    f"Unexpected non-public schema {name!r} looks like admitted "
                    f"provider schema {admitted!r} but is not the exact case; stop."
                )
        other.append(name)
    return {
        "public": public,
        "excluded_provider": sorted(set(excluded_provider)),
        "other": sorted(set(other)),
    }


def assert_public_schema_matches_django_app(
    *,
    public_tables: list[str],
    public_sequences: list[str],
    schemas: list[str],
    expected_tables: set[str] | None = None,
    public_views: list[str] | None = None,
    public_matviews: list[str] | None = None,
    public_foreign_tables: list[str] | None = None,
    public_functions: list[str] | None = None,
    public_procedures: list[str] | None = None,
    schema_owners: Mapping[str, str] | None = None,
) -> dict[str, list[str]]:
    """Fail closed unless public relations exactly match the Django application inventory.

    ``pg_dump --schema=public`` would also capture views/functions/foreign tables;
    any unexpected executable or non-table public objects stop prepare.
    """
    classified = classify_source_schemas(schemas, schema_owners=schema_owners)
    if classified["other"]:
        raise BackupPrepareError(
            "Unexpected non-public schema present: "
            + ", ".join(classified["other"])
            + ". Assumed dump scope is public-only KPulla6 application objects; stop."
        )
    expected = set(expected_tables) if expected_tables is not None else expected_django_public_tables()
    actual = {t.strip() for t in public_tables if t and t.strip()}
    unknown = sorted(actual - expected)
    missing = sorted(expected - actual)
    if unknown:
        raise BackupPrepareError(
            "Unknown public tables not in Django application inventory: "
            + ", ".join(unknown)
            + ". Stop before dump."
        )
    if missing:
        raise BackupPrepareError(
            "Django application tables missing from public schema: "
            + ", ".join(missing)
            + ". Stop before dump."
        )
    # Sequences must belong to expected tables (name prefix heuristic + pg inventory caller).
    for seq in public_sequences:
        sname = (seq or "").strip()
        if not sname:
            continue
        tied = any(
            sname == f"{table}_id_seq" or sname.startswith(f"{table}_")
            for table in expected
        )
        if not tied:
            raise BackupPrepareError(
                f"Unexpected public sequence not tied to Django tables: {sname}. Stop before dump."
            )

    def _refuse(kind: str, names: list[str] | None) -> None:
        cleaned = sorted({n.strip() for n in (names or []) if n and n.strip()})
        if cleaned:
            raise BackupPrepareError(
                f"Unexpected public {kind} not admitted by Django app inventory: "
                + ", ".join(cleaned)
                + ". Stop before dump (schema=public would include them)."
            )

    _refuse("views", public_views)
    _refuse("materialized views", public_matviews)
    _refuse("foreign tables", public_foreign_tables)
    _refuse("functions", public_functions)
    _refuse("procedures", public_procedures)
    return classified


def assert_dump_archive_is_app_table_scope(dump_text: str) -> None:
    """Reject archives that include non-table public executable objects."""
    upper = dump_text.upper()
    forbidden = (
        "CREATE VIEW ",
        "CREATE MATERIALIZED VIEW ",
        "CREATE FUNCTION ",
        "CREATE PROCEDURE ",
        "CREATE FOREIGN TABLE ",
        "CREATE EXTENSION ",
    )
    for token in forbidden:
        if token in upper:
            raise BackupPrepareError(
                f"dump archive contains forbidden statement ({token.strip()}); "
                "refusing prepared status"
            )


def backup_role_grant_sql(backup_role: str) -> str:
    """SELECT-only grants for a dedicated backup identity (documented contract)."""
    if not _IDENT_RE.fullmatch(backup_role or ""):
        raise BackupPrepareError("backup role name must be a simple SQL identifier")
    quoted = f'"{backup_role}"'
    return f"""\
-- Read-only backup identity for prepare dumps (#125).
-- Replace the database name in CONNECT as needed. Does not grant
-- INSERT/UPDATE/DELETE, CREATE, or managed-schema access.
GRANT CONNECT ON DATABASE postgres TO {quoted};
GRANT USAGE ON SCHEMA public TO {quoted};
GRANT SELECT ON ALL TABLES IN SCHEMA public TO {quoted};
GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO {quoted};
ALTER DEFAULT PRIVILEGES IN SCHEMA public
  GRANT SELECT ON TABLES TO {quoted};
ALTER DEFAULT PRIVILEGES IN SCHEMA public
  GRANT SELECT ON SEQUENCES TO {quoted};
"""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def compare_prepare_evidence(source: Mapping[str, Any], verifier: Mapping[str, Any]) -> dict:
    """Compare source-snapshot vs verifier using scoped digests (no hard-coded symbols)."""
    required = (
        "migration_names",
        "table_row_counts",
        "table_row_digests",
        "cash_by_portfolio_currency",
        "fk_linked_transaction_pairs",
        "sequence_last_values",
        "portfolio_valuations",
        "valuation_as_of",
    )
    mismatches: list[str] = []
    for key in required:
        if key not in source or key not in verifier:
            mismatches.append(f"missing:{key}")
            continue
        if source[key] != verifier[key]:
            mismatches.append(key)
    if mismatches:
        raise BackupPrepareError(
            "verification mismatch between source snapshot and verifier: "
            + ", ".join(mismatches)
        )
    # Sparse/empty is allowed when both sides agree; do not invent totals.
    return {"ok": True, "compared_keys": list(required)}


def default_artifact_root(repo_root: Path) -> Path:
    return (repo_root / "backups" / "supabase-prepare").resolve()


def resolve_prepare_artifact_root(repo_root: Path, requested: str | None) -> Path:
    """Production artifacts stay under backups/supabase-prepare; reject traversal/symlinks."""
    base = default_artifact_root(repo_root)
    if not requested or not str(requested).strip():
        base.mkdir(parents=True, exist_ok=True)
        return base
    raw = Path(str(requested).strip()).expanduser()
    if raw.is_symlink():
        raise BackupPrepareError("artifact root must not be a symlink")
    try:
        resolved = raw.resolve(strict=False)
    except OSError as exc:
        raise BackupPrepareError("invalid artifact root path") from exc
    if resolved != base and not str(resolved).startswith(str(base) + os.sep):
        raise BackupPrepareError(
            "artifact root must resolve under backups/supabase-prepare "
            "(private ignored prepare root)"
        )
    if resolved.exists() and resolved.is_symlink():
        raise BackupPrepareError("artifact root must not be a symlink")
    resolved.mkdir(parents=True, exist_ok=True)
    return resolved


def create_prepare_artifact_dir(base: Path, *, stamp: str) -> Path:
    """Create a private prepare stamp directory (0700) under an already-validated root."""
    if not _STAMP_RE.fullmatch(stamp):
        raise BackupPrepareError(f"invalid prepare stamp: {stamp!r}")
    path = Path(base) / stamp
    if path.exists():
        raise BackupPrepareError("prepare artifact stamp directory already exists")
    path.mkdir(parents=False, exist_ok=False)
    os.chmod(path, stat.S_IRWXU)  # only the stamp dir we create
    return path


def redact_secrets(text: str, secrets: list[str]) -> str:
    out = text or ""
    for secret in secrets:
        if secret:
            out = out.replace(secret, "[REDACTED]")
    out = re.sub(r"(password\s*=\s*)(\S+)", r"\1[REDACTED]", out, flags=re.IGNORECASE)
    out = re.sub(r"(PGPASSWORD\s*=\s*)(\S+)", r"\1[REDACTED]", out, flags=re.IGNORECASE)
    return out


def _scrub_mapping(value: Any, secrets: list[str]) -> Any:
    if isinstance(value, dict):
        cleaned = {}
        for key, item in value.items():
            key_l = str(key).lower()
            if key_l in {"password", "pgpassword", "secret", "credentials"}:
                cleaned[key] = "[REDACTED]"
            else:
                cleaned[key] = _scrub_mapping(item, secrets)
        return cleaned
    if isinstance(value, list):
        return [_scrub_mapping(item, secrets) for item in value]
    if isinstance(value, str):
        return redact_secrets(value, secrets)
    return value


def write_prepare_manifest(
    artifact_dir: Path,
    payload: Mapping[str, Any],
    *,
    secrets: list[str],
) -> Path:
    """Write a credential-scrubbed manifest with mode 0600."""
    status = str(payload.get("status", ""))
    if status == PREPARED_STATUS:
        if payload.get("completed_backup_set") is not False:
            raise BackupPrepareError(
                "prepared status requires completed_backup_set=false"
            )
        if payload.get("ready_for_replace") is not False:
            raise BackupPrepareError(
                "prepared status requires ready_for_replace=false"
            )

    cleaned = _scrub_mapping(dict(payload), secrets)
    path = Path(artifact_dir) / "manifest.json"
    raw = json.dumps(cleaned, indent=2, sort_keys=True) + "\n"
    for secret in secrets:
        if secret and secret in raw:
            raise BackupPrepareError("refusing to write manifest containing secrets")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    fd = os.open(str(path), flags, mode=0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(raw)
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        raise
    os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    return path


def assert_prepare_versions_compatible(
    *,
    source_version: str,
    verifier_version: str,
    dump_client_version: str,
) -> dict:
    try:
        info = assert_pg_clients_compatible(
            source_version=source_version,
            destination_version=verifier_version,
            dump_client_version=dump_client_version,
        )
        # Same-major prepare admits only allowlisted majors (16 and 17).
        assert_supported_same_major(int(info["source_major"]))
        client_image = allowlisted_pg_client_image(int(info["source_major"]))
        return {**info, "client_image": client_image}
    except RehearsalSafetyError as exc:
        raise BackupPrepareError(str(exc)) from exc


def resolve_prepare_client_image(source_version: str) -> str:
    """Pick allowlisted dump/verifier image from the verified source server major."""
    try:
        major = parse_pg_major(source_version)
        return allowlisted_pg_client_image(major)
    except RehearsalSafetyError as exc:
        raise BackupPrepareError(str(exc)) from exc


def assert_dump_excludes_provider_schemas(dump_text: str) -> None:
    """Refuse archives that mention admitted/excluded provider schemas."""
    upper = dump_text.upper()
    # Exact CREATE SCHEMA / SET search_path style leaks.
    forbidden_markers = (
        "CREATE SCHEMA PGBOUNCER",
        "CREATE SCHEMA IF NOT EXISTS PGBOUNCER",
        "SCHEMA PGBOUNCER",
        "PGBOUNCER.",
        "SUPABASE_MANAGED_SENTINEL",
    )
    for marker in forbidden_markers:
        if marker in upper:
            raise BackupPrepareError(
                f"dump archive unexpectedly references provider schema marker "
                f"({marker.strip()}); refusing prepared status"
            )


def assert_destination_has_no_provider_schema(
    schemas: list[str],
    *,
    forbidden: frozenset[str] | None = None,
) -> None:
    """After restore, destination must not receive provider schemas."""
    banned = forbidden or frozenset(_ADMITTED_PROVIDER_SCHEMA_OWNERS)
    present = sorted(
        {
            (name or "").strip()
            for name in schemas
            if (name or "").strip() in banned
        }
    )
    if present:
        raise BackupPrepareError(
            "destination unexpectedly contains provider schema(s): "
            + ", ".join(present)
            + "; stop"
        )


def operator_message(exc: BaseException, *, secrets: list[str]) -> str:
    """Credential-safe, non-raw operator error (no tool dumps / row dumps)."""
    if isinstance(exc, BackupPrepareError):
        return redact_secrets(str(exc), secrets)
    return "prepare aborted (see private artifact manifest if present)"
