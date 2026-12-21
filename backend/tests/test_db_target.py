"""Explicit database target resolution (#123).

Seams: config.db_target.resolve_database_target and format_target_banner.
Uses synthetic environ only — never reads live .env or real credentials.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from config.db_target import (
    DatabaseTargetError,
    format_target_banner,
    resolve_database_target,
)
sys.path.insert(0, str(Path(__file__).resolve().parent))
from db_target_isolation import materialize_db_target_sandbox, sandbox_pythonpath

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent


@pytest.fixture
def ca_file(tmp_path: Path) -> Path:
    path = tmp_path / "synthetic-ca.crt"
    path.write_text("-----BEGIN CERTIFICATE-----\nMIIBtest\n-----END CERTIFICATE-----\n")
    return path


def _legacy_env(**overrides):
    env = {
        "POSTGRES_DB": "portfolio_insight_kpulla6",
        "POSTGRES_USER": "santhosh_admin",
        "POSTGRES_PASSWORD": "local-only-synthetic",
        "POSTGRES_HOST": "localhost",
        "POSTGRES_PORT": "5432",
    }
    env.update(overrides)
    return env


def test_legacy_default_uses_postgres_discrete_settings():
    target = resolve_database_target(_legacy_env())
    assert target.mode == "legacy"
    assert target.engine == "django.db.backends.postgresql"
    assert target.name == "portfolio_insight_kpulla6"
    assert target.user == "santhosh_admin"
    assert target.host == "localhost"
    assert target.port == "5432"
    assert target.password == "local-only-synthetic"
    assert target.options == {}


def test_legacy_database_url_overrides_discrete_postgres_settings():
    target = resolve_database_target(
        _legacy_env(
            DATABASE_URL="postgres://url_user:url-secret@db.example:6543/url_db",
            POSTGRES_DB="ignored",
            POSTGRES_USER="ignored",
        )
    )
    assert target.mode == "legacy"
    assert target.name == "url_db"
    assert target.user == "url_user"
    assert target.password == "url-secret"
    assert target.host == "db.example"
    assert target.port == "6543"
    # URL query TLS hints must not silently configure insecure driver options.
    assert target.options == {}


def test_explicit_local_ignores_database_url_and_supabase_settings():
    target = resolve_database_target(
        {
            "KPULLA6_DB_TARGET": "local",
            "DATABASE_URL": "postgres://cloud:x@remote/db",
            "KPULLA6_SUPABASE_DB_HOST": "db.supabase.co",
            "KPULLA6_SUPABASE_DB_NAME": "postgres",
            "KPULLA6_SUPABASE_DB_USER": "runtime",
            "KPULLA6_SUPABASE_DB_PASSWORD": "cloud-secret",
            "KPULLA6_LOCAL_DB_NAME": "local_only_db",
            "KPULLA6_LOCAL_DB_USER": "local_user",
            "KPULLA6_LOCAL_DB_PASSWORD": "local-secret",
            "KPULLA6_LOCAL_DB_HOST": "127.0.0.1",
            "KPULLA6_LOCAL_DB_PORT": "5432",
        }
    )
    assert target.mode == "local"
    assert target.name == "local_only_db"
    assert target.user == "local_user"
    assert target.host == "127.0.0.1"
    assert target.password == "local-secret"


def test_explicit_local_incomplete_fails_closed():
    with pytest.raises(DatabaseTargetError, match="local"):
        resolve_database_target(
            {
                "KPULLA6_DB_TARGET": "local",
                "KPULLA6_LOCAL_DB_NAME": "local_only_db",
                # missing user/password/host
            }
        )


def test_invalid_target_fails_closed():
    with pytest.raises(DatabaseTargetError, match="KPULLA6_DB_TARGET"):
        resolve_database_target({"KPULLA6_DB_TARGET": "staging"})


def test_supabase_requires_complete_config_and_forces_verify_full(ca_file):
    target = resolve_database_target(
        {
            "KPULLA6_DB_TARGET": "supabase",
            "DATABASE_URL": "postgres://should-not-use:x@localhost/local",
            "POSTGRES_HOST": "localhost",
            "KPULLA6_SUPABASE_DB_NAME": "postgres",
            "KPULLA6_SUPABASE_DB_USER": "runtime_role",
            "KPULLA6_SUPABASE_DB_PASSWORD": "cloud-secret",
            "KPULLA6_SUPABASE_DB_HOST": "db.project.supabase.co",
            "KPULLA6_SUPABASE_DB_PORT": "5432",
            "KPULLA6_SUPABASE_SSL_ROOT_CERT": str(ca_file),
        }
    )
    assert target.mode == "supabase"
    assert target.host == "db.project.supabase.co"
    assert target.user == "runtime_role"
    assert target.name == "postgres"
    assert target.options["sslmode"] == "verify-full"
    assert target.options["gssencmode"] == "disable"
    assert target.options["sslrootcert"] == str(ca_file)
    # Insecure overrides from env/URL must not win.
    assert "sslmode" not in (target.options.get("options") or "")


def test_supabase_rejects_insecure_sslmode_override_env(ca_file):
    with pytest.raises(DatabaseTargetError, match="verify-full|sslmode|insecure") as excinfo:
        resolve_database_target(
            {
                "KPULLA6_DB_TARGET": "supabase",
                "KPULLA6_SUPABASE_DB_NAME": "postgres",
                "KPULLA6_SUPABASE_DB_USER": "runtime_role",
                "KPULLA6_SUPABASE_DB_PASSWORD": "cloud-secret",
                "KPULLA6_SUPABASE_DB_HOST": "db.project.supabase.co",
                "KPULLA6_SUPABASE_DB_PORT": "5432",
                "KPULLA6_SUPABASE_SSL_ROOT_CERT": str(ca_file),
                "KPULLA6_SUPABASE_SSLMODE": "require",
            }
        )
    assert "sslmode=require" not in str(excinfo.value)
    assert "'require'" not in str(excinfo.value)


def test_supabase_incomplete_fails_closed_no_local_fallback():
    with pytest.raises(DatabaseTargetError, match="supabase"):
        resolve_database_target(
            {
                "KPULLA6_DB_TARGET": "supabase",
                "POSTGRES_DB": "portfolio_insight_kpulla6",
                "POSTGRES_USER": "santhosh_admin",
                "POSTGRES_PASSWORD": "local",
                "POSTGRES_HOST": "localhost",
                # missing supabase fields entirely
            }
        )


def test_sqlite_override_wins_even_when_supabase_config_invalid():
    target = resolve_database_target(
        {
            "DJANGO_TEST_USE_SQLITE": "1",
            "KPULLA6_DB_TARGET": "supabase",
            # intentionally incomplete cloud config
        }
    )
    assert target.mode == "sqlite"
    assert target.engine == "django.db.backends.sqlite3"
    assert target.name == ":memory:"


def test_banner_is_credential_safe(ca_file):
    target = resolve_database_target(
        {
            "KPULLA6_DB_TARGET": "supabase",
            "KPULLA6_SUPABASE_DB_NAME": "postgres",
            "KPULLA6_SUPABASE_DB_USER": "runtime_role",
            "KPULLA6_SUPABASE_DB_PASSWORD": "super-secret-password",
            "KPULLA6_SUPABASE_DB_HOST": "db.project.supabase.co",
            "KPULLA6_SUPABASE_DB_PORT": "5432",
            "KPULLA6_SUPABASE_SSL_ROOT_CERT": str(ca_file),
        }
    )
    banner = format_target_banner(target)
    assert "super-secret-password" not in banner
    assert "postgres://" not in banner
    assert "://runtime_role" not in banner
    assert "mode: supabase" in banner
    assert "host: db.project.supabase.co" in banner
    assert "sslmode: verify-full" in banner
    assert "gssencmode: disable" in banner
    assert "name: postgres" in banner
    assert "user: runtime_role" in banner


def test_django_settings_subprocess_legacy_and_sqlite(tmp_path):
    """Isolated settings import — sandbox project root has no .env."""
    sandbox = materialize_db_target_sandbox(tmp_path)
    script = tmp_path / "probe_settings.py"
    script.write_text(
        """
