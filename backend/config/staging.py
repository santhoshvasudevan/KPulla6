"""Fail-closed local Staging identity and launch decisions (#186).

Staging uses a dedicated Docker PostgreSQL identity. A recognized database
name, Compose filename, or open TCP port is never enough on its own.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

STAGING_FLAG = "KPULLA6_STAGING"
STAGING_COMPOSE_FILE = "docker-compose.staging.yml"
STAGING_COMPOSE_PROJECT = "kpulla6staging"
STAGING_CONTAINER = "kpulla6_staging_postgres"
STAGING_VOLUME = "kpulla6_staging_postgres_data"
STAGING_DB_NAME = "kpulla6_staging"
STAGING_DB_USER = "kpulla6_staging"
STAGING_DB_HOST = "127.0.0.1"
STAGING_DB_PORT = "55486"
STAGING_MARKER = "kpulla6:#186:staging"
STAGING_IMAGE = "postgres:17"

STABLE_CONTAINER = "kpulla6_postgres"
STABLE_VOLUME = "kpulla6_postgres17_data"
STABLE_DB_NAME = "portfolio_insight_kpulla6"
STABLE_DB_PORT = "5432"

BACKEND_PORT = 8000
FRONTEND_PORT = 5173
DOCS_PORT = 8002

_AMBIENT_DROP_PREFIXES = ("KPULLA6_", "POSTGRES_", "PG")
_AMBIENT_DROP_KEYS = {
    "DATABASE_URL",
    "DJANGO_SETTINGS_MODULE",
    "DJANGO_SECRET_KEY",
    "DJANGO_DEBUG",
    "DJANGO_ALLOWED_HOSTS",
    "VITE_API_BASE_URL",
    "INITIAL_USER_PASSWORD",
    "GOOGLE_CLIENT_ID",
    "GOOGLE_CLIENT_SECRET",
    "GOOGLE_OAUTH_CALLBACK_URL",
    "FRONTEND_URL",
    "CSRF_TRUSTED_ORIGINS",
    "DJANGO_TEST_USE_SQLITE",
    "KPULLA6_STAGING_LOGIN_PASSWORD",
    "KPULLA6_STAGING_DB_PASSWORD",
}


@dataclass(frozen=True)
class StagingDecision:
    allowed: bool
    reason: str


def should_load_root_dotenv(environ: Mapping[str, str] | None = None) -> bool:
    env = environ or {}
    return str(env.get(STAGING_FLAG, "")).strip() != "1"


def _text(probe: Mapping[str, object], key: str) -> str:
    value = probe.get(key, "")
    return "" if value is None else str(value).strip()


def _flag(probe: Mapping[str, object], key: str) -> bool:
    return bool(probe.get(key))


def evaluate_staging_launch(probe: Mapping[str, object]) -> StagingDecision:
    """Return whether Staging may migrate or start the app."""
    compose_file = _text(probe, "compose_file")
    if compose_file != STAGING_COMPOSE_FILE:
        return StagingDecision(False, "refused: staging compose manifest is required")

    if _text(probe, "compose_project") != STAGING_COMPOSE_PROJECT:
        return StagingDecision(False, "refused: staging compose project is missing or wrong")

    container = _text(probe, "container_name")
    if not container or not _flag(probe, "container_running"):
        return StagingDecision(False, "refused: staging database target is missing")

    if container == STABLE_CONTAINER or container != STAGING_CONTAINER:
        return StagingDecision(False, "refused: staging container identity is wrong or Stable")

    volume = _text(probe, "volume_name")
    if volume == STABLE_VOLUME:
        return StagingDecision(False, "refused: staging volume points at Stable")
    if volume != STAGING_VOLUME:
        return StagingDecision(False, "refused: staging volume identity is wrong")

    published_host = _text(probe, "published_host")
    if published_host not in {"127.0.0.1", "localhost"}:
        return StagingDecision(False, "refused: staging database must publish on loopback")

    published_port = _text(probe, "published_port")
    if published_port == STABLE_DB_PORT:
        return StagingDecision(False, "refused: staging database port points at Stable")
    if published_port != STAGING_DB_PORT:
        return StagingDecision(False, "refused: staging database port is wrong")

    if _text(probe, "compose_service") != "postgres":
        return StagingDecision(False, "refused: staging compose service label is wrong")

    volume_project = _text(probe, "volume_project")
    if volume_project != STAGING_COMPOSE_PROJECT:
        return StagingDecision(False, "refused: staging volume project label is wrong")

    image = _text(probe, "image")
    if image and not image.startswith(STAGING_IMAGE):
        return StagingDecision(False, "refused: staging database image is wrong")

    if not _flag(probe, "tcp_open"):
        return StagingDecision(False, "refused: staging TCP destination is not ready")

    if _text(probe, "ambient_database_url"):
        return StagingDecision(False, "refused: ambient DATABASE_URL is not allowed for Staging")
    ambient_target = _text(probe, "ambient_db_target").lower()
    if ambient_target in {"supabase", "legacy"}:
        return StagingDecision(False, "refused: ambient or hosted database target is not allowed")
    if _text(probe, "ambient_pghost"):
        return StagingDecision(False, "refused: ambient PGHOST routing is not allowed")

    settings_module = _text(probe, "django_settings_module")
    if settings_module and settings_module != "config.settings":
        return StagingDecision(False, "refused: alternate Django settings are not allowed")

    if _text(probe, "vite_api_base_url"):
        return StagingDecision(False, "refused: frontend API override is not allowed")

    if _flag(probe, "backend_port_in_use"):
        return StagingDecision(False, "refused: port 8000 is already in use")
    if _flag(probe, "frontend_port_in_use"):
        return StagingDecision(False, "refused: port 5173 is already in use")
    if _flag(probe, "start_docs") and _flag(probe, "docs_port_in_use"):
        return StagingDecision(False, "refused: port 8002 is already in use")

    if not _flag(probe, "sql_authenticated"):
        return StagingDecision(False, "refused: staging database identity is unverified")

    sql_database = _text(probe, "sql_database")
    sql_user = _text(probe, "sql_user")
    sql_marker = _text(probe, "sql_marker")
    if sql_database == STABLE_DB_NAME or sql_database != STAGING_DB_NAME:
        return StagingDecision(False, "refused: staging SQL database is wrong or Stable")
    if sql_user != STAGING_DB_USER:
        return StagingDecision(False, "refused: staging SQL user is wrong")
    if sql_marker != STAGING_MARKER:
        return StagingDecision(False, "refused: staging database marker is unverified")

    return StagingDecision(True, "verified")


def build_staging_child_env(
    parent: Mapping[str, str],
    *,
    db_password: str,
) -> dict[str, str]:
    """Build a pinned Staging child environment with no dotenv or ambient DB routing."""
    child: dict[str, str] = {}
    for key, value in parent.items():
        if key in _AMBIENT_DROP_KEYS:
            continue
        if key.startswith(_AMBIENT_DROP_PREFIXES):
            continue
        child[key] = value

    child[STAGING_FLAG] = "1"
    child["KPULLA6_DB_TARGET"] = "local"
    child["KPULLA6_LOCAL_DB_NAME"] = STAGING_DB_NAME
    child["KPULLA6_LOCAL_DB_USER"] = STAGING_DB_USER
    child["KPULLA6_LOCAL_DB_PASSWORD"] = db_password
    child["KPULLA6_LOCAL_DB_HOST"] = STAGING_DB_HOST
    child["KPULLA6_LOCAL_DB_PORT"] = STAGING_DB_PORT
    child["DJANGO_SETTINGS_MODULE"] = "config.settings"
    child["DJANGO_ALLOWED_HOSTS"] = "localhost,127.0.0.1"
    child["DJANGO_DEBUG"] = "True"
    child["DJANGO_SECRET_KEY"] = "staging-dev-only-not-for-stable"
    child["FRONTEND_URL"] = "http://127.0.0.1:5173"
    child["CSRF_TRUSTED_ORIGINS"] = "http://127.0.0.1:5173,http://localhost:5173"
    child["VITE_API_BASE_URL"] = ""
    child["KPULLA6_SUPPRESS_DB_TARGET_BANNER"] = "1"
    return child
