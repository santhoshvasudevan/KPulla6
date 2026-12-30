#!/usr/bin/env python3
"""Fail-closed Stable launcher for the dedicated approved-main worktree (#187).

Runs from the primary checkout. Starts only the verified existing PostgreSQL 17
container, never provisions Compose resources, and never applies migrations.
Checkout, ambient routing, and structural identity are verified before any
Docker start or SQL.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import signal
import socket
import ssl
import subprocess
import sys
import time
from pathlib import Path

import psycopg

PRIMARY_ROOT = Path(__file__).resolve().parents[1]
STABLE_ROOT = PRIMARY_ROOT.parent / "KPulla6-stable"
PRIMARY_PYTHON = PRIMARY_ROOT / "backend" / ".venv" / "bin" / "python3"
STABLE_PYTHON = STABLE_ROOT / "backend" / ".venv" / "bin" / "python3"
RUNTIME_DIR = PRIMARY_ROOT / "tmp" / "stable"
LAUNCHER_PATH = PRIMARY_ROOT / "scripts" / "stable_launch.py"

APPROVED_COMMIT = "255a4c62fb702e49edf2f39713d37bdb51123fd6"
CONTAINER_NAME = "kpulla6_postgres"
VOLUME_NAME = "kpulla6_postgres17_data"
DB_NAME = "portfolio_insight_kpulla6"
DB_HOST = "127.0.0.1"
DB_PORT = "5432"
APPROVED_GOOGLE_CALLBACK = "http://localhost:8000/accounts/google/login/callback/"
PRIMARY_DOTENV = PRIMARY_ROOT / ".env"
PRIMARY_BACKEND = PRIMARY_ROOT / "backend"
IRELAND_SUPABASE_HOST = "db.kaixdstiwauzkvbwtbga.supabase.co"
_GOOGLE_OAUTH_KEYS = (
    "GOOGLE_CLIENT_ID",
    "GOOGLE_CLIENT_SECRET",
    "GOOGLE_OAUTH_CALLBACK_URL",
)
_SUPABASE_RUNTIME_KEYS = (
    "KPULLA6_SUPABASE_DB_NAME",
    "KPULLA6_SUPABASE_DB_USER",
    "KPULLA6_SUPABASE_DB_PASSWORD",
    "KPULLA6_SUPABASE_DB_HOST",
    "KPULLA6_SUPABASE_DB_PORT",
    "KPULLA6_SUPABASE_SSL_ROOT_CERT",
)
_SUPABASE_OPTIONAL_KEYS = ("KPULLA6_SUPABASE_SSLMODE",)
_STABLE_TARGETS = frozenset({"local", "supabase"})
BACKEND_PORT = 8000
FRONTEND_PORT = 5173
OWNER = "kpulla6-187-stable"

_LIBPQ_AMBIENT_KEYS = (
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

_DOCKER_HOST = ""
_CHILDREN: list[subprocess.Popen] = []
_CHILD_STARTS: dict[int, str] = {}
_STARTED_CONTAINER_ID = ""
_CONTAINER_WAS_RUNNING = False
_LEASE_FD: int | None = None


class StableDecision:
    def __init__(self, allowed: bool, reason: str):
        self.allowed = allowed
        self.reason = reason

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, StableDecision):
            return NotImplemented
        return self.allowed == other.allowed and self.reason == other.reason


class StableRefused(Exception):
    """Safe refusal with no secret or engine detail."""


def compare_migration_history(
    disk: list[tuple[str, str]], applied: list[tuple[str, str]]
) -> tuple[list[str], list[str]]:
    disk_set = {f"{app}.{name}" for app, name in disk}
    applied_set = {f"{app}.{name}" for app, name in applied}
    pending = sorted(disk_set - applied_set)
    unknown = sorted(applied_set - disk_set)
    return pending, unknown


def ambient_pg_routing(environ: dict[str, str] | None = None) -> str:
    env = environ if environ is not None else os.environ
    for key in _LIBPQ_AMBIENT_KEYS:
        if str(env.get(key) or "").strip():
            return key
    for key, value in env.items():
        if key.startswith("PG") and str(value or "").strip():
            return key
    return ""


def evaluate_stable_supabase(probe: dict) -> StableDecision:
    host = str(probe.get("supabase_host") or "").strip().lower()
    if host != IRELAND_SUPABASE_HOST:
        return StableDecision(False, "refused: Stable Supabase host is not the approved Ireland endpoint")
    if str(probe.get("supabase_sslmode") or "").strip().lower() != "verify-full":
        return StableDecision(False, "refused: Stable Supabase TLS must use verify-full")
    if not probe.get("supabase_cert_validated"):
        return StableDecision(False, "refused: Stable Supabase certificate is not validated")
    if not probe.get("sql_authenticated"):
        return StableDecision(False, "refused: Stable database identity is unverified")
    pending = list(probe.get("migrations_pending") or [])
    unknown = list(probe.get("migrations_unknown") or [])
    if pending:
        return StableDecision(False, "refused: pending migrations on the approved release")
    if unknown:
        return StableDecision(False, "refused: unknown or newer migration history")
    return StableDecision(True, "verified")


def evaluate_stable_launch(probe: dict) -> StableDecision:
    if not probe.get("invoked_from_primary"):
        return StableDecision(False, "refused: launch from the primary checkout")
    if str(probe.get("stable_path") or "") != str(probe.get("expected_stable_path") or ""):
        return StableDecision(False, "refused: designated Stable worktree is required")
    if str(probe.get("git_branch") or "") != "main":
        return StableDecision(False, "refused: Stable branch must be main")
    if str(probe.get("git_head") or "") != str(probe.get("approved_commit") or ""):
        return StableDecision(False, "refused: Stable commit pin mismatch")
    if probe.get("git_dirty_tracked"):
        return StableDecision(False, "refused: Stable checkout is not clean")
    if not probe.get("git_common_dir_matches"):
        return StableDecision(False, "refused: Stable worktree Git metadata mismatch")
    if probe.get("stable_root_dotenv"):
        return StableDecision(False, "refused: Stable root dotenv is not allowed")
    if probe.get("compose_up_requested"):
        return StableDecision(False, "refused: compose provisioning is not allowed")
    if str(probe.get("ambient_database_url") or "").strip():
        return StableDecision(False, "refused: ambient DATABASE_URL misrouting")
    ambient_target = str(probe.get("ambient_db_target") or "").strip().lower()
    selected_target = str(probe.get("selected_db_target") or "").strip().lower()
    if ambient_target and (not selected_target or ambient_target != selected_target):
        return StableDecision(False, "refused: ambient database target misrouting")
    if selected_target and selected_target not in _STABLE_TARGETS:
        return StableDecision(False, "refused: Stable database target is invalid")
    if str(probe.get("ambient_pghost") or "").strip() or str(probe.get("ambient_pg_routing") or "").strip():
        return StableDecision(False, "refused: ambient PGHOST misrouting")
    settings_module = str(probe.get("django_settings_module") or "config.settings").strip()
    if settings_module and settings_module != "config.settings":
        return StableDecision(False, "refused: unexpected Django settings module")
    if probe.get("require_free_ports", True):
        if probe.get("backend_port_in_use"):
            return StableDecision(False, "refused: backend port 8000 is occupied")
        if probe.get("frontend_port_in_use"):
            return StableDecision(False, "refused: frontend port 5173 is occupied")
    if selected_target == "supabase":
        return evaluate_stable_supabase(probe)
    if not str(probe.get("container_name") or "") or not str(probe.get("container_id") or ""):
        return StableDecision(False, "refused: Stable database container is missing")
    if str(probe.get("container_name") or "") != CONTAINER_NAME:
        return StableDecision(False, "refused: Stable database container identity is wrong")
    image = str(probe.get("container_image") or "")
    if not image.startswith("postgres:17"):
        return StableDecision(False, "refused: Stable database image is not PostgreSQL 17")
    if str(probe.get("volume_type") or "volume") != "volume":
        return StableDecision(False, "refused: Stable database volume identity is wrong")
    if str(probe.get("volume_name") or "") != VOLUME_NAME:
        return StableDecision(False, "refused: Stable database volume identity is wrong")
    inspect_name = str(probe.get("volume_inspect_name") or probe.get("volume_name") or "")
    if inspect_name and inspect_name != VOLUME_NAME:
        return StableDecision(False, "refused: Stable database volume identity is wrong")
    if str(probe.get("published_port") or "") != DB_PORT:
        return StableDecision(False, "refused: Stable database port identity is wrong")
    if probe.get("extra_mapped_ports"):
        return StableDecision(False, "refused: Stable database has unexpected mapped ports")
    configured_name = str(probe.get("configured_db_name") or "")
    if configured_name and configured_name != DB_NAME:
        return StableDecision(False, "refused: Stable database identity is wrong")
    configured_user = str(probe.get("configured_db_user") or "")
    if "configured_db_user" in probe and not configured_user:
        return StableDecision(False, "refused: Stable database user is missing")
    if not probe.get("sql_authenticated"):
        return StableDecision(False, "refused: Stable database identity is unverified")
    if str(probe.get("sql_database") or "") != DB_NAME:
        return StableDecision(False, "refused: Stable database identity is wrong")
    sql_user = str(probe.get("sql_user") or "")
    if configured_user and sql_user != configured_user:
        return StableDecision(False, "refused: Stable database role identity is wrong")
    version = str(probe.get("server_version") or "")
    if not version.startswith("17"):
        return StableDecision(False, "refused: server version is not PostgreSQL 17")
    pending = list(probe.get("migrations_pending") or [])
    unknown = list(probe.get("migrations_unknown") or [])
    if pending:
        return StableDecision(False, "refused: pending migrations on the approved release")
    if unknown:
        return StableDecision(False, "refused: unknown or newer migration history")
    return StableDecision(True, "verified")


def build_stable_child_env(
    base: dict[str, str],
    *,
    db_name: str,
    db_user: str,
    db_password: str,
) -> dict[str, str]:
    child = {
        "PATH": base.get("PATH", ""),
        "HOME": base.get("HOME", ""),
        "KPULLA6_DB_TARGET": "local",
        "KPULLA6_LOCAL_DB_NAME": db_name,
        "KPULLA6_LOCAL_DB_USER": db_user,
        "KPULLA6_LOCAL_DB_PASSWORD": db_password,
        "KPULLA6_LOCAL_DB_HOST": DB_HOST,
        "KPULLA6_LOCAL_DB_PORT": DB_PORT,
        "DJANGO_SETTINGS_MODULE": "config.settings",
        "PYTHON_DOTENV_DISABLED": "1",
    }
    lang = base.get("LANG")
    if lang:
        child["LANG"] = lang
    return child


def resolve_primary_cert_path(path_text: str, *, primary_root: Path | None = None) -> str:
    root = Path(primary_root) if primary_root is not None else PRIMARY_ROOT
    raw = str(path_text or "").strip()
    if not raw:
        raise StableRefused("refused: Stable Supabase certificate path is missing")
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = (root / path).resolve()
    else:
        path = path.resolve()
    return str(path)


def validate_supabase_certificate(path_text: str) -> str:
    path = Path(path_text)
    try:
        if path.is_symlink() or not path.is_file():
            raise StableRefused("refused: Stable Supabase certificate is not a readable file")
        context = ssl.create_default_context()
        context.load_verify_locations(cafile=str(path))
    except StableRefused:
        raise
    except Exception:
        raise StableRefused("refused: Stable Supabase certificate is not validated") from None
    return str(path)


def _read_primary_dotenv(path: Path | None = None) -> dict[str, str]:
    target = Path(path) if path is not None else PRIMARY_DOTENV
    if target.is_symlink() or not target.is_file():
        raise StableRefused("refused: primary database target is missing")
    from dotenv import dotenv_values

    raw = dotenv_values(str(target), interpolate=False)
    return {str(key): "" if value is None else str(value) for key, value in raw.items()}


def load_stable_db_target(
    path: Path | None = None,
    *,
    ambient_target: str | None = None,
) -> dict[str, str]:
    values = _read_primary_dotenv(path)
    selected = str(values.get("KPULLA6_DB_TARGET") or "").strip().lower()
    if not selected:
        raise StableRefused("refused: primary database target is missing")
    if selected not in _STABLE_TARGETS:
        raise StableRefused("refused: primary database target is invalid")
    ambient = (
        str(ambient_target).strip().lower()
        if ambient_target is not None
        else str(os.environ.get("KPULLA6_DB_TARGET") or "").strip().lower()
    )
    if ambient and ambient != selected:
        raise StableRefused("refused: ambient database target conflicts with primary .env")
    loaded = {"KPULLA6_DB_TARGET": selected}
    _refuse_mismatched_ssl_settings(loaded)
    if selected == "supabase":
        for key in _SUPABASE_RUNTIME_KEYS:
            loaded[key] = str(values.get(key) or "").strip()
        sslmode = str(values.get("KPULLA6_SUPABASE_SSLMODE") or "").strip()
        if sslmode:
            loaded["KPULLA6_SUPABASE_SSLMODE"] = sslmode
        cert = resolve_primary_cert_path(loaded.get("KPULLA6_SUPABASE_SSL_ROOT_CERT", ""))
        loaded["KPULLA6_SUPABASE_SSL_ROOT_CERT"] = validate_supabase_certificate(cert)
    return loaded


def _refuse_mismatched_ssl_settings(loaded: dict[str, str]) -> None:
    selected = str(loaded.get("KPULLA6_DB_TARGET") or "").strip().lower()
    ambient_ssl = str(os.environ.get("KPULLA6_SUPABASE_SSLMODE") or "").strip().lower()
    dotenv_ssl = str(loaded.get("KPULLA6_SUPABASE_SSLMODE") or "").strip().lower()
    if selected != "supabase":
        if ambient_ssl:
            raise StableRefused("refused: ambient SSL settings do not match the selected database target")
        return
    expected = dotenv_ssl or "verify-full"
    if expected != "verify-full":
        raise StableRefused("refused: Stable Supabase TLS must use verify-full")
    if ambient_ssl and ambient_ssl != expected:
        raise StableRefused("refused: ambient SSL settings do not match the selected database target")


def resolve_stable_database_target(loaded: dict[str, str]):
    backend = str(PRIMARY_BACKEND)
    if backend not in sys.path:
        sys.path.insert(0, backend)
    from config.db_target import DatabaseTargetError, resolve_database_target

    try:
        target = resolve_database_target(loaded)
    except DatabaseTargetError:
        raise StableRefused("refused: Stable database target configuration is incomplete") from None
    if target.mode == "supabase":
        host = str(target.host or "").strip().lower()
        if host != IRELAND_SUPABASE_HOST:
            raise StableRefused(
                "refused: Stable Supabase host is not the approved Ireland endpoint"
            )
        if str(target.options.get("sslmode") or "") != "verify-full":
            raise StableRefused("refused: Stable Supabase TLS must use verify-full")
    return target


def build_stable_supabase_child_env(base: dict[str, str], loaded: dict[str, str]) -> dict[str, str]:
    child = {
        "PATH": base.get("PATH", ""),
        "HOME": base.get("HOME", ""),
        "KPULLA6_DB_TARGET": "supabase",
        "DJANGO_SETTINGS_MODULE": "config.settings",
        "PYTHON_DOTENV_DISABLED": "1",
    }
    for key in _SUPABASE_RUNTIME_KEYS:
        child[key] = str(loaded.get(key) or "")
    sslmode = str(loaded.get("KPULLA6_SUPABASE_SSLMODE") or "").strip()
    if sslmode:
        child["KPULLA6_SUPABASE_SSLMODE"] = sslmode
    lang = base.get("LANG")
    if lang:
        child["LANG"] = lang
    return child


def build_stable_frontend_env(base: dict[str, str]) -> dict[str, str]:
    child = {
        "PATH": base.get("PATH", ""),
        "HOME": base.get("HOME", ""),
        "VITE_API_BASE_URL": "",
        "PYTHON_DOTENV_DISABLED": "1",
    }
    lang = base.get("LANG")
    if lang:
        child["LANG"] = lang
    return child


def _unusable_google_value(value: str) -> bool:
    text = str(value or "").strip()
    if not text:
        return True
    if "$" in text:
        return True
    lowered = text.lower()
    return lowered.startswith("your-") or "placeholder" in lowered or lowered in {
        "changeme",
        "change-me",
        "xxx",
    }


def load_stable_google_oauth(path: Path | None = None) -> dict[str, str | bool]:
    status: dict[str, str | bool] = {
        "enabled": False,
        "reason": "google oauth disabled: credentials are not configured",
        "GOOGLE_CLIENT_ID": "",
        "GOOGLE_CLIENT_SECRET": "",
        "GOOGLE_OAUTH_CALLBACK_URL": "",
    }
    target = Path(path) if path is not None else PRIMARY_DOTENV
    if target.is_symlink() or not target.is_file():
        return status
    from dotenv import dotenv_values

    raw = dotenv_values(str(target), interpolate=False)
    client_id = str(raw.get("GOOGLE_CLIENT_ID") or "").strip()
    secret = str(raw.get("GOOGLE_CLIENT_SECRET") or "").strip()
    callback = str(raw.get("GOOGLE_OAUTH_CALLBACK_URL") or "").strip()
    if not client_id and not secret:
        return status
    if _unusable_google_value(client_id) or _unusable_google_value(secret):
        status["reason"] = "google oauth disabled: credentials are incomplete or unusable"
        return status
    if not callback:
        callback = APPROVED_GOOGLE_CALLBACK
    if callback != APPROVED_GOOGLE_CALLBACK:
        status["reason"] = "google oauth disabled: callback is not the approved localhost URL"
        return status
    status.update(
        {
            "enabled": True,
            "reason": "google oauth enabled",
            "GOOGLE_CLIENT_ID": client_id,
            "GOOGLE_CLIENT_SECRET": secret,
            "GOOGLE_OAUTH_CALLBACK_URL": callback,
        }
    )
    return status


def apply_stable_google_oauth(child: dict[str, str], oauth: dict[str, str | bool]) -> dict[str, str]:
    updated = dict(child)
    for key in _GOOGLE_OAUTH_KEYS:
        updated.pop(key, None)
    if not oauth.get("enabled"):
        return updated
    updated["GOOGLE_CLIENT_ID"] = str(oauth.get("GOOGLE_CLIENT_ID") or "")
    updated["GOOGLE_CLIENT_SECRET"] = str(oauth.get("GOOGLE_CLIENT_SECRET") or "")
    updated["GOOGLE_OAUTH_CALLBACK_URL"] = str(
        oauth.get("GOOGLE_OAUTH_CALLBACK_URL") or APPROVED_GOOGLE_CALLBACK
    )
    return updated


def print_google_oauth_status(oauth: dict[str, str | bool]) -> None:
    if oauth.get("enabled"):
        print("google oauth: enabled", flush=True)
        print(f"google oauth callback: {APPROVED_GOOGLE_CALLBACK}", flush=True)
        return
    print("google oauth: disabled", flush=True)
    print(f"google oauth note: {oauth.get('reason')}", flush=True)
    print(
        "google oauth remediation: set a complete approved pair and localhost callback in the primary .env, then restart Stable",
        flush=True,
    )


def disk_migration_env(base: dict[str, str] | None = None) -> dict[str, str]:
    source = base or {}
    child = {
        "PATH": source.get("PATH", os.environ.get("PATH", "")),
        "HOME": source.get("HOME", os.environ.get("HOME", "")),
        "DJANGO_SETTINGS_MODULE": "config.settings",
        "DJANGO_TEST_USE_SQLITE": "1",
        "PYTHON_DOTENV_DISABLED": "1",
    }
    lang = source.get("LANG") or os.environ.get("LANG")
    if lang:
        child["LANG"] = lang
    return child


def refuse(message: str) -> int:
    print(f"ERROR: {message}", file=sys.stderr, flush=True)
    return 2


def port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((DB_HOST, port))
        except OSError:
            return True
    return False


def _run(args: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None):
    return subprocess.run(
        args,
        cwd=str(cwd or PRIMARY_ROOT),
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )


def _base_docker_env() -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", ""),
    }
    if _DOCKER_HOST:
        env["DOCKER_HOST"] = _DOCKER_HOST
    return env


def require_local_docker() -> str:
    global _DOCKER_HOST
    ambient = os.environ.get("DOCKER_HOST", "").strip()
    if ambient and not ambient.startswith("unix://"):
        raise StableRefused("Stable docker engine is not a local unix socket")
    result = _run(
        ["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"],
        env={"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "")},
    )
    endpoint = (result.stdout or "").strip()
    if result.returncode != 0 or not endpoint.startswith("unix://"):
        raise StableRefused("Stable docker engine is not a local unix socket")
    if ambient and ambient != endpoint:
        raise StableRefused("Stable docker engine does not match the local context")
    _DOCKER_HOST = endpoint
    return endpoint


def _inspect_missing(result) -> bool:
    text = f"{result.stdout or ''}\n{result.stderr or ''}".lower()
    return "no such object" in text or "no such container" in text or "no such volume" in text


def _inspect_json(args: list[str], missing_ok: bool = False) -> dict:
    result = _run(args, env=_base_docker_env())
    if result.returncode != 0:
        if missing_ok and _inspect_missing(result):
            return {}
        raise StableRefused("Stable docker inspect failed")
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError:
        raise StableRefused("Stable docker inspect failed") from None
    if isinstance(payload, list):
        if not payload:
            if missing_ok:
                return {}
            raise StableRefused("Stable docker inspect failed")
        return payload[0]
    if isinstance(payload, dict) and payload:
        return payload
    raise StableRefused("Stable docker inspect failed")


def _data_mount(inspect: dict) -> dict:
    for mount in inspect.get("Mounts") or []:
        if mount.get("Destination") == "/var/lib/postgresql/data":
            return mount
    return {}


def _data_volume(inspect: dict) -> str:
    mount = _data_mount(inspect)
    if str(mount.get("Type") or "") == "volume":
        return str(mount.get("Name") or "")
    return ""


def _binding_pairs(entries) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for item in entries or []:
        pairs.append((str(item.get("HostIp") or ""), str(item.get("HostPort") or "")))
    return pairs


def _configured_port(inspect: dict) -> str:
    bindings = (((inspect.get("HostConfig") or {}).get("PortBindings") or {}).get("5432/tcp")) or []
    pairs = _binding_pairs(bindings)
    if not pairs:
        return ""
    ports = {port for _host, port in pairs}
    if ports != {DB_PORT}:
        return ""
    return DB_PORT


def _extra_mapped_ports(inspect: dict) -> bool:
    configured = (inspect.get("HostConfig") or {}).get("PortBindings") or {}
    for key, entries in configured.items():
        if key != "5432/tcp" and entries:
            return True
    live = (inspect.get("NetworkSettings") or {}).get("Ports") or {}
    for key, entries in live.items():
        if key != "5432/tcp" and entries:
            return True
    return False


def _live_publication_ok(inspect: dict) -> bool:
    live = (((inspect.get("NetworkSettings") or {}).get("Ports") or {}).get("5432/tcp")) or []
    pairs = _binding_pairs(live)
    if not pairs:
        return False
    return all(port == DB_PORT for _host, port in pairs)


def _container_env_map(inspect: dict) -> dict[str, str]:
    values: dict[str, str] = {}
    for item in (inspect.get("Config") or {}).get("Env") or []:
        if "=" not in str(item):
            continue
        key, value = str(item).split("=", 1)
        values[key] = value
    return values


def _git(args: list[str], cwd: Path) -> str:
    result = _run(["git", *args], cwd=cwd)
    if result.returncode != 0:
        raise StableRefused("Stable Git identity could not be verified")
    return (result.stdout or "").strip()


def collect_disk_migrations(python: Path, child: dict[str, str] | None = None) -> list[tuple[str, str]]:
    helper = (
        "import os, django\n"
        "os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')\n"
        "django.setup()\n"
        "from django.db.migrations.loader import MigrationLoader\n"
        "loader = MigrationLoader(None, ignore_no_migrations=True)\n"
        "for app, name in sorted(loader.disk_migrations):\n"
        "    print(f'{app}.{name}')\n"
    )
    env = child if child is not None else disk_migration_env()
    if str(env.get("DJANGO_TEST_USE_SQLITE") or "") != "1":
        env = disk_migration_env(env)
    result = _run([str(python), "-c", helper], cwd=STABLE_ROOT / "backend", env=env)
    if result.returncode != 0:
        raise StableRefused("Stable Django migration graph could not be read")
    found: list[tuple[str, str]] = []
    for line in (result.stdout or "").splitlines():
        if "." not in line:
            continue
        app, name = line.split(".", 1)
        found.append((app, name))
    return found


def _sanitize_libpq_env() -> dict[str, str]:
    saved = {key: os.environ[key] for key in list(os.environ) if key.startswith("PG")}
    for key in list(saved):
        os.environ.pop(key, None)
    return saved


def _restore_libpq_env(saved: dict[str, str]) -> None:
    for key in [key for key in list(os.environ) if key.startswith("PG")]:
        os.environ.pop(key, None)
    os.environ.update(saved)


def read_only_supabase_probe(
    *,
    db_name: str,
    db_user: str,
    db_password: str,
    host: str,
    port: str,
    sslrootcert: str,
) -> dict:
    last_error = None
    database = ""
    user = ""
    version = ""
    applied: list[tuple[str, str]] = []
    saved = _sanitize_libpq_env()
    try:
        try:
            with psycopg.connect(
                host=host,
                port=int(port),
                dbname=db_name,
                user=db_user,
                password=db_password,
                connect_timeout=5,
                sslmode="verify-full",
                sslrootcert=sslrootcert,
                gssencmode="disable",
            ) as conn:
                conn.read_only = True
                with conn.cursor() as cur:
                    cur.execute("BEGIN READ ONLY")
                    cur.execute(
                        "SELECT current_database(), current_user, pg_catalog.current_setting('server_version')"
                    )
                    database, user, version = cur.fetchone()
                    cur.execute("SELECT app, name FROM django_migrations ORDER BY app, name")
                    applied = [(str(app), str(name)) for app, name in cur.fetchall()]
                    cur.execute("ROLLBACK")
        except Exception:
            last_error = True
    finally:
        _restore_libpq_env(saved)
    if last_error is not None:
        raise StableRefused("Stable Supabase identity is unverified") from None
    if str(database) != db_name or str(user) != db_user:
        raise StableRefused("Stable database identity is wrong")
    return {
        "sql_authenticated": True,
        "sql_database": str(database),
        "sql_user": str(user),
        "server_version": str(version),
        "applied": applied,
    }


def read_only_database_probe(db_user: str, db_password: str, db_name: str = DB_NAME) -> dict:
    if db_name != DB_NAME:
        raise StableRefused("Stable database identity is wrong")
    last_error = None
    database = ""
    user = ""
    version = ""
    applied: list[tuple[str, str]] = []
    saved = _sanitize_libpq_env()
    try:
        for _ in range(20):
            try:
                with psycopg.connect(
                    host=DB_HOST,
                    hostaddr=DB_HOST,
                    port=int(DB_PORT),
                    dbname=DB_NAME,
                    user=db_user,
                    password=db_password,
                    connect_timeout=5,
                    sslmode="disable",
                ) as conn:
                    conn.read_only = True
                    with conn.cursor() as cur:
                        cur.execute("BEGIN READ ONLY")
                        cur.execute(
                            "SELECT current_database(), current_user, pg_catalog.current_setting('server_version')"
                        )
                        database, user, version = cur.fetchone()
                        cur.execute("SELECT app, name FROM django_migrations ORDER BY app, name")
                        applied = [(str(app), str(name)) for app, name in cur.fetchall()]
                        cur.execute("ROLLBACK")
                last_error = None
                break
            except Exception as exc:
                last_error = exc
                time.sleep(0.3)
    finally:
        _restore_libpq_env(saved)
    if last_error is not None:
        raise StableRefused("Stable database identity is unverified") from None
    if str(database) != DB_NAME or str(user) != db_user:
        raise StableRefused("Stable database identity is wrong")
    return {
        "sql_authenticated": True,
        "sql_database": str(database),
        "sql_user": str(user),
        "server_version": str(version),
        "applied": applied,
    }


def docker_start_container(container_id: str) -> None:
    result = _run(["docker", "start", container_id], env=_base_docker_env())
    if result.returncode != 0:
        raise StableRefused("verified Stable database container could not be started")


def wait_container_ready(container_id: str) -> None:
    deadline = time.time() + 30
    while time.time() < deadline:
        inspect = _inspect_json(["docker", "inspect", container_id])
        if (inspect.get("State") or {}).get("Running"):
            ready = _run(
                ["docker", "exec", container_id, "pg_isready", "-d", DB_NAME],
                env=_base_docker_env(),
            )
            if ready.returncode == 0:
                return
        time.sleep(0.3)
    raise StableRefused("verified Stable database container did not become ready")


def assert_configured_role_exists(container_id: str, db_user: str) -> None:
    result = _run(
        [
            "docker",
            "exec",
            container_id,
            "psql",
            "-U",
            db_user,
            "-d",
            DB_NAME,
            "-tAc",
            "SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = current_user",
        ],
        env=_base_docker_env(),
    )
    if result.returncode != 0 or (result.stdout or "").strip() != "1":
        raise StableRefused("Stable database user is missing")


def start_verified_container(container_id: str) -> None:
    docker_start_container(container_id)
    wait_container_ready(container_id)


def stop_verified_container(container_id: str) -> None:
    inspect = _inspect_json(["docker", "inspect", container_id], missing_ok=True)
    if not inspect:
        return
    if str(inspect.get("Id") or "") != container_id:
        raise StableRefused("Stable database stop refused: target is unverified")
    if str(inspect.get("Name") or "").lstrip("/") != CONTAINER_NAME:
        raise StableRefused("Stable database stop refused: target is unverified")
    if _data_volume(inspect) != VOLUME_NAME:
        raise StableRefused("Stable database stop refused: target is unverified")
    result = _run(["docker", "stop", container_id], env=_base_docker_env())
    if result.returncode != 0:
        raise StableRefused("verified Stable database container could not be stopped")


def _stable_root_dotenv_present() -> bool:
    return (STABLE_ROOT / ".env").exists() or (STABLE_ROOT / "backend" / ".env").exists()


def _checkout_probe() -> dict:
    if not STABLE_ROOT.is_dir():
        raise StableRefused("designated Stable worktree is missing")
    invoked_from_primary = Path.cwd().resolve() in {
        PRIMARY_ROOT.resolve(),
        (PRIMARY_ROOT / "backend").resolve(),
    }
    stable_head = _git(["rev-parse", "HEAD"], STABLE_ROOT)
    stable_branch = _git(["branch", "--show-current"], STABLE_ROOT)
    dirty = bool(_git(["status", "--porcelain", "--untracked-files=no"], STABLE_ROOT))
    primary_common = _git(["rev-parse", "--path-format=absolute", "--git-common-dir"], PRIMARY_ROOT)
    stable_common = _git(["rev-parse", "--path-format=absolute", "--git-common-dir"], STABLE_ROOT)
    return {
        "stable_path": str(STABLE_ROOT.resolve()),
        "expected_stable_path": str((PRIMARY_ROOT.parent / "KPulla6-stable").resolve()),
        "invoked_from_primary": invoked_from_primary,
        "git_head": stable_head,
        "approved_commit": APPROVED_COMMIT,
        "git_branch": stable_branch,
        "git_dirty_tracked": dirty,
        "git_common_dir_matches": primary_common == stable_common,
        "stable_root_dotenv": _stable_root_dotenv_present(),
        "ambient_database_url": os.environ.get("DATABASE_URL", ""),
        "ambient_db_target": os.environ.get("KPULLA6_DB_TARGET", ""),
        "selected_db_target": "",
        "ambient_pghost": os.environ.get("PGHOST", ""),
        "ambient_pg_routing": ambient_pg_routing(),
        "django_settings_module": os.environ.get("DJANGO_SETTINGS_MODULE", "config.settings"),
        "compose_up_requested": False,
    }


def _refuse_if_needed(probe: dict) -> None:
    decision = evaluate_stable_launch(probe)
    if not decision.allowed:
        raise StableRefused(decision.reason)


def _structural_probe(container: dict, volume: dict) -> dict:
    mount = _data_mount(container) if container else {}
    env_map = _container_env_map(container) if container else {}
    return {
        "container_name": str(container.get("Name") or "").lstrip("/") if container else "",
        "container_id": str(container.get("Id") or ""),
        "container_image": str((container.get("Config") or {}).get("Image") or ""),
        "volume_type": str(mount.get("Type") or ""),
        "volume_name": _data_volume(container) if container else "",
        "volume_inspect_name": str(volume.get("Name") or ""),
        "published_port": _configured_port(container) if container else "",
        "extra_mapped_ports": _extra_mapped_ports(container) if container else False,
        "configured_db_name": env_map.get("POSTGRES_DB", ""),
        "configured_db_user": env_map.get("POSTGRES_USER", ""),
        "sql_authenticated": False,
        "sql_database": "",
        "sql_user": "",
        "server_version": "",
        "migrations_pending": [],
        "migrations_unknown": [],
    }


def _require_structure(probe: dict) -> None:
    partial = dict(probe)
    partial["sql_authenticated"] = True
    partial["sql_database"] = DB_NAME
    partial["sql_user"] = str(probe.get("configured_db_user") or "pending")
    partial["server_version"] = "17"
    partial["configured_db_user"] = str(probe.get("configured_db_user") or "")
    if not str(probe.get("configured_db_name") or ""):
        raise StableRefused("refused: Stable database identity is wrong")
    if str(probe.get("configured_db_name") or "") != DB_NAME:
        raise StableRefused("refused: Stable database identity is wrong")
    if not str(probe.get("configured_db_user") or ""):
        raise StableRefused("refused: Stable database user is missing")
    if str(probe.get("volume_inspect_name") or "") != VOLUME_NAME:
        raise StableRefused("refused: Stable database volume identity is wrong")
    _refuse_if_needed(partial)


def _collect_supabase_probe(probe: dict, loaded: dict[str, str]) -> tuple[dict, dict[str, str]]:
    target = resolve_stable_database_target(loaded)
    probe.update(
        {
            "selected_db_target": "supabase",
            "supabase_host": target.host,
            "supabase_port": target.port,
            "supabase_sslmode": str(target.options.get("sslmode") or ""),
            "supabase_cert_validated": True,
        }
    )
    checkout_gate = dict(probe)
    checkout_gate.update(
        {
            "sql_authenticated": True,
            "migrations_pending": [],
            "migrations_unknown": [],
        }
    )
    _refuse_if_needed(checkout_gate)
    sql = read_only_supabase_probe(
        db_name=target.name,
        db_user=target.user,
        db_password=target.password,
        host=target.host,
        port=target.port,
        sslrootcert=str(target.options.get("sslrootcert") or ""),
    )
    if not STABLE_PYTHON.exists():
        raise StableRefused("Stable backend environment is missing")
    disk = collect_disk_migrations(STABLE_PYTHON)
    pending, unknown = compare_migration_history(disk, sql["applied"])
    probe.update(
        {
            "sql_authenticated": bool(sql["sql_authenticated"]),
            "sql_database": sql["sql_database"],
            "sql_user": sql["sql_user"],
            "server_version": sql["server_version"],
            "migrations_pending": pending,
            "migrations_unknown": unknown,
        }
    )
    child = build_stable_supabase_child_env(
        {
            "PATH": os.environ.get("PATH", ""),
            "HOME": os.environ.get("HOME", ""),
            "LANG": os.environ.get("LANG", ""),
        },
        loaded,
    )
    child_ssl = str(child.get("KPULLA6_SUPABASE_SSLMODE") or "verify-full").strip().lower()
    if child.get("KPULLA6_DB_TARGET") != probe.get("selected_db_target"):
        raise StableRefused("refused: Stable runtime target does not match preflight")
    if child_ssl != str(probe.get("supabase_sslmode") or "").strip().lower():
        raise StableRefused("refused: Stable runtime SSL settings do not match preflight")
    return probe, child


def collect_probe(*, require_free_ports: bool, start_container: bool) -> tuple[dict, dict[str, str]]:
    global _STARTED_CONTAINER_ID, _CONTAINER_WAS_RUNNING
    probe = _checkout_probe()
    probe["require_free_ports"] = require_free_ports
    probe["backend_port_in_use"] = port_in_use(BACKEND_PORT) if require_free_ports else False
    probe["frontend_port_in_use"] = port_in_use(FRONTEND_PORT) if require_free_ports else False
    loaded = load_stable_db_target()
    probe["selected_db_target"] = loaded["KPULLA6_DB_TARGET"]
    _refuse_mismatched_ssl_settings(loaded)
    checkout_gate = dict(probe)
    checkout_gate.update(
        {
            "container_name": CONTAINER_NAME,
            "container_id": "pending",
            "container_image": "postgres:17",
            "volume_name": VOLUME_NAME,
            "volume_type": "volume",
            "volume_inspect_name": VOLUME_NAME,
            "published_port": DB_PORT,
            "extra_mapped_ports": False,
            "configured_db_name": DB_NAME,
            "configured_db_user": "pending",
            "sql_authenticated": True,
            "sql_database": DB_NAME,
            "sql_user": "pending",
            "server_version": "17",
            "migrations_pending": [],
            "migrations_unknown": [],
            "supabase_host": IRELAND_SUPABASE_HOST,
            "supabase_sslmode": "verify-full",
            "supabase_cert_validated": True,
        }
    )
    _refuse_if_needed(checkout_gate)

    if loaded["KPULLA6_DB_TARGET"] == "supabase":
        return _collect_supabase_probe(probe, loaded)

    require_local_docker()
    container = _inspect_json(["docker", "inspect", CONTAINER_NAME], missing_ok=True)
    volume = _inspect_json(["docker", "volume", "inspect", VOLUME_NAME], missing_ok=True)
    probe.update(_structural_probe(container, volume))
    _require_structure(probe)

    container_id = str(probe.get("container_id") or "")
    running = bool((container.get("State") or {}).get("Running"))
    _CONTAINER_WAS_RUNNING = running
    if not running and port_in_use(int(DB_PORT)):
        raise StableRefused("refused: database port 5432 is occupied")
    if container_id and not running and start_container:
        docker_start_container(container_id)
        _STARTED_CONTAINER_ID = container_id
        wait_container_ready(container_id)
        container = _inspect_json(["docker", "inspect", container_id])
        volume = _inspect_json(["docker", "volume", "inspect", VOLUME_NAME], missing_ok=True)
        probe.update(_structural_probe(container, volume))
        _require_structure(probe)
        running = bool((container.get("State") or {}).get("Running"))

    if not running:
        raise StableRefused("refused: Stable database identity is unverified")
    container = _inspect_json(["docker", "inspect", container_id])
    volume = _inspect_json(["docker", "volume", "inspect", VOLUME_NAME], missing_ok=True)
    probe.update(_structural_probe(container, volume))
    _require_structure(probe)
    if str(container.get("Id") or "") != container_id:
        raise StableRefused("refused: Stable database container identity is wrong")
    if not _live_publication_ok(container):
        raise StableRefused("refused: Stable database port identity is wrong")

    env_map = _container_env_map(container)
    db_name = env_map.get("POSTGRES_DB", "")
    db_user = env_map.get("POSTGRES_USER", "")
    db_password = env_map.get("POSTGRES_PASSWORD", "")
    if db_name != DB_NAME or not db_user or not db_password:
        raise StableRefused("refused: Stable database identity is unverified")
    assert_configured_role_exists(container_id, db_user)
    sql = read_only_database_probe(db_user, db_password, db_name)
    if not STABLE_PYTHON.exists():
        raise StableRefused("Stable backend environment is missing")
    disk = collect_disk_migrations(STABLE_PYTHON)
    pending, unknown = compare_migration_history(disk, sql["applied"])
    probe.update(
        {
            "sql_authenticated": bool(sql["sql_authenticated"]),
            "sql_database": sql["sql_database"],
            "sql_user": sql["sql_user"],
            "server_version": sql["server_version"],
            "migrations_pending": pending,
            "migrations_unknown": unknown,
            "backend_port_in_use": port_in_use(BACKEND_PORT) if require_free_ports else False,
            "frontend_port_in_use": port_in_use(FRONTEND_PORT) if require_free_ports else False,
        }
    )
    child = build_stable_child_env(
        {
            "PATH": os.environ.get("PATH", ""),
            "HOME": os.environ.get("HOME", ""),
            "LANG": os.environ.get("LANG", ""),
        },
        db_name=db_name,
        db_user=db_user,
        db_password=db_password,
    )
    return probe, child


def print_banner(probe: dict) -> None:
    version = str(probe.get("server_version") or "").split()
    server = version[0] if version else "unverified"
    target = str(probe.get("selected_db_target") or "local")
    print("mode: stable", flush=True)
    print(f"target: {target}", flush=True)
    print(f"commit: {probe.get('git_head')}", flush=True)
    print(f"worktree: {probe.get('stable_path')}", flush=True)
    print(f"database: {probe.get('sql_database')}", flush=True)
    if target == "supabase":
        print(f"host: {probe.get('supabase_host')}", flush=True)
        print(f"port: {probe.get('supabase_port')}", flush=True)
        print(f"user: {probe.get('sql_user')}", flush=True)
        print(f"sslmode: {probe.get('supabase_sslmode')}", flush=True)
        print(f"server: PostgreSQL {server}", flush=True)
        return
    print(f"host: {DB_HOST}", flush=True)
    print(f"port: {DB_PORT}", flush=True)
    print(f"user: {probe.get('sql_user')}", flush=True)
    print(f"server: PostgreSQL {server}", flush=True)
    print(f"container: {CONTAINER_NAME}", flush=True)
    print(f"volume: {VOLUME_NAME}", flush=True)


def restore_container_if_started() -> None:
    if _STARTED_CONTAINER_ID and not _CONTAINER_WAS_RUNNING:
        stop_verified_container(_STARTED_CONTAINER_ID)


def _pid_start(pid: int) -> str:
    result = _run(["ps", "-o", "lstart=", "-p", str(pid)])
    return (result.stdout or "").strip()


def _pid_cwd(pid: int) -> str:
    result = _run(["lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"])
    for line in (result.stdout or "").splitlines():
        if line.startswith("n"):
            return line[1:]
    return ""


def _pid_command(pid: int) -> str:
    result = _run(["ps", "-p", str(pid), "-o", "command="])
    return (result.stdout or "").strip()


def runtime_dir() -> Path:
    if RUNTIME_DIR.is_symlink():
        raise StableRefused("Stable runtime directory is not usable")
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    if RUNTIME_DIR.is_symlink() or not RUNTIME_DIR.is_dir():
        raise StableRefused("Stable runtime directory is not usable")
    os.chmod(RUNTIME_DIR, 0o700)
    return RUNTIME_DIR


def acquire_lease() -> None:
    global _LEASE_FD
    path = runtime_dir() / "lease"
    if path.is_symlink():
        raise StableRefused("Stable runtime lease is not usable")
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        raise StableRefused("another Stable launcher is already running") from None
    os.fchmod(fd, 0o600)
    _LEASE_FD = fd


def release_lease() -> None:
    global _LEASE_FD
    if _LEASE_FD is None:
        return
    try:
        fcntl.flock(_LEASE_FD, fcntl.LOCK_UN)
        os.close(_LEASE_FD)
    except OSError:
        pass
    _LEASE_FD = None


def _read_state(path: Path) -> dict:
    if path.is_symlink() or not path.is_file():
        raise StableRefused("Stable stop refused: no verified supervisor")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    try:
        with os.fdopen(fd, "r", encoding="utf-8") as handle:
            return json.loads(handle.read())
    except Exception:
        raise StableRefused("Stable stop refused: no verified supervisor") from None


def _write_state(path: Path, state: dict) -> None:
    if path.is_symlink():
        raise StableRefused("Stable runtime state path is not usable")
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(tmp, flags, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(state) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
        os.chmod(path, 0o600)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise StableRefused("Stable runtime state could not be written") from None


def _owned_child_session(child: subprocess.Popen) -> bool:
    if child.poll() is not None:
        return False
    started = _CHILD_STARTS.get(child.pid)
    if not started or _pid_start(child.pid) != started:
        return False
    try:
        return os.getpgid(child.pid) == child.pid
    except ProcessLookupError:
        return False


def _cleanup_children() -> None:
    for child in list(_CHILDREN):
        if _owned_child_session(child):
            try:
                os.killpg(child.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
    deadline = time.time() + 5
    for child in list(_CHILDREN):
        remaining = max(0.0, deadline - time.time())
        try:
            child.wait(timeout=remaining)
        except subprocess.TimeoutExpired:
            if _owned_child_session(child):
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
    _CHILDREN.clear()
    _CHILD_STARTS.clear()


def _unlink_state() -> None:
    path = runtime_dir() / "state.json"
    if path.exists() and not path.is_symlink():
        path.unlink()


def _handle_signal(signum, _frame) -> None:
    _cleanup_children()
    try:
        restore_container_if_started()
    except StableRefused:
        pass
    try:
        _unlink_state()
    except StableRefused:
        pass
    release_lease()
    raise SystemExit(128 + int(signum))


def supervisor_verified(state: dict) -> bool:
    if state.get("owner") != OWNER:
        return False
    if state.get("checkout") != str(PRIMARY_ROOT):
        return False
    pid = state.get("supervisor_pid")
    started = str(state.get("supervisor_started") or "")
    if not pid or not started:
        return False
    if _pid_start(int(pid)) != started:
        return False
    command = _pid_command(int(pid))
    script = str(LAUNCHER_PATH)
    if script not in command and "scripts/stable_launch.py" not in command:
        return False
    if " start" not in f" {command} " and not command.endswith(" start") and " start" not in command:
        return False
    cwd = _pid_cwd(int(pid))
    return cwd in {str(PRIMARY_ROOT), str(PRIMARY_ROOT / "backend")}


def start_servers(child: dict[str, str], probe: dict) -> int:
    if not STABLE_PYTHON.exists():
        raise StableRefused("Stable backend environment is missing")
    if not (STABLE_ROOT / "frontend" / "node_modules").is_dir():
        raise StableRefused("Stable frontend environment is missing")
    frontend_env = build_stable_frontend_env(
        {
            "PATH": os.environ.get("PATH", ""),
            "HOME": os.environ.get("HOME", ""),
            "LANG": os.environ.get("LANG", ""),
        }
    )
    oauth = load_stable_google_oauth()
    backend_env = apply_stable_google_oauth(child, oauth)
    print_google_oauth_status(oauth)
    backend = subprocess.Popen(
        [str(STABLE_PYTHON), "manage.py", "runserver", "127.0.0.1:8000", "--noreload"],
        cwd=str(STABLE_ROOT / "backend"),
        env=backend_env,
        start_new_session=True,
    )
    frontend = subprocess.Popen(
        ["npm", "run", "dev", "--", "--host", "127.0.0.1", "--port", "5173", "--strictPort"],
        cwd=str(STABLE_ROOT / "frontend"),
        env=frontend_env,
        start_new_session=True,
    )
    _CHILDREN.extend([backend, frontend])
    _CHILD_STARTS[backend.pid] = _pid_start(backend.pid)
    _CHILD_STARTS[frontend.pid] = _pid_start(frontend.pid)
    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)
    state = {
        "owner": OWNER,
        "checkout": str(PRIMARY_ROOT),
        "supervisor_pid": os.getpid(),
        "supervisor_started": _pid_start(os.getpid()),
        "backend_pid": backend.pid,
        "frontend_pid": frontend.pid,
        "container_id": probe.get("container_id"),
        "started_container": bool(_STARTED_CONTAINER_ID),
        "container_was_running": _CONTAINER_WAS_RUNNING,
    }
    path = runtime_dir() / "state.json"
    _write_state(path, state)
    print("Stable backend: http://127.0.0.1:8000", flush=True)
    print("Stable frontend: http://127.0.0.1:5173", flush=True)
    print(f"Stable backend cwd: {_pid_cwd(backend.pid)}", flush=True)
    print(f"Stable frontend cwd: {_pid_cwd(frontend.pid)}", flush=True)
    print("Stop with Ctrl-C in this terminal, or the documented Stable stop command", flush=True)
    backend_code = None
    frontend_code = None
    try:
        try:
            while True:
                backend_code = backend.poll()
                frontend_code = frontend.poll()
                if backend_code is not None or frontend_code is not None:
                    break
                time.sleep(0.5)
        except KeyboardInterrupt:
            return 0
        unexpected = backend_code if backend_code not in (None, 0) else frontend_code
        if unexpected in (None, 0):
            return 1
        if int(unexpected) < 0:
            return 128 + abs(int(unexpected))
        return int(unexpected)
    finally:
        _cleanup_children()
        restore_container_if_started()
        try:
            _unlink_state()
        except StableRefused:
            pass


def stop_owned() -> int:
    path = runtime_dir() / "state.json"
    if not path.exists() or path.is_symlink():
        return refuse("Stable stop refused: no verified supervisor")
    try:
        state = _read_state(path)
    except StableRefused as exc:
        return refuse(str(exc))
    if not supervisor_verified(state):
        return refuse("Stable stop refused: supervisor is not verified")
    pid = int(state["supervisor_pid"])
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return refuse("Stable stop refused: supervisor is not verified")
    deadline = time.time() + 20
    started = str(state["supervisor_started"])
    while time.time() < deadline:
        if _pid_start(pid) != started:
            print("stopped verified Stable supervisor", flush=True)
            return 0
        time.sleep(0.2)
    return refuse("Stable stop refused: supervisor did not stop")


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)
    parser = argparse.ArgumentParser(description="KPulla6 dedicated Stable launcher")
    parser.add_argument("action", choices=("check", "start", "stop"))
    args = parser.parse_args(argv)
    servers_started = False
    leased = False
    try:
        if args.action == "stop":
            return stop_owned()
        acquire_lease()
        leased = True
        signal.signal(signal.SIGINT, _handle_signal)
        signal.signal(signal.SIGTERM, _handle_signal)
        probe, child = collect_probe(
            require_free_ports=args.action == "start",
            start_container=True,
        )
        decision = evaluate_stable_launch(probe)
        if not decision.allowed:
            print_banner(probe)
            pending = list(probe.get("migrations_pending") or [])
            unknown = list(probe.get("migrations_unknown") or [])
            if pending:
                print("pending migrations: " + ", ".join(pending), flush=True)
            if unknown:
                print("unknown migrations: " + ", ".join(unknown), flush=True)
            return refuse(decision.reason)
        print_banner(probe)
        if args.action == "check":
            return 0
        if not child:
            return refuse("Stable database credential is unavailable")
        servers_started = True
        return start_servers(child, probe)
    except StableRefused as exc:
        return refuse(str(exc))
    except Exception:
        return refuse("Stable launch failed")
    finally:
        if args.action != "stop":
            if not servers_started:
                try:
                    restore_container_if_started()
                except StableRefused:
                    pass
            if leased:
                release_lease()


if __name__ == "__main__":
    raise SystemExit(main())