import os, sys
os.environ.pop("DATABASE_URL", None)
for key in list(os.environ):
    if key.startswith("KPULLA6_") or key.startswith("POSTGRES_"):
        os.environ.pop(key, None)
os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings"
os.environ["DJANGO_TEST_USE_SQLITE"] = "1"
os.environ["KPULLA6_DB_TARGET"] = "supabase"  # invalid cloud; sqlite must win
sys.path.insert(0, {backend!r})
sys.path.insert(0, {sandbox_backend!r})
import django
django.setup()
from django.conf import settings
db = settings.DATABASES["default"]
assert db["ENGINE"] == "django.db.backends.sqlite3", db
assert settings.KPULLA6_DB_TARGET_MODE == "sqlite"
print("ok")
""".format(backend=str(BACKEND_DIR), sandbox_backend=str(sandbox["backend"]))
    )
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", ""),
        "PYTHONPATH": sandbox_pythonpath(sandbox["backend"]),
    }
    # Settings load .env from the imported project root, not from cwd.
    result = subprocess.run(
        [sys.executable, str(script)],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "ok" in result.stdout


def test_django_settings_subprocess_supabase_fail_closed(tmp_path):
    sandbox = materialize_db_target_sandbox(tmp_path)
    script = tmp_path / "probe_fail.py"
    script.write_text(
        """
import os, sys
os.environ.pop("DATABASE_URL", None)
os.environ.pop("DJANGO_TEST_USE_SQLITE", None)
for key in list(os.environ):
    if key.startswith("KPULLA6_") or key.startswith("POSTGRES_"):
        os.environ.pop(key, None)
os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings"
os.environ["KPULLA6_DB_TARGET"] = "supabase"
sys.path.insert(0, {backend!r})
sys.path.insert(0, {sandbox_backend!r})
try:
    import django
    django.setup()
except Exception as exc:
    text = str(exc)
    assert "supabase" in text.lower() or "KPULLA6_SUPABASE" in text
    assert "local-secret" not in text
    assert "postgres://" not in text
    print("ok")
else:
    raise SystemExit("expected ImproperlyConfigured")
""".format(backend=str(BACKEND_DIR), sandbox_backend=str(sandbox["backend"]))
    )
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", ""),
        "PYTHONPATH": sandbox_pythonpath(sandbox["backend"]),
    }
    result = subprocess.run(
        [sys.executable, str(script)],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "ok" in result.stdout
