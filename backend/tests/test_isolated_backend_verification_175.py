"""#175 isolated backend verification.

Synthetic dotenv and process-table fixtures only. Never reads a checkout .env
and never stops a maintainer runserver.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from db_target_isolation import materialize_db_target_sandbox, sandbox_pythonpath
from replace_runserver_isolation import (
    process_rows_hiding_pids,
    visible_runserver_pids,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND = REPO_ROOT / "backend"
PYTHON = BACKEND / ".venv" / "bin" / "python3"
ACCEPTANCE = REPO_ROOT / "scripts" / "acceptance"

sys.path.insert(0, str(ACCEPTANCE))
from supabase_backup_replace_lib import (  # noqa: E402
    BackupReplaceError,
    assert_no_running_kpulla6_django_backend,
    is_django_runserver_arg_line,
    list_host_process_arg_rows,
)


def _write_synthetic_supabase_dotenv(root: Path, ca_file: Path) -> None:
    (root / ".env").write_text(
        "\n".join(
            [
                "KPULLA6_DB_TARGET=supabase",
                "KPULLA6_SUPABASE_DB_NAME=postgres",
                "KPULLA6_SUPABASE_DB_USER=runtime_role",
                "KPULLA6_SUPABASE_DB_PASSWORD=synthetic-not-a-secret",
                "KPULLA6_SUPABASE_DB_HOST=db.synthetic.supabase.co",
                "KPULLA6_SUPABASE_DB_PORT=5432",
                f"KPULLA6_SUPABASE_SSL_ROOT_CERT={ca_file}",
                "",
            ]
        ),
        encoding="utf-8",
    )


def _incomplete_settings_probe(backend: Path, cwd: Path, pythonpath: str):
    script = cwd / "probe_fail.py"
    script.write_text(
        f"""
import os, sys
from pathlib import Path
os.environ.pop("DATABASE_URL", None)
os.environ.pop("DJANGO_TEST_USE_SQLITE", None)
for key in list(os.environ):
    if key.startswith("KPULLA6_") or key.startswith("POSTGRES_"):
        os.environ.pop(key, None)
os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings"
os.environ["KPULLA6_DB_TARGET"] = "supabase"
sys.path.insert(0, {str(BACKEND)!r})
sys.path.insert(0, {str(backend)!r})
try:
    import django
    django.setup()
    import config.settings as settings_mod
    print("settings_root", settings_mod.PROJECT_ROOT)
except Exception as exc:
    text = str(exc)
    assert "supabase" in text.lower() or "KPULLA6_SUPABASE" in text
    assert "synthetic-not-a-secret" not in text
    assert "postgres://" not in text
    print("fail_closed")
else:
    raise SystemExit("expected ImproperlyConfigured")
