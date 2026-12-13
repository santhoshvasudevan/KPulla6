"""Pure helpers for #126 approved local-fallback replacement and three-set retention.

Never prints passwords or connection strings. Destination identity is Compose/local
(or narrowly owned harness kpulla6_126_*), never derived from KPULLA6_DB_TARGET or
cloud credentials. Does not write to Supabase.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import shlex
import stat
import subprocess
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Sequence

from supabase_backup_prepare_lib import (
    PREPARED_STATUS,
    BackupPrepareError,
    redact_secrets,
    sha256_file,
)
from supabase_rehearsal_lib import (
    RehearsalSafetyError,
    allowlisted_pg_client_image,
    assert_supported_same_major,
    parse_pg_major,
)

COMPLETED_STATUS = "completed_backup_set"
INCOMPLETE_STATUS = "incomplete_replacement"
RETENTION_LIMIT = 3
FORBIDDEN_COMPOSE_CONTAINER = "kpulla6_postgres"
HARNESS_PREFIX = "kpulla6_126_"
PGDATA_MOUNT_DESTINATION = "/var/lib/postgresql/data"
# Exact production volume classes (never substring-matched).
LEGACY_PG16_VOLUME = "kpulla6_postgres_data"
PG17_FALLBACK_VOLUME = "kpulla6_postgres17_data"
PRODUCTION_VOLUME_MAJOR = {
    LEGACY_PG16_VOLUME: 16,
    PG17_FALLBACK_VOLUME: 17,
}
_STAMP_RE = re.compile(r"^[0-9]{8}_[0-9]{6}$")
_APPROVAL_TOKEN_RE = re.compile(
    r"^REPLACE\s+(?P<db>[A-Za-z0-9_]+)\s+(?P<digest>[a-f0-9]{12})$"
)


class BackupReplaceError(ValueError):
    """Refuse an unsafe, incomplete, unapproved, or failed replacement step."""


_DJANGO_REFUSAL_MESSAGE = (
    "refusing replacement while a local Django manage.py runserver appears to "
    "be running (including make backend|dev and any other checkout/worktree), "
    "independent of database sessions, listen port, and KPULLA6_DB_TARGET; "
    "the Compose postgres volume is shared across KPulla6 worktrees — stop "
    "runservers with `make stop-backend` (or stop the process) before retrying; "
    "local database unchanged"
)


def list_host_process_arg_rows() -> list[tuple[int, str]]:
    """Return (pid, args) rows without reading process environments.

    Fail closed if the process table cannot be inspected. Callers must never
    print ``args`` (may contain paths/secrets) to operator logs.
    """
    attempts: list[Sequence[str]] = [
        ["ps", "-ax", "-o", "pid=,args="],
        ["ps", "-ax", "-o", "pid=", "-o", "command="],
        ["ps", "-ax", "-o", "pid=", "-o", "args="],
    ]
    last_err = "process table inspection unavailable"
    for cmd in attempts:
        try:
            run = subprocess.run(
                list(cmd),
                capture_output=True,
                text=True,
                check=False,
                timeout=15,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            last_err = str(exc.__class__.__name__)
            continue
        if run.returncode != 0:
            last_err = f"ps exit {run.returncode}"
            continue
        rows: list[tuple[int, str]] = []
        for line in (run.stdout or "").splitlines():
            text = line.strip()
            if not text:
                continue
            parts = text.split(None, 1)
            if len(parts) < 2:
                continue
            try:
                pid = int(parts[0])
            except ValueError:
                continue
            rows.append((pid, parts[1]))
        # Empty table on a live host is implausible; treat as inspection failure.
        if not rows:
            last_err = "empty process table"
            continue
        return rows
    raise BackupReplaceError(
        "unable to inspect host process table for local Django backends "
        f"({last_err}); refusing replacement; local database unchanged"
    )


def _tokenize_process_args(args: str) -> list[str]:
    try:
        return shlex.split(args, posix=True)
    except ValueError:
        return args.split()


def is_django_runserver_arg_line(args: str) -> bool:
    """True when argv looks like ``manage.py runserver`` (any port/path).

    Matches the real interpreter process, not a parent shell ``-c`` recipe that
    merely embeds the same words. Any checkout/worktree path still matches.
    """
    tokens = _tokenize_process_args(args)
    if not tokens:
        return False
    head = Path(tokens[0]).name.lower()
    if head in {"sh", "bash", "zsh", "dash", "fish"}:
        return False
    has_manage = any(
        tok == "manage.py" or tok.endswith("/manage.py") for tok in tokens
    )
    has_runserver = "runserver" in tokens
    return has_manage and has_runserver


def assert_no_running_kpulla6_django_backend(
    repo_root: Path | None = None,
    *,
    list_processes: Callable[[], list[tuple[int, str]]] | None = None,
    ignore_pids: set[int] | None = None,
) -> None:
    """Refuse while any visible ``manage.py runserver`` is running on this host.

    Local Compose Postgres is shared across KPulla6 worktrees/clones, so
    checkout-scoped classification is unsafe. This guard is intentionally
    conservative: any matching runserver refuses, regardless of cwd, port, or
    configured DB target. Independent of ``pg_stat_activity``. Does not read
    process environments, use cwd/lsof classification, or emit command lines.
    Fails closed if the process table cannot be inspected. Port-only heuristics
    are never an allow path. A backend that appears only after the committed
    ``ALLOW_CONNECTIONS`` fence is already blocked from new DB sessions by that
    fence. ``repo_root`` is accepted for call-site compatibility and ignored.
    """
    _ = repo_root
    ignored = set(ignore_pids or set())
    ignored.add(os.getpid())
    try:
        ignored.add(os.getppid())
    except OSError:
        pass
    list_fn = list_processes or list_host_process_arg_rows
    try:
        rows = list_fn()
    except BackupReplaceError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise BackupReplaceError(
            "unable to inspect host process table for local Django backends; "
            "refusing replacement; local database unchanged"
        ) from exc
    if not rows:
        raise BackupReplaceError(
            "unable to inspect host process table for local Django backends "
            "(empty); refusing replacement; local database unchanged"
        )

    for pid, args in rows:
        if pid in ignored:
            continue
        if is_django_runserver_arg_line(args):
            raise BackupReplaceError(_DJANGO_REFUSAL_MESSAGE)


def _loads_inspect_json(raw: str | Mapping[str, Any] | Sequence[Any] | None) -> Any:
    if raw is None or raw == "":
        return None
    if isinstance(raw, (dict, list)):
        return raw
    text = str(raw).strip()
    if not text or text == "null":
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise BackupReplaceError("destination PGDATA inspect JSON is invalid") from exc


def parse_production_pgdata_volume(
    *,
    mounts_json: str | Sequence[Mapping[str, Any]] | None,
    tmpfs_json: str | Mapping[str, Any] | None = None,
) -> tuple[str, str]:
    """Exact named volume at ``/var/lib/postgresql/data`` for production Compose.

    Refuses bind/tmpfs PGDATA, missing/ambiguous mounts, and unknown volume names.
    Volume identity is the exact Docker volume ``Name`` — never a substring search.
    """
    mounts = _loads_inspect_json(mounts_json)
    tmpfs = _loads_inspect_json(tmpfs_json)
    if isinstance(tmpfs, dict) and PGDATA_MOUNT_DESTINATION in tmpfs:
        raise BackupReplaceError(
            "production destination refuses tmpfs PGDATA; expected exact named volume"
        )
    if not isinstance(mounts, list):
        raise BackupReplaceError("production destination mounts inspect missing or invalid")

    pgdata_mounts: list[Mapping[str, Any]] = []
    for entry in mounts:
        if not isinstance(entry, Mapping):
            continue
        dest = str(entry.get("Destination") or entry.get("Target") or "").rstrip("/")
        if dest == PGDATA_MOUNT_DESTINATION.rstrip("/"):
            pgdata_mounts.append(entry)
    if not pgdata_mounts:
        raise BackupReplaceError(
            f"production destination missing named volume mount at {PGDATA_MOUNT_DESTINATION}"
        )
    if len(pgdata_mounts) > 1:
        raise BackupReplaceError(
            f"production destination has conflicting mounts at {PGDATA_MOUNT_DESTINATION}"
        )
    mount = pgdata_mounts[0]
    mtype = str(mount.get("Type") or "").strip().lower()
    if mtype == "bind":
        raise BackupReplaceError(
            "production destination refuses bind-mounted PGDATA; expected exact named volume"
        )
    if mtype == "tmpfs":
        raise BackupReplaceError(
            "production destination refuses tmpfs PGDATA; expected exact named volume"
        )
    if mtype and mtype != "volume":
        raise BackupReplaceError(
            f"production destination PGDATA mount type {mtype!r} is not a named volume"
        )
    name = str(mount.get("Name") or "").strip()
    if not name:
        # Some inspect shapes put the volume name under Source for named volumes.
        source = str(mount.get("Source") or "").strip()
        raise BackupReplaceError(
            "production destination PGDATA named volume Name missing "
            f"(source={source!r})"
        )
    if name not in PRODUCTION_VOLUME_MAJOR:
        raise BackupReplaceError(
            "production destination volume must be exactly "
            f"{LEGACY_PG16_VOLUME!r} (PG16) or {PG17_FALLBACK_VOLUME!r} (PG17); "
            f"got {name!r}"
        )
    # Refuse lookalike sibling mounts that embed the allowed name as a substring
    # elsewhere (exact Name already required above).
    return name, "named_volume"


def assert_production_volume_matches_major(
    *,
    volume_name: str,
    server_major: int,
) -> dict[str, int | str]:
    """Require socket/TCP-verified major to match the exact volume class."""
    expected = PRODUCTION_VOLUME_MAJOR.get(volume_name)
    if expected is None:
        raise BackupReplaceError(
            f"unknown production volume class {volume_name!r}; stop before replacement writes"
        )
    major = int(server_major)
    if major != expected:
        raise BackupReplaceError(
            f"production volume {volume_name!r} is PostgreSQL {expected} class but "
            f"verified server major is {major}; refuse PG16↔PG17 volume/engine mismatch "
            "before local dumps/writes"
        )
    return {"volume_name": volume_name, "expected_major": expected, "server_major": major}


@dataclass(frozen=True)
class LocalFallbackDestination:
    """Positively identified local Compose (or harness-owned) fallback destination."""

    container_id: str
    container_name: str
    database_name: str
    owner_user: str
    host: str
    port: str
    volume_name: str
    server_system_identifier: str
    database_oid: str
    compose_project: str = ""
    compose_service: str = ""
    harness_owned: bool = False
    pgdata_kind: str = ""  # "named_volume" | "tmpfs"

    def assert_safe(self) -> None:
        cid = (self.container_id or "").strip()
        if len(cid) < 12:
            raise BackupReplaceError("destination: missing captured container id")
        if self.host not in {"127.0.0.1", "localhost"}:
            raise BackupReplaceError(
                f"destination host must be loopback (got {self.host!r})"
            )
        try:
            port_num = int(self.port)
        except ValueError as exc:
            raise BackupReplaceError(f"destination: invalid port {self.port!r}") from exc
        if not (1 <= port_num <= 65535):
            raise BackupReplaceError(f"destination: port out of range {self.port!r}")
        if not self.database_name or not self.owner_user:
            raise BackupReplaceError("destination database/user identity incomplete")
        if not self.server_system_identifier:
            raise BackupReplaceError("destination server system_identifier missing")
        if not self.database_oid:
            raise BackupReplaceError("destination database OID missing")
        if not self.volume_name:
            raise BackupReplaceError("destination volume identity missing")
        if self.harness_owned:
            if not self.container_name.startswith(HARNESS_PREFIX):
                raise BackupReplaceError(
                    "harness destination container must be owned kpulla6_126_*"
                )
            if not self.database_name.startswith(HARNESS_PREFIX):
                raise BackupReplaceError(
                    "harness destination database must be owned kpulla6_126_*"
                )
            if not self.owner_user.startswith(HARNESS_PREFIX):
                raise BackupReplaceError(
                    "harness destination owner must be owned kpulla6_126_*"
                )
            if FORBIDDEN_COMPOSE_CONTAINER in self.container_name:
                raise BackupReplaceError(
                    "harness destination refuses Compose maintenance container"
                )
            if self.pgdata_kind != "tmpfs":
                raise BackupReplaceError(
                    "harness destination PGDATA must be tmpfs (got "
                    f"{self.pgdata_kind!r})"
                )
            if self.volume_name in PRODUCTION_VOLUME_MAJOR:
                raise BackupReplaceError(
                    "harness destination refuses production Compose volume names"
                )
            return
        # Production: must be the known Compose postgres container/service.
        if self.container_name != FORBIDDEN_COMPOSE_CONTAINER:
            raise BackupReplaceError(
                "production destination container must be kpulla6_postgres "
                f"(got {self.container_name!r})"
            )
        if self.compose_service != "postgres":
            raise BackupReplaceError(
                "production destination compose service must be exactly 'postgres' "
                f"(got {self.compose_service!r})"
            )
        if (
            self.volume_name not in PRODUCTION_VOLUME_MAJOR
            or self.pgdata_kind != "named_volume"
        ):
            raise BackupReplaceError(
                "production destination must use exact named volume "
                f"{LEGACY_PG16_VOLUME!r} (PG16) or {PG17_FALLBACK_VOLUME!r} (PG17); "
                f"got volume={self.volume_name!r} kind={self.pgdata_kind!r}"
            )


@dataclass(frozen=True)
class PreparedArtifact:
    """Verified #125 prepare artifact eligible for explicit replacement."""

    artifact_dir: Path
    relpath: str
    dump_path: Path
    dump_sha256: str
    manifest: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ApprovalChallenge:
    """Operator challenge bound to exact prepared archive + local backup + destination."""

    prepared_relpath: str
    dump_sha256: str
    local_backup_sha256: str
    destination_container_id: str
    destination_database: str
    destination_system_identifier: str
    pre_counts: Mapping[str, int]
    content_revision: str
    expected_response: str

    def public_lines(self) -> list[str]:
        return [
            "=== KPulla6 Supabase backup REPLACE approval ===",
            "This will replace the local Docker fallback database contents.",
            "Supabase is never written. App selector does not choose the destination.",
            f"prepared_artifact: {self.prepared_relpath}",
            f"prepared_dump_sha256: {self.dump_sha256}",
            f"local_pre_backup_sha256: {self.local_backup_sha256}",
            f"destination_container_id: {self.destination_container_id[:12]}",
            f"destination_database: {self.destination_database}",
            f"destination_system_identifier: {self.destination_system_identifier}",
            f"pre_counts: {json.dumps(dict(self.pre_counts), sort_keys=True)}",
            f"content_revision: {self.content_revision}",
            "Cutover uses one transactional schema rename swap (not ALTER DATABASE RENAME).",
            "Type exactly:",
            f"  {self.expected_response}",
            "Decline with empty input or Ctrl-C. Missing/stale approval leaves local unchanged.",
            "================================================",
        ]


