"""Pure helpers for #124 synthetic Supabase migration rehearsal.

No live database defaults: callers must pass positively identified targets.
Never prints passwords or connection strings.

#125/#126 prepare/replace keep same-major only via ``assert_pg_clients_compatible``
(default). Forward 16→17 is an explicit **initial-migration-only** opt-in used by
the disposable #127 rehearsal path — not a generic upgrade override.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Precise forward path for initial migration rehearsal only (not reverse, not other majors).
INITIAL_MIGRATION_FORWARD_MAJORS = (16, 17)

# Same-major prepare/replace (#125/#126/#127 recovery) admit only these majors.
# Client images are allowlisted — never free-form operator overrides.
SUPPORTED_SAME_MAJORS = frozenset({16, 17})
ALLOWED_SAME_MAJOR_CLIENT_IMAGES = {
    16: "postgres:16",
    17: "postgres:17",
}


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


def assert_supported_same_major(major: int) -> int:
    """Refuse unsupported majors before any same-major dump/restore client selection."""
    if major not in SUPPORTED_SAME_MAJORS:
        raise RehearsalSafetyError(
            f"unsupported PostgreSQL major {major} for same-major prepare/replace; "
            f"supported majors: {sorted(SUPPORTED_SAME_MAJORS)}; stop"
        )
    return major


def allowlisted_pg_client_image(server_major: int) -> str:
    """Choose the allowlisted client image from a verified server major.

    Free-form image overrides are rejected; only the map keyed by supported
    majors is admitted (16→postgres:16, 17→postgres:17).
    """
    major = assert_supported_same_major(int(server_major))
    image = ALLOWED_SAME_MAJOR_CLIENT_IMAGES.get(major)
    if not image:
        raise RehearsalSafetyError(
            f"no allowlisted client image for PostgreSQL major {major}; stop"
        )
    return image


def assert_pg_clients_compatible(
    *,
    source_version: str,
    destination_version: str,
    dump_client_version: str,
    restore_client_version: str | None = None,
    allow_initial_migration_forward: bool = False,
) -> dict:
    """Require compatible majors before dump/restore mutation.

    Default (``allow_initial_migration_forward=False``): source, destination, and
    dump client majors must match. Optional restore client must match too.
    This is the gate used by #124 same-major rehearsal and #125/#126 prepare/replace.

    Initial-migration-only forward path (``allow_initial_migration_forward=True``):
    precisely source 16 → destination 17 with **both** ``pg_dump`` and
    ``pg_restore``/restore-client majors at 17. Reverse (17→16), other cross-major
    pairs, and wrong client majors are refused. Not a generic allow-any-upgrade.
    """
    source_major = parse_pg_major(source_version)
    dest_major = parse_pg_major(destination_version)
    dump_major = parse_pg_major(dump_client_version)
    restore_major = (
        parse_pg_major(restore_client_version) if restore_client_version is not None else None
    )

    if source_major == dest_major:
        if dump_major != source_major:
            raise RehearsalSafetyError(
                f"pg_dump/pg_restore client major {dump_major} incompatible with "
                f"server major {source_major}; stop before restore"
            )
        if restore_major is not None and restore_major != source_major:
            raise RehearsalSafetyError(
                f"restore client major {restore_major} incompatible with "
                f"server major {source_major}; stop before restore"
            )
        info = {
            "source_major": source_major,
            "destination_major": dest_major,
            "client_major": dump_major,
        }
        if restore_major is not None:
            info["restore_client_major"] = restore_major
        return info

    if not allow_initial_migration_forward:
        raise RehearsalSafetyError(
            f"source/destination PostgreSQL major mismatch "
            f"({source_major} vs {dest_major}); stop before restore"
        )

    expected_source, expected_dest = INITIAL_MIGRATION_FORWARD_MAJORS
    if (source_major, dest_major) != (expected_source, expected_dest):
        raise RehearsalSafetyError(
            f"initial migration forward allows only "
            f"{expected_source}→{expected_dest}; "
            f"got {source_major}→{dest_major}; stop before restore"
        )
    if restore_client_version is None:
        raise RehearsalSafetyError(
            "initial migration forward requires restore client version "
            "(pg_restore major must be verified); stop before restore"
        )
    if dump_major != expected_dest or restore_major != expected_dest:
        raise RehearsalSafetyError(
            f"initial migration {expected_source}→{expected_dest} requires "
            f"pg_dump and pg_restore major {expected_dest}; "
            f"got dump={dump_major} restore={restore_major}; stop before restore"
        )
    return {
        "source_major": source_major,
        "destination_major": dest_major,
        "client_major": dump_major,
        "dump_client_major": dump_major,
        "restore_client_major": restore_major,
        "initial_migration_forward": True,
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
    owned_prefix: str = "kpulla6_124_"

    def assert_owned(self, *, forbidden_container: str = "kpulla6_postgres") -> None:
        prefix = self.owned_prefix
        if not prefix.startswith("kpulla6_") or not prefix.endswith("_"):
            raise RehearsalSafetyError(
                f"{self.label}: owned_prefix must look like kpulla6_<ticket>_ "
                f"(got {prefix!r})"
            )
        if not self.container_name.startswith(prefix):
            raise RehearsalSafetyError(
                f"{self.label}: container must be owned {prefix}* "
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
        if not self.database_name.startswith(prefix):
            raise RehearsalSafetyError(
                f"{self.label}: database name must be owned {prefix}* "
                f"(got {self.database_name!r})"
            )
        if not self.owner_user.startswith(prefix):
            raise RehearsalSafetyError(
                f"{self.label}: owner user must be owned {prefix}* "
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
