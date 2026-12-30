"""Stable launcher allowed/refused behavior (#187).

Public seam: Stable launch is allowed only after the dedicated worktree pin,
approved main commit, and existing local PostgreSQL 17 identity are verified.
Pending, unknown, or newer migration history is refused before app startup.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
LAUNCHER = REPO_ROOT / "scripts" / "stable_launch.py"

APPROVED = "255a4c62fb702e49edf2f39713d37bdb51123fd6"


def _load():
    spec = importlib.util.spec_from_file_location("stable_launch", LAUNCHER)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules["stable_launch"] = module
    spec.loader.exec_module(module)
    return module


def _verified_probe(**overrides):
    probe = {
        "stable_path": "/tmp/KPulla6-stable",
        "expected_stable_path": "/tmp/KPulla6-stable",
        "invoked_from_primary": True,
        "git_head": APPROVED,
        "approved_commit": APPROVED,
        "git_branch": "main",
        "git_dirty_tracked": False,
        "git_common_dir_matches": True,
        "container_name": "kpulla6_postgres",
        "container_id": "abc123",
        "container_image": "postgres:17",
        "volume_name": "kpulla6_postgres17_data",
        "published_port": "5432",
        "sql_authenticated": True,
        "sql_database": "portfolio_insight_kpulla6",
        "sql_user": "santhosh_admin",
        "server_version": "17.4",
        "migrations_pending": [],
        "migrations_unknown": [],
        "backend_port_in_use": False,
        "frontend_port_in_use": False,
        "ambient_database_url": "",
        "ambient_db_target": "",
        "ambient_pghost": "",
        "ambient_pg_routing": "",
        "django_settings_module": "config.settings",
        "compose_up_requested": False,
        "stable_root_dotenv": False,
        "configured_db_name": "portfolio_insight_kpulla6",
        "configured_db_user": "santhosh_admin",
        "volume_type": "volume",
        "volume_inspect_name": "kpulla6_postgres17_data",
        "extra_mapped_ports": False,
    }
    probe.update(overrides)
    return probe


def test_verified_stable_identity_is_allowed():
    module = _load()
    decision = module.evaluate_stable_launch(_verified_probe())
    assert decision.allowed is True
    assert decision.reason == "verified"


def test_wrong_commit_is_refused_before_startup():
    module = _load()
    decision = module.evaluate_stable_launch(
        _verified_probe(git_head="ffffffffffffffffffffffffffffffffffffffff")
    )
    assert decision.allowed is False
    assert "commit" in decision.reason or "pin" in decision.reason


def test_non_main_branch_is_refused():
    module = _load()
    decision = module.evaluate_stable_launch(_verified_probe(git_branch="local/dboptim-live-pre-174"))
    assert decision.allowed is False
    assert "main" in decision.reason or "branch" in decision.reason


def test_dirty_tracked_stable_checkout_is_refused():
    module = _load()
    decision = module.evaluate_stable_launch(_verified_probe(git_dirty_tracked=True))
    assert decision.allowed is False
    assert "clean" in decision.reason or "dirty" in decision.reason


def test_wrong_worktree_path_is_refused():
    module = _load()
    decision = module.evaluate_stable_launch(
        _verified_probe(stable_path="/tmp/KPulla6")
    )
    assert decision.allowed is False
    assert "worktree" in decision.reason or "stable" in decision.reason


def test_launch_from_stable_checkout_is_refused():
    module = _load()
    decision = module.evaluate_stable_launch(_verified_probe(invoked_from_primary=False))
    assert decision.allowed is False
    assert "primary" in decision.reason


def test_missing_container_is_refused_before_startup():
    module = _load()
    decision = module.evaluate_stable_launch(
        _verified_probe(container_name="", container_id="", sql_authenticated=False)
    )
    assert decision.allowed is False
    assert "missing" in decision.reason or "container" in decision.reason


def test_postgres_16_image_is_refused():
    module = _load()
    decision = module.evaluate_stable_launch(_verified_probe(container_image="postgres:16"))
    assert decision.allowed is False
    assert "17" in decision.reason or "image" in decision.reason


def test_wrong_volume_is_refused():
    module = _load()
    decision = module.evaluate_stable_launch(
        _verified_probe(volume_name="kpulla6_postgres_data")
    )
    assert decision.allowed is False
    assert "volume" in decision.reason


def test_staging_database_name_is_refused():
    module = _load()
    decision = module.evaluate_stable_launch(_verified_probe(sql_database="kpulla6_staging"))
    assert decision.allowed is False
    assert "database" in decision.reason or "identity" in decision.reason


def test_unauthenticated_sql_is_refused():
    module = _load()
    decision = module.evaluate_stable_launch(
        _verified_probe(sql_authenticated=False, sql_database="", sql_user="")
    )
    assert decision.allowed is False
    assert "unverified" in decision.reason or "authenticated" in decision.reason


def test_pending_migrations_are_refused_before_startup():
    module = _load()
    decision = module.evaluate_stable_launch(
        _verified_probe(migrations_pending=["portfolios.0009_future"])
    )
    assert decision.allowed is False
    assert "pending" in decision.reason or "migration" in decision.reason


def test_unknown_or_newer_migrations_are_refused_before_startup():
    module = _load()
    decision = module.evaluate_stable_launch(
        _verified_probe(migrations_unknown=["transactions.0020_local_only"])
    )
    assert decision.allowed is False
    assert "unknown" in decision.reason or "newer" in decision.reason or "migration" in decision.reason


def test_postgres_16_server_version_is_refused():
    module = _load()
    decision = module.evaluate_stable_launch(_verified_probe(server_version="16.4"))
    assert decision.allowed is False
    assert "17" in decision.reason or "version" in decision.reason


def test_ambient_database_url_is_refused():
    module = _load()
    decision = module.evaluate_stable_launch(
        _verified_probe(
            ambient_database_url="postgres://cloud@db.example:5432/postgres"
        )
    )
    assert decision.allowed is False
    assert "ambient" in decision.reason


def test_ambient_supabase_target_is_refused():
    module = _load()
    decision = module.evaluate_stable_launch(_verified_probe(ambient_db_target="supabase"))
    assert decision.allowed is False
    assert "ambient" in decision.reason or "hosted" in decision.reason


def test_ambient_pghost_is_refused():
    module = _load()
    decision = module.evaluate_stable_launch(_verified_probe(ambient_pghost="db.example"))
    assert decision.allowed is False
    assert "ambient" in decision.reason


def test_backend_port_collision_is_refused():
    module = _load()
    decision = module.evaluate_stable_launch(_verified_probe(backend_port_in_use=True))
    assert decision.allowed is False
    assert "8000" in decision.reason or "port" in decision.reason


def test_frontend_port_collision_is_refused():
    module = _load()
    decision = module.evaluate_stable_launch(_verified_probe(frontend_port_in_use=True))
    assert decision.allowed is False
    assert "5173" in decision.reason or "port" in decision.reason


def test_compose_up_is_refused():
    module = _load()
    decision = module.evaluate_stable_launch(_verified_probe(compose_up_requested=True))
    assert decision.allowed is False
    assert "compose" in decision.reason


def test_migration_compare_refuses_pending_and_unknown():
    module = _load()
    pending, unknown = module.compare_migration_history(
        disk=[("portfolios", "0001_initial"), ("portfolios", "0002_next")],
        applied=[("portfolios", "0001_initial"), ("transactions", "0099_newer")],
    )
    assert pending == ["portfolios.0002_next"]
    assert unknown == ["transactions.0099_newer"]


def test_child_env_pins_loopback_postgres_and_drops_ambient_routing():
    module = _load()
    child = module.build_stable_child_env(
        {
            "PATH": "/usr/bin",
            "HOME": "/tmp",
            "DATABASE_URL": "postgres://cloud@db.example:5432/postgres",
            "KPULLA6_DB_TARGET": "supabase",
            "PGHOST": "db.example",
            "VITE_API_BASE_URL": "http://example:8000",
            "DJANGO_SETTINGS_MODULE": "config.other",
            "POSTGRES_PASSWORD": "ambient-secret",
        },
        db_name="portfolio_insight_kpulla6",
        db_user="santhosh_admin",
        db_password="stable-db-secret",
    )
    assert child["KPULLA6_DB_TARGET"] == "local"
    assert child["KPULLA6_LOCAL_DB_NAME"] == "portfolio_insight_kpulla6"
    assert child["KPULLA6_LOCAL_DB_USER"] == "santhosh_admin"
    assert child["KPULLA6_LOCAL_DB_PASSWORD"] == "stable-db-secret"
    assert child["KPULLA6_LOCAL_DB_HOST"] == "127.0.0.1"
    assert child["KPULLA6_LOCAL_DB_PORT"] == "5432"
    assert child["DJANGO_SETTINGS_MODULE"] == "config.settings"
    assert child["PYTHON_DOTENV_DISABLED"] == "1"
    assert "DATABASE_URL" not in child
    assert "PGHOST" not in child
    assert "POSTGRES_PASSWORD" not in child
    assert "KPULLA6_STAGING" not in child
    frontend = module.build_stable_frontend_env(
        {
            "PATH": "/usr/bin",
            "HOME": "/tmp",
            "KPULLA6_LOCAL_DB_PASSWORD": "stable-db-secret",
            "POSTGRES_PASSWORD": "stable-db-secret",
        }
    )
    assert "KPULLA6_LOCAL_DB_PASSWORD" not in frontend
    assert "POSTGRES_PASSWORD" not in frontend
    assert frontend["VITE_API_BASE_URL"] == ""
    assert "KPULLA6_SUPABASE_DB_PASSWORD" not in frontend


def test_launcher_source_does_not_compose_up_or_migrate():
    source = LAUNCHER.read_text(encoding="utf-8")
    assert "docker compose up" not in source
    assert "manage.py\", \"migrate" not in source
    assert "manage.py migrate" not in source
    assert "make db" not in source
    assert "make dev" not in source


def _container_inspect(
    *,
    running=False,
    volume="kpulla6_postgres17_data",
    image="postgres:17",
    db_name="portfolio_insight_kpulla6",
    db_user="santhosh_admin",
    extra_ports=False,
    host_port="5432",
):
    bindings = {"5432/tcp": [{"HostIp": "", "HostPort": host_port}]}
    if extra_ports:
        bindings["9999/tcp"] = [{"HostIp": "127.0.0.1", "HostPort": "9999"}]
    live_ports = {"5432/tcp": [{"HostIp": "0.0.0.0", "HostPort": host_port}]} if running else {}
    return {
        "Id": "abc123containerid",
        "Name": "/kpulla6_postgres",
        "Config": {
            "Image": image,
            "Env": [
                f"POSTGRES_DB={db_name}",
                f"POSTGRES_USER={db_user}",
                "POSTGRES_PASSWORD=test-secret",
            ],
        },
        "State": {"Running": running},
        "HostConfig": {"PortBindings": bindings},
        "NetworkSettings": {"Ports": live_ports},
        "Mounts": [
            {
                "Type": "volume",
                "Name": volume,
                "Destination": "/var/lib/postgresql/data",
            }
        ],
    }


def _patch_collect(module, monkeypatch, *, git_head=APPROVED, inspect=None, occupied=()):
    calls = {"start": 0, "sql": 0, "stop": 0}
    inspect = inspect or _container_inspect(running=False)

    def fake_git(args, cwd):
        if args[:2] == ["rev-parse", "HEAD"]:
            return git_head
        if args[:2] == ["branch", "--show-current"]:
            return "main"
        if args[:1] == ["status"]:
            return ""
        if args[:2] == ["rev-parse", "--path-format=absolute"]:
            return "/tmp/shared.git"
        raise AssertionError(args)

    def fake_inspect(args, missing_ok=False):
        if args[:3] == ["docker", "volume", "inspect"]:
            return {"Name": "kpulla6_postgres17_data", "Driver": "local"}
        return dict(inspect)

    def fake_start(container_id):
        calls["start"] += 1
        inspect["State"] = {"Running": True}
        inspect["NetworkSettings"] = {
            "Ports": {"5432/tcp": [{"HostIp": "0.0.0.0", "HostPort": "5432"}]}
        }

    def fake_sql(*_args, **_kwargs):
        calls["sql"] += 1
        return {
            "sql_authenticated": True,
            "sql_database": "portfolio_insight_kpulla6",
            "sql_user": "santhosh_admin",
            "server_version": "17.4",
            "applied": [("portfolios", "0001_initial")],
        }

    monkeypatch.setattr(module, "require_local_docker", lambda: "unix:///tmp/docker.sock")
    monkeypatch.setattr(module, "_git", fake_git)
    monkeypatch.setattr(module, "_inspect_json", fake_inspect)
    monkeypatch.setattr(module, "docker_start_container", fake_start)
    monkeypatch.setattr(module, "wait_container_ready", lambda _cid: None)
    monkeypatch.setattr(module, "assert_configured_role_exists", lambda *_a, **_k: None)
    monkeypatch.setattr(module, "read_only_database_probe", fake_sql)
    monkeypatch.setattr(
        module,
        "collect_disk_migrations",
        lambda *_a, **_k: [("portfolios", "0001_initial")],
    )
    monkeypatch.setattr(module, "port_in_use", lambda port: port in occupied)
    monkeypatch.setattr(module, "STABLE_PYTHON", Path(__file__))
    dotenv = REPO_ROOT / "tmp" / f"stable-test-local-{os.getpid()}.env"
    dotenv.parent.mkdir(parents=True, exist_ok=True)
    dotenv.write_text("KPULLA6_DB_TARGET=local\n", encoding="utf-8")
    monkeypatch.setattr(module, "PRIMARY_DOTENV", dotenv)
    monkeypatch.chdir(REPO_ROOT)
    for key in list(__import__("os").environ):
        if key.startswith("PG") or key.startswith("KPULLA6_") or key.startswith("POSTGRES_"):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("DJANGO_SETTINGS_MODULE", raising=False)
    return calls


def test_bad_checkout_does_not_start_docker_or_sql(monkeypatch):
    module = _load()
    calls = _patch_collect(module, monkeypatch, git_head="f" * 40)
    with pytest.raises(module.StableRefused):
        module.collect_probe(require_free_ports=False, start_container=True)
    assert calls["start"] == 0
    assert calls["sql"] == 0


def test_ambient_pg_routing_does_not_start_docker_or_sql(monkeypatch):
    module = _load()
    calls = _patch_collect(module, monkeypatch)
    monkeypatch.setenv("PGHOSTADDR", "203.0.113.10")
    with pytest.raises(module.StableRefused):
        module.collect_probe(require_free_ports=False, start_container=True)
    assert calls["start"] == 0
    assert calls["sql"] == 0


def test_wrong_volume_identity_does_not_start_or_sql(monkeypatch):
    module = _load()
    calls = _patch_collect(
        module,
        monkeypatch,
        inspect=_container_inspect(volume="kpulla6_postgres_data"),
    )
    with pytest.raises(module.StableRefused):
        module.collect_probe(require_free_ports=False, start_container=True)
    assert calls["start"] == 0
    assert calls["sql"] == 0


def test_wrong_database_name_does_not_sql(monkeypatch):
    module = _load()
    calls = _patch_collect(
        module,
        monkeypatch,
        inspect=_container_inspect(running=True, db_name="kpulla6_staging"),
    )
    with pytest.raises(module.StableRefused):
        module.collect_probe(require_free_ports=False, start_container=True)
    assert calls["sql"] == 0


def test_occupied_start_port_does_not_start_docker(monkeypatch):
    module = _load()
    calls = _patch_collect(module, monkeypatch, occupied=(8000,))
    with pytest.raises(module.StableRefused):
        module.collect_probe(require_free_ports=True, start_container=True)
    assert calls["start"] == 0
    assert calls["sql"] == 0


def test_failed_readiness_records_start_and_restores_stopped_container(monkeypatch):
    module = _load()
    calls = _patch_collect(module, monkeypatch)
    stopped = []

    def fail_ready(_cid):
        raise module.StableRefused("verified Stable database container did not become ready")

    monkeypatch.setattr(module, "wait_container_ready", fail_ready)
    monkeypatch.setattr(
        module,
        "stop_verified_container",
        lambda container_id: stopped.append(container_id),
    )
    with pytest.raises(module.StableRefused):
        module.collect_probe(require_free_ports=False, start_container=True)
    assert calls["start"] == 1
    assert module._STARTED_CONTAINER_ID == "abc123containerid"
    module.restore_container_if_started()
    assert stopped == ["abc123containerid"]
    assert calls["sql"] == 0


def test_frontend_env_has_no_database_secrets():
    module = _load()
    frontend = module.build_stable_frontend_env(
        {"PATH": "/usr/bin", "HOME": "/tmp", "LANG": "C"}
    )
    joined = " ".join(frontend)
    assert "PASSWORD" not in joined
    assert "KPULLA6_LOCAL_DB" not in joined
    assert "POSTGRES_" not in joined


def test_stale_supervisor_is_not_signaled(monkeypatch, tmp_path):
    module = _load()
    runtime = tmp_path / "stable"
    runtime.mkdir()
    state = {
        "owner": module.OWNER,
        "checkout": str(module.PRIMARY_ROOT),
        "supervisor_pid": 424242,
        "supervisor_started": "Mon Jan  1 00:00:00 2001",
    }
    path = runtime / "state.json"
    path.write_text(__import__("json").dumps(state) + "\n", encoding="utf-8")
    killed = []
    monkeypatch.setattr(module, "RUNTIME_DIR", runtime)
    monkeypatch.setattr(module, "_pid_start", lambda _pid: "Mon Jan  1 00:00:00 2001")
    monkeypatch.setattr(module, "_pid_command", lambda _pid: "python other.py")
    monkeypatch.setattr(module, "_pid_cwd", lambda _pid: str(module.PRIMARY_ROOT))
    monkeypatch.setattr(module.os, "kill", lambda pid, _sig: killed.append(pid))
    assert module.stop_owned() == 2
    assert killed == []


def test_sql_user_mismatch_is_refused():
    module = _load()
    decision = module.evaluate_stable_launch(
        _verified_probe(sql_user="someone_else", configured_db_user="santhosh_admin")
    )
    assert decision.allowed is False
    assert "user" in decision.reason or "role" in decision.reason or "identity" in decision.reason


def test_refusal_banner_handles_absent_server_version(capsys):
    module = _load()
    module.print_banner(_verified_probe(server_version="", sql_authenticated=False))
    out = capsys.readouterr().out
    assert "server:" in out
    assert "PostgreSQL" in out


def test_disk_migration_env_uses_sqlite(monkeypatch):
    module = _load()
    seen = {}

    def fake_run(args, cwd=None, env=None):
        seen["env"] = dict(env or {})

        class Result:
            returncode = 0
            stdout = "portfolios.0001_initial\n"
            stderr = ""

        return Result()

    monkeypatch.setattr(module, "_run", fake_run)
    found = module.collect_disk_migrations(Path("/tmp/python"))
    assert found == [("portfolios", "0001_initial")]
    assert seen["env"]["DJANGO_TEST_USE_SQLITE"] == "1"
    assert "KPULLA6_LOCAL_DB_PASSWORD" not in seen["env"]
    assert "POSTGRES_PASSWORD" not in seen["env"]


APPROVED_CALLBACK = "http://localhost:8000/accounts/google/login/callback/"


def _write_dotenv(path: Path, lines: list[str]) -> Path:
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_google_oauth_loads_only_approved_keys_without_mutating_environ(tmp_path, monkeypatch):
    module = _load()
    dotenv = _write_dotenv(
        tmp_path / "synthetic.env",
        [
            "GOOGLE_CLIENT_ID=synthetic-client-id.apps.googleusercontent.com",
            "GOOGLE_CLIENT_SECRET=synthetic-google-secret",
            "DATABASE_URL=postgres://cloud@db.example:5432/postgres",
            "PGHOST=db.example",
            "KPULLA6_DB_TARGET=supabase",
            "OTHER=should-not-expand",
            "INTERPOLATION_BAIT=${OTHER}",
        ],
    )
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "ambient-should-stay")
    before = dict(__import__("os").environ)
    loaded = module.load_stable_google_oauth(dotenv)
    after = dict(__import__("os").environ)
    assert loaded["enabled"] is True
    assert loaded["GOOGLE_CLIENT_ID"] == "synthetic-client-id.apps.googleusercontent.com"
    assert loaded["GOOGLE_CLIENT_SECRET"] == "synthetic-google-secret"
    assert loaded["GOOGLE_OAUTH_CALLBACK_URL"] == APPROVED_CALLBACK
    assert after == before
    assert "DATABASE_URL" not in loaded
    assert "PGHOST" not in loaded
    assert "KPULLA6_DB_TARGET" not in loaded


def test_google_oauth_credentials_go_only_to_backend_env(tmp_path):
    module = _load()
    dotenv = _write_dotenv(
        tmp_path / "synthetic.env",
        [
            "GOOGLE_CLIENT_ID=synthetic-client-id.apps.googleusercontent.com",
            "GOOGLE_CLIENT_SECRET=synthetic-google-secret",
            f"GOOGLE_OAUTH_CALLBACK_URL={APPROVED_CALLBACK}",
            "DATABASE_URL=postgres://cloud@db.example:5432/postgres",
            "PGHOSTADDR=203.0.113.10",
        ],
    )
    backend = module.build_stable_child_env(
        {"PATH": "/usr/bin", "HOME": "/tmp"},
        db_name="portfolio_insight_kpulla6",
        db_user="santhosh_admin",
        db_password="stable-db-secret",
    )
    backend = module.apply_stable_google_oauth(backend, module.load_stable_google_oauth(dotenv))
    frontend = module.build_stable_frontend_env({"PATH": "/usr/bin", "HOME": "/tmp"})
    disk = module.disk_migration_env({"PATH": "/usr/bin", "HOME": "/tmp"})
    assert backend["GOOGLE_CLIENT_ID"] == "synthetic-client-id.apps.googleusercontent.com"
    assert backend["GOOGLE_CLIENT_SECRET"] == "synthetic-google-secret"
    assert backend["GOOGLE_OAUTH_CALLBACK_URL"] == APPROVED_CALLBACK
    assert backend["KPULLA6_LOCAL_DB_HOST"] == "127.0.0.1"
    assert backend["KPULLA6_DB_TARGET"] == "local"
    assert "DATABASE_URL" not in backend
    assert "PGHOSTADDR" not in backend
    for env in (frontend, disk):
        assert "GOOGLE_CLIENT_ID" not in env
        assert "GOOGLE_CLIENT_SECRET" not in env
        assert "GOOGLE_OAUTH_CALLBACK_URL" not in env
        assert "synthetic-google-secret" not in " ".join(env.values())


def test_missing_google_pair_leaves_backend_without_oauth_keys(tmp_path):
    module = _load()
    dotenv = _write_dotenv(tmp_path / "synthetic.env", ["DATABASE_URL=postgres://unused"])
    loaded = module.load_stable_google_oauth(dotenv)
    backend = module.apply_stable_google_oauth(
        module.build_stable_child_env(
            {"PATH": "/usr/bin", "HOME": "/tmp"},
            db_name="portfolio_insight_kpulla6",
            db_user="santhosh_admin",
            db_password="stable-db-secret",
        ),
        loaded,
    )
    assert loaded["enabled"] is False
    assert "GOOGLE_CLIENT_ID" not in backend
    assert "GOOGLE_CLIENT_SECRET" not in backend
    assert backend["KPULLA6_DB_TARGET"] == "local"


def test_partial_or_placeholder_google_pair_is_not_forwarded(tmp_path):
    module = _load()
    partial = _write_dotenv(
        tmp_path / "partial.env",
        ["GOOGLE_CLIENT_ID=synthetic-client-id.apps.googleusercontent.com"],
    )
    placeholder = _write_dotenv(
        tmp_path / "placeholder.env",
        [
            "OTHER=expanded-secret",
            "GOOGLE_CLIENT_ID=${OTHER}",
            "GOOGLE_CLIENT_SECRET=synthetic-google-secret",
        ],
    )
    for path in (partial, placeholder):
        loaded = module.load_stable_google_oauth(path)
        backend = module.apply_stable_google_oauth({"PATH": "/usr/bin"}, loaded)
        assert loaded["enabled"] is False
        assert "GOOGLE_CLIENT_ID" not in backend
        assert "GOOGLE_CLIENT_SECRET" not in backend
        assert "expanded-secret" not in loaded.get("reason", "")
        assert "synthetic-google-secret" not in loaded.get("reason", "")


def test_non_approved_google_callback_is_not_forwarded(tmp_path):
    module = _load()
    dotenv = _write_dotenv(
        tmp_path / "callback.env",
        [
            "GOOGLE_CLIENT_ID=synthetic-client-id.apps.googleusercontent.com",
            "GOOGLE_CLIENT_SECRET=synthetic-google-secret",
            "GOOGLE_OAUTH_CALLBACK_URL=http://127.0.0.1:8000/accounts/google/login/callback/",
        ],
    )
    loaded = module.load_stable_google_oauth(dotenv)
    backend = module.apply_stable_google_oauth({"PATH": "/usr/bin"}, loaded)
    assert loaded["enabled"] is False
    assert "callback" in loaded["reason"]
    assert "GOOGLE_CLIENT_SECRET" not in backend
    assert "127.0.0.1" not in loaded["reason"]


def test_google_oauth_banner_reports_status_without_values(capsys, tmp_path):
    module = _load()
    dotenv = _write_dotenv(
        tmp_path / "synthetic.env",
        [
            "GOOGLE_CLIENT_ID=synthetic-client-id.apps.googleusercontent.com",
            "GOOGLE_CLIENT_SECRET=synthetic-google-secret",
        ],
    )
    module.print_google_oauth_status(module.load_stable_google_oauth(dotenv))
    out = capsys.readouterr().out
    assert "google oauth: enabled" in out
    assert "synthetic-client-id" not in out
    assert "synthetic-google-secret" not in out
    assert APPROVED_CALLBACK.split("/")[2] in out or "localhost" in out


def test_stable_settings_handshake_uses_synthetic_google_credentials():
    module = _load()
    python = module.STABLE_PYTHON
    if not python.exists():
        pytest.skip("Stable backend environment is missing")
    helper = (
        "import os, django\n"
        "os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')\n"
        "django.setup()\n"
        "from django.conf import settings\n"
        "print('id_set=' + str(bool(settings.GOOGLE_CLIENT_ID)))\n"
        "print('secret_set=' + str(bool(settings.GOOGLE_CLIENT_SECRET)))\n"
        "print('callback=' + settings.GOOGLE_OAUTH_CALLBACK_URL)\n"
        "print('provider=' + str(bool(settings.SOCIALACCOUNT_PROVIDERS['google']['APP']['client_id'])))\n"
    )
    env = module.disk_migration_env({"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "")})
    env["GOOGLE_CLIENT_ID"] = "synthetic-client-id.apps.googleusercontent.com"
    env["GOOGLE_CLIENT_SECRET"] = "synthetic-google-secret"
    env["GOOGLE_OAUTH_CALLBACK_URL"] = APPROVED_CALLBACK
    result = __import__("subprocess").run(
        [str(python), "-c", helper],
        cwd=str(module.STABLE_ROOT / "backend"),
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "id_set=True" in result.stdout
    assert "secret_set=True" in result.stdout
    assert f"callback={APPROVED_CALLBACK}" in result.stdout
    assert "provider=True" in result.stdout
    assert "synthetic-google-secret" not in result.stdout
    assert "synthetic-google-secret" not in result.stderr


IRELAND_HOST = "db.kaixdstiwauzkvbwtbga.supabase.co"


def _write_ca_cert(path: Path) -> Path:
    import subprocess

    key = path.with_suffix(".key")
    result = subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-keyout",
            str(key),
            "-out",
            str(path),
            "-days",
            "1",
            "-nodes",
            "-subj",
            "/CN=stable-test-ca",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    return path


def _supabase_dotenv(path: Path, cert: Path, **overrides) -> Path:
    values = {
        "KPULLA6_DB_TARGET": "supabase",
        "KPULLA6_SUPABASE_DB_NAME": "postgres",
        "KPULLA6_SUPABASE_DB_USER": "stable_runtime",
        "KPULLA6_SUPABASE_DB_PASSWORD": "synthetic-supabase-secret",
        "KPULLA6_SUPABASE_DB_HOST": IRELAND_HOST,
        "KPULLA6_SUPABASE_DB_PORT": "5432",
        "KPULLA6_SUPABASE_SSL_ROOT_CERT": str(cert),
        "KPULLA6_SUPABASE_BACKUP_DB_USER": "backup_role",
        "KPULLA6_SUPABASE_BACKUP_DB_PASSWORD": "synthetic-backup-secret",
    }
    values.update(overrides)
    return _write_dotenv(path, [f"{key}={value}" for key, value in values.items()])


def test_missing_primary_db_target_is_refused(tmp_path):
    module = _load()
    dotenv = _write_dotenv(tmp_path / "missing.env", ["GOOGLE_CLIENT_ID=unused"])
    with pytest.raises(module.StableRefused) as exc:
        module.load_stable_db_target(dotenv, ambient_target="")
    assert "missing" in str(exc.value)
    assert "synthetic" not in str(exc.value)


def test_invalid_primary_db_target_is_refused(tmp_path):
    module = _load()
    dotenv = _write_dotenv(tmp_path / "invalid.env", ["KPULLA6_DB_TARGET=hosted"])
    with pytest.raises(module.StableRefused) as exc:
        module.load_stable_db_target(dotenv, ambient_target="")
    assert "invalid" in str(exc.value)


def test_conflicting_ambient_db_target_is_refused(tmp_path):
    module = _load()
    dotenv = _write_dotenv(tmp_path / "local.env", ["KPULLA6_DB_TARGET=local"])
    with pytest.raises(module.StableRefused) as exc:
        module.load_stable_db_target(dotenv, ambient_target="supabase")
    assert "conflict" in str(exc.value) or "ambient" in str(exc.value)


def test_supabase_loader_keeps_runtime_keys_and_drops_backup_creds(tmp_path):
    module = _load()
    cert = _write_ca_cert(tmp_path / "ca.crt")
    dotenv = _supabase_dotenv(tmp_path / "supabase.env", cert)
    loaded = module.load_stable_db_target(dotenv, ambient_target="")
    assert loaded["KPULLA6_DB_TARGET"] == "supabase"
    assert loaded["KPULLA6_SUPABASE_DB_HOST"] == IRELAND_HOST
    assert loaded["KPULLA6_SUPABASE_SSL_ROOT_CERT"] == str(cert.resolve())
    assert "KPULLA6_SUPABASE_BACKUP_DB_PASSWORD" not in loaded
    child = module.build_stable_supabase_child_env(
        {"PATH": "/usr/bin", "HOME": "/tmp"},
        loaded,
    )
    frontend = module.build_stable_frontend_env({"PATH": "/usr/bin", "HOME": "/tmp"})
    assert child["KPULLA6_DB_TARGET"] == "supabase"
    assert child["KPULLA6_SUPABASE_DB_PASSWORD"] == "synthetic-supabase-secret"
    assert "KPULLA6_SUPABASE_BACKUP_DB_PASSWORD" not in child
    assert "KPULLA6_LOCAL_DB_PASSWORD" not in child
    assert "synthetic-supabase-secret" not in " ".join(frontend.values())
    assert "KPULLA6_SUPABASE_DB_PASSWORD" not in frontend


def test_relative_supabase_cert_resolves_against_primary_root(tmp_path):
    module = _load()
    cert_dir = tmp_path / "certs"
    cert_dir.mkdir()
    cert = _write_ca_cert(cert_dir / "ca.crt")
    resolved = module.resolve_primary_cert_path("certs/ca.crt", primary_root=tmp_path)
    assert resolved == str(cert.resolve())


def test_non_ireland_supabase_host_is_refused(tmp_path):
    module = _load()
    cert = _write_ca_cert(tmp_path / "ca.crt")
    dotenv = _supabase_dotenv(
        tmp_path / "pooler.env",
        cert,
        KPULLA6_SUPABASE_DB_HOST="aws-0-eu-west-1.pooler.supabase.com",
    )
    loaded = module.load_stable_db_target(dotenv, ambient_target="")
    with pytest.raises(module.StableRefused) as exc:
        module.resolve_stable_database_target(loaded)
    assert "Ireland" in str(exc.value)
    assert "synthetic-supabase-secret" not in str(exc.value)


def test_supabase_probe_skips_docker_and_local_sql(tmp_path, monkeypatch):
    module = _load()
    cert = _write_ca_cert(tmp_path / "ca.crt")
    dotenv = _supabase_dotenv(tmp_path / "supabase.env", cert)
    monkeypatch.setattr(module, "PRIMARY_DOTENV", dotenv)
    calls = {"docker": 0, "local_sql": 0, "supabase_sql": 0}

    def fake_git(args, cwd):
        if args[:2] == ["rev-parse", "HEAD"]:
            return APPROVED
        if args[:2] == ["branch", "--show-current"]:
            return "main"
        if args[:1] == ["status"]:
            return ""
        if args[:2] == ["rev-parse", "--path-format=absolute"]:
            return "/tmp/shared.git"
        raise AssertionError(args)

    def boom_docker():
        calls["docker"] += 1
        raise AssertionError("supabase must not use Docker")

    def boom_local_sql(*_a, **_k):
        calls["local_sql"] += 1
        raise AssertionError("supabase must not probe local SQL")

    def fake_supabase_sql(**kwargs):
        calls["supabase_sql"] += 1
        assert kwargs["host"] == IRELAND_HOST
        assert kwargs["sslrootcert"] == str(cert.resolve())
        return {
            "sql_authenticated": True,
            "sql_database": "postgres",
            "sql_user": "stable_runtime",
            "server_version": "15.8",
            "applied": [("portfolios", "0001_initial")],
        }

    monkeypatch.setattr(module, "_git", fake_git)
    monkeypatch.setattr(module, "require_local_docker", boom_docker)
    monkeypatch.setattr(module, "read_only_database_probe", boom_local_sql)
    monkeypatch.setattr(module, "read_only_supabase_probe", fake_supabase_sql)
    monkeypatch.setattr(
        module,
        "collect_disk_migrations",
        lambda *_a, **_k: [("portfolios", "0001_initial")],
    )
    monkeypatch.setattr(module, "port_in_use", lambda _port: False)
    monkeypatch.setattr(module, "STABLE_PYTHON", Path(__file__))
    monkeypatch.setattr(module, "_stable_root_dotenv_present", lambda: False)
    monkeypatch.chdir(REPO_ROOT)
    for key in list(__import__("os").environ):
        if key.startswith("PG") or key.startswith("KPULLA6_") or key.startswith("POSTGRES_"):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    probe, child = module.collect_probe(require_free_ports=False, start_container=True)
    assert calls == {"docker": 0, "local_sql": 0, "supabase_sql": 1}
    assert probe["selected_db_target"] == "supabase"
    assert child["KPULLA6_DB_TARGET"] == "supabase"
    assert "KPULLA6_SUPABASE_BACKUP_DB_PASSWORD" not in child
    module.print_banner(probe)


def test_supabase_banner_omits_secrets(capsys, tmp_path):
    module = _load()
    module.print_banner(
        {
            "selected_db_target": "supabase",
            "git_head": APPROVED,
            "stable_path": "/tmp/KPulla6-stable",
            "sql_database": "postgres",
            "sql_user": "stable_runtime",
            "server_version": "15.8",
            "supabase_host": IRELAND_HOST,
            "supabase_port": "5432",
            "supabase_sslmode": "verify-full",
        }
    )
    out = capsys.readouterr().out
    assert "target: supabase" in out
    assert IRELAND_HOST in out
    assert "verify-full" in out
    assert "synthetic-supabase-secret" not in out
    assert "password" not in out.lower()


def test_supabase_connection_failure_is_sanitized(monkeypatch):
    module = _load()

    def boom(**_kwargs):
        raise RuntimeError("password=synthetic-supabase-secret host failed")

    monkeypatch.setattr(module.psycopg, "connect", boom)
    with pytest.raises(module.StableRefused) as exc:
        module.read_only_supabase_probe(
            db_name="postgres",
            db_user="stable_runtime",
            db_password="synthetic-supabase-secret",
            host=IRELAND_HOST,
            port="5432",
            sslrootcert="/tmp/ca.crt",
        )
    assert "synthetic-supabase-secret" not in str(exc.value)
    assert "unverified" in str(exc.value)


def test_matching_ambient_local_target_is_allowed_at_collect_probe(monkeypatch):
    module = _load()
    calls = _patch_collect(module, monkeypatch, inspect=_container_inspect(running=True))
    monkeypatch.setenv("KPULLA6_DB_TARGET", "local")
    probe, child = module.collect_probe(require_free_ports=False, start_container=True)
    assert probe["selected_db_target"] == "local"
    assert child["KPULLA6_DB_TARGET"] == "local"
    assert calls["sql"] == 1


def test_conflicting_ambient_target_does_not_start_docker_or_sql(monkeypatch):
    module = _load()
    calls = _patch_collect(module, monkeypatch)
    monkeypatch.setenv("KPULLA6_DB_TARGET", "supabase")
    with pytest.raises(module.StableRefused) as exc:
        module.collect_probe(require_free_ports=False, start_container=True)
    assert "conflict" in str(exc.value) or "ambient" in str(exc.value)
    assert calls["start"] == 0
    assert calls["sql"] == 0


def test_matching_ambient_supabase_target_skips_docker(tmp_path, monkeypatch):
    module = _load()
    cert = _write_ca_cert(tmp_path / "ca.crt")
    dotenv = _supabase_dotenv(tmp_path / "supabase.env", cert)
    monkeypatch.setattr(module, "PRIMARY_DOTENV", dotenv)
    calls = {"docker": 0, "local_sql": 0, "supabase_sql": 0}

    def fake_git(args, cwd):
        if args[:2] == ["rev-parse", "HEAD"]:
            return APPROVED
        if args[:2] == ["branch", "--show-current"]:
            return "main"
        if args[:1] == ["status"]:
            return ""
        if args[:2] == ["rev-parse", "--path-format=absolute"]:
            return "/tmp/shared.git"
        raise AssertionError(args)

    def boom_docker():
        calls["docker"] += 1
        raise AssertionError("matching supabase ambient must not use Docker")

    def fake_supabase_sql(**kwargs):
        calls["supabase_sql"] += 1
        return {
            "sql_authenticated": True,
            "sql_database": "postgres",
            "sql_user": "stable_runtime",
            "server_version": "15.8",
            "applied": [("portfolios", "0001_initial")],
        }

    monkeypatch.setattr(module, "_git", fake_git)
    monkeypatch.setattr(module, "require_local_docker", boom_docker)
    monkeypatch.setattr(
        module,
        "read_only_database_probe",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("no local SQL")),
    )
    monkeypatch.setattr(module, "read_only_supabase_probe", fake_supabase_sql)
    monkeypatch.setattr(
        module,
        "collect_disk_migrations",
        lambda *_a, **_k: [("portfolios", "0001_initial")],
    )
    monkeypatch.setattr(module, "port_in_use", lambda _port: False)
    monkeypatch.setattr(module, "STABLE_PYTHON", Path(__file__))
    monkeypatch.setattr(module, "_stable_root_dotenv_present", lambda: False)
    monkeypatch.chdir(REPO_ROOT)
    for key in list(__import__("os").environ):
        if key.startswith("PG") or key.startswith("KPULLA6_") or key.startswith("POSTGRES_"):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("KPULLA6_DB_TARGET", "supabase")
    probe, child = module.collect_probe(require_free_ports=False, start_container=True)
    assert calls["docker"] == 0
    assert calls["supabase_sql"] == 1
    assert probe["selected_db_target"] == "supabase"
    assert child["KPULLA6_DB_TARGET"] == "supabase"
    assert child.get("KPULLA6_SUPABASE_SSLMODE", "verify-full") == "verify-full"


def test_mismatched_ambient_sslmode_is_refused_before_sql(tmp_path, monkeypatch):
    module = _load()
    cert = _write_ca_cert(tmp_path / "ca.crt")
    dotenv = _supabase_dotenv(tmp_path / "supabase.env", cert)
    monkeypatch.setattr(module, "PRIMARY_DOTENV", dotenv)
    monkeypatch.setattr(module, "_git", lambda args, cwd: APPROVED if args[:2] == ["rev-parse", "HEAD"] else ("main" if args[:2] == ["branch", "--show-current"] else ("" if args[:1] == ["status"] else "/tmp/shared.git")))
    monkeypatch.setattr(
        module,
        "require_local_docker",
        lambda: (_ for _ in ()).throw(AssertionError("ssl mismatch must not use Docker")),
    )
    monkeypatch.setattr(
        module,
        "read_only_supabase_probe",
        lambda **_k: (_ for _ in ()).throw(AssertionError("ssl mismatch must not SQL")),
    )
    monkeypatch.setattr(module, "port_in_use", lambda _port: False)
    monkeypatch.setattr(module, "_stable_root_dotenv_present", lambda: False)
    monkeypatch.chdir(REPO_ROOT)
    for key in list(__import__("os").environ):
        if key.startswith("PG") or key.startswith("KPULLA6_") or key.startswith("POSTGRES_"):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("KPULLA6_SUPABASE_SSLMODE", "require")
    with pytest.raises(module.StableRefused) as exc:
        module.collect_probe(require_free_ports=False, start_container=True)
    assert "ssl" in str(exc.value).lower() or "verify-full" in str(exc.value).lower()
    assert "synthetic-supabase-secret" not in str(exc.value)