def default_completed_artifact_root(repo_root: Path) -> Path:
    return (repo_root / "backups" / "supabase-completed").resolve()


def resolve_completed_artifact_root(repo_root: Path, requested: str | None = None) -> Path:
    """Completed sets stay under backups/supabase-completed; reject traversal/symlinks."""
    base = default_completed_artifact_root(repo_root)
    if not requested or not str(requested).strip():
        base.mkdir(parents=True, exist_ok=True)
        return base
    raw = Path(str(requested).strip()).expanduser()
    if raw.is_symlink():
        raise BackupReplaceError("completed artifact root must not be a symlink")
    try:
        resolved = raw.resolve(strict=False)
    except OSError as exc:
        raise BackupReplaceError("invalid completed artifact root path") from exc
    if resolved != base and not str(resolved).startswith(str(base) + os.sep):
        raise BackupReplaceError(
            "completed artifact root must resolve under backups/supabase-completed "
            "(private ignored completed-set root)"
        )
    if resolved.exists() and resolved.is_symlink():
        raise BackupReplaceError("completed artifact root must not be a symlink")
    resolved.mkdir(parents=True, exist_ok=True)
    return resolved


def create_completed_set_dir(base: Path, *, stamp: str) -> Path:
    if not _STAMP_RE.fullmatch(stamp):
        raise BackupReplaceError(f"invalid completed-set stamp: {stamp!r}")
    path = Path(base) / stamp
    if path.exists():
        raise BackupReplaceError("completed-set stamp directory already exists")
    path.mkdir(parents=False, exist_ok=False)
    os.chmod(path, stat.S_IRWXU)
    return path


