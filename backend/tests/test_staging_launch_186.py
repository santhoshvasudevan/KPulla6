"""Staging launcher allowed/refused behavior (#186).

Public seam: Staging launch is allowed only after the dedicated scratch
PostgreSQL identity is verified, and refused before migrations or app startup
when the target is missing, unverified, Stable/ambient, the wrong resource, or
when standard app ports are occupied.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
PYTHON = BACKEND_DIR / ".venv" / "bin" / "python3"
LAUNCHER = REPO_ROOT / "scripts" / "staging_launch.py"

from config.staging import (  # noqa: E402
    STAGING_CONTAINER,
    STAGING_DB_NAME,
    STAGING_DB_PORT,
    STAGING_DB_USER,
    STAGING_MARKER,
    STAGING_VOLUME,
    StagingDecision,
    build_staging_child_env,
    evaluate_staging_launch,
    should_load_root_dotenv,
)


def _verified_probe(**overrides):
    probe = {
        "compose_file": "docker-compose.staging.yml",
        "compose_project": "kpulla6staging",
        "container_name": STAGING_CONTAINER,
        "container_running": True,
        "volume_name": STAGING_VOLUME,
        "published_host": "127.0.0.1",
        "published_port": STAGING_DB_PORT,
        "image": "postgres:17",
        "sql_database": STAGING_DB_NAME,
        "sql_user": STAGING_DB_USER,
        "sql_marker": STAGING_MARKER,
        "sql_authenticated": True,
        "tcp_open": True,
        "compose_service": "postgres",
        "volume_project": "kpulla6staging",
        "backend_port_in_use": False,
        "frontend_port_in_use": False,
        "docs_port_in_use": False,
        "start_docs": False,
        "ambient_database_url": "",
        "ambient_db_target": "",
        "ambient_pghost": "",
        "django_settings_module": "config.settings",
        "vite_api_base_url": "",
    }
    probe.update(overrides)
    return probe


def test_verified_staging_identity_is_allowed():
    decision = evaluate_staging_launch(_verified_probe())
    assert decision == StagingDecision(allowed=True, reason="verified")


def test_missing_container_is_refused_before_startup():
    decision = evaluate_staging_launch(
        _verified_probe(container_name="", container_running=False, sql_authenticated=False)
    )
    assert decision.allowed is False
    assert "missing" in decision.reason


def test_tcp_open_without_authenticated_identity_is_refused():
    decision = evaluate_staging_launch(
        _verified_probe(sql_authenticated=False, sql_database="", sql_user="", sql_marker="")
    )
    assert decision.allowed is False
    assert "unverified" in decision.reason


def test_stable_database_name_alone_is_refused():
    decision = evaluate_staging_launch(
        _verified_probe(sql_database="portfolio_insight_kpulla6")
    )
    assert decision.allowed is False
    assert "stable" in decision.reason or "wrong" in decision.reason


def test_stable_volume_is_refused_even_if_database_name_looks_staging():
    decision = evaluate_staging_launch(
        _verified_probe(volume_name="kpulla6_postgres17_data")
    )
    assert decision.allowed is False
    assert "stable" in decision.reason or "volume" in decision.reason


def test_default_compose_file_is_refused():
    decision = evaluate_staging_launch(_verified_probe(compose_file="docker-compose.yml"))
    assert decision.allowed is False
    assert "compose" in decision.reason


def test_stable_host_port_5432_is_refused():
    decision = evaluate_staging_launch(_verified_probe(published_port="5432"))
    assert decision.allowed is False
    assert "port" in decision.reason or "stable" in decision.reason


def test_non_loopback_publish_is_refused():
    decision = evaluate_staging_launch(_verified_probe(published_host="0.0.0.0"))
    assert decision.allowed is False
    assert "loopback" in decision.reason


def test_ambient_database_url_is_refused():
    decision = evaluate_staging_launch(
        _verified_probe(ambient_database_url="postgres://santhosh_admin@localhost:5432/portfolio_insight_kpulla6")
    )
    assert decision.allowed is False
    assert "ambient" in decision.reason or "stable" in decision.reason


def test_ambient_supabase_target_is_refused():
    decision = evaluate_staging_launch(_verified_probe(ambient_db_target="supabase"))
    assert decision.allowed is False
    assert "ambient" in decision.reason or "hosted" in decision.reason


def test_ambient_pghost_is_refused():
    decision = evaluate_staging_launch(_verified_probe(ambient_pghost="db.example"))
    assert decision.allowed is False
    assert "ambient" in decision.reason


def test_alternate_django_settings_are_refused():
    decision = evaluate_staging_launch(
        _verified_probe(django_settings_module="config.local_settings")
    )
    assert decision.allowed is False
    assert "settings" in decision.reason


def test_frontend_api_override_is_refused():
    decision = evaluate_staging_launch(
        _verified_probe(vite_api_base_url="http://192.168.1.10:8000")
    )
    assert decision.allowed is False
    assert "vite" in decision.reason or "frontend" in decision.reason


def test_backend_port_collision_is_refused():
    decision = evaluate_staging_launch(_verified_probe(backend_port_in_use=True))
    assert decision.allowed is False
    assert "8000" in decision.reason or "port" in decision.reason


def test_frontend_port_collision_is_refused():
    decision = evaluate_staging_launch(_verified_probe(frontend_port_in_use=True))
    assert decision.allowed is False
    assert "5173" in decision.reason or "port" in decision.reason


def test_docs_port_collision_is_refused_only_when_docs_start():
    allowed = evaluate_staging_launch(_verified_probe(docs_port_in_use=True, start_docs=False))
    refused = evaluate_staging_launch(_verified_probe(docs_port_in_use=True, start_docs=True))
    assert allowed.allowed is True
    assert refused.allowed is False
    assert "8002" in refused.reason or "port" in refused.reason


def test_wrong_marker_is_refused_even_when_authenticated():
    decision = evaluate_staging_launch(_verified_probe(sql_marker=""))
    assert decision.allowed is False
    assert "unverified" in decision.reason or "marker" in decision.reason


def test_closed_tcp_destination_is_refused_even_when_sql_fields_look_valid():
    decision = evaluate_staging_launch(_verified_probe(tcp_open=False))
    assert decision.allowed is False
    assert "tcp" in decision.reason or "unverified" in decision.reason or "ready" in decision.reason


def test_wrong_compose_project_label_is_refused():
    decision = evaluate_staging_launch(_verified_probe(compose_project="kpulla6"))
    assert decision.allowed is False
    assert "project" in decision.reason or "compose" in decision.reason


def test_wrong_compose_service_label_is_refused():
    decision = evaluate_staging_launch(_verified_probe(compose_service="db"))
    assert decision.allowed is False
    assert "service" in decision.reason or "compose" in decision.reason


def test_wrong_volume_project_label_is_refused():
    decision = evaluate_staging_launch(_verified_probe(volume_project="kpulla6"))
    assert decision.allowed is False
    assert "volume" in decision.reason or "project" in decision.reason


def test_staging_child_env_pins_local_target_and_drops_ambient_routing():
    child = build_staging_child_env(
        {
            "PATH": "/usr/bin",
            "HOME": "/tmp",
            "DATABASE_URL": "postgres://stable@localhost:5432/portfolio_insight_kpulla6",
            "KPULLA6_DB_TARGET": "supabase",
            "PGHOST": "db.example",
            "VITE_API_BASE_URL": "http://example:8000",
            "DJANGO_SETTINGS_MODULE": "config.other",
            "POSTGRES_PASSWORD": "stable-secret",
        },
        db_password="staging-db-secret",
    )
    assert child["KPULLA6_STAGING"] == "1"
    assert child["KPULLA6_DB_TARGET"] == "local"
    assert child["KPULLA6_LOCAL_DB_NAME"] == STAGING_DB_NAME
    assert child["KPULLA6_LOCAL_DB_USER"] == STAGING_DB_USER
    assert child["KPULLA6_LOCAL_DB_HOST"] == "127.0.0.1"
    assert child["KPULLA6_LOCAL_DB_PORT"] == STAGING_DB_PORT
    assert child["KPULLA6_LOCAL_DB_PASSWORD"] == "staging-db-secret"
    assert child["DJANGO_SETTINGS_MODULE"] == "config.settings"
    assert child["VITE_API_BASE_URL"] == ""
    assert "DATABASE_URL" not in child
    assert "PGHOST" not in child
    assert "POSTGRES_PASSWORD" not in child
    assert "supabase" not in child.get("KPULLA6_DB_TARGET", "")


def test_root_dotenv_loads_only_outside_staging():
    assert should_load_root_dotenv({}) is True
    assert should_load_root_dotenv({"KPULLA6_STAGING": "1"}) is False


def test_default_makefile_dev_path_is_unchanged():
    makefile = (REPO_ROOT / "Makefile").read_text(encoding="utf-8")
    assert "with_db_target.sh" in makefile
    assert "manage.py runserver 0.0.0.0:$(BACKEND_PORT)" in makefile
    assert "docker compose up -d postgres" in makefile
    assert "staging_launch.py" in makefile


def test_stop_requires_verified_supervisor_identity():
    module = _load_launcher()
    assert module.supervisor_verified({"owner": "other"}) is False
    assert module.supervisor_verified(
        {
            "owner": "kpulla6-186-staging",
            "checkout": "/tmp/other-checkout",
            "supervisor_pid": 1,
            "supervisor_started": "never",
        }
    ) is False


@pytest.mark.skipif(not PYTHON.exists(), reason="backend venv required")
def test_launcher_check_refuses_missing_target_without_migrating(tmp_path):
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(tmp_path),
        "PYTHONPATH": str(BACKEND_DIR),
        "KPULLA6_STAGING_RUNTIME_DIR": str(tmp_path / "runtime"),
        "PATH": os.environ.get("PATH", ""),
    }
    result = subprocess.run(
        [str(PYTHON), str(LAUNCHER), "check"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    combined = f"{result.stdout}\n{result.stderr}".lower()
    assert result.returncode != 0
    assert "migrat" not in combined
    assert "runserver" not in combined
    assert "staging" in combined
    assert "password" not in combined
    assert "postgres://" not in combined


@pytest.mark.django_db
def test_seed_staging_data_creates_review_login_and_synthetic_holding():
    from django.contrib.auth import get_user_model
    from django.core.management import call_command
    from django.core.management.base import CommandError

    os.environ["KPULLA6_STAGING"] = "1"
    os.environ["KPULLA6_STAGING_LOGIN_PASSWORD"] = "staging-review-only"
    os.environ["DJANGO_TEST_USE_SQLITE"] = "1"
    try:
        call_command("seed_staging_data")
    finally:
        os.environ.pop("KPULLA6_STAGING", None)
        os.environ.pop("KPULLA6_STAGING_LOGIN_PASSWORD", None)

    user = get_user_model().objects.get(username="staging")
    assert user.check_password("staging-review-only")
    portfolio = user.portfolios.get(name="Staging Review")
    assert portfolio.transactions.filter(asset_symbol="AAPL", type="BUY").exists()

    os.environ.pop("KPULLA6_STAGING", None)
    with pytest.raises(CommandError):
        call_command("seed_staging_data")


def _load_launcher():
    import importlib.util

    spec = importlib.util.spec_from_file_location("staging_launch", LAUNCHER)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_check_and_wrong_ownership_do_not_provision_sql_or_stop(monkeypatch, tmp_path, capsys):
    module = _load_launcher()
    calls: list[list[str]] = []

    def fake_run(args, *, env=None, check=False):
        calls.append(list(args))
        command = " ".join(args)
        if args[:2] == ["docker", "context"]:
            return subprocess.CompletedProcess(args, 0, "unix:///tmp/colima.sock\n", "")
        if args[:2] == ["docker", "inspect"]:
            payload = [{
                "Name": "/kpulla6_postgres",
                "State": {"Running": True},
                "Config": {
                    "Image": "postgres:17",
                    "Labels": {
                        "com.docker.compose.project": "kpulla6",
                        "com.docker.compose.service": "postgres",
                    },
                },
                "Mounts": [{"Destination": "/var/lib/postgresql/data", "Name": "kpulla6_postgres17_data"}],
                "NetworkSettings": {"Ports": {"5432/tcp": [{"HostIp": "127.0.0.1", "HostPort": "5432"}]}},
            }]
            return subprocess.CompletedProcess(args, 0, __import__("json").dumps(payload), "")
        if args[:3] == ["docker", "volume", "inspect"]:
            return subprocess.CompletedProcess(args, 0, '{"Name":"kpulla6_postgres17_data","Labels":{}}', "")
        return subprocess.CompletedProcess(args, 1, "", "unexpected")

    monkeypatch.setattr(module, "_run", fake_run)
    monkeypatch.setattr(module, "runtime_dir", lambda: tmp_path)
    monkeypatch.setattr(module, "port_in_use", lambda port: False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("KPULLA6_DB_TARGET", raising=False)
    monkeypatch.delenv("PGHOST", raising=False)
    monkeypatch.delenv("VITE_API_BASE_URL", raising=False)
    monkeypatch.delenv("DJANGO_SETTINGS_MODULE", raising=False)

    code = module.main(["check"])
    joined = [" ".join(call) for call in calls]
    captured = capsys.readouterr()
    assert code != 0
    assert "launch failed" not in captured.err
    assert "wrong or Stable" in captured.err or "identity" in captured.err
    assert not any("compose" in call and " up" in f" {call}" for call in joined)
    assert not any(" up " in f" {call} " or call.endswith(" up") or " up -d" in call for call in joined)
    assert not any("psql" in call or "COMMENT ON DATABASE" in call for call in joined)
    assert not any(call.endswith(" stop") or " stop" in call for call in joined)


def test_start_refuses_unlabeled_volume_without_compose_or_sql(monkeypatch, tmp_path):
    module = _load_launcher()
    calls: list[list[str]] = []

    def fake_run(args, *, env=None, check=False):
        calls.append(list(args))
        if args[:2] == ["docker", "context"]:
            return subprocess.CompletedProcess(args, 0, "unix:///tmp/colima.sock\n", "")
        if args[:2] == ["docker", "inspect"]:
            payload = [{
                "Name": "/kpulla6_staging_postgres",
                "State": {"Running": False},
                "Config": {
                    "Image": "postgres:17",
                    "Labels": {
                        "com.docker.compose.project": "kpulla6staging",
                        "com.docker.compose.service": "postgres",
                    },
                },
                "Mounts": [{"Destination": "/var/lib/postgresql/data", "Name": "kpulla6_staging_postgres_data"}],
                "NetworkSettings": {"Ports": {}},
            }]
            return subprocess.CompletedProcess(args, 0, __import__("json").dumps(payload), "")
        if args[:3] == ["docker", "volume", "inspect"]:
            return subprocess.CompletedProcess(
                args,
                0,
                '{"Name":"kpulla6_staging_postgres_data","Labels":{}}',
                "",
            )
        return subprocess.CompletedProcess(args, 1, "", "unexpected")

    monkeypatch.setattr(module, "_run", fake_run)
    monkeypatch.setattr(module, "runtime_dir", lambda: tmp_path)
    monkeypatch.setattr(module, "port_in_use", lambda port: False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("KPULLA6_DB_TARGET", raising=False)
    monkeypatch.delenv("PGHOST", raising=False)
    monkeypatch.delenv("VITE_API_BASE_URL", raising=False)
    monkeypatch.delenv("DJANGO_SETTINGS_MODULE", raising=False)
    monkeypatch.delenv("DOCKER_HOST", raising=False)

    code = module.main(["start"])
    joined = [" ".join(call) for call in calls]
    assert code != 0
    assert not any("compose" in call and "up" in call for call in joined)
    assert not any("psql" in call or "COMMENT ON DATABASE" in call for call in joined)
    assert not any(" stop" in f" {call}" for call in joined)


def test_stop_without_verified_supervisor_does_not_stop_compose(monkeypatch, tmp_path):
    module = _load_launcher()
    calls: list[list[str]] = []

    def fake_run(args, *, env=None, check=False):
        calls.append(list(args))
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(module, "_run", fake_run)
    monkeypatch.setattr(module, "runtime_dir", lambda: tmp_path)
    code = module.main(["stop"])
    joined = [" ".join(call) for call in calls]
    assert code != 0
    assert not any("compose" in call and "stop" in call for call in joined)


def _clear_staging_ambient(monkeypatch):
    for key in (
        "DATABASE_URL",
        "KPULLA6_DB_TARGET",
        "PGHOST",
        "PGHOSTADDR",
        "PGSERVICE",
        "PGSERVICEFILE",
        "VITE_API_BASE_URL",
        "DJANGO_SETTINGS_MODULE",
        "DOCKER_HOST",
    ):
        monkeypatch.delenv(key, raising=False)


def test_ambient_pghostaddr_and_pgservice_are_refused_before_docker_or_sql(monkeypatch, tmp_path):
    module = _load_launcher()
    calls: list[list[str]] = []
    probes: list[str] = []

    def fake_run(args, *, env=None, check=False):
        calls.append(list(args))
        return subprocess.CompletedProcess(args, 1, "", "unexpected")

    monkeypatch.setattr(module, "_run", fake_run)
    monkeypatch.setattr(module, "runtime_dir", lambda: tmp_path)
    monkeypatch.setattr(module, "port_in_use", lambda port: False)
    monkeypatch.setattr(module, "_tcp_sql_identity", lambda password: probes.append(password) or {})
    _clear_staging_ambient(monkeypatch)
    monkeypatch.setenv("PGHOSTADDR", "203.0.113.9")
    monkeypatch.setenv("PGSERVICE", "stable-route")

    code = module.main(["check"])
    assert code != 0
    assert calls == []
    assert probes == []


def test_sql_probe_pins_hostaddr_and_ignores_ambient_libpq(monkeypatch):
    module = _load_launcher()
    seen: dict[str, object] = {}

    class FakeCursor:
        def execute(self, _sql):
            return None

        def fetchone(self):
            return ("kpulla6_staging", "kpulla6_staging", "kpulla6:#186:staging")

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    class FakeConn:
        def cursor(self):
            return FakeCursor()

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    def fake_connect(**kwargs):
        seen["kwargs"] = kwargs
        seen["PGHOSTADDR"] = os.environ.get("PGHOSTADDR")
        seen["PGSERVICE"] = os.environ.get("PGSERVICE")
        return FakeConn()

    monkeypatch.setenv("PGHOSTADDR", "203.0.113.9")
    monkeypatch.setenv("PGSERVICE", "stable-route")
    monkeypatch.setattr(module.psycopg, "connect", fake_connect)

    identity = module._tcp_sql_identity("staging-db-secret")
    assert identity["sql_authenticated"] is True
    assert seen["kwargs"]["host"] == "127.0.0.1"
    assert seen["kwargs"]["hostaddr"] == "127.0.0.1"
    assert seen["kwargs"]["port"] == 55486
    assert seen["PGHOSTADDR"] in (None, "")
    assert seen["PGSERVICE"] in (None, "")
    assert os.environ.get("PGHOSTADDR") == "203.0.113.9"
    assert os.environ.get("PGSERVICE") == "stable-route"


def test_inspect_error_is_not_treated_as_absent(monkeypatch, tmp_path):
    module = _load_launcher()
    calls: list[list[str]] = []

    def fake_run(args, *, env=None, check=False):
        calls.append(list(args))
        if args[:2] == ["docker", "context"]:
            return subprocess.CompletedProcess(args, 0, "unix:///tmp/colima.sock\n", "")
        if args[:2] == ["docker", "inspect"]:
            return subprocess.CompletedProcess(args, 1, "", "permission denied")
        return subprocess.CompletedProcess(args, 1, "", "unexpected")

    monkeypatch.setattr(module, "_run", fake_run)
    monkeypatch.setattr(module, "runtime_dir", lambda: tmp_path)
    monkeypatch.setattr(module, "port_in_use", lambda port: False)
    _clear_staging_ambient(monkeypatch)

    code = module.main(["start"])
    joined = [" ".join(call) for call in calls]
    assert code != 0
    assert not any("compose" in call and "up" in call for call in joined)
    assert not any(" stop" in f" {call}" for call in joined)


def test_extra_published_bind_refuses_before_tcp_probe(monkeypatch, tmp_path):
    module = _load_launcher()
    probes: list[str] = []

    def fake_run(args, *, env=None, check=False):
        if args[:2] == ["docker", "context"]:
            return subprocess.CompletedProcess(args, 0, "unix:///tmp/colima.sock\n", "")
        if args[:2] == ["docker", "inspect"]:
            payload = [{
                "Id": "abc123",
                "Name": "/kpulla6_staging_postgres",
                "State": {"Running": True},
                "Config": {
                    "Image": "postgres:17",
                    "Labels": {
                        "com.docker.compose.project": "kpulla6staging",
                        "com.docker.compose.service": "postgres",
                    },
                },
                "Mounts": [{
                    "Type": "volume",
                    "Name": "kpulla6_staging_postgres_data",
                    "Destination": "/var/lib/postgresql/data",
                }],
                "HostConfig": {
                    "PortBindings": {
                        "5432/tcp": [
                            {"HostIp": "127.0.0.1", "HostPort": "55486"},
                            {"HostIp": "0.0.0.0", "HostPort": "55486"},
                        ]
                    }
                },
                "NetworkSettings": {
                    "Ports": {
                        "5432/tcp": [
                            {"HostIp": "127.0.0.1", "HostPort": "55486"},
                            {"HostIp": "0.0.0.0", "HostPort": "55486"},
                        ]
                    }
                },
            }]
            return subprocess.CompletedProcess(args, 0, __import__("json").dumps(payload), "")
        if args[:3] == ["docker", "volume", "inspect"]:
            return subprocess.CompletedProcess(
                args,
                0,
                '{"Name":"kpulla6_staging_postgres_data","Driver":"local","Labels":{"com.docker.compose.project":"kpulla6staging"}}',
                "",
            )
        return subprocess.CompletedProcess(args, 1, "", "unexpected")

    monkeypatch.setattr(module, "_run", fake_run)
    monkeypatch.setattr(module, "runtime_dir", lambda: tmp_path)
    monkeypatch.setattr(module, "port_in_use", lambda port: port == 55486)
    monkeypatch.setattr(module, "_tcp_sql_identity", lambda password: probes.append(password) or {})
    monkeypatch.setattr(module, "db_password", lambda create: "staging-db-secret")
    _clear_staging_ambient(monkeypatch)
    (tmp_path / "db_password").write_text("staging-db-secret\n", encoding="utf-8")

    code = module.main(["check"])
    assert code != 0
    assert probes == []


def test_stop_signals_only_verified_supervisor_and_ignores_forged_pgids(monkeypatch, tmp_path):
    module = _load_launcher()
    kills: list[tuple[str, int, int]] = []
    state = {
        "owner": "kpulla6-186-staging",
        "checkout": str(REPO_ROOT),
        "supervisor_pid": 4242,
        "supervisor_started": "verified-start",
        "backend_pgid": 1111,
        "frontend_pgid": 2222,
        "container_id": "owned-container-id",
    }
    (tmp_path / "state.json").write_text(__import__("json").dumps(state), encoding="utf-8")

    alive = {"supervisor": True}

    def fake_kill(pid, sig):
        kills.append(("kill", int(pid), int(sig)))
        if int(pid) == 4242:
            alive["supervisor"] = False

    monkeypatch.setattr(module, "runtime_dir", lambda: tmp_path)
    monkeypatch.setattr(module, "supervisor_verified", lambda payload: payload.get("supervisor_pid") == 4242)
    monkeypatch.setattr(
        module,
        "_pid_start",
        lambda pid: "verified-start" if pid == 4242 and alive["supervisor"] else "",
    )
    monkeypatch.setattr(module.os, "kill", fake_kill)
    monkeypatch.setattr(
        module.os,
        "killpg",
        lambda pgid, sig: kills.append(("killpg", int(pgid), int(sig))),
    )
    monkeypatch.setattr(module, "stop_verified_container", lambda: kills.append(("container", 0, 0)) or 0)
    monkeypatch.setattr(module.time, "sleep", lambda _seconds: None)

    code = module.main(["stop"])
    assert code == 0
    assert ("kill", 4242, int(__import__("signal").SIGTERM)) in kills
    assert not any(kind == "killpg" for kind, _pid, _sig in kills)
    assert not any(pid in {1111, 2222} for _kind, pid, _sig in kills)
    assert not any(kind == "container" for kind, _pid, _sig in kills)


def test_seed_refuses_non_sqlite_connection_even_with_staging_flag(monkeypatch):
    from django.core.management.base import CommandError
    from portfolios.management.commands.seed_staging_data import assert_staging_write_target

    class FakeConnection:
        vendor = "postgresql"
        settings_dict = {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": "portfolio_insight_kpulla6",
            "USER": "santhosh_admin",
            "HOST": "127.0.0.1",
            "PORT": "5432",
        }

    monkeypatch.setenv("KPULLA6_STAGING", "1")
    monkeypatch.setenv("DJANGO_TEST_USE_SQLITE", "1")
    monkeypatch.setenv("KPULLA6_LOCAL_DB_NAME", "kpulla6_staging")
    with pytest.raises(CommandError):
        assert_staging_write_target(FakeConnection())
