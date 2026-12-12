"""Pure helpers for #125 Supabase recovery-backup prepare (verify only).

Never prints passwords or connection strings. Callers must pass positively
identified targets. Does not replace the local fallback or publish a completed
backup set — that belongs to #126.
"""

from __future__ import annotations

import json
import os
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from supabase_rehearsal_lib import RehearsalSafetyError, assert_pg_clients_compatible

# Distinct from a completed retention set (#126).
PREPARED_STATUS = "prepared_not_completed_set"

# Provider / managed schemas that must never be dumped into the local fallback path.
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

_SAFE_SYSTEM_SCHEMAS = frozenset(
    {
        "public",
        "pg_catalog",
        "information_schema",
        "pg_toast",
        "pg_temp_1",
        "pg_toast_temp_1",
    }
)

_PROVIDER_PUBLIC_TABLE_RE = re.compile(
    r"^(supabase_|storage_|realtime_|auth\.|net\.|_realtime)",
    re.IGNORECASE,
)

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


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

    def as_connect_kwargs(self) -> dict:
        kwargs = {
            "dbname": self.name,
            "user": self.user,
            "password": self.password,
            "host": self.host,
            "port": self.port,
        }
        if self.options:
            # psycopg3 accepts sslmode etc. as connect kwargs via conninfo;
            # callers build conninfo from options explicitly.
            kwargs["sslmode"] = self.options.get("sslmode")
            kwargs["sslrootcert"] = self.options.get("sslrootcert")
            kwargs["gssencmode"] = self.options.get("gssencmode")
        return {k: v for k, v in kwargs.items() if v is not None}


@dataclass(frozen=True)
class DisposableVerifierIdentity:
    """Positively identified disposable verifier owned by this prepare invocation."""

    container_name: str
    database_name: str
    owner_user: str
    host: str
    port: str
    label: str

    def assert_owned(self, *, forbidden_container: str = "kpulla6_postgres") -> None:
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
    return text


def _validate_ssl_root_cert(path_text: str) -> str:
    path = Path(path_text).expanduser()
    try:
        if not path.is_file() or path.is_dir():
            raise BackupPrepareError(
                "Invalid Supabase SSL root certificate: path must be a readable normal file. "
                "No automatic fallback to local."
            )
        if not os.access(path, os.R_OK):
            raise BackupPrepareError(
                "Invalid Supabase SSL root certificate: path must be a readable normal file. "
                "No automatic fallback to local."
            )
    except OSError as exc:
        raise BackupPrepareError(
            "Invalid Supabase SSL root certificate: path must be a readable normal file. "
            "No automatic fallback to local."
        ) from exc
    return str(path)


def resolve_supabase_backup_source(environ: Mapping[str, str] | None = None) -> SupabaseBackupSource:
    """Resolve Supabase dump source independently of KPULLA6_DB_TARGET / SQLite.

    Always requires ``KPULLA6_SUPABASE_*`` (verify-full CA). Never infers the
    remote source from the application selector. Optional
    ``KPULLA6_SUPABASE_BACKUP_DB_USER`` / ``_PASSWORD`` select a dedicated
    read-only backup role (recommended).
    """
    env = environ if environ is not None else {}
    # Intentionally ignore KPULLA6_DB_TARGET and DJANGO_TEST_USE_SQLITE.
    values = _require_supabase_fields(env)
    sslmode_override = str(env.get("KPULLA6_SUPABASE_SSLMODE", "")).strip().lower()
    if sslmode_override and sslmode_override != "verify-full":
        raise BackupPrepareError(
            "Supabase backup connections require sslmode verify-full; "
            "insecure override is rejected. No automatic fallback to local."
        )
    cert = _validate_ssl_root_cert(values["KPULLA6_SUPABASE_SSL_ROOT_CERT"])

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

    return SupabaseBackupSource(
        mode="supabase_backup",
        name=_validate_discrete("name", values["KPULLA6_SUPABASE_DB_NAME"]),
        user=user,
        password=password,
        host=_validate_discrete("host", values["KPULLA6_SUPABASE_DB_HOST"]),
        port=_validate_discrete("port", values["KPULLA6_SUPABASE_DB_PORT"]),
        options={
            "sslmode": "verify-full",
            "sslrootcert": cert,
            "gssencmode": "disable",
        },
        read_only_role=read_only_role,
    )