"""
    )
    return subprocess.run(
        [str(PYTHON), str(script)],
        cwd=str(cwd),
        env={
            "PATH": os.environ.get("PATH", ""),
            "HOME": os.environ.get("HOME", ""),
            "PYTHONPATH": pythonpath,
        },
        capture_output=True,
        text=True,
        check=False,
    )


def test_sandbox_incomplete_supabase_ignores_synthetic_ambient_dotenv(tmp_path):
    ca_file = tmp_path / "synthetic-ca.crt"
    ca_file.write_text("-----BEGIN CERTIFICATE-----\nMIIBsynthetic\n-----END CERTIFICATE-----\n")

    decoy = materialize_db_target_sandbox(tmp_path / "decoy-parent")
    _write_synthetic_supabase_dotenv(decoy["root"], ca_file)
    decoy_probe_dir = tmp_path / "decoy-cwd"
    decoy_probe_dir.mkdir()
    decoy_result = subprocess.run(
        [
            str(PYTHON),
            "-c",
            (
                "import os, sys\n"
                "os.environ['DJANGO_SETTINGS_MODULE']='config.settings'\n"
                "os.environ['KPULLA6_DB_TARGET']='supabase'\n"
                f"sys.path.insert(0, {str(BACKEND)!r})\n"
                f"sys.path.insert(0, {str(decoy['backend'])!r})\n"
                "import django\n"
                "django.setup()\n"
                "from django.conf import settings\n"
                "print(settings.KPULLA6_DB_TARGET_MODE)\n"
            ),
        ],
        cwd=str(decoy_probe_dir),
        env={
            "PATH": os.environ.get("PATH", ""),
            "HOME": os.environ.get("HOME", ""),
            "PYTHONPATH": sandbox_pythonpath(decoy["backend"]),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert decoy_result.returncode == 0, decoy_result.stdout + decoy_result.stderr
    assert decoy_result.stdout.strip() == "supabase"

    sandbox = materialize_db_target_sandbox(tmp_path / "isolated-parent")
    probe_dir = tmp_path / "isolated-cwd"
    probe_dir.mkdir()
    isolated = _incomplete_settings_probe(
        sandbox["backend"],
        probe_dir,
        sandbox_pythonpath(sandbox["backend"]),
    )
    assert isolated.returncode == 0, isolated.stdout + isolated.stderr
    assert "fail_closed" in isolated.stdout
    assert "synthetic-not-a-secret" not in isolated.stdout + isolated.stderr

    banner = subprocess.run(
        [str(PYTHON), str(sandbox["banner"])],
        cwd=str(sandbox["root"]),
        env={
            "PATH": os.environ.get("PATH", ""),
            "HOME": os.environ.get("HOME", ""),
            "PYTHONPATH": str(BACKEND),
            "KPULLA6_DB_TARGET": "supabase",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert banner.returncode == 2
    assert "supabase" in banner.stderr.lower()
    assert "postgres://" not in banner.stderr
    assert "synthetic-not-a-secret" not in banner.stdout + banner.stderr

    decoy_banner = subprocess.run(
        [str(PYTHON), str(decoy["banner"])],
        cwd=str(decoy["root"]),
        env={
            "PATH": os.environ.get("PATH", ""),
            "HOME": os.environ.get("HOME", ""),
            "PYTHONPATH": str(BACKEND),
            "KPULLA6_DB_TARGET": "supabase",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert decoy_banner.returncode == 0, decoy_banner.stderr
    assert "mode: supabase" in decoy_banner.stdout
    assert "synthetic-not-a-secret" not in decoy_banner.stdout


def test_incomplete_supabase_fail_closed_despite_parent_synthetic_vars(tmp_path, monkeypatch):
    monkeypatch.setenv("KPULLA6_SUPABASE_DB_PASSWORD", "synthetic-not-a-secret")
    monkeypatch.setenv("KPULLA6_SUPABASE_DB_HOST", "db.synthetic.supabase.co")
    sandbox = materialize_db_target_sandbox(tmp_path)
    probe_dir = tmp_path / "cwd"
    probe_dir.mkdir()
    result = _incomplete_settings_probe(
        sandbox["backend"],
        probe_dir,
        sandbox_pythonpath(sandbox["backend"]),
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "fail_closed" in result.stdout


def test_preexisting_runserver_filter_keeps_later_runserver_visible():
    rows = list_host_process_arg_rows()
    assert rows
    hidden = visible_runserver_pids()
    filtered = process_rows_hiding_pids(hidden)()
    assert filtered
    assert not any(
        pid in hidden and is_django_runserver_arg_line(args) for pid, args in filtered
    )

    later_pid = 2_000_000_001
    later_rows = filtered + [
        (later_pid, "python manage.py runserver 127.0.0.1:18175")
    ]
    with pytest.raises(BackupReplaceError, match="runserver"):
        assert_no_running_kpulla6_django_backend(
            REPO_ROOT,
            list_processes=lambda: later_rows,
        )


def test_production_guard_source_still_enumerates_real_process_table():
    source = (ACCEPTANCE / "supabase_backup_replace_lib.py").read_text(encoding="utf-8")
    assert '["ps", "-ax", "-o", "pid=,args="]' in source
    replace = (REPO_ROOT / "scripts" / "supabase_backup_replace.py").read_text(
        encoding="utf-8"
    )
    assert "assert_no_running_kpulla6_django_backend(REPO_ROOT)" in replace
    assert "replace_runserver_isolation" not in replace


LAUNCHER = BACKEND / "tests" / "replace_runserver_isolation_launcher.py"
CHECKOUT_REPLACE = REPO_ROOT / "scripts" / "supabase_backup_replace.py"


def _marker_replace_script(directory: Path) -> tuple[Path, Path]:
    """Same basename as the real CLI; writes a marker only if the launcher runs it."""
    directory.mkdir(parents=True, exist_ok=True)
    marker = directory / "executed.marker"
    script = directory / "supabase_backup_replace.py"
    script.write_text(
        "from pathlib import Path\n"
        f"Path({str(marker)!r}).write_text('executed', encoding='utf-8')\n"
        "print('MARKER_SCRIPT_EXECUTED')\n",
        encoding="utf-8",
    )
    return script, marker


def _launcher_env(**overrides: str) -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", ""),
    }
    env.update(overrides)
    return env


def _fake_harness_env() -> dict[str, str]:
    return _launcher_env(
        KPULLA6_SUPABASE_REPLACE_HARNESS="1",
        KPULLA6_SUPABASE_REPLACE_CONTAINER_NAME="kpulla6_126_fb_deadbeef",
        KPULLA6_SUPABASE_REPLACE_CONTAINER_ID="a" * 64,
        KPULLA6_SUPABASE_REPLACE_DB_NAME="kpulla6_126_fb_deadbeef",
        KPULLA6_SUPABASE_REPLACE_DB_USER="kpulla6_126_own_deadbeef",
        KPULLA6_SUPABASE_REPLACE_DB_PASSWORD="synthetic-not-a-secret",
        KPULLA6_SUPABASE_REPLACE_DB_HOST="127.0.0.1",
        KPULLA6_SUPABASE_REPLACE_DB_PORT="55432",
        KPULLA6_SUPABASE_REPLACE_VOLUME="tmpfs",
    )


def test_launcher_refuses_without_disposable_harness_before_script_executes(tmp_path):
    script, marker = _marker_replace_script(tmp_path / "no-harness")
    result = subprocess.run(
        [str(PYTHON), str(LAUNCHER), str(script)],
        cwd=str(REPO_ROOT),
        env=_launcher_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    combined = result.stdout + result.stderr
    assert result.returncode != 0
    assert not marker.exists()
    assert "MARKER_SCRIPT_EXECUTED" not in combined
    assert "test launcher refused" in combined.lower()


def test_launcher_refuses_same_basename_alternate_script_before_execute(tmp_path):
    script, marker = _marker_replace_script(tmp_path / "alternate")
    result = subprocess.run(
        [str(PYTHON), str(LAUNCHER), str(script), "--prepared", "/tmp/unused-prepared"],
        cwd=str(REPO_ROOT),
        env=_fake_harness_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    combined = result.stdout + result.stderr
    assert result.returncode != 0
    assert not marker.exists()
    assert "MARKER_SCRIPT_EXECUTED" not in combined
    assert "test launcher refused" in combined.lower()
    assert script.resolve() != CHECKOUT_REPLACE.resolve()


def test_launcher_refuses_checkout_script_without_harness_before_cli(tmp_path):
    """Missing harness must refuse before the checkout replace CLI starts."""
    result = subprocess.run(
        [
            str(PYTHON),
            str(LAUNCHER),
            str(CHECKOUT_REPLACE),
            "--prepared",
            str(tmp_path / "missing-prepared"),
        ],
        cwd=str(REPO_ROOT),
        env=_launcher_env(KPULLA6_SUPABASE_BACKUP_SKIP_DOTENV="1"),
        capture_output=True,
        text=True,
        check=False,
    )
    combined = result.stdout + result.stderr
    assert result.returncode != 0
    assert "test launcher refused" in combined.lower()
    assert "prepared artifact" not in combined.lower()
    assert "approval>" not in combined.lower()


LAUNCHER_PROBE_TIMEOUT = 15


def _base_python_for_symlinked_venv() -> Path:
    """Return the base interpreter whose binary a POSIX venv python3 symlinks to."""
    base = Path(sys.base_prefix) / "bin" / "python3"
    if base.exists():
        return base.resolve()
    fallback = getattr(sys, "_base_executable", None) or sys.executable
    return Path(fallback).resolve()


def _probe_python_env(python: Path) -> dict[str, str]:
    result = subprocess.run(
        [
            str(python),
            "-c",
            (
                "import sys\n"
                "from pathlib import Path\n"
                "print(Path(sys.prefix).resolve())\n"
                "print(Path(sys.executable).resolve())\n"
            ),
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=LAUNCHER_PROBE_TIMEOUT,
    )
    prefix, executable = result.stdout.strip().splitlines()
    return {"prefix": prefix, "executable": executable}


def _synthetic_launcher_checkout(tmp_path: Path) -> dict[str, Path]:
    """Copy the real launcher into a temp checkout with a no-pip symlinked venv."""
    root = tmp_path / "synthetic-checkout"
    backend = root / "backend"
    tests_dir = backend / "tests"
    scripts = root / "scripts"
    tests_dir.mkdir(parents=True)
    scripts.mkdir(parents=True)

    launcher = tests_dir / "replace_runserver_isolation_launcher.py"
    shutil.copy2(LAUNCHER, launcher)
    launcher.chmod(launcher.stat().st_mode | 0o111)

    (tests_dir / "replace_runserver_isolation.py").write_text(
        "def install_preexisting_runserver_filter():\n"
        "    return None\n",
        encoding="utf-8",
    )

    replace_script = scripts / "supabase_backup_replace.py"
    replace_script.write_text(
        "import sys\n"
        "from pathlib import Path\n"
        "\n"
        "class _Dest:\n"
        "    harness_owned = True\n"
        "    pgdata_kind = 'tmpfs'\n"
        "    container_name = 'kpulla6_126_synth'\n"
        "\n"
        "def resolve_local_fallback_destination(env):\n"
        "    return _Dest(), 'synthetic-not-a-secret'\n"
        "\n"
        "if __name__ == '__main__':\n"
        "    print('PREFIX', Path(sys.prefix).resolve())\n"
        "    print('EXECUTABLE', Path(sys.executable).resolve())\n"
        "    print('ARGV', *sys.argv[1:])\n",
        encoding="utf-8",
    )

    base_python = _base_python_for_symlinked_venv()
    venv_dir = backend / ".venv"
    created = subprocess.run(
        [str(base_python), "-m", "venv", "--without-pip", str(venv_dir)],
        capture_output=True,
        text=True,
        check=False,
        timeout=LAUNCHER_PROBE_TIMEOUT,
    )
    assert created.returncode == 0, created.stdout + created.stderr
    venv_python = venv_dir / "bin" / "python3"
    assert venv_python.exists()
    assert venv_python.is_symlink()
    assert venv_python.resolve() == base_python.resolve()

    base_env = _probe_python_env(base_python)
    venv_env = _probe_python_env(venv_python)
    assert base_env["executable"] == venv_env["executable"]
    assert base_env["prefix"] != venv_env["prefix"]
    assert Path(venv_env["prefix"]) == venv_dir.resolve()

    return {
        "root": root,
        "launcher": launcher,
        "replace_script": replace_script,
        "base_python": base_python,
        "venv_python": venv_python,
        "venv_dir": venv_dir,
        "base_bin": base_python.parent,
    }


def _synthetic_harness_env(base_bin: Path) -> dict[str, str]:
    env = _fake_harness_env()
    env["PATH"] = str(base_bin) + os.pathsep + "/usr/bin:/bin"
    return env


def _run_synthetic_launcher(checkout: dict[str, Path], command: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        command,
        cwd=str(checkout["root"]),
        env=_synthetic_harness_env(checkout["base_bin"]),
        capture_output=True,
        text=True,
        check=False,
        timeout=LAUNCHER_PROBE_TIMEOUT,
    )


def test_launcher_reexecs_into_symlinked_venv_when_shebang_uses_shared_base_python(tmp_path):
    checkout = _synthetic_launcher_checkout(tmp_path)
    marker = "forwarded-arg"
    result = _run_synthetic_launcher(
        checkout,
        [str(checkout["launcher"]), str(checkout["replace_script"]), "--prepared", marker],
    )
    combined = result.stdout + result.stderr
    assert result.returncode == 0, combined
    assert f"PREFIX {checkout['venv_dir'].resolve()}" in result.stdout
    assert f"ARGV --prepared {marker}" in result.stdout
    assert "synthetic-not-a-secret" not in combined


def test_launcher_already_in_expected_venv_does_not_restart(tmp_path):
    checkout = _synthetic_launcher_checkout(tmp_path)
    result = _run_synthetic_launcher(
        checkout,
        [
            str(checkout["venv_python"]),
            str(checkout["launcher"]),
            str(checkout["replace_script"]),
            "--prepared",
            "already-in-venv",
        ],
    )
    combined = result.stdout + result.stderr
    assert result.returncode == 0, combined
    assert f"PREFIX {checkout['venv_dir'].resolve()}" in result.stdout
    assert "ARGV --prepared already-in-venv" in result.stdout
    assert "synthetic-not-a-secret" not in combined
