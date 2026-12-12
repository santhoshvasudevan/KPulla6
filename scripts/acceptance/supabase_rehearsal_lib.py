"""Pure helpers for #124 synthetic Supabase migration rehearsal.

No live database defaults: callers must pass positively identified targets.
Never prints passwords or connection strings.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


class RehearsalSafetyError(ValueError):
    """Refuse an unsafe or unverified rehearsal step."""


_MAJOR_RE = re.compile(r"^(\d+)")


def parse_pg_major(version_string: str) -> int:
    """Extract the PostgreSQL major version from ``SELECT version()`` or ``SHOW server_version``."""
    text = (version_string or "").strip()
    if not text:
        raise RehearsalSafetyError("empty PostgreSQL version string")
    # "PostgreSQL 16.6 ..." or bare "16.6"
    match = re.search(r"(?:PostgreSQL\s+)?(\d+)(?:\.\d+)*", text, flags=re.IGNORECASE)
    if not match:
        raise RehearsalSafetyError(f"unrecognized PostgreSQL version: {text!r}")
    return int(match.group(1))


def assert_pg_clients_compatible(
    *,
    source_version: str,
    destination_version: str,
    dump_client_version: str,
) -> dict:
    """Require matching major versions before dump/restore mutation.

    A newer dump client restoring into an older server, or mismatched
    source/destination majors, must stop before restore.
    """
    source_major = parse_pg_major(source_version)
    dest_major = parse_pg_major(destination_version)
    client_major = parse_pg_major(dump_client_version)
    if source_major != dest_major:
        raise RehearsalSafetyError(
            f"source/destination PostgreSQL major mismatch "
            f"({source_major} vs {dest_major}); stop before restore"
        )
    if client_major != source_major:
        raise RehearsalSafetyError(
            f"pg_dump/pg_restore client major {client_major} incompatible with "
            f"server major {source_major}; stop before restore"
        )
    return {
        "source_major": source_major,
        "destination_major": dest_major,
        "client_major": client_major,
    }


@dataclass(frozen=True)
class DisposableIdentity:
    """Positively identified disposable PostgreSQL target."""

    container_name: str
    database_name: str
    owner_user: str
    host: str
    port: str
    label: str

    def assert_owned(self, *, forbidden_container: str = "kpulla6_postgres") -> None:
        if not self.container_name.startswith("kpulla6_124_"):
            raise RehearsalSafetyError(
                f"{self.label}: container must be owned kpulla6_124_* "
                f"(got {self.container_name!r})"
            )
        if self.container_name == forbidden_container or forbidden_container in self.container_name:
            raise RehearsalSafetyError(
                f"{self.label}: refuses Compose maintenance container {forbidden_container!r}"
            )
        if self.host not in {"127.0.0.1", "localhost"}:
            raise RehearsalSafetyError(
                f"{self.label}: host must be loopback (got {self.host!r})"
            )
        if not self.database_name.startswith("kpulla6_124_"):
            raise RehearsalSafetyError(
                f"{self.label}: database name must be owned kpulla6_124_* "
                f"(got {self.database_name!r})"
            )
        if not self.owner_user.startswith("kpulla6_124_"):
            raise RehearsalSafetyError(
                f"{self.label}: owner user must be owned kpulla6_124_* "
                f"(got {self.owner_user!r})"
            )
        try:
            port_num = int(self.port)
        except ValueError as exc:
            raise RehearsalSafetyError(f"{self.label}: invalid port {self.port!r}") from exc
        if not (1 <= port_num <= 65535):
            raise RehearsalSafetyError(f"{self.label}: port out of range {self.port!r}")


# Bounded grant template for newly migrated application objects (runtime role).
# Does not grant CREATE, role admin, or access to managed schemas.
RUNTIME_GRANT_SQL_TEMPLATE = """\
-- Bounded post-migration grants for the Django runtime role only.
-- Replace :runtime_role with the dedicated runtime role name.
-- Do not grant Data API roles access to KPulla6 portfolio tables.
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO :runtime_role;
GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO :runtime_role;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO :runtime_role;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
  GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO :runtime_role;
"""


def runtime_grant_sql(runtime_role: str) -> str:
    """Return bounded GRANT SQL for a quoted runtime role identifier."""
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", runtime_role or ""):
        raise RehearsalSafetyError("runtime role name must be a simple SQL identifier")
    # Quote identifier safely for the documented template (no password material).
    quoted = f'"{runtime_role}"'
    return RUNTIME_GRANT_SQL_TEMPLATE.replace(":runtime_role", quoted)