def content_revision_fingerprint(
    *,
    table_row_counts: Mapping[str, int],
    table_row_digests: Mapping[str, str],
    sequence_last_values: Mapping[str, int | None],
) -> str:
    """Revision evidence that distinguishes same-count changed data."""
    payload = {
        "counts": {k: int(table_row_counts[k]) for k in sorted(table_row_counts)},
        "digests": {k: table_row_digests[k] for k in sorted(table_row_digests)},
        "sequences": {
            k: sequence_last_values[k] for k in sorted(sequence_last_values)
        },
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def build_approval_challenge(
    *,
    prepared: PreparedArtifact,
    local_backup_sha256: str,
    destination: LocalFallbackDestination,
    pre_counts: Mapping[str, int],
    content_revision: str,
) -> ApprovalChallenge:
    destination.assert_safe()
    if not local_backup_sha256 or len(local_backup_sha256) < 32:
        raise BackupReplaceError("local pre-backup digest missing before approval")
    if not content_revision:
        raise BackupReplaceError("content revision missing before approval")
    short = local_backup_sha256[:12]
    expected = f"REPLACE {destination.database_name} {short}"
    return ApprovalChallenge(
        prepared_relpath=prepared.relpath,
        dump_sha256=prepared.dump_sha256,
        local_backup_sha256=local_backup_sha256,
        destination_container_id=destination.container_id,
        destination_database=destination.database_name,
        destination_system_identifier=destination.server_system_identifier,
        pre_counts=dict(pre_counts),
        content_revision=content_revision,
        expected_response=expected,
    )


def verify_approval_response(challenge: ApprovalChallenge, response: str | None) -> None:
    text = (response or "").strip()
    if not text:
        raise BackupReplaceError(
            "replacement declined: empty approval; local database unchanged"
        )
    match = _APPROVAL_TOKEN_RE.fullmatch(text)
    if not match:
        raise BackupReplaceError(
            "replacement declined: approval token format invalid; local database unchanged"
        )
    if text != challenge.expected_response:
        raise BackupReplaceError(
            "replacement declined: approval token does not match this exact "
            "prepared archive, local backup digest, and destination; "
            "local database unchanged"
        )


def assert_prepared_matches_destination_major(
    prepared: PreparedArtifact,
    *,
    destination_version: str,
) -> dict[str, Any]:
    """Refuse prepared archive ↔ destination major mismatches before any writes.

    Same-major only (16→16 or 17→17). A PG17 prepare artifact must not replace a
    PG16 destination (and the reverse). Uses prepared ``compatibility`` metadata
    and the verified destination server version — not free-form overrides.
    """
    try:
        dest_major = assert_supported_same_major(parse_pg_major(destination_version))
    except RehearsalSafetyError as exc:
        raise BackupReplaceError(str(exc)) from exc
    compat = prepared.manifest.get("compatibility")
    if not isinstance(compat, dict) or not compat:
        raise BackupReplaceError(
            "prepared manifest missing compatibility majors; refuse before replacement writes"
        )
    for key in ("source_major", "destination_major", "client_major"):
        raw = compat.get(key)
        try:
            prepared_major = int(raw)
        except (TypeError, ValueError) as exc:
            raise BackupReplaceError(
                f"prepared manifest compatibility.{key} missing or invalid; "
                "refuse before replacement writes"
            ) from exc
        if prepared_major != dest_major:
            raise BackupReplaceError(
                f"prepared archive major {prepared_major} incompatible with "
                f"destination major {dest_major} ({key}); stop before replacement writes"
            )
    try:
        client_image = allowlisted_pg_client_image(dest_major)
    except RehearsalSafetyError as exc:
        raise BackupReplaceError(str(exc)) from exc
    stored_image = str(compat.get("client_image") or "").strip()
    if stored_image and stored_image != client_image:
        raise BackupReplaceError(
            f"prepared client_image {stored_image!r} does not match allowlisted "
            f"image {client_image!r} for destination major {dest_major}; stop"
        )
    return {
        "destination_major": dest_major,
        "client_image": client_image,
        "prepared_source_major": int(compat["source_major"]),
        "prepared_destination_major": int(compat["destination_major"]),
        "prepared_client_major": int(compat["client_major"]),
    }


def resolve_replace_client_image(destination_version: str) -> str:
    """Allowlisted client image for destination major (metadata / external checks)."""
    try:
        return allowlisted_pg_client_image(parse_pg_major(destination_version))
    except RehearsalSafetyError as exc:
        raise BackupReplaceError(str(exc)) from exc


def load_prepared_artifact(repo_root: Path, prepared_path: str | Path) -> PreparedArtifact:
    """Load a #125 prepare artifact; refuse incomplete/stale/symlink/wrong-root."""
    prepare_root = (repo_root / "backups" / "supabase-prepare").resolve()
    raw = Path(str(prepared_path)).expanduser()
    if raw.is_symlink():
        raise BackupReplaceError("prepared artifact path must not be a symlink")
    try:
        resolved = raw.resolve(strict=True)
    except OSError as exc:
        raise BackupReplaceError("prepared artifact path does not exist") from exc
    if resolved.is_symlink():
        raise BackupReplaceError("prepared artifact path must not be a symlink")
    if not resolved.is_dir():
        raise BackupReplaceError("prepared artifact must be a directory")
    if not str(resolved).startswith(str(prepare_root) + os.sep):
        raise BackupReplaceError(
            "prepared artifact must resolve under backups/supabase-prepare"
        )
    mode = stat.S_IMODE(resolved.stat().st_mode)
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise BackupReplaceError(
            "prepared artifact directory permissions are too open (expected private)"
        )
    if (resolved / "INCOMPLETE").exists():
        raise BackupReplaceError("prepared artifact is marked INCOMPLETE")
    manifest_path = resolved / "manifest.json"
    if not manifest_path.is_file() or manifest_path.is_symlink():
        raise BackupReplaceError("prepared artifact missing manifest.json")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise BackupReplaceError("prepared manifest is not valid JSON") from exc
    if manifest.get("status") != PREPARED_STATUS:
        raise BackupReplaceError(
            f"prepared artifact status must be {PREPARED_STATUS!r} "
            f"(got {manifest.get('status')!r})"
        )
    if manifest.get("completed_backup_set") is not False:
        raise BackupReplaceError("prepared artifact must not claim completed_backup_set")
    if manifest.get("ready_for_replace") is not False:
        # #125 leaves ready_for_replace false; #126 performs its own gates.
        raise BackupReplaceError(
            "prepared artifact ready_for_replace marker unexpected; refuse stale/hand-edited"
        )
    dump_path = resolved / "app_public.dump.sql"
    if not dump_path.is_file() or dump_path.is_symlink():
        raise BackupReplaceError("prepared dump archive missing or unsafe")
    dump_mode = stat.S_IMODE(dump_path.stat().st_mode)
    if dump_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise BackupReplaceError("prepared dump permissions are too open")
    digest = sha256_file(dump_path)
    expected = str(manifest.get("dump_sha256") or "").strip()
    if not expected or digest != expected:
        raise BackupReplaceError(
            "prepared dump digest mismatch versus manifest (stale or tampered)"
        )
    try:
        relpath = str(resolved.relative_to(repo_root.resolve()))
    except ValueError as exc:
        raise BackupReplaceError("prepared artifact escapes repository root") from exc
    return PreparedArtifact(
        artifact_dir=resolved,
        relpath=relpath,
        dump_path=dump_path,
        dump_sha256=digest,
        manifest=manifest,
    )


def assert_harness_cannot_target_production(
    *,
    harness_enabled: bool,
    destination: LocalFallbackDestination,
) -> None:
    """Harness mode may only target owned kpulla6_126_*; never Compose postgres."""
    if not harness_enabled:
        if destination.harness_owned:
            raise BackupReplaceError(
                "harness_owned destination requires KPULLA6_SUPABASE_REPLACE_HARNESS=1"
            )
        destination.assert_safe()
        return
    if not destination.harness_owned:
        raise BackupReplaceError(
            "harness mode refuses non-harness destinations "
            "(cannot target production Compose postgres)"
        )
    destination.assert_safe()
    if destination.container_name == FORBIDDEN_COMPOSE_CONTAINER:
        raise BackupReplaceError("harness mode refuses kpulla6_postgres")


def assert_no_app_selector_steering(environ: Mapping[str, str]) -> None:
    """Replacement destination never follows KPULLA6_DB_TARGET / cloud host."""
    # Presence of selector is fine; using it to choose destination is forbidden.
    # This helper documents the invariant for callers — destination resolution
    # must ignore these keys.
    _ = str(environ.get("KPULLA6_DB_TARGET", "")).strip()
    _ = str(environ.get("KPULLA6_SUPABASE_DB_HOST", "")).strip()
    _ = str(environ.get("DJANGO_TEST_USE_SQLITE", "")).strip()


def exclusive_lock_path(completed_root: Path) -> Path:
    """Shared prepare/replace lock lives beside completed sets (ignored backups/)."""
    return Path(completed_root) / ".backup_supabase.lock"


@contextmanager
def exclusive_backup_lock(completed_root: Path) -> Iterator[None]:
    """Exclusive flock for prepare/replace; clean failure if held."""
    lock_path = exclusive_lock_path(completed_root)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise BackupReplaceError(
                "another backup-supabase prepare/replace operation holds the "
                "exclusive lock; local database unchanged"
            ) from exc
        try:
            os.ftruncate(fd, 0)
            os.lseek(fd, 0, os.SEEK_SET)
            os.write(fd, f"{os.getpid()}\n".encode("utf-8"))
        except OSError:
            pass
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        try:
            os.close(fd)
        except OSError:
            pass


def list_completed_sets(completed_root: Path) -> list[dict[str, Any]]:
    """Return positively identified completed sets sorted by success_time ascending."""
    root = Path(completed_root)
    if not root.exists():
        return []
    found: list[dict[str, Any]] = []
    for child in sorted(root.iterdir()):
        if child.name.startswith("."):
            continue
        if child.is_symlink():
            continue
        if not child.is_dir():
            continue
        marker = child / "INCOMPLETE"
        if marker.exists():
            continue
        manifest_path = child / "manifest.json"
        if not manifest_path.is_file() or manifest_path.is_symlink():
            continue
        try:
            payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        if payload.get("status") != COMPLETED_STATUS:
            continue
        if payload.get("completed_backup_set") is not True:
            continue
        success_time = str(payload.get("success_time_utc") or "").strip()
        if not success_time:
            continue
        found.append(
            {
                "path": child,
                "stamp": child.name,
                "success_time_utc": success_time,
                "manifest": payload,
            }
        )
    found.sort(key=lambda item: (item["success_time_utc"], item["stamp"]))
    return found


def prune_completed_sets(
    completed_root: Path,
    *,
    keep: int = RETENTION_LIMIT,
) -> dict[str, Any]:
    """Prune only positively identified completed sets after a new success.

    Never deletes incomplete/prepared/last-good on error — callers must invoke
    this only after a verified completed publish.
    """
    if keep < 1:
        raise BackupReplaceError("retention keep must be >= 1")
    sets = list_completed_sets(completed_root)
    if len(sets) <= keep:
        return {
            "kept": [item["stamp"] for item in sets],
            "pruned": [],
            "errors": [],
        }
    to_prune = sets[: len(sets) - keep]
    kept = sets[len(sets) - keep :]
    pruned: list[str] = []
    errors: list[str] = []
    for item in to_prune:
        path: Path = item["path"]
        try:
            if path.is_symlink():
                errors.append(f"refused symlink prune: {item['stamp']}")
                continue
            # Positive identity: re-read status before delete.
            manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
            if manifest.get("status") != COMPLETED_STATUS:
                errors.append(f"refused non-completed prune: {item['stamp']}")
                continue
            # Remove directory contents carefully.
            for child in sorted(path.rglob("*"), reverse=True):
                if child.is_symlink():
                    errors.append(f"refused symlink child: {child}")
                    raise BackupReplaceError("symlink inside completed set")
                if child.is_file():
                    child.unlink()
                elif child.is_dir():
                    child.rmdir()
            path.rmdir()
            pruned.append(item["stamp"])
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{item['stamp']}: {exc}")
    return {
        "kept": [item["stamp"] for item in kept],
        "pruned": pruned,
        "errors": errors,
    }


def write_completed_manifest(
    set_dir: Path,
    payload: Mapping[str, Any],
    *,
    secrets: list[str],
) -> Path:
    status = str(payload.get("status", ""))
    if status == COMPLETED_STATUS:
        if payload.get("completed_backup_set") is not True:
            raise BackupReplaceError(
                "completed status requires completed_backup_set=true"
            )
        if not payload.get("success_time_utc"):
            raise BackupReplaceError("completed status requires success_time_utc")
        if not payload.get("cloud_dump_sha256") or not payload.get("local_pre_sha256"):
            raise BackupReplaceError(
                "completed set must record both cloud and local-pre digests"
            )
    cleaned = _scrub_mapping(dict(payload), secrets)
    path = Path(set_dir) / "manifest.json"
    raw = json.dumps(cleaned, indent=2, sort_keys=True) + "\n"
    for secret in secrets:
        if secret and secret in raw:
            raise BackupReplaceError("refusing to write completed manifest containing secrets")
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


def mark_incomplete(set_dir: Path, reason: str) -> Path:
    marker = Path(set_dir) / "INCOMPLETE"
    marker.write_text(f"{reason.rstrip()}\n", encoding="utf-8")
    os.chmod(marker, stat.S_IRUSR | stat.S_IWUSR)
    return marker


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


def operator_replace_message(exc: BaseException, *, secrets: list[str]) -> str:
    if isinstance(exc, (BackupReplaceError, BackupPrepareError)):
        return redact_secrets(str(exc), secrets)
    # Credential-safe: type + short message only (no traceback / tool dumps).
    brief = redact_secrets(str(exc).splitlines()[0][:200] if str(exc) else "", secrets)
    return (
        f"replace aborted ({type(exc).__name__}"
        + (f": {brief}" if brief else "")
        + "; see private completed-set marker if present)"
    )


def format_replace_banner(destination: LocalFallbackDestination, *, phase: str) -> str:
    destination.assert_safe()
    return "\n".join(
        [
            "=== KPulla6 Supabase backup REPLACE ===",
            f"phase: {phase}",
            "destination_source: compose_or_harness_local (not KPULLA6_DB_TARGET)",
            f"container: {destination.container_name}",
            f"container_id: {destination.container_id[:12]}",
            f"database: {destination.database_name}",
            f"user: {destination.owner_user}",
            f"host: {destination.host}",
            f"port: {destination.port}",
            f"volume: {destination.volume_name}",
            f"pgdata_kind: {destination.pgdata_kind}",
            f"system_identifier: {destination.server_system_identifier}",
            f"database_oid: {destination.database_oid}",
            f"harness_owned: {str(destination.harness_owned).lower()}",
            "cloud_writes: never",
            "=======================================",
        ]
    )


_COPY_FROM_STDIN_RE = re.compile(
    r"^COPY\s+.+\s+FROM\s+stdin\s*;?\s*$", re.IGNORECASE
)
_SAFE_REWRITE_PREFIXES = (
    "CREATE ",
    "ALTER ",
    "COMMENT ",
    "GRANT ",
    "REVOKE ",
    "DROP ",
    "SELECT pg_catalog.",
    "SELECT ",
    "INSERT ",
    "UPDATE ",
    "DELETE ",
    "TRUNCATE ",
    "COPY ",
    "SET ",
    "--",
)


def rewrite_public_dump_to_schema(dump_text: str, schema: str) -> str:
    """Safely rewrite pg_dump public object quals to an owned incoming schema.

    Never rewrites COPY ... FROM stdin payloads or single-quoted literals.
    Prefer staging via an owned temp DB + schema-rename dump when restoring;
    this parser is the fail-closed text path for expected dump statements only.
    """
    if not re.fullmatch(r"kpulla6_126_incoming_[0-9a-f]+", schema):
        raise BackupReplaceError(f"refusing unsafe incoming schema name: {schema!r}")
    out_lines: list[str] = []
    in_copy = False
    for line in dump_text.splitlines():
        stripped = line.strip()
        if in_copy:
            # Preserve COPY payload bytes/values exactly, including text with "public.".
            out_lines.append(line)
            if stripped == "\\.":
                in_copy = False
            continue
        if _COPY_FROM_STDIN_RE.match(stripped):
            out_lines.append(_rewrite_public_quals_outside_quotes(line, schema))
            in_copy = True
            continue
        if stripped.startswith("SET search_path"):
            out_lines.append(f"SET search_path = {schema}, pg_catalog;")
            continue
        if "public." not in line:
            out_lines.append(line)
            continue
        if stripped and not any(
            stripped.startswith(prefix) for prefix in _SAFE_REWRITE_PREFIXES
        ):
            raise BackupReplaceError(
                "refusing dump rewrite of unrecognized statement containing public."
            )
        out_lines.append(_rewrite_public_quals_outside_quotes(line, schema))
    if in_copy:
        raise BackupReplaceError("dump ended inside COPY payload without terminator")
    return "\n".join(out_lines) + "\n"


def _rewrite_public_quals_outside_quotes(line: str, schema: str) -> str:
    """Rewrite public.<ident> only outside single-quoted SQL string literals."""
    out: list[str] = []
    i = 0
    in_quote = False
    while i < len(line):
        ch = line[i]
        if in_quote:
            out.append(ch)
            if ch == "'" and i + 1 < len(line) and line[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            if ch == "'":
                in_quote = False
            i += 1
            continue
        if ch == "'":
            in_quote = True
            out.append(ch)
            i += 1
            continue
        if line.startswith("public.", i):
            prev_ok = i == 0 or line[i - 1] in " \t(,=\""
            rest = line[i + len("public.") :]
            name_m = re.match(r"[A-Za-z_][A-Za-z0-9_]*", rest)
            if prev_ok and name_m:
                out.append(f"{schema}.{name_m.group(0)}")
                i += len("public.") + len(name_m.group(0))
                continue
            raise BackupReplaceError(
                "refusing dump rewrite of unrecognized public. token"
            )
        out.append(ch)
        i += 1
    return "".join(out)


def write_recovery_journal(
    set_dir: Path,
    payload: Mapping[str, Any],
    *,
    secrets: list[str],
) -> Path:
    """Durable private recovery journal for interrupted/failed cutover (fsynced)."""
    path = Path(set_dir) / "recovery_journal.json"
    cleaned = dict(payload)
    raw = json.dumps(cleaned, indent=2, sort_keys=True) + "\n"
    for secret in secrets:
        if secret and secret in raw:
            raise BackupReplaceError("refusing to write recovery journal containing secrets")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    fd = os.open(str(path), flags, mode=0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(raw)
        handle.flush()
        os.fsync(handle.fileno())
    os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    # Also fsync the directory entry on POSIX when possible.
    try:
        dir_fd = os.open(str(Path(set_dir)), os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except OSError:
        pass
    return path