def format_backup_source_banner(source: SupabaseBackupSource) -> str:
    """Credential-safe banner for the prepare source (never password/URL)."""
    lines = [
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
        "=======================================",
    ]
    return "\n".join(lines)


def classify_source_schemas(schemas: list[str]) -> dict[str, list[str]]:
    """Partition schemas into dumpable public vs excluded provider/other."""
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
        if name in _PROVIDER_SCHEMAS or name.startswith("supabase_"):
            excluded_provider.append(name)
            continue
        other.append(name)
    return {
        "public": public,
        "excluded_provider": sorted(set(excluded_provider)),
        "other": sorted(set(other)),
    }


def assert_public_schema_is_app_only(
    *,
    public_tables: list[str],
    schemas: list[str],
) -> dict[str, list[str]]:
    """Fail closed when provider objects sit in ``public`` (the dump scope).

    Provider-managed schemas may exist on Supabase; they are classified as
    excluded and must never be dumped. Unexpected non-public/non-provider
    schemas also stop prepare so we do not silently expand dump scope.
    """
    classified = classify_source_schemas(schemas)
    if classified["other"]:
        raise BackupPrepareError(
            "Unexpected non-public schema present: "
            + ", ".join(classified["other"])
            + ". Assumed dump scope is public-only KPulla6 application objects; stop."
        )
    for table in public_tables:
        tname = (table or "").strip()
        if not tname:
            continue
        if _PROVIDER_PUBLIC_TABLE_RE.search(tname) or tname.lower().startswith("supabase_"):
            raise BackupPrepareError(
                f"Unexpected provider/managed public table: {tname}. "
                "Stop before dump instead of blindly including it."
            )
    return classified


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


def compare_prepare_evidence(source: Mapping[str, Any], verifier: Mapping[str, Any]) -> dict:
    """Compare source-snapshot vs verifier beyond row counts alone."""
    required = (
        "transaction_count",
        "cash_ledger_count",
        "migration_names",
        "cash_eur",
        "current_value",
        "fk_buy_settlement_txn_id",
        "transactions_seq_last",
        "aapl_price",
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
    # Counts alone are insufficient — require relationship/oracle fields present.
    if source.get("fk_buy_settlement_txn_id") is None:
        raise BackupPrepareError("verification missing relationship evidence")
    if source.get("current_value") is None or source.get("cash_eur") is None:
        raise BackupPrepareError("verification missing portfolio/cash oracle evidence")
    return {"ok": True, "compared_keys": list(required)}


def create_prepare_artifact_dir(base: Path, *, stamp: str) -> Path:
    """Create a private prepare artifact directory (0700)."""
    if not re.fullmatch(r"[0-9]{8}_[0-9]{6}", stamp):
        raise BackupPrepareError(f"invalid prepare stamp: {stamp!r}")
    path = Path(base) / stamp
    path.mkdir(parents=True, exist_ok=False)
    os.chmod(path, stat.S_IRWXU)  # 0700
    return path


def redact_secrets(text: str, secrets: list[str]) -> str:
    """Remove known secrets and common password assignments from text."""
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
    # Ensure secrets did not sneak into JSON.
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
    os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)  # 0600
    return path


def assert_prepare_versions_compatible(
    *,
    source_version: str,
    verifier_version: str,
    dump_client_version: str,
) -> dict:
    """Reuse #124 major-version gate before dump/restore writes."""
    try:
        return assert_pg_clients_compatible(
            source_version=source_version,
            destination_version=verifier_version,
            dump_client_version=dump_client_version,
        )
    except RehearsalSafetyError as exc:
        raise BackupPrepareError(str(exc)) from exc
