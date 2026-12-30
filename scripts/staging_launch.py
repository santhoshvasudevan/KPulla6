#!/usr/bin/env python3
"""Fail-closed local Staging launcher (#186).

Starts Django and Vite on the standard loopback ports against the dedicated
Staging PostgreSQL identity. Never falls back to Stable, never loads the root
dotenv, and never stops processes or containers it has not verified.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import psycopg

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
FRONTEND_DIR = REPO_ROOT / "frontend"
PYTHON = BACKEND_DIR / ".venv" / "bin" / "python3"
COMPOSE_FILE = REPO_ROOT / "docker-compose.staging.yml"
RUNTIME_DIR = REPO_ROOT / "tmp" / "staging"

sys.path.insert(0, str(BACKEND_DIR))

from config.db_target import format_target_banner, resolve_database_target  # noqa: E402
from config.staging import (  # noqa: E402
    BACKEND_PORT,
    FRONTEND_PORT,
    STAGING_COMPOSE_FILE,
    STAGING_COMPOSE_PROJECT,
    STAGING_CONTAINER,
    STAGING_DB_HOST,
    STAGING_DB_NAME,
    STAGING_DB_PORT,
    STAGING_DB_USER,
    STAGING_MARKER,
    STAGING_VOLUME,
    build_staging_child_env,
    evaluate_staging_launch,
)

_DOCKER_HOST = ""
_CHILDREN: list[subprocess.Popen] = []
_CHILD_STARTS: dict[int, str] = {}
_STAGING_INIT_SQL = REPO_ROOT / "scripts" / "staging_init_marker.sql"


class StagingRefused(Exception):
    """Safe refusal with no secret or engine detail."""


def runtime_dir() -> Path:
    if RUNTIME_DIR.is_symlink():
        raise StagingRefused("staging runtime directory is not usable")
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    if RUNTIME_DIR.is_symlink() or not RUNTIME_DIR.is_dir():
        raise StagingRefused("staging runtime directory is not usable")
    return RUNTIME_DIR


def _secret_path(name: str) -> Path:
    path = runtime_dir() / name
    if path.is_symlink():
        raise StagingRefused("staging runtime secret path is not usable")
    return path


def _read_secret(path: Path) -> str:
    if path.is_symlink() or not path.is_file():
        raise StagingRefused("staging runtime secret is missing")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    try:
        with os.fdopen(fd, "r", encoding="utf-8") as handle:
            return handle.read().strip()
    except Exception:
        raise StagingRefused("staging runtime secret is not usable") from None


def _write_secret(path: Path, value: str) -> None:
    if path.exists() or path.is_symlink():
        raise StagingRefused("staging runtime secret already exists")
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(tmp, flags, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(value + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
        os.chmod(path, 0o600)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise StagingRefused("staging runtime secret could not be written") from None


def db_password(*, create: bool) -> str:
    path = _secret_path("db_password")
    if path.exists():
        return _read_secret(path)
    if not create:
        raise StagingRefused("staging database credential is missing")
    value = secrets.token_urlsafe(24)
    _write_secret(path, value)
    return value


def login_password(*, create: bool) -> str:
    path = _secret_path("login_password")
    if path.exists():
        value = _read_secret(path)
    elif not create:
        raise StagingRefused("staging login credential is missing")
    else:
        value = secrets.token_urlsafe(18)
        _write_secret(path, value)
    login_file = _secret_path("login.txt")
    if not login_file.exists():
        _write_secret(login_file, "username: staging\npassword_file: login_password")
    return value


def git_head() -> tuple[str, bool]:
    head = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=str(REPO_ROOT), text=True
    ).strip()
    dirty = bool(
        subprocess.check_output(
            ["git", "status", "--short"], cwd=str(REPO_ROOT), text=True
        ).strip()
    )
    return head, dirty


def port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind(("127.0.0.1", port))
        except OSError:
            return True
    return False


def _run(args: list[str], *, env: dict[str, str] | None = None, check: bool = False):
    return subprocess.run(
        args,
        cwd=str(REPO_ROOT),
        env=env,
        text=True,
        capture_output=True,
        check=check,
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
        raise StagingRefused("staging docker engine is not a local unix socket")
    result = _run(
        ["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"],
        env={
            "PATH": os.environ.get("PATH", ""),
            "HOME": os.environ.get("HOME", ""),
        },
    )
    endpoint = (result.stdout or "").strip()
    if result.returncode != 0 or not endpoint.startswith("unix://"):
        raise StagingRefused("staging docker engine is not a local unix socket")
    if ambient and ambient != endpoint:
        raise StagingRefused("staging docker engine does not match the local context")
    _DOCKER_HOST = endpoint
    return endpoint


def compose_args(*extra: str) -> list[str]:
    return [
        "docker",
        "compose",
        "--env-file",
        "/dev/null",
        "-f",
        str(COMPOSE_FILE),
        "-p",
        STAGING_COMPOSE_PROJECT,
        *extra,
    ]


def _inspect_missing(result) -> bool:
    text = f"{result.stdout or ''}\n{result.stderr or ''}".lower()
    return "no such object" in text or "no such container" in text or "no such volume" in text


def _inspect_container() -> dict:
    result = _run(["docker", "inspect", STAGING_CONTAINER], env=_base_docker_env())
    if result.returncode != 0:
        if _inspect_missing(result):
            return {}
        raise StagingRefused("staging container inspect failed")
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError:
        raise StagingRefused("staging container inspect failed") from None
    if not payload:
        raise StagingRefused("staging container inspect failed")
    return payload[0]


def _inspect_volume() -> dict:
    result = _run(["docker", "volume", "inspect", STAGING_VOLUME], env=_base_docker_env())
    if result.returncode != 0:
        if _inspect_missing(result):
            return {}
        raise StagingRefused("staging volume inspect failed")
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError:
        raise StagingRefused("staging volume inspect failed") from None
    if isinstance(payload, list):
        if not payload:
            raise StagingRefused("staging volume inspect failed")
        return payload[0]
    if isinstance(payload, dict) and payload:
        return payload
    raise StagingRefused("staging volume inspect failed")


def _binding_pairs(entries) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for item in entries or []:
        pairs.append((str(item.get("HostIp") or ""), str(item.get("HostPort") or "")))
    return pairs


def _published_binding(inspect: dict) -> tuple[str, str]:
    ports = (((inspect.get("NetworkSettings") or {}).get("Ports") or {}).get("5432/tcp")) or []
    pairs = _binding_pairs(ports)
    if len(pairs) != 1:
        return "", ""
    return pairs[0]


def _configured_binding(inspect: dict) -> list[tuple[str, str]]:
    bindings = (((inspect.get("HostConfig") or {}).get("PortBindings") or {}).get("5432/tcp")) or []
    return _binding_pairs(bindings)


def _extra_published_ports(inspect: dict) -> bool:
    ports = (inspect.get("NetworkSettings") or {}).get("Ports") or {}
    for key, entries in ports.items():
        if key == "5432/tcp":
            continue
        if entries:
            return True
    configured = (inspect.get("HostConfig") or {}).get("PortBindings") or {}
    for key, entries in configured.items():
        if key != "5432/tcp" and entries:
            return True
    return False


def _exact_loopback_publication(inspect: dict, *, require_live: bool) -> bool:
    expected = [("127.0.0.1", STAGING_DB_PORT)]
    if _configured_binding(inspect) != expected:
        return False
    if _extra_published_ports(inspect):
        return False
    if not require_live:
        return True
    live = (((inspect.get("NetworkSettings") or {}).get("Ports") or {}).get("5432/tcp")) or []
    return _binding_pairs(live) == expected


def _data_mount(inspect: dict) -> dict:
    for mount in inspect.get("Mounts") or []:
        if mount.get("Destination") == "/var/lib/postgresql/data":
            return mount
    return {}


def _volume_name(inspect: dict) -> str:
    mount = _data_mount(inspect)
    if str(mount.get("Type") or "") != "volume":
        return ""
    return str(mount.get("Name") or "")


def _mounts_owned(inspect: dict) -> bool:
    mounts = inspect.get("Mounts") or []
    data = _data_mount(inspect)
    if str(data.get("Type") or "") != "volume" or str(data.get("Name") or "") != STAGING_VOLUME:
        return False
    for mount in mounts:
        destination = str(mount.get("Destination") or "")
        if destination == "/var/lib/postgresql/data":
            continue
        if destination != "/docker-entrypoint-initdb.d/01-staging-marker.sql":
            return False
        if str(mount.get("Type") or "") != "bind":
            return False
        source = str(mount.get("Source") or "")
        if source != str(_STAGING_INIT_SQL):
            return False
    return True


def _labels(payload: dict) -> dict:
    if "Config" in payload:
        return (payload.get("Config") or {}).get("Labels") or {}
    return payload.get("Labels") or {}


def resource_conflict(container: dict, volume: dict) -> str:
    if container:
        name = str(container.get("Name") or "").lstrip("/")
        labels = _labels(container)
        if name != STAGING_CONTAINER:
            return "staging container identity is wrong or Stable"
        if labels.get("com.docker.compose.project") != STAGING_COMPOSE_PROJECT:
            return "staging compose project is missing or wrong"
        if labels.get("com.docker.compose.service") != "postgres":
            return "staging compose service label is wrong"
        if not _mounts_owned(container) or _volume_name(container) != STAGING_VOLUME:
            return "staging volume identity is wrong"
        image = str(((container.get("Config") or {}).get("Image") or ""))
        if image and not image.startswith("postgres:17"):
            return "staging database image is wrong"
        running = bool((container.get("State") or {}).get("Running"))
        if not _exact_loopback_publication(container, require_live=running):
            return "staging database publication is wrong"
        if not volume:
            return "staging volume is missing or unverified"
    if volume:
        if str(volume.get("Name") or "") != STAGING_VOLUME:
            return "staging volume identity is wrong"
        if str(volume.get("Driver") or "local") != "local":
            return "staging volume identity is wrong"
        labels = _labels(volume)
        project = str(labels.get("com.docker.compose.project") or "")
        if project != STAGING_COMPOSE_PROJECT:
            return "staging volume project label is wrong"
        if not container:
            return "staging volume is present without a verified container"
    return ""


def _tcp_sql_identity(password: str) -> dict[str, str | bool]:
    empty = {"sql_authenticated": False, "sql_database": "", "sql_user": "", "sql_marker": ""}
    saved = {key: os.environ[key] for key in list(os.environ) if key.startswith("PG")}
    try:
        for key in saved:
            os.environ.pop(key, None)
        with psycopg.connect(
            host=STAGING_DB_HOST,
            hostaddr=STAGING_DB_HOST,
            port=int(STAGING_DB_PORT),
            dbname=STAGING_DB_NAME,
            user=STAGING_DB_USER,
            password=password,
            connect_timeout=3,
            sslmode="disable",
        ) as conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    "SELECT current_database(), current_user, "
                    "COALESCE(shobj_description(oid, 'pg_database'), '') "
                    "FROM pg_database WHERE datname = current_database()"
                )
                row = cursor.fetchone()
    except Exception:
        return empty
    finally:
        for key in [key for key in list(os.environ) if key.startswith("PG")]:
            os.environ.pop(key, None)
        os.environ.update(saved)
    if not row or len(row) != 3:
        return empty
    return {
        "sql_authenticated": True,
        "sql_database": str(row[0]),
        "sql_user": str(row[1]),
        "sql_marker": str(row[2]),
    }


def wait_for_tcp_sql(password: str, timeout_s: float = 40.0) -> dict[str, str | bool]:
    deadline = time.time() + timeout_s
    last = {"sql_authenticated": False, "sql_database": "", "sql_user": "", "sql_marker": ""}
    while time.time() < deadline:
        container = _inspect_container()
        volume = _inspect_volume()
        conflict = resource_conflict(container, volume)
        if conflict:
            raise StagingRefused(conflict)
        running = bool((container.get("State") or {}).get("Running")) if container else False
        if container and running and _exact_loopback_publication(container, require_live=True):
            last = _tcp_sql_identity(password)
            if last.get("sql_authenticated"):
                return last
        time.sleep(1)
    return last


def collect_probe() -> dict:
    inspect = _inspect_container()
    volume = _inspect_volume()
    host, port = _published_binding(inspect) if inspect else ("", "")
    labels = _labels(inspect) if inspect else {}
    volume_labels = _labels(volume) if volume else {}
    password = ""
    password_path = runtime_dir() / "db_password"
    if password_path.exists() and not password_path.is_symlink():
        password = _read_secret(password_path)
    sql = {
        "sql_authenticated": False,
        "sql_database": "",
        "sql_user": "",
        "sql_marker": "",
    }
    tcp_open = port_in_use(int(STAGING_DB_PORT))
    running = bool((inspect.get("State") or {}).get("Running")) if inspect else False
    if (
        password
        and tcp_open
        and inspect
        and running
        and not resource_conflict(inspect, volume)
        and _exact_loopback_publication(inspect, require_live=True)
    ):
        sql = _tcp_sql_identity(password)
    image = str(((inspect.get("Config") or {}).get("Image") or "")) if inspect else ""
    return {
        "compose_file": STAGING_COMPOSE_FILE if COMPOSE_FILE.exists() else "",
        "compose_project": str(labels.get("com.docker.compose.project") or ""),
        "compose_service": str(labels.get("com.docker.compose.service") or ""),
        "container_name": str(inspect.get("Name") or "").lstrip("/"),
        "container_running": bool((inspect.get("State") or {}).get("Running")),
        "volume_name": _volume_name(inspect) if inspect else str(volume.get("Name") or ""),
        "volume_project": str(volume_labels.get("com.docker.compose.project") or ""),
        "published_host": host,
        "published_port": port,
        "image": image,
        "tcp_open": tcp_open,
        "backend_port_in_use": port_in_use(BACKEND_PORT),
        "frontend_port_in_use": port_in_use(FRONTEND_PORT),
        "docs_port_in_use": False,
        "start_docs": False,
        "ambient_database_url": os.environ.get("DATABASE_URL", ""),
        "ambient_db_target": os.environ.get("KPULLA6_DB_TARGET", ""),
        "ambient_pghost": os.environ.get("PGHOST", ""),
        "django_settings_module": os.environ.get("DJANGO_SETTINGS_MODULE", ""),
        "vite_api_base_url": os.environ.get("VITE_API_BASE_URL", ""),
        **sql,
    }


def refuse_ambient_and_ports() -> None:
    if os.environ.get("DATABASE_URL", "").strip():
        raise StagingRefused("ambient DATABASE_URL is not allowed for Staging")
    target = os.environ.get("KPULLA6_DB_TARGET", "").strip().lower()
    if target in {"supabase", "legacy"}:
        raise StagingRefused("ambient or hosted database target is not allowed")
    if any(key.startswith("PG") and str(value).strip() for key, value in os.environ.items()):
        raise StagingRefused("ambient PostgreSQL routing is not allowed")
    settings_module = os.environ.get("DJANGO_SETTINGS_MODULE", "").strip()
    if settings_module and settings_module != "config.settings":
        raise StagingRefused("alternate Django settings are not allowed")
    if os.environ.get("VITE_API_BASE_URL", "").strip():
        raise StagingRefused("frontend API override is not allowed")
    if port_in_use(BACKEND_PORT):
        raise StagingRefused("port 8000 is already in use")
    if port_in_use(FRONTEND_PORT):
        raise StagingRefused("port 5173 is already in use")


def print_preflight(child_env: dict[str, str]) -> None:
    head, dirty = git_head()
    banner_env = dict(child_env)
    if not str(banner_env.get("KPULLA6_LOCAL_DB_PASSWORD") or "").strip():
        banner_env["KPULLA6_LOCAL_DB_PASSWORD"] = "staging-banner-only"
    target = resolve_database_target(banner_env)
    print("=== KPulla6 Staging ===", flush=True)
    print("mode: staging", flush=True)
    print(f"head: {head}", flush=True)
    print(f"working_changes: {'yes' if dirty else 'no'}", flush=True)
    print(format_target_banner(target), flush=True)
    print("bind: 127.0.0.1:8000 127.0.0.1:5173", flush=True)
    print(f"login_file: {runtime_dir() / 'login.txt'}", flush=True)
    print("========================", flush=True)


def refuse(reason: str) -> int:
    print(f"Staging refused: {reason}", file=sys.stderr, flush=True)
    return 2


def provision_owned_staging(password: str) -> None:
    env = _base_docker_env()
    env["KPULLA6_STAGING_DB_PASSWORD"] = password
    result = _run(compose_args("up", "-d"), env=env)
    if result.returncode != 0:
        raise StagingRefused("staging database could not be started")


def prepare(*, start: bool) -> tuple[int, dict[str, str] | None]:
    refuse_ambient_and_ports()
    require_local_docker()
    container = _inspect_container()
    volume = _inspect_volume()
    conflict = resource_conflict(container, volume)
    if conflict:
        print_preflight(build_staging_child_env(os.environ, db_password=""))
        return refuse(conflict), None

    if not start:
        if not container or not bool((container.get("State") or {}).get("Running")):
            print_preflight(build_staging_child_env(os.environ, db_password=""))
            return refuse("staging database target is missing"), None
        password = db_password(create=False)
    else:
        password = db_password(create=True)
        running = bool((container.get("State") or {}).get("Running")) if container else False
        if not container or not running:
            provision_owned_staging(password)
            container = _inspect_container()
            volume = _inspect_volume()
            conflict = resource_conflict(container, volume)
            if conflict:
                return refuse(conflict), None
        wait_for_tcp_sql(password)

    child = build_staging_child_env(os.environ, db_password=password)
    print_preflight(child)
    probe = collect_probe()
    decision = evaluate_staging_launch(probe)
    if not decision.allowed:
        return refuse(decision.reason), None
    print("staging_target: verified", flush=True)
    print("mode: staging", flush=True)
    print("backend: http://127.0.0.1:8000", flush=True)
    print("frontend: http://127.0.0.1:5173", flush=True)
    return 0, child


def _state_path() -> Path:
    return _secret_path("state.json")


def _write_state(payload: dict) -> None:
    path = _state_path()
    if path.exists() or path.is_symlink():
        path.unlink()
    tmp = path.with_name(f".state.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def _pid_start(pid: int) -> str:
    result = subprocess.run(
        ["ps", "-p", str(pid), "-o", "lstart="],
        text=True,
        capture_output=True,
    )
    return result.stdout.strip()


def _pid_cwd(pid: int) -> str:
    result = subprocess.run(
        ["lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"],
        text=True,
        capture_output=True,
    )
    for line in result.stdout.splitlines():
        if line.startswith("n"):
            return line[1:]
    return ""


def _pid_command(pid: int) -> str:
    result = subprocess.run(
        ["ps", "-p", str(pid), "-o", "command="],
        text=True,
        capture_output=True,
    )
    return result.stdout.strip()


def supervisor_verified(state: dict) -> bool:
    if state.get("owner") != "kpulla6-186-staging":
        return False
    if state.get("checkout") != str(REPO_ROOT):
        return False
    pid = state.get("supervisor_pid")
    started = state.get("supervisor_started")
    if not pid or not started:
        return False
    if _pid_start(int(pid)) != started:
        return False
    command = _pid_command(int(pid))
    script = str(REPO_ROOT / "scripts" / "staging_launch.py")
    if script not in command and "scripts/staging_launch.py" not in command:
        return False
    cwd = _pid_cwd(int(pid))
    return cwd in {str(REPO_ROOT), str(BACKEND_DIR)}


def stop_verified_container() -> int:
    require_local_docker()
    container = _inspect_container()
    volume = _inspect_volume()
    conflict = resource_conflict(container, volume)
    container_id = str(container.get("Id") or "")
    if conflict or not container or not container_id:
        raise StagingRefused("staging database stop refused: target is unverified")
    confirmed = _run(["docker", "inspect", container_id], env=_base_docker_env())
    if confirmed.returncode != 0:
        raise StagingRefused("staging database stop refused: target is unverified")
    try:
        payload = json.loads(confirmed.stdout)
    except json.JSONDecodeError:
        raise StagingRefused("staging database stop refused: target is unverified") from None
    current = payload[0] if payload else {}
    if str(current.get("Id") or "") != container_id:
        raise StagingRefused("staging database stop refused: target is unverified")
    if str(current.get("Name") or "").lstrip("/") != STAGING_CONTAINER:
        raise StagingRefused("staging database stop refused: target is unverified")
    result = _run(["docker", "stop", container_id], env=_base_docker_env())
    if result.returncode != 0:
        raise StagingRefused("staging database could not be stopped")
    print("Staging database container stopped; volume preserved", flush=True)
    return 0


def stop_owned() -> int:
    path = runtime_dir() / "state.json"
    if not path.exists() or path.is_symlink():
        return refuse("staging stop refused: no verified supervisor")
    try:
        state = json.loads(_read_secret(path))
    except StagingRefused:
        return refuse("staging stop refused: no verified supervisor")
    if not supervisor_verified(state):
        return refuse("staging stop refused: supervisor is not verified")
    pid = int(state["supervisor_pid"])
    started = str(state["supervisor_started"])
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return refuse("staging stop refused: supervisor is not verified")
    deadline = time.time() + 20
    while time.time() < deadline:
        if _pid_start(pid) != started:
            print("stopped verified Staging supervisor", flush=True)
            return 0
        time.sleep(0.2)
    return refuse("staging stop refused: supervisor did not stop")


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


def _handle_signal(signum, _frame) -> None:
    _cleanup_children()
    try:
        stop_verified_container()
    except StagingRefused:
        pass
    state = runtime_dir() / "state.json"
    if state.exists() and not state.is_symlink():
        state.unlink()
    raise SystemExit(128 + int(signum))


def start_servers(child: dict[str, str]) -> int:
    password = login_password(create=True)
    child = dict(child)
    child["KPULLA6_STAGING_LOGIN_PASSWORD"] = password
    child["VITE_API_BASE_URL"] = ""
    child["KPULLA6_STAGING"] = "1"
    migrate = subprocess.run(
        [str(PYTHON), "manage.py", "migrate", "--noinput"],
        cwd=str(BACKEND_DIR),
        env=child,
    )
    if migrate.returncode != 0:
        return migrate.returncode
    seed = subprocess.run(
        [str(PYTHON), "manage.py", "seed_staging_data"],
        cwd=str(BACKEND_DIR),
        env=child,
    )
    if seed.returncode != 0:
        return seed.returncode

    backend = subprocess.Popen(
        [str(PYTHON), "manage.py", "runserver", "127.0.0.1:8000", "--noreload"],
        cwd=str(BACKEND_DIR),
        env=child,
        start_new_session=True,
    )
    frontend = subprocess.Popen(
        ["npm", "run", "dev", "--", "--host", "127.0.0.1", "--port", "5173", "--strictPort"],
        cwd=str(FRONTEND_DIR),
        env=child,
        start_new_session=True,
    )
    _CHILDREN.extend([backend, frontend])
    _CHILD_STARTS[backend.pid] = _pid_start(backend.pid)
    _CHILD_STARTS[frontend.pid] = _pid_start(frontend.pid)
    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)
    _write_state(
        {
            "owner": "kpulla6-186-staging",
            "checkout": str(REPO_ROOT),
            "supervisor_pid": os.getpid(),
            "supervisor_started": _pid_start(os.getpid()),
            "backend_pid": backend.pid,
            "backend_pgid": backend.pid,
            "frontend_pid": frontend.pid,
            "frontend_pgid": frontend.pid,
            "compose_project": STAGING_COMPOSE_PROJECT,
            "container": STAGING_CONTAINER,
            "container_id": str((_inspect_container() or {}).get("Id") or ""),
        }
    )
    print("Staging backend: http://127.0.0.1:8000", flush=True)
    print("Staging frontend: http://127.0.0.1:5173", flush=True)
    print("Stop with Ctrl-C in this terminal, or make stop-staging", flush=True)
    backend_code = None
    frontend_code = None
    try:
        while True:
            backend_code = backend.poll()
            frontend_code = frontend.poll()
            if backend_code is not None or frontend_code is not None:
                break
            time.sleep(0.5)
    except KeyboardInterrupt:
        _cleanup_children()
        try:
            stop_verified_container()
        except StagingRefused:
            pass
        state = runtime_dir() / "state.json"
        if state.exists() and not state.is_symlink():
            state.unlink()
        return 0
    _cleanup_children()
    try:
        stop_verified_container()
    except StagingRefused:
        pass
    state = runtime_dir() / "state.json"
    if state.exists() and not state.is_symlink():
        state.unlink()
    unexpected = backend_code if backend_code not in (None, 0) else frontend_code
    if unexpected in (None, 0):
        return 1
    if int(unexpected) < 0:
        return 128 + abs(int(unexpected))
    return int(unexpected)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)
    parser = argparse.ArgumentParser(description="KPulla6 isolated Staging launcher")
    parser.add_argument("action", choices=("check", "start", "stop"))
    args = parser.parse_args(argv)

    try:
        if args.action == "stop":
            return stop_owned()
        code, child = prepare(start=args.action == "start")
        if code != 0 or child is None:
            return code or 2
        if args.action == "check":
            return 0
        return start_servers(child)
    except StagingRefused as exc:
        return refuse(str(exc))
    except Exception:
        return refuse("staging launch failed")


if __name__ == "__main__":
    raise SystemExit(main())
